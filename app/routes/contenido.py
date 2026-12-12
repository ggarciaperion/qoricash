"""
Módulo de Contenido — /contenido
==================================
Agente creativo que propone, genera imágenes y gestiona el flujo de aprobación
para publicaciones en redes sociales de Qoricash.

Roles con acceso: Master, Presidente de Negocios, Middle Office
"""

import json
import logging
from datetime import datetime
from functools import wraps
from hashlib import sha256
from pathlib import Path

from flask import (Blueprint, render_template, request, jsonify,
                   redirect, url_for, abort, send_file, current_app)
from flask_login import login_required, current_user
from app.extensions import db, csrf
from app.utils.formatters import now_peru

log = logging.getLogger(__name__)

contenido_bp = Blueprint('contenido', __name__, url_prefix='/contenido')

_ALLOWED_ROLES = {'Master', 'Presidente de Negocios', 'Middle Office'}


def _require_access(f):
    @wraps(f)
    def _wrap(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role not in _ALLOWED_ROLES:
            abort(403)
        # Bloquear usuarios inactivos (is_active de UserMixin siempre True; verificar status real)
        if getattr(current_user, 'status', 'Activo') != 'Activo':
            abort(403)
        return f(*args, **kwargs)
    return login_required(_wrap)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _get_proposals(network=None, status=None, date_from=None, date_to=None):
    from app.models.content_proposal import ContentProposal
    q = ContentProposal.query.order_by(ContentProposal.created_at.desc())
    if network:
        q = q.filter_by(network=network)
    if status:
        q = q.filter_by(status=status)
    if date_from:
        try:
            df = datetime.strptime(date_from, '%Y-%m-%d')
            q = q.filter(ContentProposal.created_at >= df)
        except ValueError:
            pass
    if date_to:
        try:
            dt_ = datetime.strptime(date_to, '%Y-%m-%d')
            q = q.filter(ContentProposal.created_at <= dt_)
        except ValueError:
            pass
    return q.all()


def _last_batch_age_days():
    """Retorna días desde el último lote, o None si no hay ninguno."""
    from app.models.content_proposal import ContentBatch
    last = ContentBatch.query.order_by(ContentBatch.created_at.desc()).first()
    if not last:
        return None
    delta = now_peru() - last.created_at
    return delta.days


def _proposal_to_dict(p):
    """Serialización mínima de una propuesta para JSON."""
    badge_class, badge_label = p.status_badge
    return {
        'id':          p.id,
        'network':     p.network,
        'network_icon': p.network_icon,
        'topic':       p.topic,
        'objective':   p.objective,
        'audience':    p.audience,
        'text_body':   p.text_body,
        'visual_idea': p.visual_idea,
        'cta':         p.cta,
        'hashtags':    p.hashtags,
        'sources':     p.sources_list,
        'status':      p.status,
        'status_label': badge_label,
        'status_class': badge_class,
        'is_demo':     p.is_demo,
        'image_url':   f'/static/{p.image_path}' if p.image_path else None,
        'scheduled_at': p.scheduled_at.strftime('%Y-%m-%dT%H:%M') if p.scheduled_at else None,
        'published_url': p.published_url,
        'error_msg':   p.error_msg,
        'script_scenes': p.scenes_list,
        'flow_prompt': p.flow_prompt,
        'adjustment_result': p.adjustment_result,
        'created_at':  p.created_at.strftime('%d/%m/%Y %H:%M'),
        'batch_id':    p.batch_id,
    }


# ── Vistas HTML ───────────────────────────────────────────────────────────────

@contenido_bp.route('/')
@_require_access
def index():
    network    = request.args.get('network', '')
    status     = request.args.get('status', '')
    date_from  = request.args.get('date_from', '')
    date_to    = request.args.get('date_to', '')

    proposals  = _get_proposals(network or None, status or None,
                                 date_from or None, date_to or None)
    batch_age  = _last_batch_age_days()

    counts = {'total': len(proposals)}
    for p in proposals:
        counts[p.status] = counts.get(p.status, 0) + 1

    return render_template(
        'contenido/index.html',
        proposals=proposals,
        counts=counts,
        batch_age=batch_age,
        filters={'network': network, 'status': status,
                 'date_from': date_from, 'date_to': date_to},
    )


@contenido_bp.route('/propuesta/<int:pid>')
@_require_access
def detail(pid):
    from app.models.content_proposal import ContentProposal
    p = ContentProposal.query.get_or_404(pid)
    return render_template('contenido/detail.html', p=p,
                           image_url=f'/static/{p.image_path}' if p.image_path else None)


# ── API JSON ──────────────────────────────────────────────────────────────────

@contenido_bp.route('/api/generar', methods=['POST'])
@_require_access
@csrf.exempt
def api_generar():
    """
    Genera un lote de propuestas con el agente creativo.
    Evita duplicar si ya hay un lote generado hoy.
    """
    from app.models.content_proposal import ContentProposal, ContentBatch
    from app.services.content.creative_agent import generate_batch
    from app.services.content.image_service import render_and_save

    force = request.json.get('force', False) if request.json else False
    n     = int((request.json or {}).get('n', 3))
    n     = max(1, min(n, 10))

    # Anti-duplicado: no generar si ya hay un lote de hoy
    if not force:
        age = _last_batch_age_days()
        if age is not None and age == 0:
            return jsonify({'ok': False,
                            'msg': 'Ya se generó un lote hoy. Usa force=true para regenerar.',
                            'age_days': age}), 409

    try:
        raw_proposals = generate_batch(n=n, user_id=None)
    except Exception as e:
        log.error(f'[Contenido] generate_batch: {e}', exc_info=True)
        return jsonify({'ok': False, 'msg': f'Error del agente: {str(e)}'}), 500

    batch = ContentBatch(created_by=None, count=len(raw_proposals),
                         model_used='claude-sonnet-4-6')
    db.session.add(batch)
    db.session.flush()

    created = []
    for raw in raw_proposals:
        try:
            p = ContentProposal(
                batch_id    = batch.id,
                network     = raw.get('network', 'linkedin'),
                topic       = raw.get('topic', ''),
                objective   = raw.get('objective', ''),
                audience    = raw.get('audience', ''),
                tag         = raw.get('tag', ''),
                text_body   = raw.get('text_body', ''),
                visual_idea = raw.get('visual_idea', ''),
                cta         = raw.get('cta', ''),
                hashtags    = raw.get('hashtags', ''),
                sources     = json.dumps(raw.get('sources', []), ensure_ascii=False),
                is_demo     = bool(raw.get('is_demo', False)),
                status      = 'borrador',
            )
            # Reels
            if raw.get('script_scenes'):
                p.script_scenes = json.dumps(raw['script_scenes'], ensure_ascii=False)
            if raw.get('flow_prompt'):
                p.flow_prompt = raw['flow_prompt']

            db.session.add(p)
            db.session.flush()

            # Generar imagen
            img_path = render_and_save(p)
            if img_path:
                p.image_path   = img_path
                p.image_format = 'png'

            created.append(_proposal_to_dict(p))
        except Exception as e:
            log.warning(f'[Contenido] propuesta fallida: {e}')
            err_p = ContentProposal(
                batch_id=batch.id, network=raw.get('network', 'linkedin'),
                topic=raw.get('topic', 'Error'), status='error',
                error_msg=str(e)
            )
            db.session.add(err_p)

    db.session.commit()
    return jsonify({'ok': True, 'proposals': created, 'batch_id': batch.id})


@contenido_bp.route('/api/propuesta/<int:pid>/aprobar', methods=['POST'])
@_require_access
@csrf.exempt
def api_aprobar(pid):
    from app.models.content_proposal import ContentProposal
    p = ContentProposal.query.get_or_404(pid)
    if p.status not in ('borrador', 'rechazado'):
        return jsonify({'ok': False, 'msg': 'Solo se pueden aprobar borradores o rechazados'}), 400
    p.status = 'aprobado'
    p.updated_at = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'status': 'aprobado'})


@contenido_bp.route('/api/propuesta/<int:pid>/rechazar', methods=['POST'])
@_require_access
@csrf.exempt
def api_rechazar(pid):
    from app.models.content_proposal import ContentProposal
    p = ContentProposal.query.get_or_404(pid)
    data = request.json or {}
    p.status = 'rechazado'
    p.rejection_reason = data.get('reason', '')
    p.updated_at = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'status': 'rechazado'})


@contenido_bp.route('/api/propuesta/<int:pid>/programar', methods=['POST'])
@_require_access
@csrf.exempt
def api_programar(pid):
    from app.models.content_proposal import ContentProposal
    p = ContentProposal.query.get_or_404(pid)
    data = request.json or {}
    date_str = data.get('scheduled_at', '')
    if not date_str:
        return jsonify({'ok': False, 'msg': 'Falta scheduled_at'}), 400
    try:
        p.scheduled_at = datetime.strptime(date_str, '%Y-%m-%dT%H:%M')
        p.status = 'programado'
        p.updated_at = now_peru()
        db.session.commit()
        return jsonify({'ok': True, 'status': 'programado',
                        'scheduled_at': date_str})
    except ValueError:
        return jsonify({'ok': False, 'msg': 'Formato de fecha inválido (YYYY-MM-DDTHH:MM)'}), 400


@contenido_bp.route('/api/propuesta/<int:pid>/ajustar', methods=['POST'])
@_require_access
@csrf.exempt
def api_ajustar(pid):
    """Pide al agente que ajuste la pieza según las instrucciones del usuario."""
    from app.models.content_proposal import ContentProposal
    from app.services.content.creative_agent import adjust_proposal
    from app.services.content.image_service import render_and_save

    p = ContentProposal.query.get_or_404(pid)
    data = request.json or {}
    adjustment = data.get('adjustment', '').strip()
    if not adjustment:
        return jsonify({'ok': False, 'msg': 'Falta el texto de ajuste'}), 400

    try:
        result = adjust_proposal(pid, adjustment)
    except Exception as e:
        log.error(f'[Contenido] ajuste pid={pid}: {e}')
        return jsonify({'ok': False, 'msg': str(e)}), 500

    # Aplicar cambios devueltos por el agente
    for field in ('topic', 'text_body', 'visual_idea', 'cta', 'hashtags',
                  'objective', 'audience'):
        if field in result:
            setattr(p, field, result[field])
    if 'script_scenes' in result:
        p.script_scenes = json.dumps(result['script_scenes'], ensure_ascii=False)
    if 'flow_prompt' in result:
        p.flow_prompt = result['flow_prompt']

    p.adjustment_request = adjustment
    p.adjustment_result  = result.get('_notes', '')
    p.status             = 'borrador'  # volver a borrador tras ajuste
    p.updated_at         = now_peru()

    # Redibujar imagen con contenido actualizado
    p.tag = result.get('tag', '')
    new_img = render_and_save(p)
    if new_img:
        p.image_path   = new_img
        p.image_format = 'png'

    db.session.commit()
    return jsonify({'ok': True, 'proposal': _proposal_to_dict(p)})


@contenido_bp.route('/api/propuesta/<int:pid>/editar', methods=['POST'])
@_require_access
@csrf.exempt
def api_editar(pid):
    """Edición manual de campos de una propuesta."""
    from app.models.content_proposal import ContentProposal
    from app.services.content.image_service import render_and_save

    p = ContentProposal.query.get_or_404(pid)
    data = request.json or {}

    edits = p.edits_list
    for field in ('topic', 'text_body', 'visual_idea', 'cta', 'hashtags',
                  'objective', 'audience', 'scheduled_at', 'published_url'):
        if field in data:
            old_val = getattr(p, field, None)
            new_val = data[field]
            if str(old_val) != str(new_val):
                edits.append({'timestamp': now_peru().isoformat(),
                              'field': field, 'old': str(old_val), 'new': str(new_val)})
                setattr(p, field, new_val)

    p.user_edits = json.dumps(edits, ensure_ascii=False)
    p.updated_at = now_peru()

    # Si había una aprobación, la edición la invalida (vuelve a borrador)
    if p.status == 'aprobado' and edits:
        p.status = 'borrador'

    # Re-renderizar si cambió el texto principal
    if any(k in data for k in ('topic', 'text_body', 'cta')):
        p.tag = data.get('tag', '')
        new_img = render_and_save(p)
        if new_img:
            p.image_path   = new_img
            p.image_format = 'png'

    db.session.commit()
    return jsonify({'ok': True, 'proposal': _proposal_to_dict(p)})


@contenido_bp.route('/api/propuesta/<int:pid>/regenerar', methods=['POST'])
@_require_access
@csrf.exempt
def api_regenerar(pid):
    """Regenera únicamente la pieza afectada (útil para errores)."""
    from app.models.content_proposal import ContentProposal
    from app.services.content.creative_agent import generate_batch
    from app.services.content.image_service import render_and_save

    p = ContentProposal.query.get_or_404(pid)

    try:
        raws = generate_batch(n=1)
        raw  = raws[0] if raws else {}
        if raw:
            p.network     = raw.get('network', p.network)
            p.topic       = raw.get('topic', p.topic)
            p.objective   = raw.get('objective', p.objective)
            p.audience    = raw.get('audience', p.audience)
            p.text_body   = raw.get('text_body', p.text_body)
            p.visual_idea = raw.get('visual_idea', p.visual_idea)
            p.cta         = raw.get('cta', p.cta)
            p.hashtags    = raw.get('hashtags', p.hashtags)
            p.sources     = json.dumps(raw.get('sources', []), ensure_ascii=False)
            if raw.get('script_scenes'):
                p.script_scenes = json.dumps(raw['script_scenes'], ensure_ascii=False)
            if raw.get('flow_prompt'):
                p.flow_prompt = raw['flow_prompt']
            p.status      = 'borrador'
            p.error_msg   = None
            p.is_demo     = bool(raw.get('is_demo', False))
            p.tag = raw.get('tag', '')
            img_path = render_and_save(p)
            if img_path:
                p.image_path   = img_path
                p.image_format = 'png'
        p.updated_at = now_peru()
        db.session.commit()
        return jsonify({'ok': True, 'proposal': _proposal_to_dict(p)})
    except Exception as e:
        p.status    = 'error'
        p.error_msg = str(e)
        db.session.commit()
        return jsonify({'ok': False, 'msg': str(e)}), 500


@contenido_bp.route('/api/propuesta/<int:pid>/imagen')
@_require_access
def api_imagen(pid):
    """Descarga directa de la imagen de una propuesta."""
    from app.models.content_proposal import ContentProposal
    import os
    from flask import current_app, send_file

    p = ContentProposal.query.get_or_404(pid)
    if not p.image_path:
        abort(404)

    path = os.path.join(current_app.root_path, 'static', p.image_path)
    if not os.path.exists(path):
        abort(404)

    fname = f'qoricash_{p.network}_{p.id}.png'
    return send_file(path, mimetype='image/png',
                     as_attachment=True, download_name=fname)


@contenido_bp.route('/api/propuesta/<int:pid>/flow-prompt')
@_require_access
def api_flow_prompt(pid):
    """Devuelve el prompt de Google Flow/Gemini para copiar."""
    from app.models.content_proposal import ContentProposal
    p = ContentProposal.query.get_or_404(pid)
    if not p.flow_prompt:
        return jsonify({'ok': False, 'msg': 'Esta propuesta no tiene prompt de video'}), 404
    return jsonify({'ok': True, 'flow_prompt': p.flow_prompt,
                    'topic': p.topic, 'network': p.network})


# ── Estudio Creativo — Vistas de pipeline ────────────────────────────────────

@contenido_bp.route('/agentes')
@_require_access
def agentes():
    from app.services.content.pipeline_coordinator import get_agent_summary
    from app.models.content_pipeline import ContentPipeline
    agents  = get_agent_summary()
    recents = ContentPipeline.query.order_by(
        ContentPipeline.created_at.desc()
    ).limit(10).all()
    return render_template('contenido/agentes.html',
                           agents=agents, recents=recents, active_tab='agentes')


@contenido_bp.route('/pipeline/<int:pid>')
@_require_access
def pipeline_detail(pid):
    from app.models.content_pipeline import ContentPipeline, PipelineStage, ContentSource
    pipeline = ContentPipeline.query.get_or_404(pid)
    stages   = PipelineStage.query.filter_by(pipeline_id=pid).order_by(PipelineStage.seq).all()
    sources  = ContentSource.query.filter_by(pipeline_id=pid).all()
    return render_template('contenido/pipeline_detail.html',
                           pipeline=pipeline, stages=stages, sources=sources)


@contenido_bp.route('/calendario')
@_require_access
def calendario():
    from app.models.content_proposal import ContentProposal
    programados = ContentProposal.query.filter(
        ContentProposal.status.in_(['programado', 'publicado'])
    ).order_by(ContentProposal.scheduled_at).all()
    return render_template('contenido/calendario.html',
                           programados=programados, active_tab='calendario')


@contenido_bp.route('/configuracion')
@_require_access
def configuracion():
    from app.models.content_pipeline import BrandConfig
    brand = BrandConfig.get_current()
    return render_template('contenido/configuracion.html',
                           brand=brand, active_tab='configuracion')


# ── API Pipeline ──────────────────────────────────────────────────────────────

@contenido_bp.route('/api/pipeline/crear', methods=['POST'])
@_require_access
@csrf.exempt
def api_pipeline_crear():
    from app.services.content.pipeline_coordinator import create_pipeline
    data  = request.json or {}
    ptype = data.get('type', 'actualidad')
    title = data.get('title', '')
    notes = data.get('notes', '')
    try:
        pipeline = create_pipeline(ptype, title=title, user_id=None, notes=notes)
        return jsonify({'ok': True, 'pipeline_id': pipeline.id, 'status': pipeline.status})
    except ValueError as e:
        return jsonify({'ok': False, 'msg': str(e)}), 400
    except Exception as e:
        log.error(f'[Pipeline] crear: {e}', exc_info=True)
        return jsonify({'ok': False, 'msg': str(e)}), 500


@contenido_bp.route('/api/pipeline/<int:pid>/ejecutar', methods=['POST'])
@_require_access
@csrf.exempt
def api_pipeline_ejecutar(pid):
    from app.services.content.pipeline_coordinator import run_stage
    data             = request.json or {}
    seq              = data.get('seq')
    user_instruction = data.get('user_instruction', '')
    user_urls        = data.get('user_urls', [])
    result = run_stage(pid, seq=seq,
                       user_instruction=user_instruction,
                       user_urls=user_urls or None)
    status_code = 200 if result.get('ok') else 500
    return jsonify(result), status_code


@contenido_bp.route('/api/pipeline/<int:pid>/ejecutar-todo', methods=['POST'])
@_require_access
@csrf.exempt
def api_pipeline_ejecutar_todo(pid):
    """
    Ejecuta TODAS las etapas en secuencia automática.
    Se detiene solo al llegar a la última (waiting_user) o ante error.
    """
    from app.models.content_pipeline import ContentPipeline
    from app.services.content.pipeline_coordinator import run_pipeline_auto

    pipeline = ContentPipeline.query.get_or_404(pid)

    # Anti-duplicate: rechazar si ya está corriendo
    if pipeline.status == 'running':
        return jsonify({'ok': False, 'reason': 'El pipeline ya está en ejecución',
                        'duplicate': True}), 409

    data             = request.json or {}
    user_instruction = data.get('user_instruction', '')
    user_urls        = data.get('user_urls', [])

    result = run_pipeline_auto(pid,
                               user_instruction=user_instruction,
                               user_urls=user_urls or None)
    status_code = 200 if result.get('ok') else 500
    return jsonify(result), status_code


@contenido_bp.route('/api/pipeline/<int:pid>/stage/<int:sid>/aprobar', methods=['POST'])
@_require_access
@csrf.exempt
def api_stage_aprobar(pid, sid):
    from app.services.content.pipeline_coordinator import approve_and_advance
    data  = request.json or {}
    notes = data.get('notes', '')
    result = approve_and_advance(pid, sid, None, notes=notes)
    return jsonify(result), (200 if result.get('ok') else 400)


@contenido_bp.route('/api/pipeline/<int:pid>/stage/<int:sid>/reintentar', methods=['POST'])
@_require_access
@csrf.exempt
def api_stage_reintentar(pid, sid):
    from app.services.content.pipeline_coordinator import retry_stage
    data             = request.json or {}
    user_instruction = data.get('user_instruction', '')
    user_urls        = data.get('user_urls', [])
    result = retry_stage(pid, sid,
                         user_instruction=user_instruction,
                         user_urls=user_urls or None)
    return jsonify(result), (200 if result.get('ok') else 500)


@contenido_bp.route('/api/pipeline/<int:pid>/stage/<int:sid>/ajustar', methods=['POST'])
@_require_access
@csrf.exempt
def api_stage_ajustar(pid, sid):
    """Edición manual del output de una etapa; invalida las posteriores."""
    from app.models.content_pipeline import PipelineStage
    from app.services.content.pipeline_coordinator import invalidate_downstream
    import json as _json

    stage = PipelineStage.query.get_or_404(sid)
    data  = request.json or {}
    patch = data.get('output_patch', {})
    if not patch:
        return jsonify({'ok': False, 'msg': 'Falta output_patch'}), 400

    current_out = stage.output_dict
    current_out.update(patch)
    stage.output_data = _json.dumps(current_out, ensure_ascii=False, default=str)
    stage.version     = (stage.version or 0) + 1
    db.session.commit()

    invalidate_downstream(pid, stage.seq)
    return jsonify({'ok': True, 'seq': stage.seq, 'version': stage.version})


@contenido_bp.route('/api/propuesta/<int:pid>/cargar-recurso', methods=['POST'])
@_require_access
@csrf.exempt
def api_cargar_recurso(pid):
    """Sube el resultado de video generado externamente (Flow/Gemini)."""
    from app.models.content_proposal import ContentProposal
    import os
    from flask import current_app
    from werkzeug.utils import secure_filename

    p = ContentProposal.query.get_or_404(pid)
    f = request.files.get('file')
    if not f:
        return jsonify({'ok': False, 'msg': 'Falta archivo'}), 400

    ext       = os.path.splitext(f.filename)[1].lower()
    allowed   = {'.mp4', '.mov', '.png', '.jpg', '.jpeg'}
    if ext not in allowed:
        return jsonify({'ok': False, 'msg': f'Extensión no permitida: {ext}'}), 400

    save_dir  = os.path.join(current_app.root_path, 'static', 'content', 'uploads')
    os.makedirs(save_dir, exist_ok=True)
    fname     = secure_filename(f'recurso_{pid}_{now_peru().strftime("%Y%m%d%H%M%S")}{ext}')
    fpath     = os.path.join(save_dir, fname)
    f.save(fpath)

    rel_path  = f'content/uploads/{fname}'
    p.image_path   = rel_path
    p.image_format = ext.lstrip('.')
    p.status     = 'borrador'
    p.updated_at = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'path': f'/static/{rel_path}'})


# ── API Configuración de marca ────────────────────────────────────────────────

@contenido_bp.route('/api/configuracion/guardar', methods=['POST'])
@_require_access
@csrf.exempt
def api_configuracion_guardar():
    from app.models.content_pipeline import BrandConfig
    import json as _json

    data  = request.json or {}
    brand = BrandConfig.get_current()

    raw_benefits = data.get('verified_benefits', '')
    raw_claims   = data.get('prohibited_claims', '')

    if isinstance(raw_benefits, str):
        benefits = [b.strip() for b in raw_benefits.splitlines() if b.strip()]
    else:
        benefits = raw_benefits

    if isinstance(raw_claims, str):
        claims = [c.strip() for c in raw_claims.splitlines() if c.strip()]
    else:
        claims = raw_claims

    brand.verified_benefits  = _json.dumps(benefits, ensure_ascii=False)
    brand.prohibited_claims  = _json.dumps(claims, ensure_ascii=False)
    brand.tone_guide         = data.get('tone_guide', brand.tone_guide or '')
    brand.hashtag_sets       = _json.dumps(
        data.get('hashtag_sets', brand.hashtag_sets_list), ensure_ascii=False)
    brand.updated_at         = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'benefits_count': len(benefits),
                    'claims_count': len(claims)})


# ── Entrega Diaria ────────────────────────────────────────────────────────────

@contenido_bp.route('/hoy')
@_require_access
def hoy():
    """
    Estudio Creativo — vista principal con canvas de nodos.
    Mantiene la URL /contenido/hoy para compatibilidad.
    """
    from app.models.creative_project import CreativeProject
    from app.models.content_pipeline import BrandConfig

    proyectos = (
        CreativeProject.query
        .filter(CreativeProject.estado != 'archivado')
        .order_by(CreativeProject.updated_at.desc())
        .limit(20)
        .all()
    )

    # Ideas del día (sin IA — las curadas del servicio)
    from app.services.content.ideas_diarias import generar_ideas_del_dia, PILARES
    ideas_hoy = generar_ideas_del_dia()

    brand_config = BrandConfig.get_current()

    try:
        static_dir = Path(current_app.static_folder)
        assets = ('js/estudio_creativo.js', 'css/estudio_creativo.css')
        estudio_v = sha256(b''.join((static_dir / name).read_bytes() for name in assets)).hexdigest()[:16]
    except Exception:
        estudio_v = '1'

    from datetime import date
    return render_template(
        'contenido/hoy.html',
        proyectos_dict = [p.to_dict() for p in proyectos],
        ideas_hoy    = ideas_hoy,
        brand_config = brand_config,
        pilares      = PILARES,
        plantillas   = _get_plantillas_meta(),
        hoy_str      = date.today().strftime('%d de %B de %Y'),
        active_tab   = 'estudio',
        estudio_v    = estudio_v,
    )


# ── API Estudio Creativo — Proyectos ──────────────────────────────────────────

@contenido_bp.route('/api/proyectos', methods=['GET'])
@_require_access
@csrf.exempt
def api_proyectos_list():
    """Lista proyectos creativos del usuario (excluyendo archivados)."""
    from app.models.creative_project import CreativeProject
    proyectos = (
        CreativeProject.query
        .filter(CreativeProject.estado != 'archivado')
        .order_by(CreativeProject.updated_at.desc())
        .limit(50)
        .all()
    )
    return jsonify({'ok': True, 'proyectos': [p.to_dict() for p in proyectos]})


@contenido_bp.route('/api/proyectos', methods=['POST'])
@_require_access
@csrf.exempt
def api_proyecto_crear():
    """Crea un nuevo proyecto creativo, opcionalmente desde una plantilla."""
    from app.models.creative_project import CreativeProject
    from app.services.content.canvas_node_executor import TIPOS_NODO
    from flask_login import current_user

    data = request.json or {}
    nombre          = (data.get('nombre') or 'Nuevo proyecto').strip()[:300]
    objetivo        = (data.get('objetivo') or '').strip()
    pilar           = data.get('pilar') or ''
    plantilla       = data.get('plantilla') or ''
    canvas_inicial  = data.get('canvas_data') or {}

    # Si viene canvas_data vacío y hay plantilla, cargar plantilla
    if not canvas_inicial and plantilla:
        canvas_inicial = _cargar_canvas_plantilla(plantilla)

    # Si sigue vacío, crear canvas mínimo con nodo Idea
    if not canvas_inicial:
        canvas_inicial = _canvas_vacio(nombre)

    user_id = current_user.id if current_user and current_user.is_authenticated else None

    p = CreativeProject(
        nombre           = nombre,
        objetivo         = objetivo,
        pilar            = pilar or None,
        estado           = 'en_desarrollo',
        plantilla_origen = plantilla or None,
        canvas_data      = canvas_inicial,
        created_by       = user_id,
    )
    db.session.add(p)
    db.session.commit()

    return jsonify({'ok': True, 'proyecto': p.to_dict(), 'canvas_data': p.canvas_data})


@contenido_bp.route('/api/proyectos/<int:pid>', methods=['GET'])
@_require_access
@csrf.exempt
def api_proyecto_get(pid):
    """Retorna proyecto completo incluyendo canvas_data."""
    from app.models.creative_project import CreativeProject
    p = CreativeProject.query.get_or_404(pid)
    data = p.to_dict()
    data['canvas_data']     = p.canvas_data or {}
    data['contexto']        = p.contexto or ''
    data['resultados_hist'] = p.resultados_hist or {}
    return jsonify({'ok': True, 'proyecto': data})


@contenido_bp.route('/api/proyectos/<int:pid>', methods=['PATCH'])
@_require_access
@csrf.exempt
def api_proyecto_autosave(pid):
    """
    Autosave del canvas.
    Implementa control de versión optimista: rechaza si version < actual.
    """
    from app.models.creative_project import CreativeProject
    p = CreativeProject.query.get_or_404(pid)
    data = request.json or {}

    # Control de versión OCC — cliente debe enviar la versión que tiene
    client_version = data.get('version')
    if client_version is None:
        return jsonify({
            'ok': False,
            'error': 'version_required',
            'server_version': p.version,
            'msg': 'Se requiere el campo version para guardar',
        }), 400
    if client_version < p.version:
        return jsonify({
            'ok': False,
            'error': 'version_conflict',
            'server_version': p.version,
            'msg': 'Conflicto de versión — el servidor tiene cambios más recientes',
        }), 409

    # Actualizar campos permitidos
    if 'canvas_data' in data:
        p.canvas_data = data['canvas_data']
    if 'nombre' in data and data['nombre']:
        p.nombre = str(data['nombre'])[:300]
    if 'objetivo' in data:
        p.objetivo = str(data['objetivo'])[:2000]
    if 'pilar' in data:
        p.pilar = data['pilar'] or None
    if 'estado' in data and data['estado'] in ('borrador', 'en_desarrollo', 'listo', 'archivado'):
        p.estado = data['estado']
    if 'contexto' in data:
        p.contexto = str(data['contexto'])[:5000]

    # Escritura atómica: el UPDATE condicional garantiza que sólo una petición
    # puede avanzar la versión desde el valor que el cliente leyó. En PostgreSQL
    # el row-level lock del UPDATE serializa peticiones concurrentes; rowcount=0
    # significa que otra petición ya avanzó la versión → 409. Los tests SQLite
    # son secuenciales; la garantía bajo concurrencia real proviene de PG.
    from sqlalchemy import text as _sql_text
    _now = now_peru()
    _result = db.session.execute(
        _sql_text(
            'UPDATE creative_projects '
            'SET version = version + 1, updated_at = :now '
            'WHERE id = :id AND version = :ev'
        ),
        {'id': pid, 'ev': client_version, 'now': _now},
    )
    if _result.rowcount == 0:
        db.session.rollback()
        p_fresh = CreativeProject.query.get(pid)
        return jsonify({
            'ok': False,
            'error': 'version_conflict',
            'server_version': p_fresh.version if p_fresh else 0,
            'msg': 'Conflicto de versión — el servidor tiene cambios más recientes',
        }), 409

    db.session.commit()
    db.session.refresh(p)
    return jsonify({'ok': True, 'version': p.version, 'updated_at': p.updated_at.isoformat()})


@contenido_bp.route('/api/proyectos/<int:pid>/duplicar', methods=['POST'])
@_require_access
@csrf.exempt
def api_proyecto_duplicar(pid):
    """Clona un proyecto existente."""
    from app.models.creative_project import CreativeProject
    from flask_login import current_user

    original = CreativeProject.query.get_or_404(pid)
    user_id = current_user.id if current_user and current_user.is_authenticated else None

    clon = CreativeProject(
        nombre           = f'Copia de {original.nombre}'[:300],
        objetivo         = original.objetivo,
        pilar            = original.pilar,
        estado           = 'borrador',
        plantilla_origen = original.plantilla_origen,
        canvas_data      = dict(original.canvas_data or {}),
        contexto         = original.contexto or '',
        created_by       = user_id,
    )
    db.session.add(clon)
    db.session.commit()
    return jsonify({'ok': True, 'proyecto': clon.to_dict()})


@contenido_bp.route('/api/proyectos/<int:pid>', methods=['DELETE'])
@_require_access
@csrf.exempt
def api_proyecto_archivar(pid):
    """Archiva (soft delete) un proyecto."""
    from app.models.creative_project import CreativeProject
    p = CreativeProject.query.get_or_404(pid)
    p.estado = 'archivado'
    db.session.commit()
    return jsonify({'ok': True})


# ── API Estudio Creativo — Ejecución de nodos ─────────────────────────────────

@contenido_bp.route('/api/proyectos/<int:pid>/nodo/<node_key>/ejecutar', methods=['POST'])
@_require_access
@csrf.exempt
def api_nodo_ejecutar(pid, node_key):
    """
    Ejecuta un nodo del canvas.
    Recibe los datos del nodo y el contexto de inputs conectados.
    No ejecuta en cascada — solo el nodo solicitado.
    """
    from app.models.creative_project import CreativeProject
    from app.services.content.canvas_node_executor import ejecutar_nodo

    p = CreativeProject.query.get_or_404(pid)
    data = request.json or {}

    node_type    = data.get('node_type', '')
    node_data    = data.get('node_data', {})
    input_ctx    = data.get('input_context', {})
    instruccion  = (data.get('instruccion') or '').strip()[:500]

    if not node_type:
        return jsonify({'ok': False, 'error': 'Falta node_type'}), 400

    result = ejecutar_nodo(
        proyecto_id          = pid,
        node_key             = node_key,
        node_type            = node_type,
        node_data            = node_data,
        input_context        = input_ctx,
        instruccion_adicional= instruccion,
    )

    return jsonify(result)


@contenido_bp.route('/api/proyectos/<int:pid>/nodo/<node_key>/ia', methods=['POST'])
@_require_access
@csrf.exempt
def api_nodo_chat_ia(pid, node_key):
    """Chat con el Director Creativo en contexto del proyecto y nodo activo."""
    from app.models.creative_project import CreativeProject
    from app.services.content.canvas_node_executor import chat_con_proyecto

    CreativeProject.query.get_or_404(pid)
    data     = request.json or {}
    mensaje  = (data.get('mensaje') or '').strip()
    historial = data.get('historial', [])

    if not mensaje:
        return jsonify({'ok': False, 'error': 'Falta mensaje'}), 400
    if len(mensaje) > 2000:
        return jsonify({'ok': False, 'error': 'Mensaje demasiado largo (máx 2000 chars)'}), 400

    result = chat_con_proyecto(
        proyecto_id      = pid,
        mensaje          = mensaje,
        node_key         = node_key if node_key != '__global__' else None,
        historial_externo= historial[-10:] if historial else None,
    )
    return jsonify(result)


@contenido_bp.route('/api/proyectos/<int:pid>/nodo/<node_key>/recurso', methods=['POST'])
@_require_access
@csrf.exempt
def api_nodo_subir_recurso(pid, node_key):
    """Sube un archivo multimedia y lo asocia a un nodo del proyecto."""
    from app.models.creative_project import CreativeProject
    import os
    from flask import current_app
    from werkzeug.utils import secure_filename

    p = CreativeProject.query.get_or_404(pid)
    f = request.files.get('file')
    if not f:
        return jsonify({'ok': False, 'msg': 'Falta archivo'}), 400

    ext     = os.path.splitext(f.filename)[1].lower()
    allowed = {'.mp4', '.mov', '.png', '.jpg', '.jpeg', '.webp', '.gif'}
    if ext not in allowed:
        return jsonify({'ok': False, 'msg': f'Extensión no permitida: {ext}'}), 400

    # Validar tamaño — máx 50MB
    f.seek(0, 2)
    size = f.tell()
    f.seek(0)
    if size > 50 * 1024 * 1024:
        return jsonify({'ok': False, 'msg': 'Archivo demasiado grande (máx 50 MB)'}), 400

    save_dir = os.path.join(current_app.root_path, 'static', 'content', 'proyectos', str(pid))
    os.makedirs(save_dir, exist_ok=True)

    fname = secure_filename(f'nodo_{node_key}_{now_peru().strftime("%Y%m%d%H%M%S")}{ext}')
    fpath = os.path.join(save_dir, fname)
    f.save(fpath)

    rel_path = f'content/proyectos/{pid}/{fname}'

    # Guardar referencia en canvas_data del nodo si existe
    canvas = dict(p.canvas_data or {})
    nodos  = canvas.get('drawflow', {}).get('Home', {}).get('data', {})
    if node_key in nodos:
        if 'recursos' not in (nodos[node_key].get('data') or {}):
            nodos[node_key].setdefault('data', {})['recursos'] = []
        nodos[node_key]['data']['recursos'].append({
            'path': f'/static/{rel_path}',
            'nombre': f.filename,
            'tipo': ext.lstrip('.'),
        })
        p.canvas_data = canvas
    db.session.commit()

    return jsonify({
        'ok': True,
        'path': f'/static/{rel_path}',
        'nombre': fname,
    })


# ── API Estudio Creativo — Ideas del día ──────────────────────────────────────

@contenido_bp.route('/api/ideas-hoy', methods=['GET'])
@_require_access
@csrf.exempt
def api_ideas_hoy():
    """
    Retorna las ideas creativas del día.
    Query params: tema, pilar, red
    """
    from app.services.content.ideas_diarias import generar_ideas_del_dia
    tema  = request.args.get('tema', '').strip()
    pilar = request.args.get('pilar', '').strip()
    red   = request.args.get('red', '').strip()
    ideas = generar_ideas_del_dia(
        tema_libre   = tema if tema else None,
        pilar_filtro = pilar if pilar else None,
        red_filtro   = red if red else None,
    )
    return jsonify({'ok': True, 'ideas': ideas, 'total': len(ideas)})


@contenido_bp.route('/api/ideas/por-pilar/<pilar>', methods=['GET'])
@_require_access
@csrf.exempt
def api_ideas_por_pilar(pilar):
    """Ideas curadas para un pilar específico."""
    from app.services.content.ideas_diarias import generar_ideas_por_pilar, PILARES
    if pilar not in PILARES:
        return jsonify({'ok': False, 'error': f'Pilar desconocido: {pilar}'}), 400
    n = min(int(request.args.get('n', 3)), 10)
    ideas = generar_ideas_por_pilar(pilar, n)
    return jsonify({'ok': True, 'ideas': ideas, 'pilar': pilar, 'pilar_label': PILARES[pilar]})


@contenido_bp.route('/api/ideas/por-red/<red>', methods=['GET'])
@_require_access
@csrf.exempt
def api_ideas_por_red(red):
    """Ideas optimizadas para una red social específica."""
    from app.services.content.ideas_diarias import generar_ideas_por_red
    redes_validas = {'instagram', 'facebook', 'linkedin'}
    if red not in redes_validas:
        return jsonify({'ok': False, 'error': f'Red no válida. Opciones: {redes_validas}'}), 400
    n = min(int(request.args.get('n', 5)), 10)
    ideas = generar_ideas_por_red(red, n)
    return jsonify({'ok': True, 'ideas': ideas, 'red': red})


@contenido_bp.route('/api/contexto-mercado', methods=['GET'])
@_require_access
@csrf.exempt
def api_contexto_mercado():
    """Retorna el snapshot de mercado actual para mostrar en el Estudio Creativo."""
    try:
        from app.services.content.creative_assistant import obtener_contexto_mercado
        ctx = obtener_contexto_mercado()
        return jsonify({'ok': True, **ctx})
    except Exception as e:
        log.warning(f'[Contenido] Error en api_contexto_mercado: {e}')
        return jsonify({'ok': True, 'disponible': False, 'motivo': str(e)})


@contenido_bp.route('/api/chat-director', methods=['POST'])
@_require_access
@csrf.exempt
def api_chat_director():
    """
    Chat global con el Director Creativo.
    No requiere proyecto activo — funciona como asistente standalone.
    Acepta proyecto_id opcional para enriquecer el contexto.
    """
    from app.services.content.creative_assistant import chat_director_creativo

    data       = request.get_json(force=True) or {}
    mensaje    = (data.get('mensaje') or '').strip()
    historial  = data.get('historial', [])
    proyecto_id= data.get('proyecto_id')
    node_key   = data.get('node_key')

    if not mensaje:
        return jsonify({'ok': False, 'error': 'Falta mensaje'}), 400
    if len(mensaje) > 2000:
        return jsonify({'ok': False, 'error': 'Mensaje demasiado largo (máx 2000 chars)'}), 400

    proyecto = None
    if proyecto_id:
        from app.models.creative_project import CreativeProject
        proyecto = db.session.get(CreativeProject, int(proyecto_id))

    result = chat_director_creativo(
        mensaje   = mensaje,
        proyecto  = proyecto,
        historial = historial[-12:] if historial else [],
        node_key  = node_key,
    )
    return jsonify(result)


# ── API Estudio Creativo — Plantillas ─────────────────────────────────────────

@contenido_bp.route('/api/plantillas', methods=['GET'])
@_require_access
@csrf.exempt
def api_plantillas_list():
    """Lista plantillas disponibles."""
    plantillas = _get_plantillas_meta()
    return jsonify({'ok': True, 'plantillas': plantillas})


@contenido_bp.route('/api/proyectos/<int:pid>/contexto-visual', methods=['GET', 'PATCH'])
@_require_access
@csrf.exempt
def api_proyecto_contexto_visual(pid):
    """
    GET  — Retorna el contexto visual del proyecto (continuidad visual).
    PATCH — Actualiza el contexto visual. Acepta extraccion automatica de un storyboard.
    """
    from app.models.creative_project import CreativeProject

    p = CreativeProject.query.get_or_404(pid)

    if request.method == 'GET':
        return jsonify({'ok': True, 'contexto_visual': p.get_contexto_visual()})

    # PATCH
    data = request.get_json(force=True) or {}

    # Opcion A: datos directos del cliente
    if 'contexto_visual' in data:
        cv = data['contexto_visual']
        if not isinstance(cv, dict):
            return jsonify({'ok': False, 'error': 'contexto_visual debe ser un objeto'}), 400
        p.set_contexto_visual(cv)

    # Opcion B: extraer desde storyboard enviado en el body
    elif 'storyboard_data' in data:
        from app.services.content.art_direction_service import extraer_continuidad_visual
        cv = extraer_continuidad_visual(data['storyboard_data'])
        p.set_contexto_visual(cv)
    else:
        return jsonify({'ok': False, 'error': 'Falta contexto_visual o storyboard_data'}), 400

    p.updated_at = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'contexto_visual': p.get_contexto_visual()})


@contenido_bp.route('/api/proyectos/<int:pid>/exportar', methods=['POST'])
@_require_access
@csrf.exempt
def api_proyecto_exportar(pid):
    """
    Ensambla y retorna el paquete final de publicacion del proyecto.
    Incluye: textos por red, prompts de imagen/video, storyboard, revision, recomendaciones.
    No publica nada automaticamente — solo retorna el paquete para revision manual.
    """
    from app.models.creative_project import CreativeProject
    from app.services.content.art_direction_service import ensamblar_paquete_final

    p = CreativeProject.query.get_or_404(pid)
    result = ensamblar_paquete_final(p)
    return jsonify(result)


@contenido_bp.route('/api/proyectos/<int:pid>/exportar/zip', methods=['GET'])
@_require_access
@csrf.exempt
def api_proyecto_exportar_zip(pid):
    """
    Descarga un paquete ZIP organizado con todos los materiales del proyecto.
    Estructura:
      Instagram/publicacion.txt
      Facebook/publicacion.txt
      LinkedIn/publicacion.txt
      Produccion/direccion_artistica.txt
      Produccion/guion.txt
      Produccion/storyboard.txt
      Produccion/prompts_imagen.txt
      Produccion/prompts_google_flow.txt
      Documentacion/revision.txt
      Documentacion/recomendaciones.txt
      Documentacion/fuentes.txt
      proyecto.json
    Solo incluye archivos con contenido real (no vacíos).
    """
    import io
    import zipfile
    from app.models.creative_project import CreativeProject
    from app.services.content.art_direction_service import (
        ensamblar_paquete_final,
        formatear_direccion_artistica_txt,
        formatear_storyboard_txt,
        formatear_prompts_video_txt,
        formatear_revision_txt,
    )

    import os as _os
    from flask import current_app

    p = CreativeProject.query.get_or_404(pid)
    result = ensamblar_paquete_final(p)
    # ensamblar_paquete_final retorna {'ok': bool, 'paquete': dict}
    paquete = result.get('paquete', {}) if result.get('ok') else {}

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:

        textos = paquete.get('textos', {})

        # ── Textos por red social ──────────────────────────────────────────
        RED_MAP = {
            'instagram': 'Instagram',
            'facebook':  'Facebook',
            'linkedin':  'LinkedIn',
        }
        for clave_red, carpeta in RED_MAP.items():
            bloque = textos.get(clave_red)
            contenido = bloque.get('contenido', '') if isinstance(bloque, dict) else str(bloque or '')
            if contenido.strip():
                zf.writestr(f'{carpeta}/publicacion.txt', contenido)
        # También texto principal si no hay adaptaciones
        principal = textos.get('principal')
        if principal:
            contenido = principal.get('contenido', '') if isinstance(principal, dict) else str(principal)
            if contenido.strip() and not any(textos.get(r) for r in ('instagram', 'facebook', 'linkedin')):
                zf.writestr('Publicacion/texto_principal.txt', contenido)

        imagenes = paquete.get('imagenes', {})

        # ── Dirección artística ───────────────────────────────────────────
        da = imagenes.get('direccion_artistica')
        if da:
            txt = formatear_direccion_artistica_txt(da)
            zf.writestr('Produccion/direccion_artistica.txt', txt)

        # ── Prompts de imagen ─────────────────────────────────────────────
        pi = imagenes.get('prompt_imagen')
        if pi:
            contenido = pi.get('contenido', '') if isinstance(pi, dict) else str(pi)
            if contenido.strip():
                zf.writestr('Produccion/prompts_imagen.txt', contenido)

        video = paquete.get('video', {})

        # ── Guion ─────────────────────────────────────────────────────────
        guion = video.get('guion')
        if guion:
            txt = str(guion) if not isinstance(guion, str) else guion
            if txt.strip():
                zf.writestr('Produccion/guion.txt', txt)

        # ── Storyboard ────────────────────────────────────────────────────
        sb = video.get('storyboard')
        if sb:
            txt = formatear_storyboard_txt(sb)
            zf.writestr('Produccion/storyboard.txt', txt)

        # ── Prompts Google Flow (video) ───────────────────────────────────
        pv = video.get('prompts')
        if pv:
            txt = formatear_prompts_video_txt(pv)
            zf.writestr('Produccion/prompts_google_flow.txt', txt)

        # ── Revisión editorial ────────────────────────────────────────────
        rev = paquete.get('revision')
        if rev:
            txt = formatear_revision_txt(rev)
            zf.writestr('Documentacion/revision.txt', txt)

        # ── Recomendaciones ───────────────────────────────────────────────
        recs = paquete.get('recomendaciones')
        if recs:
            txt = '\n'.join(f'- {r}' for r in recs) if isinstance(recs, list) else str(recs)
            if txt.strip():
                zf.writestr('Documentacion/recomendaciones.txt', txt)

        # ── Fuentes (resumen del canvas) ──────────────────────────────────
        resumen = paquete.get('resumen', [])
        if resumen:
            lineas = []
            for item in resumen:
                lineas.append(f"[{item.get('tipo','').upper()}] {item.get('titulo','')}")
                lineas.append(item.get('contenido', ''))
                lineas.append('')
            zf.writestr('Documentacion/fuentes.txt', '\n'.join(lineas))

        # ── Archivos multimedia reales ────────────────────────────────────
        # Recorre todos los nodos y adjunta recursos físicos subidos
        static_root = _os.path.join(current_app.root_path, 'static')
        canvas = p.canvas_data or {}
        nodos_data = canvas.get('drawflow', {}).get('Home', {}).get('data', {})
        for nkey, nodo in nodos_data.items():
            recursos = (nodo.get('data') or {}).get('recursos', [])
            for rec in recursos:
                ruta_rel = rec.get('path', '').lstrip('/')
                # ruta_rel es 'static/content/proyectos/...'
                if ruta_rel.startswith('static/'):
                    ruta_rel = ruta_rel[len('static/'):]
                abs_path = _os.path.join(static_root, ruta_rel)
                if _os.path.isfile(abs_path):
                    nombre_tipo = nodo.get('name', 'recurso')
                    nombre_arch = _os.path.basename(abs_path)
                    zf.write(abs_path, f'Multimedia/{nombre_tipo}/{nombre_arch}')

        # ── proyecto.json (snapshot completo — incluye canvas_data) ─────
        proyecto_dict = p.to_dict()
        proyecto_dict['canvas_data']     = p.canvas_data or {}
        proyecto_dict['contexto']        = p.contexto or ''
        proyecto_dict['resultados_hist'] = p.resultados_hist or {}
        zf.writestr('proyecto.json', json.dumps(proyecto_dict, ensure_ascii=False, indent=2))

    buf.seek(0)
    nombre_proyecto = (p.nombre or 'proyecto').replace(' ', '_')
    nombre_archivo = f'QoriCash_{nombre_proyecto}.zip'
    return send_file(
        buf,
        mimetype='application/zip',
        as_attachment=True,
        download_name=nombre_archivo,
    )


@contenido_bp.route('/api/plantillas/<nombre>', methods=['GET'])
@_require_access
@csrf.exempt
def api_plantilla_get(nombre):
    """Retorna el canvas JSON de una plantilla específica."""
    canvas = _cargar_canvas_plantilla(nombre)
    if not canvas:
        return jsonify({'ok': False, 'error': 'Plantilla no encontrada'}), 404
    return jsonify({'ok': True, 'canvas_data': canvas})


# ── Helpers privados del Estudio Creativo ─────────────────────────────────────

def _canvas_vacio(nombre: str) -> dict:
    """Canvas mínimo con un nodo Idea centrado."""
    return {
        'drawflow': {
            'Home': {
                'data': {
                    '1': {
                        'id':       1,
                        'name':     'idea',
                        'data':     {'titulo': nombre, 'texto': ''},
                        'class':    'nodo-idea',
                        'html':     'idea',
                        'typenode': False,
                        'inputs':   {},
                        'outputs':  {'output_1': {'connections': []}},
                        'pos_x':    400,
                        'pos_y':    200,
                    }
                }
            }
        }
    }


def _get_plantillas_meta() -> list:
    """Metadatos de las plantillas disponibles."""
    return [
        {
            'nombre': 'noticia_economica',
            'titulo': 'Noticia económica del día',
            'descripcion': 'Idea → Investigación → Texto → Adaptaciones × 3 redes → Revisión → Resultado',
            'pilar': 'mercados',
            'nodos': 7,
            'icono': '📊',
        },
        {
            'nombre': 'tip_financiero',
            'titulo': 'Tip financiero o de ahorro',
            'descripcion': 'Idea → Concepto → Texto → Carrusel → Resultado',
            'pilar': 'educacion',
            'nodos': 5,
            'icono': '🎓',
        },
        {
            'nombre': 'carrusel_educativo',
            'titulo': 'Carrusel educativo',
            'descripcion': 'Idea → Investigación → Concepto → Carrusel → Adaptación IG → Resultado',
            'pilar': 'educacion',
            'nodos': 6,
            'icono': '🗂',
        },
        {
            'nombre': 'imagen_conceptual',
            'titulo': 'Imagen conceptual de marca',
            'descripcion': 'Idea → Concepto creativo → Prompt imagen → Recurso multimedia → Resultado',
            'pilar': 'marca',
            'nodos': 5,
            'icono': '🏢',
        },
        {
            'nombre': 'video_cinematografico',
            'titulo': 'Video cinematográfico (Google Flow)',
            'descripcion': 'Idea → Concepto → Guion → Storyboard → Prompt video → Recurso → Resultado',
            'pilar': 'marca',
            'nodos': 7,
            'icono': '🎬',
        },
        {
            'nombre': 'publicacion_linkedin',
            'titulo': 'Publicación profesional LinkedIn',
            'descripcion': 'Idea → Concepto → Texto → Adaptación LinkedIn → Revisión → Resultado',
            'pilar': 'educacion',
            'nodos': 6,
            'icono': '💼',
        },
        {
            'nombre': 'proyecto_libre',
            'titulo': 'Proyecto creativo libre',
            'descripcion': 'Canvas en blanco con un nodo Idea. Construye tu propio flujo.',
            'pilar': '',
            'nodos': 1,
            'icono': '✨',
        },
    ]


def _cargar_canvas_plantilla(nombre: str) -> dict:
    """
    Genera el canvas JSON para una plantilla específica.
    Los nodos están pre-posicionados en cuadrícula horizontal.
    """
    plantillas = {
        'noticia_economica': _plantilla_noticia_economica(),
        'tip_financiero':    _plantilla_tip_financiero(),
        'carrusel_educativo': _plantilla_carrusel_educativo(),
        'imagen_conceptual': _plantilla_imagen_conceptual(),
        'video_cinematografico': _plantilla_video_cinematografico(),
        'publicacion_linkedin':  _plantilla_linkedin(),
        'proyecto_libre':        None,  # Canvas vacío
    }
    if nombre not in plantillas:
        return {}
    canvas = plantillas[nombre]
    if canvas is None:
        return _canvas_vacio('Proyecto libre')
    return canvas


def _build_nodo(nid: int, tipo: str, titulo: str, x: int, y: int,
                data_extra: dict = None, n_outputs: int = 1, n_inputs: int = 1) -> dict:
    """Construye la estructura de un nodo Drawflow."""
    outputs = {f'output_{i+1}': {'connections': []} for i in range(n_outputs)}
    inputs  = {f'input_{i+1}': {'connections': []} for i in range(n_inputs)}
    if n_inputs == 0:
        inputs = {}
    if n_outputs == 0:
        outputs = {}

    nodo_data = {'titulo': titulo}
    if data_extra:
        nodo_data.update(data_extra)

    return {
        'id':       nid,
        'name':     tipo,
        'data':     nodo_data,
        'class':    f'nodo-{tipo}',
        'html':     tipo,
        'typenode': False,
        'inputs':   inputs,
        'outputs':  outputs,
        'pos_x':    x,
        'pos_y':    y,
    }


def _plantilla_noticia_economica() -> dict:
    """Plantilla: Noticia económica (7 nodos)."""
    nodos = {
        '1': _build_nodo(1, 'idea', 'Noticia económica',          100, 300, n_inputs=0),
        '2': _build_nodo(2, 'investigacion', 'Investigar noticia', 350, 300),
        '3': _build_nodo(3, 'texto_publicacion', 'Texto base',     600, 300),
        '4': _build_nodo(4, 'adapt_instagram', 'Instagram',         850, 150),
        '5': _build_nodo(5, 'adapt_linkedin',  'LinkedIn',          850, 300),
        '6': _build_nodo(6, 'revision', 'Revisión editorial',       850, 450, n_inputs=3),
        '7': _build_nodo(7, 'resultado_final', 'Publicar',         1100, 300, n_outputs=0),
    }
    # Conexiones: 1→2→3→4→6, 3→5→6, 6→7
    nodos['1']['outputs']['output_1']['connections'] = [{'node': '2', 'output': 'input_1'}]
    nodos['2']['outputs']['output_1']['connections'] = [{'node': '3', 'output': 'input_1'}]
    nodos['3']['outputs']['output_1']['connections'] = [
        {'node': '4', 'output': 'input_1'},
        {'node': '5', 'output': 'input_1'},
    ]
    nodos['4']['outputs']['output_1']['connections'] = [{'node': '6', 'output': 'input_1'}]
    nodos['5']['outputs']['output_1']['connections'] = [{'node': '6', 'output': 'input_2'}]
    nodos['6']['outputs']['output_1']['connections'] = [{'node': '7', 'output': 'input_1'}]
    return {'drawflow': {'Home': {'data': nodos}}}


def _plantilla_tip_financiero() -> dict:
    """Plantilla: Tip financiero (5 nodos)."""
    nodos = {
        '1': _build_nodo(1, 'idea', 'Tip financiero',               100, 250, n_inputs=0),
        '2': _build_nodo(2, 'concepto_creativo', 'Desarrollar concepto', 350, 250),
        '3': _build_nodo(3, 'texto_publicacion', 'Texto del tip',    600, 250),
        '4': _build_nodo(4, 'adapt_instagram', 'Versión Instagram',  850, 250),
        '5': _build_nodo(5, 'resultado_final', 'Publicar',          1100, 250, n_outputs=0),
    }
    nodos['1']['outputs']['output_1']['connections'] = [{'node': '2', 'output': 'input_1'}]
    nodos['2']['outputs']['output_1']['connections'] = [{'node': '3', 'output': 'input_1'}]
    nodos['3']['outputs']['output_1']['connections'] = [{'node': '4', 'output': 'input_1'}]
    nodos['4']['outputs']['output_1']['connections'] = [{'node': '5', 'output': 'input_1'}]
    return {'drawflow': {'Home': {'data': nodos}}}


def _plantilla_carrusel_educativo() -> dict:
    """Plantilla: Carrusel educativo (6 nodos)."""
    nodos = {
        '1': _build_nodo(1, 'idea', 'Tema del carrusel',            100, 300, n_inputs=0),
        '2': _build_nodo(2, 'investigacion', 'Investigar tema',      350, 300),
        '3': _build_nodo(3, 'concepto_creativo', 'Concepto visual',  600, 300),
        '4': _build_nodo(4, 'carrusel', 'Contenido slides',          850, 300),
        '5': _build_nodo(5, 'adapt_instagram', 'Caption + hashtags', 1100, 300),
        '6': _build_nodo(6, 'resultado_final', 'Publicar',          1350, 300, n_outputs=0),
    }
    for i in range(1, 6):
        nodos[str(i)]['outputs']['output_1']['connections'] = [
            {'node': str(i+1), 'output': 'input_1'}
        ]
    return {'drawflow': {'Home': {'data': nodos}}}


def _plantilla_imagen_conceptual() -> dict:
    """Plantilla: Imagen conceptual de marca (5 nodos)."""
    nodos = {
        '1': _build_nodo(1, 'idea', 'Concepto visual',               100, 250, n_inputs=0),
        '2': _build_nodo(2, 'concepto_creativo', 'Dirección artística', 350, 250),
        '3': _build_nodo(3, 'prompt_imagen', 'Prompt para imagen',   600, 250),
        '4': _build_nodo(4, 'recurso_multimedia', 'Imagen generada', 850, 250),
        '5': _build_nodo(5, 'resultado_final', 'Publicar',          1100, 250, n_outputs=0),
    }
    for i in range(1, 5):
        nodos[str(i)]['outputs']['output_1']['connections'] = [
            {'node': str(i+1), 'output': 'input_1'}
        ]
    return {'drawflow': {'Home': {'data': nodos}}}


def _plantilla_video_cinematografico() -> dict:
    """Plantilla: Video cinematográfico Google Flow (7 nodos)."""
    nodos = {
        '1': _build_nodo(1, 'idea', 'Concepto audiovisual',          100, 300, n_inputs=0),
        '2': _build_nodo(2, 'concepto_creativo', 'Dirección creativa', 350, 300),
        '3': _build_nodo(3, 'guion_audiovisual', 'Guion por escenas', 600, 300),
        '4': _build_nodo(4, 'storyboard', 'Descripción visual',       850, 300),
        '5': _build_nodo(5, 'prompt_video', 'Prompts Google Flow',   1100, 300),
        '6': _build_nodo(6, 'recurso_multimedia', 'Video generado',  1350, 300),
        '7': _build_nodo(7, 'resultado_final', 'Publicar',           1600, 300, n_outputs=0),
    }
    for i in range(1, 7):
        nodos[str(i)]['outputs']['output_1']['connections'] = [
            {'node': str(i+1), 'output': 'input_1'}
        ]
    return {'drawflow': {'Home': {'data': nodos}}}


def _plantilla_linkedin() -> dict:
    """Plantilla: Publicación profesional LinkedIn (6 nodos)."""
    nodos = {
        '1': _build_nodo(1, 'idea', 'Tema para LinkedIn',           100, 250, n_inputs=0),
        '2': _build_nodo(2, 'concepto_creativo', 'Ángulo profesional', 350, 250),
        '3': _build_nodo(3, 'texto_publicacion', 'Texto borrador',   600, 250),
        '4': _build_nodo(4, 'adapt_linkedin', 'Versión LinkedIn',    850, 250),
        '5': _build_nodo(5, 'revision', 'Revisión editorial',       1100, 250),
        '6': _build_nodo(6, 'resultado_final', 'Publicar',          1350, 250, n_outputs=0),
    }
    for i in range(1, 6):
        nodos[str(i)]['outputs']['output_1']['connections'] = [
            {'node': str(i+1), 'output': 'input_1'}
        ]
    return {'drawflow': {'Home': {'data': nodos}}}


@contenido_bp.route('/api/generar-diario', methods=['POST'])
@_require_access
@csrf.exempt
def api_generar_diario():
    """
    Inicia la generación de la Entrega de Hoy.
    - Dedup: si ya existe EntregaDiaria para hoy y el pipeline NO está en error, rechaza.
    - Crea pipeline 'diario', registra EntregaDiaria, ejecuta todo en background.
    """
    from app.models.content_pipeline import EntregaDiaria, ContentPipeline
    from app.services.content.pipeline_coordinator import create_pipeline, run_pipeline_auto
    import threading

    force = (request.json or {}).get('force', False)

    # Dedup check
    entrega_existente = EntregaDiaria.get_today()
    if entrega_existente and not force:
        pip = entrega_existente.pipeline
        if pip and pip.status not in ('error', 'cancelled'):
            return jsonify({
                'ok':         False,
                'msg':        f'Ya existe entrega para hoy (pipeline #{pip.id}, estado: {pip.status}).',
                'pipeline_id': pip.id,
                'status':     pip.status,
                'duplicate':  True,
            }), 409

    try:
        from datetime import date as _d
        from app.utils.formatters import now_peru
        hoy_str = _d.today().strftime('%Y-%m-%d')
        pipeline = create_pipeline(
            'diario',
            title    = f'Entrega diaria {hoy_str}',
            user_id  = None,
            notes    = 'Generado automáticamente',
        )

        # Registrar EntregaDiaria
        if entrega_existente:
            entrega_existente.pipeline_id = pipeline.id
            entrega_existente.status = 'generando'
            entrega = entrega_existente
        else:
            entrega = EntregaDiaria(
                fecha      = _d.today(),
                pipeline_id = pipeline.id,
                status     = 'generando',
            )
            db.session.add(entrega)
        db.session.commit()

        # Ejecutar en background para no bloquear la respuesta HTTP
        def _bg():
            from app import create_app
            app_ctx = create_app()
            with app_ctx.app_context():
                from app.models.content_pipeline import EntregaDiaria as ED
                from app.models.content_proposal import ContentProposal
                from app.services.content.pipeline_coordinator import run_pipeline_auto
                from app.extensions import db as _db
                result = run_pipeline_auto(pipeline.id)
                # Actualizar EntregaDiaria
                e = ED.query.filter_by(pipeline_id=pipeline.id).first()
                if e:
                    if result.get('ok'):
                        nok = ContentProposal.query.filter_by(
                            pipeline_id=pipeline.id, delivery_type='noticia').count()
                        cok = ContentProposal.query.filter_by(
                            pipeline_id=pipeline.id, delivery_type='comercial').count()
                        e.status       = 'listo' if (nok >= 3 and cok >= 3) else 'parcial'
                        e.noticias_ok  = nok
                        e.comercial_ok = cok
                    else:
                        e.status = 'error'
                        e.notas  = result.get('reason', '')
                    from app.utils.formatters import now_peru as _np
                    e.generado_at = _np()
                    _db.session.commit()

        t = threading.Thread(target=_bg, daemon=True)
        t.start()

        return jsonify({
            'ok':          True,
            'pipeline_id': pipeline.id,
            'msg':         'Entrega diaria iniciada. Recarga en ~2-3 min.',
        })

    except Exception as e:
        log.error(f'[Contenido] generar-diario: {e}', exc_info=True)
        return jsonify({'ok': False, 'msg': str(e)}), 500


@contenido_bp.route('/api/generar-diario-sync', methods=['POST'])
@csrf.exempt
def api_generar_diario_sync():
    """
    Versión síncrona de generar-diario (para el scheduler / cron externo).
    Protegida por X-Cron-Token (si ESTUDIO_CRON_TOKEN está configurado).
    Bloquea hasta completar. No usar desde el navegador.
    """
    import os
    token_esperado = os.environ.get('ESTUDIO_CRON_TOKEN', '').strip()
    if not token_esperado:
        return jsonify({'ok': False, 'msg': 'ESTUDIO_CRON_TOKEN no configurado en el servidor'}), 503
    token_recibido = request.headers.get('X-Cron-Token', '').strip()
    if not token_recibido or token_recibido != token_esperado:
        return jsonify({'ok': False, 'msg': 'No autorizado'}), 401
    from app.models.content_pipeline import EntregaDiaria
    from app.services.content.pipeline_coordinator import create_pipeline, run_pipeline_auto
    from datetime import date as _d

    force = (request.json or {}).get('force', False)
    entrega_existente = EntregaDiaria.get_today()
    if entrega_existente and not force:
        pip = entrega_existente.pipeline
        if pip and pip.status not in ('error', 'cancelled'):
            return jsonify({'ok': False, 'duplicate': True,
                            'pipeline_id': pip.id, 'status': pip.status}), 409

    try:
        from app.utils.formatters import now_peru
        hoy_str  = _d.today().strftime('%Y-%m-%d')
        pipeline = create_pipeline('diario', title=f'Entrega diaria {hoy_str}', user_id=None)

        if entrega_existente:
            entrega_existente.pipeline_id = pipeline.id
            entrega_existente.status = 'generando'
            entrega = entrega_existente
        else:
            entrega = EntregaDiaria(
                fecha=_d.today(), pipeline_id=pipeline.id, status='generando')
            db.session.add(entrega)
        db.session.commit()

        # Run pipeline in OS thread via tpool to avoid blocking eventlet hub.
        # OS threads do NOT inherit Flask app context — capture app object first.
        from flask import current_app as _flask_app
        _app    = _flask_app._get_current_object()
        _pip_id = pipeline.id

        def _run_sync():
            with _app.app_context():
                from app.services.content.pipeline_coordinator import run_pipeline_auto as _rpa
                return _rpa(_pip_id)

        try:
            import concurrent.futures as _cf
            with _cf.ThreadPoolExecutor(max_workers=1) as _ex:
                result = _ex.submit(_run_sync).result(timeout=300)
        except Exception:
            result = _run_sync()

        from app.models.content_proposal import ContentProposal
        nok = ContentProposal.query.filter_by(pipeline_id=pipeline.id, delivery_type='noticia').count()
        cok = ContentProposal.query.filter_by(pipeline_id=pipeline.id, delivery_type='comercial').count()
        entrega.status       = 'listo' if (result.get('ok') and nok >= 3 and cok >= 3) else (
            'parcial' if result.get('ok') else 'error')
        entrega.noticias_ok  = nok
        entrega.comercial_ok = cok
        entrega.generado_at  = now_peru()
        if not result.get('ok'):
            entrega.notas = result.get('reason', '')
        db.session.commit()

        return jsonify({**result, 'pipeline_id': pipeline.id,
                        'noticias_ok': nok, 'comercial_ok': cok})

    except Exception as e:
        log.error(f'[Contenido] generar-diario-sync: {e}', exc_info=True)
        return jsonify({'ok': False, 'msg': str(e)}), 500


@contenido_bp.route('/api/propuesta/<int:pid>/aprobar-diario', methods=['POST'])
@_require_access
@csrf.exempt
def api_aprobar_diario(pid):
    """Aprueba una pieza de la entrega diaria, actualizando resource_status."""
    from app.models.content_proposal import ContentProposal
    p = ContentProposal.query.get_or_404(pid)
    p.status          = 'aprobado'
    p.resource_status = 'aprobado'
    p.updated_at      = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'resource_status': 'aprobado'})


@contenido_bp.route('/api/propuesta/<int:pid>/planificar-diario', methods=['POST'])
@_require_access
@csrf.exempt
def api_planificar_diario(pid):
    """Marca una pieza como planificada para publicación manual."""
    from app.models.content_proposal import ContentProposal
    p = ContentProposal.query.get_or_404(pid)
    data = request.json or {}
    date_str = data.get('scheduled_at', '')
    if date_str:
        try:
            p.scheduled_at = datetime.strptime(date_str, '%Y-%m-%dT%H:%M')
        except ValueError:
            pass
    p.status          = 'programado'
    p.resource_status = 'planificado'
    p.updated_at      = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'resource_status': 'planificado'})


@contenido_bp.route('/api/propuesta/<int:pid>/cargar-recurso-diario', methods=['POST'])
@_require_access
@csrf.exempt
def api_cargar_recurso_diario(pid):
    """Carga imagen/video generado externamente para una pieza diaria."""
    from app.models.content_proposal import ContentProposal
    import os
    from flask import current_app
    from werkzeug.utils import secure_filename

    p = ContentProposal.query.get_or_404(pid)
    f = request.files.get('file')
    if not f:
        return jsonify({'ok': False, 'msg': 'Falta archivo'}), 400

    ext     = os.path.splitext(f.filename)[1].lower()
    allowed = {'.mp4', '.mov', '.png', '.jpg', '.jpeg', '.webp'}
    if ext not in allowed:
        return jsonify({'ok': False, 'msg': f'Extensión no permitida: {ext}'}), 400

    save_dir = os.path.join(current_app.root_path, 'static', 'content', 'uploads')
    os.makedirs(save_dir, exist_ok=True)
    fname    = secure_filename(f'diario_{pid}_{now_peru().strftime("%Y%m%d%H%M%S")}{ext}')
    fpath    = os.path.join(save_dir, fname)
    f.save(fpath)

    p.image_path      = f'content/uploads/{fname}'
    p.image_format    = ext.lstrip('.')
    p.resource_status = 'recurso_cargado'
    p.updated_at      = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'path': f'/static/{p.image_path}',
                    'resource_status': 'recurso_cargado'})


# ── BANDEJA DE PROPUESTAS (diario_v2) ─────────────────────────────────────────

def _proposal_to_bandeja_dict(p):
    """Serializa una ContentProposal para la bandeja."""
    import os as _os
    slides = []
    if p.script_scenes:
        try:
            slides = json.loads(p.script_scenes)
        except Exception:
            pass
    carousel_zip = None
    if p.image_format == 'carousel_zip' and p.visual_idea:
        carousel_zip = p.visual_idea   # ruta relativa a static/

    return {
        'id':                 p.id,
        'pilar':              p.pilar or p.delivery_type or '—',
        'topic':              p.topic or '',
        'audiencia':          p.audience or '',
        'canal':              p.network or '',
        'formato':            p.image_format or 'post',
        'text_body':          p.text_body or '',
        'cta':                p.cta or '',
        'hashtags':           p.hashtags or '',
        'status':             p.status,
        'resource_status':    p.resource_status or 'prompt_listo',
        'revisor_notas':      p.revisor_notas or '',
        'correcciones':       p.correcciones_list,
        'objetivo_metrica':   p.objetivo_metrica or '',
        'hipotesis':          p.hipotesis_editorial or '',
        'image_url':          f'/static/{p.image_path}' if p.image_path else None,
        'carousel_zip_url':   f'/static/{carousel_zip}' if carousel_zip else None,
        'flow_prompt':        p.flow_prompt or '',
        'slides':             slides,
        'sources':            p.sources_list[:5],
        'adjustment_request': p.adjustment_request or '',
        'adjustment_result':  p.adjustment_result or '',
        'created_at':         p.created_at.strftime('%H:%M') if p.created_at else '',
        'proyecto_id':        p.proyecto_id,
    }


@contenido_bp.route('/api/bandeja-hoy', methods=['GET'])
@_require_access
@csrf.exempt
def api_bandeja_hoy():
    """
    Estado de la entrega de hoy: status del pipeline + lista de propuestas.
    Incluye diagnóstico del pipeline si se solicita ?diagnostico=1.
    """
    from datetime import date
    from app.models.content_pipeline import EntregaDiaria, ContentPipeline, PipelineStage
    from app.models.content_proposal import ContentProposal

    today   = date.today()
    entrega = EntregaDiaria.query.filter_by(fecha=today).first()
    with_diag = request.args.get('diagnostico') == '1'

    if not entrega:
        return jsonify({
            'ok':      True,
            'status':  'sin_entrega',
            'fecha':   today.isoformat(),
            'proposals': [],
            'msg':     'No hay entrega programada para hoy. Puedes generarla manualmente.',
        })

    proposals = ContentProposal.query.filter_by(
        pipeline_id=entrega.pipeline_id
    ).order_by(ContentProposal.id).all() if entrega.pipeline_id else []

    result = {
        'ok':          True,
        'status':      entrega.status,
        'fecha':       today.isoformat(),
        'generado_at': entrega.generado_at.strftime('%H:%M') if entrega.generado_at else None,
        'notas':       entrega.notas or '',
        'proposals':   [_proposal_to_bandeja_dict(p) for p in proposals],
        'pipeline_id': entrega.pipeline_id,
    }

    if with_diag and entrega.pipeline_id:
        pipeline = ContentPipeline.query.get(entrega.pipeline_id)
        stages   = PipelineStage.query.filter_by(pipeline_id=entrega.pipeline_id).order_by(PipelineStage.seq).all()
        result['diagnostico'] = {
            'pipeline_status': pipeline.status if pipeline else '?',
            'pipeline_type':   pipeline.type if pipeline else '?',
            'stages': [
                {
                    'seq':       s.seq,
                    'agent':     s.agent_role,
                    'status':    s.status,
                    'started':   s.started_at.strftime('%H:%M:%S') if s.started_at else None,
                    'completed': s.completed_at.strftime('%H:%M:%S') if s.completed_at else None,
                    'error':     s.error_msg,
                }
                for s in stages
            ],
        }

    return jsonify(result)


@contenido_bp.route('/api/bandeja/forzar', methods=['POST'])
@_require_access
@csrf.exempt
def api_bandeja_forzar():
    """Fuerza la generación del ciclo diario (para pruebas o recuperación manual)."""
    from app.services.content.daily_scheduler import try_generate_today
    from flask import current_app as _flask_app
    import concurrent.futures as _cf

    force = request.json.get('force', False) if request.is_json else False

    _app = _flask_app._get_current_object()

    def _gen():
        with _app.app_context():
            return try_generate_today(force=bool(force))

    try:
        with _cf.ThreadPoolExecutor(max_workers=1) as _ex:
            ok, msg = _ex.submit(_gen).result(timeout=120)
        return jsonify({'ok': ok, 'msg': msg})
    except Exception as e:
        return jsonify({'ok': False, 'msg': str(e)}), 500


@contenido_bp.route('/api/propuesta/<int:pid>/bandeja-aprobar', methods=['POST'])
@_require_access
@csrf.exempt
def api_bandeja_aprobar(pid):
    """Aprueba una propuesta desde la bandeja."""
    from app.models.content_proposal import ContentProposal
    p = ContentProposal.query.get_or_404(pid)
    p.status         = 'aprobado'
    p.resource_status = 'aprobado'
    p.updated_at      = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'status': p.status})


@contenido_bp.route('/api/propuesta/<int:pid>/bandeja-descartar', methods=['POST'])
@_require_access
@csrf.exempt
def api_bandeja_descartar(pid):
    """Descarta (rechaza) una propuesta desde la bandeja."""
    from app.models.content_proposal import ContentProposal
    data   = request.get_json(silent=True) or {}
    motivo = data.get('motivo', '')
    p = ContentProposal.query.get_or_404(pid)
    p.status           = 'rechazado'
    p.rejection_reason = motivo
    p.updated_at       = now_peru()
    db.session.commit()
    return jsonify({'ok': True, 'status': p.status})


@contenido_bp.route('/api/propuesta/<int:pid>/bandeja-ajuste', methods=['POST'])
@_require_access
@csrf.exempt
def api_bandeja_ajuste(pid):
    """
    Aplica un ajuste editorial a una propuesta.
    Llama a Claude directamente con el texto actual + instrucción del usuario.
    La propuesta vuelve a 'pendiente_aprobacion' con el texto corregido.
    """
    from app.models.content_proposal import ContentProposal
    from app.services.ai.client import ask_with_usage, SONNET
    from flask import current_app as _flask_app
    import concurrent.futures as _cf

    data       = request.get_json(silent=True) or {}
    instruccion = data.get('instruccion', '').strip()
    if not instruccion:
        return jsonify({'ok': False, 'msg': 'Instrucción requerida'}), 400

    p = ContentProposal.query.get_or_404(pid)
    texto_original = p.text_body or ''
    _app = _flask_app._get_current_object()

    def _apply():
        with _app.app_context():
            system = (
                'Eres el Editor de Qoricash. Aplica las instrucciones del equipo editorial '
                'al copy sin inventar datos nuevos. Español peruano. '
                'Devuelve solo el texto corregido.'
            )
            resultado, _, _ = ask_with_usage(
                f'Texto actual:\n{texto_original}\n\n'
                f'Instrucción de ajuste:\n{instruccion}\n\n'
                f'Reescribe aplicando la instrucción. Solo el texto, sin explicaciones.',
                system=system, model=SONNET, max_tokens=1200,
            )
            return resultado

    try:
        with _cf.ThreadPoolExecutor(max_workers=1) as _ex:
            texto_nuevo = _ex.submit(_apply).result(timeout=60)
        if not texto_nuevo or len(texto_nuevo.strip()) < 20:
            raise ValueError('Respuesta vacía del ajuste')

        p2 = ContentProposal.query.get(pid)
        p2.text_body          = texto_nuevo.strip()
        p2.adjustment_request = instruccion
        p2.adjustment_result  = texto_nuevo.strip()
        p2.resource_status    = 'pendiente_aprobacion'
        p2.status             = 'borrador'
        p2.updated_at         = now_peru()
        db.session.commit()
        return jsonify({'ok': True, 'text_body': p2.text_body, 'status': p2.status})

    except Exception as e:
        log.error(f'[bandeja_ajuste] pid={pid}: {e}')
        return jsonify({'ok': False, 'msg': str(e)}), 500


@contenido_bp.route('/api/propuesta/<int:pid>/bandeja-descargar')
@_require_access
def api_bandeja_descargar(pid):
    """
    Descarga el paquete de la propuesta como ZIP:
    - texto.txt con el copy final
    - imagen (si existe)
    - láminas del carrusel (si es carousel_zip)
    - flow_prompt.txt
    """
    import io, zipfile as _zip
    from app.models.content_proposal import ContentProposal

    p = ContentProposal.query.get_or_404(pid)
    buf = io.BytesIO()

    with _zip.ZipFile(buf, 'w', _zip.ZIP_DEFLATED) as zf:
        # Texto
        texto = (
            f'Pilar: {p.pilar or ""}\n'
            f'Tema: {p.topic or ""}\n'
            f'Canal: {p.network or ""}\n'
            f'Audiencia: {p.audience or ""}\n\n'
            f'--- COPY ---\n{p.text_body or ""}\n\n'
            f'CTA: {p.cta or ""}\n'
            f'Hashtags: {p.hashtags or ""}\n'
        )
        zf.writestr('texto.txt', texto.encode('utf-8'))

        # Prompt visual
        if p.flow_prompt:
            zf.writestr('flow_prompt.txt', p.flow_prompt.encode('utf-8'))

        # Imagen principal
        if p.image_path:
            full_path = Path(current_app.root_path) / 'static' / p.image_path
            if full_path.exists():
                zf.write(full_path, arcname=full_path.name)

        # ZIP de carrusel
        if p.image_format == 'carousel_zip' and p.visual_idea:
            zip_path = Path(current_app.root_path) / 'static' / p.visual_idea
            if zip_path.exists():
                zf.write(zip_path, arcname=zip_path.name)

    buf.seek(0)
    nombre = (p.topic or f'propuesta_{pid}').replace(' ', '_')[:40]
    return send_file(buf, mimetype='application/zip',
                     as_attachment=True,
                     download_name=f'QoriCash_{nombre}.zip')


@contenido_bp.route('/api/propuesta/<int:pid>/abrir-canvas', methods=['POST'])
@_require_access
@csrf.exempt
def api_abrir_en_canvas(pid):
    """
    Crea un proyecto canvas vinculado a la propuesta (si no existe ya).
    Retorna el project id para redirigir al Estudio Creativo.
    """
    from app.models.content_proposal import ContentProposal
    from app.models.creative_project import CreativeProject

    p = ContentProposal.query.get_or_404(pid)

    if p.proyecto_id:
        proy = CreativeProject.query.get(p.proyecto_id)
        if proy:
            return jsonify({'ok': True, 'proyecto_id': proy.id, 'nombre': proy.nombre})

    # Crear nuevo proyecto canvas con el contenido de la propuesta como nodo inicial
    proy = CreativeProject(
        nombre       = (p.topic or f'Propuesta {pid}')[:120],
        pilar        = p.pilar or 'comercial',
        objetivo     = p.objective or '',
        estado       = 'borrador',
        created_by   = current_user.id,
        canvas_data  = json.dumps({
            'drawflow': {
                'Home': {
                    'data': {
                        '1': {
                            'id': 1, 'name': 'texto_publicacion',
                            'data': {'titulo': p.topic or '', 'contenido': p.text_body or ''},
                            'class': 'texto_publicacion', 'html': '',
                            'typenode': False,
                            'inputs': {}, 'outputs': {'output_1': {'connections': []}},
                            'pos_x': 100, 'pos_y': 100,
                        }
                    }
                }
            }
        }),
    )
    db.session.add(proy)
    db.session.flush()
    p.proyecto_id = proy.id
    db.session.commit()
    return jsonify({'ok': True, 'proyecto_id': proy.id, 'nombre': proy.nombre})
