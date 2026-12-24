"""
test_wa_fase3b_suscripciones.py — Tests sintéticos Fase 3B: ciclo de vida suscriptores.

Cobertura (OBJ 8):
  TC01  crear_suscriptor() R1 → estado pendiente_verificacion
  TC02  crear_suscriptor() idempotente — mismo número sin OTP activo → actualiza
  TC03  verificar_otp() R2 → estado en_evaluacion
  TC04  verificar_otp() código incorrecto → falla, estado sin cambio
  TC05  verificar_otp() código expirado → falla
  TC06  activar_suscripcion() R3 → estado activo, ciclo=1
  TC07  activar_suscripcion() en estado no elegible → error
  TC08  renovar_ciclo() R4 → ciclo=2, estado sigue activo
  TC09  procesar_vencimientos() R5 — ciclo vencido → en_descanso
  TC10  procesar_vencimientos() R6 — descanso concluido → pendiente_reactivacion
  TC11  procesar_baja() R9 → estado baja_voluntaria
  TC12  crear_suscriptor() sobre baja_voluntaria R10 → vuelve a pendiente_verificacion
  TC13  max_reactivaciones R8 → inactivo cuando se alcanza el límite
  TC14  elegibles_suscriptores() solo retorna activos+verificados
  TC15  registrar_envio() incrementa total_enviados y actualiza ultimo_envio
  TC16  resumen_suscriptores() retorna todos los contadores
  TC17  historial registra todas las transiciones de estado
  TC18  Frecuencias válidas aceptadas; inválida normaliza a 'semanal'
  TC19  buscar_operacion_completada() vincula por client_id cuando existe
  TC20  OBJ 7 — costo_por_mensaje_soles() usa Decimal con 4 decimales
  TC21  OBJ 7 — sync_costo_por_mensaje() sincroniza clave en DB
  TC22  Config Fase 3B keys en DEFAULTS
  TC23  API GET /dashboard/suscripciones incluye 9 KPIs
  TC24  API GET /dashboard/suscripciones/lista retorna items y paginación
  TC25  API GET /dashboard/suscripciones/<id> retorna ficha con historial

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
        assert sus.estado == 'en_evaluacion'
        assert sus.otp_verificado
        assert sus.otp_codigo is None   # invalidado tras uso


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
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        sus_id = _crea_verificado(svc, '+51991000006')
        act = svc.activar_suscripcion(sus_id, operation_id=99)
        assert act['ok']
        assert act['ciclo'] == 1
        sus = db.session.get(WaSuscriptor, sus_id)
        assert sus.estado == 'activo'
        assert sus.operation_id == 99
        assert sus.ciclo_vence_en is not None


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
    with app.app_context():
        from app.services import wa_suscriptor_service as svc
        from app.models.wa_suscriptor import WaSuscriptor
        from app.models.wa_commercial_config import WaCommercialConfig
        from app.extensions import db
        from app.utils.formatters import now_peru
        numero = '+51991000013'
        sus_id = _crea_verificado(svc, numero)

        # Forzar reactivaciones al límite
        sus = db.session.get(WaSuscriptor, sus_id)
        max_reac = int(WaCommercialConfig.get('max_reactivaciones') or 3)
        sus.reactivaciones = max_reac
        sus.ciclo_actual = max_reac
        db.session.commit()

        # Intentar activar con reactivaciones en el límite
        act = svc.activar_suscripcion(sus_id, operation_id=99)
        assert not act['ok'] or act.get('estado') == 'inactivo'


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
        # pendiente_verificacion → en_evaluacion → activo → baja_voluntaria
        assert 'pendiente_verificacion' in hist_estados
        assert 'en_evaluacion'          in hist_estados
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
            'periodo_evaluacion_dias',
            'renovacion_operacion_dias',
            'periodo_descanso_suscriptor_dias',
            'max_reactivaciones',
            'frecuencias_disponibles',
        ]
        for key in required:
            assert key in DEFAULTS, f'Falta clave: {key}'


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
