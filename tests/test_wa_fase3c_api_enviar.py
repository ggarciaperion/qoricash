"""
test_wa_fase3c_api_enviar.py — Tests de regresión para api_enviar con
    restricciones backend: WA_MARKETING_ENABLED y pilot mode.

AE01 — WA_MARKETING_ENABLED=false → 503 desde backend (sin importar roles)
AE02 — WA_PILOT_MODE=true, número no autorizado → piloto_bloqueado en resultado
AE03 — WA_PILOT_MODE=true, lista vacía → todo bloqueado (fail-closed)
"""
import pytest
from unittest.mock import patch, MagicMock


@pytest.fixture(scope='module')
def app():
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-secret-ae',
        'LOGIN_DISABLED': True,
    })
    with _app.app_context():
        from app.extensions import db
        db.create_all()
        yield _app


@pytest.fixture
def client(app):
    return app.test_client()


def _mock_master_user():
    u = MagicMock()
    u.role = 'Master'
    u.is_authenticated = True
    u.is_active = True
    u.is_anonymous = False
    u.get_id.return_value = '1'
    u.id = 1
    return u


# ── AE01 — WA_MARKETING_ENABLED=false → 503 ───────────────────────────────────

def test_ae01_api_enviar_marketing_disabled_503(client, monkeypatch):
    monkeypatch.setenv('WA_MARKETING_ENABLED', 'false')

    with patch('app.routes.wa_prospectos.current_user', _mock_master_user()):
        resp = client.post(
            '/wa-prospectos/api/enviar',
            json={
                'campana': 'Test', 'plantilla': 'qoricash_precio_dia',
                'compra': '3.80', 'venta': '3.85',
                'prospectos': [{'numero': '+51900000001', 'nombre': 'Test'}],
            },
        )
    assert resp.status_code == 503
    data = resp.get_json()
    assert data['ok'] is False
    assert 'WA_MARKETING_ENABLED' in data['error']


# ── AE02 — WA_PILOT_MODE=true, número no autorizado → bloqueado ───────────────

def test_ae02_api_enviar_pilot_bloquea_no_autorizado(client, monkeypatch):
    monkeypatch.setenv('WA_MARKETING_ENABLED', 'true')
    monkeypatch.setenv('WA_PILOT_MODE', 'true')
    monkeypatch.setenv('WA_PILOT_NUMBERS', '900000099')

    # Recargar módulo para que capture el nuevo env
    import importlib
    from app.services import wa_pilot_mode
    importlib.reload(wa_pilot_mode)

    with patch('app.routes.wa_prospectos.current_user', _mock_master_user()), \
         patch('app.routes.wa_prospectos.numero_autorizado_piloto',
               side_effect=lambda n: '900000099' in n):
        resp = client.post(
            '/wa-prospectos/api/enviar',
            json={
                'campana': 'Test', 'plantilla': 'qoricash_precio_dia',
                'compra': '3.80', 'venta': '3.85',
                'prospectos': [
                    {'numero': '900000001', 'nombre': 'No autorizado'},
                    {'numero': '900000099', 'nombre': 'Autorizado'},
                ],
            },
        )

    assert resp.status_code == 200
    data = resp.get_json()
    assert data['ok'] is True
    # Número bloqueado
    bloq = [r for r in data['resultados'] if r['numero'] == '900000001']
    assert bloq and bloq[0]['estado'] == 'piloto_bloqueado'
    assert data['resumen']['piloto_bloqueados'] == 1


# ── AE03 — WA_PILOT_MODE=true, lista vacía → fail-closed, todos bloqueados ────

def test_ae03_api_enviar_pilot_lista_vacia_fail_closed(client, monkeypatch):
    monkeypatch.setenv('WA_MARKETING_ENABLED', 'true')
    monkeypatch.setenv('WA_PILOT_MODE', 'true')
    monkeypatch.setenv('WA_PILOT_NUMBERS', '')

    import importlib
    from app.services import wa_pilot_mode
    importlib.reload(wa_pilot_mode)

    # Fail-closed: pilot mode activo con lista vacía → numero_autorizado_piloto retorna False
    with patch('app.routes.wa_prospectos.current_user', _mock_master_user()), \
         patch('app.routes.wa_prospectos.numero_autorizado_piloto', return_value=False):
        resp = client.post(
            '/wa-prospectos/api/enviar',
            json={
                'campana': 'Test', 'plantilla': 'qoricash_precio_dia',
                'compra': '3.80', 'venta': '3.85',
                'prospectos': [
                    {'numero': '900000001', 'nombre': 'Test1'},
                    {'numero': '900000002', 'nombre': 'Test2'},
                ],
            },
        )

    assert resp.status_code == 200
    data = resp.get_json()
    assert data['ok'] is True
    assert data['resumen']['piloto_bloqueados'] == 2
    assert data['resumen']['enviados'] == 0
