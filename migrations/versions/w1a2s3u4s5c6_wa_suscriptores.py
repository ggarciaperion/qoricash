"""WA Fase 3B — Tabla de suscriptores y historial de ciclo de vida

Revision ID: w1a2s3u4s5c6
Revises: d4w5f6a7s8e2
Create Date: 2026-12-24

Crea:
  - wa_suscriptores          — Suscriptores WA con ciclo de vida comercial
  - wa_suscriptores_historial — Historial de transiciones de estado
  - Config Fase 3B keys en wa_commercial_config (si no existen)

Cambios OBJ1/OBJ4 (Cierre Comercial):
  - wa_suscriptores.reactivacion_notificada BOOLEAN (OBJ4 — un contacto por ciclo)
  - Config keys: periodo_inicial_dias=30 (OBJ1 — ciclo inicial sin operación)
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'w1a2s3u4s5c6'
down_revision = 'd4w5f6a7s8e2'
branch_labels = None
depends_on = None


def upgrade():
    # ── wa_suscriptores ───────────────────────────────────────────────────────
    op.create_table(
        'wa_suscriptores',
        sa.Column('id',           sa.Integer(),    nullable=False),
        sa.Column('uuid',         sa.String(36),   nullable=False),

        # Identificación
        sa.Column('numero',       sa.String(15),   nullable=False),
        sa.Column('nombre',       sa.String(300),  nullable=True),
        sa.Column('email',        sa.String(255),  nullable=True),
        sa.Column('ruc',          sa.String(15),   nullable=True),
        sa.Column('dni',          sa.String(12),   nullable=True),

        # Vínculos
        sa.Column('prospecto_id', sa.Integer(),    nullable=True),
        sa.Column('client_id',    sa.Integer(),    nullable=True),
        sa.Column('operation_id', sa.Integer(),    nullable=True),

        # Estado del ciclo
        sa.Column('estado',       sa.String(50),   nullable=False, server_default='pendiente_verificacion'),
        sa.Column('frecuencia',   sa.String(30),   nullable=False, server_default='semanal'),

        # OTP
        sa.Column('otp_codigo',        sa.String(10), nullable=True),
        sa.Column('otp_expira_en',     sa.DateTime(),  nullable=True),
        sa.Column('otp_verificado',    sa.Boolean(),   nullable=False, server_default=sa.text('false')),
        # OTP hardening
        sa.Column('otp_intentos',     sa.Integer(),   nullable=False, server_default='0'),
        sa.Column('otp_ultimo_envio', sa.DateTime(),  nullable=True),

        # Consentimiento
        sa.Column('version_texto',         sa.String(50), nullable=True),
        sa.Column('fecha_consentimiento',  sa.DateTime(), nullable=True),
        sa.Column('ip_consentimiento',     sa.String(45), nullable=True),

        # Ciclo comercial
        sa.Column('ciclo_actual',   sa.Integer(), nullable=False, server_default='0'),
        sa.Column('ciclo_inicio_en', sa.DateTime(), nullable=True),
        sa.Column('ciclo_vence_en',  sa.DateTime(), nullable=True),
        sa.Column('descanso_hasta',  sa.DateTime(), nullable=True),
        sa.Column('reactivaciones',  sa.Integer(), nullable=False, server_default='0'),

        # Control de envíos
        sa.Column('ultimo_envio',    sa.DateTime(), nullable=True),
        sa.Column('total_enviados',  sa.Integer(),  nullable=False, server_default='0'),

        # Reactivación comercial (OBJ 4) — un único contacto por ciclo pendiente_reactivacion
        sa.Column('reactivacion_notificada', sa.Boolean(), nullable=False, server_default=sa.text('false')),

        # Baja voluntaria
        sa.Column('fecha_baja',   sa.DateTime(),    nullable=True),
        sa.Column('motivo_baja',  sa.String(500),   nullable=True),

        # Metadatos de origen
        sa.Column('canal_origen', sa.String(50),    nullable=True),
        sa.Column('referrer',     sa.String(500),   nullable=True),
        sa.Column('user_agent',   sa.String(500),   nullable=True),

        # Timestamps
        sa.Column('creado_en',      sa.DateTime(), nullable=False),
        sa.Column('actualizado_en', sa.DateTime(), nullable=False),

        # Constraints
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('uuid', name='uq_wa_suscriptores_uuid'),
        sa.ForeignKeyConstraint(['prospecto_id'], ['wa_prospectos_base.id'],
                                ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['client_id'], ['clients.id'],
                                ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['operation_id'], ['operations.id'],
                                ondelete='SET NULL'),
    )
    op.create_index('ix_wa_suscriptores_numero',       'wa_suscriptores', ['numero'])
    op.create_index('ix_wa_suscriptores_email',        'wa_suscriptores', ['email'])
    op.create_index('ix_wa_suscriptores_estado',       'wa_suscriptores', ['estado'])
    op.create_index('ix_wa_suscriptores_numero_estado','wa_suscriptores', ['numero', 'estado'])
    op.create_index('ix_wa_suscriptores_estado_vence', 'wa_suscriptores', ['estado', 'ciclo_vence_en'])
    op.create_index('ix_wa_suscriptores_descanso',     'wa_suscriptores', ['estado', 'descanso_hasta'])

    # ── wa_suscriptores_historial ─────────────────────────────────────────────
    op.create_table(
        'wa_suscriptores_historial',
        sa.Column('id',             sa.Integer(),    nullable=False),
        sa.Column('suscriptor_id',  sa.Integer(),    nullable=False),
        sa.Column('estado_anterior',sa.String(50),   nullable=True),
        sa.Column('estado_nuevo',   sa.String(50),   nullable=False),
        sa.Column('actor',          sa.String(200),  nullable=True),
        sa.Column('motivo',         sa.String(500),  nullable=True),
        sa.Column('datos_extra',    sa.Text(),       nullable=True),
        sa.Column('creado_en',      sa.DateTime(),   nullable=False),

        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['suscriptor_id'], ['wa_suscriptores.id'],
                                ondelete='CASCADE'),
    )
    op.create_index('ix_wa_suscriptores_historial_sus', 'wa_suscriptores_historial', ['suscriptor_id'])
    op.create_index('ix_wa_suscriptores_historial_ts',  'wa_suscriptores_historial', ['creado_en'])

    # ── Config keys Fase 3B (INSERT IF NOT EXISTS) ────────────────────────────
    _now = sa.text("NOW()")
    cfg = sa.table(
        'wa_commercial_config',
        sa.column('clave',      sa.String),
        sa.column('valor',      sa.Text),
        sa.column('tipo',       sa.String),
        sa.column('descripcion',sa.String),
        sa.column('creado_en',  sa.DateTime),
        sa.column('actualizado_en', sa.DateTime),
    )
    new_keys = [
        # OBJ1 — ciclo inicial (suscriptor nuevo, sin operación requerida)
        ('periodo_inicial_dias',             '30',    'integer',
         'Días del ciclo inicial para suscriptores sin operación vinculada (Fase 3B OBJ1)'),
        ('periodo_evaluacion_dias',          '60',    'integer',
         'Días del ciclo cliente (suscriptor con operación completada vinculada)'),
        ('renovacion_operacion_dias',         '7',    'integer',
         'Días antes del vencimiento para buscar renovación de operación'),
        ('periodo_descanso_suscriptor_dias', '90',    'integer',
         'Días de descanso obligatorio post-ciclo antes de reactivación'),
        ('max_reactivaciones',               '3',     'integer',
         'Máximo de ciclos de reactivación permitidos por suscriptor'),
        ('frecuencias_disponibles',
         'diario,tres_veces_semana,semanal,quincenal,mensual', 'string',
         'Frecuencias ofrecidas en el formulario de suscripción (CSV)'),
    ]
    conn = op.get_bind()
    for clave, valor, tipo, desc in new_keys:
        exists = conn.execute(
            sa.text("SELECT 1 FROM wa_commercial_config WHERE clave = :c"),
            {'c': clave},
        ).fetchone()
        if not exists:
            conn.execute(
                cfg.insert().values(
                    clave=clave, valor=valor, tipo=tipo, descripcion=desc,
                    creado_en=sa.func.now(), actualizado_en=sa.func.now(),
                )
            )


def downgrade():
    # Remove config keys (reverse order of upgrade)
    conn = op.get_bind()
    keys = [
        'periodo_inicial_dias',
        'periodo_evaluacion_dias', 'renovacion_operacion_dias',
        'periodo_descanso_suscriptor_dias', 'max_reactivaciones',
        'frecuencias_disponibles',
    ]
    for k in keys:
        conn.execute(
            sa.text("DELETE FROM wa_commercial_config WHERE clave = :c"), {'c': k}
        )
    # Drop tables (cascade handles historial)
    op.drop_table('wa_suscriptores_historial')
    op.drop_table('wa_suscriptores')

    op.drop_index('ix_wa_suscriptores_historial_ts',  'wa_suscriptores_historial')
    op.drop_index('ix_wa_suscriptores_historial_sus', 'wa_suscriptores_historial')
    op.drop_table('wa_suscriptores_historial')

    op.drop_index('ix_wa_suscriptores_descanso',      'wa_suscriptores')
    op.drop_index('ix_wa_suscriptores_estado_vence',  'wa_suscriptores')
    op.drop_index('ix_wa_suscriptores_numero_estado', 'wa_suscriptores')
    op.drop_index('ix_wa_suscriptores_estado',        'wa_suscriptores')
    op.drop_index('ix_wa_suscriptores_email',         'wa_suscriptores')
    op.drop_index('ix_wa_suscriptores_numero',        'wa_suscriptores')
    op.drop_table('wa_suscriptores')
