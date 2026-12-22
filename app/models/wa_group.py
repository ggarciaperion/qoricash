"""
WaGroupAssignment + WaScheduleLock — Grupos semanales y bloqueo de idempotencia.

Grupos semanales:
  A → lunes     (weekday 0)
  B → martes    (weekday 1)
  C → miércoles (weekday 2)
  D → jueves    (weekday 3)
  E → viernes   (weekday 4)

La asignación es persistente y equitativa (round-robin por orden de alta).
No se reasigna salvo que el administrador lo solicite explícitamente.

WaScheduleLock garantiza que un día con ejecución completada no se reprocese
aunque el Worker reinicie múltiples veces.
"""
from app.extensions import db
from app.utils.formatters import now_peru

GRUPO_POR_DIA = {0: 'A', 1: 'B', 2: 'C', 3: 'D', 4: 'E'}  # weekday → grupo
DIA_POR_GRUPO = {'A': 0, 'B': 1, 'C': 2, 'D': 3, 'E': 4}   # grupo → weekday
GRUPOS = ('A', 'B', 'C', 'D', 'E')


class WaGroupAssignment(db.Model):
    __tablename__ = 'wa_group_assignment'

    id                        = db.Column(db.Integer,  primary_key=True)
    numero                    = db.Column(db.String(15), unique=True, nullable=False, index=True)
    grupo                     = db.Column(db.String(1),  nullable=False)
    asignado_en               = db.Column(db.DateTime,   default=now_peru, nullable=False)
    contactos_sin_respuesta   = db.Column(db.Integer,    nullable=False, default=0)
    ultimo_contacto           = db.Column(db.DateTime,   nullable=True)
    proximo_contacto_no_antes = db.Column(db.DateTime,   nullable=True)
    en_descanso_hasta         = db.Column(db.DateTime,   nullable=True)
    activo                    = db.Column(db.Boolean,    nullable=False, default=True)

    __table_args__ = (
        db.Index('ix_wa_group_assignment_grupo',  'grupo'),
        db.Index('ix_wa_group_assignment_activo', 'activo'),
    )

    @property
    def en_descanso(self) -> bool:
        if not self.en_descanso_hasta:
            return False
        from app.utils.formatters import now_peru
        return self.en_descanso_hasta > now_peru()

    def __repr__(self):
        return f'<WaGroupAssignment {self.numero} grupo={self.grupo} activo={self.activo}>'


class WaScheduleLock(db.Model):
    __tablename__ = 'wa_schedule_lock'

    id                    = db.Column(db.Integer,       primary_key=True)
    fecha                 = db.Column(db.Date,          unique=True, nullable=False)
    # estado: en_progreso | completado | fallido
    estado                = db.Column(db.String(20),    nullable=False, default='en_progreso')
    iniciado_en           = db.Column(db.DateTime,      nullable=True)
    completado_en         = db.Column(db.DateTime,      nullable=True)
    enviados              = db.Column(db.Integer,       nullable=False, default=0)
    excluidos             = db.Column(db.Integer,       nullable=False, default=0)
    presupuesto_consumido = db.Column(db.Numeric(10,4), nullable=False, default=0)
    worker_id             = db.Column(db.String(100),   nullable=True)
    # heartbeat_en: actualizado periódicamente por el Worker propietario.
    # Si > LOCK_STALE_MIN minutos sin actualizar → lock considerado abandonado.
    heartbeat_en          = db.Column(db.DateTime,      nullable=True)
    creado_en             = db.Column(db.DateTime,      default=now_peru, nullable=False)

    LOCK_STALE_MIN = 10  # lock sin heartbeat por más de esto → considerado stale

    @property
    def esta_completado(self) -> bool:
        return self.estado == 'completado'

    def __repr__(self):
        return f'<WaScheduleLock {self.fecha} {self.estado} env={self.enviados}>'
