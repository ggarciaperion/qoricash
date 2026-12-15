"""Crear esquema completo para campanas_email (Centro de Campañas Email).

Revision ID: ce1a2m3p4a5n6
Revises: z9merge_all_heads
Create Date: 2026-12-15

Tablas creadas (9):
  campana_eventos       — log idempotente de todos los eventos del worker
  campana_lotes         — estado agregado por lote
  campana_comunicaciones — una fila por comunicación (item × jornada)
  campana_rebotes        — rebotes detectados
  campana_respuestas     — respuestas clasificadas
  campana_retiros        — opt-outs / retiros del roster
  campana_bandejas       — estado operativo por bandeja
  campana_control        — órdenes operativas del panel (escritura DESACTIVADA al worker)
  campana_sync_meta      — metadatos de sincronización T1→T3

Notas:
  - Sin email completo en ninguna tabla; solo email_dominio.
  - event_id UNIQUE garantiza idempotencia.
  - campana_comunicaciones tiene UNIQUE(lote_id, worker_item_id, fecha_jornada).
  - campana_bandejas.nombre UNIQUE: 'ggarcia', 'gerencia', 'info'.
"""
from alembic import op
import sqlalchemy as sa

revision     = "ce1a2m3p4a5n6"
down_revision = "z9merge_all_heads"
branch_labels = None
depends_on    = None


def upgrade():
    # ── campana_eventos ────────────────────────────────────────────────────
    op.create_table(
        "campana_eventos",
        sa.Column("id",           sa.Integer(),     nullable=False),
        sa.Column("event_id",     sa.String(200),   nullable=False),
        sa.Column("event_type",   sa.String(50),    nullable=False),
        sa.Column("lote_id",      sa.String(50),    nullable=False),
        sa.Column("recibido_at",  sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("procesado",    sa.Boolean(),     nullable=False, server_default="false"),
        sa.Column("payload_json", sa.Text(),        nullable=True),
        sa.Column("error_msg",    sa.Text(),        nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_campana_eventos_event_id"),
    )
    op.create_index("ix_campana_eventos_event_id",   "campana_eventos", ["event_id"])
    op.create_index("ix_campana_eventos_event_type", "campana_eventos", ["event_type"])
    op.create_index("ix_campana_eventos_lote_id",    "campana_eventos", ["lote_id"])

    # ── campana_lotes ──────────────────────────────────────────────────────
    op.create_table(
        "campana_lotes",
        sa.Column("id",                       sa.Integer(),              nullable=False),
        sa.Column("lote_id",                  sa.String(50),             nullable=False),
        sa.Column("es_mensual",               sa.Boolean(),              nullable=False, server_default="false"),
        sa.Column("letra",                    sa.String(1),              nullable=True),
        sa.Column("anio_mes",                 sa.String(7),              nullable=True),
        sa.Column("es_prueba",                sa.Boolean(),              nullable=False, server_default="false"),
        sa.Column("es_recurrente",            sa.Boolean(),              nullable=False, server_default="false"),
        sa.Column("estado",                   sa.String(30),             nullable=False, server_default="'pendiente'"),
        sa.Column("worker_total_items",       sa.Integer(),              nullable=True),
        sa.Column("worker_total_elegibles",   sa.Integer(),              nullable=True),
        sa.Column("worker_total_excluidos",   sa.Integer(),              nullable=True),
        sa.Column("local_comunicaciones",     sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("local_jornadas",           sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("local_rebotes_hard",       sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("local_rebotes_soft",       sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("local_respuestas_pos",     sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("local_no_contactar",       sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("local_retiros",            sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("fecha_creacion_worker",    sa.DateTime(timezone=True), nullable=True),
        sa.Column("primera_comunicacion_at",  sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultima_comunicacion_at",   sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_evento_at",         sa.DateTime(timezone=True), nullable=True),
        sa.Column("creado_en_flask_at",       sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("actualizado_at",           sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lote_id", name="uq_campana_lotes_lote_id"),
    )
    op.create_index("ix_campana_lotes_lote_id", "campana_lotes", ["lote_id"])

    # ── campana_comunicaciones ─────────────────────────────────────────────
    op.create_table(
        "campana_comunicaciones",
        sa.Column("id",               sa.Integer(),              nullable=False),
        sa.Column("event_id",         sa.String(200),            nullable=False),
        sa.Column("lote_id",          sa.String(50),             nullable=False),
        sa.Column("worker_item_id",   sa.Integer(),              nullable=False),
        sa.Column("fecha_jornada",    sa.String(10),             nullable=False),
        sa.Column("enviado_en",       sa.DateTime(timezone=True), nullable=True),
        sa.Column("bandeja",          sa.String(20),             nullable=False),
        sa.Column("sector",           sa.String(80),             nullable=True),
        sa.Column("email_dominio",    sa.String(150),            nullable=True),
        sa.Column("gmail_message_id", sa.String(100),            nullable=True),
        sa.Column("recibido_at",      sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["lote_id"], ["campana_lotes.lote_id"],
                                name="fk_campana_comunicaciones_lote"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_campana_comunicaciones_event_id"),
        sa.UniqueConstraint("lote_id", "worker_item_id", "fecha_jornada",
                            name="uq_campana_comm_item_jornada"),
    )
    op.create_index("ix_campana_comunicaciones_event_id",    "campana_comunicaciones", ["event_id"])
    op.create_index("ix_campana_comunicaciones_lote_id",     "campana_comunicaciones", ["lote_id"])
    op.create_index("ix_campana_comunicaciones_fecha",       "campana_comunicaciones", ["fecha_jornada"])
    op.create_index("ix_campana_comunicaciones_dominio",     "campana_comunicaciones", ["email_dominio"])
    op.create_index("ix_campana_comunicaciones_item_id",     "campana_comunicaciones", ["worker_item_id"])

    # ── campana_rebotes ────────────────────────────────────────────────────
    op.create_table(
        "campana_rebotes",
        sa.Column("id",                  sa.Integer(),              nullable=False),
        sa.Column("event_id",            sa.String(200),            nullable=False),
        sa.Column("lote_id",             sa.String(50),             nullable=False),
        sa.Column("worker_item_id",      sa.Integer(),              nullable=False),
        sa.Column("bandeja",             sa.String(20),             nullable=True),
        sa.Column("rebote_tipo",         sa.String(20),             nullable=False),
        sa.Column("smtp_code",           sa.String(10),             nullable=True),
        sa.Column("rebote_motivo",       sa.String(500),            nullable=True),
        sa.Column("email_dominio",       sa.String(150),            nullable=True),
        sa.Column("rebote_detectado_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recibido_at",         sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["lote_id"], ["campana_lotes.lote_id"],
                                name="fk_campana_rebotes_lote"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_campana_rebotes_event_id"),
    )
    op.create_index("ix_campana_rebotes_event_id",   "campana_rebotes", ["event_id"])
    op.create_index("ix_campana_rebotes_lote_id",    "campana_rebotes", ["lote_id"])
    op.create_index("ix_campana_rebotes_dominio",    "campana_rebotes", ["email_dominio"])
    op.create_index("ix_campana_rebotes_item_id",    "campana_rebotes", ["worker_item_id"])

    # ── campana_respuestas ─────────────────────────────────────────────────
    op.create_table(
        "campana_respuestas",
        sa.Column("id",                 sa.Integer(),              nullable=False),
        sa.Column("event_id",           sa.String(200),            nullable=False),
        sa.Column("lote_id",            sa.String(50),             nullable=False),
        sa.Column("worker_item_id",     sa.Integer(),              nullable=True),
        sa.Column("worker_jornada_id",  sa.Integer(),              nullable=True),
        sa.Column("bandeja_receptora",  sa.String(20),             nullable=True),
        sa.Column("clasificacion",      sa.String(50),             nullable=False),
        sa.Column("correlacion_metodo", sa.String(50),             nullable=True),
        sa.Column("email_dominio",      sa.String(150),            nullable=True),
        sa.Column("recibido_at",        sa.DateTime(timezone=True), nullable=True),
        sa.Column("procesado_en_flask", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["lote_id"], ["campana_lotes.lote_id"],
                                name="fk_campana_respuestas_lote"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_campana_respuestas_event_id"),
    )
    op.create_index("ix_campana_respuestas_event_id",     "campana_respuestas", ["event_id"])
    op.create_index("ix_campana_respuestas_lote_id",      "campana_respuestas", ["lote_id"])
    op.create_index("ix_campana_respuestas_clasificacion","campana_respuestas", ["clasificacion"])
    op.create_index("ix_campana_respuestas_item_id",      "campana_respuestas", ["worker_item_id"])

    # ── campana_retiros ────────────────────────────────────────────────────
    op.create_table(
        "campana_retiros",
        sa.Column("id",             sa.Integer(),              nullable=False),
        sa.Column("event_id",       sa.String(200),            nullable=False),
        sa.Column("lote_id",        sa.String(50),             nullable=False),
        sa.Column("worker_item_id", sa.Integer(),              nullable=False),
        sa.Column("motivo",         sa.String(100),            nullable=True),
        sa.Column("email_dominio",  sa.String(150),            nullable=True),
        sa.Column("registrado_en",  sa.DateTime(timezone=True), nullable=True),
        sa.Column("recibido_at",    sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["lote_id"], ["campana_lotes.lote_id"],
                                name="fk_campana_retiros_lote"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_campana_retiros_event_id"),
    )
    op.create_index("ix_campana_retiros_event_id",   "campana_retiros", ["event_id"])
    op.create_index("ix_campana_retiros_lote_id",    "campana_retiros", ["lote_id"])
    op.create_index("ix_campana_retiros_item_id",    "campana_retiros", ["worker_item_id"])

    # ── campana_bandejas ───────────────────────────────────────────────────
    op.create_table(
        "campana_bandejas",
        sa.Column("id",                        sa.Integer(),              nullable=False),
        sa.Column("nombre",                    sa.String(20),             nullable=False),
        sa.Column("email_real",                sa.String(100),            nullable=True),
        sa.Column("comunicaciones_hoy",        sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("fecha_hoy_lima",            sa.String(10),             nullable=True),
        sa.Column("worker_estado",             sa.String(30),             nullable=True),
        sa.Column("worker_suspendida_hasta",   sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_motivo",             sa.String(200),            nullable=True),
        sa.Column("worker_reportado_at",       sa.DateTime(timezone=True), nullable=True),
        sa.Column("actualizado_at",            sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("nombre", name="uq_campana_bandejas_nombre"),
    )
    op.create_index("ix_campana_bandejas_nombre", "campana_bandejas", ["nombre"])

    # ── campana_control ────────────────────────────────────────────────────
    op.create_table(
        "campana_control",
        sa.Column("id",                   sa.Integer(),              nullable=False),
        sa.Column("tipo",                 sa.String(30),             nullable=False),
        sa.Column("estado",               sa.String(20),             nullable=False, server_default="'pendiente'"),
        sa.Column("solicitado_por_id",    sa.Integer(),              nullable=True),
        sa.Column("solicitado_at",        sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("parametros_json",      sa.Text(),                 nullable=True),
        sa.Column("worker_confirmado",    sa.Boolean(),              nullable=False, server_default="false"),
        sa.Column("worker_confirmado_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_estado_actual", sa.String(100),            nullable=True),
        sa.Column("notas",                sa.Text(),                 nullable=True),
        sa.Column("actualizado_at",       sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["solicitado_por_id"], ["users.id"],
                                name="fk_campana_control_user"),
        sa.PrimaryKeyConstraint("id"),
    )

    # ── campana_sync_meta ──────────────────────────────────────────────────
    op.create_table(
        "campana_sync_meta",
        sa.Column("id",                    sa.Integer(),              nullable=False),
        sa.Column("lote_id",               sa.String(50),             nullable=True),
        sa.Column("eventos_recibidos",     sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("eventos_procesados",    sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("eventos_duplicados",    sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("eventos_error",         sa.Integer(),              nullable=False, server_default="0"),
        sa.Column("primer_evento_at",      sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_evento_at",      sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_estado_lote_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_dry_run",        sa.Boolean(),              nullable=True),
        sa.Column("worker_pause_mode",     sa.Boolean(),              nullable=True),
        sa.Column("worker_heartbeat_at",   sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_version",        sa.String(50),             nullable=True),
        sa.Column("actualizado_at",        sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lote_id", name="uq_campana_sync_meta_lote_id"),
    )
    op.create_index("ix_campana_sync_meta_lote_id", "campana_sync_meta", ["lote_id"])


def downgrade():
    op.drop_table("campana_sync_meta")
    op.drop_table("campana_control")
    op.drop_table("campana_bandejas")
    op.drop_table("campana_retiros")
    op.drop_table("campana_respuestas")
    op.drop_table("campana_rebotes")
    op.drop_table("campana_comunicaciones")
    op.drop_table("campana_lotes")
    op.drop_table("campana_eventos")
