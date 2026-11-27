"""
Estudio Creativo — Modelo de proyectos creativos con canvas de nodos.
"""
import json
from app.extensions import db
from app.utils.formatters import now_peru


class CreativeProject(db.Model):
    """
    Proyecto creativo persistente.

    El canvas_data guarda el estado completo del canvas Drawflow:
      { "drawflow": { "Home": { "data": { "<id>": { ...nodo... } } } } }

    Las conversaciones con IA por nodo se almacenan en:
      { "<node_key>": [ {"role": "user"|"assistant", "content": "..."}, ... ] }

    Los resultados previos de cada nodo se conservan en:
      { "<node_key>": [ { "timestamp": "...", "content": "..." }, ... ] }
    """
    __tablename__ = 'creative_projects'

    id               = db.Column(db.Integer, primary_key=True)
    nombre           = db.Column(db.String(300), nullable=False)
    objetivo         = db.Column(db.Text)
    pilar            = db.Column(db.String(50))
    # mercados | educacion | marca | comercial | interaccion
    estado           = db.Column(db.String(30), default='en_desarrollo')
    # borrador | en_desarrollo | listo | archivado
    plantilla_origen = db.Column(db.String(100))

    # Canvas Drawflow completo serializado
    canvas_data      = db.Column(db.JSON, default=dict)

    # Contexto creativo acumulado (briefing, notas, decisiones)
    contexto         = db.Column(db.Text, default='')

    # Historial de conversaciones IA por nodo { "node_key": [{role, content}...] }
    conversaciones   = db.Column(db.JSON, default=dict)

    # Resultados históricos por nodo { "node_key": [{timestamp, content, version}...] }
    resultados_hist  = db.Column(db.JSON, default=dict)

    # Contexto visual compartido entre escenas (continuidad visual del storyboard)
    # { paleta_general, colores_recurrentes, movimientos_camara, iluminacion_predominante, ... }
    contexto_visual  = db.Column(db.JSON, default=dict)

    # Versión de autosave (incrementa en cada PATCH, evita overwrites antiguos)
    version          = db.Column(db.Integer, default=1)

    created_by       = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at       = db.Column(db.DateTime, default=now_peru)
    updated_at       = db.Column(db.DateTime, default=now_peru, onupdate=now_peru)

    # Propuestas generadas desde este proyecto
    # foreign_keys inferido automáticamente (único FK de ContentProposal a creative_projects)
    propuestas = db.relationship(
        'ContentProposal',
        backref='proyecto',
        lazy='dynamic',
    )

    # ── Helpers ───────────────────────────────────────────────────────────────

    @property
    def pilar_label(self):
        return {
            'mercados':    'Mercados',
            'educacion':   'Educacion financiera',
            'marca':       'Marca',
            'comercial':   'Comercial',
            'interaccion': 'Interaccion',
        }.get(self.pilar or '', self.pilar or 'General')

    @property
    def estado_badge(self):
        return {
            'borrador':       ('secondary', 'Borrador'),
            'en_desarrollo':  ('primary',   'En desarrollo'),
            'listo':          ('success',   'Listo'),
            'archivado':      ('secondary', 'Archivado'),
        }.get(self.estado or 'borrador', ('secondary', self.estado))

    def get_conversacion(self, node_key: str) -> list:
        conv = self.conversaciones or {}
        return conv.get(node_key, [])

    def set_conversacion(self, node_key: str, messages: list):
        conv = dict(self.conversaciones or {})
        # Límite: 20 turnos por nodo (evitar context overflow)
        conv[node_key] = messages[-20:]
        self.conversaciones = conv

    def get_contexto_visual(self) -> dict:
        return dict(self.contexto_visual or {})

    def set_contexto_visual(self, ctx: dict):
        self.contexto_visual = dict(ctx or {})

    def add_resultado_historico(self, node_key: str, content: str):
        """Guarda una versión anterior del resultado de un nodo antes de regenerar."""
        hist = dict(self.resultados_hist or {})
        if node_key not in hist:
            hist[node_key] = []
        # Mantener últimas 5 versiones
        hist[node_key] = (hist[node_key] + [{
            'timestamp': now_peru().isoformat(),
            'content': content[:5000],
            'version': len(hist[node_key]) + 1,
        }])[-5:]
        self.resultados_hist = hist

    def to_dict(self):
        badge_cls, badge_lbl = self.estado_badge
        props_count = self.propuestas.count() if self.propuestas else 0
        return {
            'id':              self.id,
            'nombre':          self.nombre,
            'objetivo':        self.objetivo,
            'pilar':           self.pilar,
            'pilar_label':     self.pilar_label,
            'estado':          self.estado,
            'estado_label':    badge_lbl,
            'estado_class':    badge_cls,
            'plantilla_origen': self.plantilla_origen,
            'contexto':        self.contexto,
            'contexto_visual': self.contexto_visual or {},
            'version':         self.version,
            'propuestas_count': props_count,
            'created_at':      self.created_at.strftime('%d/%m/%Y %H:%M') if self.created_at else '',
            'updated_at':      self.updated_at.strftime('%d/%m/%Y %H:%M') if self.updated_at else '',
        }
