"""WA Fase 1 — protecciones comerciales y diagnóstico de errores Meta

Revision ID: a1w2f3a4s5e1
Revises: z1w2a3c4p5r6
Create Date: 2026-12-22

Cambios aditivos — no eliminan ni modifican columnas existentes.

wa_prospectos_base:
  + opt_out_wa    BOOLEAN NOT NULL DEFAULT false   baja canal WA
  + opt_out_at    TIMESTAMP NULL                   cuándo pidió la baja
  + no_contactar  BOOLEAN NOT NULL DEFAULT false   baja global todos los canales

wa_campana_prospectos:
  + meta_error_code  INTEGER NULL   código de error Meta (webhook errors[0].code)
  + retry_eligible   BOOLEAN NULL   True=transitorio, False=permanente, NULL=incierto
"""
from alembic import op
import sqlalchemy as sa

revision = 'a1w2f3a4s5e1'
down_revision = 'z1w2a3c4p5r6'
branch_labels = None
depends_on = None


def upgrade():
    # ── wa_prospectos_base ────────────────────────────────────────────────────
    with op.batch_alter_table('wa_prospectos_base') as batch_op:
        batch_op.add_column(
            sa.Column('opt_out_wa', sa.Boolean(), nullable=False,
                      server_default=sa.text('false'))
        )
        batch_op.add_column(
            sa.Column('opt_out_at', sa.DateTime(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('no_contactar', sa.Boolean(), nullable=False,
                      server_default=sa.text('false'))
        )

    # ── wa_campana_prospectos ─────────────────────────────────────────────────
    with op.batch_alter_table('wa_campana_prospectos') as batch_op:
        batch_op.add_column(
            sa.Column('meta_error_code', sa.Integer(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('retry_eligible', sa.Boolean(), nullable=True)
        )


def downgrade():
    with op.batch_alter_table('wa_campana_prospectos') as batch_op:
        batch_op.drop_column('retry_eligible')
        batch_op.drop_column('meta_error_code')

    with op.batch_alter_table('wa_prospectos_base') as batch_op:
        batch_op.drop_column('no_contactar')
        batch_op.drop_column('opt_out_at')
        batch_op.drop_column('opt_out_wa')
