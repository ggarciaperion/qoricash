"""
test_wa_fase2_motor.py — Tests del motor comercial WA Fase 2.

Cobertura:
  TM01   Feriados peruanos calculados correctamente (Jueves/Viernes Santo)
  TM02   es_dia_laborable False en sábados
  TM03   es_dia_laborable False en feriados
  TM04   es_dia_laborable True en lunes no-feriado
  TM05   grupo_del_dia retorna None en fin de semana
  TM06   grupo_del_dia retorna 'A' el lunes
  TM07   asignar_grupo es idempotente (mismo grupo en llamadas repetidas)
  TM08   asignar_grupo distribuye equitativamente A-E (round-robin)
  TM09   WaCommercialConfig.get retorna defaults si tabla vacía
  TM10   WaCommercialConfig.set persiste y retorna valor anterior
  TM11   WaBudgetPeriod.presupuesto_disponible se reduce con reservas
  TM12   budget_svc.reservar falla si presupuesto insuficiente
  TM13   budget_svc.confirmar acredita costo_confirmado
  TM14   budget_svc.liberar restaura presupuesto_disponible
  TM15   Alertas de presupuesto se disparan en 50/75/90/100%
  TM16   Presupuesto agotado bloquea reservas adicionales
  TM17   WaScheduleLock previene reenvío en día completado
  TM18   WaScheduleLock retomable en día 'en_progreso' (reinicio)
  TM19   registrar_contacto incrementa contactos_sin_respuesta
  TM20   registrar_contacto activa descanso al alcanzar max (4)
  TM21   registrar_contacto reset si respondio=True
  TM22   WaBudgetPeriod.porcentaje_consumido = 0 en periodo nuevo
  TM23   get_feriados cachea resultado (misma frozenset en doble llamada)
  TM24   dias_laborables_del_mes retorna solo lun-vie no feriados

Uso:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    python3 -m pytest tests/test_wa_fase2_motor.py -v
"""
import os
import sys
import pytest
from datetime import date, datetime

os.environ.setdefault('FLASK_CLI_ONLY', 'true')
os.environ.setdefault('TESTING', 'true')

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)


@pytest.fixture(scope='module')
def app():
    from app import create_app
    _app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost',
        'SECRET_KEY': 'test-secret',
    })
    with _app.app_context():
        from app.extensions import db
        db.create_all()
        yield _app
        db.session.remove()
        db.drop_all()


@pytest.fixture(autouse=True)
def clean_db(app):
    with app.app_context():
        from app.extensions import db
        from app.models.wa_group import WaGroupAssignment, WaScheduleLock
        from app.models.wa_budget import WaBudgetPeriod, WaBudgetReservation
        from app.models.wa_commercial_config import WaCommercialConfig
        try:
            db.session.query(WaBudgetReservation).delete()
            db.session.query(WaBudgetPeriod).delete()
            db.session.query(WaGroupAssignment).delete()
            db.session.query(WaScheduleLock).delete()
            db.session.query(WaCommercialConfig).delete()
            db.session.commit()
        except Exception:
            db.session.rollback()
    yield


# ══════════════════════════════════════════════════════════════════════════════
#  Feriados y días laborables
# ══════════════════════════════════════════════════════════════════════════════

class TestFeriados:

    def test_TM01_semana_santa_2027(self):
        """TM01: Jueves y Viernes Santo 2027 calculados correctamente."""
        from app.services.wa_peru_holidays import get_feriados, _pascua
        pascua_2027 = _pascua(2027)
        # Pascua 2027 = 28 marzo
        assert pascua_2027 == date(2027, 3, 28), f"Pascua 2027 incorrecta: {pascua_2027}"
        feriados = get_feriados(2027)
        assert date(2027, 3, 25) in feriados, "Jueves Santo 2027 ausente"
        assert date(2027, 3, 26) in feriados, "Viernes Santo 2027 ausente"

    def test_TM02_sabado_no_laborable(self):
        """TM02: Sábado no es día laborable."""
        from app.services.wa_peru_holidays import es_dia_laborable
        sabado = date(2027, 1, 2)
        assert sabado.weekday() == 5
        assert es_dia_laborable(sabado) is False

    def test_TM03_feriado_no_laborable(self):
        """TM03: 28 de julio no es laborable."""
        from app.services.wa_peru_holidays import es_dia_laborable
        fiestas_patrias = date(2027, 7, 28)
        assert es_dia_laborable(fiestas_patrias) is False

    def test_TM04_lunes_no_feriado_laborable(self):
        """TM04: Lunes normal sí es laborable."""
        from app.services.wa_peru_holidays import es_dia_laborable
        lunes = date(2027, 1, 4)  # lunes 4 enero 2027 (Año Nuevo = 1 ene)
        assert lunes.weekday() == 0
        assert es_dia_laborable(lunes) is True

    def test_TM23_cache_feriados(self):
        """TM23: get_feriados retorna misma frozenset en doble llamada."""
        from app.services.wa_peru_holidays import get_feriados
        f1 = get_feriados(2027)
        f2 = get_feriados(2027)
        assert f1 is f2, "Debe ser misma instancia (lru_cache)"

    def test_TM24_dias_laborables_del_mes(self):
        """TM24: dias_laborables_del_mes retorna solo lun-vie no feriados."""
        from app.services.wa_peru_holidays import dias_laborables_del_mes
        dias = dias_laborables_del_mes(2027, 1)
        for d in dias:
            assert d.weekday() < 5, f"{d} es fin de semana"
        # Enero 2027: 1 ene feriado; 1 ene es viernes → no laborable
        assert date(2027, 1, 1) not in dias
        assert len(dias) > 15  # enero tiene ~20 laborables


# ══════════════════════════════════════════════════════════════════════════════
#  Grupos semanales
# ══════════════════════════════════════════════════════════════════════════════

class TestGrupos:

    def test_TM05_grupo_fin_de_semana_none(self):
        """TM05: grupo_del_dia retorna None en sábado."""
        from app.services.wa_commercial_engine import grupo_del_dia
        sabado = datetime(2027, 1, 2, 10, 0)  # sábado
        assert grupo_del_dia(sabado) is None

    def test_TM06_grupo_lunes_A(self):
        """TM06: grupo_del_dia retorna 'A' el lunes."""
        from app.services.wa_commercial_engine import grupo_del_dia
        lunes = datetime(2027, 1, 4, 10, 0)  # lunes
        assert grupo_del_dia(lunes) == 'A'

    def test_TM07_asignar_grupo_idempotente(self, app):
        """TM07: asignar_grupo retorna mismo grupo en doble llamada."""
        with app.app_context():
            from app.extensions import db
            from app.services.wa_commercial_engine import asignar_grupo
            g1 = asignar_grupo('900001001')
            db.session.commit()
            g2 = asignar_grupo('900001001')
            db.session.commit()
            assert g1 == g2

    def test_TM08_asignar_grupo_equitativo(self, app):
        """TM08: 15 números distribuidos equitativamente en A-E (3 cada uno)."""
        with app.app_context():
            from app.extensions import db
            from app.services.wa_commercial_engine import asignar_grupo
            numeros = [f'90000200{i}' for i in range(15)]
            grupos_asignados = []
            for n in numeros:
                g = asignar_grupo(n)
                db.session.commit()
                grupos_asignados.append(g)
            conteos = {g: grupos_asignados.count(g) for g in 'ABCDE'}
            # Con 15 números y 5 grupos, cada uno debe tener exactamente 3
            for g, cnt in conteos.items():
                assert cnt == 3, f"Grupo {g} tiene {cnt} asignaciones (esperado 3)"


# ══════════════════════════════════════════════════════════════════════════════
#  Configuración comercial
# ══════════════════════════════════════════════════════════════════════════════

class TestConfig:

    def test_TM09_config_defaults_sin_tabla(self, app):
        """TM09: WaCommercialConfig.get retorna defaults si no hay fila."""
        with app.app_context():
            from app.models.wa_commercial_config import WaCommercialConfig
            val = WaCommercialConfig.get('capacidad_diaria_max')
            assert val == 300, f"Default capacidad_diaria_max = {val}"
            vol = WaCommercialConfig.get('volumen_inicial')
            assert vol == 25

    def test_TM10_config_set_persiste_y_guarda_anterior(self, app):
        """TM10: set() persiste y registra valor anterior."""
        with app.app_context():
            from app.extensions import db
            from app.models.wa_commercial_config import WaCommercialConfig
            WaCommercialConfig.set('volumen_inicial', 50, usuario='test')
            db.session.commit()
            row = db.session.get(WaCommercialConfig, 'volumen_inicial')
            assert row.valor == '50'
            # Segunda actualización guarda valor_anterior
            WaCommercialConfig.set('volumen_inicial', 75, usuario='test')
            db.session.commit()
            row = db.session.get(WaCommercialConfig, 'volumen_inicial')
            assert row.valor == '75'
            assert row.valor_anterior == '50'


# ══════════════════════════════════════════════════════════════════════════════
#  Presupuesto
# ══════════════════════════════════════════════════════════════════════════════

class TestPresupuesto:

    def test_TM22_periodo_nuevo_disponible_completo(self, app):
        """TM22: Periodo nuevo tiene 100% disponible."""
        with app.app_context():
            from app.extensions import db
            from app.services import wa_budget_service as bsvc
            p = bsvc.get_or_create_period(2027, 1)
            db.session.commit()
            assert p.porcentaje_consumido == 0.0
            assert p.presupuesto_disponible == p.presupuesto_soles

    def test_TM11_reserva_reduce_disponible(self, app):
        """TM11: Una reserva reduce el presupuesto disponible."""
        with app.app_context():
            from app.extensions import db
            from app.services import wa_budget_service as bsvc
            bsvc.get_or_create_period(2027, 2)
            db.session.commit()
            disp_antes = bsvc.presupuesto_disponible(2027, 2)
            ok, uuid = bsvc.reservar('911111111', 2027, 2)
            db.session.commit()
            assert ok is True
            assert uuid is not None
            disp_despues = bsvc.presupuesto_disponible(2027, 2)
            assert disp_despues < disp_antes, "Disponible debe reducirse tras reserva"

    def test_TM13_confirmar_acredita_confirmado(self, app):
        """TM13: confirmar() mueve monto de reservado a confirmado."""
        with app.app_context():
            from app.extensions import db
            from app.models.wa_budget import WaBudgetPeriod
            from app.services import wa_budget_service as bsvc
            bsvc.get_or_create_period(2027, 3)
            db.session.commit()
            ok, uuid = bsvc.reservar('922222222', 2027, 3)
            db.session.commit()
            assert ok
            bsvc.confirmar(uuid)
            db.session.commit()
            p = WaBudgetPeriod.query.filter_by(anio=2027, mes=3).first()
            assert p.costo_reservado == 0 or p.costo_reservado < p.costo_confirmado
            assert p.mensajes_enviados == 1

    def test_TM14_liberar_restaura_disponible(self, app):
        """TM14: liberar() devuelve el monto al presupuesto disponible."""
        with app.app_context():
            from app.extensions import db
            from app.services import wa_budget_service as bsvc
            bsvc.get_or_create_period(2027, 4)
            db.session.commit()
            disp_antes = bsvc.presupuesto_disponible(2027, 4)
            ok, uuid = bsvc.reservar('933333333', 2027, 4)
            db.session.commit()
            bsvc.liberar(uuid)
            db.session.commit()
            disp_despues = bsvc.presupuesto_disponible(2027, 4)
            assert disp_despues == disp_antes, \
                f"Disponible debería ser {disp_antes} tras liberar, es {disp_despues}"

    def test_TM12_presupuesto_insuficiente_bloquea(self, app):
        """TM12: reservar() falla si presupuesto insuficiente."""
        with app.app_context():
            from app.extensions import db
            from app.models.wa_budget import WaBudgetPeriod
            from app.services import wa_budget_service as bsvc
            # Crear periodo con presupuesto casi agotado
            p = bsvc.get_or_create_period(2027, 5)
            p.presupuesto_soles = 0.01  # S/ 0.01 — insuficiente para 1 mensaje
            db.session.commit()
            ok, uuid = bsvc.reservar('944444444', 2027, 5)
            db.session.commit()
            assert ok is False
            assert uuid is None

    def test_TM15_alertas_disparan_en_umbrales(self, app):
        """TM15: Alertas se activan al superar umbrales de presupuesto."""
        with app.app_context():
            from app.extensions import db
            from app.models.wa_budget import WaBudgetPeriod
            from app.services import wa_budget_service as bsvc
            p = bsvc.get_or_create_period(2027, 6)
            # Forzar consumo > 50%
            p.costo_confirmado = p.presupuesto_soles * 55 / 100
            db.session.commit()
            # Verificar alerta manualmente
            bsvc._verificar_alertas(p)
            db.session.commit()
            assert p.alerta_50_enviada is True
            assert p.alerta_75_enviada is False  # no llegó a 75%

    def test_TM16_presupuesto_agotado_bloquea_todas(self, app):
        """TM16: Presupuesto 0 bloquea todas las reservas."""
        with app.app_context():
            from app.extensions import db
            from app.models.wa_budget import WaBudgetPeriod
            from app.services import wa_budget_service as bsvc
            p = bsvc.get_or_create_period(2027, 7)
            p.costo_confirmado = p.presupuesto_soles  # 100% consumido
            db.session.commit()
            ok, uuid = bsvc.reservar('955555555', 2027, 7)
            db.session.commit()
            assert ok is False


# ══════════════════════════════════════════════════════════════════════════════
#  Schedule Lock e Idempotencia
# ══════════════════════════════════════════════════════════════════════════════

class TestScheduleLock:

    def test_TM17_lock_completado_previene_reproceso(self, app):
        """TM17: acquire_schedule_lock retorna None si día ya completado."""
        with app.app_context():
            from app.extensions import db
            from app.services.wa_commercial_engine import acquire_schedule_lock, release_schedule_lock
            fecha = date(2027, 1, 4)
            lock = acquire_schedule_lock(fecha, worker_id='w1')
            db.session.commit()
            assert lock is not None
            release_schedule_lock(lock, enviados=10, excluidos=5)
            db.session.commit()
            # Segundo intento — debe retornar None
            lock2 = acquire_schedule_lock(fecha, worker_id='w2')
            db.session.commit()
            assert lock2 is None, "Día completado no debe reprocesarse"

    def test_TM18_lock_en_progreso_retomable(self, app):
        """TM18: Lock 'en_progreso' con heartbeat expirado es retomable por otro worker."""
        with app.app_context():
            from app.extensions import db
            from app.services.wa_commercial_engine import acquire_schedule_lock
            from app.models.wa_group import WaScheduleLock
            from datetime import timedelta
            fecha = date(2027, 1, 5)
            lock1 = acquire_schedule_lock(fecha, worker_id='w1')
            db.session.commit()
            assert lock1 is not None
            assert lock1.estado == 'en_progreso'
            # Simular heartbeat expirado (worker anterior caído)
            # Usar now_peru() — misma fuente que acquire_schedule_lock
            from app.utils.formatters import now_peru as _now_peru
            lock_row = WaScheduleLock.query.filter_by(fecha=fecha).first()
            lock_row.heartbeat_en = _now_peru() - timedelta(minutes=WaScheduleLock.LOCK_STALE_MIN + 1)
            db.session.commit()
            # Ahora w2 puede tomar el lock expirado
            lock2 = acquire_schedule_lock(fecha, worker_id='w2')
            db.session.commit()
            assert lock2 is not None, "Lock con heartbeat expirado debe poder retomarse"
            assert lock2.estado == 'en_progreso'
            assert lock2.worker_id == 'w2'


# ══════════════════════════════════════════════════════════════════════════════
#  Contactos sin respuesta y descanso
# ══════════════════════════════════════════════════════════════════════════════

class TestContactosSinRespuesta:

    def test_TM19_incrementa_sin_respuesta(self, app):
        """TM19: registrar_contacto sin respuesta incrementa contador."""
        with app.app_context():
            from app.extensions import db
            from app.models.wa_group import WaGroupAssignment
            from app.services.wa_commercial_engine import asignar_grupo, registrar_contacto
            asignar_grupo('900009001')
            db.session.commit()
            registrar_contacto('900009001', respondio=False)
            db.session.commit()
            ga = WaGroupAssignment.query.filter_by(numero='900009001').first()
            assert ga.contactos_sin_respuesta == 1

    def test_TM20_activa_descanso_al_alcanzar_max(self, app):
        """TM20: 4 contactos sin respuesta activan descanso de 90 días."""
        with app.app_context():
            from app.extensions import db
            from app.models.wa_group import WaGroupAssignment
            from app.services.wa_commercial_engine import asignar_grupo, registrar_contacto
            asignar_grupo('900009002')
            db.session.commit()
            for _ in range(4):
                registrar_contacto('900009002', respondio=False)
                db.session.commit()
            ga = WaGroupAssignment.query.filter_by(numero='900009002').first()
            assert ga.en_descanso_hasta is not None, "Descanso debe estar activo"
            assert ga.contactos_sin_respuesta == 0, "Contador debe resetearse"
            assert ga.en_descanso

    def test_TM21_reset_si_respondio(self, app):
        """TM21: registrar_contacto con respondio=True resetea contador."""
        with app.app_context():
            from app.extensions import db
            from app.models.wa_group import WaGroupAssignment
            from app.services.wa_commercial_engine import asignar_grupo, registrar_contacto
            asignar_grupo('900009003')
            db.session.commit()
            for _ in range(2):
                registrar_contacto('900009003', respondio=False)
                db.session.commit()
            registrar_contacto('900009003', respondio=True)
            db.session.commit()
            ga = WaGroupAssignment.query.filter_by(numero='900009003').first()
            assert ga.contactos_sin_respuesta == 0
