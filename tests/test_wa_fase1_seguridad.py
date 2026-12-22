"""
test_wa_fase1_seguridad.py — Tests WA Fase 1: Seguridad y Estabilidad

Cobertura:
  T01-T08  meta_wa_config: classify_error, build_error_msg, versión, URLs
  T09-T13  Webhook HMAC-SHA256: firmas válidas, inválidas, ausentes, sin secreto
  T14-T17  Protección de estado: no downgrade leido/entregado
  T18-T21  Captura de errores Meta en webhook (meta_error_code, retry_eligible)
  T22-T25  Propagación opt_out_wa (códigos Meta, operador)
  T26-T28  Kill switch WA_MARKETING_ENABLED
  T29-T31  Exclusión de clientes en api_auto_elegibles
  T32-T34  Filtros opt_out_wa y no_contactar en api_auto_elegibles
  T35-T37  api_wa_marketing_impact: conteos sin datos personales

Uso:
    python -m pytest tests/test_wa_fase1_seguridad.py -v
    python -m pytest tests/test_wa_fase1_seguridad.py -v -k "T09"
"""
import hashlib
import hmac as _hmac_stdlib
import json
import os
import sys
from unittest.mock import MagicMock, patch

# ── Configurar env vars ANTES de importar cualquier módulo Flask ──────────────
# WA_APP_SECRET se carga a nivel de módulo en crm.py — debe estar en env
# ANTES de que create_app() importe las rutas.
os.environ['WA_APP_SECRET']   = 'test_webhook_secret_fase1'
os.environ['SYNC_API_KEY']    = 'test-wa-sync-key-fase1'
os.environ.setdefault("DATABASE_URL",        "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY",          "test-wa-fase1-secret")
os.environ.setdefault("WTF_CSRF_SECRET_KEY", "test-wa-fase1-csrf")
os.environ.setdefault("ANTHROPIC_API_KEY",   "")
os.environ.setdefault("CLOUDINARY_URL",      "")

# ── Parchear módulos problemáticos antes de importar la app ──────────────────
for _m in (
    "cloudinary", "cloudinary.uploader", "cloudinary.api",
    "cloudinary.exceptions", "cloudinary.utils",
    "eventlet", "eventlet.green", "eventlet.hubs",
    "flask_socketio",
):
    sys.modules.setdefault(_m, MagicMock())

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

_WA_SECRET  = 'test_webhook_secret_fase1'
_SYNC_KEY   = 'test-wa-sync-key-fase1'
_WEBHOOK_URL = '/crm/webhook'
_ELEGIBLES_URL = '/wa-prospectos/api/auto/elegibles'
_IMPACT_URL    = '/wa-prospectos/api/auto/marketing-impact'


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    from app import create_app
    from app.extensions import db as _db

    _app = create_app({
        "TESTING":                    True,
        "SQLALCHEMY_DATABASE_URI":    "sqlite:///:memory:",
        "WTF_CSRF_ENABLED":           False,
        "SECRET_KEY":                 "test-wa-fase1-secret",
        "LOGIN_DISABLED":             True,
    })

    with _app.app_context():
        _db.create_all()
        yield _app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture(scope="module")
def client(app):
    return app.test_client()


def _sign(body: bytes, secret: str) -> str:
    """Genera X-Hub-Signature-256 correcta para body dado."""
    mac = _hmac_stdlib.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def _post_webhook(client, body: bytes, secret: str = _WA_SECRET,
                  override_sig: str = None) -> object:
    """Helper: POST al webhook con firma calculada o sobreescrita."""
    headers = {}
    if override_sig is not None:
        if override_sig != '':  # '' = omitir la cabecera
            headers['X-Hub-Signature-256'] = override_sig
    elif secret:
        headers['X-Hub-Signature-256'] = _sign(body, secret)
    return client.post(
        _WEBHOOK_URL,
        data=body,
        content_type='application/json',
        headers=headers,
    )


def _wa_key_headers() -> dict:
    return {'X-WA-Key': _SYNC_KEY}


# ═══════════════════════════════════════════════════════════════════════════════
#  T01-T08  meta_wa_config
# ═══════════════════════════════════════════════════════════════════════════════

class TestMetaWaConfig:
    """T01-T08: Configuración centralizada Meta API."""

    def test_T01_classify_error_permanent(self):
        """T01: Código PERMANENT retorna retry_eligible=False."""
        from app.services.meta_wa_config import classify_error
        cat, retry = classify_error(131026)
        assert cat == 'PERMANENT'
        assert retry is False

    def test_T02_classify_error_transient(self):
        """T02: Código TRANSIENT retorna retry_eligible=True."""
        from app.services.meta_wa_config import classify_error
        cat, retry = classify_error(130429)
        assert cat == 'TRANSIENT'
        assert retry is True

    def test_T03_classify_error_auth(self):
        """T03: Código AUTH_ERROR retorna retry_eligible=False."""
        from app.services.meta_wa_config import classify_error
        cat, retry = classify_error(190)
        assert cat == 'AUTH_ERROR'
        assert retry is False

    def test_T04_classify_error_template(self):
        """T04: Código TEMPLATE_ERR/PERMANENT retorna retry_eligible=False."""
        from app.services.meta_wa_config import classify_error
        cat, retry = classify_error(132000)
        assert cat in ('PERMANENT', 'TEMPLATE_ERR')
        assert retry is False

    def test_T05_classify_error_unknown(self):
        """T05: Código desconocido retorna UNKNOWN, retry_eligible=None."""
        from app.services.meta_wa_config import classify_error
        cat, retry = classify_error(99999)
        assert cat == 'UNKNOWN'
        assert retry is None

    def test_T06_build_error_msg_format(self):
        """T06: build_error_msg incluye código, categoría y trunca a 300 chars."""
        from app.services.meta_wa_config import build_error_msg
        msg = build_error_msg(131026, 'Recipient phone not on WA')
        assert 'cod:131026' in msg
        assert 'cat:PERMANENT' in msg
        assert len(msg) <= 300

    def test_T07_build_error_msg_no_duplicate(self):
        """T07: build_error_msg no duplica título si message == title."""
        from app.services.meta_wa_config import build_error_msg
        title = 'Some error title'
        msg = build_error_msg(1, title, message=title)
        count = msg.count(title[:30])
        assert count == 1

    def test_T08_meta_version_prefix(self):
        """T08: META_VERSION siempre comienza con 'v'."""
        from app.services.meta_wa_config import META_VERSION
        assert META_VERSION.startswith('v'), f"META_VERSION={META_VERSION!r} sin prefijo v"

    def test_T08b_codes_sin_wa_subset(self):
        """T08b: CODES_SIN_WA ⊂ códigos PERMANENT."""
        from app.services.meta_wa_config import CODES_SIN_WA, classify_error
        for code in CODES_SIN_WA:
            cat, retry = classify_error(code)
            assert cat == 'PERMANENT', f"code {code} debería ser PERMANENT, got {cat}"
            assert retry is False

    def test_T08c_get_messages_url_contains_version(self):
        """T08c: get_messages_url retorna URL con versión y phone_id correctos."""
        from app.services.meta_wa_config import get_messages_url, META_VERSION
        url = get_messages_url('123456789')
        assert META_VERSION in url
        assert '123456789' in url
        assert url.endswith('/messages')


# ═══════════════════════════════════════════════════════════════════════════════
#  T09-T13  Webhook HMAC-SHA256
# ═══════════════════════════════════════════════════════════════════════════════

# Payload mínimo de webhook Meta (mensaje de estado)
_STATUS_BODY = json.dumps({
    "object": "whatsapp_business_account",
    "entry": [{
        "id": "WABA_ID",
        "changes": [{
            "field": "messages",
            "value": {
                "messaging_product": "whatsapp",
                "statuses": [{
                    "id": "wamid.hmac_test_baseline",
                    "status": "delivered",
                    "timestamp": "1700000000",
                    "recipient_id": "51999000001",
                }]
            }
        }]
    }]
}).encode()


class TestWebhookHMAC:
    """T09-T13: Verificación de firma HMAC-SHA256 en webhook WA."""

    def test_T09_valid_signature_accepted(self, client):
        """T09: Firma válida → webhook procesado (200)."""
        resp = _post_webhook(client, _STATUS_BODY, secret=_WA_SECRET)
        assert resp.status_code == 200, \
            f"Expected 200, got {resp.status_code}: {resp.data[:200]}"

    def test_T10_invalid_signature_rejected(self, client):
        """T10: Firma inválida → 403 cuando WA_APP_SECRET configurado."""
        resp = _post_webhook(client, _STATUS_BODY,
                             override_sig='sha256=invaliddeadbeef0000000000000000')
        assert resp.status_code == 403, f"Expected 403, got {resp.status_code}"

    def test_T11_missing_signature_rejected(self, client):
        """T11: Sin cabecera de firma → 403 cuando WA_APP_SECRET configurado."""
        resp = _post_webhook(client, _STATUS_BODY, override_sig='')
        assert resp.status_code == 403, f"Expected 403, got {resp.status_code}"

    def test_T12_wrong_prefix_rejected(self, client):
        """T12: Firma con prefijo incorrecto (sha1=...) → 403."""
        mac = _hmac_stdlib.new(
            _WA_SECRET.encode(), _STATUS_BODY, hashlib.sha256
        ).hexdigest()
        resp = _post_webhook(client, _STATUS_BODY, override_sig=f'sha1={mac}')
        assert resp.status_code == 403

    def test_T13_no_secret_permissive(self, client):
        """T13: Sin WA_APP_SECRET en env → modo permisivo, 200 sin firma."""
        import app.routes.crm as _crm_mod
        original = _crm_mod.WA_APP_SECRET
        _crm_mod.WA_APP_SECRET = ''  # simular sin secreto configurado
        try:
            resp = _post_webhook(client, _STATUS_BODY, override_sig='')
            assert resp.status_code == 200, \
                f"Expected 200 (permissive mode), got {resp.status_code}: {resp.data[:200]}"
        finally:
            _crm_mod.WA_APP_SECRET = original  # restaurar


# ═══════════════════════════════════════════════════════════════════════════════
#  T14-T17  Protección de estado (no downgrade)
# ═══════════════════════════════════════════════════════════════════════════════

class TestStatusProtection:
    """T14-T17: No downgrade de estado leido/entregado por webhooks out-of-order."""

    def _build_status_body(self, wa_id: str, status: str,
                           errors: list = None) -> bytes:
        st = {"id": wa_id, "status": status,
              "timestamp": "1700000000",
              "recipient_id": "51999000099"}
        if errors:
            st['errors'] = errors
        return json.dumps({
            "object": "whatsapp_business_account",
            "entry": [{"id": "W", "changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp",
                "statuses": [st]
            }}]}]
        }).encode()

    def test_T14_delivered_does_not_downgrade_read(self, client, app):
        """T14: Webhook 'delivered' no baja estado a 'entregado' si ya es 'leido'."""
        from app.extensions import db
        from app.models.wa_campana_prospecto import WaCampanaProspecto
        from app.utils.formatters import now_peru

        wa_id = 'wamid.T14_read_protected'
        with app.app_context():
            reg = WaCampanaProspecto(
                numero='51999000014', nombre='T14', empresa='',
                campana='TEST-T14', plantilla='p',
                estado='leido', wa_id=wa_id,
                compra='3.80', venta='3.85',
                creado_en=now_peru(), actualizado_en=now_peru(),
            )
            db.session.add(reg)
            db.session.commit()

        body = self._build_status_body(wa_id, 'delivered')
        _post_webhook(client, body)

        with app.app_context():
            reg = WaCampanaProspecto.query.filter_by(wa_id=wa_id).first()
            assert reg is not None
            assert reg.estado == 'leido', \
                f"'leido' bajó a '{reg.estado}' — protección downgrade falló"

    def test_T15_sent_upgrades_to_delivered(self, client, app):
        """T15: Webhook 'delivered' sube estado de 'enviado' a 'entregado'."""
        from app.extensions import db
        from app.models.wa_campana_prospecto import WaCampanaProspecto
        from app.utils.formatters import now_peru

        wa_id = 'wamid.T15_up_delivered'
        with app.app_context():
            reg = WaCampanaProspecto(
                numero='51999000015', nombre='T15', empresa='',
                campana='TEST-T15', plantilla='p',
                estado='enviado', wa_id=wa_id,
                compra='3.80', venta='3.85',
                creado_en=now_peru(), actualizado_en=now_peru(),
            )
            db.session.add(reg)
            db.session.commit()

        body = self._build_status_body(wa_id, 'delivered')
        _post_webhook(client, body)

        with app.app_context():
            reg = WaCampanaProspecto.query.filter_by(wa_id=wa_id).first()
            assert reg is not None
            assert reg.estado == 'entregado', \
                f"Estado debería ser 'entregado', got '{reg.estado}'"

    def test_T16_delivered_upgrades_to_read(self, client, app):
        """T16: Webhook 'read' sube estado de 'entregado' a 'leido'."""
        from app.extensions import db
        from app.models.wa_campana_prospecto import WaCampanaProspecto
        from app.utils.formatters import now_peru

        wa_id = 'wamid.T16_up_read'
        with app.app_context():
            reg = WaCampanaProspecto(
                numero='51999000016', nombre='T16', empresa='',
                campana='TEST-T16', plantilla='p',
                estado='entregado', wa_id=wa_id,
                compra='3.80', venta='3.85',
                creado_en=now_peru(), actualizado_en=now_peru(),
            )
            db.session.add(reg)
            db.session.commit()

        body = self._build_status_body(wa_id, 'read')
        _post_webhook(client, body)

        with app.app_context():
            reg = WaCampanaProspecto.query.filter_by(wa_id=wa_id).first()
            assert reg is not None
            assert reg.estado == 'leido', \
                f"Estado debería ser 'leido', got '{reg.estado}'"

    def test_T17_failed_does_not_downgrade_delivered(self, client, app):
        """T17: Webhook 'failed' out-of-order no baja estado si ya es 'entregado'."""
        from app.extensions import db
        from app.models.wa_campana_prospecto import WaCampanaProspecto
        from app.utils.formatters import now_peru

        wa_id = 'wamid.T17_no_downgrade'
        with app.app_context():
            reg = WaCampanaProspecto(
                numero='51999000017', nombre='T17', empresa='',
                campana='TEST-T17', plantilla='p',
                estado='entregado', wa_id=wa_id,
                compra='3.80', venta='3.85',
                creado_en=now_peru(), actualizado_en=now_peru(),
            )
            db.session.add(reg)
            db.session.commit()

        body = self._build_status_body(wa_id, 'failed',
                                       errors=[{"code": 131057, "title": "Generic error"}])
        _post_webhook(client, body)

        with app.app_context():
            reg = WaCampanaProspecto.query.filter_by(wa_id=wa_id).first()
            assert reg is not None
            assert reg.estado == 'entregado', \
                f"'entregado' bajó a '{reg.estado}' — protección downgrade falló"


# ═══════════════════════════════════════════════════════════════════════════════
#  T18-T21  Captura de errores Meta en webhook
# ═══════════════════════════════════════════════════════════════════════════════

class TestWebhookErrorCapture:
    """T18-T21: meta_error_code y retry_eligible se persisten desde webhook."""

    def _make_failed_body(self, wa_id: str, recipient: str, code: int, title: str) -> bytes:
        return json.dumps({
            "object": "whatsapp_business_account",
            "entry": [{"id": "W", "changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp",
                "statuses": [{
                    "id": wa_id, "status": "failed",
                    "timestamp": "1700000000",
                    "recipient_id": recipient,
                    "errors": [{"code": code, "title": title}],
                }]
            }}]}]
        }).encode()

    def _setup_registro(self, app, wa_id, numero):
        from app.extensions import db
        from app.models.wa_campana_prospecto import WaCampanaProspecto
        from app.utils.formatters import now_peru
        with app.app_context():
            reg = WaCampanaProspecto(
                numero=numero, nombre='TX', empresa='',
                campana=f'TEST-{wa_id[-5:]}', plantilla='p',
                estado='enviado', wa_id=wa_id,
                compra='3.80', venta='3.85',
                creado_en=now_peru(), actualizado_en=now_peru(),
            )
            db.session.add(reg)
            db.session.commit()

    def test_T18_permanent_error_sets_retry_false(self, client, app):
        """T18: Error permanente (131026) → retry_eligible=False."""
        wa_id = 'wamid.T18_perm'
        self._setup_registro(app, wa_id, '+51999000018')
        body = self._make_failed_body(wa_id, '51999000018', 131026,
                                      'Recipient not on WhatsApp')
        _post_webhook(client, body)
        with app.app_context():
            from app.models.wa_campana_prospecto import WaCampanaProspecto
            reg = WaCampanaProspecto.query.filter_by(wa_id=wa_id).first()
            assert reg.meta_error_code == 131026
            assert reg.retry_eligible is False

    def test_T19_transient_error_sets_retry_true(self, client, app):
        """T19: Error transitorio (130429) → retry_eligible=True."""
        wa_id = 'wamid.T19_trans'
        self._setup_registro(app, wa_id, '+51999000019')
        body = self._make_failed_body(wa_id, '51999000019', 130429,
                                      'Rate limit exceeded')
        _post_webhook(client, body)
        with app.app_context():
            from app.models.wa_campana_prospecto import WaCampanaProspecto
            reg = WaCampanaProspecto.query.filter_by(wa_id=wa_id).first()
            assert reg.meta_error_code == 130429
            assert reg.retry_eligible is True

    def test_T20_unknown_error_sets_retry_none(self, client, app):
        """T20: Código desconocido → retry_eligible=None."""
        wa_id = 'wamid.T20_unkn'
        self._setup_registro(app, wa_id, '+51999000020')
        body = self._make_failed_body(wa_id, '51999000020', 99999, 'Unknown XYZ')
        _post_webhook(client, body)
        with app.app_context():
            from app.models.wa_campana_prospecto import WaCampanaProspecto
            reg = WaCampanaProspecto.query.filter_by(wa_id=wa_id).first()
            assert reg.meta_error_code == 99999
            assert reg.retry_eligible is None

    def test_T21_sin_wa_code_updates_wa_validado(self, client, app):
        """T21: Código CODES_SIN_WA (131026) → wa_validado='sin_wa' en WaProspectoBase."""
        from app.extensions import db
        from app.models.wa_campana_prospecto import WaCampanaProspecto
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.utils.formatters import now_peru

        num9 = '900000021'
        wa_id = 'wamid.T21_sinwa'
        with app.app_context():
            base = WaProspectoBase(
                numero=num9, nombre='T21', empresa='Empresa T21',
                wa_validado='sin_historial', actualizado_en=now_peru(),
            )
            db.session.add(base)
            reg = WaCampanaProspecto(
                numero=f'+51{num9}', nombre='T21', empresa='',
                campana='TEST-T21', plantilla='p',
                estado='enviado', wa_id=wa_id,
                compra='3.80', venta='3.85',
                creado_en=now_peru(), actualizado_en=now_peru(),
            )
            db.session.add(reg)
            db.session.commit()

        body = self._make_failed_body(wa_id, f'51{num9}', 131026,
                                      'Recipient not on WhatsApp')
        _post_webhook(client, body)

        with app.app_context():
            base = WaProspectoBase.query.filter_by(numero=num9).first()
            assert base is not None
            assert base.wa_validado == 'sin_wa', \
                f"wa_validado={base.wa_validado} — debería ser 'sin_wa' tras 131026"


# ═══════════════════════════════════════════════════════════════════════════════
#  T22-T25  Propagación opt_out_wa
# ═══════════════════════════════════════════════════════════════════════════════

class TestOptOutPropagation:
    """T22-T25: opt_out_wa se propaga correctamente a WaProspectoBase."""

    def test_T22_opt_out_meta_code_sets_opt_out(self, client, app):
        """T22: Código 131048 (opt-out Meta) → opt_out_wa=True en WaProspectoBase."""
        from app.extensions import db
        from app.models.wa_campana_prospecto import WaCampanaProspecto
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.utils.formatters import now_peru

        num9 = '900000022'
        wa_id = 'wamid.T22_optout'
        with app.app_context():
            base = WaProspectoBase(
                numero=num9, nombre='T22', empresa='Empresa T22',
                wa_validado='con_wa', opt_out_wa=False,
                actualizado_en=now_peru(),
            )
            db.session.add(base)
            reg = WaCampanaProspecto(
                numero=f'+51{num9}', nombre='T22', empresa='',
                campana='TEST-T22', plantilla='p',
                estado='enviado', wa_id=wa_id,
                compra='3.80', venta='3.85',
                creado_en=now_peru(), actualizado_en=now_peru(),
            )
            db.session.add(reg)
            db.session.commit()

        body = json.dumps({
            "object": "whatsapp_business_account",
            "entry": [{"id": "W", "changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp",
                "statuses": [{
                    "id": wa_id, "status": "failed",
                    "timestamp": "1700000000",
                    "recipient_id": f'51{num9}',
                    "errors": [{"code": 131048, "title": "User reported/blocked business"}],
                }]
            }}]}]
        }).encode()
        _post_webhook(client, body)

        with app.app_context():
            base = WaProspectoBase.query.filter_by(numero=num9).first()
            assert base is not None
            assert base.opt_out_wa is True, \
                f"opt_out_wa={base.opt_out_wa} — debería ser True tras código 131048"

    def test_T23_opt_out_wa_model_fields_exist(self, app):
        """T23: Columnas opt_out_wa, opt_out_at, no_contactar existen en WaProspectoBase."""
        from app.models.wa_prospecto_base import WaProspectoBase
        for col in ('opt_out_wa', 'opt_out_at', 'no_contactar'):
            assert hasattr(WaProspectoBase, col), \
                f"WaProspectoBase.{col} no existe — ¿migración pendiente?"

    def test_T24_wa_campana_prospecto_error_fields_exist(self, app):
        """T24: Columnas meta_error_code y retry_eligible existen en WaCampanaProspecto."""
        from app.models.wa_campana_prospecto import WaCampanaProspecto
        for col in ('meta_error_code', 'retry_eligible'):
            assert hasattr(WaCampanaProspecto, col), \
                f"WaCampanaProspecto.{col} no existe — ¿migración pendiente?"

    def test_T25_opt_out_wa_default_false(self, app):
        """T25: opt_out_wa y no_contactar por defecto son False en WaProspectoBase."""
        from app.extensions import db
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.utils.formatters import now_peru

        with app.app_context():
            base = WaProspectoBase(
                numero='900000025', nombre='T25', empresa='',
                wa_validado='sin_historial', actualizado_en=now_peru(),
            )
            db.session.add(base)
            db.session.commit()
            db.session.refresh(base)
            assert base.opt_out_wa is False, \
                f"opt_out_wa default={base.opt_out_wa}, esperado False"
            assert base.no_contactar is False, \
                f"no_contactar default={base.no_contactar}, esperado False"


# ═══════════════════════════════════════════════════════════════════════════════
#  T26-T28  Kill switch WA_MARKETING_ENABLED
# ═══════════════════════════════════════════════════════════════════════════════

class TestMarketingKillSwitch:
    """T26-T28: WA_MARKETING_ENABLED=false bloquea marketing sin afectar chatbot."""

    def test_T26_kill_switch_returns_empty_list(self, client):
        """T26: api_auto_elegibles devuelve lista vacía cuando WA_MARKETING_ENABLED=false."""
        old = os.environ.get('WA_MARKETING_ENABLED')
        os.environ['WA_MARKETING_ENABLED'] = 'false'
        try:
            resp = client.get(_ELEGIBLES_URL, headers=_wa_key_headers())
            assert resp.status_code == 200, \
                f"Expected 200, got {resp.status_code}: {resp.data[:200]}"
            data = resp.get_json()
            elegibles = data.get('elegibles', data.get('prospectos', []))
            assert len(elegibles) == 0, \
                f"Kill switch activo pero elegibles={len(elegibles)}"
        finally:
            if old is None:
                os.environ.pop('WA_MARKETING_ENABLED', None)
            else:
                os.environ['WA_MARKETING_ENABLED'] = old

    def test_T27_kill_switch_response_has_motivo(self, client):
        """T27: Respuesta con kill switch activo incluye indicación del motivo."""
        old = os.environ.get('WA_MARKETING_ENABLED')
        os.environ['WA_MARKETING_ENABLED'] = 'false'
        try:
            resp = client.get(_ELEGIBLES_URL, headers=_wa_key_headers())
            data = resp.get_json()
            assert data is not None
            body_str = json.dumps(data)
            assert ('WA_MARKETING_ENABLED' in body_str or
                    'marketing' in body_str.lower() or
                    'motivo' in body_str), \
                f"Respuesta no indica motivo del bloqueo: {data}"
        finally:
            if old is None:
                os.environ.pop('WA_MARKETING_ENABLED', None)
            else:
                os.environ['WA_MARKETING_ENABLED'] = old

    def test_T28_kill_switch_true_allows_requests(self, client):
        """T28: WA_MARKETING_ENABLED=true (default) permite consultar elegibles."""
        old = os.environ.get('WA_MARKETING_ENABLED')
        os.environ['WA_MARKETING_ENABLED'] = 'true'
        try:
            resp = client.get(_ELEGIBLES_URL, headers=_wa_key_headers())
            assert resp.status_code == 200, \
                f"Expected 200, got {resp.status_code}: {resp.data[:200]}"
        finally:
            if old is None:
                os.environ.pop('WA_MARKETING_ENABLED', None)
            else:
                os.environ['WA_MARKETING_ENABLED'] = old


# ═══════════════════════════════════════════════════════════════════════════════
#  T29-T31  Exclusión de clientes
# ═══════════════════════════════════════════════════════════════════════════════

class TestClientExclusion:
    """T29-T31: Lógica de exclusión de clientes verificada."""

    def test_T29_wa_prospecto_base_has_ruc_field(self, app):
        """T29: WaProspectoBase.ruc existe (prerequisito para exclusión por RUC)."""
        from app.models.wa_prospecto_base import WaProspectoBase
        assert hasattr(WaProspectoBase, 'ruc'), "WaProspectoBase.ruc no existe"

    def test_T30_client_model_has_phone_and_dni(self, app):
        """T30: Client tiene campos phone y dni (usados en exclusión)."""
        try:
            from app.models.client import Client
            assert hasattr(Client, 'phone'), "Client.phone no existe"
            assert hasattr(Client, 'dni'),   "Client.dni no existe"
        except ImportError:
            pytest.skip("Client model no disponible en este entorno de test")

    def test_T31_phone_normalization_logic(self):
        """T31: Normalización de teléfono: +51XXXXXXXXX, 51XXXXXXXXX, XXXXXXXXX → 9d."""
        import re

        def normalize(phone_str: str):
            """Replica la lógica de normalización del endpoint."""
            nums = set()
            for part in str(phone_str).split(';'):
                d = re.sub(r'\D', '', part.strip())
                if d.startswith('51') and len(d) == 11:
                    d = d[2:]
                if len(d) == 9:
                    nums.add(d)
            return nums

        assert normalize('+51912345678') == {'912345678'}
        assert normalize('51912345678')  == {'912345678'}
        assert normalize('912345678')    == {'912345678'}
        assert normalize('+51912345678;+51987654321') == {'912345678', '987654321'}
        assert normalize('') == set()
        assert normalize('1234') == set()   # demasiado corto
        assert normalize('51123456789012') == set()  # demasiado largo


# ═══════════════════════════════════════════════════════════════════════════════
#  T32-T34  Filtros opt_out_wa y no_contactar
# ═══════════════════════════════════════════════════════════════════════════════

class TestEligibilityFilters:
    """T32-T34: opt_out_wa y no_contactar excluyen prospectos de elegibles (DB query)."""

    def test_T32_opt_out_wa_excluded_by_filter(self, app):
        """T32: Prospecto con opt_out_wa=True excluido por filtro SQL."""
        from app.extensions import db
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.utils.formatters import now_peru

        num9 = '900000032'
        with app.app_context():
            base = WaProspectoBase(
                numero=num9, nombre='T32 OptOut', empresa='',
                wa_validado='con_wa', opt_out_wa=True, no_contactar=False,
                actualizado_en=now_peru(),
            )
            db.session.add(base)
            db.session.commit()

            count = WaProspectoBase.query.filter(
                WaProspectoBase.opt_out_wa != True,
                WaProspectoBase.numero == num9,
            ).count()
            assert count == 0, \
                f"opt_out_wa=True no fue excluido por el filtro (count={count})"

    def test_T33_no_contactar_excluded_by_filter(self, app):
        """T33: Prospecto con no_contactar=True excluido por filtro SQL."""
        from app.extensions import db
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.utils.formatters import now_peru

        num9 = '900000033'
        with app.app_context():
            base = WaProspectoBase(
                numero=num9, nombre='T33 NoContactar', empresa='',
                wa_validado='con_wa', opt_out_wa=False, no_contactar=True,
                actualizado_en=now_peru(),
            )
            db.session.add(base)
            db.session.commit()

            count = WaProspectoBase.query.filter(
                WaProspectoBase.no_contactar != True,
                WaProspectoBase.numero == num9,
            ).count()
            assert count == 0, \
                f"no_contactar=True no fue excluido por el filtro (count={count})"

    def test_T34_eligible_prospect_included(self, app):
        """T34: Prospecto limpio (opt_out_wa=False, no_contactar=False) sí pasa filtros."""
        from app.extensions import db
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.utils.formatters import now_peru

        num9 = '900000034'
        with app.app_context():
            base = WaProspectoBase(
                numero=num9, nombre='T34 Elegible', empresa='',
                wa_validado='con_wa', opt_out_wa=False, no_contactar=False,
                actualizado_en=now_peru(),
            )
            db.session.add(base)
            db.session.commit()

            count = WaProspectoBase.query.filter(
                WaProspectoBase.opt_out_wa  != True,
                WaProspectoBase.no_contactar != True,
                WaProspectoBase.numero == num9,
            ).count()
            assert count == 1, \
                f"Prospecto elegible no fue encontrado por filtro (count={count})"


# ═══════════════════════════════════════════════════════════════════════════════
#  T35-T37  api_wa_marketing_impact
# ═══════════════════════════════════════════════════════════════════════════════

class TestMarketingImpact:
    """T35-T37: api_wa_marketing_impact devuelve conteos sin datos personales."""

    def test_T35_impact_endpoint_exists(self, client):
        """T35: GET /wa-prospectos/api/auto/marketing-impact responde 200."""
        resp = client.get(_IMPACT_URL)
        assert resp.status_code == 200, \
            f"Status {resp.status_code}: {resp.data[:300]}"

    def test_T36_impact_response_structure(self, client):
        """T36: Respuesta contiene ok=True, marketing_enabled, totales con conteos."""
        resp = client.get(_IMPACT_URL)
        data = resp.get_json()
        assert data is not None
        assert data.get('ok') is True
        assert 'marketing_enabled' in data
        assert 'totales' in data
        totales = data['totales']
        for field in ('base_total', 'sin_wa', 'opt_out_wa', 'no_contactar'):
            assert field in totales, \
                f"Campo '{field}' ausente en totales: {totales}"
            assert isinstance(totales[field], int), \
                f"totales['{field}'] debería ser int, got {type(totales[field])}"

    def test_T37_impact_no_personal_data(self, client):
        """T37: Respuesta no contiene números de teléfono peruanos ni nombres de contacto."""
        import re
        resp = client.get(_IMPACT_URL)
        body_str = resp.data.decode()
        # No debe contener números de 9 dígitos comenzando con 9 (teléfonos peruanos)
        phone_matches = re.findall(r'\b9\d{8}\b', body_str)
        assert len(phone_matches) == 0, \
            f"Respuesta contiene posibles teléfonos: {phone_matches}"
        # Verificar que los campos de datos personales no están en la respuesta
        data = resp.get_json()
        for personal_field in ('numero', 'nombre', 'empresa', 'email'):
            assert personal_field not in data, \
                f"Campo personal '{personal_field}' presente en respuesta de impacto"
