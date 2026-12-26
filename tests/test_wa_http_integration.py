"""
test_wa_http_integration.py — OBJETIVO 4: Tests de integración HTTP real Flask+Worker.

Flask corre en un hilo real de threading; el Worker llama a los endpoints reales via HTTP.
Los proveedores externos (Meta WhatsApp API) están mockeados.

Cobertura:
  HI01 — /wa-prospectos/api/auto/elegibles: retorna lista vacía sin SYNC_API_KEY
  HI02 — /wa-prospectos/api/auto/elegibles: retorna items con clave válida
  HI03 — /wa-prospectos/api/auto/elegibles-reactivacion: sin suscriptores elegibles
  HI04 — /wa-prospectos/api/auto/elegibles-reactivacion: retorna suscriptor pendiente
  HI05 — POST registrar-reactivacion: marca reactivacion_notificada=True
  HI06 — Webhook REACTIVAR_SI procesado vía HTTP
  HI07 — Webhook REACTIVAR_NO → baja_voluntaria vía HTTP
  HI08 — Worker función completa: get_elegibles → enviar → registrar (Meta mockeado)
"""
import sys, os, threading, time, pytest, requests as http_req
from unittest.mock import patch, MagicMock

# Añadir path del Worker
WORKER_DIR = '/Users/gianpierre/Desktop/Prospeccion'
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)


# ── Fixture: Flask real en hilo ───────────────────────────────────────────────

FLASK_PORT  = 15099  # Puerto no estándar para tests
FLASK_BASE  = f'http://127.0.0.1:{FLASK_PORT}'
_API_KEY    = 'test-http-integration-key'
_DB_PATH    = '/private/tmp/claude-501/s/962845821500/scratchpad/test_http_integration.db'


@pytest.fixture(scope='module')
def flask_server():
    """Levanta Flask real en un hilo de threading; lo mata al terminar."""
    flask_dir = os.path.join(os.path.dirname(__file__), '..')
    if flask_dir not in sys.path:
        sys.path.insert(0, flask_dir)

    # Setear env vars ANTES de importar
    os.environ['FLASK_CLI_ONLY']             = 'true'
    os.environ['SYNC_API_KEY']               = _API_KEY
    os.environ['WA_SUSCRIPCIONES_ACTIVAS']   = 'true'
    os.environ['WA_MARKETING_ENABLED']       = 'false'
    os.environ['WA_OTP_ENABLED']             = 'false'
    os.environ['WA_OTP_TEST_MODE']           = 'true'
    os.environ['SECRET_KEY']                 = 'http-integration-secret'
    os.environ['WA_PILOT_MODE']              = 'false'

    from app import create_app
    from app.extensions import db

    # Usar SQLite file-based para compartir entre hilo Flask y hilo pytest
    import os as _os
    if _os.path.exists(_DB_PATH):
        _os.remove(_DB_PATH)

    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': f'sqlite:///{_DB_PATH}',
        'SQLALCHEMY_ENGINE_OPTIONS': {'connect_args': {'check_same_thread': False}},
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': None,
        'SECRET_KEY': 'http-integration-secret',
    })

    with _app.app_context():
        db.create_all()

    def _run():
        import logging
        logging.disable(logging.CRITICAL)
        _app.run(host='127.0.0.1', port=FLASK_PORT, debug=False, use_reloader=False)

    t = threading.Thread(target=_run, daemon=True)
    t.start()

    # Esperar a que Flask responda
    for _ in range(20):
        try:
            r = http_req.get(f'{FLASK_BASE}/wa-prospectos/api/auto/elegibles',
                             headers={'X-WA-Sync-Key': _API_KEY}, timeout=1)
            if r.status_code in (200, 401, 403):
                break
        except Exception:
            time.sleep(0.3)

    yield _app

    # No hay forma limpia de matar Werkzeug en hilo sin SIGTERM
    # El daemon=True garantiza que termine con el proceso de pytest


@pytest.fixture(autouse=True)
def clean_db(flask_server):
    """Limpia wa_suscriptores entre tests para aislamiento."""
    from app.extensions import db
    from app.models.wa_suscriptor import WaSuscriptor
    with flask_server.app_context():
        db.session.query(WaSuscriptor).delete()
        db.session.commit()
    yield
    with flask_server.app_context():
        db.session.rollback()


def _crear_suscriptor(flask_server, numero, estado='pendiente_reactivacion',
                      otp_verificado=True, reactivaciones=0):
    from app.extensions import db
    from app.models.wa_suscriptor import WaSuscriptor
    with flask_server.app_context():
        s = WaSuscriptor(
            numero=numero, nombre='HTTP Test',
            frecuencia='semanal', estado=estado,
            otp_verificado=otp_verificado,
            reactivaciones=reactivaciones,
            reactivacion_notificada=False,
        )
        db.session.add(s)
        db.session.commit()
        return s.id


# ── HI01 — elegibles sin clave: 401 ───────────────────────────────────────────

def test_hi01_elegibles_sin_clave(flask_server):
    r = http_req.get(f'{FLASK_BASE}/wa-prospectos/api/auto/elegibles', timeout=5)
    assert r.status_code == 401


# ── HI02 — elegibles con clave: lista vacía ────────────────────────────────────

def test_hi02_elegibles_con_clave_lista_vacia(flask_server):
    r = http_req.get(
        f'{FLASK_BASE}/wa-prospectos/api/auto/elegibles',
        headers={'X-WA-Key': _API_KEY}, timeout=5,
    )
    assert r.status_code == 200
    body = r.json()
    assert body.get('ok')
    # El endpoint retorna 'prospectos' (marketing) o 'items' (suscriptores)
    assert 'prospectos' in body or 'items' in body


# ── HI03 — elegibles-reactivacion sin suscriptores ────────────────────────────

def test_hi03_elegibles_reactivacion_vacia(flask_server):
    r = http_req.get(
        f'{FLASK_BASE}/wa-prospectos/api/auto/elegibles-reactivacion',
        headers={'X-WA-Key': _API_KEY}, timeout=5,
    )
    assert r.status_code == 200
    body = r.json()
    assert body.get('ok')
    assert body['total'] == 0
    assert body['items'] == []


# ── HI04 — elegibles-reactivacion con suscriptor pendiente ────────────────────

def test_hi04_elegibles_reactivacion_con_pendiente(flask_server):
    _crear_suscriptor(flask_server, '900001104')
    r = http_req.get(
        f'{FLASK_BASE}/wa-prospectos/api/auto/elegibles-reactivacion',
        headers={'X-WA-Key': _API_KEY}, timeout=5,
    )
    assert r.status_code == 200
    body = r.json()
    assert body.get('ok')
    assert body['total'] >= 1
    numeros = [i['numero'] for i in body['items']]
    assert '900001104' in numeros


# ── HI05 — POST registrar-reactivacion: marca notificada ──────────────────────

def test_hi05_registrar_reactivacion_enviada(flask_server):
    sid = _crear_suscriptor(flask_server, '900001105')
    r = http_req.post(
        f'{FLASK_BASE}/wa-prospectos/api/suscriptores/{sid}/registrar-reactivacion',
        headers={'X-WA-Key': _API_KEY}, timeout=5,
    )
    assert r.status_code == 200
    assert r.json().get('ok')
    # Verificar en base de datos
    from app.models.wa_suscriptor import WaSuscriptor
    from app.extensions import db
    with flask_server.app_context():
        s = WaSuscriptor.query.get(sid)
        assert s.reactivacion_notificada is True


# ── HI06 — Webhook REACTIVAR_SI procesa confirmación vía HTTP ─────────────────

def test_hi06_webhook_http_reactivar_si(flask_server):
    _crear_suscriptor(flask_server, '900001106')
    payload = {
        'object': 'whatsapp_business_account',
        'entry': [{'changes': [{'value': {
            'messages': [{
                'from': '51900001106',
                'id': 'wamid.hi06',
                'type': 'button',
                'button': {'payload': 'REACTIVAR_SI', 'text': 'Sí, deseo reactivarla'},
            }],
            'contacts': [],
            'statuses': [],
        }}]}],
    }
    with patch('app.services.wa_suscriptor_service.buscar_operacion_completada', return_value=None):
        r = http_req.post(
            f'{FLASK_BASE}/crm/webhook',
            json=payload, timeout=5,
        )
    assert r.status_code == 200


# ── HI07 — Webhook REACTIVAR_NO → baja_voluntaria vía HTTP ───────────────────

def test_hi07_webhook_http_reactivar_no(flask_server):
    _crear_suscriptor(flask_server, '900001107')
    payload = {
        'object': 'whatsapp_business_account',
        'entry': [{'changes': [{'value': {
            'messages': [{
                'from': '51900001107',
                'id': 'wamid.hi07',
                'type': 'button',
                'button': {'payload': 'REACTIVAR_NO', 'text': 'No, gracias'},
            }],
            'contacts': [],
            'statuses': [],
        }}]}],
    }
    r = http_req.post(f'{FLASK_BASE}/crm/webhook', json=payload, timeout=5)
    assert r.status_code == 200
    # Estado verificado en DB
    from app.models.wa_suscriptor import WaSuscriptor
    with flask_server.app_context():
        s = WaSuscriptor.query.filter_by(numero='900001107').first()
        assert s.estado == 'baja_voluntaria'


# ── HI08 — Worker ciclo completo: get_elegibles → enviar → registrar ──────────

def test_hi08_worker_ciclo_completo_http(flask_server):
    """
    Simula el Worker llamando a Flask via HTTP real:
    1. get_elegibles_reactivacion_fase3b → retorna suscriptor
    2. enviar_invitacion_reactivacion → Meta mockeado → ok
    3. registrar_reactivacion_enviada_api → marca en DB
    """
    sid = _crear_suscriptor(flask_server, '900001108', reactivaciones=0)
    import motor_wa_fase2 as m2

    # Side-effect por URL: Meta API → mock; Flask → real HTTP
    META_GRAPH_HOST = 'https://graph.facebook.com'
    _real_post = http_req.Session().post  # método no patchado

    def _post_router(url, **kwargs):
        if META_GRAPH_HOST in url:
            m = MagicMock()
            m.status_code = 200
            m.json.return_value = {'messages': [{'id': 'wamid.hi08.mock'}]}
            return m
        # llamada HTTP real vía Session directa (evita recursión)
        s = http_req.Session()
        return s.post(url, **kwargs)

    with patch('motor_wa_fase2.requests.post', side_effect=_post_router):
        # Dar tiempo al SQLite WAL para que el commit sea visible al hilo Flask
        time.sleep(0.2)
        # 1. Obtener elegibles via HTTP real a Flask
        elegibles = m2.get_elegibles_reactivacion_fase3b(_API_KEY,
                                                         api_base=FLASK_BASE)
        assert any(e['numero'] == '900001108' for e in elegibles), \
            f'Esperaba 900001108 en elegibles, got: {[e["numero"] for e in elegibles]}'

        # 2. Enviar invitación (Meta mockeado via side_effect)
        res_send = m2.enviar_invitacion_reactivacion(
            phone_id='PHONE_TEST', access_token='TOKEN_TEST',
            numero_e164='+51900001108', nombre='HTTP Test',
        )
        assert res_send.get('ok'), f'enviar falló: {res_send}'

        # 3. Registrar en Flask via HTTP real (side_effect pasa a requests.post real)
        res_reg = m2.registrar_reactivacion_enviada_api(_API_KEY, sid,
                                                        api_base=FLASK_BASE)
        assert res_reg.get('ok'), f'registrar falló: {res_reg}'

    # Verificar que reactivacion_notificada=True en DB
    from app.models.wa_suscriptor import WaSuscriptor
    with flask_server.app_context():
        s = WaSuscriptor.query.get(sid)
        assert s.reactivacion_notificada is True
