"""WA Fase 2 — Motor comercial: consentimiento, grupos, presupuesto, configuración

Revision ID: d4w5f6a7s8e2
Revises: a1w2f3a4s5e1
Create Date: 2026-12-22

Nuevas tablas (sin modificar existentes):

  wa_consent           Consentimientos de marketing WA por número/canal/finalidad
  wa_consent_historial Auditoría de cambios de estado de consentimiento
  wa_commercial_config Parámetros comerciales configurables desde CRM (clave/valor)
  wa_budget_period     Presupuesto mensual y costos por periodo
  wa_budget_reservation Reservas presupuestarias previas al envío (anti-sobreconsumo)
  wa_group_assignment  Asignación de prospectos a grupos semanales A-E
  wa_schedule_lock     Idempotencia y auditoría de ejecuciones del scheduler
"""
from alembic import op
import sqlalchemy as sa

revision = 'd4w5f6a7s8e2'
down_revision = 'a1w2f3a4s5e1'
branch_labels = None
depends_on = None


def upgrade():
    # ── wa_consent ────────────────────────────────────────────────────────────
    op.create_table(
        'wa_consent',
        sa.Column('id',               sa.Integer,     primary_key=True),
        sa.Column('uuid',             sa.String(36),  unique=True, nullable=False),
        sa.Column('numero',           sa.String(15),  nullable=False, index=True),
        sa.Column('prospecto_id',     sa.Integer,     sa.ForeignKey('wa_prospectos_base.id',
                                                      ondelete='SET NULL'), nullable=True),
        sa.Column('empresa',          sa.String(300), nullable=True),
        sa.Column('ruc',              sa.String(15),  nullable=True),
        # canal: 'whatsapp' | 'email' | 'web' | 'registro_cliente' | 'manual_admin'
        sa.Column('canal',            sa.String(50),  nullable=False),
        # finalidad: 'marketing_wa' | 'tc_wa' | 'noticias_wa'
        sa.Column('finalidad',        sa.String(100), nullable=False),
        # estado: sin_autorizacion | pendiente | autorizado | revocado | expirado | bloqueado
        sa.Column('estado',           sa.String(50),  nullable=False, server_default='sin_autorizacion'),
        sa.Column('fecha_aceptacion', sa.DateTime,    nullable=True),
        # fuente: chatbot | web_form | email_link | registro | importacion | admin
        sa.Column('fuente',           sa.String(100), nullable=True),
        sa.Column('version_texto',    sa.String(50),  nullable=True),
        sa.Column('evidencia',        sa.Text,        nullable=True),   # JSON
        sa.Column('fecha_revocacion', sa.DateTime,    nullable=True),
        sa.Column('motivo_revocacion',sa.String(500), nullable=True),
        sa.Column('creado_en',        sa.DateTime,    nullable=False, server_default=sa.func.now()),
        sa.Column('actualizado_en',   sa.DateTime,    nullable=False, server_default=sa.func.now()),
    )
    op.create_index('ix_wa_consent_numero_finalidad', 'wa_consent', ['numero', 'finalidad'])
    op.create_index('ix_wa_consent_estado',           'wa_consent', ['estado'])

    # ── wa_consent_historial ──────────────────────────────────────────────────
    op.create_table(
        'wa_consent_historial',
        sa.Column('id',              sa.Integer,    primary_key=True),
        sa.Column('consent_id',      sa.Integer,    sa.ForeignKey('wa_consent.id',
                                                    ondelete='CASCADE'), nullable=False),
        sa.Column('estado_anterior', sa.String(50), nullable=True),
        sa.Column('estado_nuevo',    sa.String(50), nullable=False),
        sa.Column('actor',           sa.String(200),nullable=True),
        sa.Column('motivo',          sa.String(500),nullable=True),
        sa.Column('creado_en',       sa.DateTime,   nullable=False, server_default=sa.func.now()),
    )
    op.create_index('ix_wa_consent_historial_consent', 'wa_consent_historial', ['consent_id'])

    # ── wa_commercial_config ──────────────────────────────────────────────────
    op.create_table(
        'wa_commercial_config',
        sa.Column('clave',           sa.String(100), primary_key=True),
        sa.Column('valor',           sa.Text,        nullable=False),
        # tipo: integer | float | boolean | string | json
        sa.Column('tipo',            sa.String(20),  nullable=False, server_default='string'),
        sa.Column('descripcion',     sa.String(500), nullable=True),
        sa.Column('modificado_por',  sa.String(200), nullable=True),
        sa.Column('valor_anterior',  sa.Text,        nullable=True),
        sa.Column('creado_en',       sa.DateTime,    nullable=False, server_default=sa.func.now()),
        sa.Column('actualizado_en',  sa.DateTime,    nullable=False, server_default=sa.func.now()),
    )

    # ── wa_budget_period ──────────────────────────────────────────────────────
    op.create_table(
        'wa_budget_period',
        sa.Column('id',                   sa.Integer,       primary_key=True),
        sa.Column('anio',                 sa.Integer,       nullable=False),
        sa.Column('mes',                  sa.Integer,       nullable=False),
        sa.Column('presupuesto_soles',    sa.Numeric(10,2), nullable=False, server_default='300.00'),
        sa.Column('tarifa_usd',           sa.Numeric(10,4), nullable=True),   # costo/mensaje en USD
        sa.Column('tipo_cambio',          sa.Numeric(10,4), nullable=True),   # USD→PEN para presupuesto
        sa.Column('costo_estimado',       sa.Numeric(10,2), nullable=False, server_default='0'),
        sa.Column('costo_reservado',      sa.Numeric(10,2), nullable=False, server_default='0'),
        sa.Column('costo_confirmado',     sa.Numeric(10,2), nullable=False, server_default='0'),
        sa.Column('costo_pendiente',      sa.Numeric(10,2), nullable=False, server_default='0'),
        sa.Column('mensajes_enviados',    sa.Integer,       nullable=False, server_default='0'),
        sa.Column('alerta_50_enviada',    sa.Boolean,       nullable=False, server_default='false'),
        sa.Column('alerta_75_enviada',    sa.Boolean,       nullable=False, server_default='false'),
        sa.Column('alerta_90_enviada',    sa.Boolean,       nullable=False, server_default='false'),
        sa.Column('alerta_100_enviada',   sa.Boolean,       nullable=False, server_default='false'),
        sa.Column('creado_en',            sa.DateTime,      nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('anio', 'mes', name='uq_wa_budget_period_anio_mes'),
    )

    # ── wa_budget_reservation ─────────────────────────────────────────────────
    op.create_table(
        'wa_budget_reservation',
        sa.Column('id',                    sa.Integer,       primary_key=True),
        sa.Column('uuid',                  sa.String(36),    unique=True, nullable=False),
        sa.Column('periodo_id',            sa.Integer,       sa.ForeignKey('wa_budget_period.id',
                                                             ondelete='CASCADE')),
        sa.Column('numero',                sa.String(15),    nullable=False),
        sa.Column('monto_reservado_soles', sa.Numeric(10,4), nullable=False),
        # estado: pendiente | confirmado | liberado | fallido
        sa.Column('estado',                sa.String(20),    nullable=False, server_default='pendiente'),
        sa.Column('campana_ref',           sa.String(100),   nullable=True),
        sa.Column('creado_en',             sa.DateTime,      nullable=False, server_default=sa.func.now()),
        sa.Column('liberado_en',           sa.DateTime,      nullable=True),
    )
    op.create_index('ix_wa_budget_reservation_numero', 'wa_budget_reservation', ['numero'])
    op.create_index('ix_wa_budget_reservation_estado', 'wa_budget_reservation', ['estado'])

    # ── wa_group_assignment ───────────────────────────────────────────────────
    op.create_table(
        'wa_group_assignment',
        sa.Column('id',                        sa.Integer,  primary_key=True),
        sa.Column('numero',                    sa.String(15), unique=True, nullable=False, index=True),
        sa.Column('grupo',                     sa.String(1),  nullable=False),  # A|B|C|D|E
        sa.Column('asignado_en',               sa.DateTime,   nullable=False, server_default=sa.func.now()),
        sa.Column('contactos_sin_respuesta',   sa.Integer,    nullable=False, server_default='0'),
        sa.Column('ultimo_contacto',           sa.DateTime,   nullable=True),
        sa.Column('proximo_contacto_no_antes', sa.DateTime,   nullable=True),
        sa.Column('en_descanso_hasta',         sa.DateTime,   nullable=True),
        sa.Column('activo',                    sa.Boolean,    nullable=False, server_default='true'),
    )
    op.create_index('ix_wa_group_assignment_grupo',  'wa_group_assignment', ['grupo'])
    op.create_index('ix_wa_group_assignment_activo', 'wa_group_assignment', ['activo'])

    # ── wa_schedule_lock ──────────────────────────────────────────────────────
    op.create_table(
        'wa_schedule_lock',
        sa.Column('id',                      sa.Integer,       primary_key=True),
        sa.Column('fecha',                   sa.Date,          unique=True, nullable=False),
        # estado: pendiente | en_progreso | completado | fallido
        sa.Column('estado',                  sa.String(20),    nullable=False, server_default='pendiente'),
        sa.Column('iniciado_en',             sa.DateTime,      nullable=True),
        sa.Column('completado_en',           sa.DateTime,      nullable=True),
        sa.Column('enviados',                sa.Integer,       nullable=False, server_default='0'),
        sa.Column('excluidos',               sa.Integer,       nullable=False, server_default='0'),
        sa.Column('presupuesto_consumido',   sa.Numeric(10,4), nullable=False, server_default='0'),
        sa.Column('worker_id',               sa.String(100),   nullable=True),
        sa.Column('creado_en',               sa.DateTime,      nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table('wa_schedule_lock')
    op.drop_table('wa_group_assignment')
    op.drop_table('wa_budget_reservation')
    op.drop_table('wa_budget_period')
    op.drop_table('wa_commercial_config')
    op.drop_table('wa_consent_historial')
    op.drop_table('wa_consent')
