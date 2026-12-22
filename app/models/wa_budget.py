"""
WaBudgetPeriod + WaBudgetReservation — Control presupuestario del motor WA.

Flujo de reserva:
  1. Antes de enviar: WaBudgetService.reservar(numero) → uuid (si hay presupuesto)
  2. Meta exitoso + marcar_enviado OK: WaBudgetService.confirmar(uuid)
  3. Meta falló / resultado incierto: WaBudgetService.liberar(uuid)

Distinción de costos:
  estimado   = costo proyectado al inicio del periodo
  reservado  = comprometido para envíos en progreso (pre-send)
  confirmado = efectivamente incurrido (Meta confirmó entrega)
  pendiente  = enviado a Meta pero sin confirmación de entrega aún
"""
import uuid as _uuid_lib
from decimal import Decimal
from app.extensions import db
from app.utils.formatters import now_peru


class WaBudgetPeriod(db.Model):
    __tablename__ = 'wa_budget_period'

    id                  = db.Column(db.Integer,       primary_key=True)
    anio                = db.Column(db.Integer,       nullable=False)
    mes                 = db.Column(db.Integer,       nullable=False)
    presupuesto_soles   = db.Column(db.Numeric(10,2), nullable=False, default=Decimal('300.00'))
    tarifa_usd          = db.Column(db.Numeric(10,4), nullable=True)
    tipo_cambio         = db.Column(db.Numeric(10,4), nullable=True)
    costo_estimado      = db.Column(db.Numeric(10,2), nullable=False, default=Decimal('0'))
    costo_reservado     = db.Column(db.Numeric(10,2), nullable=False, default=Decimal('0'))
    costo_confirmado    = db.Column(db.Numeric(10,2), nullable=False, default=Decimal('0'))
    costo_pendiente     = db.Column(db.Numeric(10,2), nullable=False, default=Decimal('0'))
    mensajes_enviados   = db.Column(db.Integer,       nullable=False, default=0)
    alerta_50_enviada   = db.Column(db.Boolean,       nullable=False, default=False)
    alerta_75_enviada   = db.Column(db.Boolean,       nullable=False, default=False)
    alerta_90_enviada   = db.Column(db.Boolean,       nullable=False, default=False)
    alerta_100_enviada  = db.Column(db.Boolean,       nullable=False, default=False)
    creado_en           = db.Column(db.DateTime,      default=now_peru, nullable=False)

    reservaciones = db.relationship('WaBudgetReservation', backref='periodo',
                                    cascade='all, delete-orphan', lazy='dynamic')

    __table_args__ = (
        db.UniqueConstraint('anio', 'mes', name='uq_wa_budget_period_anio_mes'),
    )

    @property
    def presupuesto_comprometido(self) -> Decimal:
        """Reservado + confirmado + pendiente."""
        return (
            (self.costo_reservado  or Decimal('0')) +
            (self.costo_confirmado or Decimal('0')) +
            (self.costo_pendiente  or Decimal('0'))
        )

    @property
    def presupuesto_disponible(self) -> Decimal:
        return max(Decimal('0'), self.presupuesto_soles - self.presupuesto_comprometido)

    @property
    def porcentaje_consumido(self) -> float:
        if not self.presupuesto_soles:
            return 0.0
        return float(self.presupuesto_comprometido / self.presupuesto_soles * 100)

    def __repr__(self):
        return f'<WaBudgetPeriod {self.anio}-{self.mes:02d} S/{self.presupuesto_disponible:.2f} disp.>'


class WaBudgetReservation(db.Model):
    __tablename__ = 'wa_budget_reservation'

    id                   = db.Column(db.Integer,       primary_key=True)
    uuid                 = db.Column(db.String(36),    unique=True, nullable=False,
                                     default=lambda: str(_uuid_lib.uuid4()))
    periodo_id           = db.Column(db.Integer,       db.ForeignKey('wa_budget_period.id',
                                     ondelete='CASCADE'), nullable=False)
    numero               = db.Column(db.String(15),    nullable=False)
    monto_reservado_soles= db.Column(db.Numeric(10,4), nullable=False)
    # estado: pendiente | confirmado | liberado | fallido
    estado               = db.Column(db.String(20),    nullable=False, default='pendiente')
    campana_ref          = db.Column(db.String(100),   nullable=True)
    creado_en            = db.Column(db.DateTime,      default=now_peru, nullable=False)
    liberado_en          = db.Column(db.DateTime,      nullable=True)

    __table_args__ = (
        db.Index('ix_wa_budget_reservation_numero', 'numero'),
        db.Index('ix_wa_budget_reservation_estado', 'estado'),
    )

    def __repr__(self):
        return f'<WaBudgetReservation {self.uuid[:8]} {self.numero} {self.estado}>'
