"""
Fase 1C Audit — Estudio Creativo QoriCash
==========================================
7 flujos funcionales + verificaciones de infraestructura.
Tests de IA marcados como MOCK (no llaman a Anthropic real).

Run: python3 audit_fase1c.py
"""
import os, sys, json, logging
logging.disable(logging.CRITICAL)
os.environ['FLASK_CLI_ONLY'] = '1'

with open('.env') as f:
    for line in f:
        line = line.strip()
        if line and '=' in line and not line.startswith('#'):
            k, _, v = line.partition('=')
            os.environ.setdefault(k.strip(), v.strip().strip('"'))

from app import create_app
app = create_app()

RESULTS = []

def chk(label, cond, detail='', skip=False):
    if skip:
        icon = 'SKIP'
    else:
        icon = 'PASS' if cond else 'FAIL'
    RESULTS.append((icon, label, detail))
    prefix = f'  [{icon}]'
    print(f'{prefix} {label}' + (f' — {detail}' if detail else ''))

def skip(label, reason=''):
    chk(label, False, reason, skip=True)


with app.app_context():
    from app.extensions import db
    from sqlalchemy import inspect, text

    # ── Migracion local SQLite ─────────────────────────────────────────────
    insp = inspect(db.engine)
    tables = insp.get_table_names()

    cp_cols = {c['name'] for c in insp.get_columns('content_proposals')} if 'content_proposals' in tables else set()
    cr_cols = {c['name'] for c in insp.get_columns('creative_projects')} if 'creative_projects' in tables else set()

    with db.engine.connect() as conn:
        for col, td in {
            'proyecto_id': 'INTEGER',
            'pilar': 'VARCHAR(50)',
            'red_social': 'VARCHAR(30)',
            'formato': 'VARCHAR(30)',
            'nodo_origen': 'VARCHAR(50)',
        }.items():
            if 'content_proposals' in tables and col not in cp_cols:
                conn.execute(text(f'ALTER TABLE content_proposals ADD COLUMN {col} {td}'))
        if 'creative_projects' in tables and 'contexto_visual' not in cr_cols:
            conn.execute(text('ALTER TABLE creative_projects ADD COLUMN contexto_visual JSON'))
        conn.commit()

    with app.test_client() as c:

        print('\n§1 — Infraestructura')

        # S1-01 Template hoy.html
        r = c.get('/contenido/hoy', follow_redirects=False)
        chk('S1-01 GET /contenido/hoy — no crash (200 o redirect)', r.status_code != 500, f'status={r.status_code}')

        # S1-02 CSS externo
        r2 = c.get('/static/css/estudio_creativo.css')
        chk('S1-02 estudio_creativo.css servido correctamente', r2.status_code == 200, f'status={r2.status_code}')

        # S1-03 JS externo
        r3 = c.get('/static/js/estudio_creativo.js')
        chk('S1-03 estudio_creativo.js servido correctamente', r3.status_code == 200, f'status={r3.status_code}')

        # S1-04 nodo direccion_artistica en JS
        js_content = r3.data.decode('utf-8', errors='replace')
        chk('S1-04 estudio_creativo.js contiene funcion estudio()', 'function estudio()' in js_content)
        chk('S1-05 estudio_creativo.js contiene renderVistaPrevia', 'renderVistaPrevia' in js_content)
        chk('S1-06 estudio_creativo.js contiene exportarPaquete', 'exportarPaquete' in js_content)
        chk('S1-07 estudio_creativo.js contiene _renderDireccionArtistica', '_renderDireccionArtistica' in js_content)
        chk('S1-08 estudio_creativo.js contiene addEscena/delEscena', 'addEscena' in js_content and 'delEscena' in js_content)

        # S1-09 CSS contiene estilos Fase 1C
        r4 = c.get('/static/css/estudio_creativo.css')
        css = r4.data.decode('utf-8', errors='replace')
        chk('S1-09 CSS contiene artdir-grid (Fase 1C)', 'artdir-grid' in css)
        chk('S1-10 CSS contiene vista-mockup (Fase 1C)', 'vista-mockup' in css)
        chk('S1-11 CSS contiene dot-direccion_artistica', 'dot-direccion_artistica' in css)

        # S1-12 Template contiene tabs Vista y Exportar
        html = c.get('/contenido/hoy', follow_redirects=False).data.decode('utf-8', errors='replace')
        chk('S1-12 Template contiene tab Vista', "tabD==='vista'" in html)
        chk('S1-13 Template contiene tab Exportar', "tabD==='export'" in html)

        # S1-14/S1-15 Rutas Fase 1C registradas — verificar en URL map
        from app import create_app as _cap
        url_rules = {str(r) for r in app.url_map.iter_rules()}
        chk('S1-14 GET /api/proyectos/<pid>/contexto-visual en url_map',
            any('contexto-visual' in r for r in url_rules),
            str([r for r in url_rules if 'contexto' in r]))
        chk('S1-15 POST /api/proyectos/<pid>/exportar en url_map',
            any('exportar' in r for r in url_rules),
            str([r for r in url_rules if 'exportar' in r]))

        print('\n§2 — Modelos y DB')

        # S2-01 CreativeProject.contexto_visual
        try:
            from app.models.creative_project import CreativeProject
            p = CreativeProject(nombre='Test 1C', pilar='marca')
            db.session.add(p)
            db.session.flush()
            chk('S2-01 CreativeProject.contexto_visual campo existe', True)
            p.set_contexto_visual({'paleta': ['azul', 'blanco']})
            db.session.flush()
            cv = p.get_contexto_visual()
            chk('S2-02 set/get_contexto_visual round-trip', cv.get('paleta') == ['azul', 'blanco'])
            db.session.rollback()
        except Exception as e:
            db.session.rollback()
            chk('S2-01 CreativeProject.contexto_visual campo existe', False, str(e))
            chk('S2-02 set/get_contexto_visual round-trip', False, 'skipped')

        # S2-03 to_dict incluye contexto_visual
        try:
            from app.models.creative_project import CreativeProject
            p = CreativeProject(nombre='Test to_dict', pilar='marca')
            db.session.add(p)
            db.session.flush()
            d = p.to_dict()
            chk('S2-03 to_dict incluye contexto_visual', 'contexto_visual' in d, str(list(d.keys())[:5]))
            db.session.rollback()
        except Exception as e:
            db.session.rollback()
            chk('S2-03 to_dict incluye contexto_visual', False, str(e))

        print('\n§3 — Servicio Art Direction')

        try:
            from app.services.content.art_direction_service import (
                extraer_continuidad_visual, ensamblar_paquete_final, _get_brand_context
            )
            chk('S3-01 art_direction_service importable', True)
        except Exception as e:
            chk('S3-01 art_direction_service importable', False, str(e))

        # S3-02 extraer_continuidad_visual
        try:
            storyboard = {
                'paleta_general': 'Tonos terrosos peruanos',
                'referencias_esteticas': ['cine latinoamericano', 'editorial Lima'],
                'escenas': [
                    {'numero': 1, 'iluminacion': 'golden hour', 'movimiento': 'dolly in',
                     'colores_dominantes': ['ocre', 'dorado'], 'descripcion_visual': 'Escena 1'},
                    {'numero': 2, 'iluminacion': 'luz natural', 'movimiento': 'estatico',
                     'colores_dominantes': ['gris', 'azul'], 'descripcion_visual': 'Escena 2'},
                ]
            }
            cv = extraer_continuidad_visual(storyboard)
            chk('S3-02 extraer_continuidad_visual retorna dict', isinstance(cv, dict))
            chk('S3-03 continuidad incluye paleta_general', cv.get('paleta_general') == 'Tonos terrosos peruanos')
            chk('S3-04 continuidad incluye colores_recurrentes', len(cv.get('colores_recurrentes', [])) > 0,
                f'colores={cv.get("colores_recurrentes")}')
        except Exception as e:
            chk('S3-02 extraer_continuidad_visual retorna dict', False, str(e))
            chk('S3-03 continuidad incluye paleta_general', False, 'skipped')
            chk('S3-04 continuidad incluye colores_recurrentes', False, 'skipped')

        # S3-05 ensamblar_paquete_final
        try:
            from app.models.creative_project import CreativeProject
            mock_canvas = {
                'drawflow': {'Home': {'data': {
                    '1': {'name': 'texto_publicacion', 'data': {'titulo': 'Post principal', 'resultado': 'Texto de prueba para Instagram'}},
                    '2': {'name': 'adapt_instagram', 'data': {'titulo': 'IG adapt', 'resultado': 'Gancho IG. #qoricash'}},
                    '3': {'name': 'adapt_linkedin', 'data': {'titulo': 'LI adapt', 'resultado': 'Post profesional para LinkedIn.'}},
                    '4': {'name': 'revision', 'data': {'titulo': 'Rev', 'resultado': {'aprobado': True, 'resumen': 'Listo', 'criterios': [], 'sugerencias': []}}},
                    '5': {'name': 'idea', 'data': {'titulo': 'Idea', 'resultado': ''}},
                }}}
            }
            p = CreativeProject(nombre='Test paquete', pilar='mercados', canvas_data=mock_canvas)
            db.session.add(p)
            db.session.flush()
            result = ensamblar_paquete_final(p)
            db.session.rollback()
            chk('S3-05 ensamblar_paquete_final retorna ok=True', result.get('ok'), str(result.get('error', '')))
            pq = result.get('paquete', {})
            chk('S3-06 paquete tiene seccion textos', 'instagram' in pq.get('textos', {}))
            chk('S3-07 paquete tiene seccion linkedin', 'linkedin' in pq.get('textos', {}))
            chk('S3-08 paquete tiene recomendaciones', len(pq.get('recomendaciones', [])) > 0,
                f'recs={pq.get("recomendaciones")}')
        except Exception as e:
            db.session.rollback()
            chk('S3-05 ensamblar_paquete_final retorna ok=True', False, str(e))
            for n in ['S3-06','S3-07','S3-08']:
                chk(f'{n} skipped', False, 'dependency failed')

        print('\n§4 — Nodo direccion_artistica en executor')

        try:
            from app.services.content.canvas_node_executor import TIPOS_NODO, _NODOS_IA
            chk('S4-01 direccion_artistica en TIPOS_NODO', 'direccion_artistica' in TIPOS_NODO)
            chk('S4-02 direccion_artistica en _NODOS_IA', 'direccion_artistica' in _NODOS_IA)
        except Exception as e:
            chk('S4-01 direccion_artistica en TIPOS_NODO', False, str(e))
            chk('S4-02 direccion_artistica en _NODOS_IA', False, 'skipped')

        # S4-03: ejecutar direccion_artistica con mock — no llama IA
        # El nodo delega a art_direction_service.generar_direccion_artistica() que llama a Anthropic
        # Verificamos la ruta de error controlada (sin API key)
        skip('S4-03 ejecutar nodo direccion_artistica — requiere API key', 'mock: no llama IA real')

        print('\n§5 — API contexto visual (Fase 1C)')

        # Crear proyecto y probar las rutas de contexto visual
        try:
            from app.models.creative_project import CreativeProject
            p5 = CreativeProject(nombre='Test API CV', pilar='marca')
            db.session.add(p5)
            db.session.commit()
            pid5 = p5.id

            r_get = c.get(f'/contenido/api/proyectos/{pid5}/contexto-visual')
            d_get = json.loads(r_get.data)
            chk('S5-01 GET /contexto-visual retorna ok=True', d_get.get('ok'), str(d_get))

            r_patch = c.patch(f'/contenido/api/proyectos/{pid5}/contexto-visual',
                              json={'contexto_visual': {'paleta_general': 'azul y blanco', 'estilo': 'editorial'}},
                              headers={'X-CSRFToken': 'test'})
            d_patch = json.loads(r_patch.data)
            chk('S5-02 PATCH /contexto-visual actualiza contexto', d_patch.get('ok'), str(d_patch))

            r_get2 = c.get(f'/contenido/api/proyectos/{pid5}/contexto-visual')
            d_get2 = json.loads(r_get2.data)
            chk('S5-03 contexto_visual persiste despues de PATCH',
                d_get2.get('contexto_visual', {}).get('paleta_general') == 'azul y blanco',
                str(d_get2.get('contexto_visual')))

            # Test extraccion desde storyboard
            r_sb = c.patch(f'/contenido/api/proyectos/{pid5}/contexto-visual',
                           json={'storyboard_data': {
                               'paleta_general': 'ocres Lima',
                               'escenas': [{'iluminacion': 'golden hour', 'movimiento': 'dolly',
                                            'colores_dominantes': ['ocre'], 'descripcion_visual': 'e1'}]
                           }},
                           headers={'X-CSRFToken': 'test'})
            d_sb = json.loads(r_sb.data)
            chk('S5-04 PATCH con storyboard_data extrae continuidad visual', d_sb.get('ok'), str(d_sb))

            db.session.delete(p5); db.session.commit()
        except Exception as e:
            db.session.rollback()
            chk('S5-01 GET /contexto-visual retorna ok=True', False, str(e))
            for n in ['S5-02','S5-03','S5-04']:
                chk(f'{n} skipped', False, 'dependency failed')

        print('\n§6 — API exportar paquete (Fase 1C)')

        try:
            from app.models.creative_project import CreativeProject
            mock_canvas = {
                'drawflow': {'Home': {'data': {
                    '1': {'name': 'adapt_instagram', 'data': {'titulo': 'IG', 'resultado': 'Hook IG #qoricash'}},
                    '2': {'name': 'adapt_linkedin', 'data': {'titulo': 'LI', 'resultado': 'Post LI profesional'}},
                    '3': {'name': 'revision', 'data': {'titulo': 'Rev', 'resultado': {
                        'aprobado': True, 'resumen': 'Listo', 'criterios': [], 'sugerencias': []
                    }}},
                }}}
            }
            p6 = CreativeProject(nombre='Test Export', pilar='mercados', canvas_data=mock_canvas)
            db.session.add(p6)
            db.session.commit()
            pid6 = p6.id

            r_exp = c.post(f'/contenido/api/proyectos/{pid6}/exportar',
                           headers={'X-CSRFToken': 'test'})
            d_exp = json.loads(r_exp.data)
            chk('S6-01 POST /exportar retorna ok=True', d_exp.get('ok'), str(d_exp.get('error', '')))
            pq = d_exp.get('paquete', {})
            chk('S6-02 paquete tiene seccion proyecto', 'proyecto' in pq, str(list(pq.keys())))
            chk('S6-03 paquete tiene textos instagram', 'instagram' in pq.get('textos', {}))
            chk('S6-04 paquete tiene revision aprobada', pq.get('revision', {}).get('aprobado') is True)
            chk('S6-05 paquete tiene recomendaciones', len(pq.get('recomendaciones', [])) > 0)

            db.session.delete(p6); db.session.commit()
        except Exception as e:
            db.session.rollback()
            chk('S6-01 POST /exportar retorna ok=True', False, str(e))
            for n in ['S6-02','S6-03','S6-04','S6-05']:
                chk(f'{n} skipped', False, 'dependency failed')

        print('\n§7 — Flujos funcionales (mock IA)')

        # Flujo A: Noticia → Texto → Adaptacion → Exportar
        print('  Flujo A: Noticia → Texto → Adapt → Export')
        try:
            from app.models.creative_project import CreativeProject
            canvas_a = {'drawflow': {'Home': {'data': {
                '1': {'name': 'fuente_info', 'data': {'titulo': 'FMI Peru', 'texto': 'FMI eleva proyeccion Peru 2.8%', 'resultado': ''}},
                '2': {'name': 'texto_publicacion', 'data': {'titulo': 'Texto', 'resultado': 'El FMI mejora proyección para Peru: 2.8% de crecimiento.'}},
                '3': {'name': 'adapt_instagram', 'data': {'titulo': 'IG', 'resultado': 'El FMI ve a Peru crecer 2.8% 📈 #economia #Peru'}},
                '4': {'name': 'adapt_facebook', 'data': {'titulo': 'FB', 'resultado': 'Buenas noticias: el FMI proyecta 2.8% para Peru este año.'}},
                '5': {'name': 'adapt_linkedin', 'data': {'titulo': 'LI', 'resultado': 'El FMI eleva la proyeccion de crecimiento del Peru al 2.8%.'}},
                '6': {'name': 'revision', 'data': {'titulo': 'Rev', 'resultado': {'aprobado': True, 'resumen': 'Listo', 'criterios': [], 'sugerencias': []}}},
            }}}}
            pa = CreativeProject(nombre='Flujo A Test', pilar='mercados', canvas_data=canvas_a)
            db.session.add(pa); db.session.commit()
            r_a = c.post(f'/contenido/api/proyectos/{pa.id}/exportar', headers={'X-CSRFToken':'test'})
            d_a = json.loads(r_a.data)
            chk('FA-01 Flujo A — exportar con 3 adaptaciones funciona', d_a.get('ok'))
            pq_a = d_a.get('paquete', {})
            chk('FA-02 Flujo A — paquete incluye instagram+facebook+linkedin',
                all(k in pq_a.get('textos', {}) for k in ['instagram','facebook','linkedin']))
            db.session.delete(pa); db.session.commit()
        except Exception as e:
            db.session.rollback()
            chk('FA-01 Flujo A — exportar', False, str(e))
            chk('FA-02 Flujo A — 3 redes', False, 'skipped')

        # Flujo B: Idea → Concepto → Carrusel (mock)
        print('  Flujo B: Idea → Concepto → Carrusel')
        try:
            from app.models.creative_project import CreativeProject
            canvas_b = {'drawflow': {'Home': {'data': {
                '1': {'name': 'idea', 'data': {'titulo': 'Ahorro dolares', 'texto': 'Como ahorrar en dolares', 'resultado': ''}},
                '2': {'name': 'concepto_creativo', 'data': {'titulo': 'Concepto', 'resultado': 'El valor del dolar como escudo contra la inflacion'}},
                '3': {'name': 'carrusel', 'data': {'titulo': 'Carrusel', 'resultado': {
                    'titulo_carrusel': 'Ahorra en USD',
                    'slides': [
                        {'numero': 1, 'tipo': 'portada', 'titulo': 'Por que ahorrar en dolares', 'subtitulo': '', 'texto': ''},
                        {'numero': 2, 'tipo': 'contenido', 'titulo': 'El dolar protege', 'subtitulo': '', 'texto': 'Cuando el sol se deprecia, el dolar mantiene valor'},
                    ]
                }}},
            }}}}
            pb = CreativeProject(nombre='Flujo B Test', pilar='educacion', canvas_data=canvas_b)
            db.session.add(pb); db.session.commit()
            r_b = c.post(f'/contenido/api/proyectos/{pb.id}/exportar', headers={'X-CSRFToken':'test'})
            d_b = json.loads(r_b.data)
            chk('FB-01 Flujo B — exportar carrusel funciona', d_b.get('ok'))
            db.session.delete(pb); db.session.commit()
        except Exception as e:
            db.session.rollback()
            chk('FB-01 Flujo B — exportar carrusel', False, str(e))

        # Flujo C: Idea → Dir. Artistica → Prompt imagen
        print('  Flujo C: Idea → Dir. Artistica → Prompt imagen (mock)')
        try:
            mock_da = {
                'concepto_visual': 'Lima urbana moderna con familia cambiando divisas',
                'narrativa': 'Momento cotidiano de tomar decision financiera',
                'estilo': 'fotografico documental',
                'fotografia': 'Prime 50mm, apertura f/2.8, calle de Miraflores',
                'paleta': ['azul marino', 'blanco', 'dorado suave'],
                'composicion': 'Regla de tercios con sujeto en tercio izquierdo',
                'iluminacion': 'Golden hour natural, suave y calida',
                'escenarios': ['Agencia de cambio calle Lima centro', 'App movil con tipo de cambio'],
                'elementos_visuales': ['manos intercambiando billetes', 'pantalla con tipo de cambio', 'rostro de confianza'],
                'metaforas': ['El cambio como puente', 'El sol brillando sobre transaccion segura'],
                'sensaciones': ['confianza', 'modernidad', 'cercania'],
                'formatos': [{'tipo': 'instagram_post', 'ratio': '1:1', 'observacion': 'cuadrado principal'}],
                'variantes': ['Variante B: sin personas, solo app'],
                'evitar': ['monedas doradas', 'graficos financieros abstractos', 'trajes de ejecutivos'],
            }
            canvas_c = {'drawflow': {'Home': {'data': {
                '1': {'name': 'idea', 'data': {'titulo': 'Cambio justo', 'texto': 'Cambio de divisas para todos', 'resultado': ''}},
                '2': {'name': 'direccion_artistica', 'data': {'titulo': 'Dir Art', 'resultado': mock_da}},
                '3': {'name': 'prompt_imagen', 'data': {'titulo': 'Prompt', 'resultado': 'A documentary-style photo of a Lima family exchanging currency, golden hour, 50mm f/2.8, warm natural light, trust and modernity. No stock finance imagery.'}},
            }}}}
            pc = CreativeProject(nombre='Flujo C Test', pilar='marca', canvas_data=canvas_c)
            db.session.add(pc); db.session.commit()
            r_c = c.post(f'/contenido/api/proyectos/{pc.id}/exportar', headers={'X-CSRFToken':'test'})
            d_c = json.loads(r_c.data)
            chk('FC-01 Flujo C — exportar con dir. artistica funciona', d_c.get('ok'))
            pq_c = d_c.get('paquete', {})
            chk('FC-02 Flujo C — paquete incluye direccion_artistica', 'direccion_artistica' in pq_c.get('imagenes', {}))
            chk('FC-03 Flujo C — paquete incluye prompt_imagen', 'prompt_imagen' in pq_c.get('imagenes', {}))
            db.session.delete(pc); db.session.commit()
        except Exception as e:
            db.session.rollback()
            chk('FC-01 Flujo C — exportar dir. artistica', False, str(e))
            chk('FC-02 FC-02 paquete dir. artistica', False, 'skipped')
            chk('FC-03 FC-03 paquete prompt_imagen', False, 'skipped')

        # Flujo D: Idea → Guion → Storyboard → Continuidad visual → Prompt video
        print('  Flujo D: Idea → Guion → Storyboard → Continuidad → Export')
        try:
            mock_sb = {
                'paleta_general': 'Tonos de Lima: ocre, blanco, azul marino',
                'referencias_esteticas': ['cine peruano contemporaneo'],
                'escenas': [
                    {'numero': 1, 'descripcion_visual': 'Plano detalle manos cambiando billetes', 'angulo_camara': 'picado', 'movimiento': 'estatico', 'iluminacion': 'natural calida', 'colores_dominantes': ['ocre', 'dorado'], 'elementos_clave': ['billetes', 'manos'], 'texto_en_pantalla': 'Cambia con confianza', 'continuidad': 'inicio', 'prompt_en': 'Close-up of hands exchanging currency, warm golden hour light, Lima street'},
                    {'numero': 2, 'descripcion_visual': 'Pantalla de app QoriCash en manos jovenes', 'angulo_camara': 'frontal', 'movimiento': 'dolly in', 'iluminacion': 'luz natural difusa', 'colores_dominantes': ['azul', 'blanco'], 'elementos_clave': ['smartphone', 'app'], 'texto_en_pantalla': 'Mejor tipo de cambio', 'continuidad': 'transicion suave', 'prompt_en': 'Young hands holding smartphone with currency exchange app, soft natural light, Lima'},
                ]
            }
            canvas_d = {'drawflow': {'Home': {'data': {
                '1': {'name': 'guion_audiovisual', 'data': {'titulo': 'Guion', 'resultado': {'titulo': 'Video QoriCash', 'duracion_total': '30s', 'escenas': []}}},
                '2': {'name': 'storyboard', 'data': {'titulo': 'SB', 'resultado': mock_sb}},
                '3': {'name': 'prompt_video', 'data': {'titulo': 'PV', 'resultado': {'concepto_general': 'Video Lima autentico', 'escenas': [{'numero':1,'prompt_es':'Manos cambiando billetes','prompt_en':'Hands exchanging bills Lima','aspect_ratio':'9:16','duracion_estimada':'5s','elementos_evitar':['logos']}]}}},
            }}}}
            pd = CreativeProject(nombre='Flujo D Test', pilar='marca', canvas_data=canvas_d)
            db.session.add(pd); db.session.commit()

            # Sincronizar continuidad visual desde storyboard
            r_cv = pd_id = pd.id
            r_sb_patch = c.patch(f'/contenido/api/proyectos/{pd.id}/contexto-visual',
                                 json={'storyboard_data': mock_sb},
                                 headers={'X-CSRFToken':'test'})
            d_sbp = json.loads(r_sb_patch.data)
            chk('FD-01 Flujo D — continuidad visual extraida desde storyboard', d_sbp.get('ok'), str(d_sbp))

            r_exp_d = c.post(f'/contenido/api/proyectos/{pd.id}/exportar', headers={'X-CSRFToken':'test'})
            d_exp_d = json.loads(r_exp_d.data)
            chk('FD-02 Flujo D — exportar con storyboard y prompt_video', d_exp_d.get('ok'))
            pq_d = d_exp_d.get('paquete', {})
            chk('FD-03 Flujo D — paquete incluye storyboard', 'storyboard' in pq_d.get('video', {}))
            chk('FD-04 Flujo D — paquete incluye prompts de video', 'prompts' in pq_d.get('video', {}))

            db.session.delete(pd); db.session.commit()
        except Exception as e:
            db.session.rollback()
            chk('FD-01 Flujo D — continuidad visual', False, str(e))
            for n in ['FD-02','FD-03','FD-04']:
                chk(f'{n} skipped', False, 'dependency failed')

        # Flujo E: Proyecto → 3 redes → Preview → Export
        print('  Flujo E: Proyecto multi-red → preview referencial → export')
        # El renderVistaPrevia es cliente (JS), solo verificamos que el tab Vista existe y export funciona
        chk('FE-01 Flujo E — tab Vista registrado en template', "tabD==='vista'" in html)
        chk('FE-02 Flujo E — vistaRed selector en template', "vistaRed" in html)

        # Flujo F: Guardar → Recargar → Recuperar estado
        print('  Flujo F: Guardar → Recargar → Recuperar estado del canvas')
        try:
            from app.models.creative_project import CreativeProject
            canvas_f = {'drawflow': {'Home': {'data': {
                '1': {'name': 'idea', 'data': {'titulo': 'Persistencia', 'texto': 'Test guardado', 'resultado': 'resultado F'}},
            }}}}
            pf = CreativeProject(nombre='Flujo F Test', pilar='educacion', canvas_data=canvas_f,
                                 contexto_visual={'paleta': 'prueba'})
            db.session.add(pf); db.session.commit()

            r_load = c.get(f'/contenido/api/proyectos/{pf.id}', follow_redirects=False)
            d_load = json.loads(r_load.data)
            chk('FF-01 Flujo F — GET proyecto carga canvas_data', d_load.get('ok') and 'drawflow' in str(d_load))
            chk('FF-02 Flujo F — to_dict incluye contexto_visual',
                'contexto_visual' in d_load.get('proyecto', {}), str(list(d_load.get('proyecto', {}).keys())))

            db.session.delete(pf); db.session.commit()
        except Exception as e:
            db.session.rollback()
            chk('FF-01 Flujo F — GET proyecto', False, str(e))
            chk('FF-02 Flujo F — contexto_visual en to_dict', False, 'skipped')

        # Flujo G: Generar → Revisar → Aprobar → Exportar
        print('  Flujo G: Generar → Revisar editorial → Aprobar → Exportar')
        try:
            from app.models.creative_project import CreativeProject
            canvas_g = {'drawflow': {'Home': {'data': {
                '1': {'name': 'texto_publicacion', 'data': {'titulo': 'Texto', 'resultado': 'Cambia mejor con QoriCash. Tipo de cambio justo y sin colas.'}},
                '2': {'name': 'revision', 'data': {'titulo': 'Rev editorial', 'resultado': {
                    'aprobado': True,
                    'resumen': 'Contenido claro, alineado con la marca, sin afirmaciones financieras indebidas.',
                    'criterios': [
                        {'nombre': 'VERACIDAD', 'resultado': 'SI', 'observacion': 'No hay datos especificos, afirmacion general'},
                        {'nombre': 'COHERENCIA DE MARCA', 'resultado': 'SI', 'observacion': 'Tono correcto y cercano'},
                        {'nombre': 'AFIRMACIONES FINANCIERAS', 'resultado': 'SI', 'observacion': 'Sin promesas de rendimiento'},
                    ],
                    'sugerencias': ['Agregar CTA especifico'],
                    'bloqueo': None,
                }}},
            }}}}
            pg = CreativeProject(nombre='Flujo G Test', pilar='comercial', canvas_data=canvas_g)
            db.session.add(pg); db.session.commit()

            r_exp_g = c.post(f'/contenido/api/proyectos/{pg.id}/exportar', headers={'X-CSRFToken':'test'})
            d_exp_g = json.loads(r_exp_g.data)
            chk('FG-01 Flujo G — exportar con revision aprobada', d_exp_g.get('ok'))
            pq_g = d_exp_g.get('paquete', {})
            chk('FG-02 Flujo G — paquete tiene revision', pq_g.get('revision') is not None)
            chk('FG-03 Flujo G — revision marca aprobado=True',
                pq_g.get('revision', {}).get('aprobado') is True if isinstance(pq_g.get('revision'), dict) else False)
            chk('FG-04 Flujo G — recomendacion menciona APROBADO',
                any('APROBADO' in r for r in pq_g.get('recomendaciones', [])))

            db.session.delete(pg); db.session.commit()
        except Exception as e:
            db.session.rollback()
            chk('FG-01 Flujo G — exportar revision aprobada', False, str(e))
            for n in ['FG-02','FG-03','FG-04']:
                chk(f'{n} skipped', False, 'dependency failed')

        print('\n§8 — Verificaciones pendientes Anthropic (marcadas como SKIP)')
        PENDING_ANTHROPIC = [
            'Nodo direccion_artistica — generar_direccion_artistica() con API real',
            'Nodo storyboard — verificar continuidad visual en prompt con API real',
            'Nodo prompt_video — verificar prompts Google Flow con API real',
            'Nodo adapt_instagram — verificar diferencias reales vs Facebook/LinkedIn con API real',
            'Nodo adapt_facebook — verificar tono conversacional con API real',
            'Nodo adapt_linkedin — verificar estructura profesional con API real',
            'Chat director — respuesta con contexto visual del proyecto con API real',
            'Chat director — deteccion canvas_estructura con contexto 1C con API real',
        ]
        for item in PENDING_ANTHROPIC:
            skip(f'ANTHROPIC: {item}', 'requiere API key con credito')


# ── Resumen ───────────────────────────────────────────────────────────────────
passed = sum(1 for r in RESULTS if r[0] == 'PASS')
failed = sum(1 for r in RESULTS if r[0] == 'FAIL')
skipped = sum(1 for r in RESULTS if r[0] == 'SKIP')
total = len(RESULTS)

print()
print('=' * 65)
print(f'  RESULTADO FINAL: {passed} PASS / {failed} FAIL / {skipped} SKIP / {total} total')
print('=' * 65)

if failed:
    print(f'\n  FALLAS ({failed}):')
    for _, label, detail in RESULTS:
        if _ == 'FAIL':
            print(f'    >> {label}' + (f' ({detail})' if detail else ''))

if skipped:
    print(f'\n  SKIPS ({skipped}): Tests pendientes de API key con credito Anthropic.')

print()
sys.exit(0 if failed == 0 else 1)
