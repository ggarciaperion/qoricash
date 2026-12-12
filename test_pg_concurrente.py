"""
test_pg_concurrente.py — OCC y resultado_final bajo concurrencia en PostgreSQL
===============================================================================
Entorno aislado (PostgreSQL temporal), scheduler apagado.

TC-D  Dos PATCH simultaneos con la misma version:
        - Uno debe recibir 200; el otro 409
        - El cambio aceptado debe persistir en la DB

TC-E  Dos llamadas simultaneas a resultado_final (mismo proyecto+nodo):
        - Ambas deben devolver el mismo propuesta_id
        - Solo debe existir un ContentProposal en la DB para ese (proyecto, nodo)

Notas de diseno:
  - Usa DOS usuarios distintos para evitar que enforce_single_session invalide
    la sesion del primero cuando se genera el token del segundo.
  - _login_as() inyecta la sesion directamente (patron de test_estudio_audit.py).
  - Los clientes se autentican ANTES de la barrera concurrente.

Ejecutar: python3 test_pg_concurrente.py
Requiere: PostgreSQL local en /tmp:5432, base 'qoricash_pg_test' ya creada.
"""
import json, logging, os, sys, threading, uuid
logging.disable(logging.CRITICAL)

_HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(_HERE)

PG_URL = 'postgresql://gianpierre@/qoricash_pg_test?host=/tmp'
os.environ['FLASK_CLI_ONLY']      = '1'
os.environ['FLASK_ENV']           = 'verify'
os.environ['ANTHROPIC_API_KEY']   = 'mock-key-verify'
os.environ['SECRET_KEY']          = 'pg-concurrent-test-secret'
os.environ['WTF_CSRF_SECRET_KEY'] = 'pg-csrf-secret'
os.environ['DEV_AUTO_LOGIN']      = 'false'
os.environ['RATELIMIT_ENABLED']   = 'false'
os.environ['ESTUDIO_DIARIO_AUTO'] = 'false'
os.environ['DATABASE_URL']        = PG_URL

import importlib
_ai_client = importlib.import_module('app.services.ai.client')
_MOCK_RES = json.dumps({
    "titulo": "Post QoriCash", "red_social": "instagram", "formato": "post",
    "contenido": "Cambia tus dolares con QoriCash — SBS, digital, seguro.",
    "hashtags": ["#qoricash"], "cta": "Escribenos",
})
_ai_client.ask_with_usage = lambda *a, **kw: (_MOCK_RES, 5, 10)

from app import create_app
from app.extensions import db

app = create_app()

RESULTS = []

def chk(label, cond, detail=''):
    icon = 'PASS' if cond else 'FAIL'
    RESULTS.append((icon, label, detail))
    print(f'  [{icon}] {label}' + (f' — {detail}' if detail else ''))
    return cond

def section(title):
    print(f'\n{"="*65}')
    print(f'  {title}')
    print('='*65)


def _login_as(client, user_id):
    """
    Inyecta sesion Flask-Login en el test client.
    NOTA: cada llamada genera un nuevo session_token que se escribe en DB.
          Usar usuarios distintos para clients concurrentes para que
          enforce_single_session no invalide el token del otro cliente.
    """
    from app.models.user import User
    new_token = str(uuid.uuid4())
    with app.app_context():
        fresh = User.query.filter_by(id=user_id).first()
        fresh.session_token = new_token
        db.session.flush()
        db.session.commit()
    with client.session_transaction() as sess:
        sess['_user_id']       = str(user_id)
        sess['_fresh']         = True
        sess['_session_token'] = new_token


print(f'[PG] Conectando a: {PG_URL}')
with app.app_context():
    for m in ('app.models.user', 'app.models.content_pipeline',
              'app.models.creative_project', 'app.models.content_proposal'):
        importlib.import_module(m)
    db.drop_all()
    db.create_all()

    from app.models.user import User
    from app.models.creative_project import CreativeProject
    from werkzeug.security import generate_password_hash

    # Dos usuarios distintos — cada cliente concurrente usa uno propio
    # para que enforce_single_session no invalide la sesion del otro.
    u1 = User(username='pg_user_1', email='pg1@qoricash.local',
              dni='99999921', role='Master', status='Activo')
    u1.password_hash = generate_password_hash('Test1234!', method='pbkdf2:sha256')
    u1.session_token = str(uuid.uuid4())

    u2 = User(username='pg_user_2', email='pg2@qoricash.local',
              dni='99999922', role='Master', status='Activo')
    u2.password_hash = generate_password_hash('Test1234!', method='pbkdf2:sha256')
    u2.session_token = str(uuid.uuid4())

    db.session.add_all([u1, u2])
    db.session.commit()
    USER1_ID = u1.id
    USER2_ID = u2.id

    _canvas = {"drawflow": {"Home": {"data": {
        "1": {"id":1,"name":"idea",
              "data":{"titulo":"Oro vs dolar","texto":"Analisis Q4.",
                      "resultado":"Contenido generado Q4.",
                      "status":"done","status_text":"Ejecutado","preview":"Q4"},
              "class":"nodo-idea","html":"idea","typenode":False,
              "inputs":{},"outputs":{"output_1":{"connections":[{"node":"2","input":"input_1"}]}},
              "pos_x":80,"pos_y":180},
        "2": {"id":2,"name":"resultado_final",
              "data":{"titulo":"Publicar","red_social":"instagram","formato":"post",
                      "status":"idle","status_text":"Sin ejecutar","preview":""},
              "class":"nodo-resultado_final","html":"resultado_final","typenode":False,
              "inputs":{"input_1":{"connections":[{"node":"1","output":"output_1"}]}},
              "outputs":{},"pos_x":480,"pos_y":180},
    }}}}

    p = CreativeProject(nombre='PG Concurrent Test', pilar='mercados',
                        estado='en_desarrollo', canvas_data=_canvas,
                        created_by=u1.id)
    db.session.add(p)
    db.session.commit()
    PROY_ID = p.id
    SERVER_VERSION = p.version
    print(f'[PG] users=({USER1_ID},{USER2_ID})  proyecto_id={PROY_ID}  version={SERVER_VERSION}')


# ── TC-D: Dos PATCH simultaneos con la misma version ─────────────────────────
section('TC-D — Dos PATCH simultaneos (misma version)')

STATUS_A = [None]; DATA_A = [None]
STATUS_B = [None]; DATA_B = [None]
BARRIER  = threading.Barrier(2)

# Pre-autenticar clientes con usuarios distintos
client_a = app.test_client()
client_b = app.test_client()
_login_as(client_a, USER1_ID)
_login_as(client_b, USER2_ID)


def patch_a():
    BARRIER.wait()
    r = client_a.patch(
        f'/contenido/api/proyectos/{PROY_ID}',
        json={'canvas_data': {'tag': 'cambio_A'},
              'nombre': 'PG Concurrent Test A',
              'version': SERVER_VERSION},
        content_type='application/json',
    )
    STATUS_A[0] = r.status_code
    DATA_A[0]   = json.loads(r.data)

def patch_b():
    BARRIER.wait()
    r = client_b.patch(
        f'/contenido/api/proyectos/{PROY_ID}',
        json={'canvas_data': {'tag': 'cambio_B'},
              'nombre': 'PG Concurrent Test B',
              'version': SERVER_VERSION},
        content_type='application/json',
    )
    STATUS_B[0] = r.status_code
    DATA_B[0]   = json.loads(r.data)

ta = threading.Thread(target=patch_a)
tb = threading.Thread(target=patch_b)
ta.start(); tb.start()
ta.join();  tb.join()

print(f'  Respuestas: A={STATUS_A[0]} B={STATUS_B[0]}')

chk('TC-D1 una respuesta 200', 200 in [STATUS_A[0], STATUS_B[0]],
    f'A={STATUS_A[0]} B={STATUS_B[0]}')
chk('TC-D2 una respuesta 409', 409 in [STATUS_A[0], STATUS_B[0]],
    f'A={STATUS_A[0]} B={STATUS_B[0]}')
chk('TC-D3 no dos 200', sorted([STATUS_A[0], STATUS_B[0]]) != [200, 200],
    f'statuses={sorted([STATUS_A[0], STATUS_B[0]])}')

winner_name = 'PG Concurrent Test A' if STATUS_A[0] == 200 else 'PG Concurrent Test B'
with app.app_context():
    from app.models.creative_project import CreativeProject
    proj = db.session.get(CreativeProject, PROY_ID)
    chk('TC-D4 cambio ganador persistido',
        proj and proj.nombre == winner_name,
        f'nombre={proj.nombre if proj else "N/A"} esperado={winner_name}')
    chk('TC-D5 version incrementada a 2',
        proj and proj.version == SERVER_VERSION + 1,
        f'version={proj.version if proj else "N/A"}')


# ── TC-E: Dos resultado_final simultaneos (mismo proyecto + nodo) ─────────────
section('TC-E — Dos resultado_final simultaneos (mismo proyecto+nodo)')

ID_X = [None]; OK_X = [None]
ID_Y = [None]; OK_Y = [None]
BARRIER_E = threading.Barrier(2)

# Nuevos clientes, mismos usuarios (tokens independientes)
client_x = app.test_client()
client_y = app.test_client()
_login_as(client_x, USER1_ID)
_login_as(client_y, USER2_ID)

_INPUT_CTX = {'nodo_1': 'Analisis Q4: cambio sol/dolar favorable.'}

def exec_x():
    BARRIER_E.wait()
    r = client_x.post(
        f'/contenido/api/proyectos/{PROY_ID}/nodo/2/ejecutar',
        json={'node_type': 'resultado_final',
              'node_data': {'titulo': 'Publicar Q4', 'red_social': 'instagram', 'formato': 'post'},
              'input_context': _INPUT_CTX},
        content_type='application/json',
    )
    d = json.loads(r.data)
    OK_X[0] = d.get('ok')
    ID_X[0] = d.get('resultado', {}).get('propuesta_id')

def exec_y():
    BARRIER_E.wait()
    r = client_y.post(
        f'/contenido/api/proyectos/{PROY_ID}/nodo/2/ejecutar',
        json={'node_type': 'resultado_final',
              'node_data': {'titulo': 'Publicar Q4', 'red_social': 'instagram', 'formato': 'post'},
              'input_context': _INPUT_CTX},
        content_type='application/json',
    )
    d = json.loads(r.data)
    OK_Y[0] = d.get('ok')
    ID_Y[0] = d.get('resultado', {}).get('propuesta_id')

tx = threading.Thread(target=exec_x)
ty = threading.Thread(target=exec_y)
tx.start(); ty.start()
tx.join();  ty.join()

print(f'  Respuestas: X ok={OK_X[0]} id={ID_X[0]}  Y ok={OK_Y[0]} id={ID_Y[0]}')

chk('TC-E1 ambas respuestas ok=True', OK_X[0] and OK_Y[0], f'X={OK_X[0]} Y={OK_Y[0]}')
chk('TC-E2 mismo propuesta_id retornado',
    ID_X[0] is not None and ID_X[0] == ID_Y[0],
    f'X={ID_X[0]} Y={ID_Y[0]}')

with app.app_context():
    from app.models.content_proposal import ContentProposal
    count = ContentProposal.query.filter_by(proyecto_id=PROY_ID, nodo_origen='2').count()
    chk('TC-E3 una sola propuesta en DB (no duplicado)', count == 1, f'count={count}')


# ── Resumen ───────────────────────────────────────────────────────────────────
print(f'\n{"="*65}')
print('  Resumen — test_pg_concurrente')
print('='*65)
passed = sum(1 for icon, _, _ in RESULTS if icon == 'PASS')
failed = sum(1 for icon, _, _ in RESULTS if icon == 'FAIL')
for icon, label, detail in RESULTS:
    print(f'  [{icon}] {label}' + (f' — {detail}' if detail else ''))
print(f'\n  {passed}/{len(RESULTS)} PASS  ({failed} FAIL)')

with app.app_context():
    db.drop_all()

sys.exit(0 if failed == 0 else 1)
