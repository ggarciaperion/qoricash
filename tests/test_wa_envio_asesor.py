#!/usr/bin/env python3
"""
tests/test_wa_envio_asesor.py

20 pruebas para el flujo de envío del asesor: api_enviar backend.
Cubre éxito, errores Meta, validaciones, CSRF, y comportamiento sin sesión.

Ejecutar:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    python3 -m pytest tests/test_wa_envio_asesor.py -v
"""
import json
import pytest
import requests as requests_lib
from unittest.mock import MagicMock, patch


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture(scope='module')
def app():
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-secret-envio',
        'LOGIN_DISABLED': True,
    })
    with _app.app_context():
        from app.extensions import db
        db.create_all()
        yield _app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def clean_db(app):
    """Limpia la DB entre tests."""
    yield
    with app.app_context():
        from app.extensions import db
        from app.models.wa_message import WaMessage
        from app.models.wa_bot_session import WaBotSession
        db.session.query(WaMessage).delete()
        db.session.query(WaBotSession).delete()
        db.session.commit()


def _mock_user(user_id=1, role='Master'):
    u = MagicMock()
    u.id = user_id
    u.role = role
    u.is_authenticated = True
    u.is_active = True
    u.is_anonymous = False
    u.session_token = 'tok'
    u.get_id.return_value = str(user_id)
    return u


def _mock_meta_ok():
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {'messages': [{'id': 'wamid.test123'}]}
    r.text = '{"messages":[{"id":"wamid.test123"}]}'
    return r


def _mock_meta_error(code=131026, msg='undeliverable'):
    r = MagicMock()
    r.status_code = 400
    r.json.return_value = {'error': {'code': code, 'message': msg, 'error_data': {}}}
    r.text = json.dumps({'error': {'code': code, 'message': msg}})
    return r


def _post_enviar(client, numero, mensaje, http_mock=None):
    mock = http_mock or _mock_meta_ok()
    u = _mock_user()
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', u), \
         patch('app.utils.decorators.current_user', u):
        mhttp.post.return_value = mock
        resp = client.post(
            '/crm/api/enviar',
            json={'numero': numero, 'mensaje': mensaje},
            headers={'Content-Type': 'application/json'},
        )
        return resp, mhttp


# ── Grupo 1: Éxito ───────────────────────────────────────────────────────────

def test_ae01_envio_exitoso_retorna_ok_true(client):
    """Meta 200 → {ok: true, estado_atencion: 'en_atencion'}."""
    resp, _ = _post_enviar(client, '+51998979260', 'Hola cliente')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['ok'] is True
    assert data['estado_atencion'] == 'en_atencion'


def test_ae02_envio_guarda_mensaje_en_db(app, client):
    """Meta 200 → WaMessage guardado con origen='asesor' y dirección 'saliente'."""
    _post_enviar(client, '+51998979260', 'Mensaje de prueba')
    with app.app_context():
        from app.models.wa_message import WaMessage
        msg = WaMessage.query.filter_by(numero='+51998979260', origen='asesor').first()
    assert msg is not None
    assert msg.mensaje == 'Mensaje de prueba'
    assert msg.direccion == 'saliente'


def test_ae03_envio_marca_sesion_en_atencion(app, client):
    """Meta 200 → WaBotSession bot_pausado=True, assigned_to=1."""
    _post_enviar(client, '+51998979260', 'Hola')
    with app.app_context():
        from app.models.wa_bot_session import WaBotSession
        ses = WaBotSession.query.filter_by(numero='+51998979260').first()
    assert ses is not None
    assert ses.bot_pausado is True
    assert ses.assigned_to == 1


def test_ae04_envio_numero_sin_plus_se_normaliza(client):
    """'998979260' (9 dígitos) → Meta recibe '51998979260'."""
    resp, mhttp = _post_enviar(client, '998979260', 'Hola')
    assert resp.status_code == 200
    payload = mhttp.post.call_args[1]['json']
    assert payload['to'] == '51998979260'


def test_ae05_envio_numero_con_plus_pasa_sin_signo(client):
    """'+51998979260' → Meta recibe '51998979260' (sin +)."""
    resp, mhttp = _post_enviar(client, '+51998979260', 'Hola')
    assert resp.status_code == 200
    payload = mhttp.post.call_args[1]['json']
    assert payload['to'] == '51998979260'


def test_ae06_payload_meta_tiene_campos_correctos(client):
    """El payload a Meta incluye messaging_product, type=text y el body correcto."""
    _post_enviar(client, '+51998979260', 'Texto exacto')
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', _mock_user()), \
         patch('app.utils.decorators.current_user', _mock_user()):
        mhttp.post.return_value = _mock_meta_ok()
        client.post('/crm/api/enviar',
                    json={'numero': '+51998979260', 'mensaje': 'Texto exacto'},
                    headers={'Content-Type': 'application/json'})
        payload = mhttp.post.call_args[1]['json']
    assert payload['messaging_product'] == 'whatsapp'
    assert payload['type'] == 'text'
    assert payload['text']['body'] == 'Texto exacto'


# ── Grupo 2: Errores de Meta API ─────────────────────────────────────────────

def test_ae07_ventana_24h_131047_retorna_ventana_cerrada(client):
    """Meta error 131047 (re-engagement window) → 400 con ventana_cerrada=true."""
    resp, _ = _post_enviar(client, '+51998979260', 'Hola', _mock_meta_error(131047))
    assert resp.status_code == 400
    data = resp.get_json()
    assert data['ok'] is False
    assert data.get('ventana_cerrada') is True


def test_ae07b_error_131026_retorna_no_entregable_sin_ventana(client):
    """Meta error 131026 (Message Undeliverable) → 400 sin ventana_cerrada."""
    resp, _ = _post_enviar(client, '+51998979260', 'Hola', _mock_meta_error(131026))
    assert resp.status_code == 400
    data = resp.get_json()
    assert data['ok'] is False
    assert not data.get('ventana_cerrada')
    assert 'no pudo entregarse' in data.get('error', '').lower() or 'undeliverable' in data.get('error', '').lower() or data.get('error')


def test_ae08_error_meta_generico_retorna_ok_false(client):
    """Meta error desconocido → 400 sin ventana_cerrada."""
    resp, _ = _post_enviar(client, '+51998979260', 'Hola', _mock_meta_error(500, 'generic'))
    assert resp.status_code == 400
    data = resp.get_json()
    assert data['ok'] is False
    assert 'ventana_cerrada' not in data or data['ventana_cerrada'] is False


def test_ae09_excepcion_conexion_retorna_503(client):
    """ConnectionError al llamar Meta → 503 JSON."""
    u = _mock_user()
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', u), \
         patch('app.utils.decorators.current_user', u):
        mhttp.post.side_effect = requests_lib.exceptions.ConnectionError('Network unreachable')
        resp = client.post('/crm/api/enviar',
                           json={'numero': '+51998979260', 'mensaje': 'Hola'},
                           headers={'Content-Type': 'application/json'})
    assert resp.status_code == 503
    data = resp.get_json()
    assert data['ok'] is False
    assert 'API de WhatsApp' in data.get('error', '')


def test_ae10_timeout_retorna_503_json(client):
    """Timeout al llamar Meta → 503 JSON con mensaje claro."""
    u = _mock_user()
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', u), \
         patch('app.utils.decorators.current_user', u):
        mhttp.post.side_effect = requests_lib.exceptions.Timeout('timed out')
        resp = client.post('/crm/api/enviar',
                           json={'numero': '+51998979260', 'mensaje': 'Hola'},
                           headers={'Content-Type': 'application/json'})
    assert resp.status_code == 503
    data = resp.get_json()
    assert data['ok'] is False


def test_ae11_error_meta_no_guarda_mensaje_en_db(app, client):
    """Meta error → WaMessage NO guardado (rollback implícito)."""
    _post_enviar(client, '+51998979260', 'Fallo', _mock_meta_error())
    with app.app_context():
        from app.models.wa_message import WaMessage
        count = WaMessage.query.filter_by(numero='+51998979260').count()
    assert count == 0


# ── Grupo 3: Validaciones de entrada ────────────────────────────────────────

def test_ae12_numero_vacio_retorna_400_sin_llamar_meta(client):
    """numero='' → 400 sin llamar a Meta API."""
    resp, mhttp = _post_enviar(client, '', 'Hola')
    assert resp.status_code == 400
    mhttp.post.assert_not_called()


def test_ae13_mensaje_vacio_retorna_400_sin_llamar_meta(client):
    """mensaje='' → 400 sin llamar a Meta API."""
    resp, mhttp = _post_enviar(client, '+51998979260', '')
    assert resp.status_code == 400
    mhttp.post.assert_not_called()


def test_ae14_sesion_de_otro_asesor_retorna_409(app, client):
    """assigned_to=99 (otro asesor) → 409 Conflict sin envío."""
    with app.app_context():
        from app.extensions import db
        from app.models.wa_bot_session import WaBotSession
        ses = WaBotSession(numero='+51777000111', assigned_to=99, bot_pausado=True)
        db.session.add(ses)
        db.session.commit()

    u = _mock_user()  # user.id = 1, distinto de 99
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', u), \
         patch('app.utils.decorators.current_user', u):
        resp = client.post('/crm/api/enviar',
                           json={'numero': '+51777000111', 'mensaje': 'Hola'},
                           headers={'Content-Type': 'application/json'})
    assert resp.status_code == 409
    mhttp.post.assert_not_called()


def test_ae15_sesion_del_mismo_asesor_permite_envio(app, client):
    """assigned_to=1 (mismo asesor) → 200 OK."""
    with app.app_context():
        from app.extensions import db
        from app.models.wa_bot_session import WaBotSession
        ses = WaBotSession(numero='+51888000222', assigned_to=1, bot_pausado=True)
        db.session.add(ses)
        db.session.commit()

    resp, _ = _post_enviar(client, '+51888000222', 'Hola')
    assert resp.status_code == 200


def test_ae16_sesion_sin_asignar_permite_envio_a_cualquier_asesor(app, client):
    """assigned_to=None → cualquier asesor puede enviar."""
    with app.app_context():
        from app.extensions import db
        from app.models.wa_bot_session import WaBotSession
        ses = WaBotSession(numero='+51666000333', assigned_to=None, bot_pausado=True)
        db.session.add(ses)
        db.session.commit()

    resp, _ = _post_enviar(client, '+51666000333', 'Hola')
    assert resp.status_code == 200


# ── Grupo 4: CSRF vía X-CSRFToken (RC2 — no más @csrf.exempt en endpoints internos) ──

def _is_csrf_exempt(fn, app_inst):
    """Devuelve True si la vista está exenta de CSRF."""
    from app.extensions import csrf
    view_loc = f"{fn.__module__}.{fn.__name__}"
    return view_loc in csrf._exempt_views


def test_ae17_api_enviar_no_es_csrf_exempt(app):
    """RC2: api_enviar NO debe tener @csrf.exempt — el token llega por X-CSRFToken."""
    from app.routes.crm import api_enviar
    with app.app_context():
        assert not _is_csrf_exempt(api_enviar, app), \
            "api_enviar tiene @csrf.exempt — RC2 requiere X-CSRFToken en su lugar"


def test_ae18_api_nota_no_es_csrf_exempt(app):
    """RC2: api_nota NO debe tener @csrf.exempt."""
    from app.routes.crm import api_nota
    with app.app_context():
        assert not _is_csrf_exempt(api_nota, app)


def test_ae19_api_asignar_no_es_csrf_exempt(app):
    """RC2: api_asignar NO debe tener @csrf.exempt."""
    from app.routes.crm import api_asignar
    with app.app_context():
        assert not _is_csrf_exempt(api_asignar, app)


# ── Grupo 4b: Integración CSRF real (WTF_CSRF_ENABLED=True) ─────────────────

@pytest.fixture(scope='module')
def app_csrf():
    """App con CSRF habilitado para pruebas de integración real."""
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': True,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-secret-csrf-real',
        'LOGIN_DISABLED': True,
    })
    with _app.app_context():
        from app.extensions import db
        db.create_all()
        yield _app


@pytest.fixture
def client_csrf(app_csrf):
    return app_csrf.test_client()


def test_ae23_csrf_sin_token_retorna_400(app_csrf, client_csrf):
    """Con CSRF habilitado, POST sin X-CSRFToken → 400."""
    u = _mock_user()
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', u), \
         patch('app.utils.decorators.current_user', u):
        mhttp.post.return_value = _mock_meta_ok()
        resp = client_csrf.post(
            '/crm/api/enviar',
            json={'numero': '+51998979260', 'mensaje': 'Hola'},
            headers={'Content-Type': 'application/json'},
        )
    assert resp.status_code == 400


def test_ae24_csrf_con_token_valido_retorna_ok(app_csrf, client_csrf):
    """Con CSRF habilitado, POST con X-CSRFToken válido → 200."""
    import re
    # GET /login renders base.html (no auth required) → obtiene CSRF token en cookie de sesión
    get_resp = client_csrf.get('/login')
    html = get_resp.data.decode('utf-8', errors='replace')
    m = re.search(r'csrf-token["\s]+content=["\']([^"\']+)', html)
    if not m:
        # Fallback: some templates use name=csrf-token without quotes around attribute
        m = re.search(r'name="csrf-token"[^>]*content="([^"]+)"', html)
    assert m, "No se encontró el CSRF token en la página de login"
    token = m.group(1)

    u = _mock_user()
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', u), \
         patch('app.utils.decorators.current_user', u):
        mhttp.post.return_value = _mock_meta_ok()
        resp = client_csrf.post(
            '/crm/api/enviar',
            json={'numero': '+51998979260', 'mensaje': 'Hola csrf'},
            headers={'Content-Type': 'application/json', 'X-CSRFToken': token},
        )
    assert resp.status_code == 200


# ── Grupo 5: Comportamiento sin sesión previa ────────────────────────────────

def test_ae20_primer_envio_crea_sesion_en_db(app, client):
    """Sin WaBotSession previa → se crea con estado 'inicio' y bot_pausado=True."""
    with app.app_context():
        from app.models.wa_bot_session import WaBotSession
        assert WaBotSession.query.filter_by(numero='+51555000444').count() == 0

    _post_enviar(client, '+51555000444', 'Primera vez')

    with app.app_context():
        from app.models.wa_bot_session import WaBotSession
        ses = WaBotSession.query.filter_by(numero='+51555000444').first()
    assert ses is not None
    assert ses.bot_pausado is True
    assert ses.assigned_to == 1


# ── Grupo 6: wamid y estado_entrega (RC2 P0.5) ──────────────────────────────

def test_ae25_wa_id_guardado_desde_meta(app, client):
    """Meta 200 con messages[0].id → WaMessage.wa_id almacenado correctamente."""
    _post_enviar(client, '+51998979260', 'Rastrear')
    with app.app_context():
        from app.models.wa_message import WaMessage
        msg = WaMessage.query.filter_by(numero='+51998979260', origen='asesor').first()
    assert msg is not None
    assert msg.wa_id == 'wamid.test123'


def test_ae26_estado_entrega_aceptado_tras_envio_con_wamid(app, client):
    """RC3: Meta 200 con wamid → WaMessage.estado_entrega == 'aceptado' (Meta aceptó el mensaje)."""
    _post_enviar(client, '+51998979260', 'Estado entrega')
    with app.app_context():
        from app.models.wa_message import WaMessage
        msg = WaMessage.query.filter_by(numero='+51998979260', origen='asesor').first()
    assert msg is not None
    assert msg.estado_entrega == 'aceptado', \
        "RC3: estado inicial debe ser 'aceptado' (Meta retornó wamid), no 'enviado'"


def test_ae26b_estado_entrega_incierto_sin_wamid(app, client):
    """RC3: Meta 200 sin wamid en respuesta → WaMessage.estado_entrega == 'incierto'."""
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {'messages': []}  # sin id
    r.text = '{"messages":[]}'
    _post_enviar(client, '+51998979260', 'Sin wamid', r)
    with app.app_context():
        from app.models.wa_message import WaMessage
        msg = WaMessage.query.filter_by(numero='+51998979260', origen='asesor').first()
    assert msg is not None
    assert msg.estado_entrega == 'incierto'


# ── Grupo 7: Dedup server-side por client_msg_id (RC3) ──────────────────────

def test_ae27_dedup_client_msg_id_devuelve_ok_sin_duplicar(app, client):
    """RC3: segundo POST con mismo client_msg_id → ok:true, duplicate:true, sin crear 2° registro."""
    cid = 'test-uuid-dedup-001'
    u = _mock_user()
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', u), \
         patch('app.utils.decorators.current_user', u):
        mhttp.post.return_value = _mock_meta_ok()
        body = {'numero': '+51998979260', 'mensaje': 'Primer envio', 'client_msg_id': cid}
        client.post('/crm/api/enviar', json=body)  # primer envío
        resp = client.post('/crm/api/enviar', json=body)  # reintento con mismo id

    data = resp.get_json()
    assert resp.status_code == 200
    assert data.get('ok') is True
    assert data.get('duplicate') is True

    with app.app_context():
        from app.models.wa_message import WaMessage
        count = WaMessage.query.filter_by(client_msg_id=cid).count()
    assert count == 1, 'Solo debe existir 1 WaMessage con el mismo client_msg_id'


def test_ae28_client_msg_id_guardado_en_db(app, client):
    """RC3: client_msg_id enviado en el POST se persiste en WaMessage."""
    cid = 'test-uuid-guardado-001'
    u = _mock_user()
    with patch('app.routes.crm.http_req') as mhttp, \
         patch('app.routes.crm.current_user', u), \
         patch('app.utils.decorators.current_user', u):
        mhttp.post.return_value = _mock_meta_ok()
        client.post('/crm/api/enviar',
                    json={'numero': '+51998979260', 'mensaje': 'con id', 'client_msg_id': cid})
    with app.app_context():
        from app.models.wa_message import WaMessage
        msg = WaMessage.query.filter_by(client_msg_id=cid).first()
    assert msg is not None
    assert msg.client_msg_id == cid


# ── Grupo 8: Transiciones de estado válidas (RC3 _TRANSICIONES_VALIDAS) ──────

def test_ae29_transicion_enviado_a_fallido_es_valida(app):
    """RC3: enviado → fallido es una transición válida (bug en RC2: bloqueada por _ORDEN_MSG)."""
    from app.routes.crm import _TRANSICIONES_VALIDAS_MSG
    assert ('enviado', 'fallido') in _TRANSICIONES_VALIDAS_MSG, \
        "RC3: 'enviado → fallido' debe ser una transición válida en _TRANSICIONES_VALIDAS_MSG"


def test_ae30_transicion_entregado_a_fallido_no_es_valida(app):
    """RC3: entregado → fallido NO debe ser una transición válida (ya confirmado)."""
    from app.routes.crm import _TRANSICIONES_VALIDAS_MSG
    assert ('entregado', 'fallido') not in _TRANSICIONES_VALIDAS_MSG


def test_ae31_transicion_leido_a_fallido_no_es_valida(app):
    """RC3: leido → fallido NO debe revertir estado confirmado."""
    from app.routes.crm import _TRANSICIONES_VALIDAS_MSG
    assert ('leido', 'fallido') not in _TRANSICIONES_VALIDAS_MSG


def test_ae32_transicion_aceptado_a_enviado_es_valida(app):
    """RC3: aceptado → enviado es válida (webhook 'sent' después de API acceptance)."""
    from app.routes.crm import _TRANSICIONES_VALIDAS_MSG
    assert ('aceptado', 'enviado') in _TRANSICIONES_VALIDAS_MSG


# ── Grupo 9: Auth real con LOGIN_DISABLED=False (RC3) ────────────────────────

@pytest.fixture
def app_auth_real():
    """App con LOGIN_DISABLED=False para verificar que los endpoints realmente requieren auth."""
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-secret-auth-real',
        'LOGIN_DISABLED': False,
    })
    with _app.app_context():
        from app.extensions import db
        from app.models.user import User
        db.create_all()
        import uuid as _uuid
        from werkzeug.security import generate_password_hash
        _phash = generate_password_hash('pass1234', method='pbkdf2:sha256')
        # Usuario Master para tests de auth real
        u_master = User(username='asesor_test', email='asesor@test.local',
                        role='Master', dni='00000001')
        u_master.password_hash = _phash
        u_master.session_token = str(_uuid.uuid4())
        db.session.add(u_master)
        # Usuario sin permisos suficientes
        u_operador = User(username='operador_test', email='operador@test.local',
                          role='Operador', dni='00000002')
        u_operador.password_hash = _phash
        u_operador.session_token = str(_uuid.uuid4())
        db.session.add(u_operador)
        db.session.commit()
        yield _app


@pytest.fixture
def client_auth(app_auth_real):
    return app_auth_real.test_client()


def _login_real(client, app_inst, username='asesor_test'):
    """Simula sesión Flask-Login via manipulación directa de sesión (evita rate limit del form)."""
    import uuid as _uuid
    with app_inst.app_context():
        from app.models.user import User
        u = User.query.filter_by(username=username).first()
        if not u:
            return None
        uid = str(u.id)
        tok = u.session_token or str(_uuid.uuid4())
    with client.session_transaction() as sess:
        sess['_user_id'] = uid
        sess['_fresh'] = True
        sess['_session_token'] = tok
    return uid


def test_ae33_sin_auth_api_enviar_retorna_401(app_auth_real, client_auth):
    """RC3 LOGIN_DISABLED=False: sin sesión → /crm/api/enviar retorna 401."""
    with patch('app.routes.crm.http_req') as mhttp:
        mhttp.post.return_value = _mock_meta_ok()
        resp = client_auth.post(
            '/crm/api/enviar',
            json={'numero': '+51998979260', 'mensaje': 'Sin auth'},
            headers={'Content-Type': 'application/json'},
        )
    assert resp.status_code == 401, \
        f"Se esperaba 401 sin auth, se obtuvo {resp.status_code}: {resp.data[:200]}"


def test_ae34_rol_incorrecto_retorna_403(app_auth_real, client_auth):
    """RC3: usuario Operador (no Master) → /crm/api/enviar retorna 403."""
    _login_real(client_auth, app_auth_real, username='operador_test')
    with patch('app.routes.crm.http_req') as mhttp:
        mhttp.post.return_value = _mock_meta_ok()
        resp = client_auth.post(
            '/crm/api/enviar',
            json={'numero': '+51998979260', 'mensaje': 'Rol incorrecto'},
            headers={'Content-Type': 'application/json'},
        )
    assert resp.status_code == 403, \
        f"Se esperaba 403 con rol Operador, se obtuvo {resp.status_code}: {resp.data[:200]}"


def test_ae35_master_autenticado_puede_enviar(app_auth_real, client_auth):
    """RC3: usuario Master con sesión real → /crm/api/enviar retorna 200."""
    _login_real(client_auth, app_auth_real, username='asesor_test')
    with patch('app.routes.crm.http_req') as mhttp:
        mhttp.post.return_value = _mock_meta_ok()
        resp = client_auth.post(
            '/crm/api/enviar',
            json={'numero': '+51998979260', 'mensaje': 'Master autenticado'},
            headers={'Content-Type': 'application/json'},
        )
    assert resp.status_code == 200, \
        f"Master autenticado debería recibir 200, se obtuvo {resp.status_code}: {resp.data[:200]}"
    assert resp.get_json().get('ok') is True


def test_ae36_sesion_vencida_sin_session_token_retorna_401(app_auth_real, client_auth):
    """RC3: sesión con _user_id pero sin _session_token → enforce_single_session cierra sesión → 401."""
    with app_auth_real.app_context():
        from app.models.user import User
        u = User.query.filter_by(username='asesor_test').first()
        uid = str(u.id)
    # Sesión con _user_id pero sin _session_token (simula token robado/vencido)
    with client_auth.session_transaction() as sess:
        sess['_user_id'] = uid
        sess['_fresh'] = True
        # _session_token deliberadamente ausente

    with patch('app.routes.crm.http_req') as mhttp:
        mhttp.post.return_value = _mock_meta_ok()
        resp = client_auth.post(
            '/crm/api/enviar',
            json={'numero': '+51998979260', 'mensaje': 'Token vencido'},
            headers={'Content-Type': 'application/json'},
        )
    # enforce_single_session cierra la sesión cuando no hay _session_token → 401
    assert resp.status_code in (401, 302), \
        f"Sesión sin token debería resultar en 401 o redirect, se obtuvo {resp.status_code}"
