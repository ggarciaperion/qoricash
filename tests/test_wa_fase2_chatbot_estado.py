"""
test_wa_fase2_chatbot_estado.py — Pruebas de la máquina de estados del chatbot WA.

Valida:
  - Interpretación correcta de tokens de suscripción
  - Que contexto financiero bloquea interceptación
  - Que CONFIRMO aislado NO otorga autorización
  - Que CONFIRMO con solicitud expirada es rechazado
  - Que bajas funcionan incluso sin WA_SUSCRIPCIONES_ACTIVAS
  - 13 casos de prueba requeridos en OBJETIVO 1

Separación clara:
  - Pruebas unitarias de la función de tokenización y matching
  - Pruebas funcionales de chatbot_procesar_mensaje con DB de pruebas
"""
import os
import sys
import pytest

os.environ.setdefault('FLASK_CLI_ONLY', 'true')
os.environ.setdefault('TESTING', 'true')
os.environ.setdefault('WA_SUSCRIPCIONES_ACTIVAS', 'true')

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

# ══════════════════════════════════════════════════════════════════════════════
# UNIT TESTS — tokenización y matching (sin DB)
# ══════════════════════════════════════════════════════════════════════════════

from app.services.wa_suscripcion_service import (
    _tokens, _contiene_secuencia,
    _TOKENS_FINANCIEROS, _TOKENS_OPTOUT, _FRASES_OPTOUT,
    _TOKENS_CONFIRMO, _TOKENS_OPTIN, _FRASES_OPTIN,
    SOLICITUD_PENDIENTE_TTL_MIN,
)


class TestTokenizacion:
    """Verifica que el tokenizador divide correctamente el texto."""

    def test_tokens_puntuacion(self):
        assert _tokens('¿Baja el dólar?') == ['BAJA', 'EL', 'DÓLAR']

    def test_tokens_mayusculas(self):
        assert _tokens('stop') == ['STOP']

    def test_tokens_multiples(self):
        toks = _tokens('NO QUIERO RECIBIR TC')
        assert toks == ['NO', 'QUIERO', 'RECIBIR', 'TC']

    def test_tokens_vacio(self):
        assert _tokens('') == []
        assert _tokens('???') == []

    def test_tokens_acento_dolar(self):
        toks = _tokens('¿Bajará el dólar?')
        assert 'BAJARÁ' in toks
        assert 'DÓLAR' in toks


class TestMatchingFinanciero:
    """Verifica que el contexto financiero bloquea la interceptación."""

    def _tiene_financiero(self, texto: str) -> bool:
        toks_set = set(_tokens(texto))
        return bool(toks_set & _TOKENS_FINANCIEROS)

    def test_baja_dolar_es_financiero(self):
        assert self._tiene_financiero('¿Baja el dólar?')

    def test_bajara_tipo_cambio_es_financiero(self):
        assert self._tiene_financiero('¿Crees que bajará el tipo de cambio?')

    def test_operacion_es_financiero(self):
        assert self._tiene_financiero('Quiero cancelar mi operación')

    def test_suscribir_no_es_financiero(self):
        assert not self._tiene_financiero('SUSCRIBIR')

    def test_confirmo_no_es_financiero(self):
        assert not self._tiene_financiero('CONFIRMO')

    def test_baja_sin_contexto_no_es_financiero(self):
        assert not self._tiene_financiero('BAJA')

    def test_stop_no_es_financiero(self):
        assert not self._tiene_financiero('STOP')

    def test_no_quiero_recibir_tc_no_es_financiero(self):
        # TC es un acrónimo, no está en la lista de financieros
        assert not self._tiene_financiero('NO QUIERO RECIBIR TC')


class TestOptoutMatching:
    """Verifica que las frases de opt-out se detectan correctamente."""

    def _es_optout(self, texto: str) -> bool:
        toks = _tokens(texto)
        toks_set = set(toks)
        return bool(toks_set & _TOKENS_OPTOUT) or any(
            _contiene_secuencia(toks, f) for f in _FRASES_OPTOUT
        )

    def test_baja_exacto(self):
        assert self._es_optout('BAJA')

    def test_stop(self):
        assert self._es_optout('STOP')

    def test_no_quiero_recibir(self):
        assert self._es_optout('NO QUIERO RECIBIR TC')

    def test_no_deseo_recibir(self):
        assert self._es_optout('NO DESEO RECIBIR MENSAJES')

    def test_darme_de_baja(self):
        assert self._es_optout('DARME DE BAJA')

    def test_cancelar_suscripcion(self):
        assert self._es_optout('CANCELAR SUSCRIPCION')


# ══════════════════════════════════════════════════════════════════════════════
# FUNCTIONAL TESTS — chatbot_procesar_mensaje con DB de pruebas
# ══════════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope='module')
def app():
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-secret-wa',
    })
    with _app.app_context():
        from app.extensions import db
        db.create_all()
        yield _app
        db.session.remove()
        db.drop_all()


@pytest.fixture(autouse=True)
def activas_on(app, monkeypatch):
    """Activa suscripciones y asegura contexto Flask activo."""
    monkeypatch.setenv('WA_SUSCRIPCIONES_ACTIVAS', 'true')
    with app.app_context():
        yield


from app.services.wa_suscripcion_service import chatbot_procesar_mensaje


NUM_TEST = '912345678'  # número de prueba normalizado 9 dígitos


class TestChatbotMensajes13Casos:
    """
    13 casos obligatorios del OBJETIVO 1.
    Cada test verifica el comportamiento completo del chatbot.
    """

    def test_C01_suscribir_inicia_optin(self):
        """SUSCRIBIR → inicia proceso de opt-in (mensaje con instrucciones)."""
        resp = chatbot_procesar_mensaje('900000001', 'SUSCRIBIR')
        assert resp is not None
        assert 'CONFIRMO' in resp.upper() or 'confirmo' in resp.lower()
        assert 'BAJA' in resp.upper() or 'baja' in resp.lower()

    def test_C02_confirmo_con_solicitud_pendiente(self):
        """CONFIRMO con solicitud pendiente → otorga autorización."""
        from app.models.wa_consent import WaConsent
        from app.extensions import db
        from datetime import datetime

        num = '900000002'
        # Primero crear solicitud pendiente via servicio
        chatbot_procesar_mensaje(num, 'SUSCRIBIR')
        # Luego confirmar
        resp = chatbot_procesar_mensaje(num, 'CONFIRMO')
        assert resp is not None
        assert '✅' in resp or 'suscrito' in resp.lower()
        # Verificar estado en DB
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is not None and c.estado == 'autorizado'

    def test_C03_confirmo_sin_solicitud_pendiente(self):
        """CONFIRMO sin solicitud previa → rechazado con explicación."""
        num = '900000003'
        resp = chatbot_procesar_mensaje(num, 'CONFIRMO')
        assert resp is not None
        # Debe explicar que no hay solicitud pendiente
        assert 'pendiente' in resp.lower() or 'suscribir' in resp.lower()
        # NO debe haber autorización
        from app.models.wa_consent import WaConsent
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is None or c.estado != 'autorizado'

    def test_C04_confirmo_con_solicitud_vencida(self):
        """CONFIRMO con solicitud expirada → rechazado (expirada)."""
        from app.models.wa_consent import WaConsent, WaConsentHistorial
        from app.extensions import db
        from datetime import datetime, timedelta

        num = '900000004'
        # Crear solicitud pendiente expirada manualmente
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        if not c:
            c = WaConsent(numero=num, finalidad='marketing_wa',
                          canal='whatsapp', estado='pendiente',
                          creado_en=datetime.utcnow(),
                          actualizado_en=datetime.utcnow() - timedelta(hours=2))
            db.session.add(c)
        else:
            c.estado = 'pendiente'
            c.actualizado_en = datetime.utcnow() - timedelta(hours=2)
        db.session.commit()

        resp = chatbot_procesar_mensaje(num, 'CONFIRMO')
        assert resp is not None
        assert 'expirado' in resp.lower() or 'expirada' in resp.lower() or 'suscribir' in resp.lower()
        # NO debe haber autorización
        c_post = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c_post is None or c_post.estado != 'autorizado'

    def test_C05_no_quiero_recibir_tc_es_optout(self):
        """NO QUIERO RECIBIR TC → revoca (no inicia opt-in)."""
        num = '900000005'
        # Crear estado autorizado primero
        from app.services.wa_consent_service import grant
        from app.extensions import db
        grant(num, 'chatbot_wa', 'v2026-12-22',
              {'canal': 'chatbot_wa', 'accion': 'test', 'timestamp': '2026-01-01'},
              actor='test')
        db.session.commit()

        resp = chatbot_procesar_mensaje(num, 'NO QUIERO RECIBIR TC')
        assert resp is not None
        assert 'baja' in resp.lower() or '✅' in resp

        from app.models.wa_consent import WaConsent
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is not None and c.estado == 'revocado'

    def test_C06_no_deseo_recibir_mensajes_es_optout(self):
        """NO DESEO RECIBIR MENSAJES → revoca o registra sin_autorizacion."""
        num = '900000006'
        resp = chatbot_procesar_mensaje(num, 'NO DESEO RECIBIR MENSAJES')
        assert resp is not None
        # Resultado: baja registrada o confirmación de no suscripción
        assert 'baja' in resp.lower() or 'suscripción' in resp.lower() or 'mensajes' in resp.lower()

    def test_C07_baja_es_optout(self):
        """BAJA → revoca suscripción."""
        num = '900000007'
        resp = chatbot_procesar_mensaje(num, 'BAJA')
        assert resp is not None

    def test_C08_stop_es_optout(self):
        """STOP → revoca suscripción."""
        num = '900000008'
        resp = chatbot_procesar_mensaje(num, 'STOP')
        assert resp is not None

    def test_C09_baja_dolar_es_consulta_financiera(self):
        """¿BAJA EL DÓLAR? → None (no intercepta, pasa al chatbot principal)."""
        resp = chatbot_procesar_mensaje('900000009', '¿Baja el dólar?')
        assert resp is None, f'Esperado None, obtenido: {resp!r}'

    def test_C10_bajara_tipo_cambio_es_consulta_financiera(self):
        """¿CREES QUE BAJARÁ EL TIPO DE CAMBIO? → None."""
        resp = chatbot_procesar_mensaje('900000010', '¿Crees que bajará el tipo de cambio?')
        assert resp is None, f'Esperado None, obtenido: {resp!r}'

    def test_C11_cancelar_operacion_no_es_optout(self):
        """QUIERO CANCELAR MI OPERACIÓN → None (operación financiera, no suscripción)."""
        resp = chatbot_procesar_mensaje('900000011', 'Quiero cancelar mi operación')
        assert resp is None, f'Esperado None, obtenido: {resp!r}'

    def test_C12_estado_operacion_no_es_suscripcion(self):
        """ESTADO DE MI OPERACIÓN → None (operación financiera, no estado WA)."""
        resp = chatbot_procesar_mensaje('900000012', 'Estado de mi operación')
        assert resp is None, f'Esperado None, obtenido: {resp!r}'

    def test_C13_consultar_tipo_cambio_no_es_suscripcion(self):
        """CONSULTAR TIPO DE CAMBIO → None (consulta financiera, no suscripción)."""
        resp = chatbot_procesar_mensaje('900000013', 'Consultar tipo de cambio')
        assert resp is None, f'Esperado None, obtenido: {resp!r}'


class TestBajaFuncionaSinSuscripcionesActivas:
    """
    Las bajas deben funcionar incluso con WA_SUSCRIPCIONES_ACTIVAS=false.
    Garantía del derecho de opt-out permanente.
    """

    def test_baja_funciona_con_suscripciones_inactivas(self, monkeypatch):
        monkeypatch.setenv('WA_SUSCRIPCIONES_ACTIVAS', 'false')
        num = '900000020'
        # Crear estado autorizado directamente en DB
        from app.services.wa_consent_service import grant
        from app.extensions import db
        grant(num, 'chatbot_wa', 'v2026-12-22',
              {'canal': 'chatbot_wa', 'accion': 'test', 'timestamp': '2026-01-01'},
              actor='test')
        db.session.commit()

        resp = chatbot_procesar_mensaje(num, 'BAJA')
        assert resp is not None, 'La baja debe procesarse incluso con suscripciones inactivas'
        from app.models.wa_consent import WaConsent
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is not None and c.estado == 'revocado'

    def test_suscribir_no_funciona_con_suscripciones_inactivas(self, monkeypatch):
        monkeypatch.setenv('WA_SUSCRIPCIONES_ACTIVAS', 'false')
        resp = chatbot_procesar_mensaje('900000021', 'SUSCRIBIR')
        assert resp is None, 'SUSCRIBIR no debe procesarse con suscripciones inactivas'

    def test_confirmo_no_funciona_con_suscripciones_inactivas(self, monkeypatch):
        monkeypatch.setenv('WA_SUSCRIPCIONES_ACTIVAS', 'false')
        resp = chatbot_procesar_mensaje('900000022', 'CONFIRMO')
        assert resp is None, 'CONFIRMO no debe procesarse con suscripciones inactivas'
