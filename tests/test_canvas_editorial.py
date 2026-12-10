#!/usr/bin/env python3
"""
tests/test_canvas_editorial.py
Pruebas de calidad editorial — nodos `revision` y `variante` del canvas.

NO requieren conexión a la API de Anthropic ni base de datos.
Validan que los prompts incluyen las instrucciones correctas y que el
parseo de respuestas JSON respeta las reglas de aprobación.

Ejecutar:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash-estudio-agentes
    python3 -m pytest tests/test_canvas_editorial.py -v
"""
import sys
import os
import types
import importlib.util
import unittest
from unittest.mock import MagicMock

# ── Stubs de las dependencias de Flask/DB (inyectados ANTES del import) ───────

def _build_stubs():
    """
    Registra módulos stub en sys.modules.
    Solo afecta a los módulos que canvas_node_executor importa DENTRO de
    funciones (lazy imports). El módulo en sí se carga por ruta de archivo.
    """
    stubs = [
        'app', 'app.extensions',
        'app.models', 'app.models.creative_project',
        'app.models.content_pipeline', 'app.models.content_proposal',
        'app.models.market',
        'app.services', 'app.services.ai', 'app.services.ai.client',
        'app.services.content',
        'app.services.content.creative_assistant',
        'app.services.content.art_direction_service',
        'app.utils', 'app.utils.formatters',
        'flask', 'sqlalchemy', 'eventlet', 'eventlet.tpool',
    ]
    for name in stubs:
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)

    # db stub
    sys.modules['app.extensions'].db = MagicMock()

    # flask stub
    sys.modules['flask'].current_app = MagicMock()

    # BrandConfig — devuelve marca mínima
    brand = MagicMock()
    brand.tone_guide   = 'Natural, profesional, español peruano.'
    brand.benefits_list = ['Tipo de cambio competitivo', 'Proceso por WhatsApp']
    brand.claims_list   = ['Mejor tasa del mercado garantizada']
    sys.modules['app.models.content_pipeline'].BrandConfig = MagicMock(
        get_current=MagicMock(return_value=brand)
    )

    # creative_assistant stub
    sys.modules['app.services.content.creative_assistant'].obtener_contexto_mercado = (
        MagicMock(return_value={})
    )

    # ai.client stub — ask_with_usage no se invoca en estos tests
    ai = sys.modules['app.services.ai.client']
    ai.SONNET              = 'claude-sonnet-4-6'
    ai.ask_with_usage      = MagicMock(return_value=('{}', 0, 0))
    ai.AnthropicCreditsError = Exception
    ai.AnthropicOverloadError = Exception


_build_stubs()

# ── Cargar canvas_node_executor directamente por ruta (sin pasar por paquete) ─

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_EXECUTOR_PATH = os.path.join(
    _PROJECT_ROOT, 'app', 'services', 'content', 'canvas_node_executor.py'
)

_spec   = importlib.util.spec_from_file_location('canvas_node_executor', _EXECUTOR_PATH)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

_build_prompt_para_nodo  = _module._build_prompt_para_nodo
_enforce_revision_rules  = _module._enforce_revision_rules


# ── Helpers ───────────────────────────────────────────────────────────────────

def _build_revision_prompt(contenido: str, instruccion: str = '') -> str:
    """Construye el prompt del nodo revision con el contenido dado."""
    return _build_prompt_para_nodo(
        node_type='revision',
        node_data={'contenido': contenido},
        input_context={},
        instruccion_adicional=instruccion,
        brand_context='[MARCA: QoriCash]',
        market_context='',
    )


def _build_variante_prompt(contenido: str, tipo: str = 'tono alternativo',
                            instruccion: str = '') -> str:
    """Construye el prompt del nodo variante con el contenido dado."""
    return _build_prompt_para_nodo(
        node_type='variante',
        node_data={'original': contenido, 'tipo_variante': tipo},
        input_context={},
        instruccion_adicional=instruccion,
        brand_context='[MARCA: QoriCash]',
        market_context='',
    )


def _simulate_revision_response(criterios: dict, aprobado: bool,
                                  bloqueo=None) -> dict:
    """
    Simula una respuesta JSON del modelo para el nodo revision.
    criterios: {'VERACIDAD': 'SI', 'AFIRMACIONES FINANCIERAS': 'NO', ...}
    """
    return {
        'aprobado': aprobado,
        'criterios': [
            {'nombre': k, 'resultado': v, 'observacion': f'Observación de {k}'}
            for k, v in criterios.items()
        ],
        'resumen': 'Resumen de prueba',
        'sugerencias': [],
        'bloqueo': bloqueo,
    }


# ── Clase de tests ─────────────────────────────────────────────────────────────

class TestRevisionPromptInstructions(unittest.TestCase):
    """
    TC-R1, TC-R2: Verifica que el prompt del nodo revision incluye
    las instrucciones editoriales correctas.
    """

    def test_tc_r1_prompt_exige_bloqueo_no_null_cuando_veracidad_falla(self):
        """
        TC-R1: El prompt debe indicar explícitamente que cuando VERACIDAD es NO,
        aprobado DEBE ser false y bloqueo NO puede ser null.
        """
        prompt = _build_revision_prompt(
            contenido='El tipo de cambio sube 20% este mes según datos exclusivos.'
        )
        self.assertIn('REGLA DE APROBACIÓN', prompt,
                      'Falta sección REGLA DE APROBACIÓN en el prompt de revisión')
        self.assertIn('VERACIDAD es NO', prompt,
                      'Falta instrucción específica para VERACIDAD=NO')
        self.assertIn('bloqueo NUNCA puede ser null', prompt,
                      'Falta advertencia de que bloqueo no puede ser null cuando aprobado=false')

    def test_tc_r2_prompt_exige_bloqueo_no_null_cuando_afirmaciones_financieras_falla(self):
        """
        TC-R2: El prompt debe exigir bloqueo no-null cuando AFIRMACIONES FINANCIERAS es NO.
        """
        prompt = _build_revision_prompt(
            contenido='Garantizamos el mejor tipo de cambio del mercado.'
        )
        self.assertIn('AFIRMACIONES FINANCIERAS es NO', prompt,
                      'Falta instrucción para AFIRMACIONES FINANCIERAS=NO')
        self.assertIn('aprobado DEBE ser false', prompt,
                      'Falta instrucción de que aprobado debe ser false')

    def test_tc_r2b_criterio_8_menciona_garantias_y_cifras_sin_fuente(self):
        """
        TC-R2b: El criterio 8 debe mencionar garantías de tipo de cambio y cifras sin fuente.
        """
        prompt = _build_revision_prompt(contenido='Texto de prueba')
        self.assertIn('garantías de tipo de cambio', prompt,
                      'Criterio 8 debe mencionar garantías de TC')
        self.assertIn('cifras sin fuente', prompt,
                      'Criterio 8 debe mencionar cifras sin fuente')

    def test_prompt_revision_contiene_los_10_criterios(self):
        """El prompt debe mantener los 10 criterios de evaluación."""
        prompt = _build_revision_prompt(contenido='Texto de prueba')
        for criterio in [
            'VERACIDAD', 'VIGENCIA', 'COHERENCIA DE MARCA', 'CLARIDAD',
            'ORIGINALIDAD', 'CALIDAD EDITORIAL', 'ADAPTACIÓN A RED',
            'AFIRMACIONES FINANCIERAS', 'UTILIDAD PRÁCTICA', 'ALINEACIÓN CON QORICASH',
        ]:
            self.assertIn(criterio, prompt, f'Falta criterio {criterio} en el prompt')


class TestRevisionResponseParsing(unittest.TestCase):
    """
    TC-R3: Verifica que el sistema interpreta correctamente una respuesta
    de aprobación fallida (bloqueo no-null, aprobado=false).
    Estos tests validan el contrato de respuesta sin llamar a la API.
    """

    def test_tc_r3_respuesta_con_veracidad_no_debe_tener_aprobado_false(self):
        """
        TC-R3: Una respuesta correctamente formada con VERACIDAD=NO
        debe tener aprobado=false y bloqueo no-null.
        Verifica que el contrato del JSON es coherente.
        """
        respuesta = _simulate_revision_response(
            criterios={
                'VERACIDAD': 'NO',
                'VIGENCIA': 'SI',
                'COHERENCIA DE MARCA': 'SI',
                'AFIRMACIONES FINANCIERAS': 'SI',
            },
            aprobado=False,
            bloqueo='El texto afirma "subida del 20% este mes" sin citar fuente verificable.',
        )
        self.assertFalse(respuesta['aprobado'],
                         'aprobado debe ser False cuando VERACIDAD=NO')
        self.assertIsNotNone(respuesta['bloqueo'],
                             'bloqueo no puede ser null cuando aprobado=False')
        self.assertGreater(len(respuesta['bloqueo']), 0,
                           'bloqueo debe describir el problema específico')

    def test_respuesta_con_todos_si_puede_tener_aprobado_true_y_bloqueo_null(self):
        """
        Una respuesta con todos los criterios en SI puede aprobar
        con bloqueo=null.
        """
        respuesta = _simulate_revision_response(
            criterios={
                'VERACIDAD': 'SI',
                'VIGENCIA': 'SI',
                'COHERENCIA DE MARCA': 'SI',
                'AFIRMACIONES FINANCIERAS': 'SI',
            },
            aprobado=True,
            bloqueo=None,
        )
        self.assertTrue(respuesta['aprobado'])
        self.assertIsNone(respuesta['bloqueo'])

    def test_contrato_respuesta_revision_incluye_campos_requeridos(self):
        """
        El contrato de respuesta del nodo revision debe incluir:
        aprobado, criterios, resumen, sugerencias, bloqueo.
        """
        respuesta = _simulate_revision_response(
            criterios={'VERACIDAD': 'SI'},
            aprobado=True,
        )
        for campo in ('aprobado', 'criterios', 'resumen', 'sugerencias', 'bloqueo'):
            self.assertIn(campo, respuesta,
                          f'Campo {campo} faltante en contrato de respuesta revision')


class TestVariantePromptInstructions(unittest.TestCase):
    """
    TC-V1, TC-V2: Verifica que el prompt del nodo variante incluye
    instrucciones de preservación de hechos, cifras y alcance.
    """

    def test_tc_v1_prompt_preserva_cifras_y_tipos_de_cambio(self):
        """
        TC-V1: El prompt debe instruir a preservar cifras, porcentajes y
        tipos de cambio del contenido original.
        """
        contenido_original = (
            'El tipo de cambio USD/PEN cerró hoy en S/3.72. '
            'Los exportadores peruanos pueden verse beneficiados.'
        )
        prompt = _build_variante_prompt(
            contenido=contenido_original,
            tipo='tono más directo',
        )
        self.assertIn('REGLAS DE PRESERVACIÓN', prompt,
                      'Falta sección REGLAS DE PRESERVACIÓN en el prompt de variante')
        self.assertIn('cifras', prompt,
                      'Falta instrucción de preservar cifras')
        self.assertIn('tipos de cambio', prompt,
                      'Falta instrucción de preservar tipos de cambio')
        self.assertIn('exactamente como aparecen', prompt,
                      'Falta instrucción de preservar valores exactos')

    def test_tc_v2_prompt_preserva_audiencia_y_alcance(self):
        """
        TC-V2: El prompt debe instruir a preservar la audiencia objetivo
        y el alcance del mensaje original.
        """
        contenido_original = (
            'Para empresas importadoras: conozca nuestras tasas preferenciales. '
            'Contáctenos por WhatsApp.'
        )
        prompt = _build_variante_prompt(
            contenido=contenido_original,
            tipo='tono más educativo',
        )
        self.assertIn('audiencia objetivo', prompt,
                      'Falta instrucción de preservar audiencia objetivo')
        self.assertIn('alcance del mensaje', prompt,
                      'Falta instrucción de preservar alcance del mensaje')

    def test_tc_v2b_prompt_prohíbe_agregar_datos_no_presentes(self):
        """
        TC-V2b: El prompt debe prohibir añadir datos o afirmaciones
        que no estén en el original.
        """
        prompt = _build_variante_prompt(contenido='Texto de prueba')
        self.assertIn('NO añadas datos', prompt,
                      'Falta prohibición de añadir datos nuevos')

    def test_prompt_variante_enumera_que_si_puede_cambiar(self):
        """
        El prompt debe indicar explícitamente qué elementos SÍ pueden
        cambiar en la variante (tono, estructura, longitud).
        """
        prompt = _build_variante_prompt(contenido='Texto de prueba')
        self.assertIn('LO QUE SÍ PUEDES CAMBIAR', prompt,
                      'Falta sección LO QUE SÍ PUEDES CAMBIAR')
        self.assertIn('Tono', prompt)
        self.assertIn('Estructura', prompt)

    def test_prompt_variante_incluye_contenido_original(self):
        """
        El contenido original debe aparecer en el prompt para que el
        modelo pueda preservarlo.
        """
        contenido = 'TC: S/3.75 · Clientes empresas · WhatsApp disponible 24h.'
        prompt = _build_variante_prompt(contenido=contenido)
        self.assertIn(contenido, prompt,
                      'El contenido original debe estar incluido en el prompt')


class TestPromptContractStability(unittest.TestCase):
    """
    Verifica que los cambios no rompieron el contrato de respuesta
    de los otros nodos (carrusel, storyboard, guion_audiovisual).
    """

    def test_carrusel_prompt_sigue_pidiendo_json_con_slides(self):
        """El nodo carrusel debe seguir solicitando JSON con campo 'slides'."""
        prompt = _build_prompt_para_nodo(
            node_type='carrusel',
            node_data={'titulo': 'Educación financiera', 'num_slides': 5},
            input_context={},
            instruccion_adicional='',
            brand_context='[MARCA]',
            market_context='',
        )
        self.assertIn('slides', prompt)
        self.assertIn('JSON', prompt)

    def test_revision_no_modifica_los_demas_nodos(self):
        """
        La modificación del nodo revision no debe afectar el prompt
        del nodo texto_publicacion.
        """
        prompt = _build_prompt_para_nodo(
            node_type='texto_publicacion',
            node_data={'red_social': 'instagram'},
            input_context={},
            instruccion_adicional='',
            brand_context='[MARCA]',
            market_context='',
        )
        self.assertNotIn('REGLA DE APROBACIÓN', prompt,
                         'REGLA DE APROBACIÓN no debe aparecer en texto_publicacion')
        self.assertNotIn('REGLAS DE PRESERVACIÓN', prompt,
                         'REGLAS DE PRESERVACIÓN no debe aparecer en texto_publicacion')


class TestEnforceRevisionRules(unittest.TestCase):
    """
    TC-E1 a TC-E5: Validación en CÓDIGO de _enforce_revision_rules.
    Simulan respuestas contradictorias e incompletas del modelo para
    verificar que el servicio corrige el resultado sin depender del prompt.

    TODAS las respuestas son simuladas (sin proveedor real).
    """

    # ── Respuestas contradictorias ─────────────────────────────────────────────

    def test_tc_e1_veracidad_no_con_aprobado_true_se_corrige(self):
        """
        TC-E1 (contradictorio): Modelo devuelve VERACIDAD=NO pero aprobado=true.
        _enforce_revision_rules debe forzar aprobado=False y rellenar bloqueo.
        """
        respuesta_modelo = {
            'aprobado': True,            # contradictorio
            'criterios': [
                {'nombre': 'VERACIDAD', 'resultado': 'NO',
                 'observacion': 'Cifra de 20% sin fuente citada'},
                {'nombre': 'VIGENCIA',  'resultado': 'SI', 'observacion': 'OK'},
            ],
            'resumen': 'Texto en general correcto',
            'sugerencias': [],
            'bloqueo': None,             # contradictorio
        }

        resultado = _enforce_revision_rules(respuesta_modelo)

        self.assertFalse(resultado['aprobado'],
                         'aprobado debe ser False cuando VERACIDAD=NO')
        self.assertIsNotNone(resultado['bloqueo'],
                             'bloqueo no puede ser null cuando aprobado=False')
        self.assertIn('VERACIDAD', resultado['bloqueo'],
                      'bloqueo debe mencionar el criterio fallido')

    def test_tc_e2_afirmaciones_financieras_no_con_aprobado_true_se_corrige(self):
        """
        TC-E2 (contradictorio): AFIRMACIONES FINANCIERAS=NO con aprobado=true.
        """
        respuesta_modelo = {
            'aprobado': True,
            'criterios': [
                {'nombre': 'VERACIDAD',               'resultado': 'SI', 'observacion': 'OK'},
                {'nombre': 'AFIRMACIONES FINANCIERAS', 'resultado': 'NO',
                 'observacion': 'Garantiza tipo de cambio sin respaldo'},
            ],
            'resumen': 'Revisión completada',
            'sugerencias': ['Eliminar la promesa de TC'],
            'bloqueo': None,
        }

        resultado = _enforce_revision_rules(respuesta_modelo)

        self.assertFalse(resultado['aprobado'])
        self.assertIsNotNone(resultado['bloqueo'])
        self.assertIn('AFIRMACIONES FINANCIERAS', resultado['bloqueo'])

    def test_tc_e3_coherencia_de_marca_no_con_aprobado_true_se_corrige(self):
        """
        TC-E3 (contradictorio): COHERENCIA DE MARCA=NO con aprobado=true.
        """
        respuesta_modelo = {
            'aprobado': True,
            'criterios': [
                {'nombre': 'COHERENCIA DE MARCA', 'resultado': 'NO',
                 'observacion': 'Usa término prohibido "mejor tasa garantizada"'},
            ],
            'resumen': 'Texto aceptable con una observación',
            'sugerencias': [],
            'bloqueo': None,
        }

        resultado = _enforce_revision_rules(respuesta_modelo)

        self.assertFalse(resultado['aprobado'])
        self.assertIsNotNone(resultado['bloqueo'])

    # ── Respuestas incompletas ─────────────────────────────────────────────────

    def test_tc_e4_respuesta_incompleta_sin_criterios_no_modifica(self):
        """
        TC-E4 (incompleto): Respuesta sin lista de criterios.
        _enforce_revision_rules no debe modificar ni lanzar excepción.
        """
        respuesta_incompleta = {
            'aprobado': True,
            'resumen': 'Texto OK',
            # criterios ausente
        }

        resultado = _enforce_revision_rules(respuesta_incompleta)

        # Sin criterios, la función no puede evaluar — devuelve sin cambios
        self.assertEqual(resultado, respuesta_incompleta,
                         'Sin criterios, el resultado debe devolverse sin cambios')

    def test_tc_e4b_respuesta_incompleta_sin_dict_no_lanza_excepcion(self):
        """
        TC-E4b (incompleto): Respuesta que no es un dict (texto plano o None).
        _enforce_revision_rules debe devolver el input sin modificar.
        """
        for entrada in ['Texto no parseado', None, 42, []]:
            resultado = _enforce_revision_rules(entrada)
            self.assertEqual(resultado, entrada,
                             f'Entrada no-dict debe devolverse sin cambios: {entrada!r}')

    # ── Casos no bloqueantes ───────────────────────────────────────────────────

    def test_tc_e5_criterios_no_bloqueantes_en_no_no_cambian_aprobado(self):
        """
        TC-E5: Criterios NO bloqueantes (VIGENCIA, CLARIDAD, etc.) en "NO"
        no deben forzar aprobado=False.
        """
        respuesta_modelo = {
            'aprobado': True,
            'criterios': [
                {'nombre': 'VERACIDAD',               'resultado': 'SI', 'observacion': 'OK'},
                {'nombre': 'AFIRMACIONES FINANCIERAS', 'resultado': 'SI', 'observacion': 'OK'},
                {'nombre': 'COHERENCIA DE MARCA',      'resultado': 'SI', 'observacion': 'OK'},
                {'nombre': 'VIGENCIA',   'resultado': 'NO', 'observacion': 'Podría ser más actual'},
                {'nombre': 'ORIGINALIDAD', 'resultado': 'NO', 'observacion': 'Texto genérico'},
            ],
            'resumen': 'Aprobado con mejoras sugeridas',
            'sugerencias': ['Actualizar datos', 'Personalizar más el texto'],
            'bloqueo': None,
        }

        resultado = _enforce_revision_rules(respuesta_modelo)

        self.assertTrue(resultado['aprobado'],
                        'VIGENCIA/ORIGINALIDAD en NO no deben bloquear la aprobación')
        self.assertIsNone(resultado['bloqueo'],
                          'bloqueo debe seguir siendo null cuando solo criterios no-bloqueantes fallan')

    def test_contrato_de_salida_preserva_todos_los_campos(self):
        """
        _enforce_revision_rules no debe eliminar ni renombrar ningún campo
        del contrato de respuesta del nodo revision.
        """
        respuesta = {
            'aprobado': True,
            'criterios': [{'nombre': 'VERACIDAD', 'resultado': 'SI', 'observacion': 'OK'}],
            'resumen': 'Resumen',
            'sugerencias': ['Sugerencia 1'],
            'bloqueo': None,
        }
        resultado = _enforce_revision_rules(respuesta)

        for campo in ('aprobado', 'criterios', 'resumen', 'sugerencias', 'bloqueo'):
            self.assertIn(campo, resultado,
                          f'Campo {campo} no debe perderse tras enforce_revision_rules')

    def test_bloqueo_preexistente_no_se_sobreescribe(self):
        """
        Si el modelo ya proporcionó un bloqueo descriptivo, no se debe sobreescribir
        con el mensaje genérico del servicio.
        """
        bloqueo_original = 'Dato específico: "rentabilidad del 15%" sin fuente.'
        respuesta = {
            'aprobado': True,              # contradictorio
            'criterios': [
                {'nombre': 'VERACIDAD', 'resultado': 'NO', 'observacion': 'Sin fuente'},
            ],
            'resumen': 'Revisión',
            'sugerencias': [],
            'bloqueo': bloqueo_original,   # ya tiene bloqueo descriptivo
        }
        resultado = _enforce_revision_rules(respuesta)

        self.assertFalse(resultado['aprobado'])
        self.assertEqual(resultado['bloqueo'], bloqueo_original,
                         'El bloqueo descriptivo del modelo no debe sobreescribirse')


if __name__ == '__main__':
    unittest.main(verbosity=2)
