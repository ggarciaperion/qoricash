"""
test_wa_otp_delivery.py — Tests para get_adapter() y MetaWaAdapter.

OTP01 — WA_OTP_ENABLED=false → NullAdapter
OTP02 — WA_OTP_ENABLED=true, sin phone_id/token → NullAdapter (con log warning)
OTP03 — Fallback a WA_PHONE_NUMBER_ID/WA_ACCESS_TOKEN cuando OTP-específicas están vacías
OTP04 — WA_OTP_ENABLED=true + vars presentes → MetaWaAdapter con URL correcta
OTP05 — MetaWaAdapter payload incluye componente button (COPY_CODE) con el código
OTP06 — MetaWaAdapter devuelve ok=True cuando Meta responde 200 con messages[]
"""
import os
import pytest
from unittest.mock import patch, MagicMock


def _clear_otp_env(monkeypatch):
    for k in ('WA_OTP_ENABLED', 'WA_OTP_PHONE_ID', 'WA_OTP_ACCESS_TOKEN',
              'WA_OTP_TEMPLATE', 'WA_PHONE_NUMBER_ID', 'WA_ACCESS_TOKEN',
              'WA_OTP_TEST_MODE', 'FLASK_ENV', 'TESTING'):
        monkeypatch.delenv(k, raising=False)


def test_OTP01_null_adapter_por_defecto(monkeypatch):
    _clear_otp_env(monkeypatch)
    from app.services.wa_otp_delivery import get_adapter, NullAdapter
    assert isinstance(get_adapter(), NullAdapter)


def test_OTP02_otp_enabled_sin_credenciales_usa_null(monkeypatch):
    _clear_otp_env(monkeypatch)
    monkeypatch.setenv('WA_OTP_ENABLED', 'true')
    from app.services import wa_otp_delivery
    # Reload para que tome nuevos env vars
    import importlib; importlib.reload(wa_otp_delivery)
    from app.services.wa_otp_delivery import get_adapter, NullAdapter
    assert isinstance(get_adapter(), NullAdapter)


def test_OTP03_fallback_a_vars_globales(monkeypatch):
    _clear_otp_env(monkeypatch)
    monkeypatch.setenv('WA_OTP_ENABLED', 'true')
    monkeypatch.setenv('WA_PHONE_NUMBER_ID', '1244565625400838')
    monkeypatch.setenv('WA_ACCESS_TOKEN', 'fake-token')
    from app.services import wa_otp_delivery
    import importlib; importlib.reload(wa_otp_delivery)
    from app.services.wa_otp_delivery import get_adapter, MetaWaAdapter
    adapter = get_adapter()
    assert isinstance(adapter, MetaWaAdapter)
    assert adapter._phone_id == '1244565625400838'


def test_OTP04_meta_adapter_url_correcta(monkeypatch):
    _clear_otp_env(monkeypatch)
    monkeypatch.setenv('WA_OTP_ENABLED', 'true')
    monkeypatch.setenv('WA_OTP_PHONE_ID', '12345')
    monkeypatch.setenv('WA_OTP_ACCESS_TOKEN', 'tok')
    from app.services import wa_otp_delivery
    import importlib; importlib.reload(wa_otp_delivery)
    from app.services.wa_otp_delivery import get_adapter, MetaWaAdapter
    adapter = get_adapter()
    assert isinstance(adapter, MetaWaAdapter)
    assert '12345/messages' in adapter._url


def test_OTP05_payload_incluye_button_copy_code(monkeypatch):
    _clear_otp_env(monkeypatch)
    monkeypatch.setenv('WA_OTP_ENABLED', 'true')
    monkeypatch.setenv('WA_OTP_PHONE_ID', '12345')
    monkeypatch.setenv('WA_OTP_ACCESS_TOKEN', 'tok')
    from app.services import wa_otp_delivery
    import importlib; importlib.reload(wa_otp_delivery)
    from app.services.wa_otp_delivery import MetaWaAdapter

    captured = {}

    def mock_post(url, json=None, headers=None, timeout=10):
        captured['json'] = json
        m = MagicMock()
        m.status_code = 200
        m.json.return_value = {'messages': [{'id': 'wamid.test'}]}
        return m

    adapter = MetaWaAdapter(phone_id='12345', access_token='tok',
                             template_name='qoricash_verificacion_otp')
    with patch('requests.post', mock_post):
        result = adapter.enviar('+51906237356', '654321')

    assert result.ok is True
    components = captured['json']['template']['components']
    types = [c['type'] for c in components]
    assert 'body' in types
    assert 'button' in types
    btn = next(c for c in components if c['type'] == 'button')
    assert btn['sub_type'] == 'url'
    assert btn['parameters'][0]['text'] == '654321'


def test_OTP06_meta_adapter_exito_completo(monkeypatch):
    _clear_otp_env(monkeypatch)
    from app.services.wa_otp_delivery import MetaWaAdapter

    def mock_post(url, json=None, headers=None, timeout=10):
        m = MagicMock()
        m.status_code = 200
        m.json.return_value = {'messages': [{'id': 'wamid.test123'}]}
        return m

    adapter = MetaWaAdapter(phone_id='12345', access_token='tok',
                             template_name='qoricash_verificacion_otp')
    with patch('requests.post', mock_post):
        result = adapter.enviar('+51906237356', '999888')

    assert result.ok is True
    assert result.estado == 'enviado'
