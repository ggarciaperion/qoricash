"""Regression test on disposable PostgreSQL. Run python scripts/verify_wa_latency.py."""
import verify_wa_postgres as h
from sqlalchemy import event
from time import perf_counter


def exercise(app, url):
    c = app.test_client()
    db = h.db
    n = '900000101'
    number = '+51' + n
    db.session.add(h.User(id=1, username='demo', password_hash='x',
                          email='demo@example.invalid', role='Master', dni='00000000'))
    db.session.add(h.Base(numero=n, nombre='Demo', empresa='Empresa Demo'))
    db.session.commit()
    with c.session_transaction() as session:
        session['_user_id'] = '1'
    calls = []

    @event.listens_for(db.engine, 'before_cursor_execute')
    def record(*args):
        calls.append(1)

    def measure(path, panel=True):
        calls.clear()
        start = perf_counter()
        res = c.get('/crm/api/' + path + '/' + number + ('?formato=panel' if panel else ''))
        elapsed = (perf_counter() - start) * 1000
        print(path, 'panel' if panel else 'legacy', len(calls), 'SQL', round(elapsed, 1), 'ms')
        assert res.status_code == 200
        return res.json, len(calls)

    for i in range(151):
        db.session.add(h.WaMessage(numero=number, direccion='entrante', mensaje=str(i)))
        if i in (0, 150):
            db.session.commit()
            data, count = measure('mensajes')
            if i == 0:
                small = count
    assert len(data['mensajes']) == 150
    assert all(m['leido'] for m in data['mensajes'])
    assert not h.WaMessage.query.filter_by(leido=False).count()
    full, legacy = measure('mensajes', False)
    assert full['mensajes'] == data['mensajes'] and 'operaciones' in full
    card, compact = measure('actividades')
    old, complete = measure('actividades', False)
    for key in ('cliente_info', 'seguimiento', 'campanas'):
        assert card[key] == old[key]
    assert card['bot'] == c.get('/crm/api/bot-status/' + number).json
    assert count <= small + 1 and count < 10 and legacy < 25
    assert compact < complete


h.exercise = exercise
h.run()
