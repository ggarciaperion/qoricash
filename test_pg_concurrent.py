"""
test_pg_concurrent.py — Validacion OCC y idempotencia bajo PostgreSQL aislado.

Requiere PostgreSQL local corriendo (Homebrew o sistema).
Crea y destruye la base de datos qoricash_test_pg al finalizar.

Prueba C1 — Dos PATCH simultaneos con la misma version:
  Debe haber exactamente un 200 (ganador) y un 409 (perdedor).
  El cambio aceptado debe persistir en la base de datos.

Prueba C2 — Dos ejecuciones simultaneas de resultado_final para el mismo nodo:
  Ambas deben devolver el mismo propuesta_id.
  Debe quedar exactamente una ContentProposal en la DB.

Scheduler apagado (ESTUDIO_DIARIO_AUTO=false).
"""
import os, sys, json, logging, threading, uuid, time
logging.disable(logging.CRITICAL)

_HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(_HERE)

# ── Config entorno ─────────────────────────────────────────────────────────────
PG_DSN  = 'postgresql://gianpierre@localhost/qoricash_test_pg'
PG_PORT = int(os.environ.get('VERIFY_PORT', '5564'))

os.environ['FLASK_CLI_ONLY']      = '1'
os.environ['FLASK_ENV']           = 'verify'
os.environ['SECRET_KEY']          = 'pg-concurrent-test-secret'
os.environ['WTF_CSRF_SECRET_KEY'] = 'pg-concurrent-csrf-secret'
os.environ['DEV_AUTO_LOGIN']      = 'false'
os.environ['RATELIMIT_ENABLED']   = 'false'
os.environ['ESTUDIO_DIARIO_AUTO'] = 'false'
os.environ['DATABASE_URL']        = PG_DSN
# Suprimir AI — no necesitamos respuesta real para las pruebas de concurrencia
os.environ['ANTHROPIC_API_KEY']   = 'mock-key-pg-concurrent'

# ── Mock IA ────────────────────────────────────────────────────────────────────
import importlib
_ai_client = importlib.import_module('app.services.ai.client')
_MOCK_RES = json.dumps({
    "titulo": "Inversión en oro — Q4 PG",
    "red_social": "instagram", "formato": "post",
    "contenido": "El oro superó los $2 000 USD — PG test.",
    "hashtags": ["#oro", "#qoricash"],
    "cta": "Escríbenos",
})
_ai_client.ask_with_usage = lambda *a, **kw: (_MOCK_RES, 10, 20)

# ── Crear app ──────────────────────────────────────────────────────────────────
from app import create_app
from app.extensions import db

app = create_app()

RESULTS = []

def chk(label, cond, detail=''):
    icon = 'PASS' if cond else 'FAIL'
    RESULTS.append((icon, label, detail))
    mark = '\033[32mPASS\033[0m' if cond else '\033[31mFAIL\033[0m'
    print(f'  {mark}  {label}' + (f' — {detail}' if detail else ''), flush=True)
    return cond

def section(title):
    print(f'\n{"="*65}', flush=True)
    print(f'  {title}', flush=True)
    print('='*65, flush=True)

# ── Seed DB ────────────────────────────────────────────────────────────────────
print(f'[PG] DSN={PG_DSN}', flush=True)

PROY_ID   = None
USER_ID   = None
USER_ID_B = None

try:
    with app.app_context():
        for m in ('app.models.user', 'app.models.content_pipeline',
                  'app.models.creative_project', 'app.models.content_proposal'):
            importlib.import_module(m)
        db.create_all()

        from app.models.user import User
        from app.models.creative_project import CreativeProject
        from werkzeug.security import generate_password_hash

        # Dos usuarios distintos — _login_as sobreescribe session_token por usuario;
        # compartir el mismo usuario entre dos clientes causa 401 en el primero.
        users_created = []
        for dni, uname, email in [
            ('99999920', 'pg_test_a', 'pga@qoricash.local'),
            ('99999921', 'pg_test_b', 'pgb@qoricash.local'),
        ]:
            uu = User.query.filter_by(dni=dni).first()
            if not uu:
                uu = User(username=uname, email=email,
                          dni=dni, role='Master', status='Activo')
                uu.password_hash = generate_password_hash('Test1234!', method='pbkdf2:sha256')
                uu.session_token = str(uuid.uuid4())
                db.session.add(uu); db.session.commit()
            users_created.append(uu)
        u        = users_created[0]
        USER_ID_B = users_created[1].id

        _canvas = {"drawflow": {"Home": {"data": {
            "1": {"id": 1, "name": "idea",
                  "data": {"titulo": "Oro vs dólar PG",
                           "texto": "Test PG concurrencia.",
                           "resultado": "Análisis oro PG.",
                           "status": "done", "status_text": "Ejecutado", "preview": "Oro PG"},
                  "class": "nodo-idea", "html": "idea", "typenode": False,
                  "inputs": {}, "outputs": {"output_1": {"connections": [{"node":"2","input":"input_1"}]}},
                  "pos_x": 80, "pos_y": 180},
            "2": {"id": 2, "name": "resultado_final",
                  "data": {"titulo": "Resultado final PG", "red_social": "instagram",
                           "formato": "post", "status": "idle",
                           "status_text": "Sin ejecutar", "preview": ""},
                  "class": "nodo-resultado_final", "html": "resultado_final", "typenode": False,
                  "inputs": {"input_1": {"connections": [{"node":"1","output":"output_1"}]}},
                  "outputs": {}, "pos_x": 420, "pos_y": 180},
        }}}}

        p = CreativeProject.query.filter_by(nombre='PG Concurrent Test').first()
        if not p:
            p = CreativeProject(nombre='PG Concurrent Test', pilar='mercados',
                                estado='en_desarrollo', canvas_data=_canvas,
                                created_by=u.id)
            db.session.add(p); db.session.commit()
        else:
            p.canvas_data = _canvas; db.session.commit()

        PROY_ID  = p.id
        USER_ID  = u.id
        print(f'[PG] proyecto_id={PROY_ID}  user_A={USER_ID}  user_B={USER_ID_B}', flush=True)

except Exception as ex:
    print(f'[PG] ERROR seed DB: {ex}')
    sys.exit(1)


def _login_as(client, user_id):
    from app.models.user import User
    new_token = str(uuid.uuid4())
    with app.app_context():
        fresh = User.query.filter_by(id=user_id).first()
        fresh.session_token = new_token
        db.session.commit()
    with client.session_transaction() as sess:
        sess['_user_id']       = str(user_id)
        sess['_fresh']         = True
        sess['_session_token'] = new_token


# ══════════════════════════════════════════════════════════════════════════════
# C1 — Dos PATCH simultáneos con la misma versión (OCC bajo PostgreSQL)
# ══════════════════════════════════════════════════════════════════════════════
section('C1 — Dos PATCH simultáneos con la misma versión')

# Leer versión actual del proyecto
with app.app_context():
    from app.models.creative_project import CreativeProject
    p_fresh = CreativeProject.query.get(PROY_ID)
    ver_inicial = p_fresh.version
    print(f'[PG] versión inicial del proyecto: {ver_inicial}', flush=True)

# Dos clientes, cada uno con su propio usuario
c1 = app.test_client()
c2 = app.test_client()
_login_as(c1, USER_ID)
_login_as(c2, USER_ID_B)

results_patch = {}
barrier = threading.Barrier(2)

def _patch_worker(client_key, client, nombre_new, ver):
    barrier.wait()   # arrancar al mismo tiempo
    try:
        r = client.patch(
            f'/contenido/api/proyectos/{PROY_ID}',
            json={
                'nombre': nombre_new,
                'pilar': 'mercados',
                'canvas_data': {},
                'version': ver,
            },
            content_type='application/json',
        )
        results_patch[client_key] = (r.status_code, json.loads(r.data))
    except Exception as ex:
        results_patch[client_key] = (-1, {'error': str(ex)})

t1 = threading.Thread(target=_patch_worker, args=('A', c1, 'Nombre Desde A', ver_inicial))
t2 = threading.Thread(target=_patch_worker, args=('B', c2, 'Nombre Desde B', ver_inicial))
t1.start(); t2.start()
t1.join();  t2.join()

status_a, body_a = results_patch['A']
status_b, body_b = results_patch['B']
print(f'  [PG] Respuesta A: status={status_a}  body={json.dumps(body_a)[:80]}', flush=True)
print(f'  [PG] Respuesta B: status={status_b}  body={json.dumps(body_b)[:80]}', flush=True)

statuses = sorted([status_a, status_b])
chk('C1a exactamente un 200 y un 409', statuses == [200, 409],
    f'statuses={statuses}')

winner_status = 200
loser_status  = 409
winner_body   = body_a if status_a == winner_status else body_b
loser_body    = body_b if status_b == loser_status  else body_a
winner_client = 'A'   if status_a == winner_status  else 'B'

chk('C1b ganador retorna ok=True',    winner_body.get('ok') is True,
    f'body={json.dumps(winner_body)[:60]}')
chk('C1c perdedor retorna version_conflict',
    loser_body.get('error') == 'version_conflict',
    f'error={loser_body.get("error")}')
chk('C1d perdedor retorna server_version',
    'server_version' in loser_body,
    f'server_version={loser_body.get("server_version")}')

# Verificar persistencia del cambio aceptado
with app.app_context():
    from app.models.creative_project import CreativeProject
    p_after = CreativeProject.query.get(PROY_ID)
    nombre_esperado = 'Nombre Desde A' if winner_client == 'A' else 'Nombre Desde B'
    ver_despues = p_after.version
    print(f'  [PG] nombre en DB: {p_after.nombre!r}  versión: {ver_despues}', flush=True)

chk('C1e cambio aceptado persistido en DB', p_after.nombre == nombre_esperado,
    f'nombre={p_after.nombre!r}, esperado={nombre_esperado!r}')
chk('C1f versión incrementada exactamente +1', ver_despues == ver_inicial + 1,
    f'versión: {ver_inicial} → {ver_despues}')


# ══════════════════════════════════════════════════════════════════════════════
# C2 — Dos ejecuciones simultáneas de resultado_final (idempotencia)
# ══════════════════════════════════════════════════════════════════════════════
section('C2 — Dos ejecuciones simultáneas de resultado_final (mismo nodo)')

# Limpiar propuestas previas para empezar limpio
with app.app_context():
    from app.models.content_proposal import ContentProposal
    ContentProposal.query.filter_by(proyecto_id=PROY_ID).delete()
    db.session.commit()
    print('[PG] ContentProposals previas eliminadas', flush=True)

c3 = app.test_client()
c4 = app.test_client()
_login_as(c3, USER_ID)
_login_as(c4, USER_ID_B)

results_exec = {}
barrier2 = threading.Barrier(2)

_payload = {
    'node_type': 'resultado_final',
    'node_data': {
        'titulo': 'Resultado final PG',
        'red_social': 'instagram',
        'formato': 'post',
    },
    'input_context': {'nodo_1': 'Análisis oro PG.'},
}

def _exec_worker(client_key, client):
    barrier2.wait()
    try:
        r = client.post(
            f'/contenido/api/proyectos/{PROY_ID}/nodo/2/ejecutar',
            json=_payload,
            content_type='application/json',
        )
        results_exec[client_key] = (r.status_code, json.loads(r.data))
    except Exception as ex:
        results_exec[client_key] = (-1, {'error': str(ex)})

t3 = threading.Thread(target=_exec_worker, args=('C', c3))
t4 = threading.Thread(target=_exec_worker, args=('D', c4))
t3.start(); t4.start()
t3.join();  t4.join()

status_c, body_c = results_exec['C']
status_d, body_d = results_exec['D']
print(f'  [PG] Respuesta C: status={status_c}  body={json.dumps(body_c)[:100]}', flush=True)
print(f'  [PG] Respuesta D: status={status_d}  body={json.dumps(body_d)[:100]}', flush=True)

chk('C2a ambas retornan 200',
    status_c == 200 and status_d == 200,
    f'status_C={status_c}  status_D={status_d}')

pid_c = (body_c.get('resultado') or {}).get('propuesta_id')
pid_d = (body_d.get('resultado') or {}).get('propuesta_id')
print(f'  [PG] propuesta_id C={pid_c}  D={pid_d}', flush=True)

chk('C2b ambas retornan propuesta_id',
    pid_c is not None and pid_d is not None,
    f'C={pid_c}  D={pid_d}')
chk('C2c mismo propuesta_id (idempotente)',
    pid_c == pid_d,
    f'C={pid_c}  D={pid_d}')

with app.app_context():
    from app.models.content_proposal import ContentProposal
    total = ContentProposal.query.filter_by(proyecto_id=PROY_ID).count()
    print(f'  [PG] ContentProposals en DB para este proyecto: {total}', flush=True)

chk('C2d exactamente 1 ContentProposal en DB', total == 1,
    f'total={total}')

# ── Resumen ────────────────────────────────────────────────────────────────────
print(f'\n{"="*65}', flush=True)
print('  Resumen — test_pg_concurrent', flush=True)
print('='*65, flush=True)
passed = sum(1 for icon, _, _ in RESULTS if icon == 'PASS')
failed = sum(1 for icon, _, _ in RESULTS if icon == 'FAIL')
for icon, label, detail in RESULTS:
    print(f'  [{icon}] {label}' + (f' — {detail}' if detail else ''))
print(f'\n  {passed}/{len(RESULTS)} PASS  ({failed} FAIL)', flush=True)

# Limpiar DB de test
import subprocess
subprocess.run(['psql', '-d', 'postgres', '-U', 'gianpierre',
                '-c', 'DROP DATABASE IF EXISTS qoricash_test_pg;'],
               capture_output=True)
print('[PG] Base de datos qoricash_test_pg eliminada', flush=True)

sys.exit(0 if failed == 0 else 1)
