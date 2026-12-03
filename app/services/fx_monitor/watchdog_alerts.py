"""
FX Monitor Watchdog — Alertas automáticas por email y WhatsApp.

Detecta y notifica a ggarcia@qoricash.pe / +51 926 011 920 cuando:

  1. Un competidor no tiene datos frescos hace > 24 h (scrape caído toda la sesión)
  2. Un competidor lleva > 1 h fallando durante horario de mercado (9-13:30 Lima)
  3. > 50 % de los competidores activos están en error simultáneamente
  4. 0 competidores con datos frescos durante horario de mercado (monitor caído)

Deduplicación integrada: cada alerta tiene un cooldown para evitar spam.
Los envíos usan los canales ya configurados en wa_bot.py (plantilla Meta +
flask_mail). No depende de ventana de 24 h de WhatsApp.
"""
import time
import logging
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

_LIMA = timezone(timedelta(hours=-5))

# ── Cooldowns por tipo de alerta ──────────────────────────────────────────────
_COOLDOWN_SECS = {
    "stale_24h":        12 * 3600,   # re-alerta del mismo competidor cada 12 h
    "market_error":      2 * 3600,   # re-alerta de error en mercado cada 2 h
    "mass_failure":      2 * 3600,   # re-alerta de fallo masivo cada 2 h
    "monitor_down":      1 * 3600,   # re-alerta de monitor caído cada 1 h
}

# Dedup: clave → tiempo monotónico del último envío
_last_alert: dict = {}


def _in_market() -> bool:
    from datetime import time as _t
    now = datetime.now(_LIMA)
    return _t(9, 0) <= now.time() < _t(13, 30)


def _should_alert(key: str) -> bool:
    cooldown_type = key.split(":")[0]
    cooldown = _COOLDOWN_SECS.get(cooldown_type, 3600)
    return (time.monotonic() - _last_alert.get(key, 0)) >= cooldown


def _mark_alerted(key: str):
    _last_alert[key] = time.monotonic()


def _send_alert(asunto: str, cuerpo: str):
    """Envía alerta por WhatsApp y email usando los canales del bot."""
    try:
        from app.services.wa_bot import _notificar_admins_wa, _notificar_admins_email
        # WA usa la plantilla aprobada qoricash_alerta_operador (1 variable)
        _notificar_admins_wa(cuerpo)
        _notificar_admins_email(asunto, cuerpo)
        logger.warning(f"[FX-WATCHDOG] Alerta enviada: {asunto}")
    except Exception as e:
        logger.error(f"[FX-WATCHDOG] Error enviando alerta '{asunto}': {e}")


def _normalize_tz(dt):
    """Garantiza que un datetime tenga tzinfo Lima."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_LIMA)
    return dt


def check_and_alert():
    """
    Evalúa el estado del FX Monitor y envía alertas si detecta problemas.
    Debe llamarse dentro de un app_context activo.
    """
    from app.extensions import db
    from app.models.competitor_rate import Competitor, CompetitorRateCurrent

    now = datetime.now(_LIMA)
    threshold_24h = now - timedelta(hours=24)
    threshold_48h = now - timedelta(hours=48)   # para competidores con fuente CED de baja frecuencia
    threshold_1h  = now - timedelta(hours=1)

    try:
        rows = (
            db.session.query(CompetitorRateCurrent, Competitor)
            .join(Competitor, CompetitorRateCurrent.competitor_id == Competitor.id)
            .filter(Competitor.is_active == True)
            .all()
        )
    except Exception as e:
        logger.error(f"[FX-WATCHDOG] Error consultando DB: {e}")
        return

    if not rows:
        return

    total         = len(rows)
    errors_count  = 0
    fresh_count   = 0  # actualizados en las últimas 2 h
    in_market_now = _in_market()

    for current, comp in rows:
        ts_valid = _normalize_tz(current.last_valid_at or current.updated_at)
        ts_att   = _normalize_tz(current.last_attempt_at)

        # ── Dato fresco (< 2 h) ──────────────────────────────────────────
        if ts_valid and (now - ts_valid).total_seconds() <= 7200:
            fresh_count += 1

        # ── Check 1: stale > 24 h (o 48 h para fuentes CED de baja frecuencia) ──
        # Umbral ampliado a 48 h para competidores cuya única fuente accesible
        # es CED y CED los actualiza ~1×/48h (ej. cambiomundial, westernunion).
        is_ced_source = current.data_source in ('ced_direct', 'ced_batch')
        stale_threshold = threshold_48h if is_ced_source else threshold_24h
        stale_secs = (now - ts_valid).total_seconds() if ts_valid else None
        stale_limit_secs = 48 * 3600 if is_ced_source else 86400
        if stale_secs is None or stale_secs > stale_limit_secs:
            alert_key = f"stale_24h:{comp.slug}"   # misma clave independiente del umbral
            if _should_alert(alert_key):
                _mark_alerted(alert_key)
                h = int(stale_secs / 3600) if stale_secs else "?"
                _send_alert(
                    f"[FX Monitor] {comp.name} sin datos hace {h}h",
                    f"QoriCash FX Monitor - ALERTA\n\n"
                    f"{comp.name} no se ha actualizado en {h} horas.\n"
                    f"El scraper puede estar fallando o el sitio cambio.\n\n"
                    f"Revisar: https://app.qoricash.pe/monitor/trading\n"
                    f"Debug:   https://app.qoricash.pe/monitor/api/debug"
                )

        # ── Check 2: error sostenido en horario de mercado ───────────────
        # Condicion: en mercado, scrape_ok=False, se intento recientemente
        # (< 5 min) pero lleva > 1 h sin exito.
        if not current.scrape_ok:
            errors_count += 1
            if in_market_now and ts_att and ts_valid:
                attempt_age = (now - ts_att).total_seconds()
                time_without_valid = (now - ts_valid).total_seconds()
                if attempt_age < 300 and time_without_valid > 3600:
                    alert_key = f"market_error:{comp.slug}"
                    if _should_alert(alert_key):
                        _mark_alerted(alert_key)
                        h = round(time_without_valid / 3600, 1)
                        last_err = (current.last_error or "sin detalle")[:200]
                        _send_alert(
                            f"[FX Monitor] {comp.name} en error {h}h (mercado abierto)",
                            f"QoriCash FX Monitor - ALERTA\n\n"
                            f"{comp.name} lleva {h} horas fallando durante el mercado.\n"
                            f"Error: {last_err}\n\n"
                            f"Revisar: https://app.qoricash.pe/monitor/trading\n"
                            f"Debug:   https://app.qoricash.pe/monitor/api/debug"
                        )

    # ── Check 3: fallo masivo (>= 50 % de competidores con error) ────────
    error_pct = errors_count / total if total > 0 else 0
    if error_pct >= 0.5:
        alert_key = "mass_failure:global"
        if _should_alert(alert_key):
            _mark_alerted(alert_key)
            _send_alert(
                f"[FX Monitor] Fallo masivo — {errors_count}/{total} scrapers caidos",
                f"QoriCash FX Monitor - FALLO MASIVO\n\n"
                f"{errors_count} de {total} competidores estan fallando ({int(error_pct*100)}%).\n"
                f"Posible problema de red, proxy o reinicio del servidor.\n\n"
                f"Revisar: https://app.qoricash.pe/monitor/trading\n"
                f"Debug:   https://app.qoricash.pe/monitor/api/debug"
            )

    # ── Check 4: monitor completamente caido (solo en mercado) ───────────
    # Si no hay ningun competidor fresco durante horario de mercado, el loop
    # de scraping puede haber muerto o el servidor tiene problemas de red.
    if in_market_now and fresh_count == 0:
        alert_key = "monitor_down:global"
        if _should_alert(alert_key):
            _mark_alerted(alert_key)
            _send_alert(
                "[FX Monitor] CRITICO — monitor sin datos frescos en mercado abierto",
                f"QoriCash FX Monitor - CRITICO\n\n"
                f"No hay ningun competidor con datos frescos durante el mercado.\n"
                f"El loop de scraping puede estar caido o sin conectividad.\n\n"
                f"Revisar URGENTE: https://app.qoricash.pe/monitor/trading\n"
                f"Debug:          https://app.qoricash.pe/monitor/api/debug"
            )

    logger.info(
        f"[FX-WATCHDOG] Revision completada — total={total} errores={errors_count} "
        f"frescos={fresh_count} en_mercado={in_market_now}"
    )
