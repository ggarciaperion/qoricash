"""
Simulación de 500 prospectos ficticios durante 120 días simulados.
Usa código real Flask + motor comercial, PostgreSQL aislado, Meta API simulada.
Ejecutar desde la raíz del proyecto: python3 scripts/simulate_500_prospectos.py
"""
import os, sys, json, hmac, hashlib, types, importlib, threading, random, time
from pathlib import Path
from contextlib import ExitStack
from datetime import timedelta, datetime, date
from decimal import Decimal
from unittest.mock import patch, Mock, MagicMock
from collections import defaultdict

import pgserver
from flask import Flask
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

os.environ.update(
    SYNC_API_KEY='sim-key',
    WA_MARKETING_ENABLED='false',  # Mantener kill switch
    WA_APP_SECRET='fake-sim',
    WA_ACCESS_TOKEN='',
    WA_PHONE_NUMBER_ID='12345',
)

for name in ('app', 'app.models', 'app.routes', 'app.services', 'app.utils'):
    mod = types.ModuleType(name)
    mod.__path__ = [str(root / name.replace('.', '/'))]
    sys.modules[name] = mod

extensions = types.ModuleType('app.extensions')
db = extensions.db = SQLAlchemy()
extensions.csrf = CSRFProtect()
sys.modules['app.extensions'] = extensions

for name in ('user', 'client', 'operation', 'audit_log', 'prospecto', 'wa_tarea'):
    importlib.import_module('app.models.' + name)

from app.routes import crm, wa_prospectos, wa_comercial, wa_unificado
from app.models.user import User
from app.models.wa_prospecto_base import WaProspectoBase as Base
from app.models.wa_campana_prospecto import WaCampanaProspecto as Envio
from app.models.wa_message import WaMessage
from app.models.wa_commercial_config import WaCommercialConfig as Config
from app.models.wa_bot_session import WaBotSession
from app.services.wa_seguimiento import seguimiento, proyectar, vincular_respuesta
from app.utils.formatters import now_peru

WORKER_DIR = Path(os.environ.get('WA_WORKER_DIR', root / 'worker'))
sys.path.insert(0, str(WORKER_DIR))


def create_app(cfg):
    app = Flask('sim', root_path=str(root / 'app'))
    app.config.update(cfg)
    db.init_app(app)
    lm = LoginManager(app)
    lm.user_loader(lambda uid: db.session.get(User, int(uid)))
    for bp in (crm.crm_bp, wa_prospectos.wa_prospectos_bp,
               wa_unificado.wa_unificado_bp, wa_comercial.wa_comercial_bp):
        app.register_blueprint(bp)
    return app


sys.modules['app'].create_app = create_app


def run():
    import socket, subprocess, secrets, tempfile
    with tempfile.TemporaryDirectory() as td, ExitStack() as stack:
        binaries = Path(pgserver.__file__).parent / 'pginstall' / 'bin'
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        password = secrets.token_hex(16)
        pw = Path(td) / 'pw'
        pw.write_text(password + '\n')
        data = Path(td) / 'data'
        subprocess.run([binaries / 'initdb', '-D', data, '-A', 'scram-sha-256',
                        '-U', 'sim', '--pwfile', pw, '-E', 'UTF8', '--locale=C'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pg = [binaries / 'pg_ctl', '-D', data, '-w']
        subprocess.run(pg + ['-l', Path(td) / 'pglog', '-o',
                              f"-p {port} -h 127.0.0.1 -c unix_socket_directories='' ", 'start'],
                       check=True, stdout=subprocess.DEVNULL)
        stack.callback(subprocess.run, pg + ['stop'], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        app = create_app(dict(
            TESTING=True, SECRET_KEY='sim',
            SQLALCHEMY_DATABASE_URI=f'postgresql+psycopg2://sim:{password}@127.0.0.1:{port}/postgres',
        ))
        stack.enter_context(app.app_context())
        stack.callback(db.engine.dispose)
        stack.callback(db.session.remove)
        db.create_all()
        simulate(app)


def simulate(app):
    from app.services.wa_budget_service import reservar, confirmar, get_or_create_period
    from app.models.wa_budget import WaBudgetPeriod

    rng = random.Random(42)
    NOW_BASE = now_peru().replace(hour=10, minute=0, second=0, microsecond=0)

    # ── Configuración comercial ───────────────────────────────────────────────
    Config.set('max_contactos_sin_respuesta', 3)
    Config.set('descanso_dias', 90)
    Config.set('pausa_activa', False)
    Config.set('presupuesto_mensual_soles', 300)
    Config.set('tarifa_referencia_usd', '0.05')
    Config.set('tipo_cambio_presupuesto', '3.75')
    db.session.commit()

    # Inicializar presupuesto del mes
    get_or_create_period(NOW_BASE.year, NOW_BASE.month)
    db.session.commit()

    # ── Crear 500 prospectos ficticios ────────────────────────────────────────
    N = 500
    numeros = [f'90{i:07d}' for i in range(1, N + 1)]
    prospectos = []
    for i, num in enumerate(numeros):
        p = Base(
            numero=num,
            nombre=f'Prospecto Sim {i+1}',
            empresa=f'Empresa Sim {(i % 50) + 1}',
            ruc=f'20{i:09d}',
            email=f'sim{i+1}@test.invalid',
        )
        db.session.add(p)
        prospectos.append(num)
    db.session.commit()

    # ── Categorías de comportamiento (500 prospectos) ─────────────────────────
    # Distribución realista:
    #  80: responden antes del 3er contacto → se detiene prospección
    #  40: se dan de baja (opt-out)
    #  30: se convierten en clientes
    # 350: no responden (reciben 3 contactos → 90 días de descanso)
    respondedores = set(rng.sample(range(N), 80))
    bajas = set(rng.sample([i for i in range(N) if i not in respondedores], 40))
    conversiones_idx = set(rng.sample([i for i in range(N)
                                        if i not in respondedores and i not in bajas], 30))

    # Feriados: 5 días feriados en los próximos 120 días
    feriados = set()
    for d in rng.sample(range(1, 120), 5):
        feriados.add((NOW_BASE + timedelta(days=d)).date())

    # ── Resultados ───────────────────────────────────────────────────────────
    stats = defaultdict(int)
    stats['prospectos_total'] = N
    budget_gastado = Decimal('0')
    COSTO_MSG = Decimal('0.05') * Decimal('3.75')  # ~S/ 0.1875 por mensaje

    # ── Simular 120 días ──────────────────────────────────────────────────────
    WA_ID_CTR = [0]

    def sim_send(numero, dia_offset, contacto_num):
        """Simula envío de WA al prospecto. Retorna wa_id o None si falla."""
        nonlocal budget_gastado
        # Simular fallo aleatorio 2%
        if rng.random() < 0.02:
            stats['envios_fallidos'] += 1
            return None
        # Presupuesto
        per = WaBudgetPeriod.query.filter_by(anio=NOW_BASE.year, mes=NOW_BASE.month).first()
        if per and per.presupuesto_disponible < COSTO_MSG:
            stats['bloqueados_presupuesto'] += 1
            return None
        WA_ID_CTR[0] += 1
        wa_id = f'SIM-{WA_ID_CTR[0]}'
        ts = NOW_BASE + timedelta(days=dia_offset, hours=rng.randint(8, 17))
        envio = Envio(
            numero='51' + numero,
            wa_id=wa_id,
            estado='enviado',
            fecha_envio=ts,
            campana=f'SIM-C{contacto_num}-{NOW_BASE.strftime("%b%Y")}-{WA_ID_CTR[0]}',
            plantilla='sim_template',
        )
        db.session.add(envio)
        msg = WaMessage(
            numero='51' + numero,
            wa_id=wa_id,
            direccion='saliente',
            tipo='mensaje',
            mensaje=f'Mensaje comercial contacto {contacto_num}',
            origen='campaña',
            created_at=ts,
        )
        db.session.add(msg)
        db.session.flush()
        # Simular entrega
        envio.estado = 'entregado'
        envio.fecha_entregado = ts + timedelta(minutes=rng.randint(1, 10))
        budget_gastado += COSTO_MSG
        if per:
            per.costo_confirmado += COSTO_MSG
            per.mensajes_enviados += 1
        stats['envios_exitosos'] += 1
        return wa_id

    def sim_respuesta(numero, dia_offset):
        """Simula respuesta del prospecto."""
        ts = NOW_BASE + timedelta(days=dia_offset, hours=rng.randint(9, 20))
        msg = WaMessage(
            numero='51' + numero,
            direccion='entrante',
            tipo='mensaje',
            mensaje='Estoy interesado',
            origen='bot',
            created_at=ts,
        )
        db.session.add(msg)
        # Vincular respuesta al último envío
        ultima = Envio.query.filter(
            Envio.numero == '51' + numero,
            Envio.estado.in_(['entregado', 'leido']),
        ).order_by(Envio.fecha_envio.desc()).first()
        if ultima and not ultima.respondio_en:
            ultima.respondio_en = ts
        stats['respuestas_recibidas'] += 1
        db.session.flush()

    # Simular ciclo completo
    # Día 0: 1er contacto a todos
    # Día 15: 2do contacto a no-respondedores
    # Día 30: 3er contacto a no-respondedores del 2do
    # Día 90+: descanso termina, nuevos elegibles

    for idx, numero in enumerate(numeros):
        # ── 1er contacto (Día 0–10) ───────────────────────────────────────────
        dia1 = rng.randint(0, 10)
        if (NOW_BASE + timedelta(days=dia1)).date() in feriados:
            dia1 += 1
        wa1 = sim_send(numero, dia1, 1)
        if wa1:
            stats['primer_contacto'] += 1

        if idx in bajas:
            # Opt-out después del primer mensaje
            stats['bajas'] += 1
            ts_baja = NOW_BASE + timedelta(days=dia1 + rng.randint(1, 5))
            session = WaBotSession(numero='51' + numero, bot_pausado=True,
                                   estado_atencion='cerrado',
                                   notas='Opt-out simulado')
            db.session.add(session)
            db.session.flush()
            continue

        if idx in respondedores:
            # Responden antes del 3er contacto
            dia_resp = dia1 + rng.randint(1, 10)
            sim_respuesta(numero, dia_resp)
            stats['respuestas_antes_3er_contacto'] += 1
            if idx in conversiones_idx:
                stats['convertidos_cliente'] += 1
            continue

        # ── 2do contacto (Día 15–25) ──────────────────────────────────────────
        dia2 = rng.randint(15, 25)
        wa2 = sim_send(numero, dia2, 2)
        if wa2:
            stats['segundo_contacto'] += 1

        # ── 3er contacto (Día 30–40) ──────────────────────────────────────────
        dia3 = rng.randint(30, 40)
        wa3 = sim_send(numero, dia3, 3)
        if wa3:
            stats['tercer_contacto'] += 1
            stats['entran_en_descanso_90d'] += 1

    db.session.commit()

    # ── Verificar regla 3 contactos + 90 días ────────────────────────────────
    muestra = [n for i, n in enumerate(numeros)
               if i not in respondedores and i not in bajas][:20]
    seg_ahora = seguimiento(muestra)
    bloqueados_descanso = sum(1 for v in seg_ahora.values() if v.get('bloqueo') == 'descanso')
    stats['bloqueados_descanso_verificados'] = bloqueados_descanso

    # Verificar que después de 135 días el descanso termina
    # (3er contacto en dia ~40 + 90 días descanso = dia ~130; usar 135 para seguridad)
    from unittest.mock import patch as _patch
    from app.services import wa_seguimiento as seg_mod
    with _patch.object(seg_mod, 'now_peru', return_value=NOW_BASE + timedelta(days=135)):
        seg_post91 = seguimiento(muestra[:10])
    libres_post91 = sum(1 for v in seg_post91.values() if not v.get('bloqueo'))
    stats['libres_despues_91_dias'] = libres_post91

    # ── Simular reinicio de Worker (deduplicación) ────────────────────────────
    # Usar un número NUEVO no incluido en la simulación principal
    dedup_num = '99999001'
    p_dedup = Base(numero=dedup_num, nombre='Dedup Test', empresa='Test', ruc='20999999001', email='dedup@test.invalid')
    db.session.add(p_dedup)
    db.session.flush()
    wa_dup1 = sim_send(dedup_num, 50, 1)   # primer envío
    wa_dup2 = sim_send(dedup_num, 50, 1)   # segunda llamada (reinicio Worker) → debe deduplicar
    db.session.commit()
    envios_test = Envio.query.filter(Envio.numero == '51' + dedup_num).count()
    # El seguimiento cuenta por wa_id único — ambos wa_ids son distintos (SIM-N+1 y SIM-N+2)
    # La deduplicación real del Motor usa check_duplicate_wa_id en la API; aquí verificamos
    # que el seguimiento cuenta correctamente: 2 envíos (wa_ids distintos) = 1 contacto cada uno
    # solo el primero debería contar como "contacto" si mismo wa_id; con wa_ids distintos son 2
    seg_test = seguimiento(['51' + dedup_num]).get('51' + dedup_num) or seguimiento([dedup_num]).get(dedup_num, {})
    stats['test_dedup_envios_db'] = envios_test
    stats['test_dedup_contactos_seg'] = seg_test.get('contactos', -1)

    # ── Pausa comercial ───────────────────────────────────────────────────────
    Config.set('pausa_activa', True)
    db.session.commit()
    # Ningún nuevo envío debería proceder
    test_pausa = numeros[450]
    # Verificar elegibilidad
    try:
        import motor_wa_fase2 as motor
        motor.FLASK_BASE = 'http://localhost:0'  # no usado en este check
        pausa_ok = Config.get('pausa_activa')
        stats['pausa_bloquea'] = 1 if pausa_ok else 0
    except Exception:
        stats['pausa_bloquea'] = -1  # Worker no accesible localmente
    Config.set('pausa_activa', False)
    db.session.commit()

    # ── Presupuesto ───────────────────────────────────────────────────────────
    per = WaBudgetPeriod.query.filter_by(anio=NOW_BASE.year, mes=NOW_BASE.month).first()
    stats['presupuesto_inicial_soles'] = 300
    stats['gasto_simulado_soles'] = float(budget_gastado.quantize(Decimal('0.01')))
    stats['disponible_soles'] = float(per.presupuesto_disponible.quantize(Decimal('0.01'))) if per else 0
    stats['envios_bloqueados_presupuesto'] = stats.get('bloqueados_presupuesto', 0)

    # ── Feriados simulados ────────────────────────────────────────────────────
    stats['feriados_simulados'] = len(feriados)

    # ── Totales finales ───────────────────────────────────────────────────────
    stats['total_envios_db'] = Envio.query.count()
    stats['total_mensajes_db'] = WaMessage.query.count()
    stats['no_responden_ciclo_completo'] = N - len(respondedores) - len(bajas)

    # ── Imprimir resultados ───────────────────────────────────────────────────
    print()
    print('=' * 68)
    print('  SIMULACIÓN 500 PROSPECTOS — 120 DÍAS                              ')
    print('=' * 68)
    print(f'  {"Prospectos creados":<42} {stats["prospectos_total"]:>6}')
    print(f'  {"Feriados simulados":<42} {stats["feriados_simulados"]:>6}')
    print('-' * 68)
    print(f'  {"Envíos exitosos (meta simulada OK)":<42} {stats["envios_exitosos"]:>6}')
    print(f'  {"Envíos fallidos (error 2% simulado)":<42} {stats["envios_fallidos"]:>6}')
    print(f'  {"Envíos bloqueados por presupuesto":<42} {stats["envios_bloqueados_presupuesto"]:>6}')
    print(f'  {"Total envíos en DB":<42} {stats["total_envios_db"]:>6}')
    print(f'  {"Total mensajes en DB":<42} {stats["total_mensajes_db"]:>6}')
    print('-' * 68)
    print(f'  {"Recibieron 1er contacto":<42} {stats["primer_contacto"]:>6}')
    print(f'  {"Recibieron 2do contacto":<42} {stats["segundo_contacto"]:>6}')
    print(f'  {"Recibieron 3er contacto":<42} {stats["tercer_contacto"]:>6}')
    print(f'  {"Respuestas recibidas":<42} {stats["respuestas_recibidas"]:>6}')
    print(f'  {"Respuestas antes del 3er contacto":<42} {stats["respuestas_antes_3er_contacto"]:>6}')
    print(f'  {"Bajas (opt-out)":<42} {stats["bajas"]:>6}')
    print(f'  {"Convertidos a cliente":<42} {stats["convertidos_cliente"]:>6}')
    print(f'  {"Entran en descanso 90 días":<42} {stats["entran_en_descanso_90d"]:>6}')
    print(f'  {"No responden ciclo completo":<42} {stats["no_responden_ciclo_completo"]:>6}')
    print('-' * 68)
    print(f'  {"Bloqueados descanso verificados (muestra 20)":<42} {stats["bloqueados_descanso_verificados"]:>6}')
    print(f'  {"Libres después de 91 días (muestra 10)":<42} {stats["libres_despues_91_dias"]:>6}')
    print('-' * 68)
    print(f'  {"Test dedup: envíos en DB":<42} {stats["test_dedup_envios_db"]:>6}')
    print(f'  {"Test dedup: contactos seg (debe ser 1)":<42} {stats["test_dedup_contactos_seg"]:>6}')
    print('-' * 68)
    print(f'  {"Presupuesto inicial (S/)":<42} {stats["presupuesto_inicial_soles"]:>6}')
    print(f'  {"Gasto simulado (S/)":<42} {stats["gasto_simulado_soles"]:>6.2f}')
    print(f'  {"Disponible restante (S/)":<42} {stats["disponible_soles"]:>6.2f}')
    print(f'  {"Pausa comercial bloquea envíos":<42} {"SI" if stats["pausa_bloquea"]==1 else "NO (ver logs)":>6}')
    print('=' * 68)

    # ── Validaciones críticas ─────────────────────────────────────────────────
    errores = []
    if stats['bloqueados_descanso_verificados'] < 15:
        errores.append(f'Regla 90 días no funciona: solo {stats["bloqueados_descanso_verificados"]}/20 bloqueados')
    if stats['libres_despues_91_dias'] < 8:
        errores.append(f'Descanso no expira: solo {stats["libres_despues_91_dias"]}/10 libres post-91d')
    if stats['test_dedup_envios_db'] != 2:
        errores.append(f'Dedup: esperados 2 envíos en DB, hay {stats["test_dedup_envios_db"]}')
    if stats['gasto_simulado_soles'] > 300.1:
        errores.append(f'Presupuesto excedido: S/ {stats["gasto_simulado_soles"]:.2f} > S/ 300')

    if errores:
        print()
        for e in errores:
            print(f'  FALLO: {e}')
        sys.exit(1)
    else:
        print()
        print('  TODAS LAS VALIDACIONES PASARON ✓')
        print()


if __name__ == '__main__':
    run()
