"""
Migración: añade campos de oficina de marketing a content_proposals.

Nuevos campos:
  - objetivo_metrica   VARCHAR(30)  — guardado|compartido|comentario|clic
  - hipotesis_editorial TEXT

Ejecutar en Render una vez tras desplegar feature/oficina-marketing:
    python3 add_bandeja_fields.py

Idempotente: comprueba si la columna existe antes de añadirla.
Funciona en PostgreSQL (producción Render) y SQLite (desarrollo).
"""
import os, sys

DATABASE_URL = os.environ.get('DATABASE_URL', '')
if not DATABASE_URL:
    print('ERROR: Define DATABASE_URL en el entorno'); sys.exit(1)

if DATABASE_URL.startswith('postgres://'):
    DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://', 1)

from sqlalchemy import create_engine, text, inspect

engine = create_engine(DATABASE_URL)

# Columnas a añadir: (nombre, definición DDL)
COLUMNS = [
    ('objetivo_metrica',    'VARCHAR(30)'),
    ('hipotesis_editorial', 'TEXT'),
]

with engine.connect() as conn:
    # Inspect existing columns (works for both PostgreSQL and SQLite)
    insp     = inspect(engine)
    existing = {c['name'] for c in insp.get_columns('content_proposals')}

    for col_name, col_type in COLUMNS:
        if col_name in existing:
            print(f'SKIP (ya existe): {col_name}')
            continue
        try:
            conn.execute(text(
                f'ALTER TABLE content_proposals ADD COLUMN {col_name} {col_type}'
            ))
            conn.commit()
            print(f'OK: añadida columna {col_name} {col_type}')
        except Exception as e:
            print(f'ERROR en {col_name}: {e}')

print('Migración completada.')
