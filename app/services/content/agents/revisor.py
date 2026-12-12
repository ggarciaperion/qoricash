"""
Agente 6: Revisor y coordinador editorial.

Comprueba:
- Fuentes: ¿los hechos citados están respaldados?
- Cifras: ¿son verificables o se inventaron?
- Afirmaciones comerciales: ¿están en BrandConfig.verified_benefits?
- Repetición de temas: ¿ya se publicó algo similar recientemente?
- Coherencia visual: ¿hay imagen generada y concuerda con el texto?

Devuelve observaciones o presenta la pieza para aprobación final.
"""
import json
import logging

log = logging.getLogger(__name__)

SYSTEM = """Eres el Revisor editorial de Qoricash, una casa de cambio digital peruana.

PREGUNTA CENTRAL que debes responder para cada pieza:
«¿Se entiende el beneficio financiero o la noticia sin tener que leer toda la publicación?»
Si la respuesta es no, la pieza necesita corrección aunque el texto sea correcto.

Tu función es verificar que las piezas de contenido sean:
1. Verídicas: hechos respaldados en fuentes, sin cifras inventadas.
2. Regulatorias: no afirman nada sobre la SBS u organismos reguladores
   más allá de lo verificado (p.ej. estar registrado en el padrón SBS).
3. Comercialmente responsables: solo beneficios verificados, sin promesas vacías.
4. Sin repetición: temas frescos, no duplicados de contenido reciente.
5. Coherentes: texto e imagen alineados.

REVISIÓN VISUAL DEL PROMPT (para piezas con flow_prompt):
Primero pregunta: ¿la escena transmite una ACCIÓN FINANCIERA CONCRETA de Qoricash
(cotizar, cambiar por WhatsApp, pagar proveedores, preparar viaje)?
Una foto atractiva de persona, negocio o aeropuerto SIN contexto financiero claro
no es suficiente — pide corrección aunque la composición sea técnicamente correcta.

Verifica además que el prompt:
a) Describe protagonista, posición/proporción y acción concretos.
b) Incluye titular exacto en español, tipografía, posición y color.
c) Incluye instrucción de logo y márgenes de seguridad.
d) Indica «Generar base sin texto; añadir en Canva» si el texto puede deformarse.
e) No inventa interfaces, tasas, saldos ni importes.
f) Usa #196BFE como acento en un detalle, no como tinte de toda la imagen.
g) Se diferencia de las otras piezas del día en escenario y composición.
h) No incluye elementos prohibidos: dashboards, monedas flotantes, neón,
   hologramas, fondos tecnológicos, texto en inglés.

IMPORTANTE: Revisar el prompt no equivale a verificar la imagen generada.
Si no hay imagen cargada, la revisión visual queda como MANUAL — no marques
la pieza como aprobada automáticamente solo porque el prompt existe.

Responde de forma directa: qué apruebas, qué necesita corrección y por qué.
"""


RETRY_LIMIT = 2   # máximo de correcciones automáticas antes de escalar al usuario


def run(stage, pipeline):
    """
    Ejecuta el Revisor.
    En modo 'diario_v2': revisa 5 piezas (5 pilares), dos rondas de corrección.
    En modo 'diario': revisa 6 piezas (3 noticias + 3 comercial).
    En modo estándar: revisa propuestas del batch y presenta al usuario.
    """
    if pipeline.type == 'diario_v2':
        return _run_diario_v2(stage, pipeline)
    if pipeline.type == 'diario':
        return _run_diario(stage, pipeline)
    from app.models.content_pipeline import PipelineStage, ContentSource, BrandConfig
    from app.models.content_proposal import ContentProposal
    from app.services.ai.client import ask_json, SONNET

    # Recopilar contexto: fuentes, análisis/creativo, editor, propuestas
    sources = ContentSource.query.filter_by(pipeline_id=pipeline.id).all()
    brand   = BrandConfig.get_current()

    # Obtener propuestas generadas en este pipeline (por batch vinculado al pipeline)
    productor_stage = PipelineStage.query.filter_by(
        pipeline_id=pipeline.id,
        agent_role='productor',
    ).first()

    proposals = []
    if productor_stage and productor_stage.output_dict.get('batch_id'):
        batch_id = productor_stage.output_dict['batch_id']
        proposals = ContentProposal.query.filter_by(batch_id=batch_id).all()

    if not proposals:
        return {
            'ok':       False,
            'approved': False,
            'reason':   'No hay propuestas del Productor para revisar.',
            'observations': [],
        }

    # Construir contexto para Claude
    sources_summary = '\n'.join(
        f'- [{s.source_type}] {s.title} ({s.published_at or "s/f"}) '
        f'— {"URL: " + s.url if s.url else "sin URL"}'
        for s in sources[:8]
    ) or 'Sin fuentes registradas.'

    proposals_summary = []
    for p in proposals[:4]:
        proposals_summary.append(
            f'Red: {p.network.upper()}\n'
            f'Tema: {p.topic}\n'
            f'Texto (inicio): {(p.text_body or "")[:300]}...\n'
            f'CTA: {p.cta}\n'
            f'Imagen: {"sí" if p.image_path else "no"}\n'
            f'Fuentes en pieza: {len(p.sources_list)}'
        )

    prompt = f"""Revisa las siguientes piezas de contenido de Qoricash.

FUENTES DE INFORMACIÓN UTILIZADAS:
{sources_summary}

BENEFICIOS VERIFICADOS DE MARCA:
{json.dumps(brand.benefits_list[:6], ensure_ascii=False)}

AFIRMACIONES PROHIBIDAS:
{json.dumps(brand.claims_list[:5], ensure_ascii=False)}

PIEZAS A REVISAR:
{'---'.join(proposals_summary)}

Para cada pieza devuelve un objeto JSON:
{{
  "revisiones": [
    {{
      "red": "linkedin|instagram|facebook|reel",
      "aprobada": true|false,
      "observaciones": ["obs 1", "obs 2"],
      "correcciones_requeridas": ["corrección específica si no está aprobada"],
      "alerta_regulatoria": "si hay alguna afirmación indebida sobre regulación o null"
    }}
  ],
  "aprobacion_global": true|false,
  "siguiente_paso": "qué debe hacer el usuario o el pipeline",
  "nota_revision": "resumen de la revisión"
}}
Solo JSON."""

    try:
        result = ask_json(prompt, system=SYSTEM, model=SONNET, max_tokens=2500)
        if not isinstance(result, dict):
            raise ValueError(f'Respuesta inesperada: {type(result)}')

        aprobacion = result.get('aprobacion_global', False)
        result['ok'] = True
        result['proposal_ids'] = [p.id for p in proposals]

        # Si aprobado globalmente, marcar propuestas como aprobadas
        if aprobacion:
            from app.extensions import db
            from app.utils.formatters import now_peru
            for p in proposals:
                p.status = 'aprobado'
                p.updated_at = now_peru()
            db.session.commit()
            result['proposals_approved'] = len(proposals)

        return result

    except Exception as e:
        log.error(f'[Revisor] Claude error: {e}', exc_info=True)
        return {
            'ok':       False,
            'approved': False,
            'reason':   f'Error del agente revisor: {str(e)}',
            'observations': [],
        }


# ── Modo diario ───────────────────────────────────────────────────────────────

def _run_diario(stage, pipeline):
    """
    Revisor en modo diario.
    Revisa las 6 piezas (3 noticias + 3 comercial) del pipeline diario.
    - Piezas sin correcciones → resource_status = 'pendiente_aprobacion'
    - Piezas con correcciones leves (retry_count < RETRY_LIMIT) → guarda correcciones, marca 'pendiente_aprobacion'
    - Piezas con correcciones críticas → resource_status = 'recurso_pendiente' (requiere atención)
    """
    from app.models.content_pipeline import ContentSource, BrandConfig
    from app.models.content_proposal import ContentProposal
    from app.services.ai.client import ask_json, SONNET
    from app.extensions import db
    from app.utils.formatters import now_peru

    brand   = BrandConfig.get_current()
    sources = ContentSource.query.filter_by(pipeline_id=pipeline.id).all()

    # Obtener propuestas del pipeline diario (por pipeline_id)
    proposals = ContentProposal.query.filter_by(pipeline_id=pipeline.id).all()

    if not proposals:
        return {
            'ok':    False,
            'reason': 'No hay propuestas del Director Visual para revisar.',
            'revisiones': [],
        }

    sources_summary = '\n'.join(
        f'- [{s.source_type}] {s.title} ({s.published_at or "s/f"})'
        + (f' — {s.url}' if s.url else '')
        for s in sources[:8]
    ) or 'Sin fuentes registradas.'

    proposals_ctx = []
    for p in proposals:
        tipo = '📰 Noticia' if p.delivery_type == 'noticia' else '💼 Comercial'
        proposals_ctx.append(
            f'[ID:{p.id}] {tipo} | {p.noticia_category or p.audience or ""}\n'
            f'Tema: {p.topic}\n'
            f'Texto (inicio): {(p.text_body or "")[:250]}...\n'
            f'CTA: {p.cta}\n'
            f'Prompt visual: {"sí (" + (p.flow_prompt or "")[:80] + "...)" if p.flow_prompt else "no"}'
        )

    prompt = f"""Revisa estas piezas de contenido de Qoricash para su entrega diaria.

FUENTES UTILIZADAS:
{sources_summary}

BENEFICIOS VERIFICADOS:
{json.dumps(brand.benefits_list[:6], ensure_ascii=False)}

AFIRMACIONES PROHIBIDAS:
{json.dumps(brand.claims_list[:5], ensure_ascii=False)}

PIEZAS:
{'---'.join(proposals_ctx)}

Para cada pieza evalúa:
TEXTO:
1. ¿Es preciso, sin cifras inventadas ni afirmaciones regulatorias indebidas?
2. ¿Cumple aproximadamente 80-140 palabras?
3. ¿Las piezas comerciales usan solo beneficios verificados?
4. ¿El CTA es claro y apropiado?

PROMPT VISUAL (si existe):
5. PREGUNTA CLAVE: ¿se entiende el beneficio financiero o la noticia en 3 segundos?
   Una foto atractiva sin acción financiera concreta NO aprueba esta pregunta.
6. ¿Describe protagonista, posición/proporción y acción concretos?
7. ¿Incluye titular exacto en español, tipografía, posición y color?
8. ¿Incluye instrucción de logo, márgenes de seguridad e instrucción Canva si aplica?
9. ¿Evita elementos prohibidos: dashboards, monedas flotantes, neón, texto en inglés?
10. ¿Esta pieza se diferencia de las otras en escenario y composición?
11. Si no hay imagen cargada, la revisión visual es MANUAL — no aprobar automáticamente.

REGLA DE APROBACIÓN — aplicar antes de escribir el JSON:
- Si el criterio 1 (precisión/cifras) falla → aprobada DEBE ser false y alerta_critica DEBE describir el problema.
- Si el criterio 3 (beneficios verificados) falla en pieza comercial → aprobada DEBE ser false.
- Si el criterio 5 (acción financiera visible) falla en prompt visual → aprobada DEBE ser false.
- alerta_critica NUNCA puede ser null cuando aprobada es false por cifras incorrectas o afirmaciones indebidas.
- Si todos los criterios críticos (1, 3, 5) pasan, aprobada puede ser true aunque haya sugerencias de mejora.

Devuelve un JSON:
{{
  "revisiones": [
    {{
      "proposal_id": <id>,
      "aprobada": false,
      "correcciones": ["corrección específica si no aprobada"],
      "alerta_critica": null,
      "nota": "observación general"
    }}
  ],
  "resumen": "estado general de la entrega en 1-2 oraciones"
}}
Nota: el valor de "aprobada" en el ejemplo es solo un marcador de posición; determínalo aplicando la regla anterior.
Solo JSON."""

    # Guardar IDs antes de cerrar la sesión: proposals se re-consultarán tras la llamada IA.
    _proposal_ids = [p.id for p in proposals]
    db.session.close()

    try:
        result = ask_json(prompt, system=SYSTEM, model=SONNET, max_tokens=3000)
        if not isinstance(result, dict):
            raise ValueError(f'Respuesta inesperada: {type(result)}')

        # Re-consultar proposals con sesión fresca (la anterior fue liberada antes del AI call).
        proposals = ContentProposal.query.filter(
            ContentProposal.id.in_(_proposal_ids)
        ).all()

        revisiones = result.get('revisiones', [])
        rev_map = {r['proposal_id']: r for r in revisiones if 'proposal_id' in r}

        aprobadas = 0
        con_correcciones = 0

        for p in proposals:
            rev = rev_map.get(p.id, {})
            # Default False: sin confirmación explícita del revisor, la pieza no se aprueba.
            # Si el JSON del modelo omite el campo 'aprobada', es más seguro pedir corrección
            # que publicar contenido sin verificación.
            aprobada        = rev.get('aprobada', False)
            correcciones    = rev.get('correcciones', [])
            alerta_critica  = rev.get('alerta_critica')
            nota            = rev.get('nota', '')

            # Validación en código: si el modelo declaró alerta_critica pero también
            # marcó aprobada=True, la alerta tiene prioridad — forzar rechazo.
            if alerta_critica and aprobada:
                aprobada = False

            p.revisor_notas = nota
            if correcciones:
                p.correcciones = json.dumps(correcciones, ensure_ascii=False)
                con_correcciones += 1

            if alerta_critica:
                # Alerta crítica: requiere atención manual
                p.resource_status = 'recurso_pendiente'
            else:
                # Listo para aprobación del usuario
                p.resource_status = 'pendiente_aprobacion'
                if aprobada:
                    aprobadas += 1

        db.session.commit()

        return {
            'ok':             True,
            'revisiones':     revisiones,
            'resumen':        result.get('resumen', ''),
            'total':          len(proposals),
            'aprobadas':      aprobadas,
            'con_correcciones': con_correcciones,
            'proposal_ids':   [p.id for p in proposals],
            'mode':           'diario',
        }

    except Exception as e:
        log.error(f'[Revisor-diario] Claude error: {e}', exc_info=True)
        return {
            'ok':    False,
            'reason': f'Error del Revisor diario: {str(e)}',
            'revisiones': [],
        }


# ── Modo diario_v2 ────────────────────────────────────────────────────────────

def _run_diario_v2(stage, pipeline):
    """
    Revisor en modo diario_v2 — dos comprobaciones por pieza:
    1. Factual: cifras, fuentes, afirmaciones comerciales.
    2. Editorial+visual: gancho, cumplimiento, identidad de marca.

    Ronda 1: revisa todas las piezas y emite correcciones.
    Ronda 2: si una pieza tuvo correcciones críticas en ronda 1 y retry_count < RETRY_LIMIT,
             aplica las correcciones al texto directamente (sin relanzar el pipeline).
    Piezas sin correcciones críticas → resource_status='pendiente_aprobacion'.
    Piezas bloqueadas tras ronda 2    → resource_status='recurso_pendiente' + revisor_notas.
    """
    from app.models.content_pipeline import ContentSource, BrandConfig
    from app.models.content_proposal import ContentProposal
    from app.services.ai.client import ask_json, ask_with_usage, SONNET
    from app.extensions import db
    from app.utils.formatters import now_peru

    brand     = BrandConfig.get_current()
    sources   = ContentSource.query.filter_by(pipeline_id=pipeline.id).all()
    proposals = ContentProposal.query.filter_by(pipeline_id=pipeline.id).all()

    if not proposals:
        return {'ok': False, 'reason': 'No hay propuestas del Productor para revisar.', 'revisiones': []}

    sources_ctx = '\n'.join(
        f'- [{s.source_type}] {s.title} ({s.published_at or "s/f"})'
        + (f' — {s.url}' if s.url else '')
        for s in sources[:8]
    ) or 'Sin fuentes registradas.'

    piezas_ctx = []
    for p in proposals:
        piezas_ctx.append(
            f'[ID:{p.id}] Pilar={p.pilar} | Canal={p.network} | Formato={p.image_format or "post"}\n'
            f'Tema: {p.topic}\n'
            f'Texto (inicio): {(p.text_body or "")[:300]}...\n'
            f'CTA: {p.cta}\n'
            f'Imagen generada: {"sí (" + (p.image_path or "") + ")" if p.image_path else "no"}\n'
            f'Prompt visual (inicio): {(p.flow_prompt or "")[:120]}...'
        )

    prompt = f"""Revisa estas {len(proposals)} piezas de Qoricash para su bandeja diaria.

FUENTES:
{sources_ctx}

BENEFICIOS VERIFICADOS:
{json.dumps(brand.benefits_list[:6], ensure_ascii=False)}

AFIRMACIONES PROHIBIDAS:
{json.dumps(brand.claims_list[:5], ensure_ascii=False)}

PIEZAS:
{'---'.join(piezas_ctx)}

COMPROBACIÓN FACTUAL (por pieza):
1. ¿El texto contiene cifras inventadas o no respaldadas por las fuentes listadas?
2. ¿Las piezas comerciales usan solo beneficios verificados?
3. ¿El texto distingue la tasa BCRP de la tasa comercial Qoricash?

COMPROBACIÓN EDITORIAL+VISUAL (por pieza):
4. ¿El gancho promete algo que el texto cumple?
5. ¿La pieza aporta algo específico hoy (no es genérica)?
6. ¿El CTA es coherente con el objetivo?
7. ¿La imagen existe? Si sí: ¿el prompt visual describe una acción financiera concreta?
8. ¿Hay coherencia entre imagen y texto?

REGLA DE APROBACIÓN:
- aprobada=false si falla criterio 1, 2, o 7 (acción financiera no clara en prompt).
- alerta_critica NUNCA puede ser null cuando aprobada es false por cifras incorrectas.
- Si aprobada=true pero hay mejoras menores, ponlas en correcciones (no bloquean).

Devuelve JSON:
{{
  "revisiones": [
    {{
      "proposal_id": <id>,
      "aprobada": true,
      "correcciones": [],
      "alerta_critica": null,
      "nota": "observación general"
    }}
  ],
  "resumen": "estado general en 1-2 oraciones"
}}
Solo JSON."""

    _proposal_ids = [p.id for p in proposals]
    db.session.close()

    try:
        result = ask_json(prompt, system=SYSTEM, model=SONNET, max_tokens=3000)
        if not isinstance(result, dict):
            raise ValueError(f'Respuesta inesperada: {type(result)}')

        # Re-cargar propuestas con sesión fresca
        proposals = ContentProposal.query.filter(ContentProposal.id.in_(_proposal_ids)).all()
        revisiones = result.get('revisiones', [])
        rev_map = {r['proposal_id']: r for r in revisiones if 'proposal_id' in r}

        # ── Ronda 1: aplicar revisiones ───────────────────────────────────────
        bloqueadas = []
        aprobadas  = 0

        for p in proposals:
            rev = rev_map.get(p.id, {})
            aprobada       = rev.get('aprobada', False)
            correcciones   = rev.get('correcciones', [])
            alerta_critica = rev.get('alerta_critica')
            nota           = rev.get('nota', '')

            # Alerta tiene prioridad sobre aprobada=True
            if alerta_critica and aprobada:
                aprobada = False

            p.revisor_notas = nota
            if correcciones:
                p.correcciones = json.dumps(correcciones, ensure_ascii=False)

            if alerta_critica and (p.retry_count or 0) < RETRY_LIMIT:
                bloqueadas.append((p, correcciones, alerta_critica))
            elif aprobada:
                p.resource_status = 'pendiente_aprobacion'
                aprobadas += 1
            else:
                p.resource_status = 'pendiente_aprobacion'  # mejoras menores, no bloquean

        db.session.commit()

        # ── Ronda 2: corrección automática para piezas con alerta crítica ─────
        corregidas = 0
        from app.services.ai.client import ask_with_usage
        for p, correcciones, alerta in bloqueadas:
            try:
                correcciones_str = '\n'.join(f'- {c}' for c in correcciones)
                texto_corregido, _, _ = ask_with_usage(
                    f'Texto original:\n{p.text_body}\n\n'
                    f'Correcciones requeridas:\n{correcciones_str}\n\n'
                    f'Reescribe el texto aplicando las correcciones. '
                    f'Mantén el mismo formato, tono y longitud aproximada. '
                    f'Solo devuelve el texto corregido, sin explicaciones.',
                    system=SYSTEM,
                    model=SONNET,
                    max_tokens=1000,
                )
                if texto_corregido and len(texto_corregido.strip()) > 50:
                    p.text_body    = texto_corregido.strip()
                    p.retry_count  = (p.retry_count or 0) + 1
                    p.revisor_notas = f'[Ronda 2 auto-corregida] {nota}'
                    p.resource_status = 'pendiente_aprobacion'
                    corregidas += 1
                else:
                    p.resource_status = 'recurso_pendiente'
            except Exception as ce:
                log.warning(f'[Revisor-v2] corrección ronda 2 pieza {p.id}: {ce}')
                p.resource_status = 'recurso_pendiente'

        db.session.commit()

        return {
            'ok':              True,
            'revisiones':      revisiones,
            'resumen':         result.get('resumen', ''),
            'total':           len(proposals),
            'aprobadas':       aprobadas,
            'corregidas_r2':   corregidas,
            'bloqueadas':      len(bloqueadas) - corregidas,
            'proposal_ids':    _proposal_ids,
            'mode':            'diario_v2',
        }

    except Exception as e:
        log.error(f'[Revisor-v2] error: {e}', exc_info=True)
        return {'ok': False, 'reason': f'Error del Revisor v2: {str(e)}', 'revisiones': []}
