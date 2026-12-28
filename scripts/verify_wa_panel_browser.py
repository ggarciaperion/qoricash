"""Run from a Flask checkout using Python, Jinja2 and Playwright Chromium. No external requests."""
import os,json,sys
from pathlib import Path
from urllib.parse import urlsplit,unquote
from jinja2 import Environment, DictLoader
from playwright.sync_api import sync_playwright
base=Path('app')
files={ext:(base/('templates' if ext=='html' else 'static')/'wa_unificado'/('centro.'+ext)).read_text() for ext in ('html','js','css')}
template=Environment(autoescape=True,loader=DictLoader({'base.html':'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0} button,input,textarea,select{font:inherit}</style>{% block extra_css %}{% endblock %}{% block content %}{% endblock %}{% block extra_js %}{% endblock %}','panel':files['html']})).get_template('panel')
A,B='+51900000101','+51900000102'
html=template.render(numero_inicial=A,user_role='Master',wa_fecha_hoy='Simulación local',wa_marketing_on=False,url_for=lambda name,filename:'/'+filename)
def run(browser,width):
 page=browser.new_page(viewport={'width':width,'height':880})
 page.set_default_timeout(4000)
 errors=[]
 page.on('pageerror',lambda e:errors.append(str(e)))
 page.on('dialog',lambda dialog: dialog.accept())
 def route(r):
  u=urlsplit(r.request.url)
  if u.hostname!='prueba.invalid':return r.abort()
  if u.path=='/':return r.fulfill(content_type='text/html',body=html)
  if u.path.endswith('.js'):return r.fulfill(content_type='application/javascript',body=files['js'])
  if u.path.endswith('.css'):return r.fulfill(content_type='text/css',body=files['css'])
  r.abort()
 page.route('**/*',route)
 page.add_init_script("""window.A='+51900000101';window.B='+51900000102';
 window.posts=[];window.paused=false;
 window.fetch=async (url,opt={})=>{
   const n=decodeURIComponent(url.split('?')[0].split('/').pop()), a=n===A;
   const c=a?'Valeria Ríos':'Carlos Peña';
   const json=x=>({json:async()=>x});
   if(opt.method==='POST'){
     posts.push([url,JSON.parse(opt.body)]);
     if(url.includes('/api/asignar'))paused=JSON.parse(opt.body).accion==='tomar';
     if(window.fail){window.fail=false;return json({ok:false})}
     return json({ok:true,bot_pausado:paused});
   }
   if(url.includes('conversaciones'))return json({conversaciones:[{numero:A,nombre:'Valeria Ríos',ultimo:'¿Me ayuda un asesor?',estado_atencion:'esperando'},{numero:B,nombre:'Carlos Peña',ultimo:'Gracias',estado_atencion:'bot'}]});
   if(url.includes('mensajes/')){
     if(a && window.delay) await new Promise(resolve=>{window.release=resolve});
     return json({mensajes:[{direccion:'entrante',mensaje:a?'¿Me ayuda un asesor?':'Gracias',created_at:'2026-12-27T15:00:00Z'}],sesion_info:{nombre_guardado:c}})}
   if(url.includes('actividades/') && window.slowCard && a) await new Promise(resolve=>{window.resumeCard=resolve});
   if(url.includes('actividades/'))return json({ok:true,sesion:{nombre_guardado:c},bot:{ok:true,bot_pausado:paused,estado_atencion:paused?'en_atencion':a?'esperando':'bot'},cliente_info:{tipo:a?'cliente':'prospecto',razon_social:a?'Andes Textil':'Lima Café',doc_tipo:'RUC',doc:'20000000010',email:'contacto@example.com'},campanas:[]});

   if(url.includes('prospectos?'))return json({ok:true,total:1,prospectos:[{numero:'900000102',nombre:'Carlos Peña'}]});
   return json({ok:true,marketing_enabled:false});
 };""")
 page.goto('https://prueba.invalid/')
 L=page.locator
 L('#wacMensajeInput').wait_for()
 assert L('.wac-conv-item').count()==2 and 'Andes Textil' in L('#wacFichaContenido').inner_text()
 assert '20000000010' in L('#wacFichaContenido').inner_text()
 assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
 if os.getenv('EVIDENCE'):page.screenshot(path=os.getenv('EVIDENCE')+'/'+str(width)+'.png',full_page=True)
 inp=L('#wacMensajeInput')
 inp.fill('público')
 L('#wacBtnNotaToggle').click()
 assert inp.input_value()==''
 inp.fill('privado')
 page.evaluate('WacSeleccionar(B)')
 assert inp.input_value()==''
 page.evaluate('WacSeleccionar(A)')
 assert inp.input_value()=='privado' and L('#wacNotaModeIndicator').is_visible()
 L('#wacBtnEnviar').click()
 assert page.evaluate('posts[0]')==['/crm/api/nota',{'numero':A,'texto':'privado'}]
 L('#wacBtnNotaToggle').click()
 assert inp.input_value()=='público'
 page.evaluate('window.fail=true')
 L('#wacBtnEnviar').click()
 assert inp.input_value()=='público'
 page.evaluate('window.slowCard=true;window.pendingCard=WacSeleccionar(A);void 0')
 L('#wacMensajesArea').get_by_text('¿Me ayuda un asesor?').wait_for()
 assert not L('#wacMensajeInput').is_visible() and L('#wacBtnBotToggle').is_disabled()
 page.evaluate('WacSeleccionar(B)')
 page.evaluate('resumeCard();window.pendingCard')
 assert 'Lima Café' in L('#wacFichaContenido').inner_text()
 page.evaluate('window.slowCard=false')
 page.evaluate('window.delay=true;window.late=WacSeleccionar(A);void 0')
 assert 'Andes Textil' in L('#wacFichaContenido').inner_text()
 assert not L('#wacMensajeInput').is_visible()
 page.evaluate('WacSeleccionar(B)')
 page.evaluate('release();window.late')
 assert 'Gracias' in L('#wacMensajesArea').inner_text() and 'Lima Café' in L('#wacFichaContenido').inner_text()
 inp.fill('mensaje B');L('#wacBtnEnviar').click()
 assert page.evaluate('posts.at(-1)')==['/crm/api/enviar',{'numero':B,'mensaje':'mensaje B'}]
 L('#wacBtnBotToggle').click()
 assert L('#wacBotLabel').inner_text()=='Devolver al bot'
 L('#wacBtnBotToggle').click()
 assert L('#wacBotLabel').inner_text()=='Tomar chat'
 L('[data-tab=prospectos]').click()
 L('.wac-prosp-row').click()
 assert 'Gracias' in L('#wacMensajesArea').inner_text()
 assert not errors,errors
 print(width,'OK · bandeja, ficha, borradores, nota, fallo de envío, carrera A/B, destinatario, bot y prospecto')
 page.close()
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.getenv('CHROMIUM') or None)
 for width in (1440,1280,768,390): run(b,width)
 b.close()
