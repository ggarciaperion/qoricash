"""
test_wa_fase3c_reactivacion.py — Tests Fase 3C: reactivación voluntaria, feriados, pilot mode.

Cobertura:
  R3C01-R3C05 — confirmar_reactivacion_voluntaria
  R3C06-R3C08 — integración webhook button (crm.py)
  R3C09-R3C10 — feriados (7-jun/23-jul/6-ago nuevos; 24-jun eliminado)
  R3C11-R3C13 — pilot mode (wa_pilot_mode.py)
  R3C14-R3C16 — Worker: get_elegibles_reactivacion_fase3b, enviar_invitacion_reactivacion
"""
import pytest
from unittest.mock import MagicMock, patch


# ── Fixture Flask ──────────────────────────────────────────────────────────────

@pytest.fixture(scope='module')
def app():
    import sys, os
    flask_dir = os.path.join(os.path.dirname(__file__), '..')
    if flask_dir not in sys.path:
        sys.path.insert(0, flask_dir)
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-secret-3c',
        'WA_OTP_TEST_MODE': 'true',
    })
    with _app.app_context():
        from app.extensions import db
        db.create_all()
        yield _app


@pytest.fixture(autouse=True)
def rollback(app):
    from app.extensions import db
    with app.app_context():
        yield
        db.session.rollback()


def _crear_sus(app, numero, estado='pendiente_reactivacion', otp_verificado=True, reactivaciones=0):
    from app.extensions import db
    from app.models.wa_suscriptor import WaSuscriptor
    with app.app_context():
        s = WaSuscriptor(
            numero=numero, nombre='Test 3C', frecuencia='semanal',
            estado=estado, otp_verificado=otp_verificado,
            reactivaciones=reactivaciones,
            reactivacion_notificada=False,
        )
        db.session.add(s)
        db.session.commit()
        return s.id


# ── R3C01 — reactivación voluntaria 'si' sin operación → ciclo 30d ─────────────

def test_r3c01_si_sin_operacion_ciclo_30d(app):
    sid = _crear_sus(app, '900000301')
    with app.app_context():
        from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria
        from app.extensions import db
        with patch('app.services.wa_suscriptor_service.buscar_operacion_completada', return_value=None):
            res = confirmar_reactivacion_voluntaria('900000301', 'si')
            db.session.commit()
        assert res.get('ok')
        assert res.get('tipo') == 'inicial'
        assert 'activo' in res.get('accion', '')
        from app.models.wa_suscriptor import WaSuscriptor
        s = WaSuscriptor.query.filter_by(numero='900000301').first()
        assert s.estado == 'activo'
        assert s.ciclo_actual == 1
        assert s.reactivaciones == 1


# ── R3C02 — reactivación voluntaria 'si' con operación → ciclo 60d ─────────────

def test_r3c02_si_con_operacion_ciclo_60d(app):
    sid = _crear_sus(app, '900000302')
    with app.app_context():
        from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria
        from app.extensions import db
        with patch('app.services.wa_suscriptor_service.buscar_operacion_completada', return_value=42):
            res = confirmar_reactivacion_voluntaria('900000302', 'si')
            db.session.commit()
        assert res.get('ok')
        assert res.get('tipo') == 'cliente'
        from app.models.wa_suscriptor import WaSuscriptor
        s = WaSuscriptor.query.filter_by(numero='900000302').first()
        assert s.estado == 'activo'
        assert s.operation_id == 42


# ── R3C03 — reactivación voluntaria 'no' → baja_voluntaria ────────────────────

def test_r3c03_no_genera_baja_voluntaria(app):
    sid = _crear_sus(app, '900000303')
    with app.app_context():
        from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria
        from app.extensions import db
        res = confirmar_reactivacion_voluntaria('900000303', 'no')
        db.session.commit()
        assert res.get('ok')
        assert res.get('accion') == 'baja_voluntaria'
        from app.models.wa_suscriptor import WaSuscriptor
        s = WaSuscriptor.query.filter_by(numero='900000303').first()
        assert s.estado == 'baja_voluntaria'


# ── R3C04 — idempotencia: ya activo retorna ok ─────────────────────────────────

def test_r3c04_idempotencia_ya_activo(app):
    _crear_sus(app, '900000304', estado='activo')
    with app.app_context():
        from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria
        res = confirmar_reactivacion_voluntaria('900000304', 'si')
        assert res.get('ok')
        assert res.get('ya_activo')


# ── R3C05 — max_reactivaciones alcanzado → inactivo ────────────────────────────

def test_r3c05_max_reactivaciones_inactivo(app):
    sid = _crear_sus(app, '900000305', reactivaciones=10)
    with app.app_context():
        from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria
        from app.extensions import db
        with patch('app.services.wa_suscriptor_service._cfg_int', return_value=3):
            res = confirmar_reactivacion_voluntaria('900000305', 'si')
            db.session.commit()
        assert not res.get('ok')
        assert res.get('estado') == 'inactivo'


# ── R3C06 — webhook crm: botón REACTIVAR_SI procesa confirmación ───────────────

def test_r3c06_webhook_button_si(app):
    _crear_sus(app, '900000306')
    client = app.test_client()
    webhook_body = {
        'object': 'whatsapp_business_account',
        'entry': [{'changes': [{'value': {
            'messages': [{
                'from': '51900000306',
                'id': 'wamid.test306si',
                'type': 'button',
                'button': {'payload': 'REACTIVAR_SI', 'text': 'Sí, deseo reactivarla'},
            }],
            'contacts': [],
            'statuses': [],
        }}]}],
    }
    with app.app_context():
        from app.extensions import db

        def mock_buscar(*a, **k):
            return None

        with patch('app.services.wa_suscriptor_service.buscar_operacion_completada', mock_buscar):
            with app.test_client() as c:
                resp = c.post('/crm/webhook', json=webhook_body,
                              content_type='application/json')
        # Webhook siempre retorna 200
        assert resp.status_code == 200

        from app.models.wa_suscriptor import WaSuscriptor
        db.session.expire_all()
        s = WaSuscriptor.query.filter_by(numero='900000306').first()
        assert s is not None


# ── R3C07 — webhook crm: botón REACTIVAR_NO procesa baja ──────────────────────

def test_r3c07_webhook_button_no(app):
    _crear_sus(app, '900000307')
    webhook_body = {
        'object': 'whatsapp_business_account',
        'entry': [{'changes': [{'value': {
            'messages': [{
                'from': '51900000307',
                'id': 'wamid.test307no',
                'type': 'button',
                'button': {'payload': 'REACTIVAR_NO', 'text': 'No, gracias'},
            }],
            'contacts': [],
            'statuses': [],
        }}]}],
    }
    with app.app_context():
        from app.extensions import db
        with app.test_client() as c:
            resp = c.post('/crm/webhook', json=webhook_body,
                          content_type='application/json')
        assert resp.status_code == 200
        from app.models.wa_suscriptor import WaSuscriptor
        db.session.expire_all()
        s = WaSuscriptor.query.filter_by(numero='900000307').first()
        assert s is not None


# ── R3C08 — botón desconocido no afecta estado ────────────────────────────────

def test_r3c08_boton_desconocido_no_afecta(app):
    sid = _crear_sus(app, '900000308')
    webhook_body = {
        'object': 'whatsapp_business_account',
        'entry': [{'changes': [{'value': {
            'messages': [{
                'from': '51900000308',
                'id': 'wamid.test308unk',
                'type': 'button',
                'button': {'payload': 'OTRO_BOTON', 'text': 'Otro'},
            }],
            'contacts': [],
            'statuses': [],
        }}]}],
    }
    with app.app_context():
        with app.test_client() as c:
            resp = c.post('/crm/webhook', json=webhook_body,
                          content_type='application/json')
        assert resp.status_code == 200
        from app.models.wa_suscriptor import WaSuscriptor
        from app.extensions import db
        db.session.expire_all()
        s = WaSuscriptor.query.filter_by(numero='900000308').first()
        assert s.estado == 'pendiente_reactivacion'


# ── R3C09 — feriados: 7-jun, 23-jul, 6-ago incluidos; 24-jun eliminado ─────────

def test_r3c09_feriados_nuevos():
    from datetime import date
    from app.services.wa_budget_service import feriados_peru
    for anio in (2026, 2027):
        f = feriados_peru(anio)
        assert date(anio, 6,  7) in f, f'7 jun {anio} Batalla de Arica (Ley 31788)'
        assert date(anio, 7, 23) in f, f'23 jul {anio} Día Fuerza Aérea (Ley 31822)'
        assert date(anio, 8,  6) in f, f'6 ago {anio} Batalla de Junín (Ley 31530)'
        assert date(anio, 6, 24) not in f, f'24 jun {anio} NO es feriado nacional'


# ── R3C10 — feriados: lista completa 14 fijados ───────────────────────────────

def test_r3c10_feriados_lista_completa():
    from datetime import date
    from app.services.wa_budget_service import feriados_peru
    obligatorios = [
        (1, 1), (5, 1), (6, 7), (6, 29), (7, 23), (7, 28), (7, 29),
        (8, 6), (8, 30), (10, 8), (11, 1), (12, 8), (12, 9), (12, 25),
    ]
    f = feriados_peru(2026)
    for mes, dia in obligatorios:
        assert date(2026, mes, dia) in f, f'{dia}/{mes}/2026 debería ser feriado'


# ── R3C11 — pilot mode: sin lista → bloqueado ─────────────────────────────────

def test_r3c11_pilot_mode_sin_lista_bloqueado(monkeypatch):
    monkeypatch.setenv('WA_PILOT_MODE', 'true')
    monkeypatch.setenv('WA_PILOT_NUMBERS', '')
    from app.services import wa_pilot_mode
    import importlib
    importlib.reload(wa_pilot_mode)
    assert not wa_pilot_mode.numero_autorizado_piloto('900000001')
    # Número válido pero lista vacía → bloqueado
    assert not wa_pilot_mode.numero_autorizado_piloto('+51900000001')


# ── R3C12 — pilot mode: número autorizado → permitido ─────────────────────────

def test_r3c12_pilot_mode_numero_autorizado(monkeypatch):
    monkeypatch.setenv('WA_PILOT_MODE', 'true')
    monkeypatch.setenv('WA_PILOT_NUMBERS', '900000012,900000013')
    from app.services import wa_pilot_mode
    import importlib
    importlib.reload(wa_pilot_mode)
    # Formatos válidos
    assert wa_pilot_mode.numero_autorizado_piloto('900000012')
    assert wa_pilot_mode.numero_autorizado_piloto('+51900000013')
    assert wa_pilot_mode.numero_autorizado_piloto('51900000012')
    # No autorizado
    assert not wa_pilot_mode.numero_autorizado_piloto('900000099')
    # Formato inválido (no 9 dígitos, no E.164 PE) → bloqueado
    assert not wa_pilot_mode.numero_autorizado_piloto('12345')
    assert not wa_pilot_mode.numero_autorizado_piloto('00900000012')  # 10 dígitos


# ── R3C13 — pilot mode: desactivado → todos pasan ─────────────────────────────

def test_r3c13_pilot_mode_desactivado_todos_pasan(monkeypatch):
    monkeypatch.setenv('WA_PILOT_MODE', 'false')
    from app.services import wa_pilot_mode
    import importlib
    importlib.reload(wa_pilot_mode)
    assert wa_pilot_mode.numero_autorizado_piloto('900000099')
    assert wa_pilot_mode.numero_autorizado_piloto('+51900000099')
    # Incluso formatos raros pasan cuando el piloto está desactivado
    assert wa_pilot_mode.numero_autorizado_piloto('12345')


# ── R3C14 — Worker: get_elegibles_reactivacion_fase3b retorna lista ─────────────

def test_r3c14_worker_get_elegibles_reactivacion():
    import sys, os
    sys.path.insert(0, '/Users/gianpierre/Desktop/Prospeccion')
    import motor_wa_fase2 as m2
    from unittest.mock import patch, MagicMock

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        'ok': True,
        'total': 1,
        'items': [{'id': 7, 'numero': '900000314', 'nombre': 'Test 3C', 'reactivaciones': 1}],
    }
    with patch('motor_wa_fase2.requests') as mock_req:
        mock_req.get.return_value = mock_resp
        elegibles = m2.get_elegibles_reactivacion_fase3b('test-key')

    assert len(elegibles) == 1
    assert elegibles[0]['id'] == 7


# ── R3C15 — Worker: enviar_invitacion_reactivacion construye payload correcto ───

def test_r3c15_worker_enviar_invitacion_reactivacion_payload():
    import motor_wa_fase2 as m2
    from unittest.mock import patch, MagicMock

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {'messages': [{'id': 'wamid.test315'}]}
    captured_payload = {}

    def fake_post(url, headers, json, timeout):
        captured_payload.update(json)
        return mock_resp

    with patch('motor_wa_fase2.requests') as mock_req:
        mock_req.post.side_effect = fake_post
        res = m2.enviar_invitacion_reactivacion(
            phone_id='PHONE123', access_token='TOKEN456',
            numero_e164='+51900000315', nombre='Test',
        )

    assert res.get('ok')
    assert res.get('wa_id') == 'wamid.test315'
    assert captured_payload.get('template', {}).get('name') == 'qoricash_reactivacion'
    # Verificar que los payloads de los botones están correctos
    components = captured_payload['template']['components']
    payloads = [c['parameters'][0]['payload'] for c in components if c.get('sub_type') == 'quick_reply']
    assert 'REACTIVAR_SI' in payloads
    assert 'REACTIVAR_NO' in payloads


# ── R3C16 — Worker: sin phone_id → falla sin crashear ─────────────────────────

def test_r3c16_worker_enviar_sin_phone_id_falla_limpio():
    import motor_wa_fase2 as m2
    res = m2.enviar_invitacion_reactivacion(
        phone_id='', access_token='',
        numero_e164='+51900000316', nombre='Test',
    )
    assert not res.get('ok')
    assert 'error' in res
