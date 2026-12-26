"""
wa_budget_service.py — Control presupuestario del motor comercial WA.

Flujo atómico por envío:
  1. reservar(numero) → uuid     — bloquea S/ antes del envío
  2. confirmar(uuid)             — acredita costo_confirmado tras Meta OK
  3. liberar(uuid)               — revierte reserva si Meta falló / resultado incierto

Alertas automáticas al pasar umbrales: 50%, 75%, 90%, 100%.
Al alcanzar 100%, marketing bloqueado hasta que el admin amplíe presupuesto
o inicie un nuevo periodo.

Tarifa de referencia: US$ 0.0703 / mensaje en Peru (Meta marketing).
NO usar este valor para el TC comercial de Qoricash — es solo para planificación.
Configurar en WaCommercialConfig clave='tarifa_referencia_usd'.
"""
from __future__ import annotations
import logging
import uuid as _uuid
from decimal import Decimal
from typing import Optional, Tuple

from app.extensions import db
from app.models.wa_budget import WaBudgetPeriod, WaBudgetReservation
from app.models.wa_commercial_config import WaCommercialConfig
from app.utils.formatters import now_peru

log = logging.getLogger(__name__)

ALERTAS = [(50, 'alerta_50_enviada'), (75, 'alerta_75_enviada'),
           (90, 'alerta_90_enviada'), (100, 'alerta_100_enviada')]


def costo_por_mensaje_soles() -> Decimal:
    """
    Calcula costo estimado por mensaje en S/ usando tarifa y T/C de config.
    OBJ 7 — fuente única de verdad: tarifa_referencia_usd × tipo_cambio_presupuesto.
    La clave 'costo_por_mensaje' en DB se sincroniza automáticamente para que
    el Worker pueda leer el valor calculado sin reproducir la fórmula.
    """
    tarifa = Decimal(str(WaCommercialConfig.get('tarifa_referencia_usd') or '0.0703'))
    tc     = Decimal(str(WaCommercialConfig.get('tipo_cambio_presupuesto') or '3.75'))
    return (tarifa * tc).quantize(Decimal('0.0001'))


def sync_costo_por_mensaje() -> Decimal:
    """
    OBJ 7 — Sincroniza la clave 'costo_por_mensaje' en WaCommercialConfig con el
    valor derivado (tarifa × TC). Idempotente — solo escribe si el valor cambió.
    Llamar en ensure_defaults() o cuando se actualice tarifa/TC.
    """
    costo = costo_por_mensaje_soles()
    costo_str = str(costo)
    actual = WaCommercialConfig.get('costo_por_mensaje')
    if actual is None or str(Decimal(str(actual)).quantize(Decimal('0.0001'))) != costo_str:
        WaCommercialConfig.set('costo_por_mensaje', costo_str, usuario='sistema:sync_costo')
    return costo


def get_or_create_period(anio: int, mes: int) -> WaBudgetPeriod:
    """Obtiene o crea el periodo mensual. Idempotente."""
    p = WaBudgetPeriod.query.filter_by(anio=anio, mes=mes).first()
    if p:
        return p
    presupuesto = Decimal(str(WaCommercialConfig.get('presupuesto_mensual_soles') or '300.00'))
    tarifa      = Decimal(str(WaCommercialConfig.get('tarifa_referencia_usd') or '0.0703'))
    tc          = Decimal(str(WaCommercialConfig.get('tipo_cambio_presupuesto') or '3.75'))
    p = WaBudgetPeriod(
        anio=anio, mes=mes,
        presupuesto_soles=presupuesto,
        tarifa_usd=tarifa,
        tipo_cambio=tc,
    )
    db.session.add(p)
    db.session.flush()
    log.info('[budget] Periodo %d-%02d creado — S/%.2f', anio, mes, presupuesto)
    return p


def presupuesto_disponible(anio: int, mes: int) -> Decimal:
    """S/ disponibles. Retorna 0 si no hay periodo."""
    p = WaBudgetPeriod.query.filter_by(anio=anio, mes=mes).first()
    return p.presupuesto_disponible if p else Decimal('0')


def reservar(numero: str, anio: int, mes: int,
             campana_ref: str = None) -> Tuple[bool, Optional[str]]:
    """
    Reserva el costo de un mensaje ANTES de enviarlo.
    Retorna (True, uuid) si hay presupuesto disponible.
    Retorna (False, None) si presupuesto agotado o error.
    Thread-safe mediante SELECT FOR UPDATE en PostgreSQL.
    """
    try:
        # Lock el periodo para evitar condiciones de carrera
        p = (WaBudgetPeriod.query
             .filter_by(anio=anio, mes=mes)
             .with_for_update()
             .first())
        if not p:
            p = get_or_create_period(anio, mes)
            # re-lock
            p = (WaBudgetPeriod.query
                 .filter_by(anio=anio, mes=mes)
                 .with_for_update()
                 .first())

        monto = costo_por_mensaje_soles()
        if p.presupuesto_disponible < monto:
            log.warning('[budget] Presupuesto insuficiente %d-%02d: disp=S/%.4f requerido=S/%.4f',
                        anio, mes, p.presupuesto_disponible, monto)
            return False, None

        reserva_uuid = str(_uuid.uuid4())
        r = WaBudgetReservation(
            uuid=reserva_uuid, periodo_id=p.id,
            numero=numero, monto_reservado_soles=monto,
            estado='pendiente', campana_ref=campana_ref,
        )
        db.session.add(r)
        p.costo_reservado = (p.costo_reservado or Decimal('0')) + monto
        db.session.flush()

        _verificar_alertas(p)
        log.debug('[budget] Reservado S/%.4f para %s uuid=%s', monto, numero, reserva_uuid[:8])
        return True, reserva_uuid

    except Exception as e:
        log.error('[budget] Error reservando para %s: %s', numero, e)
        db.session.rollback()
        return False, None


def confirmar(reserva_uuid: str) -> bool:
    """Mueve reserva a confirmado. Llama tras Meta OK + marcar_enviado OK."""
    try:
        r = WaBudgetReservation.query.filter_by(uuid=reserva_uuid, estado='pendiente').first()
        if not r:
            return False
        p = r.periodo
        monto = r.monto_reservado_soles
        p.costo_reservado  = max(Decimal('0'), (p.costo_reservado  or Decimal('0')) - monto)
        p.costo_confirmado = (p.costo_confirmado or Decimal('0')) + monto
        p.mensajes_enviados = (p.mensajes_enviados or 0) + 1
        r.estado      = 'confirmado'
        r.liberado_en = now_peru()
        db.session.flush()
        return True
    except Exception as e:
        log.error('[budget] Error confirmando reserva %s: %s', reserva_uuid[:8], e)
        return False


def liberar(reserva_uuid: str, estado_final: str = 'liberado') -> bool:
    """Libera reserva (Meta falló o resultado incierto). No penaliza el presupuesto."""
    try:
        r = WaBudgetReservation.query.filter_by(uuid=reserva_uuid, estado='pendiente').first()
        if not r:
            return False
        p = r.periodo
        monto = r.monto_reservado_soles
        p.costo_reservado = max(Decimal('0'), (p.costo_reservado or Decimal('0')) - monto)
        r.estado      = estado_final
        r.liberado_en = now_peru()
        db.session.flush()
        log.debug('[budget] Liberado S/%.4f uuid=%s', monto, reserva_uuid[:8])
        return True
    except Exception as e:
        log.error('[budget] Error liberando reserva %s: %s', reserva_uuid[:8], e)
        return False


def _verificar_alertas(periodo: WaBudgetPeriod):
    """Registra alertas al superar umbrales. Los logs son la notificación inicial."""
    pct = periodo.porcentaje_consumido
    for umbral, campo in ALERTAS:
        if pct >= umbral and not getattr(periodo, campo):
            setattr(periodo, campo, True)
            log.warning('[budget] ALERTA %d%% — Periodo %d-%02d consumido S/%.2f/S/%.2f',
                        umbral, periodo.anio, periodo.mes,
                        periodo.presupuesto_comprometido, periodo.presupuesto_soles)


# ── Calendario real (OBJ 6) ───────────────────────────────────────────────────

# Feriados fijos Peru (mes, día) — Leyes 31788, 31822, 31530, 31381 y otras
# (6, 7) Batalla de Arica           Ley 31788
# (7,23) Día de la Fuerza Aérea    Ley 31822
# (8, 6) Batalla de Junín           Ley 31530
# (12,9) Batalla de Ayacucho        Ley 31381
_FERIADOS_PE = [
    (1,1),(5,1),(6,7),(6,29),(7,23),(7,28),(7,29),(8,6),(8,30),
    (10,8),(11,1),(12,8),(12,9),(12,25)
]

def _pascua(anio: int):
    """Domingo de Pascua (algoritmo de Butcher)."""
    from datetime import date as _date
    a=anio%19; b=anio//100; c=anio%100; d=b//4; e=b%4
    f=(b+8)//25; g=(b-f+1)//3; h=(19*a+b-d-g+15)%30
    i=c//4; k=c%4; l=(32+2*e+2*i-h-k)%7; m=(a+11*h+22*l)//451
    mes=(h+l-7*m+114)//31; dia=((h+l-7*m+114)%31)+1
    return _date(anio, mes, dia)

def feriados_peru(anio: int) -> frozenset:
    """Feriados peruanos del año (fijos + Semana Santa calculada)."""
    from datetime import date as _date, timedelta as _td
    f = {_date(anio, m, d) for m, d in _FERIADOS_PE}
    p = _pascua(anio)
    f.add(p - _td(days=3))  # Jueves Santo
    f.add(p - _td(days=2))  # Viernes Santo
    return frozenset(f)

def dias_laborables_mes(anio: int, mes: int) -> tuple:
    """
    Calcula días laborables del mes (Lun-Vie, excluyendo feriados peruanos).
    Retorna (count, lista de dicts no_laborables).
    """
    import calendar as _cal
    from datetime import date as _date
    feriados = feriados_peru(anio)
    _, ultimo_dia = _cal.monthrange(anio, mes)
    no_laborables = []
    count = 0
    for dia in range(1, ultimo_dia + 1):
        d = _date(anio, mes, dia)
        if d.weekday() >= 5:  # sábado/domingo
            tipo = 'fin_de_semana'
            nombre = 'Sábado' if d.weekday() == 5 else 'Domingo'
            no_laborables.append({'fecha': str(d), 'tipo': tipo, 'nombre': nombre})
        elif d in feriados:
            no_laborables.append({'fecha': str(d), 'tipo': 'feriado', 'nombre': _nombre_feriado(d, feriados, anio)})
        else:
            count += 1
    return count, no_laborables

def _nombre_feriado(d, feriados: frozenset, anio: int) -> str:
    from datetime import timedelta as _td
    p = _pascua(anio)
    _mapa = {
        (1,1): 'Año Nuevo', (5,1): 'Día del Trabajo',
        (6,7): 'Batalla de Arica', (6,29): 'San Pedro y San Pablo',
        (7,23): 'Día de la Fuerza Aérea del Perú',
        (7,28): 'Independencia del Perú', (7,29): 'Gran Unidad Nacional',
        (8,6): 'Batalla de Junín', (8,30): 'Santa Rosa de Lima',
        (10,8): 'Combate de Angamos',
        (11,1): 'Todos los Santos', (12,8): 'Inmaculada Concepción',
        (12,9): 'Batalla de Ayacucho', (12,25): 'Navidad',
    }
    if d == p - _td(days=3): return 'Jueves Santo'
    if d == p - _td(days=2): return 'Viernes Santo'
    return _mapa.get((d.month, d.day), 'Feriado')


_MESES_ES = ['', 'ene', 'feb', 'mar', 'abr', 'may', 'jun',
             'jul', 'ago', 'sep', 'oct', 'nov', 'dic']


def resumen_periodo(anio: int, mes: int) -> dict:
    """Resumen del periodo para el dashboard."""
    p = WaBudgetPeriod.query.filter_by(anio=anio, mes=mes).first()
    costo_msg = float(costo_por_mensaje_soles())
    periodo_label = f'{_MESES_ES[mes] if 1 <= mes <= 12 else mes}/{anio}'
    if not p:
        presupuesto = float(WaCommercialConfig.get('presupuesto_mensual_soles') or 300)
        return {
            'anio': anio, 'mes': mes,
            'periodo': periodo_label,
            'presupuesto_soles': presupuesto,
            'costo_reservado': 0, 'costo_confirmado': 0,
            'costo_pendiente': 0, 'costo_estimado': 0,
            'presupuesto_disponible': presupuesto,
            'mensajes_enviados': 0,
            'dias_con_envio': 0,
            'costo_por_mensaje_soles': costo_msg,
            'porcentaje_consumido': 0.0,
            'alertas': [],
            # Aliases esperados por el frontend
            'consumido_soles': 0.0,
            'saldo_soles': presupuesto,
        }
    confirmado = float(p.costo_confirmado or 0)
    disponible = float(p.presupuesto_disponible)
    alertas = [u for u, c in ALERTAS if getattr(p, c)]
    dias_con_envio = getattr(p, 'dias_con_envio', None) or 0
    return {
        'anio': anio, 'mes': mes,
        'periodo': periodo_label,
        'presupuesto_soles':     float(p.presupuesto_soles),
        'costo_reservado':       float(p.costo_reservado  or 0),
        'costo_confirmado':      confirmado,
        'costo_pendiente':       float(p.costo_pendiente  or 0),
        'costo_estimado':        float(p.costo_estimado   or 0),
        'presupuesto_disponible': disponible,
        'mensajes_enviados':     p.mensajes_enviados or 0,
        'dias_con_envio':        dias_con_envio,
        'costo_por_mensaje_soles': costo_msg,
        'porcentaje_consumido':  round(p.porcentaje_consumido, 1),
        'alertas':               alertas,
        # Aliases esperados por el frontend
        'consumido_soles': confirmado,
        'saldo_soles': disponible,
    }


def marcar_incierto(reserva_uuid: str) -> bool:
    """
    Marca una reserva como 'incierto' (enviado a Meta sin confirmación de entrega).
    La reserva NO se libera — el monto permanece comprometido hasta conciliación manual.
    No reenviar sin resolver el estado incierto anterior.
    """
    try:
        r = WaBudgetReservation.query.filter_by(uuid=reserva_uuid, estado='pendiente').first()
        if not r:
            return False
        r.estado      = 'incierto'
        r.liberado_en = now_peru()
        db.session.flush()
        log.warning('[budget] Reserva %s marcada INCIERTA — pendiente de conciliación',
                    reserva_uuid[:8])
        return True
    except Exception as e:
        log.error('[budget] Error marcando incierto %s: %s', reserva_uuid[:8], e)
        return False
