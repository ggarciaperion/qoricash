"""Contrato de las rutas CRM en Flask aislado con almacenamiento y Meta simulados."""
import ast
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from flask import Flask, request, jsonify

def test_control_conversacion():
    app = Flask(__name__)
    app.testing = True
    session = SimpleNamespace(assigned_to=None, estado_atencion='bot', bot_pausado=False)
    model = MagicMock()
    model.query.filter_by.return_value.with_for_update.return_value.first.return_value = session
    users = MagicMock()
    me = SimpleNamespace(id=12, username='demo')
    users.query.get.return_value = me
    http = MagicMock()
    http.post.return_value.status_code = 200
    messages = MagicMock()
    messages.query.filter.return_value.order_by.return_value.first.return_value = None
    env = dict(request=request, jsonify=jsonify, current_user=me, http_req=http, db=MagicMock(),
               WA_API_URL='https://example.invalid', WA_ACCESS_TOKEN='mock', WaMessage=messages, log=MagicMock())
    path = Path('app/routes/crm.py')
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.FunctionDef) and node.name in ('api_asignar','api_enviar','api_resolver'):
            node.decorator_list = []
            exec(compile(ast.Module([node],[]),str(path),'exec'),env)
            app.add_url_rule('/'+node.name+('/<numero>' if node.name=='api_resolver' else ''),node.name,env[node.name],methods=['POST'])
    number = '+51900000101'
    with patch.dict(sys.modules,{'app.models.wa_bot_session':SimpleNamespace(WaBotSession=model),
                                  'app.models.user':SimpleNamespace(User=users)}):
        c = app.test_client()
        def post(action):
            return c.post('/api_asignar',json=dict(numero=number,accion=action))
        def send():
            return c.post('/api_enviar',json=dict(numero=number,mensaje='prueba'))
        assert post('tomar').status_code == 200 and session.bot_pausado
        assert post('devolver').status_code == 200 and not session.bot_pausado
        assert send().status_code == 200 and session.assigned_to == 12 and session.bot_pausado
        assert http.post.call_args.kwargs['json']['to'] == number[1:]
        session.assigned_to = 99
        assert post('tomar').status_code == post('devolver').status_code == 409
        assert send().status_code == 409
        assert c.post('/api_resolver/'+number).status_code == 409
        assert http.post.call_count == 1
        session.assigned_to = 12
        assert c.post('/api_resolver/'+number).status_code == 200
        assert session.assigned_to is None and not session.bot_pausado
