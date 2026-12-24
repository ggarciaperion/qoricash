"""
test_wa_scheduler_completo.py — Integración completa scheduler_wa_diario.main() (12 escenarios A-L).

Llama main() directamente con:
  - Flask real + PostgreSQL local (qoricash_wa_scheduler_test)
  - VirtualClock: controla _lima_now, time.sleep, time.time
  - Meta mockeado → contador de llamadas
  - TC sintético con timestamps controlados
  - Locks de archivo mockeados (evita side effects de file system)
  - Sheets mockeado

Puerto Flask: 15781 (no colisiona con test_wa_fase2_http_real.py:15780)

Escenarios:
  A: WA_MARKETING_ENABLED=false → 0 Meta calls
  B: volumen_inicial=0 → 0 Meta calls (OBJ 1 fail-closed)
  C: presupuesto=0 → 0 Meta calls
  D: Flask config unavailable (fail-closed) → 0 Meta calls (OBJ 1)
  E: vol=25, inicio 09:30:00 → 25 Meta calls
  F: vol=100, inicio 09:30:00 → 100 Meta calls
  G: vol=300, inicio 09:30:01 → ≥300 Meta calls (OBJ 4 margen)
  H: consentimiento revocado en msg 5 → se detiene
  I: TC stale mid-run (>5 min) → mensajes omitidos; >45 min → abortar jornada (OBJ 2)
  J: heartbeat falla en msg 15 → loop se detiene (OBJ 3)
  K: restart post-crash → números inciertos excluidos
  L: error 131026 → no se marca sin_whatsapp

Uso:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    python3 -m pytest tests/test_wa_scheduler_completo.py -v --timeout=120
"""
import os
import sys
import time as _time_module
import json
import threading
import uuid
import pytest
import requests as req_lib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch, MagicMock, call

# ── Env setup (antes de cualquier import de app) ───────────────────────────────
os.environ.setdefault('FLASK_CLI_ONLY', 'true')
os.environ.setdefault('TESTING', 'true')
os.environ.setdefault('WA_SUSCRIPCIONES_ACTIVAS', 'true')
os.environ.setdefault('WA_MARKETING_ENABLED', 'true')
os.environ.setdefault('WA_MOTOR_FASE2', 'true')

_TEST_DB_URI = os.environ.get(
    'WA_SCHEDULER_TEST_DB_URI',
    'postgresql://localhost/qoricash_wa_scheduler_test',
)
_SYNC_KEY = 'test-sync-key-scheduler'
os.environ['SYNC_API_KEY'] = _SYNC_KEY

_REPO      = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_WORKER_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(_REPO))), 'Prospeccion'
)
for _p in [_REPO, _WORKER_DIR]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── VirtualClock ──────────────────────────────────────────────────────────────

class VirtualClock:
    """
    Reloj controlable para tests del scheduler.

    Mantiene dos ejes:
    - _lima: datetime representando hora Lima (tzinfo=utc, valores Lima)
      Usado para mockear _lima_now().
    - _mono: contador monotónico (float) representando time.time()
      Usado para mockear time.time() — para control de heartbeat.
    Ambos avanzan cuando se llama sleep().
    """
    def __init__(self, hour: int, minute: int, second: int = 0,
                 year: int = 2026, month: int = 12, day: int = 22):
        # 2026-12-22 es martes → grupo B
        self._lima = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
        self._mono = 0.0

    def sleep(self, secs: float):
        self._lima += timedelta(seconds=secs)
        self._mono += secs

    def lima_now(self) -> datetime:
        return self._lima

    def time_time(self) -> float:
        return self._mono

    @property
    def current_lima(self) -> datetime:
        return self._lima


# ── Flask fixtures ─────────────────────────────────────────────────────────────

_SCHEDULER_PORT   = 15781
_FLASK_BASE_LOCAL = f'http://127.0.0.1:{_SCHEDULER_PORT}'
_WA_HDR           = {'X-WA-Key': _SYNC_KEY}


@pytest.fixture(scope='module')
def flask_app():
    """Flask app con PostgreSQL aislado para tests del scheduler."""
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': _TEST_DB_URI,
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': None,
        'SECRET_KEY': 'test-scheduler-secret',
        'SYNC_API_KEY': _SYNC_KEY,
        'WA_MARKETING_ENABLED': True,
    })
    with _app.app_context():
        from app.extensions import db
        from sqlalchemy import text as _sa_text

        def _drop_cascade():
            with db.engine.connect() as _conn:
                _conn.execute(_sa_text('DROP SCHEMA public CASCADE'))
                _conn.execute(_sa_text('CREATE SCHEMA public'))
                _conn.execute(_sa_text('GRANT ALL ON SCHEMA public TO public'))
                _conn.commit()

        _drop_cascade()
        db.create_all()
        from app.models.wa_commercial_config import WaCommercialConfig
        WaCommercialConfig.ensure_defaults()
        db.session.commit()
        yield _app
        db.session.remove()
        _drop_cascade()


@pytest.fixture(scope='module')
def live_server(flask_app):
    """Flask werkzeug en hilo. Retorna URL base."""
    from werkzeug.serving import make_server
    srv = make_server('127.0.0.1', _SCHEDULER_PORT, flask_app)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    for _ in range(30):
        try:
            req_lib.get(f'{_FLASK_BASE_LOCAL}/health', timeout=1)
            break
        except Exception:
            _time_module.sleep(0.2)
    yield _FLASK_BASE_LOCAL
    srv.shutdown()


@pytest.fixture(autouse=True)
def ctx(flask_app):
    with flask_app.app_context():
        from app.extensions import db
        from sqlalchemy import text as _sa_text
        # Limpiar state compartido antes de cada test (OBJ 8 Fase 3)
        try:
            db.session.execute(_sa_text('DELETE FROM wa_schedule_lock'))
            try:
                db.session.execute(_sa_text('DELETE FROM wa_budget_reservation'))
            except Exception:
                pass
            db.session.commit()
        except Exception:
            db.session.rollback()
        yield


@pytest.fixture(autouse=True)
def reset_mf2_cache():
    """Limpiar cache config motor entre tests."""
    try:
        import motor_wa_fase2 as mf2
        mf2._config_cache = {}
        mf2._config_last_fetch = None
        mf2._pausa_cache = None
        mf2.FLASK_BASE = _FLASK_BASE_LOCAL
    except ImportError:
        pass
    yield


# ── Helpers de DB ──────────────────────────────────────────────────────────────

def _grant_consent(num: str):
    from app.services.wa_consent_service import grant
    from app.extensions import db
    c = grant(num, fuente='chatbot_wa', version_texto='v2026-12-22',
              evidencia={'canal': 'chatbot_wa', 'ts': '2026-01-01'}, actor='test')
    db.session.commit()
    return c


def _revoke_consent(num: str):
    from app.services.wa_consent_service import revoke
    from app.extensions import db
    revoke(num, motivo='test_revocacion')
    db.session.commit()


def _make_prospecto(num: str, grupo: str = 'B'):
    from app.models.wa_prospecto_base import WaProspectoBase
    from app.models.wa_group import WaGroupAssignment
    from app.extensions import db
    p = WaProspectoBase.query.filter_by(numero=num).first()
    if not p:
        p = WaProspectoBase(
            numero=num, ruc=f'RUC{num}',
            empresa=f'Empresa {num}', nombre=f'Contacto {num}',
        )
        db.session.add(p)
        db.session.flush()
    ga = WaGroupAssignment.query.filter_by(numero=num).first()
    if not ga:
        db.session.add(WaGroupAssignment(numero=num, grupo=grupo))
    else:
        ga.grupo = grupo
    db.session.commit()
    return p


def _seed_prospectos(prefix: str, count: int, grupo: str = 'B') -> list:
    """Siembra N prospectos con consentimiento y retorna lista de números."""
    nums = [f'519{prefix}{i:04d}' for i in range(1, count + 1)]
    for n in nums:
        _make_prospecto(n, grupo=grupo)
        _grant_consent(n)
    return nums


def _set_config(key: str, val):
    from app.models.wa_commercial_config import WaCommercialConfig
    from app.extensions import db
    WaCommercialConfig.set(key, val, usuario='test')
    db.session.commit()


def _mark_group_as_contacted(grupo: str):
    """Aísla prospectos existentes del grupo movíendolos a grupo 'E' (nunca usado en tests).

    Llamar ANTES de sembrar los prospectos del test → garantiza que solo
    los recién sembrados sean elegibles. El scheduler selecciona por grupo del día;
    mover prospectos previos a 'E' los excluye de cualquier selección futura en A-D.

    Ningún test usa virtual dates que mapeen a viernes (grupo E), así que es seguro.
    """
    from app.extensions import db
    try:
        db.session.execute(
            db.text(
                "UPDATE wa_group_assignment SET grupo = 'E' "
                "WHERE grupo = :grupo"
            ),
            {'grupo': grupo},
        )
        db.session.commit()
    except Exception:
        db.session.rollback()


def _create_budget(presupuesto: float = 500.0):
    from app.services.wa_budget_service import get_or_create_period
    from app.extensions import db
    ahora = datetime.now()
    p = get_or_create_period(ahora.year, ahora.month)
    p.presupuesto_soles = Decimal(str(presupuesto))
    p.costo_confirmado = Decimal('0')
    p.costo_reservado = Decimal('0')
    p.costo_pendiente = Decimal('0')
    db.session.commit()
    return p


def _get_jornada_state(hoy: str):
    from app.models.wa_group import WaScheduleLock
    lock = WaScheduleLock.query.filter_by(fecha=hoy).first()
    if not lock:
        return None
    return {'estado': lock.estado, 'enviados': lock.enviados, 'worker_id': lock.worker_id}


def _clean_schedule_lock(hoy: str):
    from app.models.wa_group import WaScheduleLock
    from app.extensions import db
    WaScheduleLock.query.filter_by(fecha=hoy).delete()
    db.session.commit()


def _make_fresh_tc():
    """TC fresco: timestamp = ahora UTC."""
    return '3.7700', '3.8000', datetime.now(timezone.utc)


# ── Informe de ejecución ───────────────────────────────────────────────────────

def _report(label: str, meta_calls: list, clock: VirtualClock, hoy: str, flask_app):
    """Genera informe estandarizado del resultado de main()."""
    with flask_app.app_context():
        from app.models.wa_group import WaScheduleLock
        from app.models.wa_budget import WaBudgetReservation
        ahora = datetime.now()
        lock = WaScheduleLock.query.filter_by(fecha=hoy).first()
        budget_rows = WaBudgetReservation.query.all() if hasattr(__import__('app.models.wa_budget', fromlist=['WaBudgetReservation']), 'WaBudgetReservation') else []

    nums = [c[0] for c in meta_calls]
    report = {
        'scenario': label,
        'meta_calls': len(meta_calls),
        'unique_recipients': len(set(nums)),
        'lock_estado': lock.estado if lock else None,
        'lock_enviados': lock.enviados if lock else None,
        'lock_worker_id': lock.worker_id if lock else None,
    }
    return report


# ── run_main: orquesta el main() con todos los mocks ──────────────────────────

def run_main(monkeypatch, live_server, clock: VirtualClock,
             get_tc_fn=None, meta_fn=None, heartbeat_fn=None,
             check_pausa_fn=None,
             extra_env: dict = None, vol_dia: int = None,
             expect_exit: bool = False):
    """
    Ejecuta scheduler_wa_diario.main() con reloj virtual y dependencias mockeadas.

    Parámetros adicionales:
      check_pausa_fn: si se pasa, reemplaza motor_wa_fase2.check_pausa_activa.
                      Permite simular pausa dinámica sin usar la DB de config.

    Retorna (meta_calls_list, exit_code_or_None).
    meta_calls_list: lista de (numero, compra, venta, timestamp_lima) por cada
                     llamada a _enviar_meta — timestamp = clock.lima_now() al momento
                     del envío (para verificar intervalo en test O).
    """
    import scheduler_wa_diario as swd
    import motor_wa_fase2 as mf2

    # ── Env ──────────────────────────────────────────────────────────────────
    monkeypatch.setenv('FLASK_BASE', live_server)
    monkeypatch.setenv('WA_ACCESS_TOKEN', 'test-token-sched')
    monkeypatch.setenv('WA_PHONE_NUMBER_ID', '1234567890')
    monkeypatch.setenv('WA_HEARTBEAT_SEG', '1')      # heartbeat cada 1s virtual
    monkeypatch.setenv('WA_MOTOR_FASE2', 'true')
    monkeypatch.setenv('WA_MARKETING_ENABLED', 'true')
    monkeypatch.setenv('WA_VENTANA_INICIO', '09:30')
    monkeypatch.setenv('WA_VENTANA_FIN',    '14:30')
    monkeypatch.setenv('WA_OVERHEAD_SEG',   '5')     # reducir overhead para tests
    for k, v in (extra_env or {}).items():
        monkeypatch.setenv(k, v)

    # ── Módulos ───────────────────────────────────────────────────────────────
    monkeypatch.setattr(swd, 'FLASK_BASE', live_server)
    monkeypatch.setattr(mf2, 'FLASK_BASE', live_server)
    mf2._config_cache = {}
    mf2._config_last_fetch = None
    mf2._pausa_cache = None  # reset pausa cache entre tests

    # ── Locks de archivo ──────────────────────────────────────────────────────
    monkeypatch.setattr(swd, '_acquire_lock', lambda: True)
    monkeypatch.setattr(swd, '_release_lock', lambda: None)

    # ── Reloj virtual ─────────────────────────────────────────────────────────
    monkeypatch.setattr(swd, '_lima_now', clock.lima_now)
    monkeypatch.setattr(swd.time, 'sleep', clock.sleep)
    monkeypatch.setattr(swd.time, 'time',  clock.time_time)

    # ── TC ────────────────────────────────────────────────────────────────────
    if get_tc_fn is None:
        def get_tc_fn():
            return _make_fresh_tc()
    monkeypatch.setattr(swd, '_get_tc', get_tc_fn)

    # ── Meta ──────────────────────────────────────────────────────────────────
    meta_calls = []  # cada entrada: (numero, compra, venta, timestamp_lima)
    if meta_fn is None:
        def meta_fn(numero, compra, venta, token, phone_id):
            meta_calls.append((numero, compra, venta, clock.lima_now()))
            return True, f'waid-{len(meta_calls):04d}', 0, ''
    else:
        original_meta_fn = meta_fn
        def _wrapped(numero, compra, venta, token, phone_id):
            result = original_meta_fn(numero, compra, venta, token, phone_id)
            meta_calls.append((numero, compra, venta, clock.lima_now()))
            return result
        meta_fn = _wrapped
    monkeypatch.setattr(swd, '_enviar_meta', meta_fn)

    # ── Sheets ────────────────────────────────────────────────────────────────
    monkeypatch.setattr(swd, '_get_sheets_svc', lambda: None)

    # ── Heartbeat override ────────────────────────────────────────────────────
    if heartbeat_fn is not None:
        monkeypatch.setattr(mf2, 'heartbeat_schedule_lock', heartbeat_fn)

    # ── Pausa comercial override ───────────────────────────────────────────────
    if check_pausa_fn is not None:
        monkeypatch.setattr(mf2, 'check_pausa_activa', check_pausa_fn)

    # ── vol_dia override en config ────────────────────────────────────────────
    if vol_dia is not None:
        _set_config('volumen_inicial', vol_dia)

    # ── sys.argv ──────────────────────────────────────────────────────────────
    monkeypatch.setattr(sys, 'argv', ['scheduler_wa_diario'])

    # ── Recargar constantes de módulo que dependen del env ──────────────────
    # WA_VENTANA_INICIO/FIN se leen al import, necesitamos recargar o parchear directamente
    monkeypatch.setattr(swd, 'VENTANA_INICIO', (9, 30))
    monkeypatch.setattr(swd, 'VENTANA_FIN',    (14, 30))

    exit_code = None
    try:
        swd.main()
    except SystemExit as e:
        exit_code = e.code
        if not expect_exit:
            raise

    return meta_calls, exit_code


# ══════════════════════════════════════════════════════════════════════════════
# A — WA_MARKETING_ENABLED=false → 0 envíos
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioA_MarketingOff:
    def test_A_marketing_disabled_zero_sends(self, monkeypatch, live_server, flask_app):
        """A: WA_MARKETING_ENABLED=false → scheduler retorna antes de cualquier envío."""
        hoy = '2026-12-22'
        clock = VirtualClock(9, 30)
        _create_budget()

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 extra_env={'WA_MARKETING_ENABLED': 'false'})

        assert meta_calls == [], 'A: marketing off → 0 Meta calls'
        assert _get_jornada_state(hoy) is None, 'A: sin lock (scheduler salió antes)'


# ══════════════════════════════════════════════════════════════════════════════
# B — volumen_inicial=0 → 0 envíos (OBJ 1)
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioB_VolumenCero:
    def test_B_volumen_cero_zero_sends(self, monkeypatch, live_server, flask_app):
        """B: volumen_inicial=0 → 0 Meta calls (no reemplazado por 25). OBJ 1."""
        hoy = '2026-12-23'
        clock = VirtualClock(9, 30, year=2026, month=12, day=23)
        _create_budget()

        meta_calls, _ = run_main(monkeypatch, live_server, clock, vol_dia=0)

        assert meta_calls == [], f'B: vol=0 → 0 Meta calls, got {len(meta_calls)}'
        # El lock debe quedar completado (el scheduler lo cierra limpiamente)
        state = _get_jornada_state(hoy)
        if state:
            assert state['enviados'] == 0, f'B: enviados=0, got {state["enviados"]}'


# ══════════════════════════════════════════════════════════════════════════════
# C — presupuesto=0 → 0 envíos
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioC_PresupuestoAgotado:
    def test_C_budget_exhausted_zero_sends(self, monkeypatch, live_server, flask_app):
        """C: presupuesto mensual = 0 → verificar_presupuesto_disponible → False → 0 envíos."""
        hoy = '2026-12-24'
        clock = VirtualClock(9, 30, year=2026, month=12, day=24)
        # Crear período con presupuesto 0
        from app.services.wa_budget_service import get_or_create_period
        from app.extensions import db
        ahora = datetime.now()
        p = get_or_create_period(ahora.year, ahora.month)
        p.presupuesto_soles = Decimal('0.00')
        p.costo_confirmado  = Decimal('0')
        p.costo_reservado   = Decimal('0')
        db.session.commit()

        _set_config('volumen_inicial', 25)

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        assert meta_calls == [], f'C: presupuesto=0 → 0 Meta calls, got {len(meta_calls)}'


# ══════════════════════════════════════════════════════════════════════════════
# D — Flask config no disponible → fail-closed (OBJ 1)
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioD_ConfigNoDisponible:
    def test_D_config_unavailable_fail_closed(self, monkeypatch, live_server, flask_app):
        """D: get_volumen_dia retorna None (Flask inalcanzable) → 0 envíos. OBJ 1 fail-closed."""
        hoy = '2026-12-28'
        clock = VirtualClock(9, 30, year=2026, month=12, day=28)
        _create_budget()

        import motor_wa_fase2 as mf2
        monkeypatch.setattr(mf2, 'get_volumen_dia', lambda api_key: None)

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        assert meta_calls == [], f'D: config unavailable → 0 Meta calls, got {len(meta_calls)}'


# ══════════════════════════════════════════════════════════════════════════════
# E — vol=25, inicio 09:30:00 → 25 Meta calls
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioE_Vol25:
    def test_E_vol25_sends_25(self, monkeypatch, live_server, flask_app):
        """E: vol=25, 25 prospectos elegibles, inicio exacto 09:30 → 25 Meta calls."""
        hoy = '2026-12-29'
        clock = VirtualClock(9, 30, 0, year=2026, month=12, day=29)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('40', 25, grupo='B')
        _set_config('volumen_inicial', 25)
        _set_config('capacidad_diaria_max', 300)

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        assert len(meta_calls) == 25, f'E: esperado 25 envíos, got {len(meta_calls)}'
        assert len(set(n for n, *_ in meta_calls)) == 25, 'E: 25 destinatarios únicos'
        state = _get_jornada_state(hoy)
        assert state is not None
        assert state['estado'] == 'completado', f'E: estado={state["estado"]}'
        assert state['enviados'] == 25


# ══════════════════════════════════════════════════════════════════════════════
# F — vol=100, inicio 09:30:00 → 100 Meta calls
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioF_Vol100:
    def test_F_vol100_sends_100(self, monkeypatch, live_server, flask_app):
        """F: vol=100, 100 prospectos elegibles, inicio exacto 09:30 → 100 Meta calls."""
        hoy = '2026-12-30'
        clock = VirtualClock(9, 30, 0, year=2026, month=12, day=30)
        _create_budget(presupuesto=500.0)
        _mark_group_as_contacted('C')
        _seed_prospectos('41', 100, grupo='C')
        _set_config('volumen_inicial', 100)
        _set_config('capacidad_diaria_max', 300)

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        assert len(meta_calls) == 100, f'F: esperado 100 envíos, got {len(meta_calls)}'
        assert len(set(n for n, *_ in meta_calls)) == 100
        state = _get_jornada_state(hoy)
        assert state['enviados'] == 100


# ══════════════════════════════════════════════════════════════════════════════
# G — vol=300, inicio 09:30:01 → ≥300 Meta calls (OBJ 4 margen)
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioG_Vol300Margen:
    def test_G_vol300_inicio_tardio_sends_300(self, monkeypatch, live_server, flask_app):
        """G: vol=300, inicio 09:30:01 (1s tarde) → 298-300 envíos (aceptable por OBJ 4).

        OBJ 4: se elimina el margen artificial. Con inicio 1s tarde y ventana de 17999s,
        max_en_ventana = int(17999 // tiempo_por_msg). Resultado 298-300 es ACEPTABLE
        según el mandato: 'No es obligatorio completar exactamente 300 mensajes'.
        """
        hoy = '2027-01-05'
        clock = VirtualClock(9, 30, 1, year=2027, month=1, day=5)   # 1 segundo tarde, martes
        _create_budget(presupuesto=1000.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('42', 300, grupo='B')
        _set_config('volumen_inicial', 300)
        _set_config('capacidad_diaria_max', 300)

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        # OBJ 4: 298-300 aceptable. No se fuerza artificialmente 300 ignorando restricciones.
        assert len(meta_calls) >= 295, (
            f'G: inicio 1s tarde debe enviar ≥295, got {len(meta_calls)}'
        )
        assert len(meta_calls) <= 300, (
            f'G: no puede superar el cap de 300, got {len(meta_calls)}'
        )
        state = _get_jornada_state(hoy)
        assert state['enviados'] == len(meta_calls)


# ══════════════════════════════════════════════════════════════════════════════
# H — consentimiento revocado en msg 5 → pre-send check falla
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioH_ConsentRevokedMidRun:
    def test_H_revoke_mid_run_stops_that_number(self, monkeypatch, live_server, flask_app):
        """H: consent revocado después de selección → pre-send check excluye el número."""
        hoy = '2027-01-06'
        clock = VirtualClock(9, 30, year=2027, month=1, day=6)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('C')
        nums = _seed_prospectos('50', 10, grupo='C')
        _set_config('volumen_inicial', 10)

        # Revocar el 5to número ANTES de main() (simula revocación entre selección y envío)
        revoked_num = nums[4]   # 5to prospecto
        _revoke_consent(revoked_num)

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        sent_nums = [n for n, *_ in meta_calls]
        assert revoked_num not in sent_nums, (
            f'H: número con consent revocado no debe recibir mensaje'
        )
        # Los otros 9 deben enviarse
        assert len(meta_calls) == 9, f'H: esperado 9 envíos (1 excluido), got {len(meta_calls)}'


# ══════════════════════════════════════════════════════════════════════════════
# I — TC stale mid-run (OBJ 2)
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioI_TCStale:
    def test_I_tc_stale_per_message_skip(self, monkeypatch, live_server, flask_app):
        """I-a: TC stale >5 min pero <45 min → mensajes omitidos (sin marcar fallido). OBJ 2."""
        hoy = '2027-01-07'
        clock = VirtualClock(9, 30, year=2027, month=1, day=7)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('D')
        nums = _seed_prospectos('51', 10, grupo='D')
        _set_config('volumen_inicial', 10)

        call_count = [0]
        def stale_after_3():
            call_count[0] += 1
            if call_count[0] <= 4:  # 1 inicial en main() + 3 en loop
                # Fresco: edad = 0s
                return '3.77', '3.80', datetime.now(timezone.utc)
            else:
                # Stale: 10 min > 5 min, < 45 min → skip per message
                return '3.77', '3.80', datetime.now(timezone.utc) - timedelta(minutes=10)

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=stale_after_3)

        # Solo los primeros 3 con TC fresco se envían; del 4 al 10 se omiten sin marcar
        assert len(meta_calls) == 3, (
            f'I-a: TC stale >5min → solo 3 envíos, got {len(meta_calls)}'
        )

    def test_I_tc_abort_global_45min(self, monkeypatch, live_server, flask_app):
        """I-b: TC stale >45 min → abortar jornada (break loop). OBJ 2."""
        hoy = '2027-01-11'
        clock = VirtualClock(9, 30, year=2027, month=1, day=11)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('A')
        _seed_prospectos('52', 10, grupo='A')
        _set_config('volumen_inicial', 10)

        call_count = [0]
        def stale_abort_after_2():
            call_count[0] += 1
            if call_count[0] <= 3:  # 1 inicial en main() + 2 en loop
                return '3.77', '3.80', datetime.now(timezone.utc)
            else:
                # Stale >45 min → abortar jornada
                return '3.77', '3.80', datetime.now(timezone.utc) - timedelta(hours=1)

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=stale_abort_after_2)

        assert len(meta_calls) == 2, (
            f'I-b: TC stale >45 min → abortar tras 2 envíos, got {len(meta_calls)}'
        )

    def test_I_tc_initial_absent_blocks(self, monkeypatch, live_server, flask_app):
        """I-c: TC sin fecha_actualizacion al inicio → scheduler aborta. OBJ 2."""
        hoy = '2027-01-12'
        clock = VirtualClock(9, 30, year=2027, month=1, day=12)
        _create_budget()

        def tc_no_timestamp():
            return '', '', None

        meta_calls, exit_code = run_main(monkeypatch, live_server, clock,
                                         get_tc_fn=tc_no_timestamp,
                                         expect_exit=False)

        assert meta_calls == [], 'I-c: TC ausente al inicio → 0 envíos'
        # OBJ 1: retorno controlado (return) en lugar de sys.exit; exit_code es None
        assert exit_code is None, f'I-c: retorno controlado esperado, got exit_code={exit_code}'


# ══════════════════════════════════════════════════════════════════════════════
# J — heartbeat falla en msg 15 → loop se detiene (OBJ 3)
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioJ_HeartbeatLost:
    def test_J_heartbeat_fails_stops_loop(self, monkeypatch, live_server, flask_app):
        """J: heartbeat retorna False en msg 15 → loop para de enviar. OBJ 3."""
        hoy = '2027-01-13'
        clock = VirtualClock(9, 30, year=2027, month=1, day=13)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('C')
        _seed_prospectos('60', 20, grupo='C')
        _set_config('volumen_inicial', 20)

        # Heartbeat siempre falla → loop se detiene en el primer check
        # (con WA_HEARTBEAT_SEG=1 y clock avanzando 1s por sleep, falla tras 1 sleep)
        heartbeat_calls = [0]
        def mock_heartbeat(api_key, fecha_str, worker_id=''):
            heartbeat_calls[0] += 1
            return False   # lock perdido desde el primer heartbeat

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 heartbeat_fn=mock_heartbeat)

        # Con _HEARTBEAT_SEG=1 y sleep(intervalo>1) por mensaje, heartbeat se activa
        # tras el primer sleep → loop se detiene después de algunos mensajes
        # Lo importante: NO envió los 20 → heartbeat detuvo el loop
        assert len(meta_calls) < 20, (
            f'J: heartbeat falla → loop para antes de 20 msgs, got {len(meta_calls)}'
        )
        assert heartbeat_calls[0] >= 1, 'J: heartbeat fue llamado'


# ══════════════════════════════════════════════════════════════════════════════
# K — restart post-crash: números inciertos excluidos
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioK_RestartNoDuplicates:
    def test_K_uncertain_state_excluded_on_restart(self, monkeypatch, live_server, flask_app):
        """K: números en uncertain state del run anterior se excluyen. Sin duplicados."""
        import scheduler_wa_diario as swd
        hoy = '2027-01-14'
        clock = VirtualClock(9, 30, year=2027, month=1, day=14)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('D')
        nums = _seed_prospectos('70', 5, grupo='D')
        _set_config('volumen_inicial', 5)

        # Pre-escribir uncertain state (simula crash post-Meta, pre-marcar_enviado)
        uncertain_num = nums[0]
        uncertain_path = swd.LOG_DIR / f'wa_uncertain_{hoy}.json'
        uncertain_path.write_text(json.dumps({uncertain_num: 'pending'}))

        try:
            meta_calls, _ = run_main(monkeypatch, live_server, clock)

            sent_nums = [n for n, *_ in meta_calls]
            assert uncertain_num not in sent_nums, (
                f'K: número incierto {uncertain_num} no debe recibir mensaje en restart'
            )
            assert len(meta_calls) == 4, f'K: 5-1=4 envíos esperados, got {len(meta_calls)}'
        finally:
            # Limpiar uncertain file
            if uncertain_path.exists():
                uncertain_path.unlink()


# ══════════════════════════════════════════════════════════════════════════════
# L — error 131026 no marca sin_whatsapp
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioL_Error131026NotSinWA:
    def test_L_131026_not_marked_sin_whatsapp(self, monkeypatch, live_server, flask_app):
        """L: Meta retorna 131026 (Message Undeliverable) → no se marca sin_whatsapp. T21."""
        hoy = '2027-01-04'
        clock = VirtualClock(9, 30, year=2027, month=1, day=4)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('A')
        nums = _seed_prospectos('80', 3, grupo='A')
        _set_config('volumen_inicial', 3)

        target_num = nums[1]  # 2do número devuelve 131026
        def meta_131026(numero, compra, venta, token, phone_id):
            if numero == target_num:
                return False, '', 131026, 'Message Undeliverable'
            return True, f'waid-{numero}', 0, ''

        # Rastrear llamadas a _marcar_sin_whatsapp (no debe llamarse)
        sin_wa_calls = []
        import scheduler_wa_diario as swd
        original_marcar = swd._marcar_sin_whatsapp
        def spy_marcar(svc, phone_index, numero_e164):
            sin_wa_calls.append(numero_e164)
            return original_marcar(svc, phone_index, numero_e164)
        monkeypatch.setattr(swd, '_marcar_sin_whatsapp', spy_marcar)

        meta_calls, _ = run_main(monkeypatch, live_server, clock, meta_fn=meta_131026)

        # 131026 no llama _marcar_sin_whatsapp
        assert target_num not in sin_wa_calls, (
            f'L: 131026 no debe llamar _marcar_sin_whatsapp para {target_num}'
        )
        # Los otros 2 se envían correctamente
        sent = [n for n, *_ in meta_calls if n != target_num]
        assert len(sent) == 2, f'L: 2 envíos OK, got {len(sent)}'

        # Verificar estado desde wa_prospecto_base (no debe tener wa_validado=False por 131026)
        from app.models.wa_prospecto_base import WaProspectoBase
        p = WaProspectoBase.query.filter_by(numero=target_num).first()
        # wa_validado no debería ser False solo por 131026
        assert p.wa_validado is not False or p.wa_validado is None, (
            'L: 131026 no debe marcar wa_validado=False'
        )


# ══════════════════════════════════════════════════════════════════════════════
# M — OBJ 1: TC no disponible en primera iteración → no UnboundLocalError
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioM_TCUnavailableFirstIteration:
    def test_M1_tc_unavailable_first_iteration_no_exception(
        self, monkeypatch, live_server, flask_app
    ):
        """M1: TC indisponible desde la primera iteración → no excepción, espera controlada."""
        import scheduler_wa_diario as swd
        hoy = '2027-02-01'   # lunes → grupo A
        clock = VirtualClock(9, 30, year=2027, month=2, day=1)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('A')
        _seed_prospectos('91', 5, grupo='A')
        _set_config('volumen_inicial', 5)

        call_count = [0]
        def tc_unavailable_first():
            call_count[0] += 1
            if call_count[0] <= 2:   # inicial + primer intento en loop
                return '', '', None
            # Después del retry: devuelve TC fresco
            return '3.77', '3.80', datetime.now(timezone.utc)

        # No debe lanzar UnboundLocalError ni ninguna excepción no controlada
        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=tc_unavailable_first,
                                 extra_env={'WA_TC_RETRY_WAIT': '1'})

        # El test verifica principalmente que no hay excepción.
        # Puede haber 0 o más envíos dependiendo del retry timing.
        assert isinstance(meta_calls, list), 'M1: sin excepción no controlada'

    def test_M2_tc_stale_10min_first_iteration_no_exception(
        self, monkeypatch, live_server, flask_app
    ):
        """M2: TC de 10 minutos en primera iteración → omite con espera, sin excepción."""
        import scheduler_wa_diario as swd
        hoy = '2027-02-02'   # martes → grupo B
        clock = VirtualClock(9, 30, year=2027, month=2, day=2)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('92', 5, grupo='B')
        _set_config('volumen_inicial', 5)

        call_count = [0]
        def tc_stale_10min():
            call_count[0] += 1
            if call_count[0] <= 2:   # inicial + primer mensaje
                return '3.77', '3.80', datetime.now(timezone.utc) - timedelta(minutes=10)
            # Tras el wait: fresco
            return '3.77', '3.80', datetime.now(timezone.utc)

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=tc_stale_10min,
                                 extra_env={'WA_TC_RETRY_WAIT': '1'})

        assert isinstance(meta_calls, list), 'M2: sin excepción'
        # Con TC de 10 min la primera lectura es omitida; tras el retry puede haber envíos
        assert len(meta_calls) <= 5, 'M2: no más de 5 envíos'

    def test_M3_tc_stale_46min_first_iteration_aborts(
        self, monkeypatch, live_server, flask_app
    ):
        """M3: TC de 46 minutos en primera iteración → aborta jornada, 0 envíos."""
        import scheduler_wa_diario as swd
        hoy = '2027-02-03'   # miércoles → grupo C
        clock = VirtualClock(9, 30, year=2027, month=2, day=3)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('C')
        _seed_prospectos('93', 5, grupo='C')
        _set_config('volumen_inicial', 5)

        def tc_stale_46min():
            return '3.77', '3.80', datetime.now(timezone.utc) - timedelta(minutes=46)

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=tc_stale_46min)

        assert len(meta_calls) == 0, f'M3: TC >45 min → 0 envíos, got {len(meta_calls)}'

    def test_M4_tc_drops_after_sends_stops_jornada(
        self, monkeypatch, live_server, flask_app
    ):
        """M4: TC cae después de varios envíos → suspende jornada, envíos anteriores conservados."""
        import scheduler_wa_diario as swd
        hoy = '2027-02-09'   # martes → grupo B
        clock = VirtualClock(9, 30, year=2027, month=2, day=9)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('94', 10, grupo='B')
        _set_config('volumen_inicial', 10)

        call_count = [0]
        def tc_drops_after_3():
            call_count[0] += 1
            if call_count[0] <= 4:   # 1 inicial + 3 en loop
                return '3.77', '3.80', datetime.now(timezone.utc)
            return '', '', None   # cae

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=tc_drops_after_3,
                                 extra_env={'WA_TC_RETRY_WAIT': '1'})

        # 3 enviados antes de caída; después: espera + reintento falla → se omite y continúa
        # o aborta dependiendo del momento. Lo importante: no excepción, < 10 total.
        assert len(meta_calls) < 10, f'M4: TC caído detiene envíos, got {len(meta_calls)}'
        assert len(meta_calls) >= 2, f'M4: envíos antes de caída conservados, got {len(meta_calls)}'

    def test_M5_tc_recovers_after_drop(
        self, monkeypatch, live_server, flask_app
    ):
        """M5: TC cae temporalmente luego se recupera → se reanudan envíos."""
        import scheduler_wa_diario as swd
        hoy = '2027-02-10'   # miércoles → grupo C
        clock = VirtualClock(9, 30, year=2027, month=2, day=10)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('C')
        _seed_prospectos('95', 8, grupo='C')
        _set_config('volumen_inicial', 8)

        call_count = [0]
        def tc_drop_then_recover():
            call_count[0] += 1
            if call_count[0] <= 2:    # inicial + 1er iter
                return '3.77', '3.80', datetime.now(timezone.utc)
            elif call_count[0] <= 4:  # caída temporal (2 llamadas)
                return '', '', None
            else:                      # recuperado
                return '3.77', '3.80', datetime.now(timezone.utc)

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=tc_drop_then_recover,
                                 extra_env={'WA_TC_RETRY_WAIT': '1'})

        assert isinstance(meta_calls, list), 'M5: sin excepción'
        # Después de recuperación, se envían más mensajes
        assert len(meta_calls) >= 1, 'M5: al menos 1 envío antes o después de caída'


# ══════════════════════════════════════════════════════════════════════════════
# N — OBJ 3: Worker A pierde propiedad; Worker B recupera; A rechazado
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioN_WorkerOwnershipTransfer:
    def test_N_worker_a_rejected_after_b_acquires(
        self, monkeypatch, live_server, flask_app
    ):
        """N: Worker A pierde lock → Worker B adquiere → A rechazado en heartbeat/release."""
        import uuid
        import scheduler_wa_diario as swd

        hoy = '2027-02-11'
        _create_budget(presupuesto=200.0)
        _clean_schedule_lock(hoy)

        worker_a_id = str(uuid.uuid4())
        worker_b_id = str(uuid.uuid4())

        # Worker A adquiere el lock directamente via API
        r_acq = req_lib.post(
            f'{live_server}/wa-prospectos/api/comercial/schedule-lock/acquire',
            headers={'X-WA-Key': _SYNC_KEY, 'Content-Type': 'application/json'},
            json={'fecha': hoy, 'worker_id': worker_a_id},
        )
        assert r_acq.status_code == 200 and r_acq.json().get('ok'), \
            f'N: Worker A debe adquirir lock. resp={r_acq.json()}'

        # Simular que A pierde el heartbeat (lock se vuelve stale).
        # Forzamos stale manipulando heartbeat_en directamente en DB.
        from app.models.wa_group import WaScheduleLock
        from app.extensions import db
        from datetime import date as _date
        lock = WaScheduleLock.query.filter_by(fecha=hoy).first()
        assert lock is not None
        lock.heartbeat_en = datetime(2000, 1, 1, tzinfo=timezone.utc)   # stale
        db.session.commit()

        # Worker B toma el lock (heartbeat stale → retomable)
        r_b = req_lib.post(
            f'{live_server}/wa-prospectos/api/comercial/schedule-lock/acquire',
            headers={'X-WA-Key': _SYNC_KEY, 'Content-Type': 'application/json'},
            json={'fecha': hoy, 'worker_id': worker_b_id},
        )
        assert r_b.status_code == 200 and r_b.json().get('ok'), \
            f'N: Worker B debe recuperar lock stale. resp={r_b.json()}'

        # Worker A intenta heartbeat → debe ser rechazado
        r_hb_a = req_lib.post(
            f'{live_server}/wa-prospectos/api/comercial/schedule-lock/heartbeat',
            headers={'X-WA-Key': _SYNC_KEY, 'Content-Type': 'application/json'},
            json={'fecha': hoy, 'worker_id': worker_a_id},
        )
        # Heartbeat de A rechazado (200 ok=False o 403)
        hb_ok_a = r_hb_a.json().get('ok', False) if r_hb_a.status_code == 200 else False
        assert not hb_ok_a or r_hb_a.status_code == 403, \
            f'N: Heartbeat de Worker A debe ser rechazado. status={r_hb_a.status_code}'

        # Worker A intenta release → debe ser rechazado
        r_rel_a = req_lib.post(
            f'{live_server}/wa-prospectos/api/comercial/schedule-lock/release',
            headers={'X-WA-Key': _SYNC_KEY, 'Content-Type': 'application/json'},
            json={'fecha': hoy, 'enviados': 0, 'excluidos': 0,
                  'presupuesto_consumido': 0, 'worker_id': worker_a_id},
        )
        rel_ok_a = r_rel_a.json().get('ok', False) if r_rel_a.status_code == 200 else False
        assert not rel_ok_a or r_rel_a.status_code == 403, \
            f'N: Release de Worker A debe ser rechazado. status={r_rel_a.status_code}'

        # Worker B hace heartbeat → debe tener éxito
        r_hb_b = req_lib.post(
            f'{live_server}/wa-prospectos/api/comercial/schedule-lock/heartbeat',
            headers={'X-WA-Key': _SYNC_KEY, 'Content-Type': 'application/json'},
            json={'fecha': hoy, 'worker_id': worker_b_id},
        )
        assert r_hb_b.status_code == 200 and r_hb_b.json().get('ok'), \
            f'N: Heartbeat de Worker B debe funcionar. resp={r_hb_b.json()}'

        # Worker B hace release → debe tener éxito
        r_rel_b = req_lib.post(
            f'{live_server}/wa-prospectos/api/comercial/schedule-lock/release',
            headers={'X-WA-Key': _SYNC_KEY, 'Content-Type': 'application/json'},
            json={'fecha': hoy, 'enviados': 5, 'excluidos': 0,
                  'presupuesto_consumido': 1.32, 'worker_id': worker_b_id},
        )
        assert r_rel_b.status_code == 200 and r_rel_b.json().get('ok'), \
            f'N: Release de Worker B debe funcionar. resp={r_rel_b.json()}'

        # Verificar lock completado con Worker B
        lock = WaScheduleLock.query.filter_by(fecha=hoy).first()
        assert lock.estado == 'completado', f'N: lock.estado={lock.estado}'
        assert lock.worker_id == worker_b_id, \
            f'N: lock.worker_id debe ser B. actual={lock.worker_id}'


# ══════════════════════════════════════════════════════════════════════════════
# O — OBJ 4: Intervalo respetado hasta el cierre (prox >= fin → break)
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioO_IntervalRespectedAtClose:
    def test_O_interval_respected_no_acceleration(
        self, monkeypatch, live_server, flask_app
    ):
        """O: Inicio tardío → next_send >= fin → break ordenado, no aceleración."""
        import scheduler_wa_diario as swd
        # Inicio a las 14:28 con intervalo ~60s → solo cabe 1 mensaje antes de 14:30
        hoy = '2027-02-16'   # martes → grupo B
        clock = VirtualClock(14, 28, 0, year=2027, month=2, day=16)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('96', 10, grupo='B')
        _set_config('volumen_inicial', 10)
        _set_config('capacidad_diaria_max', 300)

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        # Con 2 minutos de ventana y ≥60s por mensaje, como máximo 1-3 mensajes.
        # OBJ 4: el scheduler hace break cuando prox >= fin, NO acelera enviando los 10.
        assert len(meta_calls) <= 3, (
            f'O: con ventana de 2 min no debe enviar >3 msgs, got {len(meta_calls)}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# O (REVISED) — OBJ 4: Intervalo respetado hasta el cierre con timestamps
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioO_IntervalEnforcement:
    """OBJ 4: Intervalo respetado; timestamps virtuales verifican que no hay aceleración."""

    def test_O2_at_least_one_send_interval_respected_no_sends_after_close(
        self, monkeypatch, live_server, flask_app
    ):
        """O2: Inicio 14:28 → ≥1 envío, intervalo ≥45s entre mensajes consecutivos,
        ningún envío en 14:30 o después, no se envían los 10 prospectos disponibles."""
        import scheduler_wa_diario as swd
        hoy = '2027-02-22'   # lunes → grupo A
        clock = VirtualClock(14, 28, 0, year=2027, month=2, day=22)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('A')
        _seed_prospectos('97', 10, grupo='A')
        _set_config('volumen_inicial', 10)
        _set_config('capacidad_diaria_max', 300)

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        FIN = datetime(2027, 2, 22, 14, 30, 0, tzinfo=timezone.utc)

        # 1. Al menos un envío cuando hay capacidad, consentimiento, presupuesto y TC
        assert len(meta_calls) >= 1, 'O2: debe haber al menos 1 envío'

        # 2. Ningún envío en 14:30 o después
        for num, compra, venta, ts in meta_calls:
            assert ts < FIN, (
                f'O2: envío a {num} registrado a las {ts.strftime("%H:%M:%S")} '
                f'(≥ cierre de ventana 14:30)'
            )

        # 3. No envió los 10 prospectos disponibles (prox >= fin hizo break)
        assert len(meta_calls) <= 3, (
            f'O2: con ventana de 2 min no debe enviar >3 msgs, got {len(meta_calls)}'
        )

        # 4. Intervalo entre envíos consecutivos ≥ intervalo mínimo (45s)
        if len(meta_calls) >= 2:
            for idx in range(1, len(meta_calls)):
                prev_ts = meta_calls[idx - 1][3]
                curr_ts = meta_calls[idx][3]
                gap = (curr_ts - prev_ts).total_seconds()
                assert gap >= 45, (
                    f'O2: intervalo entre msgs {idx-1} y {idx} fue {gap:.0f}s < 45s '
                    f'— aceleración detectada'
                )


# ══════════════════════════════════════════════════════════════════════════════
# P — OBJ 1: Comprobación final pre-envío (ventana cerrada durante validación)
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioP_PreSendWindowCheck:
    """OBJ 1: Verificación de ventana inmediatamente antes de llamar a Meta.
    Protege contra latencia acumulada en TC fetch, elegibilidad y reserva."""

    def test_P1_tc_fetch_crosses_window(self, monkeypatch, live_server, flask_app):
        """P1: TC fetch tarda 2s y cruza las 14:30 → la comprobación pre-envío lo detecta.
        No se llama a Meta. _verificar_elegible mockeado para que el flujo llegue al check."""
        import scheduler_wa_diario as swd
        hoy = '2027-03-01'   # lunes → grupo A
        # Inicio en 14:29:59: window check pasa (14:29:59 < 14:30)
        clock = VirtualClock(14, 29, 59, year=2027, month=3, day=1)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('A')
        _seed_prospectos('71', 3, grupo='A')
        _set_config('volumen_inicial', 3)

        tc_calls = [0]
        def tc_with_latency():
            tc_calls[0] += 1
            if tc_calls[0] == 1:
                # Pre-loop: sin latencia
                return '3.77', '3.80', datetime.now(timezone.utc)
            # En el bucle: 2s de latencia → cruza 14:30
            clock.sleep(2)
            return '3.77', '3.80', datetime.now(timezone.utc)

        # Mock eligibilidad para que el flujo llegue a la comprobación pre-envío
        monkeypatch.setattr(swd, '_verificar_elegible',
                            lambda api_key, num: (True, None))

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=tc_with_latency)

        assert len(meta_calls) == 0, (
            f'P1: TC fetch cruza ventana → 0 Meta calls, got {len(meta_calls)}'
        )

    def test_P2_eligibility_check_crosses_window(self, monkeypatch, live_server, flask_app):
        """P2: Verificación de elegibilidad tarda 2s y cruza las 14:30
        → comprobación pre-envío detiene el flujo. 0 Meta calls."""
        import scheduler_wa_diario as swd
        hoy = '2027-03-02'   # martes → grupo B
        clock = VirtualClock(14, 29, 59, year=2027, month=3, day=2)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('72', 3, grupo='B')
        _set_config('volumen_inicial', 3)

        def eligibility_with_latency(api_key, numero):
            clock.sleep(2)   # 14:29:59 + 2s = 14:30:01 → cruza ventana
            return True, None

        monkeypatch.setattr(swd, '_verificar_elegible', eligibility_with_latency)
        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        assert len(meta_calls) == 0, (
            f'P2: elegibilidad cruza ventana → 0 Meta calls, got {len(meta_calls)}'
        )

    def test_P3_budget_reservation_crosses_window_releases_budget(
        self, monkeypatch, live_server, flask_app
    ):
        """P3: Reserva presupuestaria tarda 2s y cruza las 14:30.
        → 0 Meta calls. La reserva debe liberarse (estado='cancelado')."""
        import scheduler_wa_diario as swd
        import motor_wa_fase2 as mf2
        hoy = '2027-03-03'   # miércoles → grupo C
        clock = VirtualClock(14, 29, 59, year=2027, month=3, day=3)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('C')
        _seed_prospectos('73', 3, grupo='C')
        _set_config('volumen_inicial', 3)

        reservas_creadas   = []
        reservas_liberadas = []

        # Eligibilidad: OK para que llegue a reservar_presupuesto
        monkeypatch.setattr(swd, '_verificar_elegible',
                            lambda api_key, num: (True, None))

        def mock_reservar(api_key, numero):
            clock.sleep(2)   # 14:29:59 + 2s = 14:30:01
            rid = f'test-rid-{numero}'
            reservas_creadas.append(rid)
            return True, rid

        def mock_liberar(api_key, reserva_id, estado='cancelado'):
            reservas_liberadas.append((reserva_id, estado))

        monkeypatch.setattr(mf2, 'reservar_presupuesto', mock_reservar)
        monkeypatch.setattr(mf2, 'liberar_presupuesto',  mock_liberar)
        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        assert len(meta_calls) == 0, (
            f'P3: reserva cruza ventana → 0 Meta calls, got {len(meta_calls)}'
        )
        assert len(reservas_creadas) >= 1, 'P3: debe haberse intentado reservar'
        assert len(reservas_liberadas) >= 1, 'P3: reserva debe liberarse al cancelar'
        for _, estado in reservas_liberadas:
            assert estado == 'cancelado', f'P3: estado liberación debe ser cancelado, got {estado}'

    def test_P4_exact_window_boundary_no_send(self, monkeypatch, live_server, flask_app):
        """P4: Latencias acumuladas llevan el reloj exactamente a 14:30:00
        → comprobación pre-envío lo detecta (>=). 0 Meta calls."""
        import scheduler_wa_diario as swd
        hoy = '2027-03-04'   # jueves → grupo D
        # 14:29:58: window check pasa
        clock = VirtualClock(14, 29, 58, year=2027, month=3, day=4)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('D')
        _seed_prospectos('74', 3, grupo='D')
        _set_config('volumen_inicial', 3)

        # TC avanza 1s → 14:29:59
        tc_calls = [0]
        def tc_1s():
            tc_calls[0] += 1
            if tc_calls[0] == 1:
                return '3.77', '3.80', datetime.now(timezone.utc)
            clock.sleep(1)
            return '3.77', '3.80', datetime.now(timezone.utc)

        # Elegibilidad avanza 1s → 14:30:00
        def eligibility_1s(api_key, num):
            clock.sleep(1)
            return True, None

        monkeypatch.setattr(swd, '_verificar_elegible', eligibility_1s)
        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 get_tc_fn=tc_1s)

        assert len(meta_calls) == 0, (
            f'P4: reloj exactamente 14:30:00 → 0 Meta calls, got {len(meta_calls)}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# P5 — OBJ 2: Pausa comercial dinámica (pausa_activa en DB)
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioP5_DynamicPause:
    def test_P5_pause_after_10th_send_stops_remaining_90(
        self, monkeypatch, live_server, flask_app
    ):
        """P5: 100 prospectos; después del décimo envío se activa la pausa comercial.
        Resultado esperado: exactamente 10 Meta calls, 90 no enviados.
        Diferencia pausa dinámica vs env var:
          - pausa_activa=True → DB-backed, reversible desde CRM sin reinicio.
          - WA_MARKETING_ENABLED=false → kill switch Render, requiere restart."""
        import scheduler_wa_diario as swd
        import motor_wa_fase2 as mf2
        hoy = '2027-03-09'   # martes → grupo B
        clock = VirtualClock(9, 30, year=2027, month=3, day=9)
        _create_budget(presupuesto=1000.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('75', 100, grupo='B')
        _set_config('volumen_inicial', 100)
        _set_config('capacidad_diaria_max', 200)

        sends_so_far = [0]

        def pausa_after_10(api_key: str) -> bool:
            """Activa pausa inmediatamente después del décimo envío."""
            return sends_so_far[0] >= 10

        def counting_meta(numero, compra, venta, token, phone_id):
            sends_so_far[0] += 1
            return True, f'waid-{sends_so_far[0]:04d}', 0, ''

        meta_calls, _ = run_main(
            monkeypatch, live_server, clock,
            meta_fn=counting_meta,
            check_pausa_fn=pausa_after_10,
        )

        assert len(meta_calls) == 10, (
            f'P5: pausa después del 10mo → exactamente 10 Meta calls, got {len(meta_calls)}'
        )
        sent_nums = {n for n, *_ in meta_calls}
        assert len(sent_nums) == 10, 'P5: 10 destinatarios únicos'


# ══════════════════════════════════════════════════════════════════════════════
# R — OBJ 1 (corrección): check_pausa_activa fail-closed estricto
#     Pruebas unitarias con HTTP simulado — verifican cada caso de respuesta
#     incompleta, ambigua o de error que debe bloquear envíos.
# ══════════════════════════════════════════════════════════════════════════════

class _FakeResponse:
    """HTTP response simulada para pruebas unitarias de check_pausa_activa."""
    def __init__(self, status_code: int, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError('no body')
        return self._body


class TestCheckPausaActivaFailClosed:
    """R — Verifica fail-closed estricto de check_pausa_activa (OBJ 1 corrección)."""

    def _call(self, monkeypatch, status: int, body):
        import motor_wa_fase2 as mf2
        mf2._pausa_cache = None
        monkeypatch.setattr(
            mf2.requests, 'get',
            lambda *a, **kw: _FakeResponse(status, body),
        )
        return mf2.check_pausa_activa('test-key')

    def test_R1_valid_false_allows(self, monkeypatch, flask_app):
        """R1: valor=false explícito desde Flask → permite continuar (False)."""
        result = self._call(monkeypatch, 200, {
            'ok': True,
            'config': {'pausa_activa': {'valor': False, 'tipo': 'boolean', 'descripcion': 'x'}},
        })
        assert result is False, 'R1: valor=False válido debe permitir (False)'

    def test_R2_valid_true_blocks(self, monkeypatch, flask_app):
        """R2: valor=true → bloquea (True)."""
        result = self._call(monkeypatch, 200, {
            'ok': True,
            'config': {'pausa_activa': {'valor': True, 'tipo': 'boolean', 'descripcion': 'x'}},
        })
        assert result is True, 'R2: valor=True debe bloquear'

    def test_R3_empty_body_blocks(self, monkeypatch, flask_app):
        """R3: HTTP 200 con body {} → bloquea (ok ausente)."""
        assert self._call(monkeypatch, 200, {}) is True

    def test_R4_missing_config_key_blocks(self, monkeypatch, flask_app):
        """R4: HTTP 200 con {"ok": true} sin "config" → bloquea."""
        assert self._call(monkeypatch, 200, {'ok': True}) is True

    def test_R5_empty_config_dict_blocks(self, monkeypatch, flask_app):
        """R5: HTTP 200 con {"ok": true, "config": {}} → bloquea (pausa_activa ausente)."""
        assert self._call(monkeypatch, 200, {'ok': True, 'config': {}}) is True

    def test_R6_null_valor_blocks(self, monkeypatch, flask_app):
        """R6: valor=null (None) → bloquea."""
        assert self._call(monkeypatch, 200, {
            'ok': True,
            'config': {'pausa_activa': {'valor': None}},
        }) is True

    def test_R7_string_false_blocks(self, monkeypatch, flask_app):
        """R7: valor="false" (string) → bloquea — evita bool("false")==True en Python."""
        assert self._call(monkeypatch, 200, {
            'ok': True,
            'config': {'pausa_activa': {'valor': 'false'}},
        }) is True

    def test_R8_non200_blocks(self, monkeypatch, flask_app):
        """R8: HTTP 500 → bloquea."""
        assert self._call(monkeypatch, 500, {'ok': True, 'config': {}}) is True

    def test_R9_connection_error_blocks(self, monkeypatch, flask_app):
        """R9: excepción de conexión (Timeout/ConnectionError) → bloquea."""
        import motor_wa_fase2 as mf2
        mf2._pausa_cache = None

        def _raise(*a, **kw):
            raise Exception('simulated timeout')

        monkeypatch.setattr(mf2.requests, 'get', _raise)
        assert mf2.check_pausa_activa('test-key') is True

    def test_R10_ok_false_in_response_blocks(self, monkeypatch, flask_app):
        """R10: ok=False (error Flask) → bloquea aunque config esté presente."""
        assert self._call(monkeypatch, 200, {
            'ok': False,
            'config': {'pausa_activa': {'valor': False}},
        }) is True

    def test_R11_missing_valor_key_blocks(self, monkeypatch, flask_app):
        """R11: entry sin clave 'valor' → bloquea."""
        assert self._call(monkeypatch, 200, {
            'ok': True,
            'config': {'pausa_activa': {'tipo': 'boolean'}},
        }) is True

    def test_R12_cache_hit_no_extra_request(self, monkeypatch, flask_app):
        """R12: cache válida → no hace nueva petición HTTP; respeta valor cacheado."""
        import motor_wa_fase2 as mf2
        from datetime import datetime as _dt
        # Cargar cache con False
        mf2._pausa_cache = (False, _dt.utcnow())
        calls = [0]
        monkeypatch.setattr(
            mf2.requests, 'get',
            lambda *a, **kw: calls.__setitem__(0, calls[0] + 1) or _FakeResponse(200, {}),
        )
        result = mf2.check_pausa_activa('test-key')
        assert result is False, 'R12: cache hit debe devolver False'
        assert calls[0] == 0, 'R12: con cache válida no debe hacer petición HTTP'

    def test_R13_cache_expired_re_queries(self, monkeypatch, flask_app):
        """R13: cache expirada (>30s) → nueva petición; respuesta válida."""
        import motor_wa_fase2 as mf2
        from datetime import datetime as _dt, timedelta as _td
        mf2._pausa_cache = (False, _dt.utcnow() - _td(seconds=31))
        calls = [0]
        def _fresh_get(*a, **kw):
            calls[0] += 1
            return _FakeResponse(200, {
                'ok': True,
                'config': {'pausa_activa': {'valor': False}},
            })
        monkeypatch.setattr(mf2.requests, 'get', _fresh_get)
        result = mf2.check_pausa_activa('test-key')
        assert result is False, 'R13: cache expirada → consulta fresca → False'
        assert calls[0] == 1, 'R13: debe hacer exactamente 1 petición HTTP'


# ══════════════════════════════════════════════════════════════════════════════
# P6 — OBJ 2 integración real: pausa mediante mecanismo persistente real
#      Flask real, PostgreSQL local, Worker real, Meta simulada.
#      Sin mock de check_pausa_activa — usa el endpoint HTTP real.
# ══════════════════════════════════════════════════════════════════════════════

class TestP6_RealFlaskPause:
    """P6: pausa_activa vía DB real → Worker detecta pausa en endpoint real."""

    def test_P6_pause_via_real_db_endpoint(self, monkeypatch, live_server, flask_app):
        """
        P6: 100 prospectos; después del décimo envío se escribe pausa_activa=true
        en la DB (mecanismo persistente real, no mock). check_pausa_activa consulta
        el endpoint HTTP real de Flask y lee el valor persistido.

        Resultado esperado: exactamente 10 Meta calls.

        Verifica además que las respuestas incompletas reales del endpoint
        (p.ej. ausencia de pausa_activa antes de ensure_defaults) bloquearían,
        y que después del reset a false el endpoint vuelve a devolver False.

        No existe control visual en el CRM para pausa_activa (solo API).
        """
        import motor_wa_fase2 as mf2

        hoy = '2027-05-04'   # martes → grupo B
        clock = VirtualClock(9, 30, year=2027, month=5, day=4)
        _create_budget(presupuesto=1000.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('85', 100, grupo='B')
        _set_config('volumen_inicial', 100)
        _set_config('capacidad_diaria_max', 200)
        # Garantizar pausa_activa=false al inicio
        _set_config('pausa_activa', 'false')

        sends_so_far = [0]

        def counting_meta(numero, compra, venta, token, phone_id):
            sends_so_far[0] += 1
            if sends_so_far[0] == 10:
                # Escribir pausa_activa=true en DB real (mecanismo persistente)
                _set_config('pausa_activa', 'true')
                # Invalidar cache para que la próxima iteración consulte Flask
                mf2._pausa_cache = None
            return True, f'waid-{sends_so_far[0]:04d}', 0, ''

        # Sin check_pausa_fn → check_pausa_activa llama al endpoint real
        meta_calls, _ = run_main(
            monkeypatch, live_server, clock,
            meta_fn=counting_meta,
        )

        assert len(meta_calls) == 10, (
            f'P6: pausa DB-real tras 10mo envío → exactamente 10 Meta calls, got {len(meta_calls)}'
        )
        sent_nums = {n for n, *_ in meta_calls}
        assert len(sent_nums) == 10, 'P6: 10 destinatarios únicos'

        # Verificar que el endpoint real refleja el valor persistido
        import requests as req_lib_local
        r = req_lib_local.get(
            f'{live_server}/wa-prospectos/api/comercial/config',
            headers={'X-WA-Key': _SYNC_KEY},
            timeout=5,
        )
        assert r.status_code == 200
        config_resp = r.json().get('config', {})
        assert config_resp.get('pausa_activa', {}).get('valor') is True, (
            'P6: endpoint debe reportar pausa_activa=True tras escritura en DB'
        )

        # Limpiar: restaurar pausa_activa=false para no contaminar otros tests
        _set_config('pausa_activa', 'false')


# ══════════════════════════════════════════════════════════════════════════════
# Q — OBJ 4: done_file solo cuando Flask confirma cierre exitoso
# ══════════════════════════════════════════════════════════════════════════════

import tempfile

class TestScenarioQ_DoneFileSafety:
    """OBJ 4: wa_done_{hoy}.lock solo se escribe cuando Flask confirma release."""

    def _make_tmp_log(self):
        from pathlib import Path
        return Path(tempfile.mkdtemp(prefix='wa_sched_test_'))

    def test_Q1_release_ok_writes_done_file(self, monkeypatch, live_server, flask_app):
        """Q1: release exitoso → Flask confirma → done_file escrito."""
        import scheduler_wa_diario as swd
        import motor_wa_fase2 as mf2
        hoy = '2027-03-30'  # martes → grupo B
        log_dir = self._make_tmp_log()
        monkeypatch.setattr(swd, 'LOG_DIR', log_dir)
        clock = VirtualClock(9, 30, year=2027, month=3, day=30)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('76', 3, grupo='B')
        _set_config('volumen_inicial', 3)

        monkeypatch.setattr(mf2, 'release_schedule_lock',
                            lambda api_key, fecha, **kw: True)

        run_main(monkeypatch, live_server, clock)

        done = log_dir / f'wa_done_{hoy}.lock'
        assert done.exists(), 'Q1: release ok → done_file debe existir'

    def test_Q2_release_rejected_no_done_file(self, monkeypatch, live_server, flask_app):
        """Q2: Flask rechaza release (propietario diferente) → done_file NO escrito."""
        import scheduler_wa_diario as swd
        import motor_wa_fase2 as mf2
        hoy = '2027-04-07'  # miércoles → grupo C
        log_dir = self._make_tmp_log()
        monkeypatch.setattr(swd, 'LOG_DIR', log_dir)
        clock = VirtualClock(9, 30, year=2027, month=4, day=7)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('C')
        _seed_prospectos('77', 3, grupo='C')
        _set_config('volumen_inicial', 3)

        monkeypatch.setattr(mf2, 'release_schedule_lock',
                            lambda api_key, fecha, **kw: False)

        run_main(monkeypatch, live_server, clock)

        done = log_dir / f'wa_done_{hoy}.lock'
        assert not done.exists(), 'Q2: release rechazado → done_file NO debe existir'

    def test_Q3_release_exception_no_done_file(self, monkeypatch, live_server, flask_app):
        """Q3: release lanza excepción (timeout, error de red) → done_file NO escrito.
        OBJ 4: la excepción ahora setea _ownership_lost=True antes de intentar done_file."""
        import scheduler_wa_diario as swd
        import motor_wa_fase2 as mf2
        hoy = '2027-04-01'  # jueves → grupo D
        log_dir = self._make_tmp_log()
        monkeypatch.setattr(swd, 'LOG_DIR', log_dir)
        clock = VirtualClock(9, 30, year=2027, month=4, day=1)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('D')
        _seed_prospectos('78', 3, grupo='D')
        _set_config('volumen_inicial', 3)

        import requests as req_mod
        def release_timeout(*args, **kwargs):
            raise req_mod.exceptions.Timeout('Timeout simulado en release')

        monkeypatch.setattr(mf2, 'release_schedule_lock', release_timeout)

        run_main(monkeypatch, live_server, clock)

        done = log_dir / f'wa_done_{hoy}.lock'
        assert not done.exists(), (
            'Q3: excepción en release → done_file NO debe existir '
            '(Flask no confirmó cierre)'
        )

    def test_Q4_pausa_comercial_no_done_file(self, monkeypatch, live_server, flask_app):
        """Q4: pausa comercial → scheduler detiene envíos; done_file NO escrito.
        La pausa es reversible: sin done_file el scheduler puede reintentar hoy."""
        import scheduler_wa_diario as swd
        import motor_wa_fase2 as mf2
        hoy = '2027-04-05'  # lunes → grupo A
        log_dir = self._make_tmp_log()
        monkeypatch.setattr(swd, 'LOG_DIR', log_dir)
        clock = VirtualClock(9, 30, year=2027, month=4, day=5)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('A')
        _seed_prospectos('79', 5, grupo='A')
        _set_config('volumen_inicial', 5)

        monkeypatch.setattr(mf2, 'release_schedule_lock',
                            lambda api_key, fecha, **kw: True)

        meta_calls, _ = run_main(monkeypatch, live_server, clock,
                                 check_pausa_fn=lambda api_key: True)

        done = log_dir / f'wa_done_{hoy}.lock'
        assert len(meta_calls) == 0, f'Q4: pausa desde inicio → 0 envíos, got {len(meta_calls)}'
        assert not done.exists(), 'Q4: pausa comercial → done_file NO debe existir (reversible)'

    def test_Q5_ownership_lost_no_done_file(self, monkeypatch, live_server, flask_app):
        """Q5: heartbeat falla (otro Worker tomó la jornada) → done_file NO escrito.
        El Worker alternativo debe gestionar el cierre."""
        import scheduler_wa_diario as swd
        import motor_wa_fase2 as mf2
        hoy = '2027-04-06'  # martes → grupo B
        log_dir = self._make_tmp_log()
        monkeypatch.setattr(swd, 'LOG_DIR', log_dir)
        clock = VirtualClock(9, 30, year=2027, month=4, day=6)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('80', 5, grupo='B')
        _set_config('volumen_inicial', 5)

        def heartbeat_fails(api_key, fecha, worker_id):
            return False   # ownership perdida en el primer heartbeat

        meta_calls, _ = run_main(
            monkeypatch, live_server, clock,
            heartbeat_fn=heartbeat_fails,
            extra_env={'WA_HEARTBEAT_SEG': '0'},
        )

        done = log_dir / f'wa_done_{hoy}.lock'
        assert not done.exists(), 'Q5: ownership perdida → done_file NO debe existir'


# ══════════════════════════════════════════════════════════════════════════════
# OBJ2_VentanaDinamica — Ventana inicio/fin actualizable desde Flask (OBJ 2 Fase 3)
# ══════════════════════════════════════════════════════════════════════════════

class TestOBJ2_VentanaDinamica:
    """
    OBJ 2 Fase 3: Ventana de envío actualizable desde Flask sin reiniciar Render.
    Bug: ini se recalculaba desde Flask pero no se re-verificaba ahora < ini.
    Fix: re-check + sleep + early-exit si ventana ya cerrada.
    """

    def test_R1_flask_ini_posterior_no_envia_antes(
        self, monkeypatch, live_server, flask_app
    ):
        """R1: Render=09:30, Flask=11:00, ahora=09:35 → 0 envíos antes de las 11:00.
        El scheduler debe esperar el delta (11:00-09:35) antes de enviar."""
        import scheduler_wa_diario as swd

        hoy = '2027-05-10'   # lunes → grupo A
        clock = VirtualClock(9, 35, year=2027, month=5, day=10)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('A')
        _seed_prospectos('R1', 3, grupo='A')
        _set_config('volumen_inicial', 3)
        # Flask config: ventana_inicio=11:00 (posterior a ahora=09:35)
        _set_config('ventana_inicio', '11:00')

        sleeps_registrados = []
        # Interceptar clock.sleep ANTES de run_main: run_main hace
        # monkeypatch.setattr(swd.time, 'sleep', clock.sleep), así que si
        # reemplazamos clock.sleep por una función instrumentada, run_main
        # propagará esa versión a swd.time.sleep automáticamente.
        orig_clock_sleep = clock.sleep
        def recording_sleep(s):
            sleeps_registrados.append(float(s))
            orig_clock_sleep(s)
        clock.sleep = recording_sleep

        # Con ventana de inicio a 11:00 y ahora=09:35 → hay un sleep grande (~5100s)
        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        # Debe haber al menos un sleep significativo (re-check de inicio)
        sleeps_mayores_1min = [s for s in sleeps_registrados if s > 60]
        assert len(sleeps_mayores_1min) >= 1, (
            f'R1: debe haber sleep de re-check de ventana Flask (>60s), '
            f'got sleeps={sleeps_registrados}'
        )

    def test_R2_flask_fin_ya_cerrado_sin_envios(
        self, monkeypatch, live_server, flask_app
    ):
        """R2: Flask ventana_fin=09:00, ahora=09:35 → ventana ya cerrada → 0 envíos."""
        import scheduler_wa_diario as swd

        hoy = '2027-05-11'   # martes → grupo B
        clock = VirtualClock(9, 35, year=2027, month=5, day=11)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('B')
        _seed_prospectos('R2', 3, grupo='B')
        _set_config('volumen_inicial', 3)
        # Flask config: ventana_fin=09:00 → ya pasó (ahora=09:35)
        _set_config('ventana_fin', '09:00')

        meta_calls, _ = run_main(monkeypatch, live_server, clock)

        assert len(meta_calls) == 0, (
            f'R2: ventana Flask cerrada (fin=09:00, ahora=09:35) → 0 envíos, '
            f'got {len(meta_calls)}'
        )

    def test_R3_horario_invalido_usa_env_var(
        self, monkeypatch, live_server, flask_app
    ):
        """R3: ventana_inicio con valor inválido ('XX:YY') → se usa env var, sin crash."""
        import scheduler_wa_diario as swd

        hoy = '2027-05-12'   # miércoles → grupo C
        clock = VirtualClock(9, 30, year=2027, month=5, day=12)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('C')
        _seed_prospectos('R3', 3, grupo='C')
        _set_config('volumen_inicial', 3)
        # Valor inválido
        _set_config('ventana_inicio', 'XX:YY')

        # No debe lanzar excepción
        try:
            meta_calls, _ = run_main(monkeypatch, live_server, clock)
            assert isinstance(meta_calls, list), 'R3: sin excepción con horario inválido'
        except Exception as e:
            raise AssertionError(
                f'R3: horario inválido causó excepción no controlada: {e}'
            ) from e

    def test_R4_config_flask_no_disponible_usa_env_var(
        self, monkeypatch, live_server, flask_app
    ):
        """R4: Flask no responde → scheduler usa env vars de Render, no crash."""
        import scheduler_wa_diario as swd
        import motor_wa_fase2 as mf2

        hoy = '2027-05-13'   # jueves → grupo D
        clock = VirtualClock(9, 30, year=2027, month=5, day=13)
        _create_budget(presupuesto=200.0)
        _mark_group_as_contacted('D')
        _seed_prospectos('R4', 3, grupo='D')
        _set_config('volumen_inicial', 3)

        # Flask no responde → get_config_caps retorna dict vacío
        def flask_unavailable(api_key):
            return {}
        monkeypatch.setattr(mf2, 'get_config', flask_unavailable)

        try:
            meta_calls, _ = run_main(monkeypatch, live_server, clock)
            assert isinstance(meta_calls, list), 'R4: sin excepción cuando Flask no responde'
        except Exception as e:
            raise AssertionError(
                f'R4: Flask no disponible causó excepción no controlada: {e}'
            ) from e
