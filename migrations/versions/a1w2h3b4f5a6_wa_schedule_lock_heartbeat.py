"""wa_schedule_lock: add heartbeat_en column

Revision ID: a1w2h3b4f5a6
Revises: z1w2a3c4p5r6
Create Date: 2026-12-22

Agrega columna heartbeat_en a wa_schedule_lock para detectar locks abandonados.
El Worker actualiza este timestamp cada ~5 minutos. Si pasan >10 min sin heartbeat,
otro Worker puede tomar la propiedad del lock (stale lock recovery).
"""
from alembic import op
import sqlalchemy as sa

revision = 'a1w2h3b4f5a6'
down_revision = 'z1w2a3c4p5r6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'wa_schedule_lock',
        sa.Column('heartbeat_en', sa.DateTime(), nullable=True),
    )
    # Backfill: locks existentes en_progreso reciben heartbeat = iniciado_en
    op.execute(
        "UPDATE wa_schedule_lock SET heartbeat_en = iniciado_en "
        "WHERE estado = 'en_progreso' AND heartbeat_en IS NULL"
    )


def downgrade():
    op.drop_column('wa_schedule_lock', 'heartbeat_en')
