"""Pruebas aisladas sobre las funciones originales extraídas con AST. Sin comunicaciones."""
import ast,time
from unittest.mock import Mock
from urllib.parse import urlparse,parse_qs
from pathlib import Path
g=dict(_time=time,_alerta_cache={},_ALERTA_TTL=300,send_buttons=Mock(),log=Mock(),
       _notificar_admins_email=Mock(),ADMIN_WA_NUMEROS=['demo1','demo2'],ADMIN_ALERT_TEMPLATE='demo',
       WA_API_URL='https://example.invalid',_headers=lambda:{}, requests=Mock())
for node in ast.parse(Path('app/services/wa_bot.py').read_text()).body:
    if isinstance(node,ast.FunctionDef) and node.name in ('_alerta_ya_enviada','_flujo_asesor','_notificar_admins_wa'):
        exec(compile(ast.Module([node],[]),'wa_bot.py','exec'),g)
post=g['requests'].post
post.side_effect=[Mock(ok=True),Mock(ok=True),TimeoutError(),TimeoutError(),Mock(ok=True)]
for event in ('evt1','evt1','evt2'):
    g['_flujo_asesor']('+51900000101',wa_id=event)
assert [x.kwargs['json']['to'] for x in post.call_args_list]==['demo1','demo2','demo1','demo1','demo2']
assert g['_notificar_admins_email'].call_count==2
url=g['_notificar_admins_email'].call_args.args[1].split()[-1]
assert parse_qs(urlparse(url).query)['numero']==['+51900000101']
print('OK · URL, dos eventos distintos, duplicado, fallo del primer destino, segundo destino y llamada al correo')
