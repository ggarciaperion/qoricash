"""
test_singleflight.py — Valida el patrón single-flight de shared_json_get

Escenarios:
  T1   Éxito concurrente     — 2 hilos simultáneos, exactamente 1 request HTTP real
  T2   Fallo 403 concurrente — 2 hilos simultáneos, 1 request real, ambos reciben error
  T3   Seguidor tardío       — 2° hilo llega post-finalización, hit de caché (0 extra)
  T4   Ciclo consecutivo     — fallo en ciclo N no bloquea ciclo N+1 a t+45s
  T4b  Mismo ciclo            — fallo dentro de TTL_ERR=5s reutiliza caché (0 extra)

Carga base.py directamente con importlib para evitar app/__init__.py
(que llama eventlet.monkey_patch a nivel de módulo).
No requiere Flask ni conexión de red real.

Ejecutar desde la raíz del proyecto:
    python test_singleflight.py
    python -m pytest test_singleflight.py -v
"""
import os
import sys
import time
import threading
import unittest
import importlib.util
from unittest.mock import MagicMock, patch

import requests

# ── Carga aislada de base.py ──────────────────────────────────────────────────
# Precargar app.utils.formatters en sys.modules para que la línea
# "from app.utils.formatters import now_peru" en base.py no intente
# inicializar app/__init__.py (que ejecuta eventlet.monkey_patch).
_mock_fmt = MagicMock()
_mock_fmt.now_peru.return_value = None
sys.modules.setdefault('app',               MagicMock())
sys.modules.setdefault('app.utils',         MagicMock())
sys.modules['app.utils.formatters']         = _mock_fmt

_BASE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    'app', 'services', 'fx_monitor', 'scrapers', 'base.py',
)
_spec = importlib.util.spec_from_file_location('fx_scraper_base', _BASE_PATH)
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)
# ─────────────────────────────────────────────────────────────────────────────

URL  = "https://cambiafx.pe/api/tc"
GOOD = {"status": 200, "data": [{"tc_compra": 3.70, "tc_venta": 3.75}]}


def _reset():
    """Reinicia el estado global del single-flight entre tests."""
    with _base._sf_lock:
        _base._sf_results.clear()
        _base._sf_pending.clear()


def _session_ok(delay=0.08):
    """Session mock que devuelve GOOD tras `delay` segundos."""
    sess = MagicMock()
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = GOOD

    def _get(*a, **kw):
        time.sleep(delay)
        return resp

    sess.get.side_effect = _get
    return sess


def _session_403(delay=0.08):
    """Session mock que levanta HTTPError 403 tras `delay` segundos."""
    sess = MagicMock()

    def _get(*a, **kw):
        time.sleep(delay)
        raise requests.exceptions.HTTPError("403 Client Error: Forbidden for url")

    sess.get.side_effect = _get
    return sess


class TestSingleFlight(unittest.TestCase):

    def setUp(self):
        _reset()

    # ── T1: Éxito concurrente ─────────────────────────────────────────────────
    def test_t1_concurrent_success(self):
        """
        Dos scrapers arrancan con 10ms de diferencia.
        El líder (tucambio) hace el GET; el seguidor (cambiafx) espera el Event.
        Resultado esperado: 1 request HTTP real, ambos reciben GOOD.
        """
        sess    = _session_ok(delay=0.10)
        results = {}
        errors  = {}

        def run(name):
            try:
                results[name] = _base.shared_json_get(sess, URL, timeout=10)
            except Exception as e:
                errors[name] = e

        t1 = threading.Thread(target=run, args=('tucambio',), daemon=True)
        t2 = threading.Thread(target=run, args=('cambiafx',), daemon=True)
        t1.start()
        time.sleep(0.01)   # da tiempo a t1 de registrar el Event antes de que t2 llegue
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)

        self.assertFalse(errors,
            f"T1 FAIL: errores inesperados: {errors}")
        self.assertEqual(results.get('tucambio'), GOOD,
            "T1: tucambio debe recibir GOOD")
        self.assertEqual(results.get('cambiafx'), GOOD,
            "T1: cambiafx debe recibir GOOD")
        self.assertEqual(sess.get.call_count, 1,
            f"T1 FAIL: {sess.get.call_count} requests HTTP (esperado: 1)")

    # ── T2: Fallo 403 concurrente ─────────────────────────────────────────────
    def test_t2_concurrent_403(self):
        """
        Dos scrapers arrancan con 10ms de diferencia; endpoint bloqueado (CF 403).
        El líder recibe 403 y lo almacena; el seguidor espera el Event y recibe
        la misma excepción sin hacer un segundo request.
        Resultado esperado: 1 request HTTP real, ambos reciben HTTPError.
        """
        sess    = _session_403(delay=0.10)
        results = {}
        errors  = {}

        def run(name):
            try:
                results[name] = _base.shared_json_get(sess, URL, timeout=10)
            except Exception as e:
                errors[name] = e

        t1 = threading.Thread(target=run, args=('tucambio',), daemon=True)
        t2 = threading.Thread(target=run, args=('cambiafx',), daemon=True)
        t1.start()
        time.sleep(0.01)
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)

        self.assertFalse(results,
            f"T2 FAIL: resultados inesperados en error: {results}")
        self.assertEqual(len(errors), 2,
            f"T2 FAIL: solo {len(errors)}/2 scrapers recibieron error")
        for name, exc in errors.items():
            self.assertIsInstance(exc, Exception,
                f"T2: {name} recibió tipo inesperado {type(exc)}")
        self.assertEqual(sess.get.call_count, 1,
            f"T2 FAIL: {sess.get.call_count} requests HTTP (esperado: 1)")

    # ── T3: Seguidor tardío (caché post-finalización) ─────────────────────────
    def test_t3_late_follower_uses_cache(self):
        """
        El primer scraper completa a t=0.
        El segundo scraper llega a t=200ms (dentro de TTL_OK=60s).
        Resultado esperado: 0 requests HTTP adicionales, recibe el mismo GOOD.
        """
        sess1 = _session_ok(delay=0.0)
        _base.shared_json_get(sess1, URL, timeout=10)
        self.assertEqual(sess1.get.call_count, 1,
            "T3: primer request debe ser exactamente 1")

        time.sleep(0.2)   # seguidor llega 200ms después — dentro del TTL_OK=60s

        sess2 = _session_ok(delay=0.0)
        result = _base.shared_json_get(sess2, URL, timeout=10)

        self.assertEqual(result, GOOD,
            "T3: seguidor tardío debe recibir GOOD del caché")
        self.assertEqual(sess2.get.call_count, 0,
            f"T3 FAIL: seguidor tardío hizo {sess2.get.call_count} requests (esperado: 0)")

    # ── T4: Ciclo consecutivo — fallo no bloquea reintento a t+45s ────────────
    def test_t4_failed_cycle_does_not_block_next(self):
        """
        Ciclo N falla (CF 403) a t=0 → fallo cacheado con TTL_ERR=5s.
        Ciclo N+1 arranca a t=45s (simulado) → caché expirado → nuevo request.

        Con un TTL único de 60s este test fallaría (el fallo bloquearía el ciclo N+1).
        Con TTL_ERR=5s el test pasa: 45s > 5s → caché expirado → líder nuevo.
        """
        T0  = 1000.0
        T45 = T0 + 45.0

        # ── Ciclo N: fallo ──
        with patch.object(_base.time, 'monotonic', side_effect=lambda: T0):
            sess_fail = _session_403(delay=0.0)
            try:
                _base.shared_json_get(sess_fail, URL, timeout=10)
            except Exception:
                pass   # error esperado
            self.assertEqual(sess_fail.get.call_count, 1,
                "T4: ciclo N debe hacer exactamente 1 request")

        # Verificar que el fallo quedó en caché con ts=T0
        with _base._sf_lock:
            cached = _base._sf_results.get(URL)
        self.assertIsNotNone(cached,
            "T4: el resultado del ciclo N debe estar en caché")
        result_cached, ts_cached = cached
        self.assertIsInstance(result_cached, BaseException,
            "T4: el caché debe contener una excepción, no datos")
        self.assertAlmostEqual(ts_cached, T0, places=1,
            msg="T4: el timestamp del caché debe ser T0")

        # ── Ciclo N+1: t=45s → TTL_ERR(5s) expirado → debe reintentar ──
        with patch.object(_base.time, 'monotonic', side_effect=lambda: T45):
            sess_ok = _session_ok(delay=0.0)
            result  = _base.shared_json_get(sess_ok, URL, timeout=10)
            self.assertEqual(result, GOOD,
                "T4: ciclo N+1 debe recibir GOOD (nuevo request exitoso)")
            self.assertEqual(sess_ok.get.call_count, 1,
                f"T4 FAIL: ciclo N+1 hizo {sess_ok.get.call_count} requests "
                "(esperado: 1 — sin bloqueo del caché de fallo)")

    # ── T4b: Mismo ciclo — fallo dentro de TTL_ERR reutiliza caché ────────────
    def test_t4b_failure_cached_within_same_cycle(self):
        """
        Si un segundo scraper llega a t=2s (dentro de TTL_ERR=5s) debe
        reutilizar el fallo cacheado sin hacer un nuevo request HTTP.
        """
        T0 = 1000.0
        T2 = T0 + 2.0   # dentro de TTL_ERR=5s

        err = requests.exceptions.HTTPError("403 Client Error")
        with _base._sf_lock:
            _base._sf_results[URL] = (err, T0)

        with patch.object(_base.time, 'monotonic', side_effect=lambda: T2):
            sess2 = _session_ok(delay=0.0)
            with self.assertRaises(Exception,
                    msg="T4b: debe re-lanzar el error cacheado"):
                _base.shared_json_get(sess2, URL, timeout=10)
            self.assertEqual(sess2.get.call_count, 0,
                f"T4b FAIL: se hizo {sess2.get.call_count} request(s) cuando "
                "debería haberse reutilizado el caché de fallo")


if __name__ == '__main__':
    unittest.main(verbosity=2)
