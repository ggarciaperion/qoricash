"""
WaConsent — Consentimiento explícito para comunicaciones de marketing WhatsApp.

Principios:
- Estado inicial de todo contacto sin evidencia: 'sin_autorizacion'.
- La revocación prevalece sobre cualquier sincronización posterior.
- Un email previo o una sesión de chatbot NO constituyen autorización.
- Canales: whatsapp | email | web | registro_cliente | manual_admin
- Finalidades: marketing_wa | tc_wa | noticias_wa
- Estados: sin_autorizacion | pendiente | autorizado | revocado | expirado | bloqueado
"""
import uuid as _uuid_lib
from app.extensions import db
from app.utils.formatters import now_peru

ESTADOS_VALIDOS = frozenset({
    'sin_autorizacion', 'pendiente', 'autorizado',
    'revocado', 'expirado', 'bloqueado',
})
CANALES_VALIDOS = frozenset({
    'whatsapp', 'email', 'web', 'registro_cliente', 'manual_admin',
})
FINALIDADES_VALIDAS = frozenset({
    'marketing_wa', 'tc_wa', 'noticias_wa',
})


class WaConsent(db.Model):
    __tablename__ = 'wa_consent'

    id               = db.Column(db.Integer, primary_key=True)
    uuid             = db.Column(db.String(36), unique=True, nullable=False,
                                 default=lambda: str(_uuid_lib.uuid4()))
    numero           = db.Column(db.String(15), nullable=False, index=True)
    prospecto_id     = db.Column(db.Integer, db.ForeignKey('wa_prospectos_base.id',
                                 ondelete='SET NULL'), nullable=True)
    empresa          = db.Column(db.String(300), nullable=True)
    ruc              = db.Column(db.String(15),  nullable=True)
    canal            = db.Column(db.String(50),  nullable=False)
    finalidad        = db.Column(db.String(100), nullable=False)
    estado           = db.Column(db.String(50),  nullable=False, default='sin_autorizacion')
    fecha_aceptacion = db.Column(db.DateTime,    nullable=True)
    fuente           = db.Column(db.String(100), nullable=True)
    version_texto    = db.Column(db.String(50),  nullable=True)
    evidencia        = db.Column(db.Text,        nullable=True)   # JSON string
    fecha_revocacion = db.Column(db.DateTime,    nullable=True)
    motivo_revocacion= db.Column(db.String(500), nullable=True)
    creado_en        = db.Column(db.DateTime, default=now_peru, nullable=False)
    actualizado_en   = db.Column(db.DateTime, default=now_peru, onupdate=now_peru, nullable=False)

    historial = db.relationship('WaConsentHistorial', backref='consent',
                                cascade='all, delete-orphan', lazy='dynamic')

    __table_args__ = (
        db.Index('ix_wa_consent_numero_finalidad', 'numero', 'finalidad'),
        db.Index('ix_wa_consent_estado', 'estado'),
    )

    @property
    def esta_autorizado(self) -> bool:
        return self.estado == 'autorizado'

    def __repr__(self):
        return f'<WaConsent {self.numero} {self.finalidad}={self.estado}>'


class WaConsentHistorial(db.Model):
    __tablename__ = 'wa_consent_historial'

    id              = db.Column(db.Integer, primary_key=True)
    consent_id      = db.Column(db.Integer, db.ForeignKey('wa_consent.id',
                                ondelete='CASCADE'), nullable=False)
    estado_anterior = db.Column(db.String(50), nullable=True)
    estado_nuevo    = db.Column(db.String(50), nullable=False)
    actor           = db.Column(db.String(200), nullable=True)
    motivo          = db.Column(db.String(500), nullable=True)
    creado_en       = db.Column(db.DateTime, default=now_peru, nullable=False)

    __table_args__ = (
        db.Index('ix_wa_consent_historial_consent', 'consent_id'),
    )

    def __repr__(self):
        return f'<WaConsentHistorial {self.consent_id} {self.estado_anterior}→{self.estado_nuevo}>'
