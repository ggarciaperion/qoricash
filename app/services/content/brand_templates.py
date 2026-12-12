"""
Plantillas de imagen para el módulo de contenido de QoriCash.

Identidad visual:
  - Blue:     #1A6BFE  (azul de marca — barra lateral 12 px + franja pie 44 px)
  - Primary:  #00DEA8  (teal — tags, separadores, CTA)
  - Dark:     #0D1B2A  (navy — fondo)
  - White:    #FFFFFF
  - Accent:   #00C997

Tres plantillas:
  - linkedin_card   1200×628  (horizontal, fondo navy)
  - instagram_post  1080×1080 (cuadrado, gradiente)
  - story_reel      1080×1920 (vertical, fondo navy)

Todas producidas localmente con Pillow, sin suscripción adicional.
"""

import os
import io
import textwrap
import logging
from pathlib import Path

log = logging.getLogger(__name__)

# ── Paleta oficial ────────────────────────────────────────────────────────────
C_BLUE   = (26,  107, 254)   # #1A6BFE — azul de marca (barra izq + pie)
C_TEAL   = (0,   222, 168)   # #00DEA8 — teal (tags, separadores, CTA)
C_NAVY   = (13,  27,  42)    # #0D1B2A
C_NAVY2  = (26,  47,  63)    # #1A2F3F
C_WHITE  = (255, 255, 255)
C_LGRAY  = (200, 210, 220)
C_TEAL_A = (0,   201, 151)   # #00C997

# Pie de marca (franja azul inferior)
_BRAND_STRIP_H = 44          # altura px de la franja de pie en todas las plantillas

# ── Fuentes disponibles (orden de preferencia) ───────────────────────────────
_FONT_CANDIDATES = [
    '/System/Library/Fonts/HelveticaNeue.ttc',
    '/System/Library/Fonts/Helvetica.ttc',
    '/System/Library/Fonts/ArialHB.ttc',
    '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
]

def _load_font(size: int, bold: bool = False):
    from PIL import ImageFont
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                if path.endswith('.ttc'):
                    idx = 1 if bold else 0
                    return ImageFont.truetype(path, size, index=idx)
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _load_logo(size_px: int = 80):
    """Carga el logo real de QoriCash redimensionado."""
    from PIL import Image
    candidates = [
        'app/static/images/logo-principal.png',
        'app/static/images/logo.png',
        'app/static/images/Logofinal.png',
    ]
    # Buscar desde la raíz del proyecto
    root = Path(__file__).parents[3]
    for rel in candidates:
        p = root / rel
        if p.exists():
            try:
                img = Image.open(p).convert('RGBA')
                ratio = size_px / max(img.width, img.height)
                new_w = int(img.width * ratio)
                new_h = int(img.height * ratio)
                return img.resize((new_w, new_h), Image.LANCZOS)
            except Exception as e:
                log.warning(f'Logo no cargado desde {p}: {e}')
    return None


def _draw_brand_strip(draw, W: int, H: int, font_size: int = 20):
    """Franja de pie en azul #1A6BFE con dominio qoricash.pe en blanco."""
    draw.rectangle([0, H - _BRAND_STRIP_H, W, H], fill=C_BLUE)
    font = _load_font(font_size)
    text = 'qoricash.pe'
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    tx = (W - tw) // 2
    ty = H - _BRAND_STRIP_H + (_BRAND_STRIP_H - (bbox[3] - bbox[1])) // 2
    draw.text((tx, ty), text, font=font, fill=C_WHITE)


def render_carousel_slide(titulo: str, cuerpo: str, numero: int, total: int,
                          tag: str = '', is_cover: bool = False,
                          is_cta: bool = False, cta: str = '') -> bytes:
    """
    Genera una lámina cuadrada (1080×1080) para carrusel de Instagram/LinkedIn.
    is_cover=True → portada con diseño especial.
    is_cta=True   → lámina de cierre con CTA.
    """
    from PIL import Image, ImageDraw

    W = H = 1080
    img  = Image.new('RGB', (W, H), C_NAVY)
    draw = ImageDraw.Draw(img)

    if is_cover:
        # Portada: acento teal prominente en la parte superior
        draw.rectangle([0, 0, W, 340], fill=C_NAVY2)
        draw.rectangle([0, 338, W, 346], fill=C_TEAL)
        draw.rectangle([0, 0, 12, H], fill=C_BLUE)   # rail de marca azul

        # Tag
        if tag:
            tag_font = _load_font(22)
            bbox = draw.textbbox((0, 0), tag.upper(), font=tag_font)
            tw = bbox[2] - bbox[0]
            _draw_rounded_rect(draw, [30, 52, 30 + tw + 28, 52 + 36], C_TEAL, radius=8)
            draw.text((44, 56), tag.upper(), font=tag_font, fill=C_NAVY)

        title_font = _load_font(60, bold=True)
        title_lines = _wrap_text(titulo, title_font, W - 140, draw)
        title_y = 390
        for i, line in enumerate(title_lines[:3]):
            draw.text((36, title_y + i * 76), line, font=title_font, fill=C_WHITE)

        # Indicador de carrusel
        ind_font = _load_font(24)
        draw.text((36, H - _BRAND_STRIP_H - 60), f'Desliza para ver  ›', font=ind_font, fill=C_TEAL)

    elif is_cta:
        # Cierre: fondo teal, CTA grande
        draw.rectangle([0, 0, W, H], fill=C_TEAL)
        draw.rectangle([0, 0, 12, H], fill=C_BLUE)   # rail de marca azul

        cta_font = _load_font(54, bold=True)
        cta_text = cta or 'Escríbenos por WhatsApp'
        cta_lines = _wrap_text(cta_text, cta_font, W - 120, draw)
        cta_y = H // 2 - len(cta_lines) * 40
        for i, line in enumerate(cta_lines[:3]):
            draw.text((54, cta_y + i * 72), line, font=cta_font, fill=C_NAVY)

        web_font = _load_font(30)
        draw.text((54, cta_y + len(cta_lines[:3]) * 72 + 24),
                  'qoricash.pe', font=web_font, fill=C_NAVY2)

    else:
        # Lámina de contenido
        draw.rectangle([0, 0, W, 10], fill=C_TEAL)   # franja teal superior

        # Rail lateral azul + número de lámina
        draw.rectangle([0, 0, 12, H], fill=C_BLUE)
        num_font = _load_font(22)
        draw.text((30, 32), f'{numero}/{total}', font=num_font, fill=(100, 180, 160))

        # Título de lámina
        tit_font = _load_font(42, bold=True)
        tit_lines = _wrap_text(titulo, tit_font, W - 120, draw)
        tit_y = 90
        for i, line in enumerate(tit_lines[:2]):
            draw.text((30, tit_y + i * 54), line, font=tit_font, fill=C_TEAL)

        # Separador
        sep_y = tit_y + len(tit_lines[:2]) * 54 + 20
        draw.rectangle([30, sep_y, W - 30, sep_y + 2], fill=(40, 80, 70))

        # Cuerpo
        body_font = _load_font(32)
        body_y = sep_y + 30
        for line in (cuerpo or '').split('\n'):
            wrapped = _wrap_text(line.strip(), body_font, W - 80, draw)
            for wl in wrapped[:3]:
                if body_y > H - _BRAND_STRIP_H - 60:
                    break
                draw.text((30, body_y), wl, font=body_font, fill=C_LGRAY)
                body_y += 46

    # Franja de pie azul (antes del logo)
    _draw_brand_strip(draw, W, H)

    # Logo en todas las láminas (encima de la franja)
    logo = _load_logo(32)
    if logo:
        lx = W - logo.width - 20
        ly = H - _BRAND_STRIP_H + (_BRAND_STRIP_H - logo.height) // 2
        img.paste(logo, (lx, ly), logo)

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()


def render_carousel_zip(proposal_id: int, topic: str, slides: list,
                        cta: str = '', tag: str = '') -> tuple:
    """
    Genera todas las láminas de un carrusel y devuelve (zip_bytes, [slide_paths]).
    slides: list of {titulo: str, cuerpo: str}
    """
    import zipfile

    total_content = len(slides)
    total_slides  = 1 + total_content + 1   # portada + contenido + cierre
    slide_images  = []

    # Portada
    slide_images.append(('portada.png', render_carousel_slide(
        titulo=topic, cuerpo='', numero=0, total=total_content,
        tag=tag, is_cover=True,
    )))

    # Láminas de contenido
    for i, slide in enumerate(slides[:5], 1):
        slide_images.append((f'lamina_{i:02d}.png', render_carousel_slide(
            titulo=slide.get('titulo', f'Punto {i}'),
            cuerpo=slide.get('cuerpo', ''),
            numero=i, total=total_content,
        )))

    # Cierre CTA
    slide_images.append((f'cierre.png', render_carousel_slide(
        titulo='', cuerpo='', numero=0, total=0,
        is_cta=True, cta=cta,
    )))

    # Empaquetar ZIP
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for fname, img_bytes in slide_images:
            zf.writestr(fname, img_bytes)
    zip_bytes = buf.getvalue()

    return zip_bytes, [fname for fname, _ in slide_images]


def _draw_rounded_rect(draw, xy, fill, radius=16):
    """Dibuja un rectángulo con bordes redondeados."""
    from PIL import ImageDraw
    x0, y0, x1, y1 = xy
    draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=fill)


def _wrap_text(text: str, font, max_width: int, draw) -> list[str]:
    """Envuelve texto respetando el ancho máximo en píxeles."""
    words = text.split()
    lines, current = [], ''
    for word in words:
        test = (current + ' ' + word).strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] > max_width and current:
            lines.append(current)
            current = word
        else:
            current = test
    if current:
        lines.append(current)
    return lines


# ── Plantilla 1: LinkedIn Card (1200×628) ─────────────────────────────────────

def render_linkedin_card(topic: str, body_lines: list[str],
                         cta: str = '', tag: str = '') -> bytes:
    """
    Genera imagen horizontal para LinkedIn.
    topic:      título grande
    body_lines: 2-3 líneas de texto
    cta:        llamada a la acción
    tag:        etiqueta de categoría (p.ej. "Tipo de Cambio")
    Retorna: bytes PNG
    """
    from PIL import Image, ImageDraw

    W, H = 1200, 628
    img  = Image.new('RGB', (W, H), C_NAVY)
    draw = ImageDraw.Draw(img)

    # ── Rail de marca azul (izquierda) ──────────────────────────────────────
    draw.rectangle([0, 0, 12, H], fill=C_BLUE)

    # ── Gradiente sutil en el fondo derecho ─────────────────────────────────
    for i in range(400):
        alpha = int(30 * (1 - i / 400))
        x = W - 400 + i
        draw.line([(x, 0), (x, H)], fill=(0, 222, 168, alpha))

    # ── Tag de categoría ────────────────────────────────────────────────────
    tag_font = _load_font(20)
    if tag:
        tag_text = tag.upper()
        bbox = draw.textbbox((0, 0), tag_text, font=tag_font)
        tw = bbox[2] - bbox[0]
        pad = 12
        _draw_rounded_rect(draw, [56, 48, 56 + tw + pad*2, 48 + 32], C_TEAL, radius=6)
        draw.text((56 + pad, 52), tag_text, font=tag_font, fill=C_NAVY)

    # ── Título ───────────────────────────────────────────────────────────────
    title_font = _load_font(52, bold=True)
    title_y    = 110 if tag else 80
    title_lines = _wrap_text(topic, title_font, W - 200, draw)
    for i, line in enumerate(title_lines[:3]):
        draw.text((56, title_y + i * 66), line, font=title_font, fill=C_WHITE)

    # ── Línea divisoria ──────────────────────────────────────────────────────
    divider_y = title_y + len(title_lines[:3]) * 66 + 20
    draw.rectangle([56, divider_y, 200, divider_y + 3], fill=C_TEAL)

    # ── Cuerpo ───────────────────────────────────────────────────────────────
    body_font = _load_font(28)
    body_y    = divider_y + 28
    for line in body_lines[:4]:
        wrapped = _wrap_text(line, body_font, W - 200, draw)
        for wl in wrapped[:2]:
            draw.text((56, body_y), wl, font=body_font, fill=C_LGRAY)
            body_y += 40

    # ── CTA ──────────────────────────────────────────────────────────────────
    if cta:
        cta_font = _load_font(26)
        cta_y    = H - 100
        draw.text((56, cta_y), f'→ {cta}', font=cta_font, fill=C_TEAL)

    # ── Logo (encima de la franja de pie) ───────────────────────────────────
    logo = _load_logo(44)
    if logo:
        lx = W - logo.width - 24
        ly = H - _BRAND_STRIP_H + (_BRAND_STRIP_H - logo.height) // 2
        img.paste(logo, (lx, ly), logo)

    # ── Franja de pie azul con dominio ──────────────────────────────────────
    _draw_brand_strip(draw, W, H)

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()


# ── Plantilla 2: Instagram/Facebook Post (1080×1080) ─────────────────────────

def render_instagram_post(topic: str, body_lines: list[str],
                          cta: str = '', tag: str = '') -> bytes:
    """Genera imagen cuadrada para Instagram/Facebook."""
    from PIL import Image, ImageDraw

    W = H = 1080
    img  = Image.new('RGB', (W, H), C_NAVY)
    draw = ImageDraw.Draw(img)

    # ── Bloque de color teal en la parte superior ─────────────────────────
    draw.rectangle([0, 0, W, 320], fill=C_NAVY2)
    draw.rectangle([0, 318, W, 322], fill=C_TEAL)

    # ── Rail de marca azul (izquierda) + acento teal (derecha) ──────────
    draw.rectangle([0, 0, 12, H], fill=C_BLUE)
    draw.rectangle([W-6, 0, W, H], fill=C_TEAL_A)

    # ── Tag ───────────────────────────────────────────────────────────────
    tag_font = _load_font(22)
    if tag:
        bbox = draw.textbbox((0, 0), tag.upper(), font=tag_font)
        tw = bbox[2] - bbox[0]
        _draw_rounded_rect(draw, [48, 52, 48 + tw + 28, 52 + 36], C_TEAL, radius=8)
        draw.text((62, 56), tag.upper(), font=tag_font, fill=C_NAVY)

    # ── Título ────────────────────────────────────────────────────────────
    title_font = _load_font(54, bold=True)
    title_y    = 118
    title_lines = _wrap_text(topic, title_font, W - 120, draw)
    for i, line in enumerate(title_lines[:3]):
        draw.text((54, title_y + i * 68), line, font=title_font, fill=C_WHITE)

    # ── Cuerpo ────────────────────────────────────────────────────────────
    body_font = _load_font(30)
    body_y    = 360
    for line in body_lines[:5]:
        wrapped = _wrap_text(line, body_font, W - 120, draw)
        for wl in wrapped[:2]:
            draw.text((54, body_y), wl, font=body_font, fill=C_LGRAY)
            body_y += 44

    # ── CTA ───────────────────────────────────────────────────────────────
    if cta:
        cta_font = _load_font(28)
        cta_bbox = draw.textbbox((0, 0), cta, font=cta_font)
        cw = cta_bbox[2] - cta_bbox[0]
        pad = 20
        cta_x = (W - cw - pad*2) // 2
        btn_top = H - _BRAND_STRIP_H - 80
        _draw_rounded_rect(draw, [cta_x, btn_top, cta_x + cw + pad*2, btn_top + 56],
                           C_TEAL, radius=12)
        draw.text((cta_x + pad, btn_top + 10), cta, font=cta_font, fill=C_NAVY)

    # ── Logo (encima de la franja de pie) ───────────────────────────────────
    logo = _load_logo(44)
    if logo:
        lx = W - logo.width - 24
        ly = H - _BRAND_STRIP_H + (_BRAND_STRIP_H - logo.height) // 2
        img.paste(logo, (lx, ly), logo)

    # ── Franja de pie azul con dominio ──────────────────────────────────────
    _draw_brand_strip(draw, W, H)

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()


# ── Plantilla 3: Story / Reel cover (1080×1920) ──────────────────────────────

def render_story_cover(topic: str, subtitle: str = '',
                       tag: str = 'REEL') -> bytes:
    """Genera portada vertical para Story o Reel."""
    from PIL import Image, ImageDraw

    W, H = 1080, 1920
    img  = Image.new('RGB', (W, H), C_NAVY)
    draw = ImageDraw.Draw(img)

    # Banda teal inferior
    draw.rectangle([0, H - 320, W, H], fill=C_NAVY2)
    draw.rectangle([0, H - 322, W, H - 318], fill=C_TEAL)

    # Rail de marca azul (izquierda)
    draw.rectangle([0, 0, 12, H], fill=C_BLUE)

    # Tag
    tag_font = _load_font(30)
    bbox = draw.textbbox((0, 0), tag.upper(), font=tag_font)
    tw = bbox[2]
    _draw_rounded_rect(draw, [60, 80, 60 + tw + 36, 80 + 48], C_TEAL, radius=10)
    draw.text((78, 88), tag.upper(), font=tag_font, fill=C_NAVY)

    # Título
    title_font = _load_font(76, bold=True)
    title_lines = _wrap_text(topic, title_font, W - 140, draw)
    title_y = (H // 2) - len(title_lines) * 45
    for i, line in enumerate(title_lines[:4]):
        draw.text((60, title_y + i * 96), line, font=title_font, fill=C_WHITE)

    # Subtítulo
    if subtitle:
        sub_font = _load_font(36)
        sub_y = title_y + len(title_lines[:4]) * 96 + 30
        sub_lines = _wrap_text(subtitle, sub_font, W - 140, draw)
        for line in sub_lines[:3]:
            draw.text((60, sub_y), line, font=sub_font, fill=C_LGRAY)
            sub_y += 50

    # Logo (centrado sobre la franja de pie)
    logo = _load_logo(60)
    if logo:
        lx = (W - logo.width) // 2
        ly = H - _BRAND_STRIP_H + (_BRAND_STRIP_H - logo.height) // 2
        img.paste(logo, (lx, ly), logo)

    # Franja de pie azul con dominio (font mayor por el formato vertical)
    _draw_brand_strip(draw, W, H, font_size=26)

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()
