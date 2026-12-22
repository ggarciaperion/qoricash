"""Add contact info fields to campana_comunicaciones

Revision ID: ci1n2f3o4c5o6
Revises: r1u2c3c4o5m6
Create Date: 2026-12-18

Columnas agregadas a campana_comunicaciones:
  nombre_contacto VARCHAR(150)  — nombre del contacto en la empresa
  cargo           VARCHAR(100)  — cargo/puesto del contacto
  email_dest      VARCHAR(200)  — email completo del destinatario (restringido a Master/Operador)
  telefono        VARCHAR(30)   — teléfono principal
  telefono_alt    VARCHAR(30)   — teléfono alternativo
  provincia       VARCHAR(100)  — provincia/ciudad del prospecto

Notas:
  - Todos nullable — histórico anterior a esta migración no tiene estos datos.
  - email_dest: el backend Flask solo lo expone en la API a roles Master/Operador.
  - Migración idempotente: usa inspector para verificar existencia antes de agregar.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision      = 'ci1n2f3o4c5o6'
down_revision = 'r1u2c3c4o5m6'
branch_labels = None
depends_on    = None

_NEW_COLS = [
    ('nombre_contacto', sa.String(150)),
    ('cargo',           sa.String(100)),
    ('email_dest',      sa.String(200)),
    ('telefono',        sa.String(30)),
    ('telefono_alt',    sa.String(30)),
    ('provincia',       sa.String(100)),
]


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if 'campana_comunicaciones' not in inspector.get_table_names():
        return
    existing = {c['name'] for c in inspector.get_columns('campana_comunicaciones')}
    for col_name, col_type in _NEW_COLS:
        if col_name not in existing:
            op.add_column(
                'campana_comunicaciones',
                sa.Column(col_name, col_type, nullable=True),
            )


def downgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if 'campana_comunicaciones' not in inspector.get_table_names():
        return
    existing = {c['name'] for c in inspector.get_columns('campana_comunicaciones')}
    for col_name, _ in _NEW_COLS:
        if col_name in existing:
            op.drop_column('campana_comunicaciones', col_name)
