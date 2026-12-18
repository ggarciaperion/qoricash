"""Add ruc column to campana_comunicaciones

Revision ID: r1u2c3c4o5m6
Revises: z9merge_all_heads
Create Date: 2026-12-17

Adds ruc (VARCHAR 20, nullable, indexed) to campana_comunicaciones so the
worker's RUC can be stored and used for empresas_unicas calculation in the
dashboard (replaces the inaccurate COUNT DISTINCT worker_item_id proxy).
"""
from alembic import op
import sqlalchemy as sa

revision = 'r1u2c3c4o5m6'
down_revision = 'z9merge_all_heads'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('campana_comunicaciones', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ruc', sa.String(length=20), nullable=True))
        batch_op.create_index('ix_campana_comunicaciones_ruc', ['ruc'], unique=False)


def downgrade():
    with op.batch_alter_table('campana_comunicaciones', schema=None) as batch_op:
        batch_op.drop_index('ix_campana_comunicaciones_ruc')
        batch_op.drop_column('ruc')
