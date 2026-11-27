"""
Art Direction Service — Estudio Creativo QoriCash Fase 1C.

Servicios para:
- Generar direccion artistica de 14 elementos
- Gestionar continuidad visual entre escenas del storyboard
- Ensamblar el paquete final de publicacion
"""
import json
import logging
import re

log = logging.getLogger(__name__)

# ── Helpers de marca ──────────────────────────────────────────────────────────

def _get_brand_context() -> str:
    try:
        from app.models.content_pipeline import BrandConfig
        brand = BrandConfig.get_current()
        beneficios = '\n'.join(f'  - {b}' for b in brand.benefits_list[:6])
        return (
            f"MARCA: QoriCash\n"
            f"BENEFICIOS VERIFICADOS:\n{beneficios}\n"
            f"TONO: {brand.tone_guide or 'Profesional, cercano, espanol peruano.'}"
        )
    except Exception:
        return "MARCA: QoriCash — Casa de cambio digital peruana registrada en la SBS."


def _parse_json_response(texto: str) -> dict:
    clean = texto.strip()
    if '```' in clean:
        m = re.search(r'```(?:json)?\s*([\s\S]+?)```', clean)
        if m:
            clean = m.group(1).strip()
        else:
            clean = clean.replace('```json', '').replace('```', '').strip()
    return json.loads(clean)


# ── Generacion de direccion artistica (14 elementos) ─────────────────────────

def generar_direccion_artistica(
    concepto: str,
    proyecto=None,
    instruccion: str = '',
) -> dict:
    """
    Genera una direccion artistica completa de 14 elementos usando IA.

    Args:
        concepto:    Texto del concepto creativo o idea a visualizar
        proyecto:    CreativeProject (opcional, inyecta contexto visual existente)
        instruccion: Instruccion adicional del usuario

    Returns:
        {'ok': True, 'resultado': dict, 'tokens_usados': int}
        {'ok': False, 'error': str}
    """
    try:
        from app.services.ai.client import ask_with_usage, SONNET

        brand_ctx  = _get_brand_context()
        visual_ctx = ''
        if proyecto:
            cv = getattr(proyecto, 'contexto_visual', None) or {}
            if cv:
                visual_ctx = (
                    '\nCONTINUIDAD VISUAL DEL PROYECTO (mantener coherencia):\n'
                    + json.dumps(cv, ensure_ascii=False, indent=2) + '\n'
                )

        extra = f'\nINSTRUCCION ADICIONAL: {instruccion}' if instruccion else ''

        prompt = f"""{brand_ctx}
{visual_ctx}
Eres el Director de Arte de QoriCash. Basandote en el siguiente concepto, desarrolla una
direccion artistica completa y profesional para publicaciones en redes sociales.

CONCEPTO A VISUALIZAR:
{concepto}

PRINCIPIOS VISUALES DE QORICASH:
- NO usar imagenes genericas de finanzas: monedas doradas, ejecutivos en traje, graficos de bolsa
- Preferir: personas reales en situaciones cotidianas, Lima urbana autentica,
  momentos de vida real relacionados con decisiones financieras diarias
- Estetica: moderna, humana, cercana, peruana

Genera exactamente este JSON (14 elementos):
{{
  "concepto_visual": "Una frase que captura la esencia visual (max 30 palabras)",
  "narrativa": "Que historia cuenta la imagen/video y por que conecta emocionalmente",
  "estilo": "fotografico editorial | fotografico documental | ilustracion vectorial | cinematografico | collage digital | mixto",
  "fotografia": "Instruccion especifica para el fotografo: perspectiva, profundidad de campo, momento decisivo",
  "paleta": ["color dominante con hex o descripcion", "color secundario", "color acento", "color fondo"],
  "composicion": "Regla de composicion: tercios, simetria, diagonal, marco dentro del marco, etc.",
  "iluminacion": "Tipo y direccion de la luz: golden hour, luz de estudio, contraluz, luz natural difusa, etc.",
  "escenarios": ["Escenario principal con detalle especifico", "Escenario alternativo"],
  "elementos_visuales": ["Elemento clave 1 que debe aparecer", "Elemento clave 2", "Elemento 3"],
  "metaforas": ["Metafora visual 1: que simboliza y como se muestra", "Metafora visual 2"],
  "sensaciones": ["Sensacion o emocion 1 que debe provocar", "Sensacion 2", "Sensacion 3"],
  "formatos": [
    {{"tipo": "instagram_post", "ratio": "1:1", "observacion": "adaptacion para cuadrado"}},
    {{"tipo": "instagram_reel", "ratio": "9:16", "observacion": "adaptacion vertical"}},
    {{"tipo": "linkedin_banner", "ratio": "16:9", "observacion": "adaptacion horizontal"}}
  ],
  "variantes": ["Variante A: descripcion de enfoque alternativo", "Variante B: descripcion"],
  "evitar": ["elemento visual a evitar 1 y por que", "elemento visual a evitar 2", "elemento 3"]
}}
{extra}

Responde SOLO con el JSON. Sin texto adicional."""

        texto, in_tok, out_tok = ask_with_usage(
            prompt=prompt,
            system='',
            model=SONNET,
            max_tokens=2000,
        )

        result = _parse_json_response(texto)
        return {'ok': True, 'resultado': result, 'tokens_usados': in_tok + out_tok}

    except json.JSONDecodeError as e:
        log.error(f'[ArtDir] JSON parse error: {e}')
        return {'ok': False, 'error': f'No se pudo parsear la respuesta IA: {e}'}
    except Exception as e:
        log.error(f'[ArtDir] Error generando direccion artistica: {e}', exc_info=True)
        return {'ok': False, 'error': str(e)}


# ── Continuidad visual ────────────────────────────────────────────────────────

def extraer_continuidad_visual(storyboard_data: dict) -> dict:
    """
    Extrae informacion de continuidad visual desde un storyboard.
    Usado para guardar en proyecto.contexto_visual.

    Args:
        storyboard_data: JSON del nodo storyboard (con clave 'escenas')

    Returns:
        dict de contexto visual listo para guardar
    """
    escenas = storyboard_data.get('escenas', [])
    if not escenas:
        return {}

    paleta       = storyboard_data.get('paleta_general', '')
    referencias  = storyboard_data.get('referencias_esteticas', [])

    colores      = set()
    movimientos  = set()
    iluminaciones = set()

    for e in escenas:
        if isinstance(e.get('colores_dominantes'), list):
            colores.update(str(c) for c in e['colores_dominantes'])
        if e.get('movimiento'):
            movimientos.add(str(e['movimiento']))
        if e.get('iluminacion'):
            iluminaciones.add(str(e['iluminacion']))

    return {
        'paleta_general':          paleta,
        'referencias_esteticas':   referencias,
        'colores_recurrentes':     list(colores)[:6],
        'movimientos_camara':      list(movimientos)[:5],
        'iluminacion_predominante': list(iluminaciones)[:3],
        'total_escenas':           len(escenas),
    }


# ── Paquete final ─────────────────────────────────────────────────────────────

def ensamblar_paquete_final(proyecto) -> dict:
    """
    Ensambla el paquete final de publicacion desde el canvas del proyecto.

    Recorre los nodos del canvas y agrupa los resultados por categoria:
    - textos: texto_publicacion + adaptaciones por red
    - imagenes: direccion_artistica + prompt_imagen
    - video: guion_audiovisual + storyboard + prompt_video
    - revision: resultado de la revision editorial
    - propuestas: propuestas ContentProposal creadas
    - resumen: idea/concepto/investigacion para contexto

    Returns:
        {'ok': True, 'paquete': dict}
        {'ok': False, 'error': str}
    """
    try:
        canvas     = proyecto.canvas_data or {}
        nodos_data = canvas.get('drawflow', {}).get('Home', {}).get('data', {})

        paquete = {
            'proyecto': {
                'id':      proyecto.id,
                'nombre':  proyecto.nombre,
                'pilar':   proyecto.pilar,
                'objetivo': proyecto.objetivo or '',
            },
            'textos':     {},
            'imagenes':   {},
            'video':      {},
            'revision':   None,
            'propuestas': [],
            'resumen':    [],
        }

        for nido, nodo in nodos_data.items():
            tipo      = nodo.get('name', '')
            data      = nodo.get('data', {})
            resultado = data.get('resultado')
            titulo    = data.get('titulo', tipo)

            if not resultado:
                continue

            if tipo == 'texto_publicacion':
                paquete['textos']['principal'] = {'titulo': titulo, 'contenido': resultado}
            elif tipo == 'adapt_instagram':
                paquete['textos']['instagram'] = {'titulo': titulo, 'contenido': resultado}
            elif tipo == 'adapt_facebook':
                paquete['textos']['facebook'] = {'titulo': titulo, 'contenido': resultado}
            elif tipo == 'adapt_linkedin':
                paquete['textos']['linkedin'] = {'titulo': titulo, 'contenido': resultado}
            elif tipo == 'direccion_artistica':
                paquete['imagenes']['direccion_artistica'] = resultado
            elif tipo == 'prompt_imagen':
                paquete['imagenes']['prompt_imagen'] = {'titulo': titulo, 'contenido': resultado}
            elif tipo == 'guion_audiovisual':
                paquete['video']['guion'] = resultado
            elif tipo == 'storyboard':
                paquete['video']['storyboard'] = resultado
            elif tipo == 'prompt_video':
                paquete['video']['prompts'] = resultado
            elif tipo == 'revision':
                paquete['revision'] = resultado
            elif tipo == 'resultado_final':
                if isinstance(resultado, dict) and resultado.get('propuesta_id'):
                    paquete['propuestas'].append(resultado)
            elif tipo in ('idea', 'concepto_creativo', 'investigacion'):
                paquete['resumen'].append({
                    'tipo':     tipo,
                    'titulo':   titulo,
                    'contenido': str(resultado)[:500],
                })

        paquete['recomendaciones'] = _generar_recomendaciones(paquete)

        return {'ok': True, 'paquete': paquete}

    except Exception as e:
        log.error(f'[ArtDir] Error ensamblando paquete proyecto={proyecto.id}: {e}', exc_info=True)
        return {'ok': False, 'error': str(e)}


# ── Formateadores de texto para exportacion ZIP ───────────────────────────────

def formatear_direccion_artistica_txt(da: dict) -> str:
    """Formatea el JSON de direccion artistica como texto legible."""
    lineas = ['DIRECCION ARTISTICA — QoriCash', '=' * 50, '']
    campos = [
        ('CONCEPTO VISUAL',    da.get('concepto_visual', '')),
        ('NARRATIVA',          da.get('narrativa', '')),
        ('ESTILO',             da.get('estilo', '')),
        ('FOTOGRAFIA',         da.get('fotografia', '')),
        ('COMPOSICION',        da.get('composicion', '')),
        ('ILUMINACION',        da.get('iluminacion', '')),
    ]
    for titulo, val in campos:
        if val:
            lineas += [f'{titulo}:', str(val), '']
    if da.get('paleta'):
        lineas += ['PALETA DE COLORES:'] + [f'  - {c}' for c in da['paleta']] + ['']
    if da.get('escenarios'):
        lineas += ['ESCENARIOS:'] + [f'  - {e}' for e in da['escenarios']] + ['']
    if da.get('elementos_visuales'):
        lineas += ['ELEMENTOS VISUALES:'] + [f'  - {e}' for e in da['elementos_visuales']] + ['']
    if da.get('metaforas'):
        lineas += ['METAFORAS VISUALES:'] + [f'  - {m}' for m in da['metaforas']] + ['']
    if da.get('sensaciones'):
        lineas += ['SENSACIONES:'] + [f'  - {s}' for s in da['sensaciones']] + ['']
    if da.get('variantes'):
        lineas += ['VARIANTES:'] + [f'  - {v}' for v in da['variantes']] + ['']
    if da.get('evitar'):
        lineas += ['ELEMENTOS A EVITAR:'] + [f'  x {e}' for e in da['evitar']] + ['']
    if da.get('formatos'):
        lineas += ['FORMATOS RECOMENDADOS:']
        for f in da['formatos']:
            lineas.append(f"  {f.get('tipo','')}: {f.get('ratio','')} — {f.get('observacion','')}")
        lineas.append('')
    return '\n'.join(lineas)


def formatear_storyboard_txt(sb: dict) -> str:
    """Formatea el JSON de storyboard como guia de produccion legible."""
    lineas = ['STORYBOARD — QoriCash', '=' * 50, '']
    if sb.get('paleta_general'):
        lineas += [f'Paleta general: {sb["paleta_general"]}', '']
    if sb.get('referencias_esteticas'):
        lineas += ['Referencias esteticas:'] + [f'  - {r}' for r in sb['referencias_esteticas']] + ['']

    for e in sb.get('escenas', []):
        lineas.append(f"{'─'*40}")
        lineas.append(f"ESCENA {e.get('numero','')} — {e.get('duracion','')}")
        lineas.append(f"{'─'*40}")
        if e.get('descripcion_visual'):
            lineas += ['Descripcion visual:', f"  {e['descripcion_visual']}", '']
        if e.get('angulo_camara'):
            lineas.append(f"Angulo: {e['angulo_camara']}")
        if e.get('movimiento'):
            lineas.append(f"Movimiento: {e['movimiento']}")
        if e.get('iluminacion'):
            lineas.append(f"Iluminacion: {e['iluminacion']}")
        if e.get('colores_dominantes'):
            lineas.append(f"Colores: {', '.join(e['colores_dominantes'])}")
        if e.get('texto_en_pantalla'):
            lineas.append(f"Texto en pantalla: \"{e['texto_en_pantalla']}\"")
        if e.get('continuidad'):
            lineas.append(f"Continuidad: {e['continuidad']}")
        if e.get('prompt_en'):
            lineas += ['', f"PROMPT (EN): {e['prompt_en']}"]
        lineas.append('')
    return '\n'.join(lineas)


def formatear_prompts_video_txt(pv: dict) -> str:
    """Formatea los prompts de video para Google Flow."""
    lineas = ['PROMPTS DE VIDEO PARA GOOGLE FLOW — QoriCash', '=' * 50, '']
    if pv.get('concepto_general'):
        lineas += [f'Concepto: {pv["concepto_general"]}', '']

    for e in pv.get('escenas', []):
        lineas.append(f"{'─'*40}")
        lineas.append(f"ESCENA {e.get('numero','')}  |  {e.get('aspect_ratio','')}  |  {e.get('duracion_estimada','')}")
        if e.get('prompt_es'):
            lineas += ['Descripcion (ES):', f"  {e['prompt_es']}", '']
        if e.get('prompt_en'):
            lineas += ['Prompt (EN):', f"  {e['prompt_en']}", '']
        if e.get('elementos_evitar'):
            lineas.append(f"Evitar: {', '.join(e['elementos_evitar'])}")
        lineas.append('')

    if pv.get('prompt_imagen_referencia_en'):
        lineas += ['', 'IMAGEN DE REFERENCIA (EN):',
                   f"  {pv['prompt_imagen_referencia_en']}", '']
    if pv.get('notas_produccion'):
        lineas += ['NOTAS DE PRODUCCION:', f"  {pv['notas_produccion']}", '']
    return '\n'.join(lineas)


def formatear_revision_txt(rev: dict) -> str:
    """Formatea el JSON de revision editorial como texto."""
    aprobado = 'APROBADO' if rev.get('aprobado') else 'CON OBSERVACIONES'
    lineas = [f'REVISION EDITORIAL — {aprobado}', '=' * 50, '']
    if rev.get('resumen'):
        lineas += [f'Resumen: {rev["resumen"]}', '']
    if rev.get('criterios'):
        lineas.append('CRITERIOS:')
        for c in rev['criterios']:
            simbolo = 'SI' if c.get('resultado') == 'SI' else 'NO'
            lineas.append(f"  [{simbolo}] {c.get('nombre','')}: {c.get('observacion','')}")
        lineas.append('')
    if rev.get('sugerencias'):
        lineas += ['SUGERENCIAS:'] + [f'  • {s}' for s in rev['sugerencias']] + ['']
    if rev.get('bloqueo') and rev['bloqueo'] not in (None, 'null', ''):
        lineas += [f'BLOQUEO: {rev["bloqueo"]}', '']
    return '\n'.join(lineas)


def _generar_recomendaciones(paquete: dict) -> list:
    """Genera recomendaciones de publicacion basadas en el contenido disponible."""
    recs   = []
    textos = paquete.get('textos', {})
    imgs   = paquete.get('imagenes', {})
    video  = paquete.get('video', {})
    rev    = paquete.get('revision')

    if textos.get('instagram'):
        recs.append('Texto para Instagram listo — adjuntar imagen antes de publicar')
    if textos.get('linkedin'):
        recs.append('Post de LinkedIn preparado — horario ideal: martes-jueves 8-10am o 5-7pm')
    if textos.get('facebook'):
        recs.append('Post de Facebook listo — agregar imagen o video aumenta el alcance organico')
    if imgs.get('prompt_imagen'):
        recs.append('Prompt de imagen disponible — generar en Adobe Firefly, DALL-E o Midjourney')
    if video.get('prompts'):
        recs.append('Prompts de video listos — compatible con Google Flow, Runway, Kling')
    if isinstance(rev, dict):
        if rev.get('aprobado'):
            recs.append('Revision editorial: APROBADO — el contenido puede pasar a publicacion manual')
        else:
            recs.append('Revision editorial: CON OBSERVACIONES — revisar sugerencias antes de publicar')

    if not recs:
        recs.append('Completa los nodos del canvas para generar el paquete de publicacion')

    return recs
