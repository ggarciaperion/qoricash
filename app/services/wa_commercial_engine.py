"""
wa_commercial_engine.py — Motor de selección comercial WA Fase 2.

Cambios respecto a Fase 1:
  - fecha_email ya NO es gate obligatorio. Un prospecto con teléfono válido y
    consentimiento autorizado es elegible aunque nunca haya recibido email.
  - Se incorpora WaConsent como fuente autoritativa de autorización.
  - Grupos semanales A-E asignados equitativamente (round-robin).
  - Rotación equitativa: nunca contactados primero → antigüedad de último contacto → id.
  - Exclusión same-day email: fecha_email = hoy Lima → no contactar por WA hoy.
  - _cargar_clientes() es FAIL-CLOSED: cualquier error aborta elegibles.
  - api_auto_elegibles en wa_prospectos.py sigue siendo el punto de entrada del Worker;
    este módulo provee las funciones auxiliares que ese endpoint usa.

Restricción de producción:
  El caller debe verificar WA_MARKETING_ENABLED=false ANTES de llamar a elegibles_fase2().
  Este módulo no lee variables de entorno — esa responsabilidad es del endpoint.
"""
from __future__ import annotations
import logging
from datetime import datetime, timedelta
from typing import Optional

from app.extensions import db
from app.models.wa_prospecto_base import WaProspectoBase
from app.models.wa_bot_session import WaBotSession
from app.models.wa_group import WaGroupAssignment, WaScheduleLock, GRUPO_POR_DIA, GRUPOS
from app.models.wa_commercial_config import WaCommercialConfig
from app.services.wa_peru_holidays import es_dia_laborable
from app.services.meta_wa_config import normalize_phone_9d
from app.utils.formatters import now_peru

log = logging.getLogger(__name__)


# ── Días laborables y grupos ──────────────────────────────────────────────────

def grupo_del_dia(fecha: datetime) -> Optional[str]:
    """Retorna el grupo (A-E) correspondiente al día. None si no es laborable."""
    if not es_dia_laborable(fecha.date()):
        return None
    return GRUPO_POR_DIA.get(fecha.weekday())


def asignar_grupo(numero: str) -> str:
    """
    Asigna o recupera el grupo semanal del número.
    Round-robin equitativo basado en conteo actual por grupo.
    Idempotente: si ya tiene grupo asignado, lo retorna.
    """
    existente = WaGroupAssignment.query.filter_by(numero=numero).first()
    if existente:
        return existente.grupo

    # Conteo actual por grupo para distribución equitativa
    conteos = {}
    for g in GRUPOS:
        conteos[g] = WaGroupAssignment.query.filter_by(grupo=g).count()

    grupo_min = min(conteos, key=lambda g: conteos[g])
    asignacion = WaGroupAssignment(numero=numero, grupo=grupo_min)
    db.session.add(asignacion)
    db.session.flush()
    log.debug('[engine] Número asignado a grupo %s', grupo_min)
    return grupo_min


def get_schedule_lock(fecha) -> Optional[WaScheduleLock]:
    """Busca el lock del día. None si no existe."""
    if isinstance(fecha, datetime):
        fecha = fecha.date()
    return WaScheduleLock.query.filter_by(fecha=fecha).first()


def acquire_schedule_lock(fecha, worker_id: str = None) -> Optional[WaScheduleLock]:
    """
    Adquiere el lock del día de forma atómica usando SELECT FOR UPDATE.

    Garantías:
    - Dos Workers simultáneos no pueden adquirir el lock al mismo tiempo.
    - Si el día ya está completado → retorna None (no reprocesar).
    - Si el lock está en_progreso y el heartbeat es reciente → retorna None
      (otro Worker activo lo posee).
    - Si el lock está en_progreso y el heartbeat es stale (>LOCK_STALE_MIN) →
      se toma la propiedad (Worker previo murió o colgó).

    Requiere que db.session.commit() se llame inmediatamente para publicar el lock.
    """
    if isinstance(fecha, datetime):
        fecha = fecha.date()
    ahora = now_peru()

    # SELECT FOR UPDATE: atómico en PostgreSQL
    lock = (WaScheduleLock.query
            .filter_by(fecha=fecha)
            .with_for_update()
            .first())

    if lock:
        if lock.estado == 'completado':
            log.info('[engine] Lock %s ya COMPLETADO — no reprocesar', fecha)
            return None
        # Verificar si hay un Worker activo (heartbeat reciente)
        if lock.heartbeat_en and lock.worker_id and lock.worker_id != worker_id:
            stale_threshold = ahora - timedelta(minutes=WaScheduleLock.LOCK_STALE_MIN)
            if lock.heartbeat_en > stale_threshold:
                log.warning(
                    '[engine] Lock %s en_progreso con Worker activo %s (heartbeat: %s) — no tomar',
                    fecha, lock.worker_id[:20], lock.heartbeat_en,
                )
                return None
            log.warning(
                '[engine] Lock %s stale (heartbeat hace >%d min) — tomando propiedad '
                'de Worker anterior %s',
                fecha, WaScheduleLock.LOCK_STALE_MIN, lock.worker_id[:20],
            )
        # Tomar propiedad del lock
        lock.estado       = 'en_progreso'
        lock.iniciado_en  = ahora
        lock.worker_id    = worker_id
        lock.heartbeat_en = ahora
        db.session.flush()
        return lock

    lock = WaScheduleLock(
        fecha=fecha, estado='en_progreso',
        iniciado_en=ahora, worker_id=worker_id, heartbeat_en=ahora,
    )
    db.session.add(lock)
    db.session.flush()
    return lock


def heartbeat_schedule_lock(fecha, worker_id: str = None) -> bool:
    """
    Actualiza el heartbeat del lock para indicar que el Worker sigue activo.
    Debe llamarse cada ~5 minutos durante el envío.

    worker_id: si se proporciona, se verifica que coincida con lock.worker_id.
    Retorna False si el lock ya no existe, fue tomado por otro Worker, o el
    worker_id no coincide con el propietario actual (protección OBJ 3).
    """
    if isinstance(fecha, datetime):
        fecha = fecha.date()
    lock = (WaScheduleLock.query
            .filter_by(fecha=fecha, estado='en_progreso')
            .with_for_update()
            .first())
    if not lock:
        return False
    # OBJ 3: si el lock tiene propietario, se exige worker_id coincidente.
    # Un worker_id vacío o incorrecto es rechazado — no se omite la verificación.
    if lock.worker_id:
        if not worker_id or worker_id != lock.worker_id:
            log.warning(
                '[schedule-lock] Heartbeat rechazado: worker "%s" no es propietario (actual: %s)',
                (worker_id or '')[:36], lock.worker_id[:36],
            )
            return False
    lock.heartbeat_en = now_peru()
    db.session.flush()
    return True


def release_schedule_lock(lock: WaScheduleLock, enviados: int, excluidos: int,
                           presupuesto_consumido=0, worker_id: str = None) -> bool:
    """
    Marca el lock como completado.

    OBJ 3: si el lock tiene propietario, se exige worker_id coincidente.
    Un worker_id vacío o incorrecto es rechazado.
    Retorna False si el worker_id no coincide.
    """
    if lock.worker_id:
        if not worker_id or worker_id != lock.worker_id:
            log.warning(
                '[schedule-lock] Release rechazado: worker "%s" no es propietario (actual: %s)',
                (worker_id or '')[:36], lock.worker_id[:36],
            )
            return False
    lock.estado               = 'completado'
    lock.completado_en        = now_peru()
    lock.enviados             = enviados
    lock.excluidos            = excluidos
    lock.presupuesto_consumido= presupuesto_consumido
    db.session.flush()
    return True


# ── Elegibilidad Fase 2 (sin gate de fecha_email) ────────────────────────────

def elegibles_fase2(grupo: str, limite: int, dias_recency: int = 7) -> list[dict]:
    """
    Selecciona prospectos elegibles para el grupo del día.

    Criterios de exclusión (todos evaluados):
      1. wa_validado = 'sin_wa'           — confirmado sin WhatsApp
      2. opt_out_wa = True                — baja canal WA
      3. no_contactar = True              — baja global
      4. fecha_wa reciente (recency)      — contactado dentro del periodo mínimo
      5. Baja en WaBotSession             — opt_out registrado por chatbot
      6. Grupo asignado != grupo del día  — no corresponde a hoy
      7. En descanso (contactos sin resp) — WaGroupAssignment.en_descanso_hasta
      8. Es cliente registrado            — exclusión por Client.phone/dni (FAIL-CLOSED)
      9. Consentimiento ausente/revocado  — WaConsent.estado != 'autorizado'
     10. Contacto email mismo día         — fecha_email = hoy Lima → exclusión

    Rotación equitativa:
      Prioridad 1: nunca contactados (ultimo_contacto IS NULL)
      Prioridad 2: mayor antigüedad de último contacto (ASC)
      Prioridad 3: id estable como desempate

    NOTA: fecha_email IS NOT NULL ya NO es criterio obligatorio (Fase 2).
    Un prospecto sin email previo pero con consentimiento WA es elegible.
    """
    ahora = now_peru()
    cutoff = ahora - timedelta(days=dias_recency)
    hoy_midnight = ahora.replace(hour=0, minute=0, second=0, microsecond=0)

    # ── Auto-asignar grupos a números con consent sin asignación ──────────────
    _auto_asignar_sin_grupo()

    # ── Cargar listas de exclusión (fail-closed: cualquier excepción aborta) ──
    bot_optout = _cargar_bot_optout()
    nums_clientes, rucs_clientes = _cargar_clientes()   # raises si falla
    nums_consent = _cargar_consents_autorizados()
    nums_en_grupo = _cargar_grupo(grupo)
    from app.services.wa_seguimiento import bloqueados
    nums_en_descanso = bloqueados()
    nums_email_hoy, rucs_email_hoy = _cargar_email_hoy(hoy_midnight)

    # ── Consulta base con rotación equitativa ─────────────────────────────────
    # LEFT JOIN con WaGroupAssignment para ordenar por último contacto
    rows_q = (db.session.query(WaProspectoBase)
              .outerjoin(WaGroupAssignment,
                         WaGroupAssignment.numero == WaProspectoBase.numero)
              .filter(WaProspectoBase.wa_validado != 'sin_wa')
              .filter(WaProspectoBase.opt_out_wa  != True)
              .filter(WaProspectoBase.no_contactar != True)
              .filter(db.or_(
                  WaProspectoBase.fecha_wa.is_(None),
                  WaProspectoBase.fecha_wa < cutoff,
              ))
              .order_by(
                  # 1. Nunca contactados primero (ultimo_contacto NULL → True DESC)
                  WaGroupAssignment.ultimo_contacto.is_(None).desc(),
                  # 2. Más antiguo primero
                  WaGroupAssignment.ultimo_contacto.asc().nullsfirst(),
                  # 3. id estable como desempate
                  WaProspectoBase.id.asc(),
              )
              .yield_per(200))

    resultado = []
    for p in rows_q:
        if len(resultado) >= limite:
            break
        num9 = p.numero
        if num9 in bot_optout:
            continue
        if num9 in nums_clientes:
            continue
        if p.ruc and p.ruc in rucs_clientes:
            continue
        if num9 not in nums_en_grupo:
            continue
        if num9 in nums_en_descanso:
            continue
        if num9 not in nums_consent:
            continue
        if num9 in nums_email_hoy:
            continue
        if p.ruc and p.ruc.strip() in rucs_email_hoy:
            continue
        resultado.append({
            'numero':  num9,
            'empresa': p.empresa or '',
            'nombre':  p.nombre  or '',
            'ruc':     p.ruc     or '',
            'rubro':   p.rubro   or '',
            'grupo':   grupo,
            'consent': 'autorizado',
        })

    return resultado


# ── Helpers privados ──────────────────────────────────────────────────────────

def _auto_asignar_sin_grupo():
    """
    Asigna grupo a números con consent autorizado que aún no tienen WaGroupAssignment.
    Idempotente — solo actúa sobre los que faltan.
    """
    from app.models.wa_consent import WaConsent
    autorizados_sin_grupo = (
        db.session.query(WaConsent.numero)
        .filter_by(finalidad='marketing_wa', estado='autorizado')
        .outerjoin(WaGroupAssignment, WaGroupAssignment.numero == WaConsent.numero)
        .filter(WaGroupAssignment.id.is_(None))
        .all()
    )
    if not autorizados_sin_grupo:
        return
    conteos = {g: WaGroupAssignment.query.filter_by(grupo=g).count() for g in GRUPOS}
    for (numero,) in autorizados_sin_grupo:
        grupo_min = min(conteos, key=lambda g: conteos[g])
        db.session.add(WaGroupAssignment(numero=numero, grupo=grupo_min))
        conteos[grupo_min] += 1
    db.session.flush()
    log.info('[engine] Auto-asignados %d números a grupos', len(autorizados_sin_grupo))


def _cargar_bot_optout() -> set:
    nums = set()
    for (n,) in db.session.query(WaBotSession.numero).filter(
        WaBotSession.opt_out_wa == True
    ).all():
        d = normalize_phone_9d(str(n))
        if d:
            nums.add(d)
    return nums


def _cargar_clientes():
    """
    FAIL-CLOSED: si hay cualquier error al leer clientes, lanza excepción.
    La excepción se propaga a elegibles_fase2() que retorna [] de forma segura
    al capturarla en el endpoint de Flask.
    """
    nums = set()
    rucs = set()
    import re
    from app.models.client import Client
    for phone, dni in db.session.query(Client.phone, Client.dni).filter(
        db.or_(Client.phone.isnot(None), Client.dni.isnot(None))
    ).all():
        if phone:
            for tok in re.split(r'[;,]+', str(phone)):
                n9 = normalize_phone_9d(tok.strip())
                if n9:
                    nums.add(n9)
        if dni:
            ruc_c = re.sub(r'\D', '', str(dni))
            if len(ruc_c) in (8, 11):
                rucs.add(ruc_c)
    return nums, rucs


def _cargar_consents_autorizados() -> set:
    """Retorna set de números con consent marketing_wa = 'autorizado'."""
    from app.models.wa_consent import WaConsent
    autorizados = set()
    for (n,) in db.session.query(WaConsent.numero).filter_by(
        finalidad='marketing_wa', estado='autorizado'
    ).all():
        autorizados.add(n)
    return autorizados


def _cargar_grupo(grupo: str) -> set:
    """Números asignados al grupo dado (activos)."""
    nums = set()
    for (n,) in db.session.query(WaGroupAssignment.numero).filter_by(
        grupo=grupo, activo=True
    ).all():
        nums.add(n)
    return nums


def _cargar_en_descanso(ahora: datetime) -> set:
    """Números actualmente en periodo de descanso."""
    nums = set()
    for (n,) in db.session.query(WaGroupAssignment.numero).filter(
        WaGroupAssignment.en_descanso_hasta > ahora
    ).all():
        nums.add(n)
    return nums


def _cargar_email_hoy(hoy_midnight: datetime) -> tuple[set, set]:
    """
    Números y RUCs que ya recibieron email HOY (zona Lima).
    Coordina ambas campañas (email y WA) para evitar contactar la misma empresa
    el mismo día desde ambos canales.

    Retorna (nums_con_email_hoy: set, rucs_con_email_hoy: set).

    Nota: si una empresa tiene múltiples teléfonos/prospectos y uno de ellos
    recibió email hoy, todos los números del mismo RUC quedan excluidos de WA.
    """
    nums = set()
    rucs = set()
    for num9, ruc in db.session.query(
        WaProspectoBase.numero, WaProspectoBase.ruc
    ).filter(
        WaProspectoBase.fecha_email >= hoy_midnight
    ).all():
        if num9:
            nums.add(num9)
        if ruc and ruc.strip():
            rucs.add(ruc.strip())
    return nums, rucs


# ── Actualización post-envío ──────────────────────────────────────────────────

def registrar_contacto(numero: str, respondio: bool = False):
    """
    Actualiza WaGroupAssignment tras un envío.
    - Si respondió: resetea contador de sin-respuesta.
    - Si no respondió: incrementa contador. Al alcanzar max → descanso.
    - Actualiza ultimo_contacto y proximo_contacto_no_antes.

    NOTA: el resultado de respuesta puede llegar con demora (webhook).
    Esta función se llama con respondio=False inmediatamente tras el envío;
    si llega una respuesta posterior, se llama de nuevo con respondio=True
    para resetear el contador.
    """
    ga = WaGroupAssignment.query.filter_by(numero=numero).first()
    if not ga:
        # Fase 1: crear asignación de ciclo con grupo='F' para tracking comercial
        ga = WaGroupAssignment(numero=numero, grupo='F', activo=True,
                               contactos_sin_respuesta=0)
        db.session.add(ga)
        log.info('[engine] registrar_contacto: asignación Fase 1 creada para %s***',
                 numero[-4:] if len(numero) >= 4 else numero)
    ahora = now_peru()
    ga.ultimo_contacto = ahora
    frecuencia = WaCommercialConfig.get('frecuencia_min_dias') or 7
    ga.proximo_contacto_no_antes = ahora + timedelta(days=int(frecuencia))

    if respondio:
        ga.contactos_sin_respuesta = 0
    else:
        ga.contactos_sin_respuesta = (ga.contactos_sin_respuesta or 0) + 1
        max_sin_resp = WaCommercialConfig.get('max_contactos_sin_respuesta') or 3
        if ga.contactos_sin_respuesta >= min(3, int(max_sin_resp)):
            descanso = WaCommercialConfig.get('descanso_dias') or 90
            ga.en_descanso_hasta       = ahora + timedelta(days=int(descanso))
            ga.contactos_sin_respuesta = 0
            log.info('[engine] Número entra en descanso %d días', int(descanso))
    db.session.flush()
