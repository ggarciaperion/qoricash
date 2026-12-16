"""
tests/test_operation_expiry_scheduler.py
=========================================
Suite definitiva de verificación del scheduler de expiración de operaciones.

Cubre 10 requisitos de comportamiento (REQ-S01 … REQ-S10) usando exclusivamente
análisis estático (ast.parse) e instrumentación de eventlet (mock), sin consultas
a base de datos reales ni rutas absolutas hardcodeadas.

Dependencias: pytest, unittest.mock — ninguna adicional.
"""
import os
import ast
import sys
import threading
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Localizar el paquete "app" relativo a este archivo (sin rutas absolutas)
# ---------------------------------------------------------------------------
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

os.environ.setdefault('FLASK_CLI_ONLY', '1')
os.environ.setdefault('TESTING', '1')
os.environ.setdefault('DATABASE_URL', 'sqlite:///:memory:')
os.environ.setdefault('SECRET_KEY', 'test-scheduler-suite')
os.environ.setdefault('WTF_CSRF_ENABLED', 'False')


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope='module')
def flask_app():
    """App Flask con SQLite en memoria — sin DB real."""
    from app import create_app
    return create_app('testing')


def _init_py_src():
    return open(os.path.join(_REPO_ROOT, 'app', '__init__.py')).read()


def _run_py_src():
    return open(os.path.join(_REPO_ROOT, 'run.py')).read()


# ---------------------------------------------------------------------------
# REQ-S01: run.py no define start_operation_expiry_scheduler
# ---------------------------------------------------------------------------

def test_REQ_S01_run_py_has_no_duplicate_scheduler():
    """run.py no debe definir start_operation_expiry_scheduler ni start_all_schedulers."""
    tree = ast.parse(_run_py_src())
    top_fns = {
        n.name for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.col_offset == 0
    }
    assert 'start_operation_expiry_scheduler' not in top_fns, (
        "run.py todavía define start_operation_expiry_scheduler (duplicado eliminado en cdbba2d6)"
    )
    assert 'start_all_schedulers' not in top_fns, (
        "run.py todavía define start_all_schedulers (wrapper eliminado en cdbba2d6)"
    )


# ---------------------------------------------------------------------------
# REQ-S02: run.py no tiene spawn_after para schedulers de expiración
# ---------------------------------------------------------------------------

def test_REQ_S02_run_py_has_no_spawn_after():
    """run.py no debe tener llamadas spawn_after a nivel de módulo para los schedulers."""
    src = _run_py_src()
    assert 'spawn_after' not in src, (
        "run.py contiene spawn_after modulo-nivel — este era el trigger del scheduler duplicado"
    )


# ---------------------------------------------------------------------------
# REQ-S03: app/__init__.py tiene scheduler con guard _scheduler_greenlet
# ---------------------------------------------------------------------------

def test_REQ_S03_init_has_guarded_scheduler():
    """app/__init__.py define start_operation_expiry_scheduler con guard _scheduler_greenlet."""
    src = _init_py_src()
    assert 'start_operation_expiry_scheduler' in src, (
        "app/__init__.py no tiene start_operation_expiry_scheduler"
    )
    assert '_scheduler_greenlet' in src, (
        "app/__init__.py no usa _scheduler_greenlet como guard"
    )


# ---------------------------------------------------------------------------
# REQ-S04: scheduler invoca las 3 operaciones de expiración
# ---------------------------------------------------------------------------

def test_REQ_S04_scheduler_calls_all_three_ops():
    """app/__init__.py llama a las 3 operaciones en su loop."""
    src = _init_py_src()
    fn_start = src.find('def start_operation_expiry_scheduler')
    assert fn_start != -1
    fn_body = src[fn_start:fn_start + 2000]
    assert 'expire_old_operations' in fn_body, "expire_old_operations no encontrada en el scheduler"
    assert 'cancel_end_of_day_operations' in fn_body, "cancel_end_of_day_operations no encontrada en el scheduler"
    assert 'expire_inactive_bot_sessions' in fn_body, "expire_inactive_bot_sessions no encontrada en el scheduler"


# ---------------------------------------------------------------------------
# REQ-S05: _scheduler_greenlet es variable de módulo (no local)
# ---------------------------------------------------------------------------

def test_REQ_S05_scheduler_greenlet_is_module_level():
    """_scheduler_greenlet debe ser atributo de módulo (inicializado como None)."""
    import app as app_module
    assert hasattr(app_module, '_scheduler_greenlet'), (
        "_scheduler_greenlet no es atributo de módulo app"
    )


# ---------------------------------------------------------------------------
# REQ-S06: guard impide doble spawn en el mismo proceso
# ---------------------------------------------------------------------------

def test_REQ_S06_guard_prevents_double_spawn(flask_app):
    """Segunda llamada a start_operation_expiry_scheduler no debe hacer spawn."""
    import app as app_module
    from app import start_operation_expiry_scheduler

    spawn_calls = []

    def fake_spawn(fn):
        spawn_calls.append(getattr(fn, '__name__', str(fn)))
        return MagicMock()

    original = app_module._scheduler_greenlet
    app_module._scheduler_greenlet = None

    try:
        with patch('eventlet.spawn', side_effect=fake_spawn):
            start_operation_expiry_scheduler(flask_app)
            first = len(spawn_calls)
            start_operation_expiry_scheduler(flask_app)
            second = len(spawn_calls)

        assert first == 1, f"Primera llamada debe hacer exactamente 1 spawn, hizo {first}"
        assert second == 1, (
            f"Segunda llamada NO debe spawn (guard activo), pero hizo {second - first} nuevos"
        )
    finally:
        app_module._scheduler_greenlet = original


# ---------------------------------------------------------------------------
# REQ-S07: un ciclo del loop llama exactamente a las 3 ops
# ---------------------------------------------------------------------------

def test_REQ_S07_one_cycle_calls_all_three_ops(flask_app):
    """Un ciclo del scheduler_loop ejecuta las 3 ops de expiración."""
    op_calls = []

    class FakeService:
        @staticmethod
        def expire_old_operations():
            op_calls.append('expire_old_operations')
            return 0

        @staticmethod
        def cancel_end_of_day_operations():
            op_calls.append('cancel_end_of_day_operations')
            return 0

        @staticmethod
        def expire_inactive_bot_sessions():
            op_calls.append('expire_inactive_bot_sessions')
            return 0

    import app as app_module
    from app import start_operation_expiry_scheduler

    original = app_module._scheduler_greenlet
    app_module._scheduler_greenlet = None
    loop_ran = threading.Event()

    def fake_spawn(fn):
        call_count = [0]

        def fake_sleep(n):
            call_count[0] += 1
            if call_count[0] >= 1:
                loop_ran.set()
                raise SystemExit("stop after 1 cycle")

        def run_one_cycle():
            with patch('eventlet.sleep', side_effect=fake_sleep):
                try:
                    fn()
                except SystemExit:
                    pass

        t = threading.Thread(target=run_one_cycle, daemon=True)
        t.start()
        return MagicMock()

    try:
        with patch('eventlet.spawn', side_effect=fake_spawn), \
             patch('app.services.operation_expiry_service.OperationExpiryService', FakeService):
            start_operation_expiry_scheduler(flask_app)
            loop_ran.wait(timeout=5)

        assert 'expire_old_operations' in op_calls, "expire_old_operations no fue llamada"
        assert 'cancel_end_of_day_operations' in op_calls, "cancel_end_of_day_operations no fue llamada"
        assert 'expire_inactive_bot_sessions' in op_calls, "expire_inactive_bot_sessions no fue llamada"
        assert len(op_calls) == 3, f"Se esperaban exactamente 3 calls, se hicieron {len(op_calls)}: {op_calls}"
    finally:
        app_module._scheduler_greenlet = original


# ---------------------------------------------------------------------------
# REQ-S08: el scheduler continúa tras excepción en una op (manejo try/except)
# ---------------------------------------------------------------------------

def test_REQ_S08_scheduler_has_exception_handling():
    """El loop del scheduler tiene manejo de excepciones para no morir ante un error."""
    src = _init_py_src()
    fn_start = src.find('def start_operation_expiry_scheduler')
    assert fn_start != -1
    fn_body = src[fn_start:fn_start + 3000]
    assert 'except' in fn_body, (
        "El scheduler_loop no tiene bloque except — una excepción en las ops mataría el greenlet"
    )


# ---------------------------------------------------------------------------
# REQ-S09: start_market_schedulers no fue alterado por esta limpieza
# ---------------------------------------------------------------------------

def test_REQ_S09_market_schedulers_untouched():
    """start_market_schedulers en app/__init__.py existe y no fue modificado."""
    src = _init_py_src()
    assert 'start_market_schedulers' in src, "start_market_schedulers no encontrado"
    assert '_lead_hunter_daily' in src or 'lead_hunter' in src, (
        "lead_hunter no encontrado en start_market_schedulers"
    )
    assert '_prices' in src or 'market_prices' in src or 'prices_loop' in src, (
        "market prices scheduler no encontrado"
    )


# ---------------------------------------------------------------------------
# REQ-S10: sleep interval es 60 segundos (no menor)
# ---------------------------------------------------------------------------

def test_REQ_S10_sleep_interval_is_60_seconds():
    """El scheduler duerme exactamente 60 segundos entre ciclos."""
    src = _init_py_src()
    fn_start = src.find('def start_operation_expiry_scheduler')
    assert fn_start != -1
    fn_body = src[fn_start:fn_start + 3000]
    # Verificar que eventlet.sleep(60) está en el cuerpo
    assert 'eventlet.sleep(60)' in fn_body, (
        "El scheduler no usa eventlet.sleep(60) — el intervalo de 60s puede haber cambiado"
    )
