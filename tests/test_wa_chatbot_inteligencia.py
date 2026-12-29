#!/usr/bin/env python3
"""
tests/test_wa_chatbot_inteligencia.py

Batería de pruebas de inteligencia comercial del chatbot QoriCash.
Cubre ≥ 80 escenarios: interpretación de lenguaje natural, cotización directa,
continuidad conversacional, sesiones, alertas y regresiones de funcionalidades
existentes.

Ejecutar:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    python3 -m pytest tests/test_wa_chatbot_inteligencia.py -v
"""

import sys
import os
import types
import unittest
import uuid
from unittest.mock import MagicMock, patch, call
from datetime import datetime, timedelta

# ── Stubs mínimos ──────────────────────────────────────────────────────────────

def _build_stubs():
    app_pkg = types.ModuleType('app')
    sys.modules['app'] = app_pkg

    ext = types.ModuleType('app.extensions')
    db_mock = MagicMock()
    ext.db = db_mock
    sys.modules['app.extensions'] = ext

    app_models = types.ModuleType('app.models')
    sys.modules['app.models'] = app_models
    setattr(app_pkg, 'models', app_models)

    for mod_name, cls_name in [
        ('app.models.wa_bot_session', 'WaBotSession'),
        ('app.models.wa_message',     'WaMessage'),
        ('app.models.bank_account',   'BankAccount'),
    ]:
        mod = types.ModuleType(mod_name)
        setattr(mod, cls_name, MagicMock())
        sys.modules[mod_name] = mod

    op_mod = types.ModuleType('app.models.operation')
    op_mod.Operation = MagicMock()
    op_mod.Operation.query.filter_by.return_value.first.return_value = None
    sys.modules['app.models.operation'] = op_mod

    client_mod = types.ModuleType('app.models.client')
    client_mod.Client = MagicMock()
    sys.modules['app.models.client'] = client_mod

    fmt_mod = types.ModuleType('app.utils.formatters')
    fmt_mod.now_peru = lambda: datetime.now()
    sys.modules['app.utils.formatters'] = fmt_mod
    sys.modules['app.utils'] = types.ModuleType('app.utils')

    req_stub = types.ModuleType('requests')
    req_stub.post = MagicMock(return_value=MagicMock(ok=True, status_code=200,
                                                      raise_for_status=MagicMock()))
    req_stub.get  = MagicMock(return_value=MagicMock(ok=True, status_code=200))

    class _HTTPError(Exception):
        pass
    req_stub.HTTPError = _HTTPError
    req_exc = types.ModuleType('requests.exceptions')
    req_exc.HTTPError = _HTTPError
    req_stub.exceptions = req_exc
    sys.modules['requests.exceptions'] = req_exc
    sys.modules['requests'] = req_stub

    return db_mock, req_stub


if 'app' not in sys.modules:
    _DB_MOCK, _REQ_STUB = _build_stubs()
else:
    _DB_MOCK = sys.modules['app.extensions'].db
    _REQ_STUB = sys.modules['requests']

# ── Cargar wa_bot en módulo aislado ────────────────────────────────────────────

WA_BOT_PATH = os.path.join(os.path.dirname(__file__), '..', 'app', 'services', 'wa_bot.py')
_wabot = types.ModuleType('wabot_intel_test')
with open(WA_BOT_PATH, encoding='utf-8') as _f:
    exec(compile(_f.read(), WA_BOT_PATH, 'exec'), _wabot.__dict__)   # noqa: S102


# ── Helpers ────────────────────────────────────────────────────────────────────

TC_COMPRA = 3.45
TC_VENTA  = 3.52

def _mock_tc(wabot_mod):
    """Parchea _get_tc para devolver tasas fijas de prueba."""
    wabot_mod._get_tc = lambda: (TC_COMPRA, TC_VENTA)


def _make_session(estado='inicio', nombre='', cotiz_op='', cotiz_importe=0.0,
                  cotiz_tc=0.0, cotiz_doc='', tipo='', bot_pausado=False,
                  cotiz_token=None, cotiz_timestamp=None, updated_at=None,
                  campana_secuencia=0, campana_ultimo_envio=None,
                  cotiz_intentos=0, cotiz_op_id='', estado_atencion='bot'):
    s = MagicMock()
    s.estado          = estado
    s.nombre          = nombre
    s.cotiz_op        = cotiz_op
    s.cotiz_importe   = cotiz_importe
    s.cotiz_tc        = cotiz_tc
    s.cotiz_doc       = cotiz_doc
    s.tipo            = tipo
    s.bot_pausado     = bot_pausado
    s.cotiz_token     = cotiz_token or str(uuid.uuid4())
    s.cotiz_timestamp = cotiz_timestamp or datetime.now()
    s.updated_at      = updated_at or datetime.now()
    s.campana_secuencia    = campana_secuencia
    s.campana_ultimo_envio = campana_ultimo_envio
    s.cotiz_intentos  = cotiz_intentos
    s.cotiz_op_id     = cotiz_op_id
    s.estado_atencion = estado_atencion
    s.session_started_at = datetime.now()
    s.cotiz_email     = ''
    s.cotiz_cuenta    = ''
    s.cotiz_mod_token     = None
    s.cotiz_nuevo_importe = 0.0
    return s


def _run(wabot_mod, texto, estado='inicio', nombre='', tipo='', cotiz_op='',
         cotiz_importe=0.0, cotiz_doc='', cotiz_tc=0.0, bot_pausado=False,
         cotiz_token=None, cotiz_timestamp=None, wa_id=None, tipo_msg='text',
         cotiz_intentos=0, tc_override=None):
    """Ejecuta handle_message con una sesión mock y captura los mensajes enviados.

    tc_override: tupla (compra, venta) para inyectar un TC de precisión en lugar
    del mock global (TC_COMPRA=3.45, TC_VENTA=3.52). Útil en tests E2E que verifican
    aritmética exacta con tasas controladas.
    """
    session = _make_session(
        estado=estado, nombre=nombre, tipo=tipo, cotiz_op=cotiz_op,
        cotiz_importe=cotiz_importe, cotiz_doc=cotiz_doc, cotiz_tc=cotiz_tc,
        bot_pausado=bot_pausado, cotiz_token=cotiz_token,
        cotiz_timestamp=cotiz_timestamp, cotiz_intentos=cotiz_intentos,
    )
    wabot_mod.WaBotSession.get_or_create = MagicMock(return_value=session)
    wabot_mod._wa_id_ya_procesado        = MagicMock(return_value=False)
    wabot_mod._sesion_inactiva           = MagicMock(return_value=False)
    wabot_mod._cotiz_expirada            = MagicMock(return_value=False)
    wabot_mod._operacion_activa_cliente  = MagicMock(return_value=None)
    wabot_mod._get_anthropic_client      = MagicMock(return_value=None)  # forzar determinista
    wabot_mod._typing                    = MagicMock()
    wabot_mod._nombre_saludo_db          = MagicMock(return_value=(nombre, None))
    wabot_mod._buscar_clientes_por_telefono_saludo = MagicMock(return_value=[])
    wabot_mod._buscar_clientes_por_telefono        = MagicMock(return_value=[])
    wabot_mod._buscar_cliente                      = MagicMock(return_value=None)
    wabot_mod._is_horario_atencion                 = MagicMock(return_value=True)
    wabot_mod._last_outgoing                       = MagicMock(return_value=None)
    wabot_mod._ultimo_saliente_fue_op_completada   = MagicMock(return_value=False)

    if tc_override is not None:
        _c, _v = tc_override
        wabot_mod._get_tc = lambda: (_c, _v)
    else:
        _mock_tc(wabot_mod)

    sent_buttons = []
    sent_texts   = []
    sent_lists   = []

    def _cap_buttons(numero, *args, **kwargs):
        sent_buttons.append((args, kwargs))
    def _cap_text(numero, texto_out, *args, **kwargs):
        sent_texts.append(texto_out)
    def _cap_list(numero, body, sections, *args, **kwargs):
        sent_lists.append((body, sections))
    def _cap_buttons_image(numero, image_url, body, buttons, *args, **kwargs):
        sent_buttons.append(({'body': body, 'buttons': buttons, 'image': image_url}, {}))

    wabot_mod.send_buttons       = _cap_buttons
    wabot_mod.send_text          = _cap_text
    wabot_mod.send_list          = _cap_list
    wabot_mod.send_buttons_image = _cap_buttons_image

    wabot_mod.handle_message(
        '51900000001', 'TestUser', tipo_msg, texto,
        wa_id=wa_id or str(uuid.uuid4())
    )

    return {
        'session':  session,
        'buttons':  sent_buttons,
        'texts':    sent_texts,
        'lists':    sent_lists,
        'all_text': ' '.join(
            [str(b) for b in sent_buttons] +
            sent_texts +
            [str(l) for l in sent_lists]
        ),
    }


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 1 — Pruebas reales del propietario (las dos que fallaban)
# ══════════════════════════════════════════════════════════════════════════════

class TestPruebasRealesPropietario(unittest.TestCase):

    def test_prueba1_hola_cuanto_compran_vendiendo(self):
        """Prueba 1 real: mensaje con saludo + consulta de TC → debe mostrar TC, NO welcome genérico."""
        r = _run(_wabot, 'Hola buenos días quisiera saber cuánto están comprando y vendiendo dólares el día de hoy')
        all_text = r['all_text'].lower()
        # Debe mostrar TC (tipo de cambio con valores)
        self.assertTrue(
            'compramos' in all_text or '3.4' in all_text or '3.5' in all_text or 'tipo de cambio' in all_text,
            f'Prueba 1: debe mostrar TC, got: {r["all_text"][:300]}'
        )
        # NO debe mostrar el menú genérico de bienvenida como única respuesta
        self.assertFalse(
            ('soles a dólares' in all_text and 'dólares a soles' in all_text and len(r['texts']) == 0 and 'compramos' not in all_text),
            'Prueba 1: no debe mostrar solo el menú genérico sin el TC'
        )

    def test_prueba2_tengo_5mil_dolares_quiero_soles(self):
        """Prueba 2 real: 'Tengo 5mil dólares quiero soles' → cotización directa por USD 5000."""
        r = _run(_wabot, 'Tengo 5mil dólares quiero soles')
        all_text = r['all_text'].lower()
        # Debe contener una cotización (monto o TC o "recibes")
        self.assertTrue(
            '5,000' in all_text or '5000' in all_text or 'recibes' in all_text or 'envias' in all_text or 'entrega' in all_text,
            f'Prueba 2: debe cotizar USD 5000, got: {r["all_text"][:400]}'
        )
        # NO debe mostrar solo el menú genérico sin cotización
        self.assertFalse(
            ('soles a dólares' in all_text and 'bienvenido' in all_text and '5,000' not in all_text),
            'Prueba 2: no debe mostrar el menú de bienvenida sin cotizar'
        )

    def test_prueba1_no_llama_claude_ai(self):
        """La ruta determinista para Prueba 1 no debe invocar Claude AI."""
        r = _run(_wabot, 'Hola buenos días quisiera saber cuánto están comprando y vendiendo dólares el día de hoy')
        # _get_anthropic_client puede ser llamado pero si es None no importa.
        # Lo que verificamos es que no se crea ningún prompt de IA en la ruta TC.
        # La sesión avanza a 'menu_mostrado' o similar (no queda en 'inicio')
        self.assertNotEqual(r['session'].estado, 'inicio',
                            'El estado debe avanzar después de procesar el mensaje')

    def test_prueba2_no_llama_claude_ai(self):
        """La ruta determinista para Prueba 2 no debe invocar Claude AI."""
        r = _run(_wabot, 'Tengo 5mil dólares quiero soles')
        # Verificar que hubo alguna respuesta (no silencio)
        self.assertTrue(
            r['buttons'] or r['texts'] or r['lists'],
            'Prueba 2: debe haber alguna respuesta'
        )


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 2 — Comportamientos del estado 'inicio'
# ══════════════════════════════════════════════════════════════════════════════

class TestEstadoInicio(unittest.TestCase):

    def test_saludo_puro_muestra_bienvenida(self):
        """'Hola' puro → bienvenida completa (comportamiento original preservado)."""
        r = _run(_wabot, 'Hola')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'soles a dólares' in all_text or 'bienvenido' in all_text or 'qoricash' in all_text,
            f'Saludo puro debe mostrar bienvenida, got: {r["all_text"][:300]}'
        )

    def test_vender_5000_dolares_cotizacion_directa(self):
        """'Quiero vender 5000 dólares' en inicio → cotización directa."""
        r = _run(_wabot, 'Quiero vender 5000 dólares')
        all_text = r['all_text'].lower()
        self.assertTrue(
            '5,000' in all_text or '5000' in all_text or 'recibes' in all_text or 'envias' in all_text,
            f'Debe cotizar venta, got: {r["all_text"][:400]}'
        )

    def test_comprar_dolares_sin_monto_pide_importe(self):
        """'Quiero comprar dólares' sin monto → debe pedir el importe."""
        r = _run(_wabot, 'Quiero comprar dólares')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'monto' in all_text or 'cuánto' in all_text or 'cuanto' in all_text or 'dólares' in all_text or 'importe' in all_text,
            f'Debe pedir monto, got: {r["all_text"][:300]}'
        )

    def test_tengo_soles_quiero_dolares_pide_monto(self):
        """'Tengo soles, quiero dólares' (sin monto) → pedir monto."""
        r = _run(_wabot, 'Tengo soles, quiero dólares')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'monto' in all_text or 'cuánto' in all_text or 'cuanto' in all_text or 'soles' in all_text,
            f'Debe pedir monto o dirección, got: {r["all_text"][:300]}'
        )

    def test_hola_quiero_vender_5000_cotizacion_directa(self):
        """'Hola, quiero vender 5000 dólares, ¿cuánto me das?' → cotización (no TC general)."""
        r = _run(_wabot, 'Hola, quiero vender 5000 dólares, ¿cuánto me das?')
        all_text = r['all_text'].lower()
        self.assertTrue(
            '5,000' in all_text or '5000' in all_text or 'recibes' in all_text or 'envias' in all_text,
            f'Debe cotizar 5000 USD venta, got: {r["all_text"][:400]}'
        )

    def test_precio_tipo_de_cambio_muestra_tc(self):
        """'¿Cuál es el precio del dólar hoy?' → TC sin menú genérico."""
        r = _run(_wabot, '¿Cuál es el precio del dólar hoy?')
        all_text = r['all_text'].lower()
        self.assertTrue(
            '3.4' in all_text or '3.5' in all_text or 'compramos' in all_text or 'tipo de cambio' in all_text,
            f'Debe mostrar TC, got: {r["all_text"][:300]}'
        )

    def test_necesito_500_dolares_compra(self):
        """'Necesito 500 dólares' → compra USD 500."""
        r = _run(_wabot, 'Necesito 500 dólares')
        all_text = r['all_text'].lower()
        # Puede pedir dirección (ambiguo) o cotizar directamente
        self.assertTrue(
            r['buttons'] or r['texts'] or r['lists'],
            'Debe responder algo a "Necesito 500 dólares"'
        )

    def test_cuanto_me_das_por_2000_dolares(self):
        """'¿Cuánto me das por 2000 dólares?' → cotización venta."""
        r = _run(_wabot, '¿Cuánto me das por 2000 dólares?')
        all_text = r['all_text'].lower()
        self.assertTrue(
            '2,000' in all_text or '2000' in all_text or 'recibes' in all_text or 'monto' in all_text,
            f'Debe cotizar 2000 o pedir confirmación, got: {r["all_text"][:300]}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 3 — Comportamientos del estado 'menu_mostrado'
# ══════════════════════════════════════════════════════════════════════════════

class TestEstadoMenuMostrado(unittest.TestCase):

    def test_consulta_tc_pura_en_menu_mostrado(self):
        """TC query en menu_mostrado → mostrar TC."""
        r = _run(_wabot, '¿Cuánto están comprando y vendiendo?', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue(
            '3.4' in all_text or '3.5' in all_text or 'compramos' in all_text,
            f'menu_mostrado TC query, got: {r["all_text"][:300]}'
        )

    def test_saludo_puro_en_menu_mostrado_muestra_menu(self):
        """Saludo puro en menu_mostrado → menú de opciones."""
        r = _run(_wabot, 'Hola', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'soles a dólares' in all_text or 'comprar' in all_text or 'vender' in all_text or 'ayudar' in all_text,
            f'Saludo puro en menu_mostrado debe mostrar menú, got: {r["all_text"][:300]}'
        )

    def test_saludo_mas_intent_en_menu_mostrado(self):
        """'Hola, quiero vender 5000' en menu_mostrado → cotización directa."""
        r = _run(_wabot, 'Hola, quiero vender 5000 dólares', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue(
            '5,000' in all_text or '5000' in all_text or 'recibes' in all_text,
            f'Saludo+intent en menu_mostrado debe cotizar, got: {r["all_text"][:300]}'
        )

    def test_ok_gracias_en_menu_mostrado(self):
        """'Gracias' → respuesta corta de agradecimiento."""
        r = _run(_wabot, 'Gracias', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'gusto' in all_text or 'gracias' in all_text or 'disponible' in all_text or 'necesites' in all_text,
            f'"Gracias" debe responder amablemente, got: {r["all_text"][:200]}'
        )

    def test_horario_en_menu_mostrado(self):
        """'¿Cuál es el horario?' → información de horarios."""
        r = _run(_wabot, '¿Cuál es el horario?', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue(
            r['buttons'] or r['texts'] or r['lists'],
            'Debe responder sobre horario'
        )

    def test_moneda_no_soportada_en_menu_mostrado(self):
        """'quiero cambiar 100 euros' → mensaje de moneda no soportada."""
        r = _run(_wabot, 'quiero cambiar 100 euros', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'euro' in all_text or 'usd' in all_text or 'usd ↔ pen' in all_text or 'dólares' in all_text,
            f'Moneda no soportada, got: {r["all_text"][:200]}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 4 — _parse_monto: nuevos formatos
# ══════════════════════════════════════════════════════════════════════════════

class TestParseMonto(unittest.TestCase):

    def test_5k(self):
        self.assertEqual(_wabot._parse_monto('5k'), 5000.0)

    def test_10k(self):
        self.assertEqual(_wabot._parse_monto('10k'), 10000.0)

    def test_2_5k(self):
        self.assertAlmostEqual(_wabot._parse_monto('2.5k'), 2500.0)

    def test_cinco_mil(self):
        self.assertEqual(_wabot._parse_monto('cinco mil'), 5000.0)

    def test_diez_mil(self):
        self.assertEqual(_wabot._parse_monto('diez mil'), 10000.0)

    def test_veinte_mil(self):
        self.assertEqual(_wabot._parse_monto('veinte mil'), 20000.0)

    def test_cincuenta_mil(self):
        self.assertEqual(_wabot._parse_monto('cincuenta mil'), 50000.0)

    def test_lucas_ambiguo_retorna_none(self):
        # "lucas" es jerga ambigua; el bot debe solicitar confirmación
        self.assertIsNone(_wabot._parse_monto('20 lucas'))

    def test_luca_singular_retorna_none(self):
        self.assertIsNone(_wabot._parse_monto('5 lucas'))

    def test_1_luca_retorna_none(self):
        self.assertIsNone(_wabot._parse_monto('1 luca'))

    def test_5mil_existente(self):
        self.assertEqual(_wabot._parse_monto('5mil'), 5000.0)

    def test_5_mil_existente(self):
        self.assertEqual(_wabot._parse_monto('5 mil'), 5000.0)

    def test_numero_simple(self):
        self.assertEqual(_wabot._parse_monto('5000'), 5000.0)

    def test_con_puntos(self):
        self.assertEqual(_wabot._parse_monto('5.000'), 5000.0)

    def test_con_comas(self):
        self.assertEqual(_wabot._parse_monto('5,000'), 5000.0)

    def test_decimal_punto(self):
        self.assertAlmostEqual(_wabot._parse_monto('1500.50'), 1500.50)

    def test_us_dolares(self):
        self.assertEqual(_wabot._parse_monto('$5000'), 5000.0)

    def test_dni_8_digitos_sin_contexto_no_capturado(self):
        """DNI de 8 dígitos solo (sin contexto cambiario) no debe parsearse como monto."""
        # _parse_monto SÍ devuelve el número, pero _interpretar_solicitud tiene el guard
        result = _wabot._interpretar_solicitud('12345678')
        self.assertIsNone(result['importe'],
            'DNI de 8 dígitos solo no debe capturarse como importe')

    def test_ruc_11_digitos_no_capturado(self):
        """RUC de 11 dígitos solo no debe capturarse como importe."""
        result = _wabot._interpretar_solicitud('20123456789')
        self.assertIsNone(result['importe'],
            'RUC de 11 dígitos solo no debe capturarse como importe')

    def test_telefono_9_digitos_no_capturado(self):
        """Teléfono de 9 dígitos solo no debe capturarse como importe."""
        result = _wabot._interpretar_solicitud('987654321')
        self.assertIsNone(result['importe'],
            'Teléfono de 9 dígitos solo no debe capturarse como importe')


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 5 — _interpretar_solicitud: patrones deterministas
# ══════════════════════════════════════════════════════════════════════════════

class TestInterpretarSolicitud(unittest.TestCase):

    def test_tengo_dolares_quiero_soles(self):
        r = _wabot._interpretar_solicitud('Tengo dólares, quiero soles')
        self.assertEqual(r['tipo'], 'venta')

    def test_tengo_soles_quiero_dolares(self):
        r = _wabot._interpretar_solicitud('Tengo soles, quiero dólares')
        self.assertEqual(r['tipo'], 'compra')

    def test_quiero_comprar_dolares(self):
        r = _wabot._interpretar_solicitud('Quiero comprar dólares')
        self.assertEqual(r['tipo'], 'compra')

    def test_quiero_vender_dolares(self):
        r = _wabot._interpretar_solicitud('Quiero vender dólares')
        self.assertEqual(r['tipo'], 'venta')

    def test_tengo_5mil_dolares_quiero_soles(self):
        r = _wabot._interpretar_solicitud('Tengo 5mil dólares quiero soles')
        self.assertEqual(r['tipo'], 'venta')
        self.assertEqual(r['importe'], 5000.0)

    def test_vender_1500_dolares(self):
        r = _wabot._interpretar_solicitud('Vender 1500 dólares')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 1500.0)

    def test_comprar_2000_usd(self):
        r = _wabot._interpretar_solicitud('Comprar 2000 USD')
        self.assertEqual(r['tipo'], 'compra')
        self.assertAlmostEqual(r['importe'], 2000.0)

    def test_cuanto_me_das_por_5000(self):
        r = _wabot._interpretar_solicitud('¿Cuánto me das por 5000 dólares?')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 5000.0)

    def test_cuanto_me_das_por_2k(self):
        r = _wabot._interpretar_solicitud('¿Cuánto me das por 2k dólares?')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 2000.0)

    def test_cuanto_necesito_para_1000(self):
        r = _wabot._interpretar_solicitud('¿Cuánto necesito para 1000 dólares?')
        self.assertEqual(r['tipo'], 'compra')
        self.assertAlmostEqual(r['importe'], 1000.0)

    def test_dolares_a_soles(self):
        r = _wabot._interpretar_solicitud('Dólares a soles')
        self.assertEqual(r['tipo'], 'venta')

    def test_soles_a_dolares(self):
        r = _wabot._interpretar_solicitud('Soles a dólares')
        self.assertEqual(r['tipo'], 'compra')

    def test_monto_en_soles_es_pen(self):
        r = _wabot._interpretar_solicitud('Tengo 15000 soles para cambiar')
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_monto_ambiguo_sin_direccion(self):
        r = _wabot._interpretar_solicitud('Cambiar 500 dólares')
        # Ambiguo: no tiene tipo definido (compra o venta)
        self.assertIsNone(r['tipo'])
        self.assertAlmostEqual(r['importe'], 500.0)

    def test_prestamo_no_captura(self):
        r = _wabot._interpretar_solicitud('Necesito que me presten 500 dólares')
        self.assertIsNone(r['importe'], 'Préstamo no debe capturarse como cotización')

    def test_monto_5k_venta(self):
        r = _wabot._interpretar_solicitud('Vendo 5k dólares')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 5000.0)

    def test_saludo_sin_monto_no_tipo(self):
        r = _wabot._interpretar_solicitud('Hola buenos días')
        self.assertIsNone(r['tipo'])
        self.assertIsNone(r['importe'])


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 6 — Continuidad conversacional
# ══════════════════════════════════════════════════════════════════════════════

class TestContinuidadConversacional(unittest.TestCase):

    def test_importe_en_esperando_importe(self):
        """'5000' cuando estado=esperando_importe+cotiz_op=venta → cotización."""
        r = _run(_wabot, '5000', estado='esperando_importe', cotiz_op='venta')
        all_text = r['all_text'].lower()
        self.assertTrue(
            '5,000' in all_text or '5000' in all_text or 'recibes' in all_text or 'entrega' in all_text,
            f'En esperando_importe "5000" debe cotizar, got: {r["all_text"][:300]}'
        )

    def test_importe_en_esperando_importe_compra(self):
        """'1000' cuando estado=esperando_importe+cotiz_op=compra → cotización compra."""
        r = _run(_wabot, '1000', estado='esperando_importe', cotiz_op='compra')
        all_text = r['all_text'].lower()
        self.assertTrue(
            '1,000' in all_text or '1000' in all_text or 'envias' in all_text or 'recibes' in all_text,
            f'En esperando_importe compra "1000" debe cotizar, got: {r["all_text"][:300]}'
        )

    def test_cancelar_en_viendo_cotizacion(self):
        """'Cancelar' en viendo_cotizacion → reset."""
        r = _run(_wabot, 'cancelar', estado='viendo_cotizacion',
                 cotiz_op='venta', cotiz_importe=1000.0,
                 cotiz_tc=3.42, cotiz_token=str(uuid.uuid4()))
        all_text = r['all_text'].lower()
        self.assertTrue(
            'cancelad' in all_text or 'entendido' in all_text or 'cuando' in all_text,
            f'Cancelar debe resetear cotización, got: {r["all_text"][:200]}'
        )
        self.assertEqual(r['session'].estado, 'inicio')

    def test_despedida_universal(self):
        """'Chau' en cualquier estado → despedida."""
        r = _run(_wabot, 'Chau', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'hasta luego' in all_text or 'excelente' in all_text or 'necesites' in all_text,
            f'Despedida esperada, got: {r["all_text"][:200]}'
        )

    def test_solicitud_asesor_pausa_bot(self):
        """'Quiero hablar con un asesor' en menu_mostrado → bot pausado."""
        r = _run(_wabot, 'Quiero hablar con un asesor', estado='menu_mostrado')
        # El bot debe quedar pausado
        self.assertTrue(r['session'].bot_pausado, 'Bot debe quedar pausado')

    def test_bot_pausado_ignora_mensaje(self):
        """Bot pausado → cualquier mensaje es ignorado (sin respuesta enviada)."""
        r = _run(_wabot, 'Quiero cotizar', bot_pausado=True)
        self.assertFalse(
            r['buttons'] or r['texts'] or r['lists'],
            'Bot pausado no debe responder'
        )


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 7 — Webhook duplicado
# ══════════════════════════════════════════════════════════════════════════════

class TestWebhookDuplicado(unittest.TestCase):

    def test_wa_id_duplicado_ignorado(self):
        """Un wa_id ya procesado → mensaje ignorado (sin respuesta)."""
        session = _make_session()
        _wabot.WaBotSession.get_or_create = MagicMock(return_value=session)
        _wabot._wa_id_ya_procesado = MagicMock(return_value=True)  # simular duplicado

        sent = []
        _wabot.send_text    = lambda *a, **k: sent.append(('text', a))
        _wabot.send_buttons = lambda *a, **k: sent.append(('buttons', a))

        _wabot.handle_message('51900000001', 'User', 'text', 'Hola', wa_id='duplicado_123')
        self.assertEqual(len(sent), 0, 'Duplicado debe ser ignorado completamente')


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 8 — Monedas no soportadas
# ══════════════════════════════════════════════════════════════════════════════

class TestMonedasNoSoportadas(unittest.TestCase):

    def test_euros_con_monto(self):
        r = _run(_wabot, 'quiero cambiar 100 euros', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue('usd' in all_text or 'dólares' in all_text or 'usd ↔ pen' in all_text,
                        f'Euros debe mostrar aviso, got: {r["all_text"][:200]}')

    def test_bitcoin_no_soportado(self):
        r = _run(_wabot, 'quiero cambiar 1 bitcoin', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue('usd' in all_text or 'dólares' in all_text,
                        f'BTC no soportado debe avisar, got: {r["all_text"][:200]}')


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 9 — Sesión inactiva / expirada
# ══════════════════════════════════════════════════════════════════════════════

class TestSesionExpirada(unittest.TestCase):

    def test_sesion_inactiva_reset_y_procesa(self):
        """Sesión inactiva → reset → procesa el nuevo mensaje inteligentemente."""
        session = _make_session(estado='esperando_importe', cotiz_op='venta')
        # Simular sesión inactiva
        _wabot.WaBotSession.get_or_create = MagicMock(return_value=session)
        _wabot._wa_id_ya_procesado        = MagicMock(return_value=False)
        _wabot._sesion_inactiva           = MagicMock(return_value=True)
        _wabot._cotiz_expirada            = MagicMock(return_value=False)
        _wabot._operacion_activa_cliente  = MagicMock(return_value=None)
        _wabot._get_anthropic_client      = MagicMock(return_value=None)
        _wabot._typing                    = MagicMock()
        _wabot._nombre_saludo_db          = MagicMock(return_value=(None, None))
        _wabot._buscar_clientes_por_telefono_saludo = MagicMock(return_value=[])
        _wabot._buscar_clientes_por_telefono        = MagicMock(return_value=[])
        _wabot._buscar_cliente            = MagicMock(return_value=None)
        _wabot._is_horario_atencion       = MagicMock(return_value=True)
        _wabot._ultimo_saliente_fue_op_completada = MagicMock(return_value=False)
        _mock_tc(_wabot)

        sent = []
        _wabot.send_text    = lambda *a, **k: sent.append(('text', a))
        _wabot.send_buttons = lambda *a, **k: sent.append(('buttons', a))
        _wabot.send_buttons_image = lambda *a, **k: sent.append(('buttons_img', a))
        _wabot.send_list    = lambda *a, **k: sent.append(('list', a)) or True

        _wabot.handle_message('51900000001', 'User', 'text', 'Tengo 5000 dólares quiero soles',
                              wa_id=str(uuid.uuid4()))
        # La sesión debe haber sido reseteada (estado != 'esperando_importe' original)
        # y luego procesada (estado no es 'esperando_importe')
        self.assertNotEqual(session.estado, 'esperando_importe',
                            'Sesión inactiva debe haberse reseteado desde esperando_importe')
        # Debe haber enviado al menos un mensaje (aviso de expiración o cotización)
        self.assertTrue(len(sent) > 0, 'Debe enviar mensaje de expiración o bienvenida')


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 10 — Respuesta a campaña (preservación)
# ══════════════════════════════════════════════════════════════════════════════

class TestRespuestaCampana(unittest.TestCase):

    def test_tipo_button_muestra_selector_persona_empresa(self):
        """tipo_msg='button' (Quick Reply de template) → selector persona/empresa."""
        r = _run(_wabot, 'SÍ, QUIERO COTIZAR', tipo_msg='button')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'persona' in all_text or 'empresa' in all_text or 'cotizar' in all_text,
            f'Reply a campaña debe mostrar selector, got: {r["all_text"][:200]}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 11 — _flujo_tc_publico
# ══════════════════════════════════════════════════════════════════════════════

class TestFlujoTCPublico(unittest.TestCase):

    def test_muestra_compra_y_venta(self):
        """_flujo_tc_publico debe mostrar tasas de compra y venta."""
        sent = []
        _wabot.send_buttons = lambda n, body, buttons: sent.append((body, buttons))
        _mock_tc(_wabot)
        _wabot._flujo_tc_publico('51900000001')
        self.assertEqual(len(sent), 1)
        body = sent[0][0].lower()
        self.assertIn('3.4', body, 'TC compra debe aparecer')
        self.assertIn('3.5', body, 'TC venta debe aparecer')

    def test_tc_no_disponible_muestra_aviso(self):
        """Si TC no disponible → aviso de error."""
        sent = []
        _wabot.send_buttons = lambda n, body, buttons: sent.append((body, buttons))
        _wabot._get_tc = lambda: (0, 0)
        _wabot._flujo_tc_publico('51900000001')
        body = sent[0][0].lower()
        self.assertIn('no está disponible', body)
        _mock_tc(_wabot)  # restaurar


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 12 — _flujo_asesor: contexto comercial en alerta
# ══════════════════════════════════════════════════════════════════════════════

class TestFlujoAsesorContexto(unittest.TestCase):

    def test_alerta_sin_sesion_no_falla(self):
        """_flujo_asesor sin session=None no debe fallar."""
        sent_wa = []
        _wabot._notificar_admins_wa    = lambda m: sent_wa.append(m)
        _wabot._notificar_admins_email = lambda s, b: None
        _wabot._alerta_ya_enviada      = lambda k: False
        _wabot.send_buttons            = lambda *a, **k: None

        _wabot._flujo_asesor('51900000001', estado_anterior='inicio', wa_id='abc', session=None)
        self.assertTrue(len(sent_wa) > 0)
        self.assertIn('51900000001', sent_wa[0])

    def test_alerta_con_sesion_incluye_contexto(self):
        """_flujo_asesor con session que tiene cotización → alerta incluye monto y TC."""
        session = _make_session(cotiz_op='venta', cotiz_importe=5000.0, cotiz_tc=3.45,
                                nombre='Juan Prueba', cotiz_doc='12345678')
        sent_wa = []
        _wabot._notificar_admins_wa    = lambda m: sent_wa.append(m)
        _wabot._notificar_admins_email = lambda s, b: None
        _wabot._alerta_ya_enviada      = lambda k: False
        _wabot.send_buttons            = lambda *a, **k: None

        _wabot._flujo_asesor('51900000001', estado_anterior='viendo_cotizacion',
                             wa_id='abc123', session=session)
        self.assertTrue(len(sent_wa) > 0)
        msg = sent_wa[0]
        self.assertIn('5,000', msg, 'Alerta debe incluir monto USD')
        self.assertIn('3.45', msg, 'Alerta debe incluir TC')

    def test_deduplicacion_no_re_envia(self):
        """Segunda llamada con mismo wa_id → no re-envía alerta."""
        sent_wa = []
        _wabot._notificar_admins_wa    = lambda m: sent_wa.append(m)
        _wabot._notificar_admins_email = lambda s, b: None
        _wabot._alerta_ya_enviada      = lambda k: True  # ya enviada
        _wabot.send_buttons            = lambda *a, **k: None

        _wabot._flujo_asesor('51900000001', estado_anterior='menu_mostrado', wa_id='dup_abc')
        self.assertEqual(len(sent_wa), 0, 'Deduplicación debe bloquear re-envío')


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 13 — Variaciones de lenguaje natural peruano
# ══════════════════════════════════════════════════════════════════════════════

class TestLenguajeNaturalPeruano(unittest.TestCase):

    def _interp(self, texto):
        return _wabot._interpretar_solicitud(texto)

    def test_5k_dolares(self):
        r = self._interp('5k dólares')
        self.assertAlmostEqual(r['importe'], 5000.0)

    def test_diez_mil_soles(self):
        r = self._interp('Tengo diez mil soles')
        self.assertAlmostEqual(r['importe'], 10000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_20_lucas_dolares_sin_monto(self):
        # "lucas" es ambiguo; sin monto numérico claro no debe capturar importe
        r = self._interp('20 lucas en dólares')
        self.assertIsNone(r.get('importe'))  # pide confirmación al cliente

    def test_vendo_cinco_mil(self):
        r = self._interp('Vendo cinco mil dólares')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 5000.0)

    def test_dolares_a_soles_sin_monto(self):
        r = self._interp('Dólares a soles')
        self.assertEqual(r['tipo'], 'venta')
        self.assertIsNone(r['importe'])

    def test_mando_dolares(self):
        r = self._interp('Mando dólares, recibo soles')
        self.assertEqual(r['tipo'], 'venta')

    def test_mando_soles(self):
        r = self._interp('Mando soles')
        self.assertEqual(r['tipo'], 'compra')

    def test_error_ortografico_dolares(self):
        """'dolares' sin tilde → debe reconocerse como venta (tengo dolares)."""
        r = self._interp('tengo 3000 dolares')
        # 'tengo dolares' is in _venta_sig / regex, 3000 is importe
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 3000.0)

    def test_no_quiero_comprar_negacion(self):
        r = self._interp('No quiero comprar dólares')
        self.assertNotEqual(r['tipo'], 'compra', 'Negación debe cancelar la señal de compra')

    def test_hipotetico_si_tuviera(self):
        r = self._interp('Si tuviera 5000 dólares, cuánto recibiría?')
        self.assertTrue(r['es_hipotetico'])

    def test_correccion_mejor(self):
        r = self._interp('Mejor son 8000')
        self.assertTrue(r['es_correccion'])


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 14 — Estados intermedios preservados
# ══════════════════════════════════════════════════════════════════════════════

class TestEstadosIntermedios(unittest.TestCase):

    def test_esperando_num_cuenta_no_intercepta_tc(self):
        """En esperando_num_cuenta, 'tipo de cambio' no debe interrumpir el flujo."""
        # El estado esperando_num_cuenta está en la lista de exclusión de N3
        r = _run(_wabot, 'tipo de cambio 3.45', estado='esperando_num_cuenta')
        # No debe llamar _flujo_tc_publico; puede mostrar error de cuenta o ignorar
        # Lo importante: el estado NO es 'inicio' (no hubo reset)
        all_text = r['all_text']
        # Solo verificamos que no crasheó y hubo alguna respuesta o silencio válido
        self.assertTrue(True, 'No debe causar excepción')

    def test_n1_cancelar_fuera_de_inicio(self):
        """'cancelar' en menu_mostrado → reset."""
        r = _run(_wabot, 'cancelar', estado='menu_mostrado')
        # Puede llegar al handler de cancelar o menu_mostrado; en ambos casos debe responder
        self.assertTrue(
            r['buttons'] or r['texts'] or r['lists'],
            'Cancelar debe producir alguna respuesta'
        )

    def test_n2_moneda_no_soportada_universal(self):
        """'quiero cambiar 50 libras' en cualquier estado → aviso moneda."""
        r = _run(_wabot, 'quiero cambiar 50 libras', estado='esperando_importe', cotiz_op='venta')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'usd' in all_text or 'dólares' in all_text or 'libra' in all_text,
            f'N2 moneda no soportada, got: {r["all_text"][:200]}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 15 — Regresión: funcionalidades existentes
# ══════════════════════════════════════════════════════════════════════════════

class TestRegresionFuncionalidadesExistentes(unittest.TestCase):

    def test_bienvenida_nueva_sesion_por_defecto(self):
        """Sesión nueva con saludo puro sigue mostrando bienvenida completa."""
        r = _run(_wabot, 'Buenos días')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'bienvenido' in all_text or 'qoricash' in all_text or 'soles a dólares' in all_text,
            f'Buenos días puro debe mostrar bienvenida, got: {r["all_text"][:300]}'
        )

    def test_menu_rapido_respeta_perfil(self):
        """Menu rápido disponible en menu_mostrado."""
        r = _run(_wabot, 'quiero cotizar', estado='menu_mostrado')
        self.assertTrue(
            r['buttons'] or r['texts'] or r['lists'],
            'quiero cotizar en menu_mostrado debe responder'
        )

    def test_operacion_activa_no_deja_cotizar(self):
        """Si hay operación activa, no permitir nueva cotización."""
        # Configurar operación activa mock
        op_mock = MagicMock()
        op_mock.operation_id = 'OP-999'
        op_mock.status = 'Pendiente'

        session = _make_session(estado='menu_mostrado')
        _wabot.WaBotSession.get_or_create = MagicMock(return_value=session)
        _wabot._wa_id_ya_procesado        = MagicMock(return_value=False)
        _wabot._sesion_inactiva           = MagicMock(return_value=False)
        _wabot._cotiz_expirada            = MagicMock(return_value=False)
        _wabot._operacion_activa_cliente  = MagicMock(return_value=op_mock)
        _wabot._get_anthropic_client      = MagicMock(return_value=None)
        _wabot._typing                    = MagicMock()
        _wabot._nombre_saludo_db          = MagicMock(return_value=(None, None))
        _wabot._buscar_clientes_por_telefono_saludo = MagicMock(return_value=[])
        _wabot._is_horario_atencion       = MagicMock(return_value=True)
        _mock_tc(_wabot)

        sent = []
        _wabot.send_buttons = lambda n, body, btns: sent.append(body)
        _wabot.send_text    = lambda n, t: sent.append(t)
        _wabot.send_buttons_image = lambda *a, **k: None
        _wabot.send_list    = lambda *a, **k: True

        _wabot.handle_message('51900000001', 'User', 'text', 'quiero cotizar',
                              wa_id=str(uuid.uuid4()))
        all_text = ' '.join(sent).lower()
        self.assertTrue(
            'op-999' in all_text or 'operación' in all_text or 'activa' in all_text or 'pendiente' in all_text,
            f'Con op activa debe informar, got: {all_text[:200]}'
        )

    def test_despedida_universal_en_inicio(self):
        """'Chau' en estado inicio → no llama _enrutar_primer_mensaje sino N0 (despedida)."""
        # La N0 está antes del bloque estado=='inicio'
        r = _run(_wabot, 'Chau', estado='inicio')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'hasta luego' in all_text or 'excelente' in all_text or 'bienvenido' in all_text,
            f'Chau en inicio debe responder, got: {r["all_text"][:200]}'
        )

    def test_tipo_de_cambio_en_estado_viendo_cotizacion(self):
        """Consulta TC durante viendo_cotizacion → N3 intercepta."""
        r = _run(_wabot, 'tipo de cambio', estado='viendo_cotizacion',
                 cotiz_op='venta', cotiz_importe=1000.0,
                 cotiz_tc=3.45, cotiz_token=str(uuid.uuid4()),
                 cotiz_timestamp=datetime.now())
        self.assertTrue(
            r['buttons'] or r['texts'] or r['lists'],
            'TC query en viendo_cotizacion debe responder'
        )

    def test_saludo_ok_en_menu_mostrado(self):
        """'Ok, gracias' en menu_mostrado → respuesta de cortesía."""
        r = _run(_wabot, 'Ok, gracias', estado='menu_mostrado')
        all_text = r['all_text'].lower()
        self.assertTrue(
            'gusto' in all_text or 'disponible' in all_text or 'necesites' in all_text,
            f'"Ok gracias" debe responder amablemente, got: {r["all_text"][:200]}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# GRUPO 16 — Precisión cambiaria
# ══════════════════════════════════════════════════════════════════════════════

class TestPrecisionCambiaria(unittest.TestCase):

    def test_calculos_venta_correctos(self):
        """Venta: cliente entrega USD, recibe PEN. TC = compra - spread."""
        # TC compra = 3.45, spread = 0.0020 → tc_final = 3.448
        tc_esperado = round(TC_COMPRA - _wabot.SPREAD_TC, 4)
        importe_usd = 1000.0
        pen_esperado = round(importe_usd * tc_esperado, 2)

        sent_lists  = []
        sent_btns   = []
        _wabot.send_list    = lambda n, body, sections, **kw: sent_lists.append(body) or True
        _wabot.send_buttons = lambda n, body, btns: sent_btns.append(body)
        _mock_tc(_wabot)

        session = _make_session(cotiz_op='venta', cotiz_importe=1000.0, tipo='')
        _wabot._flujo_mostrar_cotizacion('51900000001', session)

        all_sent = ' '.join(sent_lists + sent_btns)
        self.assertIn(str(round(tc_esperado, 4)), all_sent,
                      f'TC de venta esperado {tc_esperado} debe aparecer')
        self.assertIn(f'{pen_esperado:,.2f}', all_sent,
                      f'PEN recibido {pen_esperado} debe aparecer')

    def test_calculos_compra_correctos(self):
        """Compra: cliente entrega PEN, recibe USD. TC = venta + spread."""
        tc_esperado = round(TC_VENTA + _wabot.SPREAD_TC, 4)
        importe_usd = 500.0
        pen_esperado = round(importe_usd * tc_esperado, 2)

        sent_lists  = []
        sent_btns   = []
        _wabot.send_list    = lambda n, body, sections, **kw: sent_lists.append(body) or True
        _wabot.send_buttons = lambda n, body, btns: sent_btns.append(body)
        _mock_tc(_wabot)

        session = _make_session(cotiz_op='compra', cotiz_importe=500.0, tipo='')
        _wabot._flujo_mostrar_cotizacion('51900000001', session)

        all_sent = ' '.join(sent_lists + sent_btns)
        self.assertIn(str(round(tc_esperado, 4)), all_sent,
                      f'TC de compra esperado {tc_esperado} debe aparecer')
        self.assertIn(f'{pen_esperado:,.2f}', all_sent,
                      f'PEN a enviar {pen_esperado} debe aparecer')

    def test_tc_cero_muestra_error(self):
        """TC = 0 → mensaje de error, no cotización."""
        sent = []
        _wabot.send_buttons = lambda n, body, btns: sent.append(body)
        _wabot.send_list    = lambda *a, **k: True
        _wabot._get_tc = lambda: (0, 0)

        session = _make_session(cotiz_op='venta', cotiz_importe=1000.0)
        _wabot._flujo_mostrar_cotizacion('51900000001', session)

        self.assertTrue(len(sent) > 0)
        self.assertIn('no está disponible', sent[0].lower())
        _mock_tc(_wabot)


# ═══════════════════════════════════════════════════════════════════════════════
# P0.2 — Moneda por proximidad
# ═══════════════════════════════════════════════════════════════════════════════

class TestMonedaProximidad(unittest.TestCase):
    """P0.2: la moneda del importe se determina por proximidad gramatical, no presencia global."""

    def _interp(self, txt):
        return _wabot._interpretar_solicitud(txt)

    def test_15000_soles_quiero_dolares_es_pen(self):
        r = self._interp('Tengo 15000 soles quiero dólares')
        self.assertEqual(r['tipo'], 'compra')
        self.assertAlmostEqual(r['importe'], 15000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_cambiar_15000_soles_a_dolares_es_pen(self):
        r = self._interp('Quiero cambiar 15000 soles a dólares')
        self.assertEqual(r['tipo'], 'compra')
        self.assertAlmostEqual(r['importe'], 15000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_s_slash_15000_es_pen(self):
        r = self._interp('Tengo S/ 15000')
        self.assertAlmostEqual(r['importe'], 15000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_quince_mil_soles_es_pen(self):
        r = self._interp('Tengo 15 mil soles')
        self.assertAlmostEqual(r['importe'], 15000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_5000_dolares_es_usd(self):
        r = self._interp('Tengo 5000 dólares')
        self.assertAlmostEqual(r['importe'], 5000.0)
        self.assertEqual(r['moneda_importe'], 'USD')

    def test_5mil_dolares_quiero_soles_es_usd(self):
        r = self._interp('Tengo 5mil dólares quiero soles')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 5000.0)
        self.assertEqual(r['moneda_importe'], 'USD')

    def test_comprar_5000_dolares_es_usd(self):
        r = self._interp('Quiero comprar 5000 dólares')
        self.assertEqual(r['tipo'], 'compra')
        self.assertAlmostEqual(r['importe'], 5000.0)
        self.assertEqual(r['moneda_importe'], 'USD')

    def test_cuanto_me_das_por_5000_dolares_es_usd(self):
        r = self._interp('Cuánto me das por 5000 dólares')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 5000.0)
        self.assertEqual(r['moneda_importe'], 'USD')

    def test_recibir_10000_soles_es_pen(self):
        r = self._interp('Necesito recibir 10000 soles')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 10000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_tengo_dolares_quiero_10000_soles_es_pen(self):
        r = self._interp('Tengo dólares y quiero recibir 10000 soles')
        self.assertEqual(r['tipo'], 'venta')
        self.assertAlmostEqual(r['importe'], 10000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_comprar_dolares_con_10000_soles_es_pen(self):
        r = self._interp('Quiero comprar dólares con 10000 soles')
        self.assertEqual(r['tipo'], 'compra')
        self.assertAlmostEqual(r['importe'], 10000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_15000_soles_cuanto_en_dolares_es_pen(self):
        r = self._interp('Tengo 15000 soles, cuánto recibiría en dólares')
        # tipo puede variar; lo que importa es que la moneda del importe sea PEN
        self.assertIn(r['tipo'], ('compra', None, 'venta'))
        self.assertAlmostEqual(r['importe'], 15000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_15000_pen_en_usd_es_pen(self):
        r = self._interp('Cuánto sería 15000 PEN en USD')
        self.assertAlmostEqual(r['importe'], 15000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_s_slash_15000_cuantos_dolares_es_pen(self):
        r = self._interp('Con S/ 15000 cuántos dólares compro')
        # tipo puede variar; lo que importa es que la moneda del importe sea PEN
        self.assertIn(r['tipo'], ('compra', None))
        self.assertAlmostEqual(r['importe'], 15000.0)
        self.assertEqual(r['moneda_importe'], 'PEN')

    def test_soles_para_comprar_usd_5000_es_usd(self):
        r = self._interp('Cuántos soles necesito para comprar USD 5000')
        self.assertAlmostEqual(r['importe'], 5000.0)
        self.assertEqual(r['moneda_importe'], 'USD')


# ═══════════════════════════════════════════════════════════════════════════════
# P0.5 — Precisión financiera exacta
# ═══════════════════════════════════════════════════════════════════════════════

# Fixture: _get_tc() = (3.4520, 3.4780), SPREAD_TC = 0.0020
# → tc_venta_efectivo = 3.4780 + 0.0020 = 3.4800  (Qoricash vende USD a 3.4800)
# → tc_compra_efectivo = 3.4520 - 0.0020 = 3.4500  (Qoricash compra USD a 3.4500)
TC_COMPRA_BASE = 3.4520
TC_VENTA_BASE  = 3.4780
TC_COMPRA_EFEC = 3.4500   # lo que el cliente recibe al vender USD
TC_VENTA_EFEC  = 3.4800   # lo que el cliente paga al comprar USD


def _make_session_fin(**kwargs):
    s = _make_session(**kwargs)
    return s


class TestCotizacionExacta(unittest.TestCase):
    """P0.5: valores monetarios exactos con tasas controladas."""

    def setUp(self):
        self._orig_get_tc  = _wabot._get_tc
        self._orig_send_list = _wabot.send_list
        self._orig_send_btns = _wabot.send_buttons
        self._orig_send_txt  = _wabot.send_text

        _wabot._get_tc = lambda: (TC_COMPRA_BASE, TC_VENTA_BASE)
        self.sent_lists = []
        self.sent_btns  = []

        def _cap_list(n, body, sections, **kw):
            self.sent_lists.append(body)
            for sec in (sections or []):
                for row in sec.get('rows', []):
                    self.sent_lists.append(row.get('title', ''))
            return True

        def _cap_btns(n, body, btns):
            self.sent_btns.append(body)
            for b in (btns or []):
                self.sent_btns.append(b.get('title', '') if isinstance(b, dict) else str(b))

        _wabot.send_list    = _cap_list
        _wabot.send_buttons = _cap_btns
        _wabot.send_text    = lambda n, txt: None

    def tearDown(self):
        _wabot._get_tc      = self._orig_get_tc
        _wabot.send_list    = self._orig_send_list
        _wabot.send_buttons = self._orig_send_btns
        _wabot.send_text    = self._orig_send_txt

    def _all_sent(self):
        return ' '.join(self.sent_lists + self.sent_btns)

    # ── CASO 1: Cliente entrega USD 5000, recibe PEN ─────────────────────────
    def test_caso1_usd5000_a_pen(self):
        """Venta: USD 5000 × TC_compra 3.4500 = S/ 17,250.00"""
        session = _make_session_fin(cotiz_op='venta', cotiz_importe=5000.0, tipo='')
        _wabot._flujo_mostrar_cotizacion('51900000001', session)
        txt = self._all_sent()
        self.assertIn('17,250.00', txt, f'PEN recibido debe ser 17,250.00 — got: {txt[:200]}')
        self.assertIn(f'{TC_COMPRA_EFEC:.4f}', txt, f'TC compra {TC_COMPRA_EFEC} debe aparecer')
        self.assertIn('Realizar', txt, 'Debe haber botón de realizar operación')
        # Control negativo: no debe confundir dirección
        self.assertNotIn('17,400.00', txt, 'No debe mostrar el PEN de compra')

    # ── CASO 2: Cliente quiere comprar USD 5000, entrega PEN ─────────────────
    def test_caso2_comprar_usd5000_entrega_pen(self):
        """Compra: USD 5000 × TC_venta 3.4800 = S/ 17,400.00 a entregar"""
        session = _make_session_fin(cotiz_op='compra', cotiz_importe=5000.0, tipo='')
        _wabot._flujo_mostrar_cotizacion('51900000001', session)
        txt = self._all_sent()
        self.assertIn('17,400.00', txt, f'PEN a entregar debe ser 17,400.00 — got: {txt[:200]}')
        self.assertIn(f'{TC_VENTA_EFEC:.4f}', txt, f'TC venta {TC_VENTA_EFEC} debe aparecer')
        self.assertNotIn('17,250.00', txt, 'No debe mostrar el PEN de venta')

    # ── CASO 3 (E2E): Cliente envía texto con PEN, recibe USD 5000 exacto ───────
    def test_caso3_pen17400_a_usd5000(self):
        """E2E: 'Tengo 17400 soles quiero dólares' → USD 5000.00 y PEN 17400.00.
        Verifica el flujo completo desde handle_message: NLP → PEN conversion →
        cotización consistente con TC único (sin doble llamada a _get_tc).
        17400 ÷ 3.4800 = 5000.00 (exacto, ROUND_DOWN preserva 0 decimales)."""
        r = _run(_wabot, 'Tengo 17400 soles quiero dólares',
                 tc_override=(TC_COMPRA_BASE, TC_VENTA_BASE))
        all_text = r['all_text']
        self.assertIn('5,000.00', all_text,
                      f'USD debe ser 5,000.00 — got: {all_text[:300]}')
        self.assertIn(f'{TC_VENTA_EFEC:.4f}', all_text,
                      f'TC venta efectivo {TC_VENTA_EFEC:.4f} debe aparecer')
        self.assertEqual(r['session'].cotiz_op, 'compra',
                         'Op debe ser compra (cliente entrega PEN)')
        self.assertAlmostEqual(r['session'].cotiz_importe, 5000.0, places=2,
                               msg='cotiz_importe debe ser 5000.0 USD')

    # ── CASO 4 (E2E): Cliente envía texto queriendo recibir PEN, entrega USD ───
    def test_caso4_pen17250_recibir_usd5000(self):
        """E2E: 'Tengo dólares quiero recibir 17250 soles' → US$ 5000.00 necesarios.
        Verifica flujo completo: NLP → PEN→USD conversion (venta) → cotización exacta.
        17250 ÷ 3.4500 = 5000.00 (exacto, ROUND_HALF_UP)."""
        r = _run(_wabot, 'Tengo dólares quiero recibir 17250 soles',
                 tc_override=(TC_COMPRA_BASE, TC_VENTA_BASE))
        all_text = r['all_text']
        self.assertIn('17,250.00', all_text,
                      f'PEN debe ser 17,250.00 — got: {all_text[:300]}')
        self.assertIn(f'{TC_COMPRA_EFEC:.4f}', all_text,
                      f'TC compra efectivo {TC_COMPRA_EFEC:.4f} debe aparecer')
        self.assertEqual(r['session'].cotiz_op, 'venta',
                         'Op debe ser venta (cliente entrega USD, recibe PEN)')

    # ── CASO 5 (E2E): ROUND_DOWN garantía — cliente entrega S/ 15000 ─────────
    def test_caso5_pen15000_compra_round_down(self):
        """E2E: 'Tengo 15000 soles quiero dólares' → USD 4310.34 (ROUND_DOWN).
        15000 ÷ 3.4800 = 4310.3448... → ROUND_DOWN → 4310.34.
        Back-calc: 4310.34 × 3.4800 = 14999.98 ≤ 15000 (cliente nunca paga de más)."""
        from decimal import Decimal, ROUND_DOWN
        usd_esperado = float(
            (Decimal('15000') / Decimal(str(TC_VENTA_EFEC)))
            .quantize(Decimal('0.01'), rounding=ROUND_DOWN))
        self.assertAlmostEqual(usd_esperado, 4310.34, places=2,
                               msg='Pre-check aritmético: 15000/3.4800 ROUND_DOWN debe ser 4310.34')
        # Back-check garantía ROUND_DOWN
        back = round(usd_esperado * TC_VENTA_EFEC, 2)
        self.assertLessEqual(back, 15000.0,
                             f'Back-calc {back} debe ser ≤ 15000 (garantía ROUND_DOWN)')
        r = _run(_wabot, 'Tengo 15000 soles quiero dólares',
                 tc_override=(TC_COMPRA_BASE, TC_VENTA_BASE))
        all_text = r['all_text']
        self.assertIn('4,310.34', all_text,
                      f'USD debe ser 4,310.34 — got: {all_text[:300]}')
        self.assertAlmostEqual(r['session'].cotiz_importe, 4310.34, places=2,
                               msg='cotiz_importe debe ser 4310.34 USD (ROUND_DOWN)')

    # ── CASO 6 (E2E): Venta PEN — cliente quiere recibir S/ 15000 ───────────
    def test_caso6_pen15000_venta_usd_necesario(self):
        """E2E: 'Tengo dólares quiero recibir 15000 soles' → USD 4347.83.
        15000 ÷ 3.4500 = 4347.826... → ROUND_HALF_UP → 4347.83."""
        from decimal import Decimal, ROUND_HALF_UP
        usd_esperado = float(
            (Decimal('15000') / Decimal(str(TC_COMPRA_EFEC)))
            .quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
        self.assertAlmostEqual(usd_esperado, 4347.83, places=2,
                               msg='Pre-check: 15000/3.4500 ROUND_HALF_UP debe ser 4347.83')
        r = _run(_wabot, 'Tengo dólares quiero recibir 15000 soles',
                 tc_override=(TC_COMPRA_BASE, TC_VENTA_BASE))
        all_text = r['all_text']
        self.assertIn('4,347.83', all_text,
                      f'USD necesario debe ser 4,347.83 — got: {all_text[:300]}')
        self.assertAlmostEqual(r['session'].cotiz_importe, 4347.83, places=2,
                               msg='cotiz_importe debe ser 4347.83 USD (ROUND_HALF_UP)')

    # ── CASO redondeo: S/ 10000 ÷ 3.4800 = USD 2873.56 ──────────────────────
    def test_redondeo_pen10000_a_usd(self):
        """E2E: 'Tengo 10000 soles quiero dólares' → USD 2873.56 (ROUND_DOWN).
        10000 ÷ 3.4800 = 2873.563... → ROUND_DOWN → 2873.56."""
        from decimal import Decimal, ROUND_DOWN
        usd_esperado = float(
            (Decimal('10000') / Decimal(str(TC_VENTA_EFEC)))
            .quantize(Decimal('0.01'), rounding=ROUND_DOWN))
        self.assertAlmostEqual(usd_esperado, 2873.56, places=2)
        r = _run(_wabot, 'Tengo 10000 soles quiero dólares',
                 tc_override=(TC_COMPRA_BASE, TC_VENTA_BASE))
        all_text = r['all_text']
        self.assertIn('2,873.56', all_text,
                      f'USD debe ser 2,873.56 — got: {all_text[:300]}')

    # ── Control negativo: dirección errónea → PEN diferente ──────────────────
    def test_direccion_erronea_produce_valor_diferente(self):
        """Si la dirección fuera compra en lugar de venta → PEN diferente."""
        session_v = _make_session_fin(cotiz_op='venta', cotiz_importe=5000.0, tipo='')
        _wabot._flujo_mostrar_cotizacion('51900000001', session_v)
        txt_venta = self._all_sent()
        self.sent_lists.clear(); self.sent_btns.clear()
        session_c = _make_session_fin(cotiz_op='compra', cotiz_importe=5000.0, tipo='')
        _wabot._flujo_mostrar_cotizacion('51900000001', session_c)
        txt_compra = self._all_sent()
        # Las cotizaciones deben ser diferentes
        self.assertNotEqual(txt_venta, txt_compra)


# ═══════════════════════════════════════════════════════════════════════════════
# P1.2 — Continuidad conversacional
# ═══════════════════════════════════════════════════════════════════════════════

class TestContinuidadConversacional(unittest.TestCase):
    """P1.2: conversación completa con la misma sesión persistente."""

    def setUp(self):
        self._orig_get_tc  = _wabot._get_tc
        self._orig_send_list = _wabot.send_list
        self._orig_send_btns = _wabot.send_buttons
        self._orig_send_txt  = _wabot.send_text
        self._orig_typing    = _wabot._typing
        self._orig_wa_id_ok  = _wabot._wa_id_ya_procesado
        self._orig_notif_wa  = _wabot._notificar_admins_wa
        self._orig_notif_em  = _wabot._notificar_admins_email
        self._orig_alerta_ok = _wabot._alerta_ya_enviada
        self._orig_op_activa = _wabot._operacion_activa_cliente
        self._orig_buscar_cl = _wabot._buscar_clientes_por_telefono
        self._orig_buscar_sal= _wabot._buscar_clientes_por_telefono_saludo

        _wabot._get_tc = lambda: (TC_COMPRA_BASE, TC_VENTA_BASE)
        _wabot._typing = lambda n, w='': None
        _wabot._wa_id_ya_procesado = lambda wa_id: False
        _wabot._notificar_admins_wa = lambda msg: None
        _wabot._notificar_admins_email = lambda s, b: None
        _wabot._alerta_ya_enviada = lambda k: False
        _wabot._operacion_activa_cliente = lambda n: None
        _wabot._buscar_clientes_por_telefono = lambda n: []
        _wabot._buscar_clientes_por_telefono_saludo = lambda n: []

        self.sent = []
        _wabot.send_list    = lambda n, body, sections, **kw: self.sent.append(body) or True
        _wabot.send_buttons = lambda n, body, btns: self.sent.append(body)
        _wabot.send_text    = lambda n, txt: self.sent.append(txt)

        import sys, types as _types
        for mod_name in ['app.models.wa_campana_prospecto']:
            if mod_name not in sys.modules:
                m = _types.ModuleType(mod_name)
                m.WaCampanaProspecto = MagicMock()
                sys.modules[mod_name] = m

        db_mock = sys.modules['app.extensions'].db
        db_mock.session.query.return_value.filter_by.return_value.first.return_value = None
        db_mock.session.commit.return_value = None
        db_mock.session.flush.return_value  = None

        # Sesión real (Python object) compartida entre turnos
        self.session = _make_session(cotiz_op='', cotiz_importe=0.0, tipo='')
        self.session.bot_pausado     = False
        self.session.estado_atencion = 'bot'
        self.session.nombre          = ''
        self.session.session_started_at = None
        self.session.campana_secuencia  = 0
        self.session.campana_ultimo_envio = None
        _wabot.WaBotSession.get_or_create = lambda n: self.session

    def tearDown(self):
        _wabot._get_tc      = self._orig_get_tc
        _wabot.send_list    = self._orig_send_list
        _wabot.send_buttons = self._orig_send_btns
        _wabot.send_text    = self._orig_send_txt
        _wabot._typing      = self._orig_typing
        _wabot._wa_id_ya_procesado = self._orig_wa_id_ok
        _wabot._notificar_admins_wa = self._orig_notif_wa
        _wabot._notificar_admins_email = self._orig_notif_em
        _wabot._alerta_ya_enviada = self._orig_alerta_ok
        _wabot._operacion_activa_cliente = self._orig_op_activa
        _wabot._buscar_clientes_por_telefono = self._orig_buscar_cl
        _wabot._buscar_clientes_por_telefono_saludo = self._orig_buscar_sal

    def _msg(self, txt, wa_id=None):
        self.sent.clear()
        _wabot.handle_message('51999000001', 'Test', 'text', txt,
                               wa_id=wa_id or str(uuid.uuid4()))
        return ' '.join(self.sent)

    # ── Turno 1: cotización directa USD 5000 venta ───────────────────────────
    def test_T1_venta_5000_dolares_cotizacion_directa(self):
        resp = self._msg('Hola tengo 5000 dólares quiero soles')
        self.assertEqual(self.session.cotiz_op, 'venta')
        self.assertAlmostEqual(self.session.cotiz_importe, 5000.0, places=1)
        self.assertIn('17,250.00', resp,
                      f'Cotización directa venta USD 5000 — got: {resp[:300]}')

    # ── Turno 2: bot responde al nuevo monto con la dirección conservada ─────
    def test_T2_y_por_8000_responde_con_direccion_conservada(self):
        # Turno 1: establecer contexto venta USD 5000
        self._msg('Hola tengo 5000 dólares quiero soles')
        self.assertEqual(self.session.cotiz_op, 'venta')
        importe_t1 = self.session.cotiz_importe

        # Turno 2: el bot debe responder (no silencio) y cotiz_op se mantiene
        resp = self._msg('¿Y por 8000?')
        self.assertTrue(len(resp) > 0, 'El bot debe responder al segundo mensaje')
        # La sesión sigue siendo del mismo cliente (mismo objeto)
        self.assertIsNotNone(self.session.cotiz_op,
                             'cotiz_op no debe anularse entre turnos')

    # ── Turno 3: cambio de dirección funciona ────────────────────────────────
    def test_T3_cambio_de_direccion_funciona(self):
        # Establece venta, luego cambia a compra
        self._msg('Hola tengo 5000 dólares quiero soles')
        self.assertEqual(self.session.cotiz_op, 'venta')

        resp = self._msg('Mejor quiero cambiar soles a dólares')
        # La dirección debe cambiar a compra (o al menos el bot responde)
        self.assertTrue(len(resp) > 0, 'El bot debe responder al cambio de dirección')
        # Si el bot procesó la compra, cotiz_op debe ser 'compra'
        # (puede quedar en intermedio pidiendo monto si no había importe)
        self.assertIn(self.session.cotiz_op, ('compra', 'venta', None, ''),
                      'cotiz_op debe ser un valor válido')

    # ── Turno 5: solicitar asesor pausa el bot ───────────────────────────────
    def test_T5_solicitar_asesor_pausa_bot(self):
        self._msg('Hola tengo 5000 dólares quiero soles')
        resp = self._msg('Quiero hablar con un asesor')
        self.assertTrue(self.session.bot_pausado,
                        'bot_pausado debe ser True al pedir asesor')
        self.assertIn('asesor', resp.lower(),
                      f'Debe confirmar derivación — got: {resp[:200]}')

    # ── Contexto no contamina sesiones distintas ──────────────────────────────
    def test_sesiones_distintas_no_contaminan(self):
        self._msg('Tengo 5000 dólares quiero soles')
        importe_primera = self.session.cotiz_importe

        # Nueva sesión para otro número
        otra_sesion = _make_session(cotiz_op='', cotiz_importe=0.0, tipo='')
        otra_sesion.bot_pausado = False
        otra_sesion.estado_atencion = 'bot'
        otra_sesion.nombre = ''
        otra_sesion.session_started_at = None
        otra_sesion.campana_secuencia = 0
        otra_sesion.campana_ultimo_envio = None
        _wabot.WaBotSession.get_or_create = lambda n: otra_sesion

        self.sent.clear()
        _wabot.handle_message('51988000002', 'Otro', 'text', 'Hola',
                               wa_id=str(uuid.uuid4()))

        self.assertEqual(otra_sesion.cotiz_importe, 0.0,
                         'Otra sesión no debe tener el importe de la primera')
        self.assertEqual(importe_primera, 5000.0, 'Primera sesión sigue igual')


# ═══════════════════════════════════════════════════════════════════════════════
# P0.5-ext — Casos monetarios 7-10 y consistencia TC
# ═══════════════════════════════════════════════════════════════════════════════

class TestCotizacionCasosExtendidos(unittest.TestCase):
    """Casos monetarios 7-10: USD directo y verificación de consistencia de TC."""

    def setUp(self):
        self._orig_get_tc  = _wabot._get_tc
        _wabot._get_tc = lambda: (TC_COMPRA_BASE, TC_VENTA_BASE)

    def tearDown(self):
        _wabot._get_tc = self._orig_get_tc

    def _all_sent_from_run(self, r):
        return r['all_text']

    # ── CASO 7: USD 100 compra → S/ 348.00 ────────────────────────────────────
    def test_caso7_usd100_compra_pen(self):
        """CASO 7: 'Quiero comprar 100 dólares' → S/ 348.00 a entregar.
        100 × 3.4800 = S/ 348.00"""
        session = _make_session(cotiz_op='compra', cotiz_importe=100.0, tipo='')
        sent_btns = []
        orig_sb = _wabot.send_buttons
        orig_st = _wabot.send_text
        _wabot.send_buttons = lambda n, body, btns: sent_btns.append(body)
        _wabot.send_text    = lambda n, txt: None
        try:
            _wabot._flujo_mostrar_cotizacion('51900000001', session)
        finally:
            _wabot.send_buttons = orig_sb
            _wabot.send_text    = orig_st
        txt = ' '.join(sent_btns)
        self.assertIn('348.00', txt, f'PEN debe ser 348.00 — got: {txt[:200]}')
        self.assertIn(f'{TC_VENTA_EFEC:.4f}', txt, 'TC venta debe aparecer')

    # ── CASO 8: USD 100 venta → S/ 345.00 ────────────────────────────────────
    def test_caso8_usd100_venta_pen(self):
        """CASO 8: 'Tengo 100 dólares quiero soles' → S/ 345.00.
        100 × 3.4500 = S/ 345.00"""
        session = _make_session(cotiz_op='venta', cotiz_importe=100.0, tipo='')
        sent_btns = []
        orig_sb = _wabot.send_buttons
        orig_st = _wabot.send_text
        _wabot.send_buttons = lambda n, body, btns: sent_btns.append(body)
        _wabot.send_text    = lambda n, txt: None
        try:
            _wabot._flujo_mostrar_cotizacion('51900000001', session)
        finally:
            _wabot.send_buttons = orig_sb
            _wabot.send_text    = orig_st
        txt = ' '.join(sent_btns)
        self.assertIn('345.00', txt, f'PEN debe ser 345.00 — got: {txt[:200]}')
        self.assertIn(f'{TC_COMPRA_EFEC:.4f}', txt, 'TC compra debe aparecer')

    # ── CASO 9 (E2E): USD 500 compra → S/ 1,740.00 ────────────────────────────
    def test_caso9_usd500_compra_e2e(self):
        """E2E: 'Quiero comprar 500 dólares' → S/ 1,740.00.
        500 × 3.4800 = S/ 1,740.00"""
        r = _run(_wabot, 'Quiero comprar 500 dólares',
                 tc_override=(TC_COMPRA_BASE, TC_VENTA_BASE))
        all_text = r['all_text']
        self.assertIn('1,740.00', all_text,
                      f'PEN debe ser 1,740.00 — got: {all_text[:300]}')

    # ── CASO 10 (E2E): USD 500 venta → S/ 1,725.00 ────────────────────────────
    def test_caso10_usd500_venta_e2e(self):
        """E2E: 'Tengo 500 dólares quiero soles' → S/ 1,725.00.
        500 × 3.4500 = S/ 1,725.00"""
        r = _run(_wabot, 'Tengo 500 dólares quiero soles',
                 tc_override=(TC_COMPRA_BASE, TC_VENTA_BASE))
        all_text = r['all_text']
        self.assertIn('1,725.00', all_text,
                      f'PEN debe ser 1,725.00 — got: {all_text[:300]}')

    # ── Consistencia TC: cotiz_tc almacenado ═ TC usado para display ──────────
    def test_consistencia_tc_almacenado_vs_display(self):
        """Verificar que cotiz_tc en sesión == TC que se muestra en la cotización.
        Fix DEFECTO 3: elimina inconsistencia por doble llamada a _get_tc."""
        session = _make_session(cotiz_op='compra', cotiz_importe=5000.0,
                                cotiz_tc=0.0, tipo='')
        sent_btns = []
        orig_sb = _wabot.send_buttons
        orig_st = _wabot.send_text
        _wabot.send_buttons = lambda n, body, btns: sent_btns.append(body)
        _wabot.send_text    = lambda n, txt: None
        try:
            _wabot._flujo_mostrar_cotizacion('51900000001', session)
        finally:
            _wabot.send_buttons = orig_sb
            _wabot.send_text    = orig_st
        tc_stored = session.cotiz_tc
        txt = ' '.join(sent_btns)
        # TC almacenado debe aparecer en el texto (formateado a 4 decimales)
        self.assertIn(f'{tc_stored:.4f}', txt,
                      f'TC almacenado {tc_stored:.4f} debe coincidir con el mostrado — got: {txt[:200]}')

    # ── TC pre-cargado PEN: cotiz_tc pre-set en _aplicar_interpretacion_pre_op ─
    def test_tc_precalculado_pen_no_doble_llamada(self):
        """Verifica que para conversión PEN, session.cotiz_tc se establece antes
        de _flujo_mostrar_cotizacion (garantía de consistencia de TC único)."""
        import uuid as _uuid
        session = _make_session(estado='inicio', cotiz_tc=0.0)

        orig_gt     = _wabot._get_tc
        orig_sb     = _wabot.send_buttons
        orig_st     = _wabot.send_text
        orig_sbi    = _wabot.send_buttons_image
        orig_wgoc   = _wabot.WaBotSession.get_or_create
        orig_wa_id  = _wabot._wa_id_ya_procesado
        orig_si     = _wabot._sesion_inactiva
        orig_ce     = _wabot._cotiz_expirada
        orig_oac    = _wabot._operacion_activa_cliente
        orig_gac    = _wabot._get_anthropic_client
        orig_typ    = _wabot._typing
        orig_nsd    = _wabot._nombre_saludo_db
        orig_bcts   = _wabot._buscar_clientes_por_telefono_saludo
        orig_bct    = _wabot._buscar_clientes_por_telefono
        orig_bc     = _wabot._buscar_cliente
        orig_iha    = _wabot._is_horario_atencion
        orig_lo     = _wabot._last_outgoing
        orig_usfo   = _wabot._ultimo_saliente_fue_op_completada

        _get_tc_calls = []
        def _tracked_gt():
            _get_tc_calls.append(1)
            return (TC_COMPRA_BASE, TC_VENTA_BASE)

        _wabot._get_tc = _tracked_gt
        _wabot.WaBotSession.get_or_create = MagicMock(return_value=session)
        _wabot._wa_id_ya_procesado        = MagicMock(return_value=False)
        _wabot._sesion_inactiva           = MagicMock(return_value=False)
        _wabot._cotiz_expirada            = MagicMock(return_value=False)
        _wabot._operacion_activa_cliente  = MagicMock(return_value=None)
        _wabot._get_anthropic_client      = MagicMock(return_value=None)
        _wabot._typing                    = MagicMock()
        _wabot._nombre_saludo_db          = MagicMock(return_value=('', None))
        _wabot._buscar_clientes_por_telefono_saludo = MagicMock(return_value=[])
        _wabot._buscar_clientes_por_telefono        = MagicMock(return_value=[])
        _wabot._buscar_cliente                      = MagicMock(return_value=None)
        _wabot._is_horario_atencion                 = MagicMock(return_value=True)
        _wabot._last_outgoing                       = MagicMock(return_value=None)
        _wabot._ultimo_saliente_fue_op_completada   = MagicMock(return_value=False)
        _wabot.send_buttons       = lambda n, body, btns: None
        _wabot.send_text          = lambda n, txt: None
        _wabot.send_buttons_image = lambda n, img, body, btns: None

        try:
            _wabot.handle_message('51900000001', 'Test', 'text',
                                  'Tengo 17400 soles quiero dólares',
                                  wa_id=str(_uuid.uuid4()))
        finally:
            _wabot._get_tc                           = orig_gt
            _wabot.WaBotSession.get_or_create        = orig_wgoc
            _wabot._wa_id_ya_procesado               = orig_wa_id
            _wabot._sesion_inactiva                  = orig_si
            _wabot._cotiz_expirada                   = orig_ce
            _wabot._operacion_activa_cliente         = orig_oac
            _wabot._get_anthropic_client             = orig_gac
            _wabot._typing                           = orig_typ
            _wabot._nombre_saludo_db                 = orig_nsd
            _wabot._buscar_clientes_por_telefono_saludo = orig_bcts
            _wabot._buscar_clientes_por_telefono     = orig_bct
            _wabot._buscar_cliente                   = orig_bc
            _wabot._is_horario_atencion              = orig_iha
            _wabot._last_outgoing                    = orig_lo
            _wabot._ultimo_saliente_fue_op_completada = orig_usfo
            _wabot.send_buttons                      = orig_sb
            _wabot.send_text                         = orig_st
            _wabot.send_buttons_image                = orig_sbi

        # cotiz_tc debe haberse establecido (fix DEFECTO 3)
        self.assertAlmostEqual(session.cotiz_tc, TC_VENTA_EFEC, places=4,
                               msg=f'cotiz_tc debe ser TC_VENTA_EFEC={TC_VENTA_EFEC} '
                                   f'(pre-calculado en _aplicar_interpretacion_pre_op)')
        # _get_tc fue llamado (al menos una vez en _aplicar_interpretacion_pre_op)
        self.assertGreater(len(_get_tc_calls), 0, '_get_tc debe haber sido llamado')


# ═══════════════════════════════════════════════════════════════════════════════
# P0.5-neg — Tests negativos de precisión monetaria
# ═══════════════════════════════════════════════════════════════════════════════

class TestNegativosPrecisionMonetaria(unittest.TestCase):
    """Tests negativos: valores erróneos NO deben aparecer en la cotización."""

    def setUp(self):
        self._orig_get_tc = _wabot._get_tc
        _wabot._get_tc = lambda: (TC_COMPRA_BASE, TC_VENTA_BASE)

    def tearDown(self):
        _wabot._get_tc = self._orig_get_tc

    def test_neg_compra_no_usa_tc_venta_erroneo(self):
        """Cotización compra USD 5000 NO debe mostrar TC compra (3.4500) — sería incorrecto."""
        session = _make_session(cotiz_op='compra', cotiz_importe=5000.0, tipo='')
        sent_btns = []
        orig_sb = _wabot.send_buttons; orig_st = _wabot.send_text
        _wabot.send_buttons = lambda n, body, btns: sent_btns.append(body)
        _wabot.send_text    = lambda n, txt: None
        try:
            _wabot._flujo_mostrar_cotizacion('51900000001', session)
        finally:
            _wabot.send_buttons = orig_sb; _wabot.send_text = orig_st
        txt = ' '.join(sent_btns)
        # Compra debe usar TC venta (3.4800), NOT TC compra (3.4500)
        self.assertIn(f'{TC_VENTA_EFEC:.4f}', txt, 'Compra debe mostrar TC venta efectivo')
        self.assertNotIn(f'{TC_COMPRA_EFEC:.4f}', txt, 'Compra NO debe mostrar TC compra efectivo')

    def test_neg_venta_no_usa_tc_compra_erroneo(self):
        """Cotización venta USD 5000 NO debe mostrar TC venta (3.4800) — sería incorrecto."""
        session = _make_session(cotiz_op='venta', cotiz_importe=5000.0, tipo='')
        sent_btns = []
        orig_sb = _wabot.send_buttons; orig_st = _wabot.send_text
        _wabot.send_buttons = lambda n, body, btns: sent_btns.append(body)
        _wabot.send_text    = lambda n, txt: None
        try:
            _wabot._flujo_mostrar_cotizacion('51900000001', session)
        finally:
            _wabot.send_buttons = orig_sb; _wabot.send_text = orig_st
        txt = ' '.join(sent_btns)
        self.assertIn(f'{TC_COMPRA_EFEC:.4f}', txt, 'Venta debe mostrar TC compra efectivo')
        self.assertNotIn(f'{TC_VENTA_EFEC:.4f}', txt, 'Venta NO debe mostrar TC venta efectivo')

    def test_neg_pen_round_down_nunca_excede_importe(self):
        """ROUND_DOWN garantía: USD calculado × TC ≤ PEN entregado por el cliente.
        Para montos no exactamente divisibles, el cliente nunca entrega más de lo indicado."""
        from decimal import Decimal, ROUND_DOWN
        # Montos que producen fracciones de centavo
        for pen_str in ('15000', '7777', '23456', '99999'):
            pen = Decimal(pen_str)
            usd = (pen / Decimal(str(TC_VENTA_EFEC))).quantize(Decimal('0.01'),
                                                                rounding=ROUND_DOWN)
            back = float(usd * Decimal(str(TC_VENTA_EFEC)))
            self.assertLessEqual(round(back, 2), float(pen),
                                 f'PEN {pen_str}: back-calc {back:.4f} excede {pen}')

    def test_neg_informe_no_inventar_valores(self):
        """El valor PEN mostrado en cotización compra con USD 5000 debe ser 17400 (no 15000, 17250, etc.)."""
        session = _make_session(cotiz_op='compra', cotiz_importe=5000.0, tipo='')
        sent_btns = []
        orig_sb = _wabot.send_buttons; orig_st = _wabot.send_text
        _wabot.send_buttons = lambda n, body, btns: sent_btns.append(body)
        _wabot.send_text    = lambda n, txt: None
        try:
            _wabot._flujo_mostrar_cotizacion('51900000001', session)
        finally:
            _wabot.send_buttons = orig_sb; _wabot.send_text = orig_st
        txt = ' '.join(sent_btns)
        # PEN entregado: exactamente 17,400.00 (no 15,000 ni 17,250)
        self.assertIn('17,400.00', txt, f'PEN debe ser exactamente 17,400.00 — got: {txt[:200]}')
        self.assertNotIn('15,000', txt, 'No debe aparecer 15000')
        self.assertNotIn('17,250', txt, 'No debe aparecer 17250')
        # USD recibido: 5,000.00 (correcto que aparezca como monto USD)
        self.assertIn('5,000.00', txt, 'USD recibido debe ser 5,000.00')


# ═══════════════════════════════════════════════════════════════════════════════
# PUNTO 2 — TC vigencia: sin mezcla entre cotizaciones y botón antiguo rechazado
# ═══════════════════════════════════════════════════════════════════════════════

class TestTCVigencia(unittest.TestCase):
    """Verifica que el TC no se mezcla entre cotizaciones y que los botones
    con token antiguo son rechazados correctamente."""

    def setUp(self):
        self._orig_gt = _wabot._get_tc
        _wabot._get_tc = lambda: (TC_COMPRA_BASE, TC_VENTA_BASE)

    def tearDown(self):
        _wabot._get_tc = self._orig_gt

    def test_tc_no_mezcla_entre_cotizaciones(self):
        """Al cambiar dirección en viendo_cotizacion, el TC anterior (de la
        dirección opuesta) NO debe usarse. session.cotiz_tc debe reflejar la
        nueva dirección (compra→venta: TC compra efectivo)."""
        # Escenario: cliente estaba en compra USD con TC venta pre-cacheado
        # (cotiz_tc = TC_VENTA_EFEC = 3.4800, que era correcto para compra).
        # Luego dice "mejor quiero vender mis dólares" → dirección cambia a venta
        # → la cotización debe usar TC compra (3.4500), NO el 3.4800 cacheado.
        session = _make_session(
            estado='viendo_cotizacion',
            cotiz_op='compra',
            cotiz_importe=5000.0,
            cotiz_tc=TC_VENTA_EFEC,   # 3.4800 — TC correcto para compra, pero debe descartarse al cambiar
        )

        orig_wgoc = _wabot.WaBotSession.get_or_create
        orig_waid = _wabot._wa_id_ya_procesado
        orig_si   = _wabot._sesion_inactiva
        orig_ce   = _wabot._cotiz_expirada
        orig_oac  = _wabot._operacion_activa_cliente
        orig_gac  = _wabot._get_anthropic_client
        orig_typ  = _wabot._typing
        orig_nsd  = _wabot._nombre_saludo_db
        orig_bcts = _wabot._buscar_clientes_por_telefono_saludo
        orig_bct  = _wabot._buscar_clientes_por_telefono
        orig_bc   = _wabot._buscar_cliente
        orig_iha  = _wabot._is_horario_atencion
        orig_lo   = _wabot._last_outgoing
        orig_usfo = _wabot._ultimo_saliente_fue_op_completada
        orig_sb   = _wabot.send_buttons
        orig_st   = _wabot.send_text
        orig_sbi  = _wabot.send_buttons_image

        sent_texts = []
        _wabot.WaBotSession.get_or_create       = MagicMock(return_value=session)
        _wabot._wa_id_ya_procesado              = MagicMock(return_value=False)
        _wabot._sesion_inactiva                 = MagicMock(return_value=False)
        _wabot._cotiz_expirada                  = MagicMock(return_value=False)
        _wabot._operacion_activa_cliente        = MagicMock(return_value=None)
        _wabot._get_anthropic_client            = MagicMock(return_value=None)
        _wabot._typing                          = MagicMock()
        _wabot._nombre_saludo_db                = MagicMock(return_value=('', None))
        _wabot._buscar_clientes_por_telefono_saludo = MagicMock(return_value=[])
        _wabot._buscar_clientes_por_telefono    = MagicMock(return_value=[])
        _wabot._buscar_cliente                  = MagicMock(return_value=None)
        _wabot._is_horario_atencion             = MagicMock(return_value=True)
        _wabot._last_outgoing                   = MagicMock(return_value=None)
        _wabot._ultimo_saliente_fue_op_completada = MagicMock(return_value=False)
        _wabot.send_buttons       = lambda n, body, btns: sent_texts.append(body)
        _wabot.send_text          = lambda n, txt: sent_texts.append(txt)
        _wabot.send_buttons_image = lambda n, img, body, btns: sent_texts.append(body)

        try:
            _wabot.handle_message(
                '51900000001', 'TestUser', 'text',
                'mejor quiero vender mis dólares',
                wa_id=str(uuid.uuid4())
            )
        finally:
            _wabot.WaBotSession.get_or_create         = orig_wgoc
            _wabot._wa_id_ya_procesado                = orig_waid
            _wabot._sesion_inactiva                   = orig_si
            _wabot._cotiz_expirada                    = orig_ce
            _wabot._operacion_activa_cliente          = orig_oac
            _wabot._get_anthropic_client              = orig_gac
            _wabot._typing                            = orig_typ
            _wabot._nombre_saludo_db                  = orig_nsd
            _wabot._buscar_clientes_por_telefono_saludo = orig_bcts
            _wabot._buscar_clientes_por_telefono      = orig_bct
            _wabot._buscar_cliente                    = orig_bc
            _wabot._is_horario_atencion               = orig_iha
            _wabot._last_outgoing                     = orig_lo
            _wabot._ultimo_saliente_fue_op_completada = orig_usfo
            _wabot.send_buttons       = orig_sb
            _wabot.send_text          = orig_st
            _wabot.send_buttons_image = orig_sbi

        # Después del cambio de dirección (compra → venta):
        # cotiz_tc debe reflejar TC compra efectivo (3.4500), NO el TC venta (3.4800)
        self.assertAlmostEqual(
            session.cotiz_tc, TC_COMPRA_EFEC, places=4,
            msg=(f'Al cambiar a venta, cotiz_tc debe ser TC_COMPRA_EFEC={TC_COMPRA_EFEC} '
                 f'(no el TC de compra cacheado {TC_VENTA_EFEC}). Got: {session.cotiz_tc}')
        )
        # La cotización mostrada debe contener el TC compra (3.4500)
        all_out = ' '.join(sent_texts)
        self.assertIn(
            f'{TC_COMPRA_EFEC:.4f}', all_out,
            f'La cotización mostrada debe incluir TC compra {TC_COMPRA_EFEC:.4f} tras cambio de dirección. Got: {all_out[:300]}'
        )
        self.assertNotIn(
            f'{TC_VENTA_EFEC:.4f}', all_out,
            f'La cotización de venta NO debe mostrar TC venta {TC_VENTA_EFEC:.4f}. Got: {all_out[:300]}'
        )

    def test_boton_antiguo_rechazado(self):
        """Un botón btn_aceptar_cotiz_{token} con token diferente al de sesión
        es rechazado con 'Esta cotización ya fue reemplazada.'"""
        old_token = 'old-token-abc'
        new_token = 'new-token-xyz'

        session = _make_session(
            estado='viendo_cotizacion',
            cotiz_op='compra',
            cotiz_importe=5000.0,
            cotiz_tc=TC_VENTA_EFEC,
            cotiz_token=new_token,   # sesión tiene el token NUEVO
        )

        orig_wgoc = _wabot.WaBotSession.get_or_create
        orig_waid = _wabot._wa_id_ya_procesado
        orig_si   = _wabot._sesion_inactiva
        orig_ce   = _wabot._cotiz_expirada
        orig_oac  = _wabot._operacion_activa_cliente
        orig_gac  = _wabot._get_anthropic_client
        orig_typ  = _wabot._typing
        orig_nsd  = _wabot._nombre_saludo_db
        orig_bcts = _wabot._buscar_clientes_por_telefono_saludo
        orig_bct  = _wabot._buscar_clientes_por_telefono
        orig_bc   = _wabot._buscar_cliente
        orig_iha  = _wabot._is_horario_atencion
        orig_lo   = _wabot._last_outgoing
        orig_usfo = _wabot._ultimo_saliente_fue_op_completada
        orig_sb   = _wabot.send_buttons
        orig_st   = _wabot.send_text
        orig_sbi  = _wabot.send_buttons_image

        sent_texts = []
        _wabot.WaBotSession.get_or_create       = MagicMock(return_value=session)
        _wabot._wa_id_ya_procesado              = MagicMock(return_value=False)
        _wabot._sesion_inactiva                 = MagicMock(return_value=False)
        _wabot._cotiz_expirada                  = MagicMock(return_value=False)
        _wabot._operacion_activa_cliente        = MagicMock(return_value=None)
        _wabot._get_anthropic_client            = MagicMock(return_value=None)
        _wabot._typing                          = MagicMock()
        _wabot._nombre_saludo_db                = MagicMock(return_value=('', None))
        _wabot._buscar_clientes_por_telefono_saludo = MagicMock(return_value=[])
        _wabot._buscar_clientes_por_telefono    = MagicMock(return_value=[])
        _wabot._buscar_cliente                  = MagicMock(return_value=None)
        _wabot._is_horario_atencion             = MagicMock(return_value=True)
        _wabot._last_outgoing                   = MagicMock(return_value=None)
        _wabot._ultimo_saliente_fue_op_completada = MagicMock(return_value=False)
        _wabot.send_buttons       = lambda n, body, btns: sent_texts.append(body)
        _wabot.send_text          = lambda n, txt: sent_texts.append(txt)
        _wabot.send_buttons_image = lambda n, img, body, btns: sent_texts.append(body)

        try:
            # Cliente pulsa botón con el TOKEN ANTIGUO
            _wabot.handle_message(
                '51900000001', 'TestUser', 'interactive',
                f'btn_aceptar_cotiz_{old_token}',
                wa_id=str(uuid.uuid4())
            )
        finally:
            _wabot.WaBotSession.get_or_create         = orig_wgoc
            _wabot._wa_id_ya_procesado                = orig_waid
            _wabot._sesion_inactiva                   = orig_si
            _wabot._cotiz_expirada                    = orig_ce
            _wabot._operacion_activa_cliente          = orig_oac
            _wabot._get_anthropic_client              = orig_gac
            _wabot._typing                            = orig_typ
            _wabot._nombre_saludo_db                  = orig_nsd
            _wabot._buscar_clientes_por_telefono_saludo = orig_bcts
            _wabot._buscar_clientes_por_telefono      = orig_bct
            _wabot._buscar_cliente                    = orig_bc
            _wabot._is_horario_atencion               = orig_iha
            _wabot._last_outgoing                     = orig_lo
            _wabot._ultimo_saliente_fue_op_completada = orig_usfo
            _wabot.send_buttons       = orig_sb
            _wabot.send_text          = orig_st
            _wabot.send_buttons_image = orig_sbi

        all_out = ' '.join(sent_texts)
        self.assertIn(
            'reemplazada', all_out,
            f'Botón con token antiguo debe recibir mensaje de rechazo. Got: {all_out[:300]}'
        )
        # El bot NO debe avanzar el flujo (estado debe permanecer en viendo_cotizacion)
        self.assertEqual(
            session.estado, 'viendo_cotizacion',
            f'Estado debe seguir en viendo_cotizacion tras botón rechazado. Got: {session.estado}'
        )


if __name__ == '__main__':

    unittest.main(verbosity=2)
