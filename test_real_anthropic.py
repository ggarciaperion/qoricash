"""
test_real_anthropic.py — Validacion E2E con Anthropic real
===========================================================
Entorno aislado (SQLite temporal), scheduler apagado.
Autenticacion: _login_as() (mismo patron que test_estudio_audit.py).

Verifica:
  V1  Nodo concepto_creativo genera contenido real (no vacio)
  V2  Afirmaciones respaldadas: sin cifras inventadas, sin banned claims
  V3  Tono de marca: espanol, profesional, tokens > 0 (llamada real)
  V4  resultado_final crea ContentProposal en estado 'borrador'
  V5  ZIP exportado es valido y contiene al menos un archivo

Ejecutar: python3 test_real_anthropic.py
Requiere ANTHROPIC_API_KEY real (exportarla o tenerla en qoricash/.env).
"""
import io, json, logging, os, sys, zipfile, uuid
logging.disable(logging.CRITICAL)

_HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(_HERE)

# Cargar API key real desde produccion
_PROD_ENV = os.path.join(os.path.dirname(_HERE), 'qoricash', '.env')
if os.path.exists(_PROD_ENV):
    with open(_PROD_ENV) as _f:
        for _l in _f:
            _l = _l.strip()
            if '=' in _l and not _l.startswith('#'):
                _k, _, _v = _l.partition('=')
                os.environ.setdefault(_k.strip(), _v.strip().strip('"'))

ANTHROPIC_KEY = os.environ.get('ANTHROPIC_API_KEY', '')
if not ANTHROPIC_KEY or ANTHROPIC_KEY.startswith('mock') or ANTHROPIC_KEY.startswith('sk-test'):
    print('[SKIP] ANTHROPIC_API_KEY no disponible — no se puede ejecutar validacion real')
    print('       Exporta ANTHROPIC_API_KEY=sk-ant-... antes de correr este test.')
    sys.exit(2)

_DB = os.path.join(_HERE, 'test_real_anthropic.db')
os.environ['FLASK_CLI_ONLY']      = '1'
os.environ['FLASK_ENV']           = 'verify'
os.environ['SECRET_KEY']          = 'real-anthropic-test-secret'
os.environ['WTF_CSRF_SECRET_KEY'] = 'real-anthropic-csrf-secret'
os.environ['DEV_AUTO_LOGIN']      = 'false'
os.environ['RATELIMIT_ENABLED']   = 'false'
os.environ['ESTUDIO_DIARIO_AUTO'] = 'false'
os.environ['DATABASE_URL']        = f'sqlite:///{_DB}'

from app import create_app
from app.extensions import db
import importlib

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
    """Inyecta sesion Flask-Login en el test client."""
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


# Seed DB
with app.app_context():
    for m in ('app.models.user', 'app.models.content_pipeline',
              'app.models.creative_project', 'app.models.content_proposal'):
        importlib.import_module(m)
    db.create_all()

    from app.models.user import User
    from app.models.creative_project import CreativeProject
    from werkzeug.security import generate_password_hash

    u = User.query.filter_by(dni='99999910').first()
    if not u:
        u = User(username='real_anthropic_test', email='real@qoricash.local',
                 dni='99999910', role='Master', status='Activo')
        u.password_hash = generate_password_hash('Test1234!', method='pbkdf2:sha256')
        u.session_token = str(uuid.uuid4())
        db.session.add(u); db.session.commit()

    _canvas = {"drawflow": {"Home": {"data": {
        "1": {"id": 1, "name": "concepto_creativo",
              "data": {"titulo": "Por que usar una casa de cambio digital",
                       "idea": "Ventajas de QoriCash frente a la banca tradicional",
                       "status": "idle", "status_text": "Sin ejecutar", "preview": ""},
              "class": "nodo-concepto_creativo", "html": "concepto_creativo",
              "typenode": False,
              "inputs": {},
              "outputs": {"output_1": {"connections": [{"node":"2","input":"input_1"}]}},
              "pos_x": 80, "pos_y": 180},
        "2": {"id": 2, "name": "resultado_final",
              "data": {"titulo": "Publicacion Instagram", "red_social": "instagram",
                       "formato": "post", "status": "idle",
                       "status_text": "Sin ejecutar", "preview": ""},
              "class": "nodo-resultado_final", "html": "resultado_final",
              "typenode": False,
              "inputs": {"input_1": {"connections": [{"node":"1","output":"output_1"}]}},
              "outputs": {}, "pos_x": 500, "pos_y": 180},
    }}}}

    p = CreativeProject.query.filter_by(nombre='Prueba Real Anthropic').first()
    if not p:
        p = CreativeProject(nombre='Prueba Real Anthropic', pilar='marca',
                             estado='en_desarrollo', canvas_data=_canvas,
                             created_by=u.id)
        db.session.add(p); db.session.commit()
    else:
        p.canvas_data = _canvas; db.session.commit()
    PROY_ID = p.id
    USER_ID = u.id
    print(f'[REAL] DB={_DB}  proyecto_id={PROY_ID}  key={ANTHROPIC_KEY[:12]}...')


c = app.test_client()
_login_as(c, USER_ID)

section('§1 — Nodo concepto_creativo con Anthropic real')

r1 = c.post(
    f'/contenido/api/proyectos/{PROY_ID}/nodo/1/ejecutar',
    json={
        'node_type': 'concepto_creativo',
        'node_data': {
            'titulo': 'Por que usar una casa de cambio digital',
            'idea': 'Ventajas de QoriCash frente a la banca tradicional',
        },
        'input_context': {},
        'instruccion': '',
    },
    content_type='application/json',
)
r1_data = json.loads(r1.data)
chk('V1a status 200', r1.status_code == 200, f'status={r1.status_code}')
chk('V1b ok=True', r1_data.get('ok'), f"ok={r1_data.get('ok')}")

resultado = r1_data.get('resultado', '')
result_text = str(resultado)
chk('V1c resultado no vacio', len(result_text.strip()) > 50, f'len={len(result_text)}')

section('§2 — Afirmaciones respaldadas')

text_lower = result_text.lower()

mentions_brand = 'qoricash' in text_lower or 'casa de cambio' in text_lower
chk('V2a menciona QoriCash o "casa de cambio"', mentions_brand, result_text[:100])

makes_reg_claim = any(w in text_lower for w in ('registrada', 'autorizada', 'regulada', 'supervisada'))
sbs_present     = 'sbs' in text_lower
reg_ok = (not makes_reg_claim) or sbs_present
chk('V2b claims regulatorios coherentes (SBS si aplica)', reg_ok,
    f'reg_claim={makes_reg_claim} sbs={sbs_present}')

no_banned_code = 'codigo 4801' not in text_lower and '4801' not in text_lower
chk('V2c sin codigo 4801 (claim prohibido)', no_banned_code)

import re
invented_clients = bool(re.search(
    r'\b(1\d{3,}|[2-9]\d{3,})\s*(clientes|usuarios|empresas)\b', text_lower))
chk('V2d sin cifras de clientes inventadas', not invented_clients,
    'detectado' if invented_clients else 'ninguno')

section('§3 — Tono de marca')

spanish_words = sum(1 for w in ['de', 'la', 'el', 'en', 'con', 'para', 'por', 'que']
                    if f' {w} ' in text_lower)
chk('V3a en espanol (palabras comunes)', spanish_words >= 3,
    f'indicadores_es={spanish_words}')
chk('V3b longitud minima 100 chars', len(result_text) >= 100, f'len={len(result_text)}')

tokens = r1_data.get('tokens_usados', 0)
chk('V3c tokens_usados > 0 (llamada real, no mock)', tokens > 0, f'tokens={tokens}')

section('§4 — resultado_final crea borrador')

r4 = c.post(
    f'/contenido/api/proyectos/{PROY_ID}/nodo/2/ejecutar',
    json={
        'node_type': 'resultado_final',
        'node_data': {
            'titulo': 'Publicacion Instagram QoriCash',
            'red_social': 'instagram',
            'formato': 'post',
            'contenido': result_text[:2000],
        },
        'input_context': {'nodo_1': result_text[:2000]},
    },
    content_type='application/json',
)
r4_data = json.loads(r4.data)
chk('V4a status 200', r4.status_code == 200, f'status={r4.status_code}')
chk('V4b ok=True', r4_data.get('ok'), str(r4_data)[:80])

propuesta_id = r4_data.get('resultado', {}).get('propuesta_id')
chk('V4c propuesta_id retornado', propuesta_id is not None, f'propuesta_id={propuesta_id}')

with app.app_context():
    from app.models.content_proposal import ContentProposal
    prop = ContentProposal.query.get(propuesta_id) if propuesta_id else None
    chk('V4d propuesta existe en DB',         prop is not None)
    chk('V4e propuesta.status = "borrador"',  prop and prop.status == 'borrador',
        f'status={prop.status if prop else "N/A"}')
    chk('V4f propuesta.proyecto_id correcto', prop and prop.proyecto_id == PROY_ID,
        f'proyecto_id={prop.proyecto_id if prop else "N/A"}')

section('§5 — Exportar ZIP')

r5 = c.get(f'/contenido/api/proyectos/{PROY_ID}/exportar/zip')
chk('V5a status 200',         r5.status_code == 200,
    f'status={r5.status_code}')
chk('V5b Content-Type ZIP',   'zip' in r5.content_type.lower(),
    f'content_type={r5.content_type}')

if r5.status_code == 200:
    try:
        buf = io.BytesIO(r5.data)
        with zipfile.ZipFile(buf, 'r') as zf:
            names = zf.namelist()
        chk('V5c ZIP valido y abre',              True, f'{len(names)} archivos')
        chk('V5d ZIP contiene al menos 1 archivo', len(names) >= 1,
            ', '.join(names[:3]))
        has_content = any(n.endswith('.json') or n.endswith('.txt') for n in names)
        chk('V5e ZIP contiene .json o .txt',       has_content, str(names[:4]))
    except Exception as ex:
        chk('V5c ZIP valido y abre', False, str(ex)[:60])
        chk('V5d ZIP contiene archivos', False)
        chk('V5e ZIP con .json/.txt', False)

# Resumen
print(f'\n{"="*65}')
print('  Resumen — test_real_anthropic')
print('='*65)
passed = sum(1 for icon, _, _ in RESULTS if icon == 'PASS')
failed = sum(1 for icon, _, _ in RESULTS if icon == 'FAIL')
for icon, label, detail in RESULTS:
    print(f'  [{icon}] {label}' + (f' — {detail}' if detail else ''))
print(f'\n  {passed}/{len(RESULTS)} PASS  ({failed} FAIL)')

import pathlib
pathlib.Path(_DB).unlink(missing_ok=True)
pathlib.Path(_DB + '-shm').unlink(missing_ok=True)
pathlib.Path(_DB + '-wal').unlink(missing_ok=True)

sys.exit(0 if failed == 0 else 1)
