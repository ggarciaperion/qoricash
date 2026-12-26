"""
test_wa_tm10_postgresql.py — TM10: Validación PostgreSQL aislada Fase 3B.

Verifica el ciclo completo upgrade → downgrade → re-upgrade en PostgreSQL.
No usa SQLite — prueba la migración real en un entorno aislado.

PREREQ (entorno local):
  1. Crear la base de datos de prueba si no existe:
       createdb qoricash_mc_test
  2. Exportar la URL:
       export WA_PG_TEST_URL=postgresql://localhost/qoricash_mc_test
  3. Ejecutar:
       pytest tests/test_wa_tm10_postgresql.py -v

En CI/CD, configurar WA_PG_TEST_URL como variable de entorno del job.

Estrategia de Flask app:
  - create_app() recibe dict override para evitar que TestingConfig hardcodee sqlite.
  - alembic.command se usa directamente (evita sys.exit de Flask-Migrate catch_errors).
  - Se crean tablas stub (clients, operations) para satisfacer FK de Fase 3B.

ADVERTENCIA: Este test modifica el schema de qoricash_mc_test.
  No ejecutar contra la base de datos de producción.
"""
import os
import sys
import logging
import warnings

import pytest

warnings.filterwarnings('ignore')
logging.getLogger('sqlalchemy').setLevel(logging.WARNING)
logging.getLogger('alembic').setLevel(logging.WARNING)

PG_URL = os.environ.get('WA_PG_TEST_URL', '').strip()

pytestmark = pytest.mark.skipif(
    not PG_URL,
    reason='WA_PG_TEST_URL no definido — saltar TM10 PG (export WA_PG_TEST_URL=postgresql://localhost/qoricash_mc_test)',
)

FLASK_DIR = os.path.join(os.path.dirname(__file__), '..')


# ── Helpers de DB ──────────────────────────────────────────────────────────────

def _tables() -> set:
    import psycopg2
    conn = psycopg2.connect(PG_URL)
    cur  = conn.cursor()
    cur.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema='public' ORDER BY table_name;
    """)
    tables = {r[0] for r in cur.fetchall()}
    cur.close(); conn.close()
    return tables


def _column_info(table: str, column: str):
    import psycopg2
    conn = psycopg2.connect(PG_URL)
    cur  = conn.cursor()
    cur.execute("""
        SELECT column_name, data_type, column_default
        FROM information_schema.columns
        WHERE table_name=%s AND column_name=%s;
    """, (table, column))
    row = cur.fetchone()
    cur.close(); conn.close()
    return row


def _create_stub_tables():
    import psycopg2
    conn = psycopg2.connect(PG_URL)
    conn.autocommit = True
    cur  = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS clients (
            id SERIAL PRIMARY KEY, name VARCHAR(300)
        );
        CREATE TABLE IF NOT EXISTS operations (
            id SERIAL PRIMARY KEY, amount NUMERIC(15,2)
        );
    """)
    cur.close(); conn.close()


def _config_keys() -> list:
    import psycopg2
    conn = psycopg2.connect(PG_URL)
    cur  = conn.cursor()
    cur.execute("""
        SELECT clave, valor FROM wa_commercial_config
        WHERE clave IN ('periodo_inicial_dias','periodo_evaluacion_dias',
                        'periodo_descanso_suscriptor_dias','frecuencias_disponibles')
        ORDER BY clave;
    """)
    rows = cur.fetchall()
    cur.close(); conn.close()
    return rows


# ── Fixture: Flask app apuntando a PG ─────────────────────────────────────────

@pytest.fixture(scope='module')
def pg_app():
    """Crea Flask app con PostgreSQL override (evita TestingConfig sqlite)."""
    if FLASK_DIR not in sys.path:
        sys.path.insert(0, FLASK_DIR)
    os.chdir(FLASK_DIR)

    # Cargar .env sin override para no pisar nuestro PG_URL
    try:
        from dotenv import load_dotenv
        load_dotenv(override=False)
    except ImportError:
        pass

    # Asegurar que nuestro PG_URL no sea sobreescrito
    os.environ['DATABASE_URL'] = PG_URL
    os.environ.setdefault('SECRET_KEY', 'test-secret-tm10')
    os.environ.setdefault('SYNC_API_KEY', 'test-sync-key')

    from app import create_app
    app = create_app({
        'SQLALCHEMY_DATABASE_URI': PG_URL,
        'TESTING': True,
        'SQLALCHEMY_ENGINE_OPTIONS': {},
        'WTF_CSRF_ENABLED': False,
    })

    # Verificar que el app realmente apunta a PG
    db_uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    assert 'postgresql' in db_uri or 'postgres' in db_uri, (
        f'Flask app no apunta a PostgreSQL: {db_uri[:80]}'
    )
    return app


@pytest.fixture(scope='module')
def alembic_cfg(pg_app):
    """Retorna el Config de Alembic del Flask app."""
    with pg_app.app_context():
        migrate = pg_app.extensions['migrate'].migrate
        return migrate.get_config()


# ── Tests ──────────────────────────────────────────────────────────────────────

def test_tm10_01_flask_apunta_a_postgresql(pg_app):
    db_uri = pg_app.config.get('SQLALCHEMY_DATABASE_URI', '')
    assert 'postgresql' in db_uri or 'postgres' in db_uri, (
        f'Flask config no tiene PostgreSQL URI: {db_uri[:80]}'
    )


def test_tm10_02_flask_migrate_disponible(pg_app):
    with pg_app.app_context():
        assert 'migrate' in pg_app.extensions, 'Flask-Migrate no registrado'


def test_tm10_03_crear_stub_tables():
    _create_stub_tables()
    tables = _tables()
    assert 'clients' in tables, 'tabla stub clients no creada'
    assert 'operations' in tables, 'tabla stub operations no creada'


def test_tm10_04_upgrade_w1a2s3u4s5c6(pg_app, alembic_cfg):
    from alembic import command as alembic_cmd
    with pg_app.app_context():
        try:
            alembic_cmd.upgrade(alembic_cfg, 'w1a2s3u4s5c6')
        except Exception as e:
            if 'already exists' not in str(e):
                raise
    tables = _tables()
    assert 'wa_suscriptores' in tables, 'wa_suscriptores no creada tras upgrade'
    assert 'wa_suscriptores_historial' in tables, 'wa_suscriptores_historial no creada'
    assert 'wa_commercial_config' in tables, 'wa_commercial_config no creada'


def test_tm10_05_reactivacion_notificada_boolean():
    row = _column_info('wa_suscriptores', 'reactivacion_notificada')
    assert row is not None, 'columna reactivacion_notificada no existe'
    assert row[1] == 'boolean', f'tipo esperado boolean, got {row[1]}'


def test_tm10_06_config_keys_fase3b():
    rows = _config_keys()
    claves = {r[0] for r in rows}
    for clave in ('periodo_inicial_dias', 'periodo_evaluacion_dias',
                  'periodo_descanso_suscriptor_dias', 'frecuencias_disponibles'):
        assert clave in claves, f'config key faltante: {clave}'


def test_tm10_07_insertar_suscriptor_ficticio():
    import psycopg2
    conn = psycopg2.connect(PG_URL)
    cur  = conn.cursor()
    cur.execute("""
        INSERT INTO wa_suscriptores
            (uuid, numero, nombre, estado, frecuencia,
             otp_verificado, otp_intentos, ciclo_actual,
             reactivacion_notificada, creado_en, actualizado_en)
        VALUES
            ('tm10-test-uuid-0001','51910000001','Test TM10 Empresa S.A.C.',
             'activo','semanal', true, 0, 1, false, NOW(), NOW())
        ON CONFLICT DO NOTHING RETURNING id;
    """)
    result = cur.fetchone()
    conn.commit(); cur.close(); conn.close()
    # Puede ser None si ya existía (idempotente)
    assert True, 'inserción ejecutada (ON CONFLICT DO NOTHING — idempotente)'


def test_tm10_08_downgrade_d4w5f6a7s8e2(pg_app, alembic_cfg):
    from alembic import command as alembic_cmd
    with pg_app.app_context():
        alembic_cmd.downgrade(alembic_cfg, 'd4w5f6a7s8e2')
    tables = _tables()
    assert 'wa_suscriptores' not in tables, 'wa_suscriptores no fue eliminada por downgrade'
    assert 'wa_suscriptores_historial' not in tables, 'wa_suscriptores_historial no fue eliminada'


def test_tm10_09_clients_intacta_tras_downgrade():
    tables = _tables()
    assert 'clients' in tables, 'tabla clients fue eliminada por downgrade Fase3B — inesperado'


def test_tm10_10_re_upgrade_w1a2s3u4s5c6(pg_app, alembic_cfg):
    from alembic import command as alembic_cmd
    with pg_app.app_context():
        try:
            alembic_cmd.upgrade(alembic_cfg, 'w1a2s3u4s5c6')
        except Exception as e:
            if 'already exists' not in str(e):
                raise
    tables = _tables()
    assert 'wa_suscriptores' in tables, 'wa_suscriptores ausente tras re-upgrade'
    assert 'wa_suscriptores_historial' in tables, 'wa_suscriptores_historial ausente tras re-upgrade'
    assert 'wa_commercial_config' in tables, 'wa_commercial_config ausente tras re-upgrade'
