"""Estudio Creativo Fase 1C: contexto_visual en creative_projects

Revision ID: g1c2f3a4s5e6
Revises: f1b2e3s4t5u6
Create Date: 2026-11-27

Changes:
- Add column creative_projects.contexto_visual (JSON) — continuidad visual entre escenas
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = 'g1c2f3a4s5e6'
down_revision = 'f1b2e3s4t5u6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('creative_projects') as batch_op:
        batch_op.add_column(
            sa.Column('contexto_visual', sa.JSON(), nullable=True, server_default='{}')
        )


def downgrade():
    with op.batch_alter_table('creative_projects') as batch_op:
        batch_op.drop_column('contexto_visual')
