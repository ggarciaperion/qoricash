"""
Modelo WaMessage — Mensajes de WhatsApp CRM
"""
from app.extensions import db
from app.utils.formatters import now_peru


class WaMessage(db.Model):
    __tablename__ = 'wa_messages'

    id        = db.Column(db.Integer, primary_key=True)
    numero    = db.Column(db.String(25),  nullable=False, index=True)
    nombre    = db.Column(db.String(120), default='')
    empresa   = db.Column(db.String(200), default='')
    mensaje   = db.Column(db.Text,        nullable=False)
    direccion = db.Column(db.String(10),  nullable=False)  # 'entrante' | 'saliente' | 'interna'
    wa_id          = db.Column(db.String(120), default='')
    estado_entrega = db.Column(db.String(20),  default='')   # aceptado|incierto|enviado|entregado|leido|fallido
    client_msg_id  = db.Column(db.String(64),  default='')   # UUID generado en frontend para dedup
    leido          = db.Column(db.Boolean,     default=False)
    media_id         = db.Column(db.String(120), default='')   # WhatsApp media_id para proxy
    media_tipo       = db.Column(db.String(20),  default='')   # image|audio|video|document|sticker
    media_local_path = db.Column(db.String(512), default='')   # URL persistente (Cloudinary) del archivo KYC
    tipo             = db.Column(db.String(20),  default='mensaje')  # 'mensaje' | 'nota_interna'
    origen           = db.Column(db.String(20),  default='bot')      # 'bot' | 'campaña' | 'asesor'
    created_at       = db.Column(db.DateTime,   default=now_peru, nullable=False)

    def to_dict(self):
        return {
            'id':         self.id,
            'numero':     self.numero,
            'nombre':     self.nombre,
            'empresa':    self.empresa,
            'mensaje':    self.mensaje,
            'direccion':  self.direccion,
            'wa_id':      self.wa_id or '',
            'estado_entrega': self.estado_entrega or '',
            'leido':      self.leido,
            'media_id':         self.media_id or '',
            'media_tipo':       self.media_tipo or '',
            'media_local_path': self.media_local_path or '',
            'tipo':       self.tipo or 'mensaje',
            'origen':     self.origen or 'bot',
            'created_at': self.created_at.strftime('%d/%m/%Y %H:%M') if self.created_at else '',
        }
