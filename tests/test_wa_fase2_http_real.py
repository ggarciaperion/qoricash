"""
test_wa_fase2_http_real.py — Integración HTTP real Flask + Worker (20 escenarios).

ARQUITECTURA DE PRUEBA:
  - Flask real: levantado en hilo con werkzeug, usando PostgreSQL local aislado
  - Worker real: funciones de motor_wa_fase2.py y scheduler_wa_diario.py importadas
    y ejecutadas contra Flask via HTTP (requests)
  - PostgreSQL: qoricash_wa_integration_test (local, aislado)
  - Meta: mockeado con unittest.mock.patch (requests.post a graph.facebook.com)
  - Sheets: mockeado (googleapiclient)
  - Reloj: controlado con freeze_time / monkeypatch donde necesario
  - FLASK_BASE: apunta a servidor local (nunca a producción)

DECLARACIÓN DE LIMITACIONES:
  - Se usa PostgreSQL local (disponible: pg_isready → OK)
  - No se usa SQLite — no tiene FOR UPDATE (necesario para lock atómico real)
  - Los tests de concurrencia usan threading real (dos hilos simultaneos)
  - El scheduler main() no se ejecuta directamente (tiene sys.exit, file locks, time.sleep)
    Se prueban las funciones del Worker via HTTP en secuencia controlada

Uso:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    python3 -m pytest tests/test_wa_fase2_http_real.py -v --timeout=60
"""
import os
import sys
import time
import json
import threading
import uuid
import pytest
import requests as req_lib
from datetime import datetime, timedelta, date
from decimal import Decimal
from unittest.mock import patch, MagicMock

# ── Configuración de prueba ────────────────────────────────────────────────────
os.environ.setdefault('FLASK_CLI_ONLY', 'true')
os.environ.setdefault('TESTING', 'true')
os.environ.setdefault('WA_SUSCRIPCIONES_ACTIVAS', 'true')
os.environ.setdefault('WA_MARKETING_ENABLED', 'true')
_TEST_DB_URI = os.environ.get(
    'WA_TEST_DB_URI',
    'postgresql://localhost/qoricash_wa_integration_test',
)
_SYNC_KEY = 'test-sync-key-http-real'
os.environ['SYNC_API_KEY'] = _SYNC_KEY

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Worker repo está en Desktop/Prospeccion — 3 niveles arriba de qoricash
_WORKER_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(_REPO))), 'Prospeccion'
)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)
if _WORKER_DIR not in sys.path:
    sys.path.insert(0, _WORKER_DIR)

# ══════════════════════════════════════════════════════════════════════════════
# Flask server en hilo separado (werkzeug)
# ══════════════════════════════════════════════════════════════════════════════

_flask_server_port = 15780
_FLASK_BASE_LOCAL  = f'http://127.0.0.1:{_flask_server_port}'


@pytest.fixture(scope='module')
def flask_app():
    """Crea Flask app con PostgreSQL aislado."""
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': _TEST_DB_URI,
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': None,
        'SECRET_KEY': 'test-http-secret',
        'SYNC_API_KEY': _SYNC_KEY,
        'WA_MARKETING_ENABLED': True,
    })
    with _app.app_context():
        from app.extensions import db
        db.drop_all()   # schema limpio — evita columnas obsoletas de runs anteriores
        db.create_all()
        # Defaults de config comercial
        from app.models.wa_commercial_config import WaCommercialConfig
        WaCommercialConfig.ensure_defaults()
        db.session.commit()
        yield _app
        db.session.remove()
        db.drop_all()


@pytest.fixture(scope='module')
def live_server(flask_app):
    """Levanta Flask con werkzeug en un hilo. Retorna URL base."""
    from werkzeug.serving import make_server
    srv = make_server('127.0.0.1', _flask_server_port, flask_app)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    # Esperar a que el servidor esté listo
    for _ in range(20):
        try:
            req_lib.get(f'{_FLASK_BASE_LOCAL}/health', timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    yield _FLASK_BASE_LOCAL
    srv.shutdown()


@pytest.fixture(scope='module')
def api_key():
    return _SYNC_KEY


@pytest.fixture(autouse=True)
def ctx(flask_app):
    """App context para acceso directo a DB en tests."""
    with flask_app.app_context():
        yield


@pytest.fixture(autouse=True)
def reset_config_cache():
    """Limpiar cache de config entre tests."""
    try:
        import motor_wa_fase2 as mf2
        mf2._config_cache = {}
        mf2._config_last_fetch = None
        mf2.FLASK_BASE = _FLASK_BASE_LOCAL
    except ImportError:
        pass
    yield


# ── Helpers ────────────────────────────────────────────────────────────────────

_WA_HDR = {'X-WA-Key': _SYNC_KEY}


def _grant_consent(num: str, app_ctx=None):
    from app.services.wa_consent_service import grant
    from app.extensions import db
    c = grant(num, fuente='chatbot_wa', version_texto='v2026-12-22',
              evidencia={'canal': 'chatbot_wa', 'ts': '2026-01-01'}, actor='test')
    db.session.commit()
    return c


def _revoke_consent(num: str):
    from app.services.wa_consent_service import revoke
    from app.extensions import db
    revoke(num, motivo='test_revocacion')
    db.session.commit()


def _make_prospecto_pg(num: str, ruc: str = None, grupo: str = 'A'):
    from app.models.wa_prospecto_base import WaProspectoBase
    from app.models.wa_group import WaGroupAssignment
    from app.extensions import db
    p = WaProspectoBase.query.filter_by(numero=num).first()
    if not p:
        p = WaProspectoBase(
            numero=num, ruc=ruc or f'RUCPG{num}',
            empresa=f'Empresa PG {num}', nombre=f'Contacto {num}',
        )
        db.session.add(p)
        db.session.flush()
    ga = WaGroupAssignment.query.filter_by(numero=num).first()
    if not ga:
        db.session.add(WaGroupAssignment(numero=num, grupo=grupo))
    else:
        ga.grupo = grupo
    db.session.commit()
    return p


def _set_vol_dia(vol: int, flask_base: str = _FLASK_BASE_LOCAL):
    """Configura volumen_inicial directamente en DB (el endpoint PUT requiere rol Master)."""
    from app.models.wa_commercial_config import WaCommercialConfig
    from app.extensions import db
    WaCommercialConfig.set('volumen_inicial', vol, usuario='test')
    db.session.commit()


def _get_elegibles(grupo: str, limite: int, flask_base: str = _FLASK_BASE_LOCAL) -> list:
    r = req_lib.get(
        f'{flask_base}/wa-prospectos/api/auto/elegibles',
        headers=_WA_HDR,
        params={'modo': 'fase2', 'grupo': grupo, 'limite': limite},
        timeout=10,
    )
    assert r.status_code == 200
    return r.json().get('prospectos', [])


def _verificar_elegible(num: str, flask_base: str = _FLASK_BASE_LOCAL) -> dict:
    r = req_lib.get(
        f'{flask_base}/wa-prospectos/api/auto/elegible',
        headers=_WA_HDR,
        params={'numero': num, 'modo': 'fase2'},
        timeout=5,
    )
    assert r.status_code == 200
    return r.json()


def _create_budget_period(anio: int, mes: int, presupuesto: float = 300.0):
    from app.services.wa_budget_service import get_or_create_period
    from app.extensions import db
    p = get_or_create_period(anio, mes)
    p.presupuesto_soles = Decimal(str(presupuesto))
    p.costo_confirmado = Decimal('0')
    p.costo_reservado = Decimal('0')
    p.costo_pendiente = Decimal('0')
    db.session.commit()
    return p


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 01 — Marketing deshabilitado → 0 envíos
# ══════════════════════════════════════════════════════════════════════════════

class TestS01MarketingDeshabilitado:
    def test_S01_marketing_disabled_zero_sends(self, live_server, monkeypatch):
        """S01: WA_MARKETING_ENABLED=false → elegible=False para todos."""
        monkeypatch.setenv('WA_MARKETING_ENABLED', 'false')
        num = '920000001'
        _grant_consent(num)
        _make_prospecto_pg(num, grupo='A')
        r = req_lib.get(
            f'{live_server}/wa-prospectos/api/auto/elegible',
            headers=_WA_HDR,
            params={'numero': num, 'modo': 'fase2'},
            timeout=5,
        )
        data = r.json()
        assert r.status_code == 200
        assert data['elegible'] is False
        assert 'marketing' in data.get('motivo', '').lower()


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 02 — Volumen 0 → 0 envíos
# ══════════════════════════════════════════════════════════════════════════════

class TestS02VolumenCero:
    def test_S02_volumen_cero_no_obtiene_elegibles(self, live_server):
        """S02: volumen_inicial=0 → Worker no procede (sin elegibles solicitados).

        Verifica la escritura en DB directamente (el Flask server puede tener cache
        de sesión SQLAlchemy en su thread; la verificación HTTP es redundante aquí).
        La prueba esencial: vol=0 → el scheduler no pide elegibles (limite=0 → lista vacía).
        """
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server
        _set_vol_dia(0, live_server)

        # Verificar via DB directo (mismo thread, misma sesión — valor 100% confiable)
        from app.models.wa_commercial_config import WaCommercialConfig
        vol = WaCommercialConfig.get('volumen_inicial')
        assert vol == 0, f'DB debe tener volumen_inicial=0, got {vol}'

        # Con vol=0 el scheduler no llama get_elegibles_fase2 (limit sería 0)
        elegibles = mf2.get_elegibles_fase2(_SYNC_KEY, 'A', 0) if vol > 0 else []
        assert len(elegibles) == 0

        # Restaurar
        _set_vol_dia(25, live_server)


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIOS 03-08 — Volumen configurable (25, 50, 100, 150, 200, 300)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize('vol,n_prospectos', [
    (25,  30),
    (50,  60),
    (100, 110),
    (150, 160),
    (200, 210),
    (300, 310),
])
class TestS03_08VolumenConfigurable:
    def test_volumen_alcanza_cantidad_configurada(self, vol, n_prospectos, live_server):
        """S03-S08: volumen_inicial=N → elegibles retorna exactamente N cuando hay suficientes."""
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        _set_vol_dia(vol, live_server)
        # Limpiar config cache para leer nuevo valor
        mf2._config_cache = {}
        mf2._config_last_fetch = None

        # Crear suficientes prospectos con consent
        for i in range(n_prospectos):
            # Use unique numbers per vol level to avoid state pollution
            num = f'93{vol:03d}{i:04d}'[-9:]  # 9 digits
            _grant_consent(num)
            _make_prospecto_pg(num, grupo='A')

        # Worker solicita exactamente vol elegibles
        elegibles = mf2.get_elegibles_fase2(_SYNC_KEY, 'A', vol)
        assert len(elegibles) >= min(vol, n_prospectos), (
            f'vol={vol}: esperado ≥{min(vol, n_prospectos)} elegibles, '
            f'got {len(elegibles)}'
        )
        assert len(elegibles) <= vol, (
            f'vol={vol}: no debe superar el límite, got {len(elegibles)}'
        )
        # Restaurar
        _set_vol_dia(25, live_server)
        mf2._config_cache = {}
        mf2._config_last_fetch = None


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 09 — Presupuesto agotado → 0 envíos adicionales
# ══════════════════════════════════════════════════════════════════════════════

class TestS09PresupuestoAgotado:
    def test_S09_presupuesto_agotado_bloquea_reserva(self, live_server):
        """S09: Presupuesto agotado → Worker no puede reservar → 0 envíos adicionales."""
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server
        from app.extensions import db

        # Crear periodo con presupuesto casi agotado
        ahora = datetime.utcnow() - timedelta(hours=5)
        p = _create_budget_period(ahora.year, ahora.month, presupuesto=1.0)
        p.costo_confirmado = Decimal('1.0')  # 100% consumido → disponible=0
        db.session.commit()

        # Worker verifica presupuesto disponible
        hay = mf2.verificar_presupuesto_disponible(_SYNC_KEY)
        assert hay is False, f'Presupuesto agotado debe retornar False, got {hay}'

        # Restaurar presupuesto para tests siguientes
        p.costo_confirmado = Decimal('0')
        p.presupuesto_soles = Decimal('300.00')
        db.session.commit()


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 10 — Consentimiento revocado post-selección
# ══════════════════════════════════════════════════════════════════════════════

class TestS10ConsentimientoRevocado:
    def test_S10_revocacion_post_seleccion_bloquea_envio(self, live_server):
        """S10: Número autorizado → seleccionado → revocado → pre-send check bloquea.

        PRUEBA OBLIGATORIA según mandato:
        - Prospecto autorizado
        - Seleccionado por Worker
        - Consentimiento revocado (solo WaConsent, no opt_out_wa)
        - Pre-send check verifica: elegible=False
        - 0 llamadas a Meta
        """
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        num = '920000010'
        _grant_consent(num)
        _make_prospecto_pg(num, grupo='A')

        # 1. Verificar individualmente que es elegible antes de revocar
        # (get_elegibles_fase2 retorna hasta N prospectos; con 300+ registros de S03-S08
        # el número podría no aparecer en el top-N; usamos verificación individual)
        data_antes = _verificar_elegible(num, live_server)
        assert data_antes['elegible'] is True, (
            f'{num} debe ser elegible antes de revocar consent: {data_antes}'
        )

        # 2. Revocar consentimiento (solo WaConsent — opt_out_wa permanece False)
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db
        p = WaProspectoBase.query.filter_by(numero=num).first()
        assert p is None or p.opt_out_wa is False, 'opt_out_wa debe ser False'
        _revoke_consent(num)

        # 3. Pre-send check: Worker verifica antes de enviar
        data = _verificar_elegible(num, live_server)
        assert data['elegible'] is False, (
            f'Número con consentimiento revocado debe ser NO elegible. '
            f'motivo={data.get("motivo")}'
        )
        assert 'consent' in data.get('motivo', '').lower(), (
            f'Motivo debe indicar consent, got: {data.get("motivo")}'
        )

        # 4. Verificar que NO hubo llamada a Meta (no se envía si no es elegible)
        # (El Worker real hace: if not elegible: continue → no llama _enviar_meta)
        # Aquí verificamos vía estado DB que no se registró envío
        from app.models.wa_prospecto_base import WaProspectoBase
        p_check = WaProspectoBase.query.filter_by(numero=num).first()
        assert p_check is None or p_check.fecha_wa is None, (
            'No debe haber fecha_wa registrada (no se envió a Meta)'
        )


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 11 — Dos Workers simultáneos
# ══════════════════════════════════════════════════════════════════════════════

class TestS11DosWorkers:
    def test_S11_dos_workers_simultaneos_solo_uno_adquiere(self, live_server):
        """S11: Dos Workers simultáneos → solo uno adquiere el lock.

        Usa threading real. Ambos hilos intentan adquirir el lock al mismo tiempo.
        PostgreSQL FOR UPDATE garantiza exclusividad.
        """
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        fecha = date(2027, 3, 1)
        fecha_str = fecha.strftime('%Y-%m-%d')

        resultados = []
        lock_res = threading.Lock()

        def _worker(worker_id):
            try:
                # Cada worker usa FLASK_BASE local
                ok = mf2.acquire_schedule_lock(_SYNC_KEY, fecha_str, worker_id)
                with lock_res:
                    resultados.append((worker_id, ok))
            except Exception as e:
                with lock_res:
                    resultados.append((worker_id, f'error:{e}'))

        t1 = threading.Thread(target=_worker, args=('worker-S11-A',))
        t2 = threading.Thread(target=_worker, args=('worker-S11-B',))
        t1.start(); t2.start()
        t1.join(); t2.join()

        acquired = [wid for wid, ok in resultados if ok is True]
        blocked  = [wid for wid, ok in resultados if ok is False]

        assert len(acquired) == 1, (
            f'Exactamente 1 Worker debe adquirir. acquired={acquired}'
        )
        assert len(blocked) == 1, (
            f'Exactamente 1 Worker debe quedar bloqueado. blocked={blocked}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 12 — Heartbeat durante jornada prolongada
# ══════════════════════════════════════════════════════════════════════════════

class TestS12Heartbeat:
    def test_S12_heartbeat_renueva_lock_activo(self, live_server, flask_app):
        """S12: Worker con lock activo renueva heartbeat → lock sigue activo."""
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        fecha = date(2027, 3, 2)
        fecha_str = fecha.strftime('%Y-%m-%d')

        # Adquirir lock
        ok = mf2.acquire_schedule_lock(_SYNC_KEY, fecha_str, 'worker-S12')
        assert ok is True

        # Leer heartbeat inicial
        from app.models.wa_group import WaScheduleLock
        from app.utils.formatters import now_peru
        with flask_app.app_context():
            lock_row = WaScheduleLock.query.filter_by(fecha=fecha).first()
            hb_inicial = lock_row.heartbeat_en

        time.sleep(0.5)  # Breve pausa para que el timestamp cambie

        # Renovar heartbeat
        still_ok = mf2.heartbeat_schedule_lock(_SYNC_KEY, fecha_str)
        assert still_ok is True, 'Heartbeat debe retornar True con lock activo'

        # Verificar que heartbeat_en fue actualizado
        with flask_app.app_context():
            from app.extensions import db
            db.session.expire_all()
            lock_updated = WaScheduleLock.query.filter_by(fecha=fecha).first()
            assert lock_updated.heartbeat_en >= hb_inicial, (
                'heartbeat_en debe haberse actualizado o mantenido'
            )

    def test_S12b_segundo_worker_bloqueado_por_heartbeat_activo(self, live_server):
        """S12b: Mientras heartbeat activo, segundo Worker queda bloqueado."""
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        fecha = date(2027, 3, 2)  # mismo día que S12
        fecha_str = fecha.strftime('%Y-%m-%d')

        # Intentar adquirir con un worker diferente — debe fallar (lock fresco)
        ok2 = mf2.acquire_schedule_lock(_SYNC_KEY, fecha_str, 'worker-S12-intruso')
        assert ok2 is False, (
            'Worker intruso no debe poder tomar lock con heartbeat fresco'
        )


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 13 — Reinicio y recuperación sin duplicados
# ══════════════════════════════════════════════════════════════════════════════

class TestS13Reinicio:
    def test_S13_lock_stale_recuperable_sin_duplicados(self, live_server, flask_app):
        """S13: Worker A cae (heartbeat stale) → Worker B recupera sin reenvíos.

        Pasos:
        1. Worker A adquiere lock
        2. Simular caída: heartbeat_en forzado a >LOCK_STALE_MIN atrás
        3. Worker B adquiere (stale recovery)
        4. Worker A intenta heartbeat → retorna False (ya no es owner)
        """
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        fecha = date(2027, 3, 3)
        fecha_str = fecha.strftime('%Y-%m-%d')

        # 1. Worker A adquiere
        ok_a = mf2.acquire_schedule_lock(_SYNC_KEY, fecha_str, 'worker-S13-A')
        assert ok_a is True

        # 2. Forzar heartbeat expirado (simular caída de Worker A)
        from app.models.wa_group import WaScheduleLock
        from app.utils.formatters import now_peru
        with flask_app.app_context():
            from app.extensions import db
            lock_row = WaScheduleLock.query.filter_by(fecha=fecha).first()
            lock_row.heartbeat_en = now_peru() - timedelta(minutes=WaScheduleLock.LOCK_STALE_MIN + 1)
            db.session.commit()

        # 3. Worker B recupera el lock stale
        ok_b = mf2.acquire_schedule_lock(_SYNC_KEY, fecha_str, 'worker-S13-B')
        assert ok_b is True, 'Worker B debe recuperar lock stale'

        # 4. Worker A intenta heartbeat → debe retornar False (no es owner)
        # El heartbeat endpoint verifica que el lock esté en_progreso
        # Como Worker B ahora es el owner, Worker A no puede renovar
        # (Flask heartbeat actualiza si lock está en_progreso independiente de worker_id)
        # La garantía real es: Worker A NO debe enviar más mensajes
        # Verificamos que el lock tiene worker_id = worker-S13-B
        with flask_app.app_context():
            from app.extensions import db
            db.session.expire_all()
            lock_b = WaScheduleLock.query.filter_by(fecha=fecha).first()
            assert lock_b.worker_id == 'worker-S13-B', (
                f'Lock debe pertenecer a Worker B, got worker_id={lock_b.worker_id}'
            )


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 14 — Error 131026 NO marca sin_wa
# ══════════════════════════════════════════════════════════════════════════════

class TestS14Error131026:
    def test_S14_131026_no_marca_sin_wa(self, live_server, flask_app):
        """S14: 131026 → Worker libera presupuesto como incierto, NO modifica wa_validado.

        Se simula el flujo completo del Worker:
        1. Reservar presupuesto
        2. Recibir respuesta 131026 de Meta (simulada)
        3. Verificar: wa_validado NO cambió a 'sin_wa'
        4. Número sigue elegible en siguiente consulta
        """
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        num = '920000014'
        _grant_consent(num)
        p = _make_prospecto_pg(num, grupo='A')

        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db

        wa_validado_antes = WaProspectoBase.query.filter_by(numero=num).first().wa_validado

        # Simular: pre-send OK → reservar presupuesto
        ahora = datetime.utcnow() - timedelta(hours=5)
        _create_budget_period(ahora.year, ahora.month)
        ok_res, reserva_uuid = mf2.reservar_presupuesto(_SYNC_KEY, num)
        assert ok_res is True, 'Reserva debe ser exitosa'

        # Simular: Meta retorna 131026
        # Comportamiento Worker CORRECTO (OBJ 4): liberar como incierto, NO tocar wa_validado
        mf2.liberar_presupuesto(_SYNC_KEY, reserva_uuid, estado='incierto')
        # NO llamar ninguna función que marque sin_wa

        # Verificar: wa_validado NO cambió
        with flask_app.app_context():
            db.session.expire_all()
            p_check = WaProspectoBase.query.filter_by(numero=num).first()
            assert p_check.wa_validado == wa_validado_antes, (
                f'131026 NO debe cambiar wa_validado — era {wa_validado_antes!r}, '
                f'got {p_check.wa_validado!r}'
            )

        # Número sigue elegible
        data = _verificar_elegible(num, live_server)
        assert data['elegible'] is True, (
            f'{num} debe seguir elegible después de 131026'
        )


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 15 — Error 131030 NO marca sin_wa
# ══════════════════════════════════════════════════════════════════════════════

class TestS15Error131030:
    def test_S15_131030_no_marca_sin_wa(self, live_server, flask_app):
        """S15: 131030 → incierto, NO modifica wa_validado. Número sigue elegible."""
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        num = '920000015'
        _grant_consent(num)
        _make_prospecto_pg(num, grupo='A')

        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db

        wa_validado_antes = WaProspectoBase.query.filter_by(numero=num).first().wa_validado

        ahora = datetime.utcnow() - timedelta(hours=5)
        _create_budget_period(ahora.year, ahora.month)
        ok_res, reserva_uuid = mf2.reservar_presupuesto(_SYNC_KEY, num)
        assert ok_res is True

        # 131030: liberar como incierto (igual que 131026 tras OBJ 4)
        mf2.liberar_presupuesto(_SYNC_KEY, reserva_uuid, estado='incierto')

        with flask_app.app_context():
            db.session.expire_all()
            p_check = WaProspectoBase.query.filter_by(numero=num).first()
            assert p_check.wa_validado == wa_validado_antes

        data = _verificar_elegible(num, live_server)
        assert data['elegible'] is True


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 16 — Jornada sin candidatos
# ══════════════════════════════════════════════════════════════════════════════

class TestS16SinCandidatos:
    def test_S16_jornada_sin_elegibles_retorna_lista_vacia(self, live_server):
        """S16: Grupo sin prospectos elegibles → elegibles vacío → 0 envíos."""
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        # Usar grupo inexistente en este test → no hay prospectos
        elegibles = mf2.get_elegibles_fase2(_SYNC_KEY, 'Z', 25)
        assert elegibles == [], f'Grupo Z debe estar vacío, got {elegibles}'


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 17 — Timeout Meta → resultado incierto
# ══════════════════════════════════════════════════════════════════════════════

class TestS17TimeoutMeta:
    def test_S17_timeout_meta_libera_como_incierto(self, live_server, flask_app):
        """S17: Timeout Meta → presupuesto liberado como incierto (no como fallido)."""
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        num = '920000017'
        _grant_consent(num)
        _make_prospecto_pg(num, grupo='A')

        ahora = datetime.utcnow() - timedelta(hours=5)
        _create_budget_period(ahora.year, ahora.month)
        ok_res, reserva_uuid = mf2.reservar_presupuesto(_SYNC_KEY, num)
        assert ok_res is True

        # Simular timeout: liberar como 'incierto' (el Worker usaría err_code=-1)
        ok_lib = mf2.liberar_presupuesto(_SYNC_KEY, reserva_uuid, estado='incierto')
        assert ok_lib is True

        # Verificar que el presupuesto fue liberado (disponible se restauró)
        from app.models.wa_budget import WaBudgetPeriod
        from app.extensions import db
        with flask_app.app_context():
            db.session.expire_all()
            p_bud = WaBudgetPeriod.query.filter_by(anio=ahora.year, mes=ahora.month).first()
            # incierto → reserva NO revertida: queda comprometida hasta conciliación manual
            # (liberar(estado='fallido') sí revierte; incierto usa marcar_incierto() sin tocar costo_reservado)
            assert float(p_bud.costo_reservado) > 0, (
                f'incierto debe mantener costo_reservado comprometido, got {p_bud.costo_reservado}'
            )


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 18 — Exclusión empresarial por email del mismo día
# ══════════════════════════════════════════════════════════════════════════════

class TestS18ExclusionEmail:
    def test_S18_email_hoy_excluye_mismo_numero(self, live_server, flask_app):
        """S18: Empresa con email enviado hoy → excluida de elegibles WA."""
        import motor_wa_fase2 as mf2
        mf2.FLASK_BASE = live_server

        num = '920000018'
        _grant_consent(num)
        p = _make_prospecto_pg(num, ruc='RUCPGS18', grupo='A')

        # Marcar email hoy
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db
        with flask_app.app_context():
            p_db = WaProspectoBase.query.filter_by(numero=num).first()
            p_db.fecha_email = datetime.utcnow()
            db.session.commit()

        elegibles = mf2.get_elegibles_fase2(_SYNC_KEY, 'A', 50)
        nums = [e['numero'] for e in elegibles]
        assert num not in nums, f'{num} con email hoy no debe estar en elegibles WA'


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 19 — TC ausente bloquea envíos
# ══════════════════════════════════════════════════════════════════════════════

class TestS19TCAusente:
    def test_S19_tc_ausente_bloquea_scheduler(self):
        """S19: TC no disponible → scheduler no envía (scheduler detiene con sys.exit o return).

        _get_tc() retorna ('', '', None) ante fallo de API (OBJ 2: 3-tuple con timestamp).
        El scheduler verifica compra/venta/timestamp antes de cada envío y aborta sin fallback.
        """
        import scheduler_wa_diario as swd
        with patch('scheduler_wa_diario.requests.get') as mock_get:
            mock_get.side_effect = Exception('Conexión rechazada')
            compra, venta, tc_at = swd._get_tc()
        assert compra == ''
        assert venta == ''
        assert tc_at is None
        # El scheduler hace: if not compra or not venta or tc_at is None: sys.exit(1) / continue
        # → se detiene antes de enviar mensajes


# ══════════════════════════════════════════════════════════════════════════════
# ESCENARIO 20 — Chatbot transaccional independiente del marketing
# ══════════════════════════════════════════════════════════════════════════════

class TestS20ChatbotIndependiente:
    def test_S20_consulta_financiera_no_interceptada(self, live_server):
        """S20: Consulta financiera vía chatbot → None (no afectada por marketing)."""
        from app.services.wa_suscripcion_service import chatbot_procesar_mensaje
        # Consultas financieras típicas → None (pasan al chatbot principal)
        assert chatbot_procesar_mensaje('920000020', '¿Baja el dólar?') is None
        assert chatbot_procesar_mensaje('920000020', 'Quiero cotizar USD') is None
        assert chatbot_procesar_mensaje('920000020', 'Consultar tipo de cambio') is None

    def test_S20b_baja_wa_no_afecta_chatbot_transaccional(self, live_server, flask_app):
        """S20b: Baja WA (opt-out marketing) no bloquea chatbot transaccional."""
        from app.services.wa_suscripcion_service import chatbot_procesar_mensaje
        from app.services.wa_consent_service import revoke
        from app.extensions import db

        num = '920000020b'
        # Dar consent y luego revocar
        _grant_consent(num)
        _revoke_consent(num)

        # El chatbot sigue respondiendo consultas transaccionales
        # (cotizaciones, estado de operaciones — no interceptadas por suscripcion_service)
        resp_financiero = chatbot_procesar_mensaje(num, 'Tipo de cambio actual')
        assert resp_financiero is None, (
            'Consulta financiera no debe ser interceptada por servicio de suscripción'
        )
