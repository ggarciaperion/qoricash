"""
test_wa_fase3c_api_enviar.py — Regresión para api_enviar: kill switch WA_MARKETING_ENABLED.

AE01 — WA_MARKETING_ENABLED=false → 503 desde backend (sin importar roles)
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
