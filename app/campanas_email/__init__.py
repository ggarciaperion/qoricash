"""
campanas_email — Backend Flask del Centro de Campañas Email de QoriCash.

Responsabilidad: recibir eventos del worker (T1), persistir en PostgreSQL
y exponer API de lectura para el dashboard (T3).

Blueprints registrados:
  - campanas_ingest_bp  : POST /api/sync/campana/* (worker → Flask)
  - campanas_api_bp     : GET/POST /api/campanas/* (dashboard + control)

Registro en app/__init__.py (instrucciones en docs/campanas_email_backend/REGISTRO_BLUEPRINT.md):
  from app.campanas_email import campanas_ingest_bp, campanas_api_bp
  app.register_blueprint(campanas_ingest_bp)
  app.register_blueprint(campanas_api_bp)
"""
from app.campanas_email.routes_ingest import campanas_ingest_bp
from app.campanas_email.routes_dashboard import campanas_api_bp, campanas_page_bp

__all__ = ["campanas_ingest_bp", "campanas_api_bp", "campanas_page_bp"]
