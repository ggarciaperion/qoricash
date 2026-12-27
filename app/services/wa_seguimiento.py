"""Una proyección por teléfono. La aceptación del envío no prueba la entrega."""
from collections import defaultdict
from datetime import timedelta

from app.models.wa_campana_prospecto import WaCampanaProspecto as Envio
from app.models.wa_commercial_config import WaCommercialConfig as Config
from app.models.wa_group import WaGroupAssignment as Grupo
from app.services.meta_wa_config import normalize_phone_9d
from app.utils.formatters import now_peru


def limites():
    return (max(1, min(3, int(Config.get('max_contactos_sin_respuesta') or 3))),
            max(90, int(Config.get('descanso_dias') or 90)))


def proyectar(filas, ahora, limite, dias, descanso_previo=None):
    """Filas ordenadas por entrega. Una respuesta cierra la prospección automática."""
    vistos = set()
    cuenta = 0
    hasta = None
    respuesta = None
    for fila in filas:
        if fila.respondio_en:
            respuesta = max(respuesta or fila.respondio_en, fila.respondio_en)
        if fila.estado not in ('entregado', 'leido'):
            continue
        clave = fila.wa_id or ('registro', fila.id)
        fecha = fila.fecha_entregado or fila.fecha_leido or fila.fecha_envio
        if not fecha or clave in vistos:
            continue
        vistos.add(clave)
        if hasta:
            if fecha < hasta:
                continue
            cuenta, hasta = 0, None
        cuenta += 1
        if cuenta >= limite:
            hasta = fecha + timedelta(days=dias)
    if hasta and hasta <= ahora:
        cuenta, hasta = 0, None
    if descanso_previo and descanso_previo > ahora:
        hasta = max(hasta or descanso_previo, descanso_previo)
    motivo = 'respondio' if respuesta else ('descanso' if hasta else None)
    return dict(contactos=0 if respuesta else cuenta, limite=limite, bloqueo=motivo,
                hasta=hasta.isoformat() if hasta and not respuesta else None,
                respuesta=respuesta.isoformat() if respuesta else None)


def seguimiento(numeros=None):
    """Consulta en lote. Sin N+1 ni contador mutable dependiente del orden del webhook."""
    ahora = now_peru()
    limite, dias = limites()
    nums = None if numeros is None else {normalize_phone_9d(n) for n in numeros}
    registros = Envio.query.with_entities(
        Envio.numero, Envio.id, Envio.wa_id, Envio.estado, Envio.fecha_entregado,
        Envio.fecha_leido, Envio.fecha_envio, Envio.respondio_en
    ).filter((Envio.estado.in_(['leido', 'entregado'])) | Envio.respondio_en.isnot(None))
    grupos = Grupo.query.with_entities(Grupo.numero, Grupo.en_descanso_hasta).filter(
        Grupo.en_descanso_hasta > ahora)
    if nums is not None:
        nums.discard('')
        if not nums:
            return {}
        registros = registros.filter(Envio.numero.in_(
            [pref + n for n in nums for pref in ('', '51', '+51')]))
        grupos = grupos.filter(Grupo.numero.in_(nums))
    descansos = {g.numero: g.en_descanso_hasta for g in grupos}
    historial = defaultdict(list)
    for r in registros:
        n = normalize_phone_9d(r.numero)
        if n:
            historial[n].append(r)
    salida = {}
    for n in (nums if nums is not None else historial.keys() | descansos.keys()):
        filas = sorted(historial[n], key=lambda r: (
            r.fecha_entregado or r.fecha_leido or r.fecha_envio or ahora, r.id))
        salida[n] = proyectar(filas, ahora, limite, dias, descansos.get(n))
    return salida


def bloqueados():
    return {n for n, estado in seguimiento().items() if estado['bloqueo']}


def motivo_bloqueo(numero):
    n = normalize_phone_9d(numero)
    return seguimiento([n])[n]['bloqueo'] if n else 'numero_invalido'


def vincular_respuesta(numero, mensaje):
    """No inventar una campaña para quien escribe espontáneamente."""
    n = normalize_phone_9d(numero)
    if not n:
        return
    ultima = Envio.query.filter(
        Envio.numero.in_([n, '51'+n, '+51'+n]),
        Envio.estado.in_(['enviado', 'entregado', 'leido']),
        Envio.fecha_envio <= mensaje,
    ).order_by(Envio.fecha_envio.desc(), Envio.id.desc()).with_for_update().first()
    if ultima and not ultima.respondio_en:
        ultima.respondio_en = mensaje
