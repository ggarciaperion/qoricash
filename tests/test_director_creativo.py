#!/usr/bin/env python3
"""
tests/test_director_creativo.py
Pruebas del Director Creativo — separación de system prompt y prompt conversacional.

NO requieren conexión a la API de Anthropic ni base de datos.
Validan que el system prompt se pasa en el parámetro `system=` de la API
y que el prompt conversacional no duplica las instrucciones de marca.

Ejecutar:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash-estudio-agentes
    python3 -m pytest tests/test_director_creativo.py -v
"""
import sys
import os
import types
import importlib.util
import unittest
from unittest.mock import MagicMock, patch, call

# ── Stubs ─────────────────────────────────────────────────────────────────────

def _build_stubs():
    stubs = [
        'app', 'app.extensions',
        'app.models', 'app.models.content_pipeline', 'app.models.content_proposal',
        'app.models.market', 'app.models.creative_project',
        'app.services', 'app.services.ai', 'app.services.ai.client',
        'app.services.content', 'app.services.content.canvas_node_executor',
        'app.utils', 'app.utils.formatters',
        'flask', 'sqlalchemy',
    ]
    for name in stubs:
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)

    # db stub
    sys.modules['app.extensions'].db = MagicMock()

    # BrandConfig stub
    brand = MagicMock()
    brand.tone_guide    = 'Natural, profesional, español peruano.'
    brand.benefits_list = ['Tipo de cambio competitivo']
    brand.claims_list   = ['Mejor tasa garantizada']
    sys.modules['app.models.content_pipeline'].BrandConfig = MagicMock(
        get_current=MagicMock(return_value=brand)
    )

    # canvas_node_executor._get_brand_context stub
    sys.modules['app.services.content.canvas_node_executor']._get_brand_context = (
        MagicMock(return_value='MARCA: QoriCash — Casa de cambio digital peruana.')
    )

    # ContentProposal.query stub
    cpm = MagicMock()
    cpm.query.filter.return_value.order_by.return_value.limit.return_value.all.return_value = []
    sys.modules['app.models.content_proposal'].ContentProposal = cpm

    # MarketSnapshot stub — sin datos (disponible=False)
    msm = MagicMock()
    msm.query.order_by.return_value.first.return_value = None
    sys.modules['app.models.market'].MarketSnapshot = msm
    sys.modules['app.models.market'].DailyAnalysis  = MagicMock()
    sys.modules['app.models.market'].MarketNews     = MagicMock()

    # ai.client stub — capturará los argumentos reales de ask_with_usage
    ai = sys.modules['app.services.ai.client']
    ai.SONNET         = 'claude-sonnet-4-6'
    ai.ask_with_usage = MagicMock(return_value=('Respuesta de prueba del Director.', 100, 50))


_build_stubs()

# ── Cargar creative_assistant directamente por ruta ───────────────────────────

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ASSISTANT_PATH = os.path.join(
    _PROJECT_ROOT, 'app', 'services', 'content', 'creative_assistant.py'
)

_spec   = importlib.util.spec_from_file_location('creative_assistant', _ASSISTANT_PATH)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

chat_director_creativo    = _module.chat_director_creativo
_build_system_prompt      = _module._build_system_prompt
_contexto_mercado_para_prompt = _module._contexto_mercado_para_prompt

# Referencia al mock de ask_with_usage para inspección
_ask_mock = sys.modules['app.services.ai.client'].ask_with_usage


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestDirectorSystemPromptSeparation(unittest.TestCase):
    """
    TC-D1, TC-D2: El system prompt debe viajar en el parámetro `system=`
    de ask_with_usage, no embebido en el prompt conversacional.
    """

    def setUp(self):
        _ask_mock.reset_mock()
        _ask_mock.return_value = ('Respuesta de prueba.', 100, 50)

    def test_tc_d1_ask_with_usage_recibe_system_no_vacio(self):
        """
        TC-D1: chat_director_creativo debe llamar a ask_with_usage con
        system= no vacío (contiene las instrucciones del Director).
        """
        result = chat_director_creativo(mensaje='¿Cuál es el tipo de cambio hoy?')

        self.assertTrue(result['ok'], f"chat_director_creativo falló: {result.get('error')}")
        self.assertTrue(_ask_mock.called, 'ask_with_usage no fue llamado')

        _, kwargs = _ask_mock.call_args
        system_arg = kwargs.get('system', _ask_mock.call_args[0][1] if len(_ask_mock.call_args[0]) > 1 else '')

        # Aceptar tanto kwargs como args posicionales
        call_args = _ask_mock.call_args
        if call_args.kwargs.get('system') is not None:
            system_arg = call_args.kwargs['system']
        elif len(call_args.args) > 1:
            system_arg = call_args.args[1]
        else:
            system_arg = ''

        self.assertNotEqual(system_arg, '',
                            'El parámetro system= no puede estar vacío')
        self.assertGreater(len(system_arg), 100,
                           'El system prompt debe tener contenido sustantivo')

    def test_tc_d2_system_prompt_contiene_instrucciones_de_marca(self):
        """
        TC-D2: El system prompt debe contener las instrucciones de marca
        (restricciones, pilares, etc.), no solo el mensaje del usuario.
        """
        chat_director_creativo(mensaje='Propón una idea para Instagram.')

        call_args = _ask_mock.call_args
        system_arg = call_args.kwargs.get('system', '')
        if not system_arg and len(call_args.args) > 1:
            system_arg = call_args.args[1]

        # Las instrucciones de marca y comportamiento deben estar en system=
        self.assertIn('QoriCash', system_arg,
                      'El system prompt debe mencionar QoriCash')
        self.assertIn('Director Creativo', system_arg,
                      'El system prompt debe identificar el rol')

    def test_tc_d2b_prompt_conversacional_no_duplica_instrucciones_de_marca(self):
        """
        TC-D2b: El prompt conversacional (primer argumento posicional o `prompt=`)
        debe contener solo la conversación, no las instrucciones del sistema.
        """
        chat_director_creativo(mensaje='¿Cuándo debo publicar en LinkedIn?')

        call_args = _ask_mock.call_args
        # El prompt conversacional es el primer arg o kwarg `prompt`
        prompt_arg = call_args.kwargs.get('prompt', '')
        if not prompt_arg and call_args.args:
            prompt_arg = call_args.args[0]

        # El prompt conversacional debe contener el mensaje del usuario
        self.assertIn('LinkedIn', prompt_arg,
                      'El prompt conversacional debe contener el mensaje del usuario')

        # El prompt conversacional NO debe duplicar las instrucciones del sistema
        self.assertNotIn('PILARES EDITORIALES DE QORICASH', prompt_arg,
                         'Las instrucciones de pilares no deben duplicarse en el prompt')
        self.assertNotIn('CAPACIDADES ESPECIALES', prompt_arg,
                         'Las capacidades especiales no deben duplicarse en el prompt')

    def test_historial_previo_incluido_en_prompt_conversacional(self):
        """
        El historial de conversación debe incluirse en el prompt,
        no en el system prompt.
        """
        historial = [
            {'role': 'user',      'content': 'Primera pregunta'},
            {'role': 'assistant', 'content': 'Primera respuesta'},
        ]
        chat_director_creativo(
            mensaje='Segunda pregunta',
            historial=historial,
        )

        call_args = _ask_mock.call_args
        prompt_arg = call_args.kwargs.get('prompt', '')
        if not prompt_arg and call_args.args:
            prompt_arg = call_args.args[0]

        self.assertIn('Primera pregunta', prompt_arg,
                      'El historial previo debe estar en el prompt conversacional')
        self.assertIn('Segunda pregunta', prompt_arg,
                      'El nuevo mensaje debe estar en el prompt conversacional')


class TestDirectorContextoMercadoEstale(unittest.TestCase):
    """
    TC-D3: Cuando los datos de mercado están desactualizados,
    el system prompt debe incluir la advertencia correspondiente.
    """

    def test_tc_d3_datos_no_disponibles_genera_advertencia(self):
        """
        TC-D3: Si MarketSnapshot no tiene datos, el system prompt debe
        indicar que no se deben inventar cifras.
        """
        mkt_sin_datos = {'disponible': False, 'motivo': 'Sin datos en DB'}
        texto = _contexto_mercado_para_prompt(mkt_sin_datos)

        self.assertIn('no inventes cifras', texto.lower().replace('no inventes', 'no inventes'),
                      'Debe advertir sobre no inventar cifras')

    def test_datos_desactualizados_incluye_advertencia_de_vigencia(self):
        """
        Datos con vigente=False deben incluir advertencia explícita en el texto.
        """
        mkt_stale = {
            'disponible': True,
            'vigente':    False,
            'age_min':    90,
            'usdpen':     3.72,
            'usdpen_chg': 0.05,
            'captured_at_str': '06:30',
        }
        texto = _contexto_mercado_para_prompt(mkt_stale)

        self.assertIn('desactualizado', texto.lower(),
                      'Debe indicar que los datos están desactualizados')

    def test_datos_vigentes_no_incluyen_advertencia_de_stale(self):
        """
        Datos con vigente=True no deben incluir la advertencia de stale.
        """
        mkt_ok = {
            'disponible': True,
            'vigente':    True,
            'age_min':    10,
            'usdpen':     3.72,
            'usdpen_chg': 0.05,
            'captured_at_str': '14:00',
        }
        texto = _contexto_mercado_para_prompt(mkt_ok)

        self.assertNotIn('desactualizado', texto.lower(),
                         'Datos vigentes no deben mostrar advertencia de stale')


class TestDirectorRespuestaContrato(unittest.TestCase):
    """Verifica que el contrato de respuesta de chat_director_creativo no cambió."""

    def setUp(self):
        _ask_mock.reset_mock()
        _ask_mock.return_value = ('Texto normal sin canvas.', 50, 30)

    def test_respuesta_incluye_campos_requeridos(self):
        """El dict de respuesta debe tener ok, respuesta, tipo, payload, tokens."""
        result = chat_director_creativo(mensaje='Hola')

        for campo in ('ok', 'respuesta', 'tipo', 'payload', 'tokens'):
            self.assertIn(campo, result, f'Campo {campo} faltante en respuesta')

    def test_tipo_es_texto_sin_marcadores_canvas(self):
        """Sin marcadores CANVAS_ESTRUCTURA, tipo debe ser 'texto'."""
        result = chat_director_creativo(mensaje='¿Qué es el spread?')
        self.assertEqual(result['tipo'], 'texto')
        self.assertIsNone(result['payload'])

    def test_tipo_canvas_estructura_cuando_hay_marcadores(self):
        """Con marcadores válidos, tipo debe ser 'canvas_estructura' y payload no-null."""
        json_canvas = '{"descripcion":"Test","nodos":[{"tipo":"idea","titulo":"X","x":100,"y":200}],"conexiones":[]}'
        _ask_mock.return_value = (
            f'Aquí la estructura:\n---CANVAS_ESTRUCTURA---\n{json_canvas}\n---FIN_CANVAS---',
            50, 80
        )
        result = chat_director_creativo(mensaje='Crea una estructura de canvas')

        self.assertEqual(result['tipo'], 'canvas_estructura',
                         'Tipo debe ser canvas_estructura cuando hay marcadores')
        self.assertIsNotNone(result['payload'],
                             'Payload debe contener los nodos propuestos')
        self.assertIn('nodos', result['payload'])

    def test_tokens_reportados_correctamente(self):
        """Los tokens deben ser la suma de input + output."""
        _ask_mock.return_value = ('Respuesta', 120, 80)
        result = chat_director_creativo(mensaje='Test')
        self.assertEqual(result['tokens'], 200)


if __name__ == '__main__':
    unittest.main(verbosity=2)
