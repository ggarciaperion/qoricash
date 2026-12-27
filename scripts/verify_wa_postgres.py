"""Run standalone from repo root with pgserver, flask-sqlalchemy, flask-login, flask-wtf.
Uses a disposable local Postgres, the project models and blueprints, never production.
"""
import os,sys,tempfile,types,importlib,json,hmac,hashlib,threading
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch
import pgserver
from flask import Flask
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from jinja2 import ChoiceLoader,DictLoader

root=Path(__file__).resolve().parents[1]
os.environ.update(SYNC_API_KEY='test-local',WA_MARKETING_ENABLED='true',WA_APP_SECRET='fake-local',WA_ACCESS_TOKEN='',WA_PHONE_NUMBER_ID='12345')
for name in ('app','app.models','app.routes','app.services','app.utils'):
    mod=types.ModuleType(name)
    mod.__path__=[str(root/name.replace('.','/'))]
    sys.modules[name]=mod
extensions=types.ModuleType('app.extensions')
db=extensions.db=SQLAlchemy()
extensions.csrf=CSRFProtect()
sys.modules['app.extensions']=extensions
for name in ('user','client','operation','audit_log','prospecto','wa_tarea'):
    importlib.import_module('app.models.'+name)
from app.routes import crm,wa_prospectos,wa_comercial,wa_unificado
from app.models.user import User
from app.models.wa_prospecto_base import WaProspectoBase as Base
from app.models.wa_campana_prospecto import WaCampanaProspecto as Envio
from app.models.wa_message import WaMessage
from app.models.wa_commercial_config import WaCommercialConfig as Config
from app.services.wa_seguimiento import seguimiento,vincular_respuesta
from app.utils.formatters import now_peru
from datetime import timedelta

def create_app(cfg):
    app=Flask('isolated',root_path=str(root/'app'))
    app.config.update(cfg)
    db.init_app(app)
    lm=LoginManager(app)
    lm.user_loader(lambda uid:db.session.get(User,int(uid)))
    for bp in (crm.crm_bp,wa_prospectos.wa_prospectos_bp,wa_unificado.wa_unificado_bp,wa_comercial.wa_comercial_bp):
        app.register_blueprint(bp)
    app.jinja_loader=ChoiceLoader([DictLoader({'base.html':'<!DOCTYPE html><meta name="viewport" content="width=device-width,initial-scale=1">{% block extra_css %}{% endblock %}{% block content %}{% endblock %}{% block extra_js %}{% endblock %}'}),app.jinja_loader])
    return app

sys.modules['app'].create_app=create_app

def run():
    with tempfile.TemporaryDirectory() as td,ExitStack() as stack:
        import socket,subprocess,secrets
        binaries=Path(pgserver.__file__).parent/'pginstall'/'bin'
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port=sock.getsockname()[1]
        password=secrets.token_hex(16)
        pw=Path(td)/'pw'
        pw.write_text(password+'\n')
        data=Path(td)/'data'
        subprocess.run([binaries/'initdb','-D',data,'-A','scram-sha-256','-U','qatest','--pwfile',pw,'-E','UTF8','--locale=C'],check=True,stdout=subprocess.DEVNULL)
        pg=[binaries/'pg_ctl','-D',data,'-w']
        subprocess.run(pg+['-l',Path(td)/'pglog','-o',f"-p {port} -h 127.0.0.1 -c unix_socket_directories='' ",'start'],check=True)
        stack.callback(subprocess.run,pg+['stop'],check=True)
        app=create_app(dict(TESTING=True,SECRET_KEY='local',SQLALCHEMY_DATABASE_URI=f'postgresql+psycopg2://qatest:{password}@127.0.0.1:{port}/postgres'))
        stack.enter_context(app.app_context())
        stack.callback(db.engine.dispose)
        stack.callback(db.session.remove)
        db.create_all()
        print('OK PostgreSQL')
        from werkzeug.serving import make_server
        server=make_server('127.0.0.1',0,app,threaded=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        stack.callback(server.server_close)
        stack.callback(server.shutdown)
        exercise(app,'http://127.0.0.1:'+str(server.server_port))

def exercise(app,url):
    c=app.test_client()
    n='900000101'
    db.session.add(User(id=1,username='demo',password_hash='x',email='demo@example.invalid',role='Master',dni='00000000'))
    db.session.add(Base(numero=n,nombre='Contacto Demo',empresa='Empresa Demo',ruc='20000000010',email='demo@example.invalid'))
    db.session.commit()
    with c.session_transaction() as s:s['_user_id']='1'
    for path in ['/whatsapp-comercial/','/whatsapp-comercial/api/prospectos','/crm/api/actividades/+51'+n,'/crm/api/conversaciones?formato=panel','/whatsapp-comercial/api/resumen','/whatsapp-comercial/api/config','/whatsapp-comercial/api/estado','/whatsapp-comercial/api/campanas']:
        r=c.get(path)
        assert r.status_code==200,(path,r.status_code,r.data[:250])
    print('OK panel')
    worker=Path(os.environ.get('WA_WORKER_DIR',root/'worker'))
    sys.path.insert(0,str(worker))
    import scheduler_wa_diario as w
    w.FLASK_BASE=url
    key='test-local'
    import motor_wa_fase2 as motor
    motor.FLASK_BASE=url
    dia=now_peru().date().isoformat()
    assert motor.acquire_schedule_lock(key,dia,'A')
    assert not motor.acquire_schedule_lock(key,dia,'B')
    assert not motor.heartbeat_schedule_lock(key,dia,'B')
    assert not motor.release_schedule_lock(key,dia,0,0,0,'B')
    assert motor.heartbeat_schedule_lock(key,dia,'A')
    assert motor.release_schedule_lock(key,dia,1,0,0.25,'A',pausada=True)
    assert motor.acquire_schedule_lock(key,dia,'B')
    assert not motor.release_schedule_lock(key,dia,0,0,0,'A')
    assert motor.release_schedule_lock(key,dia,1,0,0.25,'B')
    assert not motor.acquire_schedule_lock(key,dia,'C')
    print('OK exclusión de Worker paralelo, pausa, reanudación y cierre')
    def mark(i):
        return w._marcar_enviado(key,'51'+n,'m'+str(i),'WA-AUTO-test'+str(i),'3.50','3.60')
    def check():
        return w._verificar_elegible(key,'51'+n,'fase1')
    def webhook(value):
        data=json.dumps({'entry':[{'changes':[{'value':value}]}]}).encode()
        sig='sha256='+hmac.new(b'fake-local',data,hashlib.sha256).hexdigest()
        result=c.post('/crm/webhook',data=data,content_type='application/json',headers={'X-Hub-Signature-256':sig})
        assert result.status_code==200,result.data
        db.session.expire_all()
    def status(i,st):
        webhook({'statuses':[{'id':'m'+str(i),'status':st}]})
    def cycle():
        return seguimiento([n])[n]
    assert w._get_elegibles(key,50)[0]['numero']=='51'+n
    assert check()[0]
    assert not w._verificar_elegible(key,'51'+n,'fase2')[0]
    assert not w._verificar_elegible('bad','51'+n,'fase1')[0]
    Config.set('pausa_activa',True)
    db.session.commit()
    assert not check()[0]
    Config.set('pausa_activa',False)
    db.session.commit()
    print('OK Worker HTTP, sin correo previo, pausa, credenciales y consentimiento fase 2')
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as ex:
        assert all(ex.map(mark,[0,0]))
    assert WaMessage.query.count()==Envio.query.count()==1
    status(0,'failed')
    assert cycle()['contactos']==0
    for i in range(1,4):
        assert mark(i)
        status(i,'read' if i==2 else 'delivered')
        status(i,'delivered')
        status(i,'read')
        status(i,'failed')
        assert mark(i)
        assert cycle()['contactos']==i
    assert cycle()['bloqueo']=='descanso'
    assert check()==(False,'descanso')
    assert Envio.query.count()==WaMessage.query.count()==4
    from app.services import wa_seguimiento as seg
    with patch.object(seg,'now_peru',return_value=now_peru()+timedelta(days=91)):
        assert cycle()['contactos']==0 and not cycle()['bloqueo']
    print('OK concurrencia, fallo, reintentos, lectura antes de entrega y descanso 90 días')
    from unittest.mock import Mock
    fake_bot=types.ModuleType('app.services.wa_bot')
    fake_bot.handle_message=Mock()
    with patch.dict(sys.modules,{'app.services.wa_bot':fake_bot,
            'app.services.notification_service':Mock(),
            'app.services.wa_suscripcion_service':Mock(chatbot_procesar_mensaje=Mock(return_value=None))}),patch.object(crm,'_enviar_notif_wa_email'):
        for phone in (n,n,'900000202'):
            webhook({'messages':[{'from':'51'+phone,'id':'in'+phone,'type':'text','text':{'body':'Consulta'}}]})
        assert fake_bot.handle_message.call_count==2
    assert check()==(False,'respondio')
    assert not seguimiento(['900000202'])['900000202']['bloqueo']
    assert c.get('/crm/api/actividades/+51'+n).json['seguimiento']['bloqueo']=='respondio'
    assert c.get('/whatsapp-comercial/api/prospectos').json['prospectos'][0]['seguimiento']==cycle()
    print('OK respuesta, duplicado entrante, nuevo contacto, ficha y lista coherentes')
    embudo=c.get('/wa-prospectos/api/dashboard/conversiones').json['embudo']
    assert embudo['contactados']==embudo['respondidos']==1
    from app.models.client import Client
    def identidad():
        return c.get('/crm/api/actividades/+51'+n).json['cliente_info']
    assert identidad()['tipo']=='prospecto'
    cliente=Client(document_type='RUC',dni='20000000010',email='client@example.invalid',phone='900000303',razon_social='Empresa Demo')
    db.session.add(cliente)
    db.session.commit()
    assert identidad()['tipo']=='cliente'
    cliente.dni='20000000011'
    cliente.phone='+51 900 000 101; 900000303'
    db.session.commit()
    assert identidad()['tipo']=='requiere_revision'
    assert not c.get('/crm/api/mensajes/+51'+n).json['operaciones']
    cliente.dni='20000000010'
    db.session.commit()
    assert identidad()['tipo']=='cliente'
    print('OK identidades y embudo')
    if os.getenv('CHROMIUM'):
        browser_checks(url,c,n)

def browser_checks(url,c,n):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=os.environ['CHROMIUM'],args=['--disable-gpu'])
        for width in (1440,1280,768,390):
            page=b.new_page(viewport=dict(width=width,height=900))
            page.set_default_timeout(5000)
            errors=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('response',lambda r:errors.append((r.status,r.url)) if r.status>=400 else None)
            page.context.add_cookies([dict(name='session',value=c.get_cookie('session').value,url=url)])
            page.goto(url+'/whatsapp-comercial/?numero=%2B51'+n)
            L=page.locator
            L('#wacMensajeInput').wait_for()
            assert 'Empresa Demo' in L('#wacFichaContenido').inner_text()
            L('#wacBtnBotToggle').click()
            page.wait_for_function("document.querySelector('#wacBotLabel').textContent.includes('Devolver')")
            L('#wacBtnBotToggle').click()
            page.wait_for_function("document.querySelector('#wacBotLabel').textContent.includes('Tomar')")
            L('#wacBtnNotaToggle').click()
            L('#wacMensajeInput').fill('Nota local')
            L('#wacBtnEnviar').click()
            L('#wacMensajesArea').get_by_text('Nota local',exact=False).first.wait_for()
            for tab,selector in [('prospectos','.wac-prosp-row'),('campanas','#wacCampBody tr'),('configuracion','#wacConfigMotor .wac-config-row')]:
                L('[data-tab='+tab+']').click()
                L(selector).first.wait_for()
                if tab=='prospectos':
                    assert 'Respondió' in L('.wac-prosp-row').first.inner_text()
                if tab=='configuracion':
                    assert '3 entregas' in L('#wacConfigMotor').inner_text()
            assert 'Respondieron' in L('#wacCampConvPanel').inner_text()
            assert not errors,errors
            print('OK Chromium',width)
            page.close()
        b.close()

if __name__=='__main__':run()
