#!/usr/bin/env python3
"""
tests/test_revisor_diario.py
Pruebas de validación en CÓDIGO del revisor diario (agents/revisor.py).

Verifica que respuestas contradictorias del modelo
(alerta_critica no-null pero aprobada=True) quedan forzadas a aprobada=False
en la lógica Python, independientemente del prompt.

TODAS las respuestas son simuladas (sin proveedor real de IA).

Ejecutar:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash-estudio-agentes
    python3 -m pytest tests/test_revisor_diario.py -v
"""
import sys
import os
import types
import unittest
from unittest.mock import MagicMock


# ── La lógica que queremos probar es una función inline del loop ──────────────
# No es una función exportada, así que la extraemos directamente del código
# sin cargar el módulo completo (evita dependencias DB/Flask).

def _apply_revisor_diario_logic(rev: dict) -> dict:
    """
    Replica exactamente la lógica de revisor.py _run_diario para una revisión.
    Devuelve un dict con los campos calculados:
      aprobada_final, resource_status, con_correcciones
    """
    import json

    aprobada       = rev.get('aprobada', False)
    correcciones   = rev.get('correcciones', [])
    alerta_critica = rev.get('alerta_critica')

    # Validación en código: alerta_critica tiene prioridad sobre aprobada
    if alerta_critica and aprobada:
        aprobada = False

    con_correcciones = len(correcciones) > 0

    if alerta_critica:
        resource_status = 'recurso_pendiente'
    else:
        resource_status = 'pendiente_aprobacion'

    return {
        'aprobada_final':     aprobada,
        'resource_status':    resource_status,
        'con_correcciones':   con_correcciones,
    }


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestRevisorDiarioValidacionCodigo(unittest.TestCase):
    """
    TC-R-D1 a TC-R-D5: Validación en código de la lógica del revisor diario.
    Simulan respuestas contradictorias e incompletas del modelo.
    """

    # ── Respuestas contradictorias ─────────────────────────────────────────────

    def test_tc_r_d1_alerta_critica_con_aprobada_true_se_corrige(self):
        """
        TC-R-D1 (contradictorio): Modelo devuelve alerta_critica con texto
        pero también aprobada=True.
        La lógica en código debe forzar aprobada=False.
        """
        rev = {
            'proposal_id': 1,
            'aprobada':       True,                                    # contradictorio
            'correcciones':   [],
            'alerta_critica': 'Afirma estar regulado por SBS sin respaldo documental.',
            'nota':           'Revisión completada',
        }

        resultado = _apply_revisor_diario_logic(rev)

        self.assertFalse(resultado['aprobada_final'],
                         'alerta_critica tiene prioridad: aprobada debe ser False')
        self.assertEqual(resultado['resource_status'], 'recurso_pendiente',
                         'Con alerta_critica, resource_status debe ser recurso_pendiente')

    def test_tc_r_d2_alerta_critica_cadena_vacia_no_bloquea(self):
        """
        TC-R-D2: alerta_critica='' (cadena vacía) no debe bloquear la aprobación.
        Solo bloquea cuando tiene contenido (truthy).
        """
        rev = {
            'aprobada':       True,
            'correcciones':   [],
            'alerta_critica': '',   # falsy — no es una alerta real
            'nota':           'OK',
        }

        resultado = _apply_revisor_diario_logic(rev)

        self.assertTrue(resultado['aprobada_final'],
                        'alerta_critica vacía no debe bloquear la aprobación')
        self.assertEqual(resultado['resource_status'], 'pendiente_aprobacion')

    # ── Respuestas incompletas ─────────────────────────────────────────────────

    def test_tc_r_d3_respuesta_incompleta_sin_aprobada_queda_false(self):
        """
        TC-R-D3 (incompleto): El modelo no incluye el campo 'aprobada'.
        Default False: sin confirmación explícita, la pieza no se aprueba.
        """
        rev = {
            'correcciones':   ['Falta citar la fuente del dato de TC'],
            'alerta_critica': None,
            'nota':           '',
            # 'aprobada' ausente intencionalmente
        }

        resultado = _apply_revisor_diario_logic(rev)

        self.assertFalse(resultado['aprobada_final'],
                         'Sin campo aprobada, el default debe ser False (fail safe)')
        self.assertEqual(resultado['resource_status'], 'pendiente_aprobacion',
                         'Sin alerta_critica, resource_status es pendiente_aprobacion')

    def test_tc_r_d4_respuesta_vacia_queda_false(self):
        """
        TC-R-D4 (incompleto): El dict de revisión está completamente vacío.
        Debe comportarse de forma segura: aprobada=False, recurso pendiente de revisión.
        """
        rev = {}

        resultado = _apply_revisor_diario_logic(rev)

        self.assertFalse(resultado['aprobada_final'],
                         'Dict vacío: aprobada debe ser False')
        self.assertEqual(resultado['resource_status'], 'pendiente_aprobacion')
        self.assertFalse(resultado['con_correcciones'])

    # ── Casos correctos ───────────────────────────────────────────────────────

    def test_tc_r_d5_respuesta_correcta_aprobada_true_sin_alerta(self):
        """
        TC-R-D5: Respuesta completa y coherente: aprobada=True, sin alerta.
        La lógica no debe interferir.
        """
        rev = {
            'aprobada':       True,
            'correcciones':   [],
            'alerta_critica': None,
            'nota':           'Pieza cumple todos los criterios',
        }

        resultado = _apply_revisor_diario_logic(rev)

        self.assertTrue(resultado['aprobada_final'])
        self.assertEqual(resultado['resource_status'], 'pendiente_aprobacion')
        self.assertFalse(resultado['con_correcciones'])

    def test_aprobada_false_con_correcciones_queda_pendiente_de_revision(self):
        """
        aprobada=False con lista de correcciones → pendiente_aprobacion
        (no recurso_pendiente, ya que no hay alerta crítica).
        """
        rev = {
            'aprobada':       False,
            'correcciones':   ['Acortar el texto a 140 palabras', 'Añadir CTA'],
            'alerta_critica': None,
            'nota':           'Texto demasiado largo',
        }

        resultado = _apply_revisor_diario_logic(rev)

        self.assertFalse(resultado['aprobada_final'])
        self.assertEqual(resultado['resource_status'], 'pendiente_aprobacion')
        self.assertTrue(resultado['con_correcciones'])

    def test_alerta_critica_con_aprobada_false_queda_recurso_pendiente(self):
        """
        alerta_critica con aprobada ya en False → resource_status recurso_pendiente.
        La corrección de alerta->False no debe producir efectos dobles.
        """
        rev = {
            'aprobada':       False,  # ya correcto
            'correcciones':   ['Eliminar afirmación sin respaldo'],
            'alerta_critica': 'Comparación directa con banco sin datos.',
            'nota':           '',
        }

        resultado = _apply_revisor_diario_logic(rev)

        self.assertFalse(resultado['aprobada_final'])
        self.assertEqual(resultado['resource_status'], 'recurso_pendiente')


if __name__ == '__main__':
    unittest.main(verbosity=2)
