"""
Migración: añade campos de oficina de marketing a content_proposals.

Nuevos campos:
  - objetivo_metrica   VARCHAR(30)  — guardado|compartido|comentario|clic
  - hipotesis_editorial TEXT

Ejecutar en Render una vez tras desplegar feature/oficina-marketing:
    python3 add_bandeja_fields.py

Idempotente: usa ALTER TABLE IF NOT EXISTS o captura DuplicateColumn.
"""
import os, sys

DATABASE_URL = os.environ.get('DATABASE_URL', '')
if not DATABASE_URL:
    print('ERROR: Define DATABASE_URL en el entorno'); sys.exit(1)

if DATABASE_URL.startswith('postgres://'):
    DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://', 1)

from sqlalchemy import create_engine, text

engine = create_engine(DATABASE_URL)

STMTS = [
    "ALTER TABLE content_proposals ADD COLUMN IF NOT EXISTS objetivo_metrica VARCHAR(30)",
    "ALTER TABLE content_proposals ADD COLUMN IF NOT EXISTS hipotesis_editorial TEXT",
]

with engine.connect() as conn:
    for sql in STMTS:
        try:
            conn.execute(text(sql))
            conn.commit()
            print(f'OK: {sql}')
        except Exception as e:
            print(f'SKIP ({e}): {sql}')

print('Migración completada.')
