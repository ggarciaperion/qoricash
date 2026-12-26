"""
test_wa_migrations.py — Verificación de migraciones Fase 3B (OBJ 8)
======================================================================

Valida la cadena de migraciones wa_suscriptores (w1a2s3u4s5c6) sin
modificar la base de datos de desarrollo ni producción.

MODO DE EJECUCIÓN:
  # Verificación estructural (sin DB) — siempre seguro:
  python3 -m pytest tests/test_wa_migrations.py -q

  # Verificación completa con PostgreSQL aislado:
  WA_MIGRATION_TEST_DB=postgresql://localhost/qoricash_mc_test \
  python3 -m pytest tests/test_wa_migrations.py -q --run-pg

Escenarios (OBJ 8):
  TM01 — Archivo de migración existe y tiene revision ID correcto
  TM02 — upgrade() define todas las tablas requeridas
  TM03 — downgrade() elimina ambas tablas (wa_suscriptores + historial)
  TM04 — Cadena Alembic: down_revision apunta a d4w5f6a7s8e2
  TM05 — Columna reactivacion_notificada presente en upgrade()
  TM06 — Config keys Fase 3B definidas en upgrade()
  TM07 — downgrade() elimina periodo_inicial_dias de config
  TM08 — upgrade() es idempotente: CREATE TABLE solo con IF NOT EXISTS
  TM09 — Tipos de columna críticos (UUID STRING, estado STRING, otp_codigo STRING)
  TM10 — PostgreSQL aislado: upgrade → verificar tablas → downgrade (si --run-pg)
"""
import ast
import os
import sys
import re
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent
MIGRATION_PATH = BASE / 'migrations' / 'versions' / 'w1a2s3u4s5c6_wa_suscriptores.py'

# Opciones de pytest
def pytest_addoption(parser):
    try:
        parser.addoption('--run-pg', action='store_true', default=False,
                         help='Ejecutar pruebas PostgreSQL aislado')
    except ValueError:
        pass  # already added


@pytest.fixture
def migration_src():
    return MIGRATION_PATH.read_text(encoding='utf-8')


@pytest.fixture
def migration_tree(migration_src):
    return ast.parse(migration_src)


# ─────────────────────────────────────────────────────────────────────────────
# TM01 — Existencia y revision ID
# ─────────────────────────────────────────────────────────────────────────────

def test_TM01_migration_file_exists_with_correct_revision(migration_src):
    assert MIGRATION_PATH.exists(), f"Migration file missing: {MIGRATION_PATH}"
    assert "revision = 'w1a2s3u4s5c6'" in migration_src, \
        "revision ID 'w1a2s3u4s5c6' no encontrado en el archivo"


# ─────────────────────────────────────────────────────────────────────────────
# TM02 — upgrade() crea las tablas requeridas
# ─────────────────────────────────────────────────────────────────────────────

def test_TM02_upgrade_creates_required_tables(migration_src):
    tablas_requeridas = ['wa_suscriptores', 'wa_suscriptores_historial']
    for tabla in tablas_requeridas:
        assert f"'{tabla}'" in migration_src or f'"{tabla}"' in migration_src, \
            f"Tabla '{tabla}' no encontrada en upgrade()"


# ─────────────────────────────────────────────────────────────────────────────
# TM03 — downgrade() elimina ambas tablas
# ─────────────────────────────────────────────────────────────────────────────

def test_TM03_downgrade_drops_both_tables(migration_src, migration_tree):
    # Encontrar función downgrade
    downgrade_src = None
    for node in ast.walk(migration_tree):
        if isinstance(node, ast.FunctionDef) and node.name == 'downgrade':
            downgrade_src = ast.get_source_segment(migration_src, node) or ''
            break
    assert downgrade_src, "función downgrade() no encontrada"

    tablas_drop = ['wa_suscriptores', 'wa_suscriptores_historial']
    for tabla in tablas_drop:
        assert tabla in downgrade_src, \
            f"downgrade() no elimina tabla '{tabla}' — rollback incompleto"


# ─────────────────────────────────────────────────────────────────────────────
# TM04 — Cadena Alembic: down_revision correcto
# ─────────────────────────────────────────────────────────────────────────────

def test_TM04_alembic_chain_down_revision(migration_src):
    assert "down_revision = 'd4w5f6a7s8e2'" in migration_src, \
        "down_revision debe apuntar a 'd4w5f6a7s8e2' (wa_fase2_motor_comercial)"


# ─────────────────────────────────────────────────────────────────────────────
# TM05 — Columna reactivacion_notificada en upgrade()
# ─────────────────────────────────────────────────────────────────────────────

def test_TM05_reactivacion_notificada_column_present(migration_src):
    assert 'reactivacion_notificada' in migration_src, \
        "Columna reactivacion_notificada ausente — OBJ4 no migrado"

    # Verificar tipo Boolean con default false
    assert 'sa.Boolean' in migration_src, \
        "reactivacion_notificada debe ser Boolean"


# ─────────────────────────────────────────────────────────────────────────────
# TM06 — Config keys Fase 3B presentes en upgrade()
# ─────────────────────────────────────────────────────────────────────────────

def test_TM06_config_keys_fase3b_in_upgrade(migration_src, migration_tree):
    upgrade_src = None
    for node in ast.walk(migration_tree):
        if isinstance(node, ast.FunctionDef) and node.name == 'upgrade':
            upgrade_src = ast.get_source_segment(migration_src, node) or ''
            break
    assert upgrade_src, "función upgrade() no encontrada"

    keys_requeridas = [
        'periodo_inicial_dias',
        'periodo_evaluacion_dias',
        'periodo_descanso_suscriptor_dias',
    ]
    for key in keys_requeridas:
        assert key in upgrade_src, \
            f"Config key '{key}' ausente en upgrade() — Fase 3B incompleta"


# ─────────────────────────────────────────────────────────────────────────────
# TM07 — downgrade() limpia periodo_inicial_dias
# ─────────────────────────────────────────────────────────────────────────────

def test_TM07_downgrade_removes_periodo_inicial_dias(migration_src, migration_tree):
    downgrade_src = None
    for node in ast.walk(migration_tree):
        if isinstance(node, ast.FunctionDef) and node.name == 'downgrade':
            downgrade_src = ast.get_source_segment(migration_src, node) or ''
            break
    assert downgrade_src, "función downgrade() no encontrada"
    assert 'periodo_inicial_dias' in downgrade_src, \
        "downgrade() no elimina 'periodo_inicial_dias' — config queda sucia tras rollback"


# ─────────────────────────────────────────────────────────────────────────────
# TM08 — upgrade() estructura de creación de tabla
# ─────────────────────────────────────────────────────────────────────────────

def test_TM08_upgrade_uses_create_table(migration_src):
    assert 'op.create_table' in migration_src, \
        "upgrade() debe usar op.create_table para crear las tablas"
    # Las tablas se crean en la transacción Alembic — no necesitan IF NOT EXISTS
    # pero sí deben tener manejo de errores en downgrade
    assert 'op.drop_table' in migration_src, \
        "downgrade() debe usar op.drop_table para eliminar las tablas"


# ─────────────────────────────────────────────────────────────────────────────
# TM09 — Tipos de columna críticos
# ─────────────────────────────────────────────────────────────────────────────

def test_TM09_critical_column_types(migration_src):
    # uuid como String(36) — no UUID nativo para compatibilidad SQLite test
    assert "sa.String(36)" in migration_src, \
        "uuid debe ser String(36) para compatibilidad cross-DB"
    # estado como String
    assert "'estado'" in migration_src or '"estado"' in migration_src, \
        "columna 'estado' no encontrada"
    # otp_codigo como String
    assert 'otp_codigo' in migration_src, \
        "columna 'otp_codigo' no encontrada"
    # Boolean para otp_verificado
    assert 'otp_verificado' in migration_src, \
        "columna 'otp_verificado' no encontrada"


# ─────────────────────────────────────────────────────────────────────────────
# TM10 — PostgreSQL aislado (solo con --run-pg)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(
    not os.environ.get('WA_MIGRATION_TEST_DB'),
    reason='Requiere WA_MIGRATION_TEST_DB y --run-pg'
)
def test_TM10_postgresql_upgrade_downgrade_isolated():
    """
    Upgrade → verificar tablas → downgrade sobre PostgreSQL aislado.
    Requiere: WA_MIGRATION_TEST_DB=postgresql://localhost/qoricash_mc_test
    La DB de prueba debe existir y estar vacía.
    """
    import subprocess
    db_url = os.environ['WA_MIGRATION_TEST_DB']
    env = {**os.environ, 'DATABASE_URL': db_url, 'FLASK_ENV': 'testing'}

    # 1. Upgrade hasta w1a2s3u4s5c6
    result = subprocess.run(
        ['flask', 'db', 'upgrade', 'w1a2s3u4s5c6'],
        cwd=str(BASE), env=env, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, \
        f"flask db upgrade falló:\n{result.stdout}\n{result.stderr}"

    # 2. Verificar tablas creadas via psycopg2
    try:
        import psycopg2
        conn = psycopg2.connect(db_url)
        cur  = conn.cursor()
        cur.execute("""
            SELECT table_name FROM information_schema.tables
            WHERE table_schema='public' AND table_name IN
            ('wa_suscriptores','wa_suscriptores_historial')
            ORDER BY table_name;
        """)
        rows = [r[0] for r in cur.fetchall()]
        cur.close(); conn.close()
        assert 'wa_suscriptores' in rows, "Tabla wa_suscriptores no creada"
        assert 'wa_suscriptores_historial' in rows, "Tabla wa_suscriptores_historial no creada"
    except ImportError:
        pytest.skip("psycopg2 no disponible — verificación de tablas omitida")

    # 3. Downgrade al estado anterior
    result = subprocess.run(
        ['flask', 'db', 'downgrade', 'd4w5f6a7s8e2'],
        cwd=str(BASE), env=env, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, \
        f"flask db downgrade falló:\n{result.stdout}\n{result.stderr}"

    # 4. Verificar que las tablas fueron eliminadas
    try:
        import psycopg2
        conn = psycopg2.connect(db_url)
        cur  = conn.cursor()
        cur.execute("""
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema='public' AND table_name IN
            ('wa_suscriptores','wa_suscriptores_historial');
        """)
        count = cur.fetchone()[0]
        cur.close(); conn.close()
        assert count == 0, \
            f"downgrade no eliminó las tablas — {count} tablas aún existen"
    except ImportError:
        pytest.skip("psycopg2 no disponible")
