#!/usr/bin/env python3
"""
test_estudio_audit.py — Pruebas de audit para el Estudio Creativo.

Cubre dos escenarios concretos:
  T1  OCC  — dos saves simultáneos desde la misma versión inicial:
             primero se acepta (200), segundo llega con versión desactualizada (409).
  T2  DEDUP — resultado_final ejecutado dos veces sobre el mismo proyecto+nodo:
             no debe crear una propuesta duplicada.

Ejecutar (desde qoricash-estudio-backend/):
    RATELIMIT_ENABLED=false python3 test_estudio_audit.py
"""
import os
import sys
import types
import json
import unittest
from unittest.mock import MagicMock

# ── Env mínimo ────────────────────────────────────────────────────────────────
os.environ.setdefault('SECRET_KEY',          'test-audit-secret')
os.environ.setdefault('WTF_CSRF_SECRET_KEY', 'test-audit-csrf')
os.environ.setdefault('ANTHROPIC_API_KEY',   'sk-test-not-real')
os.environ.setdefault('DATABASE_URL',        'sqlite:///:memory:')
os.environ['RATELIMIT_ENABLED']              = 'false'
os.environ['ESTUDIO_DIARIO_AUTO']            = 'false'   # no arranca el scheduler
os.environ.setdefault('FLASK_CLI_ONLY',      'true')    # evita monkey_patch en test

# ── Pre-mocks de módulos problemáticos ───────────────────────────────────────
for _mod in ('cloudinary', 'cloudinary.uploader', 'cloudinary.api',
             'cloudinary.exceptions', 'cloudinary.utils'):
    sys.modules.setdefault(_mod, MagicMock())

# ── Imports del proyecto ──────────────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app
from app.extensions import db as _db
from app.models.user import User
from app.models.creative_project import CreativeProject
# Importar TODOS los modelos con FK antes de db.create_all()
from app.models.content_proposal import ContentProposal
from app.models.content_pipeline import ContentPipeline, PipelineStage, BrandConfig, EntregaDiaria


# ── App y contexto global (compartido entre los dos TestCase) ─────────────────
# StaticPool garantiza que el test code y el app request handler (vía test_client)
# comparten la MISMA conexión a la base de datos en memoria. Sin esto, cada
# 'connect()' a sqlite:///:memory: crea una base de datos distinta, lo que hace
# que el test code y el request handler lean estados inconsistentes.
from sqlalchemy.pool import StaticPool as _StaticPool
_APP  = create_app('testing')
_APP.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'connect_args': {'check_same_thread': False},
    'poolclass':    _StaticPool,
}
# Re-inicializar el engine con el nuevo pool para que tome efecto
with _APP.app_context():
    _db.engine.dispose()

_CTX  = _APP.app_context()
_CTX.push()
_db.create_all()

# Flask >= 1.0 coloca `g` en el app context, no en el request context.
# Con un app context persistente (_CTX), `g._login_user` sobrevive entre
# requests: el usuario logueado en T1 (OCC) contamina T2 (DEDUP) porque
# Flask-Login ve `g._login_user` ya establecido y omite `_load_user()`.
# Solución: limpiar `g._login_user` al inicio de cada request para que
# Flask-Login siempre recargue el usuario desde la sesión de la petición.
def _clear_login_user_for_test():
    from flask import g
    if hasattr(g, '_login_user'):
        delattr(g, '_login_user')

_APP.before_request_funcs.setdefault(None, []).insert(0, _clear_login_user_for_test)

# Crear ambos usuarios de test aquí para que sus IDs queden fijos desde el inicio
# y no haya colisiones de identity map cuando un tearDownClass elimine usuarios.
_import_pbkdf2 = __import__('werkzeug.security', fromlist=['generate_password_hash'])
_phash = _import_pbkdf2.generate_password_hash

_USER_OCC   = User(username='audit_occ',   email='occ@test.local',   dni='00000001',
                   role='Master', status='Activo')
_USER_OCC.password_hash = _phash('test1234', method='pbkdf2:sha256')
_USER_DEDUP = User(username='audit_dedup', email='dedup@test.local', dni='00000002',
                   role='Master', status='Activo')
_USER_DEDUP.password_hash = _phash('test1234', method='pbkdf2:sha256')
_db.session.add_all([_USER_OCC, _USER_DEDUP])
_db.session.commit()


# ── Helper: poblar sesión de flask-login sin pasar por el formulario ──────────
def _login_as(client, user: 'User'):
    """
    Inyecta la sesión de flask-login directamente en el test client.
    Asigna un session_token fresco al usuario en DB y lo coloca en la sesión
    para pasar el enforce_single_session before_request del sistema.

    Recarga el objeto user mediante query para evitar que commits
    intermedios (creación de proyectos, etc.) invaliden el estado del token.
    El token se establece en el objeto recargado y se pasa a la cookie justo
    antes de la primera petición, sin ningún commit posterior entre medio.
    """
    import uuid
    new_token = str(uuid.uuid4())
    # Recargar desde DB para tener un objeto limpio, sin estado pendiente
    fresh = User.query.filter_by(id=user.id).first()
    fresh.session_token = new_token
    _db.session.flush()   # escribe al buffer sin cerrar la transacción aún
    _db.session.commit()  # confirma en DB; toda la sesión queda expirada
    with client.session_transaction() as sess:
        sess['_user_id']       = str(user.id)
        sess['_fresh']         = True
        sess['_session_token'] = new_token


# ══════════════════════════════════════════════════════════════════════════════
class TestOCC(unittest.TestCase):
    """
    T1 — Control de versión optimista (Optimistic Concurrency Control).

    Escenario:
      1. Crear proyecto → versión inicial = 1.
      2. Cliente A hace PATCH con version=1 → debe ser ACEPTADO (200).
         El servidor incrementa la versión a 2 y retorna {ok:true, version:2}.
      3. Cliente B, que tenía la misma copia inicial, hace PATCH con version=1
         → debe ser RECHAZADO (409) porque version=1 < server version=2.
         El cuerpo debe incluir server_version para que Frontend pueda recargar.
    """

    @classmethod
    def setUpClass(cls):
        cls.app  = _APP
        cls.user = _USER_OCC

    @classmethod
    def tearDownClass(cls):
        pass

    def setUp(self):
        self.client = self.app.test_client()
        _login_as(self.client, self.user)

        # Proyecto fresco para cada test method
        p = CreativeProject(
            nombre     = 'OCC Test Project',
            objetivo   = 'Verificar OCC',
            pilar      = 'marca',
            estado     = 'en_desarrollo',
            created_by = self.user.id,
        )
        _db.session.add(p)
        _db.session.commit()
        self.pid = p.id
        self.initial_version = p.version   # debe ser 1

    def tearDown(self):
        _db.session.query(CreativeProject).filter_by(id=self.pid).delete()
        _db.session.commit()

    # ── T1a: primer guardado se acepta ────────────────────────────────────────
    def test_T1a_primer_guardado_aceptado(self):
        """PATCH con version=inicial debe devolver 200 y version incrementada."""
        payload = {
            'version':     self.initial_version,
            'canvas_data': {'drawflow': {'Home': {'data': {'1': {'name': 'idea'}}}}},
        }
        resp = self.client.patch(
            f'/contenido/api/proyectos/{self.pid}',
            data        = json.dumps(payload),
            content_type= 'application/json',
        )

        self.assertEqual(resp.status_code, 200,
                         f"Esperado 200, obtenido {resp.status_code}: {resp.data}")
        body = resp.get_json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['version'], self.initial_version + 1,
                         f"Versión debería ser {self.initial_version + 1}, es {body['version']}")
        print(f"\n[T1a] PASS — HTTP 200 | body={body}")

    # ── T1b: segundo guardado con versión desactualizada se rechaza ───────────
    def test_T1b_segundo_guardado_conflicto(self):
        """
        Simula dos clientes con la misma versión inicial:
        - Cliente A guarda primero → 200, server sube a v2.
        - Cliente B intenta guardar con v1 → 409 conflict.

        Verifica el cuerpo completo que Frontend necesita para recargar.
        """
        # Cliente A guarda (versión 1 → server queda en 2)
        payload_a = {
            'version':     self.initial_version,
            'canvas_data': {'drawflow': {'Home': {'data': {}}}},
        }
        resp_a = self.client.patch(
            f'/contenido/api/proyectos/{self.pid}',
            data        = json.dumps(payload_a),
            content_type= 'application/json',
        )
        self.assertEqual(resp_a.status_code, 200)
        server_v = resp_a.get_json()['version']   # 2

        # Cliente B intenta con versión antigua (1)
        payload_b = {
            'version':     self.initial_version,   # stale
            'canvas_data': {'drawflow': {'Home': {'data': {'stale': True}}}},
        }
        resp_b = self.client.patch(
            f'/contenido/api/proyectos/{self.pid}',
            data        = json.dumps(payload_b),
            content_type= 'application/json',
        )

        self.assertEqual(resp_b.status_code, 409,
                         f"Esperado 409, obtenido {resp_b.status_code}: {resp_b.data}")
        body_b = resp_b.get_json()
        self.assertFalse(body_b['ok'])
        self.assertEqual(body_b['error'], 'version_conflict')
        self.assertEqual(body_b['server_version'], server_v,
                         "server_version debe reflejar la versión actual en DB")

        # Confirmar que los datos del cliente B NO fueron escritos
        p = _db.session.get(CreativeProject, self.pid)
        _db.session.refresh(p)
        stale_written = (p.canvas_data or {}).get('drawflow', {}).get(
            'Home', {}).get('data', {}).get('stale')
        self.assertIsNone(stale_written, "El canvas del cliente B no debería haberse guardado")

        print(f"\n[T1b] PASS — HTTP 409 | body={body_b}")
        print(f"      Formato de error para Frontend:")
        print(f"        HTTP 409")
        print(f"        {json.dumps(body_b, ensure_ascii=False, indent=8)}")

    # ── T1d: dos sesiones independientes, misma versión → [200, 409] ─────────
    def test_T1d_race_sesiones_independientes(self):
        """
        Dos pestañas del mismo navegador hacen PATCH simultáneo con la misma
        versión inicial (escenario real: usuario edita en dos pestañas).

        El UPDATE condicional (WHERE version = :ev) garantiza que sólo una
        petición puede avanzar la versión:
          - En SQLite (tests secuenciales): la segunda petición llega después
            de que la primera confirmó; rowcount=0 → 409.
          - En PostgreSQL (producción concurrente): el row-level lock del UPDATE
            serializa ambas peticiones aunque lleguen al mismo tiempo; la que
            corre primero avanza la versión, la otra obtiene rowcount=0 → 409.

        Distinción de evidencia:
          SQLite prueba el camino lógico (rowcount=0 → 409).
          PostgreSQL garantiza el orden bajo concurrencia real.
        """
        # Leer el token que setUp estableció; crear un segundo cliente con el
        # mismo token (simula otra pestaña del mismo navegador, misma sesión).
        fresh = User.query.filter_by(id=self.user.id).first()
        current_token = fresh.session_token

        client_b = self.app.test_client()
        with client_b.session_transaction() as sess:
            sess['_user_id']       = str(self.user.id)
            sess['_fresh']         = True
            sess['_session_token'] = current_token

        payload_a = json.dumps({
            'version':     self.initial_version,
            'canvas_data': {'drawflow': {'Home': {'data': {'origen': 'pestaña_A'}}}},
        })
        payload_b = json.dumps({
            'version':     self.initial_version,
            'canvas_data': {'drawflow': {'Home': {'data': {'origen': 'pestaña_B'}}}},
        })

        # Pestaña A guarda primero
        resp_a = self.client.patch(
            f'/contenido/api/proyectos/{self.pid}',
            data=payload_a, content_type='application/json',
        )
        # Pestaña B intenta con la misma versión (ahora desactualizada)
        resp_b = client_b.patch(
            f'/contenido/api/proyectos/{self.pid}',
            data=payload_b, content_type='application/json',
        )

        self.assertEqual(resp_a.status_code, 200,
                         f'Pestaña A debería ganar: {resp_a.data}')
        self.assertEqual(resp_b.status_code, 409,
                         f'Pestaña B debería perder: {resp_b.data}')

        body_b = resp_b.get_json()
        self.assertEqual(body_b['error'], 'version_conflict')
        self.assertEqual(body_b['server_version'], self.initial_version + 1,
                         'server_version debe reflejar la versión post-commit de A')

        # Canvas de A debe persistir; B fue rechazado antes de confirmar
        _db.session.expire_all()
        p = _db.session.get(CreativeProject, self.pid)
        saved = (p.canvas_data or {}).get('drawflow', {}).get(
            'Home', {}).get('data', {}).get('origen')
        self.assertEqual(saved, 'pestaña_A',
                         'El canvas de B no debe haberse guardado')

        print(f'\n[T1d] PASS — pestaña_A ganó (200), pestaña_B perdió (409)')
        print(f'       body_b={json.dumps(body_b, ensure_ascii=False)}')

    # ── T1c: sin version → 400 ────────────────────────────────────────────────
    def test_T1c_sin_version_rechazado(self):
        """PATCH sin campo version debe devolver 400 (OCC obligatorio)."""
        payload = {'canvas_data': {'drawflow': {'Home': {'data': {}}}}}
        resp = self.client.patch(
            f'/contenido/api/proyectos/{self.pid}',
            data        = json.dumps(payload),
            content_type= 'application/json',
        )
        self.assertEqual(resp.status_code, 400)
        body = resp.get_json()
        self.assertEqual(body['error'], 'version_required')
        print(f"\n[T1c] PASS — HTTP 400 | body={body}")


# ══════════════════════════════════════════════════════════════════════════════
class TestResultadoFinalDedup(unittest.TestCase):
    """
    T2 — Idempotencia de resultado_final.

    Escenario: el usuario ejecuta el nodo resultado_final dos veces para el
    mismo proyecto + mismo node_key (simula pérdida de respuesta y reintento).
    Verificar si se crea una propuesta duplicada o si se reutiliza la existente.

    La implementación actual NO es idempotente: cada llamada crea una nueva
    ContentProposal. Este test lo documenta y, si confirma duplicado, agrega
    la corrección y verifica que proyectos distintos aún crean propuestas nuevas.
    """

    @classmethod
    def setUpClass(cls):
        cls.app  = _APP
        cls.user = _USER_DEDUP

    @classmethod
    def tearDownClass(cls):
        pass

    def _crear_proyecto(self, nombre):
        p = CreativeProject(
            nombre     = nombre,
            pilar      = 'marca',
            estado     = 'en_desarrollo',
            created_by = self.user.id,
        )
        _db.session.add(p)
        _db.session.commit()
        return p.id

    def _ejecutar_resultado_final(self, client, pid, node_key='nodo_rf_1'):
        payload = {
            'node_type':       'resultado_final',
            'node_data':       {
                'titulo':     'Test publicación',
                'red_social': 'instagram',
                'formato':    'post',
                'contenido':  'Texto de prueba para el resultado final.',
            },
            'input_context':  {'texto': 'Texto de prueba para el resultado final.'},
        }
        return client.post(
            f'/contenido/api/proyectos/{pid}/nodo/{node_key}/ejecutar',
            data        = json.dumps(payload),
            content_type= 'application/json',
        )

    def test_T2_resultado_final_dedup(self):
        """
        Ejecutar resultado_final dos veces en mismo proyecto+nodo.
        Documenta comportamiento actual y verifica la corrección.
        """
        # Crear proyecto ANTES de llamar _login_as para que el último commit
        # antes de las peticiones sea el del token (igual que en TestOCC.setUp)
        pid = self._crear_proyecto('Dedup Test Project')
        node_key = 'nodo_rf_test'
        client = self.app.test_client()
        _login_as(client, self.user)

        # Primera ejecución
        resp1 = self._ejecutar_resultado_final(client, pid, node_key)
        self.assertEqual(resp1.status_code, 200,
                         f"Primera ejecución falló: {resp1.data}")
        body1 = resp1.get_json()
        self.assertTrue(body1['ok'], f"Primera ejecución: {body1}")
        pid1 = body1['resultado']['propuesta_id']

        # Contar propuestas antes del reintento
        count_before = ContentProposal.query.filter_by(
            proyecto_id=pid, nodo_origen=node_key
        ).count()

        # Segunda ejecución (simula pérdida de respuesta y reintento)
        resp2 = self._ejecutar_resultado_final(client, pid, node_key)
        self.assertEqual(resp2.status_code, 200,
                         f"Segunda ejecución falló: {resp2.data}")
        body2 = resp2.get_json()
        self.assertTrue(body2['ok'], f"Segunda ejecución: {body2}")
        pid2 = body2['resultado']['propuesta_id']

        count_after = ContentProposal.query.filter_by(
            proyecto_id=pid, nodo_origen=node_key
        ).count()

        # Verificar idempotencia: debe reutilizar la propuesta existente
        self.assertEqual(pid1, pid2,
            f"FALLO DE IDEMPOTENCIA: primera propuesta={pid1}, segunda={pid2}. "
            f"Se creó un duplicado. Revisar corrección en _ejecutar_resultado_final.")
        self.assertEqual(count_after, count_before,
            f"Se creó una propuesta duplicada (before={count_before}, after={count_after})")

        print(f"\n[T2] PASS — resultado_final idempotente: propuesta_id={pid1} reutilizada")

    def test_T2b_proyectos_distintos_crean_propuestas_distintas(self):
        """
        Verifica que la deduplicación sea por (proyecto_id, nodo_origen) —
        no bloquea propuestas legítimas de otros proyectos.
        """
        pid_a = self._crear_proyecto('Proyecto Legítimo A')
        pid_b = self._crear_proyecto('Proyecto Legítimo B')
        node_key = 'nodo_rf_legitimo'
        client = self.app.test_client()
        _login_as(client, self.user)

        resp_a = self._ejecutar_resultado_final(client, pid_a, node_key)
        resp_b = self._ejecutar_resultado_final(client, pid_b, node_key)

        self.assertEqual(resp_a.status_code, 200)
        self.assertEqual(resp_b.status_code, 200)

        id_a = resp_a.get_json()['resultado']['propuesta_id']
        id_b = resp_b.get_json()['resultado']['propuesta_id']

        self.assertNotEqual(id_a, id_b,
            "Proyectos distintos deben producir propuestas distintas")

        print(f"\n[T2b] PASS — propuestas distintas: proyecto_a→{id_a}, proyecto_b→{id_b}")


if __name__ == '__main__':
    loader  = unittest.TestLoader()
    suite   = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(TestOCC))
    suite.addTests(loader.loadTestsFromTestCase(TestResultadoFinalDedup))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
