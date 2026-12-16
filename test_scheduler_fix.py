"""
test_scheduler_fix.py
=====================
Verifica que la duplicacion del scheduler de expiracion fue eliminada de run.py
y que app/__init__.py conserva la version completa (con guard y 3 operaciones).

No requiere DB ni conexiones externas — analisis estatico de codigo fuente.
"""
import ast
import sys
import pathlib
import pytest

ROOT = pathlib.Path(__file__).parent
RUN_PY = ROOT / "run.py"
INIT_PY = ROOT / "app" / "__init__.py"


# ─── helpers ────────────────────────────────────────────────────────────────

def _parse(path: pathlib.Path) -> ast.Module:
    return ast.parse(path.read_text(), filename=str(path))


def _top_level_function_names(tree: ast.Module) -> set:
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        and isinstance(node.col_offset == 0, bool)
        and node.col_offset == 0  # top-level only
    }


def _has_call_name(tree: ast.AST, func_name: str) -> bool:
    """True si algun Call en el arbol llama directamente a func_name."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            # eventlet.spawn(func_name) → Attribute
            if isinstance(node.func, ast.Attribute):
                for arg in node.args:
                    if isinstance(arg, ast.Name) and arg.id == func_name:
                        return True
            # spawn(func_name) → Name
            if isinstance(node.func, ast.Name) and node.func.id == func_name:
                return True
    return False


def _top_level_calls_spawn_after(tree: ast.Module, func_name: str) -> bool:
    """True si hay un spawn_after(N, func_name) en scope de modulo."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            is_spawn_after = (
                (isinstance(fn, ast.Attribute) and fn.attr == "spawn_after") or
                (isinstance(fn, ast.Name) and fn.id == "spawn_after")
            )
            if is_spawn_after:
                for arg in node.args:
                    if isinstance(arg, ast.Name) and arg.id == func_name:
                        return True
    return False


def _function_body_contains(tree: ast.Module, func_name: str, search: str) -> bool:
    """True si la funcion func_name en tree contiene la cadena search."""
    src = (ROOT / "app" / "__init__.py").read_text()
    # Find function in source text
    lines = src.splitlines()
    inside = False
    for line in lines:
        if line.strip().startswith(f"def {func_name}("):
            inside = True
        if inside and search in line:
            return True
        # Stop at next top-level def/class
        if inside and line and not line[0].isspace() and not line.startswith("def " + func_name):
            if line.startswith("def ") or line.startswith("class "):
                inside = False
    return False


# ─── TEST 1: run.py no tiene start_operation_expiry_scheduler ───────────────

def test_run_py_no_duplicate_function():
    """run.py no debe definir start_operation_expiry_scheduler."""
    tree = _parse(RUN_PY)
    funcs = _top_level_function_names(tree)
    assert "start_operation_expiry_scheduler" not in funcs, (
        "FAIL: run.py todavia define start_operation_expiry_scheduler — "
        "eliminar la funcion duplicada (lineas ~530-546)"
    )


# ─── TEST 2: run.py no tiene start_all_schedulers ───────────────────────────

def test_run_py_no_wrapper_scheduler():
    """run.py no debe definir start_all_schedulers (wrapper eliminado)."""
    tree = _parse(RUN_PY)
    funcs = _top_level_function_names(tree)
    assert "start_all_schedulers" not in funcs, (
        "FAIL: run.py todavia define start_all_schedulers — "
        "el wrapper ya no tiene contenido y debe ser eliminado"
    )


# ─── TEST 3: run.py no llama spawn_after(N, start_all_schedulers) ───────────

def test_run_py_no_spawn_after():
    """run.py no debe lanzar spawn_after apuntando a schedulers eliminados."""
    tree = _parse(RUN_PY)
    assert not _top_level_calls_spawn_after(tree, "start_all_schedulers"), (
        "FAIL: run.py todavia llama eventlet.spawn_after(2, start_all_schedulers) — "
        "eliminar esta llamada (era linea ~562)"
    )


# ─── TEST 4: app/__init__.py conserva su funcion con guard ──────────────────

def test_init_py_has_scheduler_with_guard():
    """app/__init__.py debe conservar start_operation_expiry_scheduler con guard."""
    tree = _parse(INIT_PY)
    funcs = _top_level_function_names(tree)
    assert "start_operation_expiry_scheduler" in funcs, (
        "FAIL: app/__init__.py perdio su start_operation_expiry_scheduler — "
        "no debia modificarse"
    )
    # Verificar que el guard esta presente
    src = INIT_PY.read_text()
    assert "_scheduler_greenlet" in src, (
        "FAIL: app/__init__.py perdio la variable _scheduler_greenlet (guard)"
    )


# ─── TEST 5: la version de __init__.py tiene las 3 operaciones ──────────────

def test_init_py_scheduler_has_all_three_ops():
    """La version canonical en __init__.py debe ejecutar las 3 ops de expiracion."""
    src = INIT_PY.read_text()
    assert "expire_old_operations" in src, (
        "FAIL: expire_old_operations no encontrada en app/__init__.py"
    )
    assert "cancel_end_of_day_operations" in src, (
        "FAIL: cancel_end_of_day_operations no encontrada en app/__init__.py — "
        "la version de run.py solo tenia expire_old_operations"
    )
    assert "expire_inactive_bot_sessions" in src, (
        "FAIL: expire_inactive_bot_sessions no encontrada en app/__init__.py"
    )


# ─── TEST 6: run.py no hace referencia a las funciones eliminadas ────────────

def test_run_py_no_dangling_references():
    """run.py no debe referenciar start_operation_expiry_scheduler ni start_all_schedulers."""
    src = RUN_PY.read_text()
    assert "start_operation_expiry_scheduler" not in src, (
        "FAIL: run.py tiene referencias a start_operation_expiry_scheduler"
    )
    assert "start_all_schedulers" not in src, (
        "FAIL: run.py tiene referencias a start_all_schedulers"
    )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
