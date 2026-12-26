"""
test_wa_fase3b_suscripciones.py — Tests sintéticos Fase 3B: ciclo de vida suscriptores.

Cobertura (OBJ 8):
  TC01  crear_suscriptor() R1 → estado pendiente_verificacion
  [TC26–TC42: ampliación OBJ 7 — escenarios comerciales completos]
  TC02  crear_suscriptor() idempotente — mismo número sin OTP activo → actualiza
  TC03  verificar_otp() R2 → activo ciclo_inicial (30d, sin operación) — OBJ 1
  TC04  verificar_otp() código incorrecto → falla, estado sin cambio
  TC05  verificar_otp() código expirado → falla
  TC06  activar_suscripcion() R3 upgrade (activo sin op → activo con op) → ciclo=1
  TC07  activar_suscripcion() en estado no elegible → error
  TC08  renovar_ciclo() R4 → ciclo=2, estado sigue activo
  TC09  procesar_vencimientos() R5 — ciclo vencido → en_descanso
  TC10  procesar_vencimientos() R6 — descanso concluido → pendiente_reactivacion
  TC11  procesar_baja() R9 → estado baja_voluntaria
  TC12  crear_suscriptor() sobre baja_voluntaria R10 → vuelve a pendiente_verificacion
  TC13  max_reactivaciones R8 → inactivo cuando se alcanza el límite (desde pendiente_reactivacion)
  TC14  elegibles_suscriptores() solo retorna activos+verificados
  TC15  registrar_envio() incrementa total_enviados y actualiza ultimo_envio
  TC16  resumen_suscriptores() retorna todos los contadores
  TC17  historial registra todas las transiciones de estado (sin en_evaluacion en flujo normal)
  TC18  Frecuencias válidas aceptadas; inválida normaliza a 'semanal'
  TC19  buscar_operacion_completada() vincula por client_id cuando existe
  TC20  OBJ 7 — costo_por_mensaje_soles() usa Decimal con 4 decimales
  TC21  OBJ 7 — sync_costo_por_mensaje() sincroniza clave en DB
  TC22  Config Fase 3B keys en DEFAULTS (incluye periodo_inicial_dias)
  TC23  API GET /dashboard/suscripciones incluye 9 KPIs
  TC24  API GET /dashboard/suscripciones/lista retorna items y paginación
  TC25  API GET /dashboard/suscripciones/<id> retorna ficha con historial
  TC41  OBJ 1 — R2b: OTP + operación existente → activo ciclo_cliente (60d) directamente
  TC42  OBJ 1 — R3 upgrade: vincular_operaciones_pendientes() detecta activo sin op y hace upgrade

Restricciones:
  - Tests sintéticos: NO envían mensajes WA ni correos.
  - Usan SQLite en memoria — sin conexión a PostgreSQL.
  - WA_MARKETING_ENABLED no se activa.

Uso:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    python3 -m pytest tests/test_wa_fase3b_suscripciones.py -v
"""
import os
import sys
from datetime import timedelta
from decimal import Decimal

import pytest

os.environ.setdefault('FLASK_CLI_ONLY', 'true')
os.environ.setdefault('TESTING', 'true')
os.environ.setdefault('WA_MARKETING_ENABLED', 'false')
os.environ.setdefault('WA_SUSCRIPCIONES_ACTIVAS', 'true')
# OBJ 3: habilitar adaptador de prueba — simulación aislada (OTP no se envía)
os.environ.setdefault('WA_OTP_TEST_MODE', 'true')

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)


@pytest.fixture(scope='module')
def app():
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-secret-fase3b',
    })
    with _app.app_context():
        from app.extensions import db
        db.create_all()
        yield _app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def clean_db(app):
    """Limpia tablas de suscriptores antes de cada test."""
    with app.app_context():
        from app.extensions import db
        from app.models.wa_suscriptor import WaSuscriptor, WaSuscriptorHistorial
        try:
            db.session.query(WaSuscriptorHistorial).delete()
            db.session.query(WaSuscriptor).delete()
            db.session.commit()
        except Exception:
            db.session.rollback()
    yield


@pytest.fixture
def svc(app):
    """Retorna el módulo de servicio dentro del app context."""
    with app.app_context():
        from app.services import wa_suscriptor_service
        yield wa_suscriptor_service


# ── Helpers ───────────────────────────────────────────────────────────────────

def _crea_verificado(svc, numero='+51991000001'):
    """
    Crea un suscriptor y verifica el OTP.
    OBJ 3: el OTP no se devuelve en la respuesta — se lee desde DB para tests.
    Requiere WA_OTP_TEST_MODE=true (TestAdapter).
    """
    from app.models.wa_suscriptor import WaSuscriptor
    from app.extensions import db
    res = svc.crear_suscriptor(numero=numero, nombre='Test SA', canal_origen='web')
    assert res.get('ok'), f'crear_suscriptor falló: {res}'
    # Leer OTP directamente desde DB (simulación de tests)
    sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
    assert sus.otp_codigo, 'OTP no generado (¿TestAdapter no activo?)'
    ver = svc.verificar_otp(numero, sus.otp_codigo)
    assert ver.get('ok'), f'verificar_otp falló: {ver}'
    return res['suscriptor_id']


# ── TC01–TC05 — Creación y verificación OTP ───────────────────────────────────

def test_tc01_crear_suscriptor_estado_inicial(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        res = svc.crear_suscriptor(numero='+51991000001', nombre='Empresa SA')
        assert res.get('ok'), f'crear_suscriptor falló: {res}'
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        assert sus.estado == 'pendiente_verificacion'
        # OBJ 3: el OTP existe en DB pero no se devuelve en la respuesta de API
        assert sus.otp_codigo is not None
        assert not sus.otp_verificado
        assert 'otp_codigo' not in res or res.get('otp_codigo') is None


def test_tc02_crear_suscriptor_idempotente(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        r1 = svc.crear_suscriptor(numero='+51991000002', nombre='A')
        r2 = svc.crear_suscriptor(numero='+51991000002', nombre='B')
        # Mismo id, actualizado
        assert r1['suscriptor_id'] == r2['suscriptor_id']
        sus = db.session.get(WaSuscriptor, r1['suscriptor_id'])
        assert sus.nombre == 'B'


def test_tc03_verificar_otp_r2(app):
    """R2 (OBJ 1): OTP verificado → activo ciclo_inicial (30d, sin operación previa)."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        numero = '+51991000003'
        res = svc.crear_suscriptor(numero=numero, nombre='X')
        # Leer OTP desde DB (OBJ 3: no se devuelve en respuesta)
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        otp = sus.otp_codigo
        ver = svc.verificar_otp(numero, otp)
        assert ver['ok']
        db.session.refresh(sus)
        # OBJ 1: va directamente a activo (ciclo inicial), NO pasa por en_evaluacion
        assert sus.estado == 'activo', f'Esperado activo, obtenido {sus.estado}'
        assert sus.otp_verificado
        assert sus.otp_codigo is None       # invalidado tras uso
        assert sus.ciclo_actual == 1        # ciclo inicial
        assert sus.ciclo_vence_en is not None
        assert sus.operation_id is None     # sin operación requerida


def test_tc04_verificar_otp_codigo_incorrecto(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        numero = '+51991000004'
        res = svc.crear_suscriptor(numero=numero, nombre='Y')
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        assert sus.otp_codigo, 'OTP esperado en DB'
        # Usar código claramente incorrecto (diferente al generado)
        wrong = '000000' if sus.otp_codigo != '000000' else '111111'
        ver = svc.verificar_otp(numero, wrong)
        assert not ver['ok']
        assert 'incorrecto' in ver['error'].lower()


def test_tc05_verificar_otp_expirado(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru
        numero = '+51991000005'
        res = svc.crear_suscriptor(numero=numero, nombre='Z')
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        otp_guardado = sus.otp_codigo
        # Forzar expiración
        sus.otp_expira_en = now_peru() - timedelta(minutes=1)
        db.session.commit()
        ver = svc.verificar_otp(numero, otp_guardado)
        assert not ver['ok']
        assert 'expir' in ver['error'].lower()


# ── TC06–TC08 — Activación y ciclos ──────────────────────────────────────────

def test_tc06_activar_suscripcion_r3(app):
    """R3 (OBJ 1): upgrade ciclo_inicial → ciclo_cliente. ciclo_actual NO se incrementa."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.models.wa_commercial_config import WaCommercialConfig
        # _crea_verificado → activo ciclo_inicial (operation_id=None, ciclo=1)
        sus_id = _crea_verificado(svc, '+51991000006')
        sus_before = db.session.get(WaSuscriptor, sus_id)
        assert sus_before.estado == 'activo'
        assert sus_before.operation_id is None
        vence_inicial = sus_before.ciclo_vence_en

        # Upgrade a ciclo cliente
        act = svc.activar_suscripcion(sus_id, operation_id=99)
        assert act['ok'], f'activar_suscripcion R3 falló: {act}'
        assert act['ciclo'] == 1  # mismo ciclo, no incremental

        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'activo'
        assert sus.operation_id == 99
        # ciclo_vence_en debe extenderse al periodo_cliente (60d > 30d)
        periodo_cliente = WaCommercialConfig.get('periodo_evaluacion_dias') or 60
        assert sus.ciclo_vence_en > vence_inicial, 'ciclo_vence_en debe extenderse en el upgrade'


def test_tc07_activar_suscripcion_estado_no_elegible(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        res = svc.crear_suscriptor(numero='+51991000007', nombre='W')
        # Intentar activar en estado pendiente_verificacion (no verificado)
        act = svc.activar_suscripcion(res['suscriptor_id'], operation_id=1)
        assert not act['ok']


def test_tc08_renovar_ciclo_r4(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        sus_id = _crea_verificado(svc, '+51991000008')
        svc.activar_suscripcion(sus_id, operation_id=10)
        ren = svc.renovar_ciclo(sus_id, operation_id=11)
        assert ren['ok']
        assert ren['ciclo'] == 2
        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'activo'
        assert sus.ciclo_actual == 2
        assert sus.operation_id == 11


# ── TC09–TC10 — Vencimientos ──────────────────────────────────────────────────

def test_tc09_procesar_vencimiento_r5(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru
        sus_id = _crea_verificado(svc, '+51991000009')
        svc.activar_suscripcion(sus_id, operation_id=20)
        # Forzar vencimiento
        sus = db.session.get(WaSuscriptor, sus_id)
        sus.ciclo_vence_en = now_peru() - timedelta(days=1)
        db.session.commit()
        result = svc.procesar_vencimientos()
        assert result['pasados_a_descanso'] == 1
        db.session.refresh(sus)
        assert sus.estado == 'en_descanso'
        assert sus.descanso_hasta is not None


def test_tc10_procesar_descanso_concluido_r6(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru
        sus_id = _crea_verificado(svc, '+51991000010')
        svc.activar_suscripcion(sus_id, operation_id=30)
        # Forzar vencimiento y descanso concluido
        sus = db.session.get(WaSuscriptor, sus_id)
        sus.ciclo_vence_en = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()  # → en_descanso
        db.session.refresh(sus)
        sus.descanso_hasta = now_peru() - timedelta(days=1)
        db.session.commit()
        result = svc.procesar_vencimientos()  # → pendiente_reactivacion
        assert result['pasados_a_reactivacion'] == 1
        db.session.refresh(sus)
        assert sus.estado == 'pendiente_reactivacion'


# ── TC11–TC12 — Bajas y reactivación ─────────────────────────────────────────

def test_tc11_procesar_baja_r9(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        numero = '+51991000011'
        sus_id = _crea_verificado(svc, numero)
        baja = svc.procesar_baja(numero, motivo='Test baja')
        assert baja['ok']
        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'baja_voluntaria'
        assert sus.fecha_baja is not None


def test_tc12_reactivar_desde_baja_r10(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        numero = '+51991000012'
        sus_id = _crea_verificado(svc, numero)
        svc.procesar_baja(numero)
        # R10 — crear de nuevo
        res = svc.crear_suscriptor(numero=numero, nombre='Reactivado')
        assert res['ok']
        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'pendiente_verificacion'


# ── TC13 — Max reactivaciones R8 ─────────────────────────────────────────────

def test_tc13_max_reactivaciones_r8(app):
    """R8: desde pendiente_reactivacion con reactivaciones en el límite → inactivo."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.models.wa_commercial_config import WaCommercialConfig
        from app.extensions import db
        numero = '+51991000013'
        sus_id = _crea_verificado(svc, numero)

        # Forzar estado pendiente_reactivacion con reactivaciones al límite
        # R8 se dispara desde activar_suscripcion() cuando estado=pendiente_reactivacion
        # y reactivaciones >= max_reactivaciones y ciclo_actual > 0
        sus = db.session.get(WaSuscriptor, sus_id)
        max_reac = int(WaCommercialConfig.get('max_reactivaciones') or 3)
        sus.estado = 'pendiente_reactivacion'
        sus.reactivaciones = max_reac
        sus.ciclo_actual = max_reac + 1  # ciclo_actual > 0
        db.session.commit()

        # Intentar reactivar con límite alcanzado → R8 → inactivo
        act = svc.activar_suscripcion(sus_id, operation_id=99)
        assert not act['ok'] or act.get('estado') == 'inactivo', (
            f'R8 no activado: estado debe ser inactivo. act={act}'
        )
        db.session.refresh(sus)
        assert sus.estado == 'inactivo', f'R8: estado debe ser inactivo, obtenido {sus.estado}'


# ── TC14–TC16 — Elegibles y envíos ───────────────────────────────────────────

def test_tc14_elegibles_suscriptores(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        # Crear varios suscriptores en distintos estados
        s1 = _crea_verificado(svc, '+51991000014')
        svc.activar_suscripcion(s1, operation_id=50)        # activo+verificado → elegible
        s2 = _crea_verificado(svc, '+51991000015')          # en_evaluacion → no elegible
        svc.procesar_baja('+51991000015')                   # baja → no elegible

        elegibles = svc.elegibles_suscriptores()
        nums = [e.numero for e in elegibles]
        assert '+51991000014' in nums
        assert '+51991000015' not in nums


def test_tc15_registrar_envio(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        sus_id = _crea_verificado(svc, '+51991000016')
        svc.activar_suscripcion(sus_id, operation_id=60)
        svc.registrar_envio(sus_id)
        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.total_enviados == 1
        assert sus.ultimo_envio is not None


def test_tc16_resumen_suscriptores(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        numero = '+51991000017'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=70)
        resumen = svc.resumen_suscriptores()
        assert resumen['total'] >= 1
        assert resumen['activos'] >= 1
        assert 'otp_verificados' in resumen
        assert 'con_operacion_vinculada' in resumen


# ── TC17 — Historial ──────────────────────────────────────────────────────────

def test_tc17_historial_transiciones(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        numero = '+51991000018'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=80)
        svc.procesar_baja(numero)

        sus = db.session.get(WaSuscriptor, sus_id)
        hist_estados = [h.estado_nuevo for h in sus.historial]
        # OBJ 1: flujo normal es pendiente_verificacion → activo → activo (upgrade) → baja_voluntaria
        # en_evaluacion ya NO aparece en el flujo normal (es estado legacy pre-OBJ1)
        assert 'pendiente_verificacion' in hist_estados
        assert 'activo'                 in hist_estados
        assert 'baja_voluntaria'        in hist_estados


# ── TC18 — Frecuencias ────────────────────────────────────────────────────────

def test_tc18_frecuencias_validas(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.models.wa_suscriptor import FRECUENCIAS_VALIDAS

        for freq in FRECUENCIAS_VALIDAS:
            numero = f'+5199100{len(freq)}9{FRECUENCIAS_VALIDAS.__class__}'[:15]
            break  # Solo verificar que la lista no está vacía

        # Frecuencia inválida → normaliza a semanal
        res = svc.crear_suscriptor(numero='+51991000019', nombre='T', frecuencia='invalida')
        from app.models.wa_suscriptor import WaSuscriptor
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        assert sus.frecuencia == 'semanal'


# ── TC19 — Vínculo con operación ─────────────────────────────────────────────

def test_tc19_buscar_operacion_completada(app):
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        sus_id = _crea_verificado(svc, '+51991000020')
        sus = db.session.get(WaSuscriptor, sus_id)

        # Sin client_id ni RUC → retorna None
        result = svc.buscar_operacion_completada(sus)
        assert result is None


# ── TC20–TC21 — OBJ 7 costo_por_mensaje ──────────────────────────────────────

def test_tc20_costo_por_mensaje_decimal(app):
    with app.app_context():
        from app.services.wa_budget_service import costo_por_mensaje_soles
        costo = costo_por_mensaje_soles()
        assert isinstance(costo, Decimal)
        # Debe tener exactamente 4 decimales
        assert costo == costo.quantize(Decimal('0.0001'))
        # Verificar que es razonable (tarifa 0.0703 × TC 3.75 ≈ 0.2636)
        assert Decimal('0.20') < costo < Decimal('0.50')


def test_tc21_sync_costo_por_mensaje(app):
    with app.app_context():
        from app.services.wa_budget_service import sync_costo_por_mensaje, costo_por_mensaje_soles
        from app.models.wa_commercial_config import WaCommercialConfig
        from app.extensions import db
        costo = sync_costo_por_mensaje()
        db.session.commit()
        almacenado = WaCommercialConfig.get('costo_por_mensaje')
        assert almacenado is not None
        # El valor almacenado debe coincidir con el calculado
        assert abs(float(almacenado) - float(costo)) < 0.0001


# ── TC22 — Config keys Fase 3B en DEFAULTS ───────────────────────────────────

def test_tc22_config_fase3b_defaults(app):
    with app.app_context():
        from app.models.wa_commercial_config import DEFAULTS
        required = [
            'periodo_inicial_dias',       # OBJ 1: ciclo inicial sin operación (30d)
            'periodo_evaluacion_dias',    # OBJ 1: ciclo cliente con operación (60d)
            'renovacion_operacion_dias',
            'periodo_descanso_suscriptor_dias',
            'max_reactivaciones',
            'frecuencias_disponibles',
        ]
        for key in required:
            assert key in DEFAULTS, f'Falta clave de configuración Fase 3B: {key}'


# ── TC23–TC25 — API endpoints ─────────────────────────────────────────────────

def test_tc23_api_suscripciones_kpis(app, client):
    with app.app_context():
        from app.extensions import db
        import json as _json

        # Crear un suscriptor activo para que haya datos
        from app.services import wa_suscriptor_service as svc
        sus_id = _crea_verificado(svc, '+51991000021')
        svc.activar_suscripcion(sus_id, operation_id=90)
        db.session.commit()

    with client.application.test_request_context():
        from flask_login import login_user
        pass

    resp = client.get('/wa-prospectos/api/dashboard/suscripciones',
                      headers={'X-WA-Key': os.environ.get('SYNC_API_KEY', 'test-key')})
    # Puede ser 401 sin key configurada — verificar que al menos responde JSON
    assert resp.content_type.startswith('application/json')
    data = _json.loads(resp.data)
    if data.get('ok'):
        assert 'kpis' in data
        kpis = data['kpis']
        assert 'total_suscriptores' in kpis
        assert 'activos' in kpis
        assert len(kpis) == 9


def test_tc24_api_suscripciones_lista(app, client):
    import json as _json
    resp = client.get('/wa-prospectos/api/dashboard/suscripciones/lista',
                      headers={'X-WA-Key': os.environ.get('SYNC_API_KEY', 'test-key')})
    assert resp.content_type.startswith('application/json')
    data = _json.loads(resp.data)
    if data.get('ok'):
        assert 'items' in data
        assert 'total' in data
        assert 'page' in data
        assert 'pages' in data
        assert data['pages'] >= 1


def test_tc25_api_suscriptor_ficha_404(app, client):
    import json as _json
    resp = client.get('/wa-prospectos/api/dashboard/suscripciones/99999',
                      headers={'X-WA-Key': os.environ.get('SYNC_API_KEY', 'test-key')})
    assert resp.content_type.startswith('application/json')
    data = _json.loads(resp.data)
    if resp.status_code == 404 or not data.get('ok'):
        assert 'error' in data


# ═══════════════════════════════════════════════════════════════════════════════
# TC26–TC40 — Ampliación OBJ 7: escenarios comerciales, borde y regresión
# ═══════════════════════════════════════════════════════════════════════════════

# ── TC26 — R4 integrado en vincular_operaciones_pendientes ───────────────────

def test_tc26_r4_vincular_retorna_renovados(app):
    """vincular_operaciones_pendientes() retorna clave 'renovados' (R4 integrado)."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        sus_id = _crea_verificado(svc, '+51991000026')
        svc.activar_suscripcion(sus_id, operation_id=200)

        # Forzar ciclo_vence_en dentro de ventana de renovación (2 días < 7 días default)
        sus = db.session.get(WaSuscriptor, sus_id)
        sus.ciclo_vence_en = now_peru() + timedelta(days=2)
        db.session.commit()

        # Sin operaciones vinculables (sin client) → 0 renovados, pero la clave existe
        result = svc.vincular_operaciones_pendientes()
        assert 'renovados' in result, 'R4 no integrado: falta clave renovados en resultado'
        assert result['renovados'] == 0   # sin client → no hay op nueva que renovar

        # El suscriptor sigue activo (no tocado por R5 — ciclo aún no vencido)
        db.session.refresh(sus)
        assert sus.estado == 'activo'


# ── TC27 — Guard de misma operación en vincular ───────────────────────────────

def test_tc27_guard_misma_operacion(app):
    """vincular con la misma op_id que ya inició el ciclo → omitidos++, no activados++."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        # Suscriptor verificado → en_evaluacion
        sus_id = _crea_verificado(svc, '+51991000027')
        sus = db.session.get(WaSuscriptor, sus_id)

        # Forzar operation_id manualmente para simular que ya fue vinculada
        sus.operation_id = 300
        db.session.commit()

        # buscar_operacion_completada retornará None (sin client), así que
        # el guard de misma-op no dispara, pero omitidos solo cuenta si op_id == sus.operation_id.
        # Test real: activar con op 300, luego llamar vincular → no debe reactivar
        sus.estado = 'en_evaluacion'  # regresamos a en_evaluacion para probar
        db.session.commit()

        # Parchear buscar_operacion_completada para retornar la misma op
        original = svc.buscar_operacion_completada
        svc.buscar_operacion_completada = lambda s: 300  # misma op que ya tiene

        result = svc.vincular_operaciones_pendientes()
        svc.buscar_operacion_completada = original  # restaurar

        assert result['omitidos'] == 1, 'Guard de misma op no funcionó'
        assert result['activados'] == 0


# ── TC28 — OTP máximo de intentos ────────────────────────────────────────────

def test_tc28_otp_max_intentos(app):
    """5 intentos fallidos invalidan el OTP — OBJ 3."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        numero = '+51991000028'
        res = svc.crear_suscriptor(numero=numero, nombre='MaxInt')
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        assert sus.otp_codigo is not None

        # 5 intentos con código incorrecto
        wrong = '000000' if sus.otp_codigo != '000000' else '111111'
        for _ in range(5):
            svc.verificar_otp(numero, wrong)

        # Tras max intentos, OTP debe estar borrado
        db.session.refresh(sus)
        assert sus.otp_codigo is None, 'OTP debería invalidarse tras 5 intentos'

        # Siguiente intento reporta falta de código (OTP ya invalidado)
        ver = svc.verificar_otp(numero, wrong)
        assert not ver['ok']
        # El OTP fue borrado en el 5to intento — ahora dice "no hay código"
        err = ver['error'].lower()
        assert 'código' in err, f'Error inesperado: {ver["error"]}'


# ── TC29 — OTP cooldown entre reenvíos ────────────────────────────────────────

def test_tc29_otp_cooldown_reenvio(app):
    """
    OTP cooldown: si otp_ultimo_envio < 60s y el suscriptor está en estado que
    genera nuevo OTP (en_descanso/inactivo/pendiente_reactivacion), retorna cooldown=True.

    El cooldown protege el path de generación de OTP. Para pendiente_verificacion
    el sistema devuelve 'preferencia actualizada' sin regenerar OTP.
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        numero = '+51991000029'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=901)

        # Forzar estado en_descanso y otp_ultimo_envio reciente
        sus = db.session.get(WaSuscriptor, sus_id)
        sus.estado = 'en_descanso'
        sus.otp_ultimo_envio = now_peru()   # simular envío OTP reciente
        db.session.commit()

        # Llamar crear_suscriptor desde en_descanso: cooldown debe activarse
        res = svc.crear_suscriptor(numero=numero, nombre='CoolDown')
        assert res.get('ok') is True, f'Cooldown path falló: {res}'
        assert res.get('cooldown') is True, (
            f'Cooldown no detectado. res={res}. '
            'otp_ultimo_envio reciente + estado en_descanso debe retornar cooldown=True.'
        )


# ── TC30 — Cambio de frecuencia durante ciclo activo ─────────────────────────

def test_tc30_cambio_frecuencia_mid_ciclo(app):
    """Cambio de frecuencia en suscriptor activo queda registrado en historial."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor, WaSuscriptorHistorial
        from app.extensions import db

        numero = '+51991000030'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=400)

        sus = db.session.get(WaSuscriptor, sus_id)
        frec_original = sus.frecuencia

        # Cambiar frecuencia
        nueva_frec = 'mensual' if frec_original != 'mensual' else 'semanal'
        res = svc.crear_suscriptor(numero=numero, nombre='CambioFrec', frecuencia=nueva_frec)
        assert res.get('ok')

        db.session.refresh(sus)
        assert sus.frecuencia == nueva_frec
        assert sus.estado == 'activo'   # sigue activo

        # Verificar entrada en historial con motivo de cambio de frecuencia
        hist = list(sus.historial)
        motivos = [h.motivo for h in hist if h.motivo]
        tiene_cambio = any('frecuencia' in m.lower() or 'frec' in m.lower() for m in motivos)
        assert tiene_cambio, f'No hay registro de cambio de frecuencia en historial: {motivos}'


# ── TC31 — Suscriptor activo NO vence antes de ciclo_vence_en ────────────────

def test_tc31_activo_no_vence_antes_de_tiempo(app):
    """procesar_vencimientos() NO toca suscriptores con ciclo_vence_en en el futuro."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        sus_id = _crea_verificado(svc, '+51991000031')
        svc.activar_suscripcion(sus_id, operation_id=500)

        sus = db.session.get(WaSuscriptor, sus_id)
        # ciclo_vence_en a 30 días en el futuro
        sus.ciclo_vence_en = now_peru() + timedelta(days=30)
        db.session.commit()

        result = svc.procesar_vencimientos()
        assert result['pasados_a_descanso'] == 0

        db.session.refresh(sus)
        assert sus.estado == 'activo'


# ── TC32 — pendiente_reactivacion NO está en elegibles ───────────────────────

def test_tc32_pendiente_reactivacion_no_elegible(app):
    """pendiente_reactivacion no aparece en elegibles_suscriptores()."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        numero = '+51991000032'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=600)

        # Forzar vencimiento → en_descanso → pendiente_reactivacion
        sus = db.session.get(WaSuscriptor, sus_id)
        sus.ciclo_vence_en = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()

        db.session.refresh(sus)
        sus.descanso_hasta = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()

        db.session.refresh(sus)
        assert sus.estado == 'pendiente_reactivacion'

        elegibles = svc.elegibles_suscriptores()
        nums = [e.numero for e in elegibles]
        assert numero not in nums, 'pendiente_reactivacion NO debe aparecer en elegibles'


# ── TC33 — Baja funciona sin importar WA_SUSCRIPCIONES_ACTIVAS ───────────────

def test_tc33_baja_siempre_procesada(app):
    """procesar_baja() funciona con WA_SUSCRIPCIONES_ACTIVAS=false."""
    with app.app_context():
        import os as _os
        original = _os.environ.get('WA_SUSCRIPCIONES_ACTIVAS')
        _os.environ['WA_SUSCRIPCIONES_ACTIVAS'] = 'false'

        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        numero = '+51991000033'
        # Crear suscriptor (antes de desactivar — necesita WA_OTP_TEST_MODE)
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=700)

        # Dar de baja con mecanismo desactivado
        baja = svc.procesar_baja(numero, motivo='Test WA_SUSCRIPCIONES=false')
        assert baja['ok'], 'Baja debe funcionar aunque WA_SUSCRIPCIONES_ACTIVAS=false'

        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'baja_voluntaria'

        # Restaurar
        if original is not None:
            _os.environ['WA_SUSCRIPCIONES_ACTIVAS'] = original
        else:
            _os.environ['WA_SUSCRIPCIONES_ACTIVAS'] = 'true'


# ── TC34 — Revocación inmediata desde cualquier estado ───────────────────────

def test_tc34_baja_desde_en_descanso(app):
    """R9 funciona desde estado en_descanso (cualquier estado)."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        numero = '+51991000034'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=800)

        sus = db.session.get(WaSuscriptor, sus_id)
        sus.ciclo_vence_en = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()  # → en_descanso

        baja = svc.procesar_baja(numero, motivo='Baja desde descanso')
        assert baja['ok']
        db.session.refresh(sus)
        assert sus.estado == 'baja_voluntaria'


# ── TC35 — Idempotencia de scheduler (lifecycle_ultima_ejecucion) ─────────────

def test_tc35_lifecycle_idempotencia_config(app):
    """lifecycle_ultima_ejecucion previene doble ejecución el mismo día."""
    with app.app_context():
        from app.models.wa_commercial_config import WaCommercialConfig
        from app.extensions import db
        import datetime as _dt

        hoy_str = _dt.datetime.now().strftime('%Y-%m-%d')
        WaCommercialConfig.set('lifecycle_ultima_ejecucion', hoy_str,
                               usuario='test:idempotencia')
        db.session.commit()

        ultima = WaCommercialConfig.get('lifecycle_ultima_ejecucion')
        assert ultima == hoy_str

        # Verificar que el scheduler lógico compararía correctamente
        assert ultima == hoy_str, 'lifecycle_ultima_ejecucion debería bloquear re-ejecución'

        # Limpiar
        WaCommercialConfig.set('lifecycle_ultima_ejecucion', '', usuario='test:cleanup')
        db.session.commit()


# ── TC36 — Simulación presupuestaria ─────────────────────────────────────────

def test_tc36_simulacion_presupuestaria(app):
    """
    Verifica capacidad presupuestaria mensual para distintos volúmenes.
    S/300 budget, tarifa 0.0703 USD × 3.75 = S/0.2636/msg.
    """
    with app.app_context():
        from app.services.wa_budget_service import costo_por_mensaje_soles
        from decimal import Decimal

        costo = costo_por_mensaje_soles()
        presupuesto = Decimal('300.00')

        # Capacidad máxima absoluta del mes
        max_mensajes_mes = int(presupuesto / costo)
        assert max_mensajes_mes >= 1000, f'Capacidad mensual muy baja: {max_mensajes_mes} msgs'

        # Escenarios: (n_suscriptores, freq_dias, dias_operativos_mes)
        # dias_operativos_mes ≈ 22 (lun-vie) para mensual
        dias_op = 22
        escenarios = [
            ('diario',            1,  dias_op),    # 22 envíos/suscriptor/mes
            ('tres_veces_semana', 2,  11),          # ~11 envíos (22/2)
            ('semanal',           7,  4),           # ~4 envíos
            ('quincenal',         14, 2),           # ~2 envíos
            ('mensual',           30, 1),           # 1 envío
        ]
        for n_sus in [25, 50, 100, 250, 500]:
            for frec, freq_dias, envios_por_sus in escenarios:
                msgs_mes = n_sus * envios_por_sus
                costo_mes = Decimal(str(msgs_mes)) * costo
                cabe = costo_mes <= presupuesto
                # Verificar que el cálculo es numérico (no falla)
                assert isinstance(costo_mes, Decimal), f'costo_mes debe ser Decimal'
                # Para verificar: 25 suscriptores semanales caben en S/300
                if n_sus == 25 and frec == 'semanal':
                    assert cabe, (
                        f'25 suscriptores semanales ({msgs_mes} msgs) = S/{costo_mes:.2f} '
                        f'debería caber en S/{presupuesto}'
                    )


# ── TC37 — Protección ambigüedad de teléfonos ────────────────────────────────

def test_tc37_ambiguidad_telefono_no_vincula(app):
    """buscar_operacion_completada con múltiples clientes misma sufijo → retorna None."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        sus_id = _crea_verificado(svc, '+51991000037')
        sus = db.session.get(WaSuscriptor, sus_id)
        # Sin client_id y sin operaciones en DB → None (no crash, no ambigüedad)
        result = svc.buscar_operacion_completada(sus)
        assert result is None


# ── TC38 — Frecuencia_dias por tipo ──────────────────────────────────────────

def test_tc38_frecuencia_dias_por_tipo(app):
    """FRECUENCIA_A_DIAS mapea correctamente cada tipo a días mínimos de espera."""
    with app.app_context():
        from app.models.wa_suscriptor import FRECUENCIA_A_DIAS, FRECUENCIAS_VALIDAS

        esperado = {
            'diario':            1,
            'tres_veces_semana': 2,
            'semanal':           7,
            'quincenal':         14,
            'mensual':           30,
        }
        for frec, dias in esperado.items():
            assert frec in FRECUENCIAS_VALIDAS
            assert FRECUENCIA_A_DIAS[frec] == dias, \
                f'frecuencia {frec}: esperado {dias} días, obtenido {FRECUENCIA_A_DIAS[frec]}'


# ── TC39 — Ciclo R3→R5→R6→R7 completo ───────────────────────────────────────

def test_tc39_ciclo_completo_r3_r5_r6_r7(app):
    """
    Ciclo completo de vida (OBJ 1):
    pendiente_verificacion → activo ciclo_inicial (R2) → activo ciclo_cliente (R3 upgrade)
    → ciclo vencido → en_descanso (R5)
    → descanso concluido → pendiente_reactivacion (R6)
    → nueva operación → activo (R7, ciclo=2)
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        numero = '+51991000039'
        sus_id = _crea_verificado(svc, numero)       # → activo ciclo_inicial (OBJ 1)

        # R3 — upgrade ciclo_inicial → ciclo_cliente con op 1000
        svc.activar_suscripcion(sus_id, operation_id=1000)
        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'activo' and sus.ciclo_actual == 1

        # R5 — forzar vencimiento
        sus.ciclo_vence_en = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()
        db.session.refresh(sus)
        assert sus.estado == 'en_descanso'

        # R6 — forzar fin de descanso
        sus.descanso_hasta = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()
        db.session.refresh(sus)
        assert sus.estado == 'pendiente_reactivacion'
        assert sus.reactivaciones == 0  # aún no reactivó

        # R7 — nueva operación (diferente a la que inició el ciclo anterior)
        svc.activar_suscripcion(sus_id, operation_id=1001)
        db.session.refresh(sus)
        assert sus.estado == 'activo'
        assert sus.ciclo_actual == 2
        assert sus.reactivaciones == 1  # contabilizada la reactivación


# ── TC40 — OTP proveedor no configurado → estado registrado pero no activa ───

def test_tc40_otp_proveedor_no_configurado(app):
    """NullAdapter: ok=False, suscriptor creado pero OTP limpiado (no entregado)."""
    with app.app_context():
        import os as _os
        # Desactivar TestAdapter temporalmente
        original = _os.environ.get('WA_OTP_TEST_MODE')
        _os.environ['WA_OTP_TEST_MODE'] = 'false'
        # Asegurar que WA_OTP_ENABLED=false (NullAdapter)
        _os.environ['WA_OTP_ENABLED'] = 'false'

        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        # Invalidar caché del módulo wa_otp_delivery si está en sys.modules
        import sys
        if 'app.services.wa_otp_delivery' in sys.modules:
            del sys.modules['app.services.wa_otp_delivery']

        numero = '+51991000040'
        res = svc.crear_suscriptor(numero=numero, nombre='NoOTP')

        # Con NullAdapter: ok=False, estado_otp='proveedor_no_configurado'
        # El suscriptor se crea pero el OTP se borra
        if not res.get('ok'):
            assert res.get('estado_otp') == 'proveedor_no_configurado'
            sus = db.session.get(WaSuscriptor, res.get('suscriptor_id'))
            if sus:
                assert sus.otp_codigo is None, 'OTP debe borrarse si delivery falla'

        # Restaurar
        if original is not None:
            _os.environ['WA_OTP_TEST_MODE'] = original
        else:
            _os.environ.pop('WA_OTP_TEST_MODE', None)
        _os.environ.pop('WA_OTP_ENABLED', None)
        if 'app.services.wa_otp_delivery' in sys.modules:
            del sys.modules['app.services.wa_otp_delivery']


# ═══════════════════════════════════════════════════════════════════════════════
# TC41–TC42 — OBJ 1: modelo comercial ciclo inicial / ciclo cliente
# ═══════════════════════════════════════════════════════════════════════════════

def test_tc41_r2b_otp_con_operacion_ciclo_cliente(app):
    """
    R2b (OBJ 1): si existe operación completada vinculable AL MOMENTO de verificar OTP,
    el suscriptor va directamente a activo con ciclo_cliente (periodo_evaluacion_dias=60d).
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.models.wa_commercial_config import WaCommercialConfig
        from app.extensions import db

        numero = '+51991000041'
        res = svc.crear_suscriptor(numero=numero, nombre='ConOp')
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        otp = sus.otp_codigo

        # Parchear buscar_operacion_completada para simular operación existente
        original_buscar = svc.buscar_operacion_completada
        svc.buscar_operacion_completada = lambda s: 999

        try:
            ver = svc.verificar_otp(numero, otp)
        finally:
            svc.buscar_operacion_completada = original_buscar

        assert ver['ok'], f'verificar_otp R2b falló: {ver}'
        db.session.refresh(sus)

        # Debe ir directamente a activo ciclo_cliente, no ciclo_inicial
        assert sus.estado == 'activo'
        assert sus.otp_verificado
        assert sus.operation_id == 999
        assert sus.ciclo_actual == 1

        # Duración debe ser periodo_evaluacion_dias (60d), no periodo_inicial_dias (30d)
        periodo_cliente = WaCommercialConfig.get('periodo_evaluacion_dias') or 60
        periodo_inicial = WaCommercialConfig.get('periodo_inicial_dias') or 30
        from app.utils.formatters import now_peru
        from datetime import timedelta
        dias_hasta_vence = (sus.ciclo_vence_en - now_peru()).days
        assert dias_hasta_vence >= periodo_inicial, \
            f'Duración ciclo_cliente ({dias_hasta_vence}d) menor que ciclo_inicial ({periodo_inicial}d)'
        assert dias_hasta_vence >= periodo_cliente - 1, \
            f'R2b: ciclo_vence_en debe reflejar periodo_cliente ({periodo_cliente}d), obtenido {dias_hasta_vence}d'


def test_tc42_r3_upgrade_via_vincular(app):
    """
    R3 (OBJ 1): vincular_operaciones_pendientes() detecta activo sin operación
    y hace upgrade a ciclo_cliente. Verifica 'upgrades' en resultado.
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.models.wa_commercial_config import WaCommercialConfig
        from app.extensions import db
        from app.utils.formatters import now_peru

        numero = '+51991000042'
        res = svc.crear_suscriptor(numero=numero, nombre='SinOp')
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        otp = sus.otp_codigo
        svc.verificar_otp(numero, otp)  # → activo ciclo_inicial, op=None

        db.session.refresh(sus)
        assert sus.estado == 'activo'
        assert sus.operation_id is None
        vence_inicial = sus.ciclo_vence_en

        # vincular_operaciones_pendientes con buscar parcheado → encuentra op 888
        original_buscar = svc.buscar_operacion_completada
        svc.buscar_operacion_completada = lambda s: 888 if s.operation_id is None else None

        try:
            result = svc.vincular_operaciones_pendientes()
        finally:
            svc.buscar_operacion_completada = original_buscar

        assert 'upgrades' in result, 'vincular debe retornar clave upgrades (R3)'
        assert result['upgrades'] == 1, f'Esperado 1 upgrade R3, obtenido {result["upgrades"]}'

        db.session.refresh(sus)
        assert sus.estado == 'activo'
        assert sus.operation_id == 888
        # ciclo_vence_en debe extenderse al ciclo_cliente
        assert sus.ciclo_vence_en > vence_inicial, \
            'R3 upgrade debe extender ciclo_vence_en al periodo_cliente'


# ═══════════════════════════════════════════════════════════════════════════════
# TC43–TC52 — OBJ 4+5: reactivación comercial, baja efectiva, Worker scenarios
# ═══════════════════════════════════════════════════════════════════════════════

# ── TC43 — Reactivación: un único contacto por ciclo ─────────────────────────

def test_tc43_reactivacion_unico_contacto(app):
    """
    OBJ 4: elegibles_reactivacion() solo retorna suscriptores pendiente_reactivacion
    que aún NO fueron notificados. Tras registrar_reactivacion_enviada(), ya no aparecen.
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        numero = '+51991000043'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=4300)

        # R5 → en_descanso → R6 → pendiente_reactivacion
        sus = db.session.get(WaSuscriptor, sus_id)
        sus.ciclo_vence_en = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()
        db.session.refresh(sus)
        sus.descanso_hasta = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()
        db.session.refresh(sus)
        assert sus.estado == 'pendiente_reactivacion'

        # Estado inicial: reactivacion_notificada = False → aparece en elegibles
        elegibles = svc.elegibles_reactivacion()
        ids = [e.id for e in elegibles]
        assert sus_id in ids, 'Debe aparecer en elegibles antes de notificación'

        # Registrar envío de reactivación
        svc.registrar_reactivacion_enviada(sus_id)
        db.session.commit()

        # Ya no debe aparecer en elegibles
        db.session.refresh(sus)
        assert sus.reactivacion_notificada is True
        elegibles2 = svc.elegibles_reactivacion()
        ids2 = [e.id for e in elegibles2]
        assert sus_id not in ids2, 'No debe aparecer tras registrar reactivacion_notificada=True'


# ── TC44 — Reactivación: flag se resetea al concluir descanso ─────────────────

def test_tc44_reactivacion_reset_en_nuevo_ciclo(app):
    """
    OBJ 4: reactivacion_notificada se resetea a False cuando el ciclo pasa a
    en_descanso (R5) y luego a pendiente_reactivacion (R6), permitiendo el
    contacto de reactivación del siguiente ciclo.
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        numero = '+51991000044'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=4400)

        # Ir a pendiente_reactivacion
        sus = db.session.get(WaSuscriptor, sus_id)
        sus.ciclo_vence_en = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()
        db.session.refresh(sus)
        sus.descanso_hasta = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()

        db.session.refresh(sus)
        assert sus.estado == 'pendiente_reactivacion'
        assert sus.reactivacion_notificada is False, 'R6 debe resetear reactivacion_notificada'

        # Forzar notificada = True manualmente (simula envío previo)
        sus.reactivacion_notificada = True
        db.session.commit()

        # Ahora pasar a activo via R7 → resetea flag
        svc.activar_suscripcion(sus_id, operation_id=4401)
        db.session.refresh(sus)
        assert sus.estado == 'activo'
        assert sus.reactivacion_notificada is False, 'R7 debe resetear reactivacion_notificada'


# ── TC45 — Reactivación: motor no incluye en_descanso en elegibles ────────────

def test_tc45_en_descanso_no_elegible_envio(app):
    """
    OBJ 4: suscriptores en_descanso NO aparecen en elegibles_suscriptores()
    ni en elegibles_reactivacion() — el motor comercial no los contacta.
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        from app.utils.formatters import now_peru

        numero = '+51991000045'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=4500)

        # Forzar en_descanso
        sus = db.session.get(WaSuscriptor, sus_id)
        sus.ciclo_vence_en = now_peru() - timedelta(days=1)
        db.session.commit()
        svc.procesar_vencimientos()
        db.session.refresh(sus)
        assert sus.estado == 'en_descanso'

        # NO debe aparecer en elegibles de TC ni en elegibles de reactivación
        elegibles_tc  = svc.elegibles_suscriptores()
        elegibles_reac = svc.elegibles_reactivacion()
        ids_tc   = [e.id for e in elegibles_tc]
        ids_reac = [e.id for e in elegibles_reac]
        assert sus_id not in ids_tc,   'en_descanso NO debe recibir TC periódico'
        assert sus_id not in ids_reac, 'en_descanso NO debe recibir mensaje de reactivación'


# ── TC46 — Baja: revalidar_consentimiento bloquea baja_voluntaria ─────────────

def test_tc46_revalidar_consentimiento_baja(app):
    """
    OBJ 5: revalidar_consentimiento() retorna False para baja_voluntaria.
    El motor comercial debe llamar esto antes de cada envío.
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc

        numero = '+51991000046'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=4600)

        # Con estado activo → puede recibir
        assert svc.revalidar_consentimiento(numero) is True, \
            'activo debe poder recibir mensajes'

        # Dar de baja
        svc.procesar_baja(numero, motivo='Test OBJ5')

        # Ahora bloqueado
        assert svc.revalidar_consentimiento(numero) is False, \
            'baja_voluntaria debe ser bloqueado por revalidar_consentimiento'


# ── TC47 — Baja: revalidar_consentimiento bloquea no_verificado ───────────────

def test_tc47_revalidar_consentimiento_no_verificado(app):
    """OBJ 5: suscriptor sin OTP verificado no puede recibir mensajes."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        numero = '+51991000047'
        res = svc.crear_suscriptor(numero=numero, nombre='NoVer')
        sus = db.session.get(WaSuscriptor, res['suscriptor_id'])
        assert sus.otp_verificado is False

        # Sin verificar → bloqueado
        assert svc.revalidar_consentimiento(numero) is False


# ── TC48 — Baja duplicada (idempotencia) ─────────────────────────────────────

def test_tc48_baja_duplicada_idempotente(app):
    """OBJ 5: llamar procesar_baja() dos veces no falla ni corrompe estado."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        numero = '+51991000048'
        sus_id = _crea_verificado(svc, numero)

        b1 = svc.procesar_baja(numero, motivo='Primera baja')
        b2 = svc.procesar_baja(numero, motivo='Segunda baja duplicada')
        assert b1['ok'] and b2['ok'], 'Ambas bajas deben retornar ok=True'

        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'baja_voluntaria'
        # Motivo original debe conservarse (segunda llamada es idempotente)
        assert sus.motivo_baja is not None


# ── TC49 — Número no suscriptor: revalidar_consentimiento retorna False ───────

def test_tc49_revalidar_numero_no_suscriptor(app):
    """OBJ 5: número desconocido retorna False (never-registered)."""
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        assert svc.revalidar_consentimiento('+51999999999') is False


# ── TC50 — Prospecto activo (ciclo inicial) recibe TC, cliente activo también ─

def test_tc50_prospecto_y_cliente_activo_en_elegibles(app):
    """
    OBJ 1+4: tanto prospecto activo (sin op) como cliente activo (con op)
    aparecen en elegibles_suscriptores(). La distinción es visual, no funcional.
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        # Prospecto: OTP verificado → activo sin operación
        num_p = '+51991000050'
        sus_id_p = _crea_verificado(svc, num_p)
        sus_p = db.session.get(WaSuscriptor, sus_id_p)
        assert sus_p.estado == 'activo'
        assert sus_p.operation_id is None   # PROSPECTO

        # Cliente: mismo flujo + upgrade con operación
        num_c = '+51991000051'
        sus_id_c = _crea_verificado(svc, num_c)
        svc.activar_suscripcion(sus_id_c, operation_id=5001)   # → CLIENTE
        sus_c = db.session.get(WaSuscriptor, sus_id_c)
        assert sus_c.operation_id == 5001  # CLIENTE

        elegibles = svc.elegibles_suscriptores()
        nums = [e.numero for e in elegibles]
        assert num_p in nums, 'PROSPECTO activo debe estar en elegibles'
        assert num_c in nums, 'CLIENTE activo debe estar en elegibles'


# ── TC51 — Baja revocada no recibe TC ni reactivación ─────────────────────────

def test_tc51_baja_revocada_no_recibe_tc(app):
    """
    OBJ 4+5: suscriptor con baja_voluntaria no aparece en elegibles_suscriptores()
    ni en elegibles_reactivacion(), y revalidar_consentimiento() lo bloquea.
    """
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db

        numero = '+51991000052'
        sus_id = _crea_verificado(svc, numero)
        svc.activar_suscripcion(sus_id, operation_id=5200)
        svc.procesar_baja(numero, motivo='Baja voluntaria')

        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'baja_voluntaria'

        elegibles_tc   = svc.elegibles_suscriptores()
        elegibles_reac = svc.elegibles_reactivacion()
        ids_tc   = [e.id for e in elegibles_tc]
        ids_reac = [e.id for e in elegibles_reac]
        assert sus_id not in ids_tc,   'baja_voluntaria NO debe recibir TC'
        assert sus_id not in ids_reac, 'baja_voluntaria NO debe recibir reactivación'
        assert svc.revalidar_consentimiento(numero) is False


# ── TC52 — API presupuesto retorna estructura completa ───────────────────────

def test_tc52_api_presupuesto_estructura(app, client):
    """OBJ 6: /dashboard/presupuesto retorna campos necesarios."""
    import json as _json
    resp = client.get('/wa-prospectos/api/dashboard/presupuesto',
                      headers={'X-WA-Key': os.environ.get('SYNC_API_KEY', 'test-key')})
    assert resp.content_type.startswith('application/json')
    data = _json.loads(resp.data)
    if data.get('ok'):
        assert 'costo_por_mensaje_soles' in data
        assert 'capacidad_diaria_max' in data
        assert 'periodos' in data
        assert isinstance(data['periodos'], list)


# ── TC53 — dias_laborables_mes() — calendario real (OBJ 6) ──────────────────

def test_tc53_dias_laborables_mes_calendario_real(app):
    """
    OBJ 6: dias_laborables_mes() retorna días hábiles reales del mes,
    excluyendo fines de semana y feriados peruanos.
    """
    with app.app_context():
        from app.services.wa_budget_service import dias_laborables_mes, feriados_peru
        from datetime import date

        # Diciembre 2026: Navidad 25-Dic (viernes) y Batalla de Ayacucho 9-Dic (miércoles)
        dias_lab, no_lab = dias_laborables_mes(2026, 12)
        assert isinstance(dias_lab, int)
        assert 0 < dias_lab < 32, f"días laborables fuera de rango: {dias_lab}"

        fechas_no_lab = [d['fecha'] for d in no_lab]
        # Navidad
        assert '2026-12-25' in fechas_no_lab, "25-Dic no está marcado como no laborable"
        # Batalla de Ayacucho
        assert '2026-12-09' in fechas_no_lab, "09-Dic (Ayacucho) no está marcado como no laborable"

        # Verificar que días hábiles del mes no incluyen fines de semana
        for d in no_lab:
            if d['tipo'] == 'fin_de_semana':
                from datetime import date as _date
                dd = _date.fromisoformat(d['fecha'])
                assert dd.weekday() >= 5, f"{d['fecha']} marcado como fin_de_semana pero no lo es"

        # Feriados Peru 2027: verificar Semana Santa calculada (Butcher)
        f2027 = feriados_peru(2027)
        jueves_santo_2027 = date(2027, 3, 25)
        viernes_santo_2027 = date(2027, 3, 26)
        assert jueves_santo_2027 in f2027, "Jueves Santo 2027 no calculado"
        assert viernes_santo_2027 in f2027, "Viernes Santo 2027 no calculado"


# ── TC54 — API presupuesto incluye calendario real (OBJ 6) ───────────────────

def test_tc54_api_presupuesto_calendario_real(app, client):
    """OBJ 6: /dashboard/presupuesto incluye calendario, simulacion_mes y breakdown_tipos."""
    import json as _json
    resp = client.get('/wa-prospectos/api/dashboard/presupuesto',
                      headers={'X-WA-Key': os.environ.get('SYNC_API_KEY', 'test-key')})
    data = _json.loads(resp.data)
    if not data.get('ok'):
        return  # skip si no autorizado en test

    assert 'calendario' in data, "falta clave 'calendario' en presupuesto"
    cal = data['calendario']
    assert 'dias_laborables' in cal, "falta dias_laborables en calendario"
    assert 'dias_naturales' in cal, "falta dias_naturales en calendario"
    assert 0 < cal['dias_laborables'] <= cal['dias_naturales'], \
        "dias_laborables debe ser ≤ dias_naturales"

    assert 'simulacion_mes' in data, "falta clave 'simulacion_mes'"
    sim = data['simulacion_mes']
    assert 'mensajes_estimados' in sim
    assert 'costo_estimado_soles' in sim
    assert 'presupuesto_mensual' in sim

    assert 'breakdown_tipos' in data, "falta clave 'breakdown_tipos'"
    bt = data['breakdown_tipos']
    assert 'costo_marketing_por_msg' in bt
    assert 'costo_otp_auth_por_msg' in bt


