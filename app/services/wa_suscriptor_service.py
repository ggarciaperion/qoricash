"""
wa_suscriptor_service.py — Ciclo de vida comercial de suscriptores WA Fase 3B.

Reglas implementadas:
  R1  Formulario con consentimiento                   → pendiente_verificacion
  R2  OTP verificado (sin operación)                  → activo ciclo inicial (periodo_inicial_dias=30d)
  R2b OTP verificado (con operación completada)       → activo ciclo cliente (periodo_evaluacion_dias=60d)
  R3  activo sin op + operación completada detectada  → activo ciclo cliente (upgrade, mismo ciclo_actual)
  R4  activo + ventana renovación + nueva operación   → activo nuevo ciclo (ciclo_actual++)
  R5  activo + ciclo vencido sin renovación           → en_descanso
  R6  en_descanso + período descanso concluido        → pendiente_reactivacion
  R7  pendiente_reactivacion + operación              → activo nuevo ciclo
  R8  max_reactivaciones alcanzado                    → inactivo
  R9  Opt-out explícito (chatbot / webhook)           → baja_voluntaria
  R10 baja_voluntaria + nueva solicitud               → pendiente_verificacion

  Nota: en_evaluacion es estado legacy (pre-Fase3B-OBJ1). Los registros existentes
  se promueven a activo via vincular_operaciones_pendientes() cuando se detecta operación.

Independencia de segmento (OBJ 4):
  - `elegibles_suscriptores()` retorna activos independientemente de
    grupos A-E, frecuencia_min_dias y max_contactos_sin_respuesta.
  - El motor comercial debe filtrar por `suscriptor.elegible_envio` y
    respetar `suscriptor.frecuencia_dias` en lugar de `frecuencia_min_dias`.

Restricciones de seguridad:
  - Este servicio NO envía mensajes — solo gestiona estado.
  - WA_MARKETING_ENABLED sigue siendo el interruptor superior.
  - WA_SUSCRIPCIONES_ACTIVAS controla visibilidad del formulario.
"""
from __future__ import annotations

import logging
import os
import random
import string
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Optional

from app.extensions import db
from app.models.wa_commercial_config import WaCommercialConfig
from app.models.wa_suscriptor import (
    FRECUENCIAS_VALIDAS, FRECUENCIA_A_DIAS, WaSuscriptor, WaSuscriptorHistorial,
)
from app.utils.formatters import now_peru

log = logging.getLogger(__name__)

# OTP hardening constants (OBJ 3)
OTP_LENGTH         = 6
OTP_TTL_MIN        = 5    # OTP válido por 5 minutos (reducido de 15 según requerimiento)
OTP_MAX_INTENTOS   = 5    # máximo intentos por OTP antes de invalidar
OTP_RESEND_SEG     = 60   # espera mínima entre reenvíos (segundos)


# ── Helpers internos ──────────────────────────────────────────────────────────

def _cfg_int(clave: str, default: int) -> int:
    return int(WaCommercialConfig.get(clave) or default)


def _transicion(sus: WaSuscriptor, estado_nuevo: str,
                actor: str, motivo: str, datos_extra: str = None) -> None:
    """Registra una transición de estado en el historial."""
    h = WaSuscriptorHistorial(
        suscriptor_id=sus.id,
        estado_anterior=sus.estado,
        estado_nuevo=estado_nuevo,
        actor=actor,
        motivo=motivo,
        datos_extra=datos_extra,
    )
    db.session.add(h)
    sus.estado = estado_nuevo
    sus.actualizado_en = now_peru()


def _generar_otp() -> str:
    return ''.join(random.choices(string.digits, k=OTP_LENGTH))


# ── API pública ───────────────────────────────────────────────────────────────

def crear_suscriptor(
    numero: str,
    nombre: str,
    frecuencia: str = 'semanal',
    email: str = None,
    ruc: str = None,
    dni: str = None,
    version_texto: str = None,
    ip: str = None,
    referrer: str = None,
    user_agent: str = None,
    canal_origen: str = 'web',
) -> dict:
    """
    R1 — Crea o reactiva un suscriptor desde formulario web.

    Retorna {'ok': True, 'suscriptor_id': int, 'otp_codigo': str, 'nuevo': bool}
    o      {'ok': False, 'error': str}
    """
    if frecuencia not in FRECUENCIAS_VALIDAS:
        frecuencia = 'semanal'

    # ¿Ya existe?
    sus = WaSuscriptor.query.filter_by(numero=numero).first()

    if sus:
        if sus.estado == 'baja_voluntaria':
            # R10 — reactivación voluntaria
            _transicion(sus, 'pendiente_verificacion', actor='web:reactivacion',
                        motivo='Reactivación voluntaria desde formulario')
            sus.nombre       = nombre or sus.nombre
            sus.frecuencia   = frecuencia
            sus.email        = email or sus.email
            sus.ruc          = ruc or sus.ruc
            sus.dni          = dni or sus.dni
            sus.fecha_consentimiento = now_peru()
            sus.ip_consentimiento    = ip
            sus.version_texto        = version_texto
            nuevo = False
        elif sus.estado in ('activo', 'en_evaluacion', 'pendiente_verificacion'):
            # Ya activo — solo actualizar preferencia
            # OBJ 4: registrar cambio de frecuencia en historial
            if frecuencia != sus.frecuencia:
                _transicion(sus, sus.estado, actor='web:cambio_preferencia',
                            motivo=f'Frecuencia actualizada: {sus.frecuencia} → {frecuencia}',
                            datos_extra=f'{{"frec_anterior":"{sus.frecuencia}","frec_nueva":"{frecuencia}"}}')
                sus.frecuencia = frecuencia
            sus.nombre = nombre or sus.nombre
            db.session.flush()
            return {'ok': True, 'suscriptor_id': sus.id,
                    'otp_codigo': None, 'nuevo': False,
                    'mensaje': 'Preferencia actualizada'}
        else:
            # en_descanso / pendiente_reactivacion / inactivo — nueva solicitud
            _transicion(sus, 'pendiente_verificacion', actor='web:nueva_solicitud',
                        motivo='Nueva solicitud desde formulario')
            sus.nombre     = nombre or sus.nombre
            sus.frecuencia = frecuencia
            sus.email      = email or sus.email
            nuevo = False
    else:
        sus = WaSuscriptor(
            numero=numero,
            nombre=nombre,
            frecuencia=frecuencia,
            email=email,
            ruc=ruc,
            dni=dni,
            version_texto=version_texto,
            fecha_consentimiento=now_peru(),
            ip_consentimiento=ip,
            referrer=referrer,
            user_agent=user_agent,
            canal_origen=canal_origen,
        )
        db.session.add(sus)
        db.session.flush()   # obtener id
        _transicion(sus, 'pendiente_verificacion', actor='web:nuevo',
                    motivo='Suscripción nueva desde formulario')
        nuevo = True

    # Verificar cooldown de reenvío (OBJ 3)
    if sus.otp_ultimo_envio:
        seg_desde_envio = (now_peru() - sus.otp_ultimo_envio).total_seconds()
        if seg_desde_envio < OTP_RESEND_SEG:
            espera = int(OTP_RESEND_SEG - seg_desde_envio)
            db.session.flush()
            return {'ok': True, 'suscriptor_id': sus.id, 'otp_codigo': None,
                    'nuevo': nuevo, 'cooldown': True,
                    'mensaje': f'Espera {espera}s antes de solicitar un nuevo código.'}

    # Generar OTP para verificación del número
    otp = _generar_otp()
    sus.otp_codigo     = otp
    sus.otp_expira_en  = now_peru() + timedelta(minutes=OTP_TTL_MIN)
    sus.otp_verificado = False
    sus.otp_intentos   = 0
    sus.otp_ultimo_envio = now_peru()
    db.session.flush()

    # Fase 3C: modo piloto — bloquear si el número no está autorizado
    from app.services.wa_pilot_mode import numero_autorizado_piloto
    numero_e164 = numero if numero.startswith('+') else f'+51{numero}'
    if not numero_autorizado_piloto(numero):
        sus.otp_codigo    = None
        sus.otp_expira_en = None
        db.session.flush()
        return {
            'ok': False, 'suscriptor_id': sus.id, 'otp_codigo': None, 'nuevo': nuevo,
            'estado_otp': 'piloto_bloqueado',
            'error': 'Registro no disponible en este momento.',
        }

    # OBJ 3: Entregar OTP via adaptador (nunca loguear el código)
    from app.services.wa_otp_delivery import get_adapter
    adapter = get_adapter()
    delivery = adapter.enviar(numero_e164, otp)

    # Si el proveedor no está configurado, marcar pero no activar flujo
    if not delivery.ok:
        # Limpiar OTP generado — no sirve si no fue entregado
        sus.otp_codigo    = None
        sus.otp_expira_en = None
        db.session.flush()
        return {
            'ok': False,
            'suscriptor_id': sus.id,
            'otp_codigo': None,
            'nuevo': nuevo,
            'estado_otp': delivery.estado,
            'error': delivery.mensaje,
        }

    log.info('[suscriptor] R1 numero=...%s nuevo=%s estado=%s otp_entregado=True',
             numero[-4:], nuevo, sus.estado)
    return {'ok': True, 'suscriptor_id': sus.id, 'otp_codigo': None,
            'nuevo': nuevo, 'otp_entregado': True}


def verificar_otp(numero: str, codigo: str) -> dict:
    """
    R2 — Verifica OTP del número WA.
    OBJ 3: max 5 intentos; invalida OTP tras agotar intentos.
    El código se invalida inmediatamente tras verificación exitosa.
    Retorna {'ok': True/False, 'suscriptor_id': int, 'error': str|None}
    """
    sus = WaSuscriptor.query.filter_by(numero=numero).first()
    if not sus:
        return {'ok': False, 'error': 'Suscriptor no encontrado'}
    if sus.otp_verificado:
        return {'ok': True, 'suscriptor_id': sus.id, 'ya_verificado': True}
    if not sus.otp_codigo:
        return {'ok': False, 'error': 'No hay código pendiente. Solicita uno nuevo.'}

    # Verificar expiración antes de consumir intento
    if sus.otp_expira_en and now_peru() > sus.otp_expira_en:
        sus.otp_codigo    = None
        sus.otp_intentos  = 0
        db.session.flush()
        return {'ok': False, 'error': 'Código expirado. Solicita uno nuevo.'}

    # Incrementar intento ANTES de verificar (protección contra timing attacks)
    sus.otp_intentos = (sus.otp_intentos or 0) + 1

    if sus.otp_codigo != codigo:
        # Al agotar el 5to intento, invalidar OTP inmediatamente (OBJ 3)
        if sus.otp_intentos >= OTP_MAX_INTENTOS:
            sus.otp_codigo    = None
            sus.otp_intentos  = 0
            db.session.flush()
            return {'ok': False, 'error': 'Demasiados intentos fallidos. Solicita un nuevo código.'}
        db.session.flush()
        restantes = OTP_MAX_INTENTOS - sus.otp_intentos
        return {'ok': False, 'error': f'Código incorrecto. Intentos restantes: {restantes}'}

    # Verificación exitosa — invalidar OTP inmediatamente (OBJ 3: uso único)
    sus.otp_verificado = True
    sus.otp_codigo     = None   # invalidar tras uso
    sus.otp_expira_en  = None
    sus.otp_intentos   = 0

    if sus.estado == 'pendiente_verificacion':
        # R2/R2b — activar directamente sin esperar operación (OBJ 1)
        # Si ya existe operación completada → ciclo cliente (periodo_evaluacion_dias)
        # Si no → ciclo inicial (periodo_inicial_dias) — suscriptor recibe TC inmediatamente
        ahora = now_peru()
        op_id = buscar_operacion_completada(sus)
        if op_id:
            periodo = _cfg_int('periodo_evaluacion_dias', 60)
            sus.operation_id    = op_id
            sus.ciclo_actual    += 1
            sus.ciclo_inicio_en = ahora
            sus.ciclo_vence_en  = ahora + timedelta(days=periodo)
            _transicion(sus, 'activo', actor='web:otp',
                        motivo=f'OTP verificado — ciclo cliente {sus.ciclo_actual} (op {op_id})',
                        datos_extra=(f'{{"operation_id":{op_id},"ciclo":{sus.ciclo_actual},'
                                     f'"tipo":"cliente","dias":{periodo}}}'))
            log.info('[suscriptor] R2b numero=...%s → activo ciclo_cliente op=%d dias=%d',
                     numero[-4:] if numero else '???', op_id, periodo)
        else:
            periodo = _cfg_int('periodo_inicial_dias', 30)
            sus.ciclo_actual    += 1
            sus.ciclo_inicio_en = ahora
            sus.ciclo_vence_en  = ahora + timedelta(days=periodo)
            _transicion(sus, 'activo', actor='web:otp',
                        motivo=f'OTP verificado — ciclo inicial {sus.ciclo_actual} (sin operación)',
                        datos_extra=(f'{{"ciclo":{sus.ciclo_actual},'
                                     f'"tipo":"inicial","dias":{periodo}}}'))
            log.info('[suscriptor] R2 numero=...%s → activo ciclo_inicial dias=%d',
                     numero[-4:] if numero else '???', periodo)

    db.session.flush()
    return {'ok': True, 'suscriptor_id': sus.id}


def activar_suscripcion(suscriptor_id: int, operation_id: int,
                        actor: str = 'sistema') -> dict:
    """
    R3/R7/Upgrade — Vincula una operación completada y activa o mejora el ciclo.

    Estados elegibles:
    - activo + operation_id IS NULL: upgrade ciclo inicial → ciclo cliente (R3, mismo ciclo_actual)
    - en_evaluacion: → activo ciclo cliente (legacy — pre OBJ1)
    - pendiente_reactivacion: → activo nuevo ciclo (R7)
    """
    sus = db.session.get(WaSuscriptor, suscriptor_id)
    if not sus:
        return {'ok': False, 'error': 'Suscriptor no encontrado'}

    # R3 — upgrade ciclo inicial → ciclo cliente (activo sin operación vinculada)
    if sus.estado == 'activo' and sus.operation_id is None:
        periodo_cliente = _cfg_int('periodo_evaluacion_dias', 60)
        ahora = now_peru()
        sus.operation_id    = operation_id
        sus.ciclo_inicio_en = ahora
        sus.ciclo_vence_en  = ahora + timedelta(days=periodo_cliente)
        _transicion(sus, 'activo', actor=actor,
                    motivo=f'Ciclo inicial promovido a ciclo cliente — op {operation_id}',
                    datos_extra=(f'{{"operation_id":{operation_id},"ciclo":{sus.ciclo_actual},'
                                 f'"tipo":"upgrade_a_cliente","dias":{periodo_cliente}}}'))
        db.session.flush()
        log.info('[suscriptor] R3 upgrade id=%d ciclo=%d vence=%s',
                 sus.id, sus.ciclo_actual, sus.ciclo_vence_en.date())
        return {'ok': True, 'suscriptor_id': sus.id, 'ciclo': sus.ciclo_actual,
                'vence_en': sus.ciclo_vence_en.isoformat(), 'tipo': 'upgrade'}

    if sus.estado not in ('en_evaluacion', 'pendiente_reactivacion'):
        return {'ok': False, 'error': f'Estado no elegible: {sus.estado}'}

    max_reac = _cfg_int('max_reactivaciones', 3)
    if sus.ciclo_actual > 0 and sus.reactivaciones >= max_reac:
        # R8 — máximo de reactivaciones alcanzado
        _transicion(sus, 'inactivo', actor=actor,
                    motivo=f'Máximo de reactivaciones alcanzado ({max_reac})')
        db.session.flush()
        return {'ok': False, 'error': 'Máximo de reactivaciones alcanzado',
                'estado': 'inactivo'}

    periodo_eval_dias = _cfg_int('periodo_evaluacion_dias', 60)
    ahora = now_peru()

    sus.operation_id  = operation_id
    sus.ciclo_actual  += 1
    sus.ciclo_inicio_en = ahora
    sus.ciclo_vence_en  = ahora + timedelta(days=periodo_eval_dias)
    sus.reactivacion_notificada = False   # OBJ 4: resetear al iniciar nuevo ciclo
    if sus.estado == 'pendiente_reactivacion':
        sus.reactivaciones += 1

    _transicion(sus, 'activo', actor=actor,
                motivo=f'Operación {operation_id} completada vinculada — ciclo {sus.ciclo_actual}',
                datos_extra=f'{{"operation_id":{operation_id},"ciclo":{sus.ciclo_actual}}}')

    db.session.flush()
    log.info('[suscriptor] R3/R7 id=%d ciclo=%d vence=%s',
             sus.id, sus.ciclo_actual, sus.ciclo_vence_en.date())
    return {'ok': True, 'suscriptor_id': sus.id, 'ciclo': sus.ciclo_actual,
            'vence_en': sus.ciclo_vence_en.isoformat()}


def renovar_ciclo(suscriptor_id: int, operation_id: int,
                  actor: str = 'sistema') -> dict:
    """
    R4 — Renueva ciclo para un suscriptor activo con nueva operación completada.
    Extiende el período de evaluación y actualiza la operación vinculada.
    """
    sus = db.session.get(WaSuscriptor, suscriptor_id)
    if not sus or sus.estado != 'activo':
        return {'ok': False, 'error': 'Suscriptor no activo'}

    periodo_eval_dias = _cfg_int('periodo_evaluacion_dias', 60)
    ahora = now_peru()

    sus.operation_id  = operation_id
    sus.ciclo_actual  += 1
    sus.ciclo_inicio_en = ahora
    sus.ciclo_vence_en  = ahora + timedelta(days=periodo_eval_dias)

    _transicion(sus, 'activo', actor=actor,
                motivo=f'Ciclo renovado — operación {operation_id}',
                datos_extra=f'{{"operation_id":{operation_id},"ciclo":{sus.ciclo_actual}}}')

    db.session.flush()
    log.info('[suscriptor] R4 id=%d ciclo=%d vence=%s',
             sus.id, sus.ciclo_actual, sus.ciclo_vence_en.date())
    return {'ok': True, 'suscriptor_id': sus.id, 'ciclo': sus.ciclo_actual}


def procesar_vencimientos(actor: str = 'sistema:scheduler') -> dict:
    """
    R5/R6 — Procesa suscriptores con ciclos vencidos o descansos concluidos.
    Llamar diariamente desde el scheduler.

    R5: activo + ciclo_vence_en < ahora + sin renovación → en_descanso
    R6: en_descanso + descanso_hasta < ahora             → pendiente_reactivacion
    """
    ahora = now_peru()
    periodo_descanso = _cfg_int('periodo_descanso_suscriptor_dias', 90)
    n_descanso = n_reactivacion = 0

    # R5 — activos con ciclo vencido
    vencidos = (WaSuscriptor.query
                .filter(WaSuscriptor.estado == 'activo')
                .filter(WaSuscriptor.ciclo_vence_en < ahora)
                .all())
    for sus in vencidos:
        sus.descanso_hasta = ahora + timedelta(days=periodo_descanso)
        sus.reactivacion_notificada = False   # OBJ 4: limpiar para el futuro ciclo
        _transicion(sus, 'en_descanso', actor=actor,
                    motivo=f'Ciclo {sus.ciclo_actual} vencido sin renovación',
                    datos_extra=f'{{"ciclo_vencido":{sus.ciclo_actual}}}')
        n_descanso += 1

    # R6 — en_descanso con descanso concluido
    listos = (WaSuscriptor.query
              .filter(WaSuscriptor.estado == 'en_descanso')
              .filter(WaSuscriptor.descanso_hasta < ahora)
              .all())
    for sus in listos:
        max_reac = _cfg_int('max_reactivaciones', 3)
        if sus.reactivaciones >= max_reac:
            # R8
            _transicion(sus, 'inactivo', actor=actor,
                        motivo=f'Descanso concluido — máx reactivaciones ({max_reac}) alcanzado')
        else:
            sus.reactivacion_notificada = False   # OBJ 4: resetear para nuevo ciclo
            _transicion(sus, 'pendiente_reactivacion', actor=actor,
                        motivo='Descanso concluido — elegible para reactivación')
            n_reactivacion += 1

    db.session.flush()
    log.info('[suscriptor] vencimientos: descanso=%d reactivacion=%d', n_descanso, n_reactivacion)
    return {'ok': True, 'pasados_a_descanso': n_descanso,
            'pasados_a_reactivacion': n_reactivacion}


def procesar_baja(numero: str, motivo: str = None,
                  actor: str = 'web:opt_out') -> dict:
    """
    R9 — Baja voluntaria. Funciona en cualquier estado.
    """
    sus = WaSuscriptor.query.filter_by(numero=numero).first()
    if not sus:
        return {'ok': True, 'mensaje': 'Número no registrado como suscriptor'}
    if sus.estado == 'baja_voluntaria':
        return {'ok': True, 'mensaje': 'Ya dado de baja'}

    sus.fecha_baja  = now_peru()
    sus.motivo_baja = motivo
    _transicion(sus, 'baja_voluntaria', actor=actor,
                motivo=motivo or 'Opt-out voluntario')
    db.session.flush()
    log.info('[suscriptor] R9 baja numero=%s', numero)
    return {'ok': True, 'suscriptor_id': sus.id, 'mensaje': 'Baja procesada'}


def elegibles_suscriptores() -> list[WaSuscriptor]:
    """
    OBJ 4 — Retorna suscriptores activos elegibles para envío.

    Estos suscriptores son INDEPENDIENTES de los grupos A-E, frecuencia_min_dias
    y max_contactos_sin_respuesta del motor comercial general.
    El motor debe usar `sus.frecuencia_dias` para controlar su cadencia.

    Restricciones mantenidas (comunes a todos):
      - estado == 'activo'
      - otp_verificado == True
      - Ventana horaria Lima (competencia del motor, no de este servicio)
      - Presupuesto (competencia del motor)
      - Killswitch WA_MARKETING_ENABLED (competencia del motor)
    """
    return (WaSuscriptor.query
            .filter(WaSuscriptor.estado == 'activo')
            .filter(WaSuscriptor.otp_verificado == True)  # noqa: E712
            .order_by(WaSuscriptor.ultimo_envio.asc().nullsfirst())
            .all())


def registrar_envio(suscriptor_id: int) -> None:
    """Actualiza timestamps de envío post-send. Llamar tras send exitoso."""
    sus = db.session.get(WaSuscriptor, suscriptor_id)
    if sus:
        sus.ultimo_envio   = now_peru()
        sus.total_enviados = (sus.total_enviados or 0) + 1
        db.session.flush()


def elegibles_reactivacion() -> list[WaSuscriptor]:
    """
    OBJ 4 — Retorna suscriptores pendiente_reactivacion que AÚN no recibieron
    el único mensaje de reactivación del ciclo actual.

    Solo UN contacto permitido por ciclo. Después del envío, registrar con
    `registrar_reactivacion_enviada()` para prevenir duplicados.

    El suscriptor en pendiente_reactivacion NO recibe TC periódico —
    solo este único mensaje de reactivación. Para recibir TC de nuevo
    debe completar una operación (R7 → activo).
    """
    return (WaSuscriptor.query
            .filter(WaSuscriptor.estado == 'pendiente_reactivacion')
            .filter(WaSuscriptor.otp_verificado == True)       # noqa: E712
            .filter(WaSuscriptor.reactivacion_notificada == False)  # noqa: E712
            .order_by(WaSuscriptor.descanso_hasta.asc())
            .all())


def registrar_reactivacion_enviada(suscriptor_id: int) -> None:
    """
    OBJ 4 — Marca que el mensaje de reactivación ya fue enviado.
    Previene el segundo envío en el mismo ciclo pendiente_reactivacion.
    Idempotente — no falla si el suscriptor no existe.
    """
    sus = db.session.get(WaSuscriptor, suscriptor_id)
    if sus and sus.estado == 'pendiente_reactivacion':
        sus.reactivacion_notificada = True
        sus.ultimo_envio   = now_peru()
        sus.total_enviados = (sus.total_enviados or 0) + 1
        db.session.flush()
        log.info('[suscriptor] reactivacion_notificada id=%d', suscriptor_id)


def confirmar_reactivacion_voluntaria(numero: str, respuesta: str) -> dict:
    """
    Fase 3C — Procesa respuesta del usuario al template qoricash_reactivacion.

    respuesta: 'si' | 'no'

    'no' → baja_voluntaria (opt_out_reactivacion).
    'si' → activo:
        - con operación reciente: ciclo cliente (periodo_evaluacion_dias=60d)
        - sin operación:          ciclo inicial (periodo_inicial_dias=30d)

    Idempotente: si ya está activo retorna ok=True sin modificar.
    Respeta max_reactivaciones (R8 → inactivo si se alcanza).
    """
    sus = WaSuscriptor.query.filter_by(numero=numero).first()
    if not sus:
        return {'ok': False, 'error': 'Suscriptor no encontrado'}

    if not sus.otp_verificado:
        return {'ok': False, 'error': 'Número no verificado'}

    # Idempotencia — ya procesado
    if sus.estado == 'activo':
        return {'ok': True, 'suscriptor_id': sus.id, 'ya_activo': True}

    if sus.estado == 'baja_voluntaria':
        return {'ok': True, 'suscriptor_id': sus.id, 'ya_baja': True}

    if sus.estado != 'pendiente_reactivacion':
        return {'ok': False, 'error': f'Estado no elegible para reactivación: {sus.estado}'}

    ahora = now_peru()

    if respuesta == 'no':
        _transicion(sus, 'baja_voluntaria', actor='webhook:reactivacion',
                    motivo='Usuario rechazó reactivación — opt_out_reactivacion')
        db.session.flush()
        log.info('[suscriptor] reactivacion_voluntaria RECHAZADA id=%d', sus.id)
        return {'ok': True, 'suscriptor_id': sus.id, 'accion': 'baja_voluntaria'}

    # respuesta == 'si'
    max_reac = _cfg_int('max_reactivaciones', 3)
    if sus.reactivaciones >= max_reac:
        _transicion(sus, 'inactivo', actor='webhook:reactivacion',
                    motivo=f'Máximo de reactivaciones alcanzado ({max_reac})')
        db.session.flush()
        return {'ok': False, 'error': 'Máximo de reactivaciones alcanzado',
                'estado': 'inactivo'}

    # Detectar si hay operación reciente para decidir el período
    op_id = buscar_operacion_completada(sus)
    if op_id:
        periodo = _cfg_int('periodo_evaluacion_dias', 60)
        tipo_ciclo = 'cliente'
    else:
        periodo = _cfg_int('periodo_inicial_dias', 30)
        tipo_ciclo = 'inicial'

    sus.operation_id    = op_id
    sus.ciclo_actual    += 1
    sus.ciclo_inicio_en = ahora
    sus.ciclo_vence_en  = ahora + timedelta(days=periodo)
    sus.reactivaciones  += 1
    sus.reactivacion_notificada = False

    _transicion(sus, 'activo', actor='webhook:reactivacion',
                motivo=f'Reactivación voluntaria confirmada vía WA — ciclo {sus.ciclo_actual} ({tipo_ciclo})',
                datos_extra=(f'{{"ciclo":{sus.ciclo_actual},"tipo":"{tipo_ciclo}",'
                             f'"dias":{periodo},"operation_id":{op_id}}}'))

    db.session.flush()
    log.info('[suscriptor] reactivacion_voluntaria CONFIRMADA id=%d ciclo=%d vence=%s',
             sus.id, sus.ciclo_actual, sus.ciclo_vence_en.date())
    return {'ok': True, 'suscriptor_id': sus.id, 'accion': 'activo',
            'ciclo': sus.ciclo_actual, 'tipo': tipo_ciclo,
            'vence_en': sus.ciclo_vence_en.isoformat()}


def revalidar_consentimiento(numero: str) -> bool:
    """
    OBJ 5 — Verifica que el suscriptor tenga consentimiento vigente antes de enviar.
    Retorna True si puede recibir mensajes, False si debe bloquearse.
    Llama esto inmediatamente antes de cada envío comercial.
    """
    sus = WaSuscriptor.query.filter_by(numero=numero).first()
    if not sus:
        return False
    if sus.estado == 'baja_voluntaria':
        log.warning('[consentimiento] BLOQUEADO baja_voluntaria numero=...%s', numero[-4:])
        return False
    if not sus.otp_verificado:
        log.warning('[consentimiento] BLOQUEADO no_verificado numero=...%s', numero[-4:])
        return False
    if sus.estado not in ('activo', 'pendiente_reactivacion'):
        log.debug('[consentimiento] no_elegible estado=%s numero=...%s', sus.estado, numero[-4:])
        return False
    return True


def buscar_operacion_completada(sus: WaSuscriptor) -> Optional[int]:
    """
    OBJ 3 — Busca la operación completada más reciente para el suscriptor.
    Vincula por client_id si existe, o por phone si no.
    Retorna operation_id o None.
    """
    from app.models.operation import Operation
    from app.models.client import Client

    # Si ya tiene client_id vinculado
    if sus.client_id:
        op = (Operation.query
              .filter_by(client_id=sus.client_id, status='Completada')
              .order_by(Operation.completed_at.desc())
              .first())
        return op.id if op else None

    # Buscar client por número de teléfono — evitar asociación ambigua (OBJ 1)
    numero_limpio = sus.numero.lstrip('+')
    sufijo9 = numero_limpio[-9:]
    # Si múltiples clientes coinciden con el sufijo, no vincular automáticamente
    matches = (Client.query
               .filter(Client.phone.ilike(f'%{sufijo9}%'))
               .all())
    client = matches[0] if len(matches) == 1 else None
    if not client:
        # Buscar por RUC o DNI si están disponibles
        if sus.ruc:
            client = Client.query.filter_by(ruc=sus.ruc).first()
        elif sus.dni:
            client = Client.query.filter_by(dni=sus.dni).first()

    if client:
        sus.client_id = client.id
        db.session.flush()
        op = (Operation.query
              .filter_by(client_id=client.id, status='Completada')
              .order_by(Operation.completed_at.desc())
              .first())
        return op.id if op else None

    return None


def vincular_operaciones_pendientes(actor: str = 'sistema:vincular') -> dict:
    """
    Busca suscriptores con operaciones completadas vinculables y los activa o renueva.
    Llamar periódicamente desde el scheduler (diario recomendado).

    Maneja cuatro casos:
      · activo + operation_id IS NULL + nueva op → R3 upgrade ciclo inicial → cliente
      · en_evaluacion / pendiente_reactivacion + nueva op → R3/R7 activar_suscripcion()
      · activo dentro de ventana de renovación (ciclo_vence_en ≤ ahora + renovacion_dias)
        + nueva op distinta a la actual → R4 renovar_ciclo()

    Guard: la misma operation_id que ya vinculó el ciclo actual NO dispara renovación.
    """
    ahora = now_peru()
    renovacion_dias = _cfg_int('renovacion_operacion_dias', 7)

    # R3 — activos en ciclo inicial (operation_id IS NULL): upgrade a ciclo cliente
    activos_sin_op = (WaSuscriptor.query
                      .filter(WaSuscriptor.estado == 'activo')
                      .filter(WaSuscriptor.otp_verificado == True)  # noqa: E712
                      .filter(WaSuscriptor.operation_id == None)   # noqa: E711
                      .all())

    upgrades = 0
    for sus in activos_sin_op:
        op_id = buscar_operacion_completada(sus)
        if op_id:
            res = activar_suscripcion(sus.id, op_id, actor=actor)
            if res.get('ok'):
                upgrades += 1

    # Legacy R3/R7 — suscriptores en evaluación o pendiente de reactivación
    # (en_evaluacion: estado pre-OBJ1 que ya no se genera en el flujo normal)
    estados_eval = ('en_evaluacion', 'pendiente_reactivacion')
    candidatos = (WaSuscriptor.query
                  .filter(WaSuscriptor.estado.in_(estados_eval))
                  .filter(WaSuscriptor.otp_verificado == True)  # noqa: E712
                  .all())

    activados = fallidos = omitidos = 0
    for sus in candidatos:
        op_id = buscar_operacion_completada(sus)
        if op_id:
            if sus.operation_id == op_id:
                omitidos += 1
                continue
            res = activar_suscripcion(sus.id, op_id, actor=actor)
            if res.get('ok'):
                activados += 1
            else:
                fallidos += 1

    # R4 — suscriptores activos en ventana de renovación
    # Busca una operación NUEVA (distinta a la que inició el ciclo vigente).
    # Si la encuentra antes del vencimiento, renueva el ciclo sin interrupción.
    ventana_renovacion = ahora + timedelta(days=renovacion_dias)
    activos_proximos = (WaSuscriptor.query
                        .filter(WaSuscriptor.estado == 'activo')
                        .filter(WaSuscriptor.otp_verificado == True)  # noqa: E712
                        .filter(WaSuscriptor.operation_id != None)    # noqa: E711 (ya vinculados)
                        .filter(WaSuscriptor.ciclo_vence_en <= ventana_renovacion)
                        .all())

    renovados = 0
    for sus in activos_proximos:
        op_id = buscar_operacion_completada(sus)
        if op_id and op_id != sus.operation_id:
            res = renovar_ciclo(sus.id, op_id, actor=actor)
            if res.get('ok'):
                renovados += 1

    db.session.flush()
    log.info('[suscriptor] vincular: upgrades_r3=%d activados=%d fallidos=%d omitidos=%d renovados_r4=%d',
             upgrades, activados, fallidos, omitidos, renovados)
    return {'ok': True, 'upgrades': upgrades, 'activados': activados, 'fallidos': fallidos,
            'omitidos': omitidos, 'renovados': renovados}


def resumen_suscriptores() -> dict:
    """KPIs de suscriptores para el dashboard."""
    from sqlalchemy import func

    estados = db.session.query(
        WaSuscriptor.estado,
        func.count(WaSuscriptor.id).label('n'),
    ).group_by(WaSuscriptor.estado).all()

    por_estado: dict[str, int] = {e: n for e, n in estados}
    total = sum(por_estado.values())

    return {
        'total': total,
        'activos':                  por_estado.get('activo', 0),
        'pendiente_verificacion':   por_estado.get('pendiente_verificacion', 0),
        'en_evaluacion':            por_estado.get('en_evaluacion', 0),
        'en_descanso':              por_estado.get('en_descanso', 0),
        'pendiente_reactivacion':   por_estado.get('pendiente_reactivacion', 0),
        'inactivos':                por_estado.get('inactivo', 0),
        'bajas_voluntarias':        por_estado.get('baja_voluntaria', 0),
        'otp_verificados':          WaSuscriptor.query.filter_by(otp_verificado=True).count(),
        'con_operacion_vinculada':  WaSuscriptor.query.filter(
                                        WaSuscriptor.operation_id.isnot(None)).count(),
    }
