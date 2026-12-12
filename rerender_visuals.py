"""
rerender_visuals.py — Re-renderiza los visuales de las 5 propuestas del
último pipeline diario_v2 usando brand_templates.py actualizado.

Sin llamadas a Anthropic: lee briefs y slides del output del Editor (DB)
y vuelve a generar las imágenes Pillow sobre los mismos paths.

Uso:
    python3 rerender_visuals.py              # último pipeline
    python3 rerender_visuals.py --pipeline 5 # pipeline específico
"""
import os, sys, json, io, pathlib, argparse

os.environ['FLASK_CLI_ONLY'] = 'true'
os.environ['FLASK_ENV']      = 'development'
os.environ.setdefault('SECRET_KEY', 'rerender-secret')

# DB aislada — forzar ANTES de cargar cualquier .env para no pisar con PG URL
_script_dir = pathlib.Path(__file__).parent
os.chdir(_script_dir)
os.environ['DATABASE_URL'] = f'sqlite:///{_script_dir}/ciclo_real_test.db'

# Cargar resto del .env (excepto DATABASE_URL ya fijada)
env_path = _script_dir.parent / 'qoricash' / '.env'
if env_path.exists():
    for line in env_path.read_text().splitlines():
        if '=' in line and not line.startswith('#') and not line.startswith('DATABASE_URL'):
            k, _, v = line.partition('=')
            os.environ.setdefault(k.strip(), v.strip())

from app import create_app
from app.extensions import db

app = create_app()

parser = argparse.ArgumentParser()
parser.add_argument('--pipeline', type=int, default=None)
args = parser.parse_args()

with app.app_context():
    import importlib
    for m in ('app.models.content_pipeline', 'app.models.content_proposal'):
        importlib.import_module(m)
    db.create_all()

    from app.models.content_pipeline import ContentPipeline, PipelineStage
    from app.models.content_proposal import ContentProposal
    from app.services.content.brand_templates import (
        render_instagram_post, render_linkedin_card,
        render_carousel_slide, render_carousel_zip as _render_carousel_zip,
        render_story_cover,
    )
    from PIL import Image
    import numpy as np

    BRAND_BLUE = (26, 107, 254)

    def check_blue(img_bytes):
        img = Image.open(io.BytesIO(img_bytes)).convert('RGB')
        arr = np.array(img)
        blue = (
            (np.abs(arr[:,:,0].astype(int) - BRAND_BLUE[0]) < 25) &
            (np.abs(arr[:,:,1].astype(int) - BRAND_BLUE[1]) < 25) &
            (np.abs(arr[:,:,2].astype(int) - BRAND_BLUE[2]) < 25)
        )
        pct = blue.sum() / (arr.shape[0] * arr.shape[1]) * 100
        return pct, img.width, img.height

    # Seleccionar pipeline
    if args.pipeline:
        pipeline = ContentPipeline.query.get(args.pipeline)
    else:
        pipeline = (ContentPipeline.query
                    .filter_by(type='diario_v2')
                    .order_by(ContentPipeline.id.desc())
                    .first())

    if not pipeline:
        print('ERROR: No se encontró pipeline diario_v2 en la DB.')
        sys.exit(1)

    print(f'\nPipeline #{pipeline.id}: {pipeline.title} [{pipeline.status}]')

    # Cargar editor output para slides de carrusel
    editor_stage = PipelineStage.query.filter_by(
        pipeline_id=pipeline.id, agent_role='editor'
    ).first()
    slides_by_pilar = {}
    if editor_stage and editor_stage.output_data:
        try:
            ed_out = json.loads(editor_stage.output_data) if isinstance(editor_stage.output_data, str) else editor_stage.output_data
            for pieza in ed_out.get('piezas', []):
                p = pieza.get('pilar', '')
                if p and pieza.get('slides_content'):
                    slides_by_pilar[p] = pieza['slides_content']
        except Exception as e:
            print(f'  Aviso: no se pudo leer editor output: {e}')

    proposals = (ContentProposal.query
                 .filter_by(pipeline_id=pipeline.id)
                 .order_by(ContentProposal.pilar)
                 .all())

    if not proposals:
        print('No hay propuestas en este pipeline.')
        sys.exit(1)

    img_dir = pathlib.Path('app/static/content/img')
    img_dir.mkdir(parents=True, exist_ok=True)

    print(f'\nRe-renderizando {len(proposals)} propuestas con brand_templates actualizado...\n')
    print('=' * 65)

    for p in proposals:
        pilar   = p.pilar or '?'
        topic   = p.topic or ''
        canal   = p.network or 'instagram'
        fmt     = p.image_format or 'png'
        cta     = p.cta or ''
        slides  = slides_by_pilar.get(pilar, [])
        body_lines = [l.strip() for l in (p.text_body or '').split('\n') if l.strip()][:3]
        tag     = pilar.upper()[:12]

        print(f'\n── {pilar.upper()} [{canal} / {fmt}]')
        print(f'   Tema: {topic[:70]}')

        try:
            if fmt == 'carousel_zip' and slides:
                # Re-render ZIP
                zip_bytes, slide_names = _render_carousel_zip(
                    proposal_id=p.id, topic=topic, slides=slides,
                    cta=cta, tag=tag,
                )
                # Save ZIP (use same path stored in visual_idea)
                zip_path_rel = p.visual_idea  # e.g. 'content/img/carousel_5_mercados.zip'
                if zip_path_rel:
                    zip_path = pathlib.Path('app/static') / zip_path_rel
                    zip_path.parent.mkdir(parents=True, exist_ok=True)
                    zip_path.write_bytes(zip_bytes)
                    print(f'   ZIP: {zip_path.name} — {len(zip_bytes)//1024} KB — {len(slide_names)} láminas')

                # Re-render cover
                cover_bytes = render_carousel_slide(
                    titulo=topic, cuerpo='', numero=0, total=len(slides),
                    tag=tag, is_cover=True,
                )
                if p.image_path:
                    cover_path = pathlib.Path('app/static') / p.image_path
                    cover_path.parent.mkdir(parents=True, exist_ok=True)
                    cover_path.write_bytes(cover_bytes)
                    blue_pct, w, h = check_blue(cover_bytes)
                    status = 'OK_BRAND' if blue_pct > 0.5 else 'WARN'
                    print(f'   Cover: {cover_path.name} — {len(cover_bytes)//1024} KB — [{status}] azul={blue_pct:.1f}%')

            elif 'linkedin' in canal or pilar == 'marca':
                img_bytes = render_linkedin_card(topic=topic, body_lines=body_lines,
                                                 cta=cta, tag=tag)
                if p.image_path:
                    out_path = pathlib.Path('app/static') / p.image_path
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(img_bytes)
                    blue_pct, w, h = check_blue(img_bytes)
                    status = 'OK_BRAND' if blue_pct > 0.5 else 'WARN'
                    print(f'   PNG: {out_path.name} — {len(img_bytes)//1024} KB — [{status}] {w}x{h} azul={blue_pct:.1f}%')

            else:
                # Instagram / Facebook / comunidad
                img_bytes = render_instagram_post(topic=topic, body_lines=body_lines,
                                                  cta=cta, tag=tag)
                if p.image_path:
                    out_path = pathlib.Path('app/static') / p.image_path
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(img_bytes)
                    blue_pct, w, h = check_blue(img_bytes)
                    status = 'OK_BRAND' if blue_pct > 0.5 else 'WARN'
                    print(f'   PNG: {out_path.name} — {len(img_bytes)//1024} KB — [{status}] {w}x{h} azul={blue_pct:.1f}%')

        except Exception as e:
            print(f'   ERROR: {e}')

    print('\n' + '=' * 65)
    print('  RE-RENDER COMPLETO')
    print('=' * 65)

    # Show copy for all proposals
    print('\n── COPY COMPLETO DE LAS 5 PIEZAS ──')
    for i, p in enumerate(proposals, 1):
        pilar = (p.pilar or '?').upper()
        canal = p.network or '?'
        fmt   = p.image_format or 'png'
        obj   = p.objetivo_metrica or '?'
        print(f'\n╔══ P{i}: [{pilar}]  {canal.upper()} · {fmt} · objetivo:{obj}')
        print(f'║  Tema: {p.topic}')
        print(f'╠══ COPY:')
        for line in (p.text_body or '').split('\n'):
            if line.strip():
                print(f'║  {line.strip()}')
        print(f'╠══ CTA: {p.cta or "(sin CTA)"}')
        print(f'║  Hipótesis: {(p.hipotesis_editorial or "(no registrada)")[:120]}')
        if p.visual_idea:
            print(f'║  Visual path: {p.visual_idea}')
        if p.revisor_notas:
            print(f'║  Revisor: {p.revisor_notas[:120]}')
        print(f'╚══ resource_status: {p.resource_status or "?"}')

    print('\nScript finalizado.')
