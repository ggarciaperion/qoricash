"""
ciclo_real_v2.py — Validación con Anthropic real del pipeline diario_v2.

Ejecuta el mismo recorrido que usa el scheduler de producción:
  create_pipeline('diario_v2') → run_pipeline_auto(id)

Sin mocks. Mide duración y consumo de tokens por etapa.
Reporta las 5 propuestas con gancho, copy, canal y visual generado.
"""
import os, sys, time, json, pathlib, zipfile, importlib, textwrap

# ── Env ────────────────────────────────────────────────────────────────────────
API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')
if not API_KEY or not API_KEY.startswith('sk-'):
    # Try loading from production .env
    env_path = pathlib.Path(__file__).parent.parent / 'qoricash' / '.env'
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            if '=' in line and not line.startswith('#'):
                k, _, v = line.partition('=')
                os.environ.setdefault(k.strip(), v.strip())
        API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')

if not API_KEY or not API_KEY.startswith('sk-'):
    print('ERROR: ANTHROPIC_API_KEY no encontrada.')
    sys.exit(1)

# Use relative path (same pattern as working test suite — absolute path causes
# SQLite/eventlet issue with this SQLAlchemy version)
os.chdir(pathlib.Path(__file__).parent)
os.environ['DATABASE_URL'] = 'sqlite:///ciclo_real_test.db'
os.environ['FLASK_ENV']    = 'development'   # avoid ProductionConfig PostgreSQL connect_args
os.environ.setdefault('SECRET_KEY', 'ciclo-real-test-secret')

# FLASK_CLI_ONLY=true → omite eventlet.monkey_patch() en app/__init__.py
# Sin esto, los sockets quedan parchados por eventlet pero sin un hub corriendo,
# lo que provoca errno 57 (ENOTCONN) en requests.get() al intentar RSS live.
os.environ['FLASK_CLI_ONLY'] = 'true'

print(f'API key: {API_KEY[:12]}...{API_KEY[-4:]}')
print(f'DB: ciclo_real_test.db (cwd={pathlib.Path.cwd()})')

# ── Token counter ──────────────────────────────────────────────────────────────
_usage = {'input': 0, 'output': 0, 'calls': 0}

def _wrap_client():
    import app.services.ai.client as _ai

    _orig_ask_json        = _ai.ask_json
    _orig_ask_with_usage  = _ai.ask_with_usage

    def _tracked_ask_json(prompt, system='', model=None, max_tokens=None):
        t0 = time.time()
        result = _orig_ask_json(prompt, system=system, model=model, max_tokens=max_tokens)
        _usage['calls'] += 1
        # ask_json doesn't expose tokens directly — approximate from result size
        _usage['input']  += len(prompt) // 4
        _usage['output'] += len(json.dumps(result, ensure_ascii=False)) // 4 if result else 0
        print(f'    [AI ask_json] {time.time()-t0:.1f}s', flush=True)
        return result

    def _tracked_ask_with(prompt, system='', model=None, max_tokens=None):
        t0 = time.time()
        text, inp, out = _orig_ask_with_usage(prompt, system=system, model=model, max_tokens=max_tokens)
        _usage['input']  += inp
        _usage['output'] += out
        _usage['calls']  += 1
        print(f'    [AI ask_with] {time.time()-t0:.1f}s  {inp}+{out} tok', flush=True)
        return text, inp, out

    _ai.ask_json        = _tracked_ask_json
    _ai.ask_with_usage  = _tracked_ask_with

# ── App setup ──────────────────────────────────────────────────────────────────
print('\nCargando app…', flush=True)
_wrap_client()   # patch BEFORE create_app imports modules

from app import create_app
from app.extensions import db

app = create_app()

with app.app_context():
    for m in ('app.models.user', 'app.models.content_pipeline',
              'app.models.creative_project', 'app.models.content_proposal'):
        importlib.import_module(m)
    db.create_all()
    print('DB creada OK')

# ── Ciclo real ─────────────────────────────────────────────────────────────────
print('\n' + '='*65)
print('  CICLO REAL diario_v2 — Anthropic API')
print('='*65)

t_total = time.time()
stage_times = {}
stage_tokens = {}

# Monkey-patch run_pipeline_auto to track per-stage timing
import app.services.content.pipeline_coordinator as _coord

_orig_run_stage = _coord.run_stage

# Map seq → agent_role for diario_v2 (used only for display labels)
_SEQ_LABEL = {1: 'investigador', 2: 'director_editorial', 3: 'editor',
              4: 'productor', 5: 'revisor'}

def _timed_run_stage(pipeline_id, seq=None, user_instruction='', user_urls=None):
    label = _SEQ_LABEL.get(seq, f'seq={seq}')
    t0_s = time.time()
    tok_before = _usage.copy()
    result = _orig_run_stage(pipeline_id, seq=seq,
                             user_instruction=user_instruction,
                             user_urls=user_urls)
    dt = time.time() - t0_s
    stage_times[label] = dt
    stage_tokens[label] = {
        'input':  _usage['input']  - tok_before['input'],
        'output': _usage['output'] - tok_before['output'],
        'calls':  _usage['calls']  - tok_before['calls'],
    }
    print(f'\n  [{label}] {"OK" if result.get("ok") else "FAIL"} — {dt:.0f}s', flush=True)
    return result

_coord.run_stage = _timed_run_stage

with app.app_context():
    from app.services.content.pipeline_coordinator import create_pipeline, run_pipeline_auto
    from app.models.content_pipeline import EntregaDiaria, ContentPipeline
    from app.models.content_proposal import ContentProposal
    from datetime import date as _date

    today = _date.today()
    # Remove any stale record from a previous partial run
    _existing = EntregaDiaria.query.filter_by(fecha=today).first()
    if _existing:
        db.session.delete(_existing)
        db.session.commit()
        print(f'  (borrada EntregaDiaria previa para {today})', flush=True)
    pipeline = create_pipeline(
        'diario_v2',
        title=f'Entrega real {today}',
        user_id=None,
        notes='ciclo_real_v2.py — validación con API real',
    )
    entrega = EntregaDiaria(fecha=today, pipeline_id=pipeline.id, status='generando')
    db.session.add(entrega)
    db.session.commit()

    pipeline_id = pipeline.id   # store before session might detach
    print(f'\nPipeline #{pipeline_id} creado. Ejecutando…\n', flush=True)
    t_pipeline = time.time()

    result = run_pipeline_auto(pipeline_id)

    duracion_pipeline = time.time() - t_pipeline
    duracion_total    = time.time() - t_total

    # Update entrega
    proposals = ContentProposal.query.filter_by(pipeline_id=pipeline_id).all()
    entrega.status = 'listo' if (result.get('ok') and len(proposals) >= 5) else 'parcial'
    entrega.noticias_ok  = sum(1 for p in proposals if p.delivery_type == 'noticia')
    entrega.comercial_ok = sum(1 for p in proposals if p.delivery_type == 'comercial')
    db.session.commit()

    # ── Reporte por etapa ──────────────────────────────────────────────────────
    print('\n' + '='*65)
    print('  TIEMPOS POR ETAPA')
    print('='*65)
    total_in = total_out = total_calls = 0
    for stage_name, dt in stage_times.items():
        tok = stage_tokens.get(stage_name, {})
        inp, out, calls = tok.get('input',0), tok.get('output',0), tok.get('calls',0)
        total_in += inp; total_out += out; total_calls += calls
        print(f'  {stage_name:<22} {dt:>5.0f}s  {inp:>6} in + {out:>5} out tok  ({calls} llamadas)')
    print(f'\n  TOTAL                  {duracion_pipeline:>5.0f}s  {total_in:>6} in + {total_out:>5} out tok  ({total_calls} llamadas)')

    # Anthropic pricing (Sonnet 3.7): $3/MTok in, $15/MTok out
    cost_in  = total_in  / 1_000_000 * 3.0
    cost_out = total_out / 1_000_000 * 15.0
    print(f'\n  Costo aprox (Sonnet): ${cost_in:.4f} in + ${cost_out:.4f} out = ${cost_in+cost_out:.4f} USD')
    print(f'  Duración total script: {duracion_total:.0f}s')

    # ── Las 5 propuestas ───────────────────────────────────────────────────────
    print('\n' + '='*65)
    print('  LAS 5 PROPUESTAS')
    print('='*65)

    PILAR_LABEL = {
        'mercados':  'Mercados',
        'educacion': 'Educacion',
        'marca':     'Marca',
        'comercial': 'Comercial',
        'comunidad': 'Comunidad',
    }

    for i, p in enumerate(sorted(proposals, key=lambda x: x.pilar or ''), 1):
        pilar = PILAR_LABEL.get(p.pilar, p.pilar or '?')
        print(f'\n── P{i}: [{pilar.upper()}] {p.topic or "(sin tema)"}')
        print(f'   Canal:   {p.network or "?"} | Formato: {p.image_format or "post"} | Objetivo: {p.objetivo_metrica or "?"} ')
        print(f'   Status:  {p.resource_status or "?"} | Revisor: {(p.revisor_notas or "")[:80]}')

        # Gancho: primera línea del copy
        lines = [l.strip() for l in (p.text_body or '').split('\n') if l.strip()]
        gancho  = lines[0] if lines else '(vacío)'
        rest    = ' '.join(lines[1:4]) if len(lines) > 1 else ''
        print(f'\n   GANCHO: {gancho}')
        if rest:
            print(f'   COPY:   {textwrap.fill(rest, 72, subsequent_indent="           ")}')
        print(f'   CTA:    {p.cta or "(sin CTA)"}')
        print(f'   Hipótesis: {(p.hipotesis_editorial or "(no registrada)")[:100]}')

        # Visual
        if p.image_path:
            img_path = pathlib.Path('app/static') / p.image_path
            exists   = img_path.exists()
            size_kb  = img_path.stat().st_size // 1024 if exists else 0
            print(f'   VISUAL: {p.image_path} — {"OK" if exists else "NO EXISTE"} ({size_kb} KB)')
        else:
            print(f'   VISUAL: (no generado) — visual_idea: {(p.visual_idea or "")[:60]}')

        # Carrusel
        if p.image_format == 'carousel_zip' and p.visual_idea:
            zip_path = pathlib.Path('app/static') / p.visual_idea
            if zip_path.exists():
                with zipfile.ZipFile(str(zip_path)) as zf:
                    laminas = zf.namelist()
                print(f'   CARRUSEL ZIP: {zip_path.name} — {len(laminas)} láminas: {laminas}')
                size_kb = zip_path.stat().st_size // 1024
                print(f'   ZIP size: {size_kb} KB')
            else:
                print(f'   CARRUSEL ZIP: {p.visual_idea} — NO EXISTE')

        # Revisión
        if p.correcciones:
            corr = json.loads(p.correcciones) if isinstance(p.correcciones, str) else p.correcciones
            print(f'   CORRECCIONES revisor: {corr[:2]}')

    # ── Identidad QoriCash en archivos PNG ─────────────────────────────────────
    print('\n' + '='*65)
    print('  VERIFICACIÓN DE IDENTIDAD EN VISUALES')
    print('='*65)

    from PIL import Image
    import numpy as np

    BRAND_BLUE = (26, 107, 254)   # #1A6BFE
    img_ok = 0
    img_fail = 0
    for p in proposals:
        if p.image_path:
            path = pathlib.Path('app/static') / p.image_path
            if not path.exists():
                print(f'  {p.pilar}: imagen no existe')
                img_fail += 1
                continue
            try:
                img = Image.open(str(path)).convert('RGB')
                arr = np.array(img)
                # Check blue pixels (within tolerance 15)
                blue_mask = (
                    (np.abs(arr[:,:,0].astype(int) - BRAND_BLUE[0]) < 25) &
                    (np.abs(arr[:,:,1].astype(int) - BRAND_BLUE[1]) < 25) &
                    (np.abs(arr[:,:,2].astype(int) - BRAND_BLUE[2]) < 25)
                )
                blue_pct = blue_mask.sum() / arr.shape[0] / arr.shape[1] * 100
                # Check white pixels
                white_mask = (arr[:,:,0] > 230) & (arr[:,:,1] > 230) & (arr[:,:,2] > 230)
                white_pct  = white_mask.sum() / arr.shape[0] / arr.shape[1] * 100
                # Check black pixels
                black_mask = (arr[:,:,0] < 25) & (arr[:,:,1] < 25) & (arr[:,:,2] < 25)
                black_pct  = black_mask.sum() / arr.shape[0] / arr.shape[1] * 100

                brand_ok = blue_pct > 0.5
                size_str = f'{img.width}x{img.height}'
                status   = 'OK_BRAND' if brand_ok else 'WARN_no_blue'
                print(f'  {p.pilar:<12} [{status}] {size_str}  azul={blue_pct:.1f}%  blanco={white_pct:.1f}%  negro={black_pct:.1f}%')
                if brand_ok:
                    img_ok += 1
                else:
                    img_fail += 1
            except Exception as e:
                print(f'  {p.pilar}: error leyendo imagen — {e}')
                img_fail += 1

    print(f'\n  Imágenes con azul #1A6BFE: {img_ok}/{img_ok+img_fail}')

    # ── Resumen final ──────────────────────────────────────────────────────────
    print('\n' + '='*65)
    print('  RESUMEN')
    print('='*65)
    print(f'  Pipeline: #{pipeline_id} — resultado: {"OK" if result.get("ok") else "PARCIAL/ERROR"}')
    print(f'  Propuestas: {len(proposals)}/5')
    pilares_ok = {p.pilar for p in proposals if p.pilar}
    print(f'  Pilares: {sorted(pilares_ok)}')
    print(f'  resource_status: { {p.pilar: p.resource_status for p in proposals} }')
    has_visual = sum(1 for p in proposals if p.image_path)
    has_carousel = sum(1 for p in proposals if p.image_format == 'carousel_zip')
    print(f'  Con imagen real: {has_visual}/5  |  Carrusel: {has_carousel}/5')
    print(f'\n  Duración pipeline: {duracion_pipeline:.0f}s ({duracion_pipeline/60:.1f} min)')
    print(f'  Tokens (aprox): {total_in} in + {total_out} out = {total_in+total_out} total')
    print(f'  Llamadas AI: {total_calls}')
    print(f'  Costo estimado: ${cost_in+cost_out:.4f} USD')

    entrega_status = entrega.status
    print(f'\n  EntregaDiaria: fecha={today} status={entrega_status}')
    print(f'  Scheduler activo: ACTIVE_DAILY_PIPELINE=diario_v2')
    print(f'  Ventana: 6:00 AM – 7:30 AM Lima — meta: listo a las 8:00 AM')

print('\nScript finalizado.')
