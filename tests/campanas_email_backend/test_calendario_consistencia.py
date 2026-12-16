"""
Test de consistencia entre el calendario del worker (campana_mensual.py)
y el calendario del dashboard (routes_dashboard.py _PERU_HOLIDAYS).

CAL01  Los feriados del dashboard cubren el mismo conjunto que el worker para 2026-2027
CAL02  Nunca hay lote asignado en un feriado (worker)
CAL03  Nunca hay lote asignado en un feriado (dashboard)
CAL04  Los 8 fechas clave de diciembre 2026 son correctas
CAL05  Los feriados de junio 2026 incluyen Batalla de Arica (7 jun)
CAL06  Los feriados de diciembre 2026 incluyen Batalla de Ayacucho (9 dic)
CAL07  El lote A/B del worker coincide con el del dashboard para todo 2026
"""
import sys
import os
import types
from datetime import date

import pytest

# ── Worker calendar (campana_mensual.py desde /Desktop/Prospeccion) ────────────

_WORKER_PATH = "/Users/gianpierre/Desktop/Prospeccion"

def _load_worker():
    """Carga campana_mensual sin conectar a ecosistema_db."""
    # Stub ecosistema_db so imports don't fail
    stub = types.ModuleType("ecosistema_db")
    stub.get_conn = lambda: None
    sys.modules.setdefault("ecosistema_db", stub)
    if _WORKER_PATH not in sys.path:
        sys.path.insert(0, _WORKER_PATH)
    import importlib
    import campana_mensual as cm
    return cm


try:
    _cm = _load_worker()
    _WORKER_AVAILABLE = True
except Exception:
    _WORKER_AVAILABLE = False

skip_no_worker = pytest.mark.skipif(
    not _WORKER_AVAILABLE,
    reason="campana_mensual.py no disponible en /Desktop/Prospeccion",
)

# ── Dashboard calendar (routes_dashboard.py) ──────────────────────────────────

def _get_dashboard_holidays():
    """Extrae _PERU_HOLIDAYS del módulo de dashboard sin crear la app Flask."""
    import importlib.util, ast, re
    path = os.path.join(
        os.path.dirname(__file__),
        "../../app/campanas_email/routes_dashboard.py",
    )
    path = os.path.normpath(path)
    with open(path) as f:
        src = f.read()
    # Find _PERU_HOLIDAYS dict in the source and eval it safely
    m = re.search(r"_PERU_HOLIDAYS\s*:\s*dict\s*=\s*(\{[^}]+\})", src, re.DOTALL)
    if not m:
        return {}
    raw = m.group(1)
    # Replace string values with the key tuple → date mapping
    holidays = {}
    for entry in re.finditer(r"\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)\s*:\s*\"([^\"]+)\"", raw):
        y, mo, d, name = int(entry.group(1)), int(entry.group(2)), int(entry.group(3)), entry.group(4)
        holidays[date(y, mo, d)] = name
    return holidays


_DASHBOARD_HOLIDAYS = _get_dashboard_holidays()


# ── CAL01: Sets match ──────────────────────────────────────────────────────────

@skip_no_worker
def test_CAL01_feriados_worker_dashboard_coinciden():
    """Para 2026 y 2027, los feriados del worker y del dashboard son el mismo conjunto."""
    worker_set  = {d for d in _cm.FERIADOS_PERU if d.year in (2026, 2027)}
    dash_set    = {d for d in _DASHBOARD_HOLIDAYS if d.year in (2026, 2027)}

    solo_worker  = worker_set - dash_set
    solo_dash    = dash_set  - worker_set

    assert not solo_worker, (
        f"Feriados en worker pero NO en dashboard: "
        + ", ".join(str(d) for d in sorted(solo_worker))
    )
    assert not solo_dash, (
        f"Feriados en dashboard pero NO en worker: "
        + ", ".join(str(d) for d in sorted(solo_dash))
    )


# ── CAL02 / CAL03: Never assign lote on a holiday ─────────────────────────────

@skip_no_worker
def test_CAL02_worker_no_lote_en_feriado():
    """El worker nunca asigna lote A o B en un día feriado."""
    errors = []
    for d in _cm.FERIADOS_PERU:
        if d.year not in (2026, 2027):
            continue
        lote = _cm.lote_del_dia(d)
        if lote is not None:
            errors.append(f"{d} → lote {lote} (esperado None)")
    assert not errors, "Feriados con lote asignado: " + "; ".join(errors)


def test_CAL03_dashboard_no_lote_en_feriado():
    """El dashboard nunca asigna lote A o B en un día feriado."""
    # Import the dashboard helper without Flask app context (pure function)
    from app.campanas_email.routes_dashboard import _get_working_days

    errors = []
    for year in (2026, 2027):
        for month in range(1, 13):
            days = _get_working_days(year, month)
            day_set = {d for d, _ in days}
            holidays_this_month = {d for d in _DASHBOARD_HOLIDAYS if d.year == year and d.month == month}
            overlap = day_set & holidays_this_month
            if overlap:
                errors.append(f"{year}-{month:02d}: {sorted(overlap)}")
    assert not errors, "Días hábiles que son también feriados: " + "; ".join(errors)


# ── CAL04: 8 fechas clave de diciembre 2026 ───────────────────────────────────

@skip_no_worker
@pytest.mark.parametrize("fecha,lote_esperado", [
    (date(2026, 12,  7), "A"),    # lunes hábil ordinal 1
    (date(2026, 12,  8), None),   # Inmaculada Concepción
    (date(2026, 12,  9), None),   # Batalla de Ayacucho
    (date(2026, 12, 10), "B"),    # jueves hábil ordinal 2
    (date(2026, 12, 24), "B"),    # jueves hábil
    (date(2026, 12, 25), None),   # Navidad
    (date(2026, 12, 28), "A"),    # lunes hábil
    (date(2026, 12, 31), "B"),    # jueves hábil
])
def test_CAL04_fechas_clave_diciembre_2026(fecha, lote_esperado):
    """El worker asigna el lote correcto (o None) en las 8 fechas clave de diciembre."""
    assert _cm.lote_del_dia(fecha) == lote_esperado, (
        f"{fecha}: esperado lote={lote_esperado!r}, obtenido {_cm.lote_del_dia(fecha)!r}"
    )


# ── CAL05 / CAL06: Feriados específicos presentes ─────────────────────────────

@skip_no_worker
def test_CAL05_batalla_arica_en_worker():
    assert date(2026, 6, 7) in _cm.FERIADOS_PERU, "Batalla de Arica (7 jun) falta en FERIADOS_PERU del worker"


def test_CAL05_batalla_arica_en_dashboard():
    assert date(2026, 6, 7) in _DASHBOARD_HOLIDAYS, "Batalla de Arica (7 jun) falta en _PERU_HOLIDAYS del dashboard"


@skip_no_worker
def test_CAL06_batalla_ayacucho_en_worker():
    assert date(2026, 12, 9) in _cm.FERIADOS_PERU, "Batalla de Ayacucho (9 dic) falta en FERIADOS_PERU del worker"


def test_CAL06_batalla_ayacucho_en_dashboard():
    assert date(2026, 12, 9) in _DASHBOARD_HOLIDAYS, "Batalla de Ayacucho (9 dic) falta en _PERU_HOLIDAYS del dashboard"


# ── CAL07: Lote A/B worker ↔ dashboard para todo 2026 ────────────────────────

@skip_no_worker
def test_CAL07_lote_worker_dashboard_igual_2026():
    """Para cada día hábil de 2026, el lote del worker coincide con el del dashboard."""
    from app.campanas_email.routes_dashboard import _get_working_days

    errors = []
    for month in range(1, 13):
        dash_days = {d: lote for d, lote in _get_working_days(2026, month)}
        for d, lote_dash in dash_days.items():
            lote_worker = _cm.lote_del_dia(d)
            if lote_worker != lote_dash:
                errors.append(f"{d}: worker={lote_worker!r} dash={lote_dash!r}")

    assert not errors, (
        f"{len(errors)} fechas con lote distinto entre worker y dashboard:\n"
        + "\n".join(errors[:10])
    )
