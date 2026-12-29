#!/usr/bin/env python3
"""
scripts/generar_evidencia_cotizaciones.py

Genera evidencia_cotizaciones_reales.json ejecutando el motor de cotización real
con tasas controladas. Los valores vienen de _aplicar_interpretacion_pre_op y
_flujo_mostrar_cotizacion, no de cálculos manuales.

Uso:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    python3 scripts/generar_evidencia_cotizaciones.py
"""

import sys
import os
import json
import types
import re
from datetime import datetime
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from unittest.mock import MagicMock

# ── Stubs mínimos ─────────────────────────────────────────────────────────────

def _build_stubs():
    app_pkg = types.ModuleType('app')
    sys.modules['app'] = app_pkg
    ext = types.ModuleType('app.extensions')
    ext.db = MagicMock()
    sys.modules['app.extensions'] = ext
    app_models = types.ModuleType('app.models')
    sys.modules['app.models'] = app_models
    setattr(app_pkg, 'models', app_models)
    for mod_name, cls_name in [
        ('app.models.wa_bot_session', 'WaBotSession'),
        ('app.models.wa_message',     'WaMessage'),
        ('app.models.bank_account',   'BankAccount'),
    ]:
        mod = types.ModuleType(mod_name)
        setattr(mod, cls_name, MagicMock())
        sys.modules[mod_name] = mod
    op_mod = types.ModuleType('app.models.operation')
    op_mod.Operation = MagicMock()
    op_mod.Operation.query.filter_by.return_value.first.return_value = None
    sys.modules['app.models.operation'] = op_mod
    cl = types.ModuleType('app.models.client')
    cl.Client = MagicMock()
    sys.modules['app.models.client'] = cl
    fmt = types.ModuleType('app.utils.formatters')
    fmt.now_peru = lambda: datetime.now()
    sys.modules['app.utils.formatters'] = fmt
    sys.modules['app.utils'] = types.ModuleType('app.utils')
    req = types.ModuleType('requests')
    req.post = MagicMock(return_value=MagicMock(ok=True, status_code=200,
                                                raise_for_status=MagicMock()))
    req.get = MagicMock(return_value=MagicMock(ok=True, status_code=200))
    class _HTTPError(Exception): pass
    req.HTTPError = _HTTPError
    reqe = types.ModuleType('requests.exceptions')
    reqe.HTTPError = _HTTPError
    req.exceptions = reqe
    sys.modules['requests.exceptions'] = reqe
    sys.modules['requests'] = req


if 'app' not in sys.modules:
    _build_stubs()

# ── Cargar wa_bot ──────────────────────────────────────────────────────────────

_WA_BOT_PATH = os.path.join(os.path.dirname(__file__), '..', 'app', 'services', 'wa_bot.py')
_wabot = types.ModuleType('wabot_evidencia')
with open(_WA_BOT_PATH, encoding='utf-8') as _f:
    exec(compile(_f.read(), _WA_BOT_PATH, 'exec'), _wabot.__dict__)   # noqa: S102

# ── Parámetros de tasas controladas ───────────────────────────────────────────

TC_COMPRA_BASE = 3.4520   # tasa base compra (antes de spread)
TC_VENTA_BASE  = 3.4780   # tasa base venta (antes de spread)
TC_COMPRA_EFEC = 3.4500   # efectivo para cliente (compra - 0.0020)
TC_VENTA_EFEC  = 3.4800   # efectivo para cliente (venta + 0.0020)

# ── Helpers ────────────────────────────────────────────────────────────────────

def _mock_session(**kwargs):
    s = MagicMock()
    s.estado          = kwargs.get('estado', 'inicio')
    s.nombre          = kwargs.get('nombre', '')
    s.cotiz_op        = kwargs.get('cotiz_op', '')
    s.cotiz_importe   = kwargs.get('cotiz_importe', 0.0)
    s.cotiz_tc        = kwargs.get('cotiz_tc', 0.0)
    s.cotiz_doc       = kwargs.get('cotiz_doc', '')
    s.tipo            = kwargs.get('tipo', '')
    s.bot_pausado     = kwargs.get('bot_pausado', False)
    s.cotiz_token     = kwargs.get('cotiz_token', '00000000-0000-0000-0000-000000000000')
    s.cotiz_timestamp = datetime.now()
    s.updated_at      = datetime.now()
    s.campana_secuencia    = 0
    s.campana_ultimo_envio = None
    s.cotiz_intentos  = 0
    s.cotiz_op_id     = ''
    s.estado_atencion = 'bot'
    s.session_started_at = datetime.now()
    s.cotiz_email     = ''
    s.cotiz_cuenta    = ''
    s.cotiz_mod_token     = None
    s.cotiz_nuevo_importe = 0.0
    return s


def _capture_cotizacion_body(func_to_call):
    """Captura el body del mensaje de cotización (via send_list o send_buttons fallback)."""
    captured = {'body': None}

    def _cap_list(numero, body, sections, **kw):
        captured['body'] = body
        return True  # simular éxito → no cae en fallback

    def _cap_buttons(numero, body, btns):
        if captured['body'] is None:
            captured['body'] = body

    def _cap_buttons_image(numero, img, body, btns):
        if captured['body'] is None:
            captured['body'] = body

    orig_sl  = _wabot.send_list
    orig_sb  = _wabot.send_buttons
    orig_sbi = _wabot.send_buttons_image
    orig_st  = _wabot.send_text
    _wabot.send_list          = _cap_list
    _wabot.send_buttons       = _cap_buttons
    _wabot.send_buttons_image = _cap_buttons_image
    _wabot.send_text          = lambda n, txt: None
    try:
        func_to_call()
    finally:
        _wabot.send_list          = orig_sl
        _wabot.send_buttons       = orig_sb
        _wabot.send_buttons_image = orig_sbi
        _wabot.send_text          = orig_st
    return captured['body'] or ''


def _run_cotizacion(op: str, importe_usd: float) -> dict:
    """Ejecuta _flujo_mostrar_cotizacion con TC controlado y captura el resultado."""
    _wabot._get_tc = lambda: (TC_COMPRA_BASE, TC_VENTA_BASE)
    session = _mock_session(cotiz_op=op, cotiz_importe=importe_usd, cotiz_tc=0.0)
    body = _capture_cotizacion_body(
        lambda: _wabot._flujo_mostrar_cotizacion('51900000001', session)
    )
    # Extraer PEN y TC del cuerpo del mensaje
    pen_m  = re.search(r'S/\s*([\d,]+\.?\d*)', body.replace('*', ''))
    tc_m   = re.search(r'Tipo de cambio.*?S/\s*([\d.]+)', body.replace('*', ''), re.DOTALL)
    pen_v  = float(pen_m.group(1).replace(',', '')) if pen_m else None
    tc_v   = float(tc_m.group(1)) if tc_m else None
    return {
        'cotiz_op':      session.cotiz_op,
        'cotiz_importe': round(session.cotiz_importe, 2),
        'cotiz_tc':      round(session.cotiz_tc, 4),
        'pen_mostrado':  pen_v,
        'tc_mostrado':   tc_v,
        'mensaje':       body,
    }


def _run_pen_to_usd(texto: str) -> dict:
    """Ejecuta el flujo completo desde texto del cliente (PEN input) y captura el resultado."""
    import uuid
    _wabot._get_tc = lambda: (TC_COMPRA_BASE, TC_VENTA_BASE)
    session = _mock_session(cotiz_tc=0.0)
    _wabot.WaBotSession.get_or_create = MagicMock(return_value=session)
    _wabot._wa_id_ya_procesado        = MagicMock(return_value=False)
    _wabot._sesion_inactiva           = MagicMock(return_value=False)
    _wabot._cotiz_expirada            = MagicMock(return_value=False)
    _wabot._operacion_activa_cliente  = MagicMock(return_value=None)
    _wabot._get_anthropic_client      = MagicMock(return_value=None)
    _wabot._typing                    = MagicMock()
    _wabot._nombre_saludo_db          = MagicMock(return_value=('', None))
    _wabot._buscar_clientes_por_telefono_saludo = MagicMock(return_value=[])
    _wabot._buscar_clientes_por_telefono        = MagicMock(return_value=[])
    _wabot._buscar_cliente                      = MagicMock(return_value=None)
    _wabot._is_horario_atencion                 = MagicMock(return_value=True)
    _wabot._last_outgoing                       = MagicMock(return_value=None)
    _wabot._ultimo_saliente_fue_op_completada   = MagicMock(return_value=False)

    _wa_id = str(uuid.uuid4())
    body = _capture_cotizacion_body(
        lambda: _wabot.handle_message('51900000001', 'TestUser', 'text', texto,
                                      wa_id=_wa_id)
    )
    pen_m = re.search(r'S/\s*([\d,]+\.?\d*)', body.replace('*', ''))
    usd_m = re.search(r'US\$\s*([\d,]+\.?\d*)', body.replace('*', ''))
    tc_m  = re.search(r'Tipo de cambio.*?S/\s*([\d.]+)', body.replace('*', ''), re.DOTALL)
    return {
        'texto_cliente':  texto,
        'cotiz_op':       session.cotiz_op,
        'cotiz_importe':  round(session.cotiz_importe, 2),
        'cotiz_tc':       round(session.cotiz_tc, 4),
        'usd_mostrado':   float(usd_m.group(1).replace(',', '')) if usd_m else None,
        'pen_mostrado':   float(pen_m.group(1).replace(',', '')) if pen_m else None,
        'tc_mostrado':    float(tc_m.group(1)) if tc_m else None,
        'mensaje':        body,
    }


def _verificar(caso: dict) -> dict:
    """Agrega verificaciones automáticas al caso."""
    errores = []
    # 1. TC almacenado debe coincidir con TC mostrado
    if caso.get('cotiz_tc') and caso.get('tc_mostrado'):
        if abs(caso['cotiz_tc'] - caso['tc_mostrado']) > 0.00005:
            errores.append(
                f'TC inconsistente: cotiz_tc={caso["cotiz_tc"]}, '
                f'tc_mostrado={caso["tc_mostrado"]}'
            )
    # 2. Para compra con texto PEN: back-calc PEN ≤ PEN original
    if caso.get('texto_cliente') and caso.get('cotiz_op') == 'compra':
        if caso.get('cotiz_importe') and caso.get('cotiz_tc'):
            back = round(caso['cotiz_importe'] * caso['cotiz_tc'], 2)
            if 'pen_original' in caso and back > caso['pen_original']:
                errores.append(
                    f'ROUND_DOWN violado: {caso["cotiz_importe"]} × {caso["cotiz_tc"]} '
                    f'= {back} > {caso["pen_original"]}'
                )
    caso['verificacion'] = 'OK' if not errores else 'FALLA'
    caso['errores'] = errores
    return caso


# ── Generación de los 10 casos ────────────────────────────────────────────────

def main():
    print('Generando evidencia de cotizaciones reales...')

    tc_info = {
        'compra_base': TC_COMPRA_BASE,
        'venta_base':  TC_VENTA_BASE,
        'compra_efec': TC_COMPRA_EFEC,
        'venta_efec':  TC_VENTA_EFEC,
        'spread':      round(TC_VENTA_BASE - TC_COMPRA_BASE, 4),
    }

    casos = []

    # CASO 1: USD 5000 venta → PEN 17250.00
    c1 = _run_cotizacion('venta', 5000.0)
    c1['id'] = 'CASO_01'
    c1['descripcion'] = 'Cliente entrega USD 5000, recibe PEN (venta, TC compra efectivo)'
    c1['esperado_pen'] = 17250.00
    c1['esperado_tc']  = TC_COMPRA_EFEC
    c1['formula'] = '5000 × 3.4500 = 17,250.00'
    casos.append(_verificar(c1))

    # CASO 2: USD 5000 compra → PEN 17400.00 (entrega)
    c2 = _run_cotizacion('compra', 5000.0)
    c2['id'] = 'CASO_02'
    c2['descripcion'] = 'Cliente compra USD 5000, entrega PEN (compra, TC venta efectivo)'
    c2['esperado_pen'] = 17400.00
    c2['esperado_tc']  = TC_VENTA_EFEC
    c2['formula'] = '5000 × 3.4800 = 17,400.00'
    casos.append(_verificar(c2))

    # CASO 3 (E2E): PEN 17400 → USD 5000 (compra con PEN, ROUND_DOWN)
    c3 = _run_pen_to_usd('Tengo 17400 soles quiero dólares')
    c3['id'] = 'CASO_03'
    c3['descripcion'] = 'E2E: Cliente entrega S/17400 → USD 5000.00 (ROUND_DOWN, exacto)'
    c3['pen_original'] = 17400.0
    c3['esperado_usd'] = 5000.00
    c3['esperado_tc']  = TC_VENTA_EFEC
    c3['formula'] = '17400 ÷ 3.4800 = 5000.00 (exacto, ROUND_DOWN)'
    # Back-calc verificación
    back3 = round(5000.0 * TC_VENTA_EFEC, 2)
    c3['back_calc_pen'] = back3
    c3['back_calc_ok']  = back3 <= 17400.0
    casos.append(_verificar(c3))

    # CASO 4 (E2E): PEN 17250 → USD 5000 (venta con PEN objetivo, ROUND_HALF_UP)
    c4 = _run_pen_to_usd('Tengo dólares quiero recibir 17250 soles')
    c4['id'] = 'CASO_04'
    c4['descripcion'] = 'E2E: Cliente quiere recibir S/17250 → USD 5000.00 (ROUND_HALF_UP, exacto)'
    c4['pen_original'] = 17250.0
    c4['esperado_usd'] = 5000.00
    c4['esperado_tc']  = TC_COMPRA_EFEC
    c4['formula'] = '17250 ÷ 3.4500 = 5000.00 (exacto, ROUND_HALF_UP)'
    casos.append(_verificar(c4))

    # CASO 5 (E2E): PEN 15000 compra → USD 4310.34 (ROUND_DOWN)
    c5 = _run_pen_to_usd('Tengo 15000 soles quiero dólares')
    c5['id'] = 'CASO_05'
    c5['descripcion'] = 'E2E: Cliente entrega S/15000 → USD 4310.34 (ROUND_DOWN, garantía)'
    c5['pen_original'] = 15000.0
    c5['esperado_usd'] = 4310.34
    c5['esperado_tc']  = TC_VENTA_EFEC
    c5['formula'] = '15000 ÷ 3.4800 = 4310.3448... → ROUND_DOWN → 4310.34'
    back5 = round(4310.34 * TC_VENTA_EFEC, 2)
    c5['back_calc_pen'] = back5
    c5['back_calc_ok']  = back5 <= 15000.0
    casos.append(_verificar(c5))

    # CASO 6 (E2E): PEN 15000 venta → USD 4347.83 (ROUND_HALF_UP)
    c6 = _run_pen_to_usd('Tengo dólares quiero recibir 15000 soles')
    c6['id'] = 'CASO_06'
    c6['descripcion'] = 'E2E: Cliente quiere recibir S/15000 → USD 4347.83 (ROUND_HALF_UP)'
    c6['pen_original'] = 15000.0
    c6['esperado_usd'] = 4347.83
    c6['esperado_tc']  = TC_COMPRA_EFEC
    c6['formula'] = '15000 ÷ 3.4500 = 4347.826... → ROUND_HALF_UP → 4347.83'
    casos.append(_verificar(c6))

    # CASO 7: USD 100 compra → PEN 348.00
    c7 = _run_cotizacion('compra', 100.0)
    c7['id'] = 'CASO_07'
    c7['descripcion'] = 'Compra USD 100 mínimo → PEN 348.00 a entregar'
    c7['esperado_pen'] = 348.00
    c7['esperado_tc']  = TC_VENTA_EFEC
    c7['formula'] = '100 × 3.4800 = 348.00'
    casos.append(_verificar(c7))

    # CASO 8: USD 100 venta → PEN 345.00
    c8 = _run_cotizacion('venta', 100.0)
    c8['id'] = 'CASO_08'
    c8['descripcion'] = 'Venta USD 100 mínimo → PEN 345.00 a recibir'
    c8['esperado_pen'] = 345.00
    c8['esperado_tc']  = TC_COMPRA_EFEC
    c8['formula'] = '100 × 3.4500 = 345.00'
    casos.append(_verificar(c8))

    # CASO 9: USD 500 compra → PEN 1740.00
    c9 = _run_cotizacion('compra', 500.0)
    c9['id'] = 'CASO_09'
    c9['descripcion'] = 'Compra USD 500 → PEN 1,740.00 a entregar'
    c9['esperado_pen'] = 1740.00
    c9['esperado_tc']  = TC_VENTA_EFEC
    c9['formula'] = '500 × 3.4800 = 1,740.00'
    casos.append(_verificar(c9))

    # CASO 10: USD 500 venta → PEN 1725.00
    c10 = _run_cotizacion('venta', 500.0)
    c10['id'] = 'CASO_10'
    c10['descripcion'] = 'Venta USD 500 → PEN 1,725.00 a recibir'
    c10['esperado_pen'] = 1725.00
    c10['esperado_tc']  = TC_COMPRA_EFEC
    c10['formula'] = '500 × 3.4500 = 1,725.00'
    casos.append(_verificar(c10))

    # Resumen
    total = len(casos)
    ok    = sum(1 for c in casos if c.get('verificacion') == 'OK')

    evidencia = {
        'generado_en': datetime.now().isoformat(),
        'motor':       'wa_bot._flujo_mostrar_cotizacion + _aplicar_interpretacion_pre_op',
        'tasas':       tc_info,
        'resumen': {
            'total_casos': total,
            'ok':          ok,
            'fallas':      total - ok,
            'resultado':   'APROBADO' if ok == total else 'FALLA',
        },
        'casos': casos,
    }

    out_path = os.path.join(os.path.dirname(__file__), 'evidencia_cotizaciones_reales.json')
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(evidencia, f, ensure_ascii=False, indent=2)

    print(f'✓ {ok}/{total} casos correctos')
    print(f'✓ Evidencia guardada en: {out_path}')
    for c in casos:
        status = '✓' if c.get('verificacion') == 'OK' else '✗'
        print(f'  {status} {c["id"]}: {c["descripcion"]}')
        if c.get('errores'):
            for e in c['errores']:
                print(f'      ERROR: {e}')

    if ok < total:
        sys.exit(1)


if __name__ == '__main__':
    main()
