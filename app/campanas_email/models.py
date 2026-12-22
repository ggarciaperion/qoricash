"""
Modelos PostgreSQL — Centro de Campañas Email.

Diseño:
  - CampanaEvento    : log idempotente de TODOS los eventos recibidos del worker.
  - CampanaLote      : estado agregado de cada lote (espejo de ec_lotes + métricas).
  - CampanaComunicacion : una fila por jornada×item (comm_{item_id}_{fecha}).
  - CampanaRebote    : una fila por bounce detectado.
  - CampanaRespuesta : una fila por respuesta recibida y clasificada.
  - CampanaRetiro    : opt-out/no_contactar/conversión — item sale del roster activo.
  - CampanaBandeja   : estado operativo de cada bandeja (cuotas, pausas).
  - CampanaControl   : órdenes operativas solicitadas desde el panel.
  - CampanaSyncMeta  : metadatos de sincronización (último evento, frescura).

Convenciones:
  - Timestamps: UTC siempre. Campo *_lima para fechas en hora Lima.
  - Emails: solo almacenamos dominio en texto libre; email completo solo vía hash.
  - event_id: opaque string del worker, UNIQUE, usado para idempotencia.
  - worker_item_id: INTEGER, ID del ec_lote_items en el SQLite del worker.
"""
from datetime import datetime, timezone
from typing import Optional

from app.extensions import db


def _utcnow():
    return datetime.now(timezone.utc)


# ─────────────────────────────────────────────────────────────────────────────
# CampanaEvento — log idempotente de todos los eventos
# ─────────────────────────────────────────────────────────────────────────────

class CampanaEvento(db.Model):
    """
    Registro de cada evento recibido del worker.

    Garantía de idempotencia: event_id UNIQUE. Si el worker reintenta, el
    servidor responde 409 y el sync lo marca como procesado igual.

    Nunca se borra. Es el log de auditoría completo.
    """
    __tablename__ = "campana_eventos"

    id          = db.Column(db.Integer, primary_key=True)
    event_id    = db.Column(db.String(200), unique=True, nullable=False, index=True)
    event_type  = db.Column(db.String(50), nullable=False, index=True)
    # comunicacion | rebote | respuesta | retiro | estado_lote
    lote_id     = db.Column(db.String(50), nullable=False, index=True)
    recibido_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    procesado   = db.Column(db.Boolean, nullable=False, default=False)
    # payload_json: solo se guarda si el procesamiento falla, para reintento
    payload_json = db.Column(db.Text, nullable=True)
    error_msg   = db.Column(db.Text, nullable=True)

    def __repr__(self):
        return f"<CampanaEvento {self.event_id} [{self.event_type}]>"


# ─────────────────────────────────────────────────────────────────────────────
# CampanaLote — estado agregado por lote
# ─────────────────────────────────────────────────────────────────────────────

class CampanaLote(db.Model):
    """
    Estado agregado de un lote de campaña.

    Actualizado por eventos estado_lote y por agregación de comunicaciones.
    lote_id formato: cm_YYYYMM_{a|b} (mensual) o YYYY-MM-DD-{X} (diario).

    worker_* campos: valores reportados por el worker vía sync.
    local_* campos: calculados por Flask a partir de los eventos recibidos.
    """
    __tablename__ = "campana_lotes"

    id      = db.Column(db.Integer, primary_key=True)
    lote_id = db.Column(db.String(50), unique=True, nullable=False, index=True)

    # Metadatos del lote (del worker)
    es_mensual      = db.Column(db.Boolean, nullable=False, default=False)
    letra           = db.Column(db.String(1), nullable=True)   # A o B (solo mensual)
    anio_mes        = db.Column(db.String(7), nullable=True)   # "2027-01" (solo mensual)
    es_prueba       = db.Column(db.Boolean, nullable=False, default=False)
    es_recurrente   = db.Column(db.Boolean, nullable=False, default=False)

    # Estado del lote reportado por worker
    estado          = db.Column(db.String(30), nullable=False, default="pendiente")
    # pendiente | en_progreso | completado | error | pausado | cancelado

    # Totales del roster (snapshot del worker)
    worker_total_items      = db.Column(db.Integer, nullable=True)
    worker_total_elegibles  = db.Column(db.Integer, nullable=True)
    worker_total_excluidos  = db.Column(db.Integer, nullable=True)

    # Métricas calculadas desde eventos recibidos
    local_comunicaciones    = db.Column(db.Integer, nullable=False, default=0)
    local_jornadas          = db.Column(db.Integer, nullable=False, default=0)
    local_rebotes_hard      = db.Column(db.Integer, nullable=False, default=0)
    local_rebotes_soft      = db.Column(db.Integer, nullable=False, default=0)
    local_respuestas_pos    = db.Column(db.Integer, nullable=False, default=0)
    local_no_contactar      = db.Column(db.Integer, nullable=False, default=0)
    local_retiros           = db.Column(db.Integer, nullable=False, default=0)

    # Timestamps
    fecha_creacion_worker   = db.Column(db.DateTime(timezone=True), nullable=True)
    primera_comunicacion_at = db.Column(db.DateTime(timezone=True), nullable=True)
    ultima_comunicacion_at  = db.Column(db.DateTime(timezone=True), nullable=True)
    ultimo_evento_at        = db.Column(db.DateTime(timezone=True), nullable=True)
    creado_en_flask_at      = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    actualizado_at          = db.Column(db.DateTime(timezone=True), nullable=False,
                                        default=_utcnow, onupdate=_utcnow)

    # Relaciones
    comunicaciones = db.relationship("CampanaComunicacion", backref="lote",
                                     lazy="dynamic", cascade="all, delete-orphan")
    rebotes        = db.relationship("CampanaRebote", backref="lote",
                                     lazy="dynamic", cascade="all, delete-orphan")
    respuestas     = db.relationship("CampanaRespuesta", backref="lote",
                                     lazy="dynamic", cascade="all, delete-orphan")
    retiros        = db.relationship("CampanaRetiro", backref="lote",
                                     lazy="dynamic", cascade="all, delete-orphan")

    def tasa_rebote_pct(self) -> Optional[float]:
        if not self.local_comunicaciones:
            return None
        total_b = self.local_rebotes_hard + self.local_rebotes_soft
        return round(total_b * 100.0 / self.local_comunicaciones, 2)

    def tasa_respuesta_pct(self) -> Optional[float]:
        if not self.local_comunicaciones:
            return None
        return round(self.local_respuestas_pos * 100.0 / self.local_comunicaciones, 2)

    def to_dict(self) -> dict:
        return {
            "lote_id":              self.lote_id,
            "es_mensual":          self.es_mensual,
            "letra":               self.letra,
            "anio_mes":            self.anio_mes,
            "estado":              self.estado,
            "es_recurrente":       self.es_recurrente,
            "worker_total_elegibles": self.worker_total_elegibles,
            "comunicaciones":      self.local_comunicaciones,
            "jornadas":            self.local_jornadas,
            "rebotes_hard":        self.local_rebotes_hard,
            "rebotes_soft":        self.local_rebotes_soft,
            "respuestas_positivas": self.local_respuestas_pos,
            "no_contactar":        self.local_no_contactar,
            "retiros":             self.local_retiros,
            "tasa_rebote_pct":     self.tasa_rebote_pct(),
            "tasa_respuesta_pct":  self.tasa_respuesta_pct(),
            "primera_comunicacion_at": (
                self.primera_comunicacion_at.isoformat() if self.primera_comunicacion_at else None),
            "ultima_comunicacion_at": (
                self.ultima_comunicacion_at.isoformat() if self.ultima_comunicacion_at else None),
            "ultimo_evento_at": (
                self.ultimo_evento_at.isoformat() if self.ultimo_evento_at else None),
        }

    def __repr__(self):
        return f"<CampanaLote {self.lote_id} [{self.estado}]>"


# ─────────────────────────────────────────────────────────────────────────────
# CampanaComunicacion — una fila por comunicación (item × jornada)
# ─────────────────────────────────────────────────────────────────────────────

class CampanaComunicacion(db.Model):
    """
    Registro de una comunicación enviada.

    event_id: "comm_{lote_id}_{worker_item_id}_{fecha_jornada}" — estable entre reintentos.
    worker_item_id: ID del ec_lote_items en el SQLite del worker.
    fecha_jornada: 'YYYY-MM-DD' en hora Lima.
    email_dominio: solo el dominio (no email completo) para análisis de entregabilidad.

    UNIQUE(lote_id, worker_item_id, fecha_jornada) previene duplicados.
    """
    __tablename__ = "campana_comunicaciones"
    __table_args__ = (
        db.UniqueConstraint("lote_id", "worker_item_id", "fecha_jornada",
                            name="uq_campana_comm_item_jornada"),
    )

    id               = db.Column(db.Integer, primary_key=True)
    event_id         = db.Column(db.String(200), unique=True, nullable=False, index=True)
    lote_id          = db.Column(db.String(50), db.ForeignKey("campana_lotes.lote_id"),
                                 nullable=False, index=True)
    worker_item_id   = db.Column(db.Integer, nullable=False, index=True)
    fecha_jornada    = db.Column(db.String(10), nullable=False, index=True)  # YYYY-MM-DD Lima
    enviado_en       = db.Column(db.DateTime(timezone=True), nullable=True)   # UTC
    bandeja          = db.Column(db.String(20), nullable=False)
    # ggarcia | gerencia | info
    sector           = db.Column(db.String(80), nullable=True)
    email_dominio    = db.Column(db.String(150), nullable=True, index=True)
    razon_social     = db.Column(db.String(200), nullable=True)
    ruc              = db.Column(db.String(20),  nullable=True, index=True)
    # Dominio del destinatario para análisis (no email completo)
    gmail_message_id = db.Column(db.String(100), nullable=True)
    recibido_at      = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    # Información comercial del contacto (nullable — histórico anterior no tiene estos datos)
    nombre_contacto  = db.Column(db.String(150), nullable=True)
    cargo            = db.Column(db.String(100), nullable=True)
    email_dest       = db.Column(db.String(200), nullable=True)   # email completo — restringido a Master/Operador
    telefono         = db.Column(db.String(30),  nullable=True)
    telefono_alt     = db.Column(db.String(30),  nullable=True)
    provincia        = db.Column(db.String(100), nullable=True)

    def __repr__(self):
        return f"<CampanaComunicacion {self.event_id}>"


# ─────────────────────────────────────────────────────────────────────────────
# CampanaRebote — una fila por bounce detectado
# ─────────────────────────────────────────────────────────────────────────────

class CampanaRebote(db.Model):
    """
    Registro de un rebote detectado por el worker.

    rebote_tipo: 'hard' | 'soft' | 'reputacion'
    rebote_motivo: texto SMTP sanitizado (máx 500 chars, sin emails completos)
    smtp_code: código extraído del motivo (ej: "550")
    email_dominio: dominio del destinatario para análisis de concentración
    """
    __tablename__ = "campana_rebotes"

    id               = db.Column(db.Integer, primary_key=True)
    event_id         = db.Column(db.String(200), unique=True, nullable=False, index=True)
    lote_id          = db.Column(db.String(50), db.ForeignKey("campana_lotes.lote_id"),
                                 nullable=False, index=True)
    worker_item_id   = db.Column(db.Integer, nullable=False, index=True)
    bandeja          = db.Column(db.String(20), nullable=True)
    rebote_tipo      = db.Column(db.String(20), nullable=False)
    # hard | soft | reputacion
    smtp_code        = db.Column(db.String(10), nullable=True)
    rebote_motivo    = db.Column(db.String(500), nullable=True)
    email_dominio    = db.Column(db.String(150), nullable=True, index=True)
    rebote_detectado_en = db.Column(db.DateTime(timezone=True), nullable=True)
    recibido_at      = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    def __repr__(self):
        return f"<CampanaRebote {self.event_id} [{self.rebote_tipo}]>"


# ─────────────────────────────────────────────────────────────────────────────
# CampanaRespuesta — clasificación de respuesta recibida
# ─────────────────────────────────────────────────────────────────────────────

class CampanaRespuesta(db.Model):
    """
    Respuesta recibida de un prospecto y clasificada por el worker.

    clasificacion: "respuesta_positiva" | "consulta_tc" | "auto_reply" |
                   "no_contactar" | "bounce" (ver EVENTOS_WORKER_V1.json)
    correlacion_metodo: "gmail_message_id" | "rfc822" | "email_unico" | "incierto"
    jornada_id: ID de la ec_jornada correlacionada (puede ser NULL si no correlacionó)
    """
    __tablename__ = "campana_respuestas"

    id                  = db.Column(db.Integer, primary_key=True)
    event_id            = db.Column(db.String(200), unique=True, nullable=False, index=True)
    lote_id             = db.Column(db.String(50), db.ForeignKey("campana_lotes.lote_id"),
                                    nullable=False, index=True)
    worker_item_id      = db.Column(db.Integer, nullable=True, index=True)
    worker_jornada_id   = db.Column(db.Integer, nullable=True)
    bandeja_receptora   = db.Column(db.String(20), nullable=True)
    clasificacion       = db.Column(db.String(50), nullable=False, index=True)
    correlacion_metodo  = db.Column(db.String(50), nullable=True)
    email_dominio       = db.Column(db.String(150), nullable=True)
    recibido_at         = db.Column(db.DateTime(timezone=True), nullable=True)
    procesado_en_flask  = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    def __repr__(self):
        return f"<CampanaRespuesta {self.event_id} [{self.clasificacion}]>"


# ─────────────────────────────────────────────────────────────────────────────
# CampanaRetiro — opt-out / conversión / no_contactar
# ─────────────────────────────────────────────────────────────────────────────

class CampanaRetiro(db.Model):
    """
    Un prospecto sale del roster activo (baja, conversión, no_contactar).

    motivo: "baja_voluntaria" | "conversion" | "no_contactar" | "rebote_hard_permanente"
    """
    __tablename__ = "campana_retiros"

    id             = db.Column(db.Integer, primary_key=True)
    event_id       = db.Column(db.String(200), unique=True, nullable=False, index=True)
    lote_id        = db.Column(db.String(50), db.ForeignKey("campana_lotes.lote_id"),
                               nullable=False, index=True)
    worker_item_id = db.Column(db.Integer, nullable=False, index=True)
    motivo         = db.Column(db.String(100), nullable=True)
    email_dominio  = db.Column(db.String(150), nullable=True)
    registrado_en  = db.Column(db.DateTime(timezone=True), nullable=True)
    recibido_at    = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    def __repr__(self):
        return f"<CampanaRetiro {self.event_id}>"


# ─────────────────────────────────────────────────────────────────────────────
# CampanaBandeja — estado operativo por bandeja
# ─────────────────────────────────────────────────────────────────────────────

class CampanaBandeja(db.Model):
    """
    Estado operativo de cada bandeja (ggarcia, gerencia, info).

    Actualizado por eventos estado_lote y por heartbeat del worker.
    worker_estado: valor de bandeja_estado.estado reportado por worker.
    """
    __tablename__ = "campana_bandejas"

    id               = db.Column(db.Integer, primary_key=True)
    nombre           = db.Column(db.String(20), unique=True, nullable=False, index=True)
    # ggarcia | gerencia | info
    email_real       = db.Column(db.String(100), nullable=True)

    # Métricas de hoy (reseteo diario al recibir jornada nueva)
    comunicaciones_hoy = db.Column(db.Integer, nullable=False, default=0)
    fecha_hoy_lima     = db.Column(db.String(10), nullable=True)  # YYYY-MM-DD Lima

    # Estado operativo reportado por worker
    worker_estado        = db.Column(db.String(30), nullable=True)
    worker_suspendida_hasta = db.Column(db.DateTime(timezone=True), nullable=True)
    worker_motivo        = db.Column(db.String(200), nullable=True)
    worker_reportado_at  = db.Column(db.DateTime(timezone=True), nullable=True)

    actualizado_at = db.Column(db.DateTime(timezone=True), nullable=False,
                               default=_utcnow, onupdate=_utcnow)

    def to_dict(self) -> dict:
        return {
            "nombre":               self.nombre,
            "email_real":          self.email_real,
            "comunicaciones_hoy":  self.comunicaciones_hoy,
            "fecha_hoy_lima":      self.fecha_hoy_lima,
            "worker_estado":       self.worker_estado,
            "worker_suspendida_hasta": (
                self.worker_suspendida_hasta.isoformat()
                if self.worker_suspendida_hasta else None),
            "worker_motivo":       self.worker_motivo,
            "worker_reportado_at": (
                self.worker_reportado_at.isoformat()
                if self.worker_reportado_at else None),
        }

    def __repr__(self):
        return f"<CampanaBandeja {self.nombre}>"


# ─────────────────────────────────────────────────────────────────────────────
# CampanaControl — órdenes operativas desde el panel
# ─────────────────────────────────────────────────────────────────────────────

class CampanaControl(db.Model):
    """
    Orden operativa emitida desde el panel (pausa, reanudación, etc.).

    IMPORTANTE: Las escrituras reales al worker están DESACTIVADAS hasta la
    integración final. Este modelo persiste la INTENCIÓN de la orden y registra
    si fue confirmada por el worker (campo worker_confirmado).

    La distinción entre "solicitada" y "confirmada" es fundamental:
    - solicitada: el panel registró la intención (esta tabla).
    - confirmada: el worker reportó el cambio en su próximo sync.

    tipo: "pausa" | "reanudacion" | "ajuste_config"
    estado: "pendiente" | "confirmada" | "rechazada" | "desactivada"
    """
    __tablename__ = "campana_control"

    id              = db.Column(db.Integer, primary_key=True)
    tipo            = db.Column(db.String(30), nullable=False)
    # pausa | reanudacion | ajuste_config
    estado          = db.Column(db.String(20), nullable=False, default="pendiente")
    # pendiente | confirmada | rechazada | desactivada

    # Quién solicitó la orden
    solicitado_por_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    solicitado_at     = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    # Parámetros de la orden (JSON)
    parametros_json   = db.Column(db.Text, nullable=True)

    # Confirmación del worker (vía próximo sync)
    worker_confirmado    = db.Column(db.Boolean, nullable=False, default=False)
    worker_confirmado_at = db.Column(db.DateTime(timezone=True), nullable=True)
    worker_estado_actual = db.Column(db.String(100), nullable=True)

    notas           = db.Column(db.Text, nullable=True)
    actualizado_at  = db.Column(db.DateTime(timezone=True), nullable=False,
                                default=_utcnow, onupdate=_utcnow)

    def __repr__(self):
        return f"<CampanaControl {self.tipo} [{self.estado}]>"


# ─────────────────────────────────────────────────────────────────────────────
# CampanaSyncMeta — metadatos de sincronización
# ─────────────────────────────────────────────────────────────────────────────

class CampanaSyncMeta(db.Model):
    """
    Metadatos de la sincronización T1→T3 para cada lote o global.

    Una fila global (lote_id=None) + una fila por lote activo.
    Muestra en dashboard: "última actualización hace X minutos".
    """
    __tablename__ = "campana_sync_meta"

    id                   = db.Column(db.Integer, primary_key=True)
    lote_id              = db.Column(db.String(50), nullable=True, unique=True, index=True)
    # NULL = global

    # Contadores de eventos recibidos
    eventos_recibidos    = db.Column(db.Integer, nullable=False, default=0)
    eventos_procesados   = db.Column(db.Integer, nullable=False, default=0)
    eventos_duplicados   = db.Column(db.Integer, nullable=False, default=0)
    eventos_error        = db.Column(db.Integer, nullable=False, default=0)

    # Timestamps de frescura
    primer_evento_at     = db.Column(db.DateTime(timezone=True), nullable=True)
    ultimo_evento_at     = db.Column(db.DateTime(timezone=True), nullable=True)
    ultimo_estado_lote_at = db.Column(db.DateTime(timezone=True), nullable=True)

    # Estado del worker reportado (dry_run, heartbeat)
    worker_dry_run       = db.Column(db.Boolean, nullable=True)
    worker_pause_mode    = db.Column(db.Boolean, nullable=True)
    worker_heartbeat_at  = db.Column(db.DateTime(timezone=True), nullable=True)
    worker_version       = db.Column(db.String(50), nullable=True)

    actualizado_at       = db.Column(db.DateTime(timezone=True), nullable=False,
                                     default=_utcnow, onupdate=_utcnow)

    def antiguedad_minutos(self) -> Optional[int]:
        if not self.ultimo_evento_at:
            return None
        delta = _utcnow() - self.ultimo_evento_at.replace(tzinfo=timezone.utc
                                                           if self.ultimo_evento_at.tzinfo is None
                                                           else self.ultimo_evento_at.tzinfo)
        return int(delta.total_seconds() / 60)

    def __repr__(self):
        lote = self.lote_id or "GLOBAL"
        return f"<CampanaSyncMeta {lote} eventos={self.eventos_recibidos}>"
