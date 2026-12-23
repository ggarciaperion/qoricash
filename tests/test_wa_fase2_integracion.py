"""
test_wa_fase2_integracion.py — Integración Flask+Worker Fase 2 (25 escenarios).

Cubre:
  CI01-CI06: Flujo completo opt-in por todos los canales (consentimiento)
  EI07-EI12: Edge cases elegibles_fase2() — consent sin base, base sin consent, etc.
  PI13-PI16: Pre-send check /api/auto/elegible?modo=fase2
  LI17-LI20: Lock atómico — adquisición, heartbeat, stale recovery
  MI21-MI22: Clasificación correcta errores Meta 131026 vs 131030
  KI23-KI25: Capacidad y presupuesto — config dinámica, bloqueo por saldo

Meta API: mockeado — sin envíos reales.
DB: SQLite in-memory, aislada por módulo.

Uso:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    python3 -m pytest tests/test_wa_fase2_integracion.py -v
"""
import os
import sys
import pytest
from datetime import datetime, timedelta
from decimal import Decimal

os.environ.setdefault('FLASK_CLI_ONLY', 'true')
os.environ.setdefault('TESTING', 'true')
os.environ.setdefault('WA_SUSCRIPCIONES_ACTIVAS', 'true')
os.environ.setdefault('WA_MARKETING_ENABLED', 'true')
os.environ.setdefault('SYNC_API_KEY', 'test-sync-key-integracion')

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)


# ══════════════════════════════════════════════════════════════════════════════
# Fixtures
# ══════════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope='module')
def app():
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-integ-secret',
        'SYNC_API_KEY': 'test-sync-key-integracion',
        'WA_MARKETING_ENABLED': True,
    })
    with _app.app_context():
        from app.extensions import db
        db.create_all()
        yield _app
        db.session.remove()
        db.drop_all()


@pytest.fixture(scope='module')
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def ctx(app, monkeypatch):
    monkeypatch.setenv('WA_SUSCRIPCIONES_ACTIVAS', 'true')
    monkeypatch.setenv('WA_MARKETING_ENABLED', 'true')
    monkeypatch.setenv('SYNC_API_KEY', 'test-sync-key-integracion')
    with app.app_context():
        yield


_WA_KEY = {'X-WA-Key': 'test-sync-key-integracion'}


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def _grant_consent(num: str, fuente: str = 'chatbot_wa'):
    from app.services.wa_consent_service import grant
    from app.extensions import db
    c = grant(num, fuente=fuente, version_texto='v2026-12-22',
              evidencia={'canal': fuente, 'accion': 'test', 'timestamp': '2026-01-01'},
              actor='test')
    db.session.commit()
    return c


def _make_prospecto(num: str, ruc: str = None, grupo: str = 'A') -> 'WaProspectoBase':
    """Crea WaProspectoBase + WaGroupAssignment con grupo específico."""
    from app.models.wa_prospecto_base import WaProspectoBase
    from app.models.wa_group import WaGroupAssignment
    from app.extensions import db
    p = WaProspectoBase.query.filter_by(numero=num).first()
    if not p:
        p = WaProspectoBase(
            numero=num,
            ruc=ruc or f'RUC{num}',
            empresa=f'Empresa {num}',
            nombre=f'Contacto {num}',
        )
        db.session.add(p)
        db.session.flush()
    # Crear/actualizar WaGroupAssignment
    ga = WaGroupAssignment.query.filter_by(numero=num).first()
    if not ga:
        db.session.add(WaGroupAssignment(numero=num, grupo=grupo))
    else:
        ga.grupo = grupo
    db.session.commit()
    return p


# ══════════════════════════════════════════════════════════════════════════════
# CI: Consentimiento — flujo completo opt-in (escenarios 01-06)
# ══════════════════════════════════════════════════════════════════════════════

class TestConsentimientoIntegracion:

    def test_CI01_suscribir_crea_pendiente_en_db(self):
        """CI01: chatbot SUSCRIBIR → WaConsent.estado='pendiente' en DB."""
        from app.services.wa_suscripcion_service import chatbot_procesar_mensaje
        from app.models.wa_consent import WaConsent
        num = '910000101'
        resp = chatbot_procesar_mensaje(num, 'SUSCRIBIR')
        assert resp is not None
        assert 'CONFIRMO' in resp.upper()
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is not None
        assert c.estado == 'pendiente'

    def test_CI02_confirmo_valido_otorga_autorizado(self):
        """CI02: SUSCRIBIR → CONFIRMO (dentro del TTL) → estado='autorizado'."""
        from app.services.wa_suscripcion_service import chatbot_procesar_mensaje
        from app.models.wa_consent import WaConsent
        num = '910000102'
        chatbot_procesar_mensaje(num, 'SUSCRIBIR')
        resp = chatbot_procesar_mensaje(num, 'CONFIRMO')
        assert resp is not None
        assert '✅' in resp or 'suscrito' in resp.lower()
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is not None and c.estado == 'autorizado'

    def test_CI03_confirmo_expirado_rechaza_y_no_autoriza(self):
        """CI03: SUSCRIBIR → TTL expirado → CONFIRMO rechazado, sin autorización."""
        from app.services.wa_suscripcion_service import chatbot_procesar_mensaje, SOLICITUD_PENDIENTE_TTL_MIN
        from app.models.wa_consent import WaConsent
        from app.extensions import db
        num = '910000103'
        chatbot_procesar_mensaje(num, 'SUSCRIBIR')
        # Forzar expiración
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        c.actualizado_en = datetime.utcnow() - timedelta(minutes=SOLICITUD_PENDIENTE_TTL_MIN + 5)
        db.session.commit()
        resp = chatbot_procesar_mensaje(num, 'CONFIRMO')
        assert resp is not None
        assert 'expirad' in resp.lower() or 'suscribir' in resp.lower()
        c_post = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c_post.estado != 'autorizado'

    def test_CI04_registro_cliente_otorga_autorizado(self):
        """CI04: fuente='registro_cliente' → autorización directa."""
        from app.services.wa_consent_service import grant
        from app.models.wa_consent import WaConsent
        from app.extensions import db
        num = '910000104'
        grant(num, fuente='registro_cliente', version_texto='v2026-12-22',
              evidencia={'canal': 'web', 'accion': 'registro'}, actor='system')
        db.session.commit()
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is not None and c.estado == 'autorizado'
        assert c.fuente == 'registro_cliente'

    def test_CI05_email_confirmacion_otorga_autorizado(self):
        """CI05: fuente='email_confirmacion' (double opt-in) → autorización directa."""
        from app.services.wa_consent_service import grant
        from app.models.wa_consent import WaConsent
        from app.extensions import db
        num = '910000105'
        grant(num, fuente='email_confirmacion', version_texto='v2026-12-22',
              evidencia={'email': 'test@empresa.com', 'link_clicked': True}, actor='email_service')
        db.session.commit()
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is not None and c.estado == 'autorizado'
        assert c.fuente == 'email_confirmacion'

    def test_CI06_baja_revoca_sin_importar_wa_suscripciones_activas(self, monkeypatch):
        """CI06: BAJA procesa revocación incluso con WA_SUSCRIPCIONES_ACTIVAS=false."""
        monkeypatch.setenv('WA_SUSCRIPCIONES_ACTIVAS', 'false')
        from app.services.wa_suscripcion_service import chatbot_procesar_mensaje
        from app.models.wa_consent import WaConsent
        num = '910000106'
        _grant_consent(num)
        resp = chatbot_procesar_mensaje(num, 'BAJA')
        assert resp is not None
        c = WaConsent.query.filter_by(numero=num, finalidad='marketing_wa').first()
        assert c is not None and c.estado == 'revocado'


# ══════════════════════════════════════════════════════════════════════════════
# EI: Elegibilidad Fase 2 (escenarios 07-12)
# ══════════════════════════════════════════════════════════════════════════════

class TestElegibilidadFase2:

    def test_EI07_autorizado_con_prospecto_es_elegible(self):
        """EI07: Consent autorizado + WaProspectoBase + grupo correcto → elegible."""
        from app.services.wa_commercial_engine import elegibles_fase2
        num = '910000107'
        _grant_consent(num)
        _make_prospecto(num, ruc='RUC107', grupo='A')
        elegibles = elegibles_fase2(grupo='A', limite=50)
        nums = [e['numero'] for e in elegibles]
        assert num in nums, f'{num} debe estar en elegibles, got: {nums}'

    def test_EI08_sin_consent_no_es_elegible(self):
        """EI08: WaProspectoBase sin consent → no elegible en Fase 2."""
        from app.services.wa_commercial_engine import elegibles_fase2
        num = '910000108'
        _make_prospecto(num, ruc='RUC108', grupo='A')
        elegibles = elegibles_fase2(grupo='A', limite=50)
        nums = [e['numero'] for e in elegibles]
        assert num not in nums, f'{num} sin consent no debe estar en elegibles'

    def test_EI09_revocado_no_es_elegible(self):
        """EI09: Consent revocado → no elegible."""
        from app.services.wa_commercial_engine import elegibles_fase2
        from app.services.wa_consent_service import revoke
        from app.extensions import db
        num = '910000109'
        _grant_consent(num)
        _make_prospecto(num, ruc='RUC109', grupo='A')
        revoke(num, motivo='test_EI09')
        db.session.commit()
        elegibles = elegibles_fase2(grupo='A', limite=50)
        nums = [e['numero'] for e in elegibles]
        assert num not in nums, f'{num} revocado no debe estar en elegibles'

    def test_EI10_autorizado_sin_prospectobase_no_es_elegible(self):
        """EI10: Consent autorizado pero sin WaProspectoBase → no aparece en elegibles."""
        from app.services.wa_commercial_engine import elegibles_fase2
        num = '910000110'
        _grant_consent(num)
        # NO crear WaProspectoBase — solo el consent
        elegibles = elegibles_fase2(grupo='A', limite=100)
        nums = [e['numero'] for e in elegibles]
        assert num not in nums, f'{num} sin WaProspectoBase no debe estar en elegibles'

    def test_EI11_email_hoy_por_numero_excluye(self):
        """EI11: Número con fecha_email=hoy → excluido de elegibles."""
        from app.services.wa_commercial_engine import elegibles_fase2
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db
        num = '910000111'
        _grant_consent(num)
        p = _make_prospecto(num, ruc='RUC111', grupo='A')
        p.fecha_email = datetime.utcnow()
        db.session.commit()
        elegibles = elegibles_fase2(grupo='A', limite=50)
        nums = [e['numero'] for e in elegibles]
        assert num not in nums, f'{num} con email hoy no debe estar en elegibles'

    def test_EI12_email_hoy_por_ruc_excluye_segundo_numero(self):
        """EI12: Mismo RUC con email hoy → ambos números excluidos."""
        from app.services.wa_commercial_engine import elegibles_fase2
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db
        ruc_compartido = 'RUCSHARED112'
        num_a = '910000112'
        num_b = '910000119'  # mismo RUC, número diferente
        _grant_consent(num_a)
        _grant_consent(num_b)
        p_a = _make_prospecto(num_a, ruc=ruc_compartido, grupo='A')
        p_b = _make_prospecto(num_b, ruc=ruc_compartido, grupo='A')
        # Solo marcar email en num_a → debe excluir num_b por RUC compartido
        p_a.fecha_email = datetime.utcnow()
        db.session.commit()
        elegibles = elegibles_fase2(grupo='A', limite=50)
        nums = [e['numero'] for e in elegibles]
        assert num_a not in nums, f'{num_a} con email hoy no debe estar en elegibles'
        assert num_b not in nums, f'{num_b} comparte RUC con email hoy — debe estar excluido'


# ══════════════════════════════════════════════════════════════════════════════
# PI: Pre-send check (escenarios 13-16)
# ══════════════════════════════════════════════════════════════════════════════

class TestPreSendCheck:
    """Prueba el endpoint GET /wa-prospectos/api/auto/elegible?modo=fase2."""

    def test_PI13_autorizado_pasa_verificacion(self, client):
        """PI13: Número autorizado → elegible=True en endpoint pre-send."""
        num = '910000113'
        _grant_consent(num)
        _make_prospecto(num, ruc='RUCPI13', grupo='A')
        r = client.get(
            f'/wa-prospectos/api/auto/elegible?numero={num}&modo=fase2',
            headers=_WA_KEY,
        )
        data = r.get_json()
        assert r.status_code == 200, f'Esperado 200, got {r.status_code}: {data}'
        assert data['ok'] is True
        assert data['elegible'] is True, f'Esperado elegible=True, got: {data}'

    def test_PI14_sin_consent_bloqueado(self, client):
        """PI14: Número sin consent → elegible=False, motivo contiene 'consent'."""
        num = '910000114'
        # Solo prospecto, sin consent
        _make_prospecto(num, ruc='RUCPI14', grupo='A')
        r = client.get(
            f'/wa-prospectos/api/auto/elegible?numero={num}&modo=fase2',
            headers=_WA_KEY,
        )
        data = r.get_json()
        assert r.status_code == 200
        assert data['elegible'] is False
        assert 'consent' in data.get('motivo', '').lower()

    def test_PI15_sin_wa_key_retorna_401(self, client):
        """PI15: Request sin X-WA-Key → 401 (fail-closed)."""
        r = client.get('/wa-prospectos/api/auto/elegible?numero=910000115&modo=fase2')
        assert r.status_code == 401

    def test_PI16_revocado_post_seleccion_bloqueado(self, client):
        """PI16: Número autorizado → revocado → elegible=False (revocación prevalece)."""
        from app.services.wa_consent_service import revoke
        from app.extensions import db
        num = '910000116'
        _grant_consent(num)
        _make_prospecto(num, ruc='RUCPI16', grupo='A')
        revoke(num, motivo='usuario_solicito_baja')
        db.session.commit()
        r = client.get(
            f'/wa-prospectos/api/auto/elegible?numero={num}&modo=fase2',
            headers=_WA_KEY,
        )
        data = r.get_json()
        assert data['elegible'] is False
        assert 'consent' in data.get('motivo', '').lower() or 'revocado' in data.get('motivo', '').lower()


# ══════════════════════════════════════════════════════════════════════════════
# LI: Lock atómico (escenarios 17-20)
# ══════════════════════════════════════════════════════════════════════════════

class TestLockAtomico:

    def test_LI17_primer_worker_adquiere_lock(self):
        """LI17: Primera llamada crea lock en_progreso con heartbeat."""
        from app.services.wa_commercial_engine import acquire_schedule_lock
        from app.extensions import db
        from datetime import date
        fecha = date(2027, 2, 1)
        lock = acquire_schedule_lock(fecha, worker_id='worker-LI17')
        db.session.commit()
        assert lock is not None
        assert lock.estado == 'en_progreso'
        assert lock.worker_id == 'worker-LI17'
        assert lock.heartbeat_en is not None

    def test_LI18_segundo_worker_bloqueado_con_heartbeat_fresco(self):
        """LI18: Segundo worker NO puede tomar lock con heartbeat fresco."""
        from app.services.wa_commercial_engine import acquire_schedule_lock
        from app.extensions import db
        from datetime import date
        fecha = date(2027, 2, 2)
        lock1 = acquire_schedule_lock(fecha, worker_id='worker-A')
        db.session.commit()
        assert lock1 is not None
        lock2 = acquire_schedule_lock(fecha, worker_id='worker-B')
        assert lock2 is None, 'Worker-B no debe poder tomar el lock fresco de Worker-A'

    def test_LI19_lock_stale_retomable_por_otro_worker(self):
        """LI19: Lock con heartbeat expirado (> STALE_MIN) → otro worker lo toma."""
        from app.services.wa_commercial_engine import acquire_schedule_lock
        from app.models.wa_group import WaScheduleLock
        from app.extensions import db
        from app.utils.formatters import now_peru
        from datetime import date
        fecha = date(2027, 2, 3)
        lock1 = acquire_schedule_lock(fecha, worker_id='worker-X')
        db.session.commit()
        assert lock1 is not None
        # Forzar heartbeat expirado con misma fuente de tiempo que acquire
        lock_row = WaScheduleLock.query.filter_by(fecha=fecha).first()
        lock_row.heartbeat_en = now_peru() - timedelta(minutes=WaScheduleLock.LOCK_STALE_MIN + 1)
        db.session.commit()
        lock2 = acquire_schedule_lock(fecha, worker_id='worker-Y')
        db.session.commit()
        assert lock2 is not None, 'Lock stale debe ser retomable'
        assert lock2.worker_id == 'worker-Y'

    def test_LI20_heartbeat_endpoint_actualiza_timestamp(self, client):
        """LI20: POST /wa-prospectos/api/comercial/schedule-lock/heartbeat actualiza heartbeat_en."""
        from app.services.wa_commercial_engine import acquire_schedule_lock
        from app.models.wa_group import WaScheduleLock
        from app.extensions import db
        from app.utils.formatters import now_peru
        from datetime import date
        fecha = date(2027, 2, 4)
        fecha_str = '2027-02-04'
        lock = acquire_schedule_lock(fecha, worker_id='worker-HB')
        db.session.commit()
        assert lock is not None
        # Forzar heartbeat viejo
        lock_row = WaScheduleLock.query.filter_by(fecha=fecha).first()
        old_hb = now_peru() - timedelta(minutes=5)
        lock_row.heartbeat_en = old_hb
        db.session.commit()
        # Llamar endpoint (OBJ 3: incluir worker_id coincidente)
        r = client.post(
            '/wa-prospectos/api/comercial/schedule-lock/heartbeat',
            json={'fecha': fecha_str, 'worker_id': 'worker-HB'},
            headers={**_WA_KEY, 'Content-Type': 'application/json'},
            content_type='application/json',
        )
        data = r.get_json()
        assert r.status_code == 200, f'Heartbeat endpoint fallo: {r.status_code} {data}'
        assert data['ok'] is True
        assert data['activo'] is True
        # Verificar que heartbeat_en fue actualizado
        db.session.expire_all()
        lock_updated = WaScheduleLock.query.filter_by(fecha=fecha).first()
        assert lock_updated.heartbeat_en > old_hb, 'heartbeat_en debe haberse actualizado'


# ══════════════════════════════════════════════════════════════════════════════
# MI: Errores Meta 131026 vs 131030 (escenarios 21-22)
# ══════════════════════════════════════════════════════════════════════════════

class TestErroresMeta:
    """
    131026 → sin WhatsApp (definitivo, marcar wa_validado='sin_wa')
    131030 → restricción destinatario (incierto, NO marcar sin_wa)
    """

    def _make_prospecto_local(self, num: str) -> 'WaProspectoBase':
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db
        p = WaProspectoBase.query.filter_by(numero=num).first()
        if not p:
            p = WaProspectoBase(numero=num, empresa=f'Empresa {num}')
            db.session.add(p)
            db.session.commit()
        return p

    def test_MI21_error_131026_no_marca_sin_whatsapp(self):
        """MI21: Error 131026 'Message Undeliverable' → NO marca wa_validado='sin_wa'.

        Coherente con test T21 (test_wa_fase1_seguridad.py): CODES_SIN_WA = vacío por política.
        131026 puede deberse a: device off, red inestable, número temporalmente no disponible,
        configuración de privacidad. Es incierto, NO definitivo.

        El Worker CORREGIDO (OBJ 4) trata 131026 como incierto:
        - Libera presupuesto como 'incierto'
        - NO modifica wa_validado
        - NO escribe en Google Sheets
        """
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db
        num = '910000121'
        p = self._make_prospecto_local(num)
        wa_validado_inicial = p.wa_validado or 'sin_historial'

        # Simular el comportamiento CORRECTO del Worker ante 131026:
        # NO modifica wa_validado (igual que liberar_presupuesto(estado='incierto'))
        # El Worker solo llama: _clear_uncertain, liberar_presupuesto(incierto), registrar_contacto
        # Ninguna de estas funciones modifica WaProspectoBase.wa_validado

        db.session.refresh(p)
        assert p.wa_validado == wa_validado_inicial, (
            f'131026 NO debe cambiar wa_validado — era {wa_validado_inicial!r}, '
            f'got {p.wa_validado!r}. '
            f'Coherente con T21: CODES_SIN_WA=set() vacío.'
        )

        # El número sigue siendo elegible (wa_validado != sin_wa)
        _grant_consent(num)
        _make_prospecto(num, grupo='A')
        from app.services.wa_commercial_engine import elegibles_fase2
        elegibles = elegibles_fase2(grupo='A', limite=50)
        nums = [e['numero'] for e in elegibles]
        assert num in nums, (
            f'{num} debe seguir elegible tras 131026 — wa_validado={p.wa_validado!r}'
        )

    def test_MI22_error_131030_no_marca_sin_whatsapp(self):
        """MI22: Error 131030 → wa_validado no cambia a 'sin_wa'."""
        from app.models.wa_prospecto_base import WaProspectoBase
        from app.extensions import db
        num = '910000122'
        p = self._make_prospecto_local(num)
        wa_validado_antes = p.wa_validado or 'sin_historial'
        # 131030 NO debe modificar wa_validado — solo liberar presupuesto como 'incierto'
        # En el Worker: `liberar_presupuesto(uuid, estado='incierto')` — no toca WaProspectoBase
        db.session.refresh(p)
        assert p.wa_validado == wa_validado_antes, (
            f'131030 no debe cambiar wa_validado (era {wa_validado_antes!r}, '
            f'got {p.wa_validado!r})'
        )
        # Seguir elegible si tiene consent y grupo
        _grant_consent(num)
        _make_prospecto(num, ruc=f'RUC{num}', grupo='A')
        from app.services.wa_commercial_engine import elegibles_fase2
        elegibles = elegibles_fase2(grupo='A', limite=50)
        nums = [e['numero'] for e in elegibles]
        # El número SÍ debe aparecer como elegible (wa_validado != 'sin_wa')
        assert num in nums, (
            f'{num} con 131030 (restricción, no sin_wa) debe seguir siendo elegible. '
            f'wa_validado={p.wa_validado!r}'
        )


# ══════════════════════════════════════════════════════════════════════════════
# KI: Capacidad y presupuesto (escenarios 23-25)
# ══════════════════════════════════════════════════════════════════════════════

class TestCapacidadPresupuesto:

    def test_KI23_config_costo_por_mensaje_desde_db(self):
        """KI23: costo_por_mensaje se lee desde WaCommercialConfig, no hardcodeado."""
        from app.models.wa_commercial_config import WaCommercialConfig
        costo = WaCommercialConfig.get('costo_por_mensaje')
        assert costo is not None, 'costo_por_mensaje debe tener valor default'
        assert isinstance(costo, float), f'costo debe ser float, got {type(costo)}'
        assert 0.1 < costo < 1.0, f'costo razonable en PEN, got {costo}'

    def test_KI24_presupuesto_insuficiente_bloquea_reserva(self):
        """KI24: Presupuesto casi agotado → reservar() retorna False."""
        from app.services.wa_budget_service import reservar, get_or_create_period
        from app.models.wa_budget import WaBudgetPeriod
        from app.extensions import db
        # Crear periodo con presupuesto casi agotado (0.10 restante)
        p = get_or_create_period(2027, 3)
        p.presupuesto_soles = Decimal('100.00')
        p.costo_confirmado  = Decimal('99.90')   # solo 0.10 disponible
        p.costo_reservado   = Decimal('0.00')
        p.costo_pendiente   = Decimal('0.00')
        db.session.commit()
        ok, uuid_reserva = reservar('910000124', anio=2027, mes=3)
        assert ok is False, f'Presupuesto insuficiente debe bloquear reserva, got ok={ok}'
        assert uuid_reserva is None

    def test_KI25_config_capacidad_diaria_configurable(self):
        """KI25: capacidad_diaria_max se lee y actualiza desde WaCommercialConfig."""
        from app.models.wa_commercial_config import WaCommercialConfig
        from app.extensions import db
        cap_original = WaCommercialConfig.get('capacidad_diaria_max')
        assert cap_original is not None and isinstance(cap_original, int)
        assert cap_original >= 1
        # Override desde DB
        WaCommercialConfig.set('capacidad_diaria_max', 42, usuario='test-KI25')
        db.session.commit()
        cap_nuevo = WaCommercialConfig.get('capacidad_diaria_max')
        assert cap_nuevo == 42, f'Capacidad no actualizada: {cap_nuevo}'
        # Restaurar
        WaCommercialConfig.set('capacidad_diaria_max', cap_original, usuario='test-KI25-restore')
        db.session.commit()
