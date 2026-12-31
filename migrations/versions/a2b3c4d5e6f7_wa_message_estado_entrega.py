"""wa_messages: add estado_entrega column

Revision ID: a2b3c4d5e6f7
Revises: z9merge_all_heads
Create Date: 2026-12-29

Additive migration — adds estado_entrega to wa_messages.
No data loss. Rows without wa_id will have empty estado_entrega.
"""
from alembic import op
import sqlalchemy as sa

revision = 'a2b3c4d5e6f7'
down_revision = 'z9merge_all_heads'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('wa_messages', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('estado_entrega', sa.String(20), nullable=True, server_default='')
        )
        batch_op.add_column(
            sa.Column('client_msg_id', sa.String(64), nullable=True, server_default='')
        )


def downgrade():
    with op.batch_alter_table('wa_messages', schema=None) as batch_op:
        batch_op.drop_column('client_msg_id')
        batch_op.drop_column('estado_entrega')
