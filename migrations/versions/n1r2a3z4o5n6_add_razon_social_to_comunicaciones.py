"""Add razon_social to campana_comunicaciones

Revision ID: n1r2a3z4o5n6
Revises: ce1a2m3p4a5n6
Create Date: 2026-12-16

Cambios:
  - campana_comunicaciones: agrega razon_social para mostrar nombre de empresa en Prospectos view
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = 'n1r2a3z4o5n6'
down_revision = 'ce1a2m3p4a5n6'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if 'campana_comunicaciones' not in inspector.get_table_names():
        return
    cols = [c['name'] for c in inspector.get_columns('campana_comunicaciones')]
    if 'razon_social' not in cols:
        op.add_column(
            'campana_comunicaciones',
            sa.Column('razon_social', sa.String(200), nullable=True),
        )


def downgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if 'campana_comunicaciones' not in inspector.get_table_names():
        return
    cols = [c['name'] for c in inspector.get_columns('campana_comunicaciones')]
    if 'razon_social' in cols:
        op.drop_column('campana_comunicaciones', 'razon_social')
