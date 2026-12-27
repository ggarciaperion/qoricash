"""
WaCommercialConfig — Parámetros del motor comercial WA configurables desde el CRM.

WA_MARKETING_ENABLED sigue siendo el interruptor de seguridad superior (env var).
Ninguna configuración aquí puede activar envíos si WA_MARKETING_ENABLED=false.

Claves predeterminadas:
  capacidad_diaria_max          300        int    Máximo mensajes/día absoluto
  volumen_inicial               25         int    Volumen de arranque
  frecuencia_min_dias           7          int    Días mínimos entre contactos al mismo número
  max_contactos_sin_respuesta   3          int    Contactos consecutivos sin respuesta antes de descanso
  descanso_dias                 90         int    Días de descanso tras alcanzar max sin respuesta
  dias_operativos               1,2,3,4,5  str    Días (0=dom,1=lun,...,6=sab) — solo lun-vie
  ventana_inicio                09:30      str    Inicio ventana Lima HH:MM
  ventana_fin                   14:30      str    Fin ventana Lima HH:MM
  presupuesto_mensual_soles     300.00     float  Presupuesto mensual en S/
  tarifa_referencia_usd         0.0703     float  Costo estimado por mensaje (Meta Peru marketing)
  moneda_facturacion            USD        str    Moneda de facturación Meta
  tipo_cambio_presupuesto       3.75       float  T/C USD→PEN para planificación (NO usar para TC comercial)
  periodo_inicial_dias          30         int    Días del ciclo inicial (suscriptor nuevo, sin operación)
  periodo_evaluacion_dias       60         int    Días del ciclo cliente (suscriptor con operación vinculada)
"""
from app.extensions import db
from app.utils.formatters import now_peru

DEFAULTS: dict = {
    'capacidad_diaria_max':         ('300',      'integer', 'Máximo mensajes WA por día'),
    'volumen_inicial':              ('25',       'integer', 'Volumen de arranque diario'),
    'frecuencia_min_dias':          ('7',        'integer', 'Días mínimos entre contactos al mismo número'),
    'max_contactos_sin_respuesta':  ('3',        'integer', 'Contactos consecutivos sin respuesta antes de descanso'),
    'descanso_dias':                ('90',       'integer', 'Días de descanso tras agotar contactos sin respuesta'),
    'dias_operativos':              ('1,2,3,4,5','string',  'Días operativos (0=dom,1=lun,…,6=sab)'),
    'ventana_inicio':               ('09:30',    'string',  'Inicio de ventana de envío Lima HH:MM'),
    'ventana_fin':                  ('14:30',    'string',  'Fin de ventana de envío Lima HH:MM'),
    'presupuesto_mensual_soles':    ('300.00',   'float',   'Presupuesto mensual en Soles'),
    'tarifa_referencia_usd':        ('0.0703',   'float',   'Tarifa de referencia por mensaje en USD (Peru marketing)'),
    'moneda_facturacion':           ('USD',      'string',  'Moneda de facturación Meta'),
    'tipo_cambio_presupuesto':      ('3.75',     'float',   'T/C USD→PEN para planificación de presupuesto'),
    # costo_por_mensaje en PEN: tarifa_referencia_usd × tipo_cambio_presupuesto = 0.0703 × 3.75 = 0.2636
    # OBJ 5: este valor se sobreescribe automáticamente por sync_costo_por_mensaje() en ensure_defaults().
    # El valor en DEFAULTS es solo el fallback inicial antes del primer ensure_defaults().
    'costo_por_mensaje':            ('0.2636',   'float',   'Costo estimado por mensaje en PEN (derivado: tarifa × T/C — sincronizado automáticamente)'),
    'pausa_activa':                 ('false',    'boolean', 'Pausa dinámica de envíos WA (sin reinicio del proceso — independiente de chatbot/email)'),
    # ── Fase 3B — Gestión de suscriptores ──────────────────────────────────────
    'periodo_inicial_dias':         ('30',       'integer', 'Días del ciclo inicial sin operación (suscriptor nuevo verificado)'),
    'periodo_evaluacion_dias':      ('60',       'integer', 'Días del ciclo cliente (suscriptor con operación completada vinculada)'),
    'renovacion_operacion_dias':    ('7',        'integer', 'Días antes del vencimiento para buscar renovación de operación'),
    'periodo_descanso_suscriptor_dias': ('90',   'integer', 'Días de descanso obligatorio post-ciclo antes de reactivación'),
    'max_reactivaciones':           ('3',        'integer', 'Máximo de ciclos de reactivación permitidos por suscriptor'),
    'frecuencias_disponibles':      ('diario,tres_veces_semana,semanal,quincenal,mensual',
                                     'string',   'Frecuencias ofrecidas en el formulario de suscripción (CSV)'),
    # Scheduler interno de ciclo de vida (OBJ 1)
    'lifecycle_ultima_ejecucion':   ('',         'string',  'Fecha (YYYY-MM-DD) de la última ejecución del scheduler de ciclo de vida suscriptores'),
}


class WaCommercialConfig(db.Model):
    __tablename__ = 'wa_commercial_config'

    clave          = db.Column(db.String(100), primary_key=True)
    valor          = db.Column(db.Text,        nullable=False)
    tipo           = db.Column(db.String(20),  nullable=False, default='string')
    descripcion    = db.Column(db.String(500), nullable=True)
    modificado_por = db.Column(db.String(200), nullable=True)
    valor_anterior = db.Column(db.Text,        nullable=True)
    creado_en      = db.Column(db.DateTime,    default=now_peru, nullable=False)
    actualizado_en = db.Column(db.DateTime,    default=now_peru, onupdate=now_peru, nullable=False)

    @staticmethod
    def get(clave: str, default=None):
        """Obtiene valor tipado; retorna default si no existe."""
        row = db.session.get(WaCommercialConfig, clave)
        if not row:
            if clave in DEFAULTS:
                raw, tipo, _ = DEFAULTS[clave]
                return WaCommercialConfig._cast(raw, tipo)
            return default
        return WaCommercialConfig._cast(row.valor, row.tipo)

    @staticmethod
    def set(clave: str, valor, usuario: str = None) -> 'WaCommercialConfig':
        """Crea o actualiza un parámetro. Registra valor anterior."""
        row = db.session.get(WaCommercialConfig, clave)
        valor_str = str(valor)
        if row:
            row.valor_anterior = row.valor
            row.valor          = valor_str
            row.modificado_por = usuario
            row.actualizado_en = now_peru()
        else:
            tipo = DEFAULTS.get(clave, (None, 'string', None))[1]
            desc = DEFAULTS.get(clave, (None, None, None))[2]
            row  = WaCommercialConfig(
                clave=clave, valor=valor_str, tipo=tipo,
                descripcion=desc, modificado_por=usuario,
            )
            db.session.add(row)
        db.session.flush()
        return row

    @staticmethod
    def _cast(valor: str, tipo: str):
        try:
            if tipo == 'integer':
                return int(valor)
            if tipo == 'float':
                return float(valor)
            if tipo == 'boolean':
                return valor.lower() in ('true', '1', 'yes', 'si')
            return valor
        except (ValueError, TypeError):
            return valor

    @staticmethod
    def ensure_defaults():
        """Inserta defaults que falten y sincroniza valores obsoletos. Idempotente."""
        for clave, (valor, tipo, desc) in DEFAULTS.items():
            if not db.session.get(WaCommercialConfig, clave):
                db.session.add(WaCommercialConfig(
                    clave=clave, valor=valor, tipo=tipo, descripcion=desc,
                ))
        db.session.flush()
        WaCommercialConfig.sync_stale_defaults()
        # OBJ 5 — mantener costo_por_mensaje sincronizado con tarifa × TC
        # Evita que el valor antiguo (0.2639) permanezca tras insertar defaults
        try:
            from app.services.wa_budget_service import sync_costo_por_mensaje
            sync_costo_por_mensaje()
        except Exception:
            pass  # No bloquear el arranque si hay error aquí

    @staticmethod
    def sync_stale_defaults():
        """
        Actualiza filas con valores obsoletos de versiones anteriores.
        Idempotente — solo toca filas cuyo valor coincide exactamente con el
        valor antiguo conocido y cuyo modificado_por es None (no fue editado manualmente).

        Cambios cubiertos:
          ventana_fin: '12:30' → '14:30' (Fase 3 — fuente única de verdad)
        """
        _STALE = {
            'max_contactos_sin_respuesta': ('4', '3'),
            'ventana_fin': ('12:30', '14:30'),
        }
        for clave, (old_val, new_val) in _STALE.items():
            row = db.session.get(WaCommercialConfig, clave)
            if row and row.valor == old_val and row.modificado_por is None:
                row.valor_anterior = row.valor
                row.valor = new_val
                row.modificado_por = 'sistema:sync_defaults_fase3'
                row.actualizado_en = now_peru()
        db.session.flush()

    def __repr__(self):
        return f'<WaCommercialConfig {self.clave}={self.valor}>'
