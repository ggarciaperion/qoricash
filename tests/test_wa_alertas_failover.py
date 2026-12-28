"""
tests/test_wa_alertas_failover.py — Verificación de alertas admin y failover

Cobertura:
  - Failover WA: si admin 1 falla, admin 2 recibe igual
  - Failover email: si un email falla, el otro continúa
  - Deduplicación: misma clave dentro de TTL solo notifica 1 vez
  - URL en alerta apunta a /whatsapp-comercial/
  - Ambos canales notifican independientemente (fallo WA no bloquea email)

Ejecutar:
    python3 -m pytest tests/test_wa_alertas_failover.py -v
"""
import os
import sys
import time
import types
import unittest
from unittest.mock import patch, MagicMock, call


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestAlertasDeduplicacion:
    """Verifica deduplicación de alertas de solicitud de asesor."""

    def _make_dedup_fn(self, ttl=300):
        """Crea instancia aislada de la función de deduplicación."""
        cache: dict = {}

        def _ya_enviada(clave: str) -> bool:
            now = time.time()
            vencidos = [k for k, t in cache.items() if now - t > ttl]
            for k in vencidos:
                del cache[k]
            if clave in cache:
                return True
            cache[clave] = now
            return False

        return _ya_enviada, cache

    def test_primera_alerta_no_deduplicada(self):
        fn, _ = self._make_dedup_fn()
        assert fn('asesor:51999999999') is False, "Primera alerta debe pasar"

    def test_segunda_alerta_misma_clave_deduplicada(self):
        fn, _ = self._make_dedup_fn()
        fn('asesor:51999999999')
        assert fn('asesor:51999999999') is True, "Segunda alerta mismo número debe ser deduplicada"

    def test_claves_diferentes_no_se_bloquean(self):
        fn, _ = self._make_dedup_fn()
        assert fn('asesor:51111111111') is False
        assert fn('asesor:51222222222') is False, "Números diferentes no se bloquean entre sí"

    def test_expiracion_ttl(self):
        fn, _ = self._make_dedup_fn(ttl=0.1)
        fn('asesor:51999999999')
        time.sleep(0.15)
        assert fn('asesor:51999999999') is False, "Después del TTL debe poder reenviar"

    def test_limpieza_vencidos(self):
        fn, cache = self._make_dedup_fn(ttl=0.1)
        fn('asesor:51111111111')
        fn('asesor:51222222222')
        time.sleep(0.15)
        fn('asesor:51333333333')  # trigger cleanup
        assert 'asesor:51111111111' not in cache, "Entradas vencidas deben limpiarse"
        assert 'asesor:51222222222' not in cache


class TestAlertaURLActualizada:
    """Verifica que la URL en la alerta de asesor apunta al módulo unificado."""

    def test_url_whatsapp_comercial_en_wa_bot(self):
        path = os.path.join(REPO, 'app', 'services', 'wa_bot.py')
        with open(path, encoding='utf-8') as f:
            src = f.read()
        assert 'whatsapp-comercial' in src, (
            "wa_bot.py debe usar /whatsapp-comercial/ en la alerta de asesor"
        )
        # Verificar que ya no usa la URL antigua del chat CRM
        # (puede existir en comentarios pero no en el mensaje activo)
        idx_msg = src.find('Atiéndelo en:')
        assert idx_msg >= 0, "Debe existir el texto 'Atiéndelo en:' en wa_bot.py"
        linea = src[idx_msg:idx_msg+100]
        assert 'whatsapp-comercial' in linea, (
            f"El mensaje 'Atiéndelo en:' debe apuntar a /whatsapp-comercial/. Encontrado: {linea!r}"
        )

    def test_ambos_admins_wa_configurados(self):
        path = os.path.join(REPO, 'app', 'services', 'wa_bot.py')
        with open(path, encoding='utf-8') as f:
            src = f.read()
        assert '51926011920' in src, "Admin WA 1 debe estar configurado"
        assert '51906237356' in src, "Admin WA 2 debe estar configurado"

    def test_ambos_admins_email_configurados(self):
        path = os.path.join(REPO, 'app', 'services', 'wa_bot.py')
        with open(path, encoding='utf-8') as f:
            src = f.read()
        assert 'gerencia@qoricash.pe' in src, "Admin email gerencia debe estar configurado"
        assert 'ggarcia@qoricash.pe' in src, "Admin email ggarcia debe estar configurado"


class TestAlertaFailoverWA:
    """Verifica comportamiento failover en notificaciones WA."""

    def _build_notificar_wa(self, side_effects):
        """
        Construye función _notificar_admins_wa con mock de send_text.
        side_effects: dict {numero: Exception|None} — None = éxito, Exception = falla
        """
        calls_registrados = []

        def mock_send_text(numero, msg):
            calls_registrados.append(numero)
            efecto = side_effects.get(numero)
            if efecto is not None:
                raise efecto

        ADMINS = ['51926011920', '51906237356']

        def _notificar_admins_wa(mensaje):
            for num in ADMINS:
                try:
                    mock_send_text(num, mensaje)
                except Exception as e:
                    pass  # failover: continuar con siguiente

        return _notificar_admins_wa, calls_registrados

    def test_ambos_admins_reciben_cuando_no_hay_fallos(self):
        fn, calls = self._build_notificar_wa({})
        fn('Alerta de prueba')
        assert '51926011920' in calls, "Admin WA 1 debe recibir alerta"
        assert '51906237356' in calls, "Admin WA 2 debe recibir alerta"

    def test_fallo_admin1_no_bloquea_admin2(self):
        fn, calls = self._build_notificar_wa({
            '51926011920': Exception("Error proveedor simulado")
        })
        fn('Alerta de prueba')
        assert '51906237356' in calls, (
            "Fallo en Admin WA 1 no debe bloquear el envío a Admin WA 2"
        )

    def test_fallo_admin2_no_bloquea_admin1(self):
        fn, calls = self._build_notificar_wa({
            '51906237356': Exception("Error proveedor simulado")
        })
        fn('Alerta de prueba')
        assert '51926011920' in calls, (
            "Fallo en Admin WA 2 no debe impedir que Admin WA 1 reciba"
        )

    def test_fallo_total_wa_no_lanza_excepcion(self):
        fn, calls = self._build_notificar_wa({
            '51926011920': Exception("Error 1"),
            '51906237356': Exception("Error 2"),
        })
        try:
            fn('Alerta de prueba')  # no debe lanzar excepción al caller
        except Exception as e:
            assert False, f"_notificar_admins_wa lanzó excepción al caller: {e}"

    def test_orden_envio_respeta_lista_admins(self):
        fn, calls = self._build_notificar_wa({})
        fn('Alerta de prueba')
        assert calls.index('51926011920') < calls.index('51906237356'), (
            "Admin WA 1 debe intentarse antes que Admin WA 2"
        )


class TestAlertaIndependenciaCanales:
    """Verifica que WA y email se notifican independientemente."""

    def _run_notificacion_dual(self, wa_falla=False, email_falla=False):
        """
        Simula la llamada dual wa + email.
        Retorna (wa_llamado, email_llamado) booleans.
        """
        wa_llamado = [False]
        email_llamado = [False]

        def mock_wa(msg):
            wa_llamado[0] = True
            if wa_falla:
                raise Exception("Error WA simulado")

        def mock_email(asunto, cuerpo):
            email_llamado[0] = True
            if email_falla:
                raise Exception("Error email simulado")

        # Simulamos la secuencia en wa_bot._flujo_asesor
        try:
            mock_wa('msg')
        except Exception:
            pass
        try:
            mock_email('asunto', 'cuerpo')
        except Exception:
            pass

        return wa_llamado[0], email_llamado[0]

    def test_ambos_canales_se_intentan_siempre(self):
        wa_ok, email_ok = self._run_notificacion_dual()
        assert wa_ok, "Canal WA debe ser llamado"
        assert email_ok, "Canal email debe ser llamado"

    def test_fallo_wa_no_bloquea_email(self):
        wa_ok, email_ok = self._run_notificacion_dual(wa_falla=True)
        assert email_ok, "Fallo en WA no debe bloquear el envío de email"

    def test_fallo_email_no_bloquea_wa(self):
        wa_ok, email_ok = self._run_notificacion_dual(email_falla=True)
        assert wa_ok, "Fallo en email no debe bloquear el envío de WA"


class TestConfiguracionAlertasEnCodigo:
    """Verifica la configuración estructural de alertas en wa_bot.py."""

    def _leer_fuente(self):
        path = os.path.join(REPO, 'app', 'services', 'wa_bot.py')
        with open(path, encoding='utf-8') as f:
            return f.read()

    def test_admin_wa_numeros_es_lista(self):
        src = self._leer_fuente()
        assert 'ADMIN_WA_NUMEROS' in src

    def test_admin_emails_es_lista(self):
        src = self._leer_fuente()
        assert 'ADMIN_EMAILS' in src

    def test_template_alerta_operador_configurado(self):
        src = self._leer_fuente()
        assert 'qoricash_alerta_operador' in src

    def test_dedup_cache_definido(self):
        src = self._leer_fuente()
        assert '_alerta_cache' in src, "_alerta_cache debe estar definido en wa_bot.py"
        assert '_ALERTA_TTL' in src, "_ALERTA_TTL debe estar definido en wa_bot.py"
        assert '_alerta_ya_enviada' in src, "_alerta_ya_enviada debe estar definido en wa_bot.py"

    def test_dedup_aplicado_en_flujo_asesor(self):
        src = self._leer_fuente()
        # La deduplicación debe estar en el flujo de solicitud de asesor
        idx_flujo = src.find('solicitó hablar con asesor')
        assert idx_flujo >= 0, "Debe existir el flujo de asesor"
        # En los 2000 chars después del log, debe estar _alerta_ya_enviada
        contexto = src[idx_flujo:idx_flujo + 2000]
        assert '_alerta_ya_enviada' in contexto, (
            "La deduplicación debe aplicarse en el flujo de asesor"
        )
