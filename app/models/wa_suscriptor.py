"""
WaSuscriptor — Gestión del ciclo de vida comercial de suscriptores WA.

Estados (7):
  pendiente_verificacion  — Formulario enviado, esperando verificación OTP del número
  en_evaluacion           — LEGACY — estado anterior al OBJ1; no generado en flujo normal
  activo (inicial)        — OTP verificado, recibe TC inmediatamente (30d, operation_id IS NULL)
  activo (cliente)        — Operación completada vinculada (60d, operation_id IS NOT NULL)
  en_descanso             — Período de descanso post-ciclo (configurable, default 90 días)
  pendiente_reactivacion  — Descanso concluido, elegible para UN mensaje de reactivación
  inactivo                — Desactivado definitivamente (máx. reactivaciones alcanzado)
  baja_voluntaria         — Opt-out explícito del suscriptor

Reglas de transición (OBJ1):
  R1  Formulario con consentimiento                         → pendiente_verificacion
  R2  OTP verificado (sin operación)                        → activo inicial (30d)
  R2b OTP verificado (con operación completada)             → activo cliente (60d)
  R3  activo inicial + operación encontrada                 → activo cliente (upgrade, mismo ciclo)
  R4  activo cliente + renovación window + nueva operación  → activo cliente (nuevo ciclo)
  R5  activo + ciclo vencido sin renovación                 → en_descanso
  R6  en_descanso + 90 días                                 → pendiente_reactivacion
  R7  pendiente_reactivacion + nueva operación              → activo cliente (nuevo ciclo)
  R8  max_reactivaciones alcanzado                          → inactivo
  R9  Opt-out explícito (cualquier estado)                  → baja_voluntaria
  R10 baja_voluntaria + nueva solicitud                     → pendiente_verificacion

Reactivación comercial (OBJ 4):
  - `reactivacion_notificada`: True si ya se envió el único mensaje de reactivación del ciclo.
  - Solo UN contacto permitido por ciclo pendiente_reactivacion.
  - No reinicia envíos periódicos hasta nueva operación completada.
  - Una baja revocada NUNCA se puede reactivar desde el motor comercial.

Independencia de segmento (OBJ 4):
  - Los suscriptores activos omiten los grupos A-E, frecuencia_min_dias y
    max_contactos_sin_respuesta del motor comercial general.
  - Mantienen: consentimiento, presupuesto, ventana horaria, feriados, killswitch.
"""
import uuid as _uuid_lib
from app.extensions import db
from app.utils.formatters import now_peru

ESTADOS_VALIDOS = frozenset({
    'pendiente_verificacion',
    'en_evaluacion',
    'activo',
    'en_descanso',
    'pendiente_reactivacion',
    'inactivo',
    'baja_voluntaria',
})

FRECUENCIAS_VALIDAS = frozenset({
    'diario',
    'tres_veces_semana',
    'semanal',
    'quincenal',
    'mensual',
})

# Frecuencias en días mínimos entre envíos (referencia interna)
FRECUENCIA_A_DIAS: dict[str, int] = {
    'diario':            1,
    'tres_veces_semana': 2,
    'semanal':           7,
    'quincenal':         14,
    'mensual':           30,
}

# Etiquetas en español para UI
FRECUENCIA_LABEL: dict[str, str] = {
    'diario':            'Diario',
    'tres_veces_semana': '3 veces por semana',
    'semanal':           'Semanal',
    'quincenal':         'Quincenal',
    'mensual':           'Mensual',
}


class WaSuscriptor(db.Model):
    __tablename__ = 'wa_suscriptores'

    id              = db.Column(db.Integer,     primary_key=True)
    uuid            = db.Column(db.String(36),  unique=True, nullable=False,
                                default=lambda: str(_uuid_lib.uuid4()))

    # Identificación
    numero          = db.Column(db.String(15),  nullable=False, index=True)
    nombre          = db.Column(db.String(300), nullable=True)   # nombre personal o razón social
    email           = db.Column(db.String(255), nullable=True,   index=True)
    ruc             = db.Column(db.String(15),  nullable=True)
    dni             = db.Column(db.String(12),  nullable=True)

    # Vínculo con prospecto y cliente (nullable — puede no existir en DB aún)
    prospecto_id    = db.Column(db.Integer, db.ForeignKey('wa_prospectos_base.id',
                                ondelete='SET NULL'), nullable=True)
    client_id       = db.Column(db.Integer, db.ForeignKey('clients.id',
                                ondelete='SET NULL'), nullable=True)
    # Última operación completada vinculada
    operation_id    = db.Column(db.Integer, db.ForeignKey('operations.id',
                                ondelete='SET NULL'), nullable=True)

    # Estado del ciclo de vida
    estado          = db.Column(db.String(50),  nullable=False,
                                default='pendiente_verificacion', index=True)

    # Preferencia de frecuencia
    frecuencia      = db.Column(db.String(30),  nullable=False, default='semanal')

    # Verificación OTP del número WA
    otp_codigo       = db.Column(db.String(10),  nullable=True)
    otp_expira_en    = db.Column(db.DateTime,    nullable=True)
    otp_verificado   = db.Column(db.Boolean,     nullable=False, default=False)
    # OTP hardening: intentos + cooldown de reenvío
    otp_intentos     = db.Column(db.Integer,     nullable=False, default=0)   # intentos contra OTP actual (max 5)
    otp_ultimo_envio = db.Column(db.DateTime,    nullable=True)               # último envío (cooldown 60s entre reenvíos)

    # Consentimiento (texto aprobado y fecha)
    version_texto   = db.Column(db.String(50),  nullable=True)
    fecha_consentimiento = db.Column(db.DateTime, nullable=True)
    ip_consentimiento    = db.Column(db.String(45), nullable=True)

    # Ciclo de vida comercial
    ciclo_actual        = db.Column(db.Integer,  nullable=False, default=0)   # nro de ciclo/reactivación
    ciclo_inicio_en     = db.Column(db.DateTime, nullable=True)               # inicio del ciclo activo
    ciclo_vence_en      = db.Column(db.DateTime, nullable=True)               # fin del período de evaluación
    descanso_hasta      = db.Column(db.DateTime, nullable=True)               # fin del período de descanso
    reactivaciones      = db.Column(db.Integer,  nullable=False, default=0)   # veces reactivado

    # Control de envíos
    ultimo_envio        = db.Column(db.DateTime, nullable=True)
    total_enviados      = db.Column(db.Integer,  nullable=False, default=0)

    # Reactivación comercial (OBJ 4)
    # True si ya se envió el mensaje de reactivación en el ciclo pendiente_reactivacion actual.
    # Se resetea a False cuando el ciclo pasa a activo o cuando entra en un nuevo descanso.
    reactivacion_notificada = db.Column(db.Boolean, nullable=False, default=False)

    # Baja voluntaria
    fecha_baja          = db.Column(db.DateTime, nullable=True)
    motivo_baja         = db.Column(db.String(500), nullable=True)

    # Metadatos de origen
    canal_origen        = db.Column(db.String(50),  nullable=True)   # web | chatbot | admin
    referrer            = db.Column(db.String(500), nullable=True)
    user_agent          = db.Column(db.String(500), nullable=True)

    # Timestamps
    creado_en           = db.Column(db.DateTime, default=now_peru, nullable=False)
    actualizado_en      = db.Column(db.DateTime, default=now_peru,
                                    onupdate=now_peru, nullable=False)

    historial = db.relationship('WaSuscriptorHistorial', backref='suscriptor',
                                cascade='all, delete-orphan', lazy='dynamic',
                                order_by='WaSuscriptorHistorial.creado_en')

    __table_args__ = (
        db.Index('ix_wa_suscriptores_numero_estado', 'numero', 'estado'),
        db.Index('ix_wa_suscriptores_estado_vence',  'estado', 'ciclo_vence_en'),
        db.Index('ix_wa_suscriptores_descanso',       'estado', 'descanso_hasta'),
    )

    @property
    def esta_activo(self) -> bool:
        return self.estado == 'activo'

    @property
    def elegible_envio(self) -> bool:
        """True si está activo con consentimiento verificado."""
        return self.estado == 'activo' and self.otp_verificado

    @property
    def frecuencia_dias(self) -> int:
        return FRECUENCIA_A_DIAS.get(self.frecuencia, 7)

    @property
    def frecuencia_label(self) -> str:
        return FRECUENCIA_LABEL.get(self.frecuencia, self.frecuencia)

    def __repr__(self):
        return f'<WaSuscriptor {self.numero} {self.estado} ciclo={self.ciclo_actual}>'


class WaSuscriptorHistorial(db.Model):
    __tablename__ = 'wa_suscriptores_historial'

    id              = db.Column(db.Integer, primary_key=True)
    suscriptor_id   = db.Column(db.Integer, db.ForeignKey('wa_suscriptores.id',
                                ondelete='CASCADE'), nullable=False)
    estado_anterior = db.Column(db.String(50), nullable=True)
    estado_nuevo    = db.Column(db.String(50), nullable=False)
    actor           = db.Column(db.String(200), nullable=True)   # 'web' | 'sistema' | 'admin:user'
    motivo          = db.Column(db.String(500), nullable=True)
    datos_extra     = db.Column(db.Text, nullable=True)           # JSON string para contexto adicional
    creado_en       = db.Column(db.DateTime, default=now_peru, nullable=False)

    __table_args__ = (
        db.Index('ix_wa_suscriptores_historial_sus', 'suscriptor_id'),
        db.Index('ix_wa_suscriptores_historial_ts',  'creado_en'),
    )

    def __repr__(self):
        return (f'<WaSuscriptorHistorial {self.suscriptor_id} '
                f'{self.estado_anterior}→{self.estado_nuevo}>')
