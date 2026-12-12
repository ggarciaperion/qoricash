/* ═══════════════════════════════════════════════════════════════════════════
   ESTUDIO CREATIVO — Alpine.js component
   Fase 1A / 1B / 1C
   Requires globals set by hoy.html inline script:
     CSRF, _PROYECTOS, _IDEAS, _PLANTILLAS, NODOS, NMAP
   ═══════════════════════════════════════════════════════════════════════════ */

function estudio() {
  return {
    // layout
    pizqV:true, pderV:true,
    sIdeas:true, sPaleta:true, sProyectos:true, sPlantillas:false, sContVisual:false,
    tabD:'nodo',
    // datos
    NODOS,
    proyectos: _PROYECTOS,
    ideas: _IDEAS,
    plantillas: _PLANTILLAS,
    // proyecto activo
    proy: null,
    modificado: false,
    ssClass: 'saved',
    ssLabel: '✓ Guardado',
    _verLocal: 1,
    _saveT: null,
    _conflicto: false,         // autosave pausado — hay versión más reciente en servidor
    _conflictoVerServidor: null, // server_version recibido en 409
    // canvas
    df: null,
    dragTipo: null,
    nodoNextId: 100,
    // nodo seleccionado
    nsel: null,
    instrExtra: '',
    ejecutando: false,
    ultimo: null,
    // chat
    chatMsgs: [],
    chatIn: '',
    chatSending: false,
    propuestaNodos: null,
    chatSugs: [
      'Dame 3 ideas para esta semana',
      'Sugiere una estructura de nodos para un carrusel educativo',
      '¿Qué dice el mercado hoy?',
      'Mejora este concepto con un ángulo más emocional',
    ],
    // ideas
    cargandoIdeas: false,
    temaLibre: '',
    filtroIdeas: '',
    filtroRed: '',
    // mercado
    mercadoCtx: null,
    // Fase 1C: vista previa
    vistaRed: 'instagram',
    // Fase 1C: continuidad visual
    contextoVisual: null,
    // Fase 1C: exportacion
    exportando: false,
    paqueteExport: null,
    // x-html rendered strings — updated via $watch (Alpine CSP can't eval function calls with args)
    nodoFormHtml: '',
    resultadoHtml: '',
    vistaHtml: '',
    paqueteHtml: '',

    init() {
      this.$nextTick(() => { this.initDF(); this._bindUI(); });
      window._estudio = this;
      this.cargarMercadoCtx();
    },

    initDF() {
      const el = document.getElementById('drawflow');
      if (!el) return;
      this.df = new Drawflow(el);
      this.df.reroute = true;
      this.df.start();

      // Registrar templates de nodos
      NODOS.forEach(n => {
        const tpl = `<div class="df-inner nb-${n.tipo}">
          <div class="df-hdr">
            <div class="df-ico nb-${n.tipo}">${n.emoji}</div>
            <div>
              <div class="df-ttl">{titulo}</div>
              <div class="df-typ">${n.label}</div>
            </div>
          </div>
          <div class="df-prev">{preview}</div>
          <div class="df-st st-{status}">
            <div class="df-st-dot"></div>
            <div class="df-st-txt">{status_text}</div>
          </div>
        </div>`;
        this.df.registerNode(n.tipo, tpl, {}, {});
      });

      this.df.on('nodeSelected', id => this.onSel(id));
      this.df.on('nodeUnselected', () => { this.nsel = null; });
      this.df.on('nodeRemoved', () => this.dirty());
      this.df.on('connectionCreated', () => this.dirty());
      this.df.on('connectionRemoved', () => this.dirty());
      this.df.on('nodeMoved', () => this.schedSave());
    },

    // ── helpers ────────────────────────────────────────────────────────────
    label(tipo) { return NMAP[tipo]?.label || tipo; },
    emoji(tipo) { return NMAP[tipo]?.emoji || '◇'; },
    esEjecutable(tipo) { return NMAP[tipo]?.exec !== false; },

    esc(s){ return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;'); },

    // ── drag & drop ───────────────────────────────────────────────────────
    dstart(e, tipo) {
      this.dragTipo = tipo;
      e.dataTransfer.effectAllowed = 'copy';
    },
    onDrop(e) {
      e.preventDefault();
      if (!this.proy) { this.toast('Crea un proyecto primero','info'); return; }
      const rect = document.getElementById('canvasArea').getBoundingClientRect();
      this.addNodoAt(this.dragTipo||'idea', e.clientX-rect.left, e.clientY-rect.top);
      this.dragTipo = null;
    },
    addNodo(tipo) {
      if (!this.proy) { this.toast('Crea un proyecto primero','info'); return; }
      this.addNodoAt(tipo, 320, 220);
    },
    addNodoAt(tipo, x, y) {
      if (!this.df) return;
      const ins = tipo==='idea' ? 0 : 1;
      const outs = tipo==='resultado_final' ? 0 : 1;
      this.df.addNode(tipo, ins, outs, x, y, tipo,
        {titulo: this.label(tipo), preview:'', status:'idle', status_text:'Sin ejecutar', resultado:''},
        tipo);
      this.dirty();
    },
    dupNodo() {
      if (!this.nsel) return;
      this.addNodoAt(this.nsel.name, (this.nsel.pos_x||300)+40, (this.nsel.pos_y||200)+40);
    },
    delNodo() {
      if (!this.nsel || !confirm('¿Eliminar este nodo?')) return;
      this.df.removeNodeId('node-'+this.nsel.id);
      this.nsel = null; this.dirty();
    },

    // ── nodo seleccionado ─────────────────────────────────────────────────
    onSel(id) {
      if (!this.df) return;
      this.nsel = this.df.getNodeFromId(id);
      this.instrExtra = '';
      if (this.nsel?.data?.resultado) {
        this.ultimo = {
          tipo: this.label(this.nsel.name),
          resultado: this.nsel.data.resultado,
          tokens: this.nsel.data.tokens||0,
        };
      }
      this.tabD = 'nodo';
      this.paqueteExport = null;
    },

    renderForm(nodo) {
      if (!nodo) return '';
      const t = nodo.name;
      const d = nodo.data || {};
      let h = `<div>
        <label class="lbl">Título</label>
        <input class="inp" value="${this.esc(d.titulo||'')}"
          oninput="window._estudio.updDato('titulo',this.value)"
          style="margin-bottom:8px;">`;

      if (t==='idea'||t==='fuente_info') {
        h += `<label class="lbl">Contenido</label>
          <textarea class="inp" rows="4"
            oninput="window._estudio.updDato('texto',this.value)"
            placeholder="${t==='fuente_info'?'URL o texto de la fuente...':'Escribe tu idea...'}"
          >${this.esc(d.texto||'')}</textarea>`;
      } else if (t==='recurso_multimedia') {
        h += `<label class="lbl">Subir archivo</label>
          <input type="file" class="inp" style="padding:4px;" accept="image/*,video/*"
            onchange="window._estudio.subirRecurso(this)">`;
        if ((d.recursos||[]).length>0) {
          h += d.recursos.map(r =>
            `<div style="font-size:11px;color:#64748b;margin-top:4px;">
              📎 <a href="${r.path}" target="_blank" style="color:#818cf8;">${r.nombre}</a>
            </div>`).join('');
        }
      } else if (t==='direccion_artistica') {
        h += `<label class="lbl">Concepto visual</label>
          <textarea class="inp" rows="3"
            oninput="window._estudio.updDato('notas',this.value)"
            placeholder="Describe el concepto o conecta un nodo de concepto creativo..."
          >${this.esc(d.notas||'')}</textarea>
          <div style="margin-top:7px;">
            <label class="lbl">Estilo preferido</label>
            <select class="inp" onchange="window._estudio.updDato('estilo',this.value)">
              <option value="">Dejar al Director de Arte</option>
              <option value="fotografico editorial"${d.estilo==='fotografico editorial'?' selected':''}>Fotográfico editorial</option>
              <option value="fotografico documental"${d.estilo==='fotografico documental'?' selected':''}>Fotográfico documental</option>
              <option value="cinematografico"${d.estilo==='cinematografico'?' selected':''}>Cinematográfico</option>
              <option value="ilustracion vectorial"${d.estilo==='ilustracion vectorial'?' selected':''}>Ilustración vectorial</option>
              <option value="collage digital"${d.estilo==='collage digital'?' selected':''}>Collage digital</option>
            </select>
          </div>`;
      } else {
        h += `<label class="lbl">Notas / configuración</label>
          <textarea class="inp" rows="3"
            oninput="window._estudio.updDato('notas',this.value)"
            placeholder="Configuración adicional..."
          >${this.esc(d.notas||'')}</textarea>`;
        if (['adapt_instagram','adapt_facebook','adapt_linkedin','texto_publicacion','resultado_final'].includes(t)) {
          const redMap = {
            adapt_instagram:'instagram', adapt_facebook:'facebook',
            adapt_linkedin:'linkedin', texto_publicacion:d.red_social||'instagram',
            resultado_final:d.red_social||'instagram',
          };
          const red = redMap[t]||'instagram';
          h += `<label class="lbl" style="margin-top:8px;">Red social</label>
            <select class="inp" onchange="window._estudio.updDato('red_social',this.value)">
              <option value="instagram"${red==='instagram'?' selected':''}>Instagram</option>
              <option value="facebook"${red==='facebook'?' selected':''}>Facebook</option>
              <option value="linkedin"${red==='linkedin'?' selected':''}>LinkedIn</option>
              <option value="whatsapp"${red==='whatsapp'?' selected':''}>WhatsApp</option>
            </select>`;
        }
      }
      return h + '</div>';
    },

    updDato(campo, val) {
      if (!this.nsel||!this.df) return;
      const id = this.nsel.id;
      const n  = this.df.getNodeFromId(id);
      if (!n) return;
      n.data = n.data||{};
      n.data[campo] = val;
      this.df.updateNodeDataFromId(id, n.data);
      this.nsel = this.df.getNodeFromId(id);
      this.dirty();
    },

    guardarNodo() { this.schedSave(); this.toast('Guardado','success'); },

    // ── ejecutar nodo ─────────────────────────────────────────────────────
    async ejecutarNodo() {
      if (!this.nsel||!this.proy) return;
      const nodo   = this.nsel;
      const tipo   = nodo.name;
      const nk     = String(nodo.id);
      const ctx    = this.recopilarCtx(nodo.id);
      const proyId = this.proy.id; // capturar antes del await — guard de respuesta tardía
      const nodoId = nodo.id;

      this.ejecutando = true;
      this.tabD = 'result';
      this.updDato('status','running');
      this.updDato('status_text','Ejecutando...');

      try {
        const r = await fetch(`/contenido/api/proyectos/${proyId}/nodo/${nk}/ejecutar`, {
          method:'POST',
          headers:{'Content-Type':'application/json','X-CSRFToken':CSRF},
          body: JSON.stringify({
            node_type: tipo,
            node_data: nodo.data||{},
            input_context: ctx,
            instruccion: this.instrExtra,
          }),
        });
        const d = await r.json();
        // Proyecto cambiado mientras estaba en vuelo → descartar todo
        if (this.proy?.id !== proyId) return;
        // ¿El usuario cambió de nodo dentro del mismo proyecto?
        const sameNode = this.nsel?.id === nodoId;
        if (d.ok) {
          const res = d.resultado;
          const resStr = typeof res==='object' ? JSON.stringify(res) : String(res||'');
          // Escribir resultado en el nodo original por ID (no depende de nsel actual)
          this._updNodoById(nodoId, 'status',      'done');
          this._updNodoById(nodoId, 'status_text', 'Listo');
          this._updNodoById(nodoId, 'preview',     resStr.substring(0,70).replace(/\n/g,' '));
          this._updNodoById(nodoId, 'resultado',   res);
          this._updNodoById(nodoId, 'tokens',      d.tokens_usados||0);
          // Refrescar vista solo si el usuario sigue en el nodo original
          if (sameNode) {
            this.nsel  = this.df.getNodeFromId(nodoId);
            this.ultimo = {tipo:this.label(tipo), resultado:res, tokens:d.tokens_usados||0};
          }
          this.dirty(); // marcar canvas para autosave
          if (tipo==='storyboard' && res?.escenas?.length) {
            this.sincronizarContinuidadVisual(res);
          }
          if (tipo==='resultado_final' && res?.propuesta_id)
            this.toast(`Propuesta #${res.propuesta_id} creada — revisa antes de aprobar`,'success');
          else
            this.toast('Nodo ejecutado','success');
        } else {
          this._updNodoById(nodoId, 'status', 'error');
          if (sameNode) this.nsel = this.df.getNodeFromId(nodoId);
          const errorTipo = d.error_tipo || '';
          if (errorTipo === 'sin_creditos') {
            this._updNodoById(nodoId, 'status_text', 'Sin créditos API');
            this.toast('Sin créditos de API — recarga tu cuenta en console.anthropic.com', 'error');
          } else if (errorTipo === 'sobrecargada') {
            this._updNodoById(nodoId, 'status_text', 'API sobrecargada');
            this.toast('El servicio de IA está sobrecargado — intenta en unos minutos', 'info');
          } else {
            this._updNodoById(nodoId, 'status_text', 'Error');
            this.toast(d.error||'Error al ejecutar','error');
          }
        }
      } catch(e) {
        if (this.proy?.id !== proyId) return;
        this._updNodoById(nodoId, 'status',      'error');
        this._updNodoById(nodoId, 'status_text', 'Error de red');
        if (this.nsel?.id === nodoId) this.nsel = this.df.getNodeFromId(nodoId);
        this.toast('Error de conexión — verifica tu conexión a internet','error');
      } finally {
        this.ejecutando = false;
        if (this.proy?.id === proyId) this.schedSave();
      }
    },

    recopilarCtx(nodeId) {
      if (!this.df) return {};
      const ctx = {};
      const n = this.df.getNodeFromId(nodeId);
      if (!n) return ctx;
      Object.entries(n.inputs||{}).forEach(([,inp]) => {
        (inp.connections||[]).forEach(c => {
          const src = this.df.getNodeFromId(c.node);
          if (src?.data?.resultado) {
            const r = src.data.resultado;
            ctx[`${src.name}_${c.node}`] = typeof r==='object' ? JSON.stringify(r) : String(r);
          } else if (src?.data?.texto) {
            ctx[`${src.name}_${c.node}`] = src.data.texto;
          }
        });
      });
      return ctx;
    },

    // ── chat IA ───────────────────────────────────────────────────────────
    async enviarChat() {
      const msg = this.chatIn.trim();
      if (!msg || this.chatSending) return;

      this.chatMsgs.push({role:'user', content:msg});
      this.chatIn = '';
      this.chatSending = true;
      this.propuestaNodos = null;

      let url, body;
      if (this.proy) {
        const nk = this.nsel ? String(this.nsel.id) : '__global__';
        url = `/contenido/api/proyectos/${this.proy.id}/nodo/${nk}/ia`;
        body = {
          mensaje: msg,
          historial: this.chatMsgs.slice(-10).map(m => ({role:m.role, content:m.content})),
        };
      } else {
        url = '/contenido/api/chat-director';
        body = {
          mensaje: msg,
          historial: this.chatMsgs.slice(-10).map(m => ({role:m.role, content:m.content})),
        };
      }

      try {
        const r = await fetch(url, {
          method:'POST',
          headers:{'Content-Type':'application/json','X-CSRFToken':CSRF},
          body: JSON.stringify(body),
        });
        const d = await r.json();
        if (d.ok) {
          this.chatMsgs.push({role:'assistant', content: d.respuesta});
          if (d.tipo === 'canvas_estructura' && d.payload?.nodos?.length) {
            this.propuestaNodos = d.payload;
          }
        } else {
          this.chatMsgs.push({role:'assistant', content:'⚠️ '+(d.error||'Error desconocido')});
        }
      } catch(e) {
        this.chatMsgs.push({role:'assistant', content:'⚠️ Error de conexión. Intenta nuevamente.'});
      } finally {
        this.chatSending = false;
        this.$nextTick(()=>{
          const c = document.getElementById('chatMsgs');
          if (c) c.scrollTop = c.scrollHeight;
        });
      }
    },

    usarResultadoEnChat() {
      if (!this.ultimo) return;
      const resStr = typeof this.ultimo.resultado === 'object'
        ? JSON.stringify(this.ultimo.resultado, null, 2)
        : String(this.ultimo.resultado || '');
      this.chatIn = `Revisa este resultado del nodo "${this.ultimo.tipo}" y dime cómo mejorarlo:\n\n${resStr.substring(0, 400)}`;
      this.tabD = 'ia';
    },

    // ── onboarding ────────────────────────────────────────────────────────
    abrirModoRapido() {
      new bootstrap.Modal(document.getElementById('mRapido')).show();
    },
    async abrirDirectorCreativo() {
      // Crea un proyecto en blanco y abre el Director Creativo de inmediato
      await this.crearProy({nombre: 'Proyecto — Director Creativo', plantilla: 'proyecto_libre'});
      // Navegar al tab Director Creativo del panel derecho
      this.tabD = 'ia';
    },
    async crearDesdeOnboarding(nombrePlantilla) {
      // Crea proyecto desde plantilla seleccionada en onboarding
      const titulos = {
        noticia_economica:   'Noticia económica',
        tip_financiero:      'Tip financiero',
        carrusel_educativo:  'Carrusel educativo',
        imagen_conceptual:   'Imagen conceptual',
        video_cinematografico:'Video Google Flow',
        publicacion_linkedin:'LinkedIn profesional',
      };
      const nombre = titulos[nombrePlantilla] || 'Nuevo proyecto';
      await this.crearProy({nombre, plantilla: nombrePlantilla});
    },
    cargarProyecto(id) {
      this.abrirProy(id);
    },
    async crearRapido() {
      const pilar   = document.getElementById('rPilar').value;
      const tema    = document.getElementById('rTema').value.trim();
      const red     = document.getElementById('rRed').value;
      const formato = document.getElementById('rFormato').value;
      const enfoque = document.getElementById('rEnfoque').value.trim();
      if (!tema) { this.toast('Escribe el tema o noticia','error'); return; }
      const nombre = tema.length > 50 ? tema.slice(0, 47) + '…' : tema;
      const objetivo = `Red: ${red} · Formato: ${formato}${enfoque ? ' · ' + enfoque : ''}`;
      await this.crearProy({nombre, pilar, objetivo, plantilla: 'proyecto_libre'});
      bootstrap.Modal.getInstance(document.getElementById('mRapido'))?.hide();
      // Tras crear, ir al Director Creativo con contexto inicial cargado
      if (this.proy) {
        this.tabD = 'ia';
        this.chatIn = `Tema: ${tema}. Red: ${red}. Formato: ${formato}.${enfoque ? ' Enfoque: ' + enfoque + '.' : ''} Propón una estructura de nodos para este proyecto.`;
      }
    },

    // ── proyectos ─────────────────────────────────────────────────────────
    abrirModal() {
      new bootstrap.Modal(document.getElementById('mNuevo')).show();
    },
    async crearDesdeModal() {
      const nombre   = document.getElementById('mNombre').value.trim() || 'Nuevo proyecto';
      const pilar    = document.getElementById('mPilar').value;
      const plantilla= document.getElementById('mPlantilla').value;
      const objetivo = document.getElementById('mObjetivo').value.trim();
      await this.crearProy({nombre,pilar,plantilla,objetivo});
      bootstrap.Modal.getInstance(document.getElementById('mNuevo'))?.hide();
    },

    async crearProy(opts={}) {
      try {
        const r = await fetch('/contenido/api/proyectos', {
          method:'POST',
          headers:{'Content-Type':'application/json','X-CSRFToken':CSRF},
          body: JSON.stringify({
            nombre: opts.nombre||'Nuevo proyecto',
            pilar: opts.pilar||'',
            plantilla: opts.plantilla||'proyecto_libre',
            objetivo: opts.objetivo||'',
          }),
        });
        const d = await r.json();
        if (d.ok) {
          this.proyectos.unshift(d.proyecto);
          await this.cargarProy(d.proyecto.id, d.canvas_data, d.proyecto);
          this.toast('Proyecto creado','success');
        }
      } catch(e) { this.toast('Error al crear proyecto','error'); }
    },

    async abrirProy(id) {
      try {
        const r = await fetch(`/contenido/api/proyectos/${id}`);
        const d = await r.json();
        if (d.ok) await this.cargarProy(id, d.proyecto.canvas_data, d.proyecto);
      } catch(e) { this.toast('Error al abrir proyecto','error'); }
    },

    async cargarProy(id, canvasData, pdata=null) {
      if (!this.df) return;
      try { this.df.load(); } catch(e) { /* Drawflow DOM layout error al limpiar canvas — se ignora */ }
      this.proy = pdata || this.proyectos.find(p=>p.id===id) || {id,nombre:'Proyecto'};
      this._verLocal = this.proy.version || 1;
      this.contextoVisual = this.proy.contexto_visual || null;
      this.paqueteExport  = null;

      if (canvasData?.drawflow) {
        try {
          this.df.import(canvasData);
          const ids = Object.keys(canvasData.drawflow?.Home?.data||{});
          if (ids.length) this.nodoNextId = Math.max(...ids.map(n=>parseInt(n)))+10;
        } catch(e) { console.warn('Error importando canvas:',e); }
      } else {
        const vacio = {drawflow:{Home:{data:{'1':{
          id:1,name:'idea',
          data:{titulo:this.proy.nombre,texto:'',status:'idle',status_text:'Sin ejecutar',preview:''},
          class:'nodo-idea',html:'idea',typenode:false,
          inputs:{},outputs:{output_1:{connections:[]}},pos_x:300,pos_y:240,
        }}}}};
        this.df.import(vacio);
      }
      this.nsel=null; this.ultimo=null; this.chatMsgs=[];
      this.ejecutando=false;             // descarta ejecución en vuelo al cambiar de proyecto
      this.modificado=false; this.ssClass='saved'; this.ssLabel='✓ Guardado';
      this._conflicto=false; this._conflictoVerServidor=null;
    },

    async duplicar() {
      if (!this.proy) return;
      try {
        const r = await fetch(`/contenido/api/proyectos/${this.proy.id}/duplicar`, {
          method:'POST', headers:{'X-CSRFToken':CSRF},
        });
        const d = await r.json();
        if (d.ok) { this.proyectos.unshift(d.proyecto); this.toast('Duplicado','success'); }
      } catch(e) { this.toast('Error al duplicar','error'); }
    },

    renombrar(nombre) {
      if (!this.proy||!nombre.trim()) return;
      this.proy.nombre = nombre.trim();
      this.dirty();
    },

    async crearDesdeTemplate(pl) {
      await this.crearProy({nombre:pl.titulo,pilar:pl.pilar,plantilla:pl.nombre,objetivo:''});
    },

    usarIdea(idea) {
      const plantilla = this.mapIdea(idea);
      this.crearProy({nombre:idea.titulo,pilar:idea.pilar,plantilla,objetivo:idea.objetivo||''});
    },

    mapIdea(idea) {
      const f = idea.formatos||[];
      if (f.some(x=>x.includes('carrusel'))) return 'carrusel_educativo';
      if (f.some(x=>x.includes('video')||x.includes('reel'))) return 'video_cinematografico';
      if (f.some(x=>x.includes('linkedin'))) return 'publicacion_linkedin';
      if (idea.pilar==='mercados')   return 'noticia_economica';
      if (idea.pilar==='educacion')  return 'tip_financiero';
      if (idea.pilar==='marca')      return 'imagen_conceptual';
      return 'proyecto_libre';
    },

    // ── mercado ───────────────────────────────────────────────────────────
    async cargarMercadoCtx() {
      try {
        const r = await fetch('/contenido/api/contexto-mercado');
        const d = await r.json();
        if (d.ok) this.mercadoCtx = d;
      } catch(e) {}
    },

    // ── ideas ─────────────────────────────────────────────────────────────
    async recargarIdeas() {
      this.cargandoIdeas = true;
      try {
        const params = new URLSearchParams();
        if (this.filtroIdeas) params.set('pilar', this.filtroIdeas);
        if (this.filtroRed)   params.set('red', this.filtroRed);
        const qs = params.toString() ? '?'+params.toString() : '';
        const r = await fetch('/contenido/api/ideas-hoy'+qs);
        const d = await r.json();
        if (d.ok) this.ideas = d.ideas;
      } catch(e) {}
      this.cargandoIdeas = false;
    },

    async filtrarIdeas(pilar) {
      this.filtroIdeas = pilar;
      await this.recargarIdeas();
    },

    async buscarTema() {
      if (!this.temaLibre.trim()) { await this.recargarIdeas(); return; }
      this.cargandoIdeas = true;
      try {
        const params = new URLSearchParams({ tema: this.temaLibre });
        if (this.filtroIdeas) params.set('pilar', this.filtroIdeas);
        const r = await fetch('/contenido/api/ideas-hoy?'+params.toString());
        const d = await r.json();
        if (d.ok) this.ideas = d.ideas;
      } catch(e) {}
      this.cargandoIdeas = false;
    },

    desarrollarIdeaConAsistente(idea) {
      this.tabD = 'ia';
      this.chatIn = `Quiero desarrollar esta idea en el canvas: "${idea.titulo}". ${idea.descripcion} ¿Qué estructura de nodos me recomiendas y cómo la enfocarías para ${idea.redes?.join(' y ')||'redes sociales'}?`;
      this.$nextTick(() => this.enviarChat());
    },

    // ── autosave ──────────────────────────────────────────────────────────
    dirty() {
      if (this._conflicto) return; // conflicto pendiente — no reactivar autosave
      this.modificado=true; this.ssClass='unsaved'; this.ssLabel='● Sin guardar';
      this.schedSave();
    },
    schedSave() {
      if (this._conflicto) return; // conflicto pendiente — autosave pausado
      clearTimeout(this._saveT);
      this._saveT = setTimeout(()=>this.guardar(), 2000);
    },
    async guardar() {
      if (!this.proy||!this.df) return;
      const proyId = this.proy.id; // capturar antes del await — guard de respuesta tardía
      this.ssClass='saving'; this.ssLabel='⟳ Guardando...';
      const canvas = this.df.export();
      try {
        const r = await fetch(`/contenido/api/proyectos/${proyId}`, {
          method:'PATCH',
          headers:{'Content-Type':'application/json','X-CSRFToken':CSRF},
          body: JSON.stringify({
            nombre: this.proy.nombre,
            pilar: this.proy.pilar,
            canvas_data: canvas,
            version: this._verLocal,
          }),
        });
        const d = await r.json();
        if (this.proy?.id !== proyId) return; // respuesta tardía — el usuario cambió de proyecto
        if (d.ok) {
          this._verLocal = d.version;
          this.proy.version = d.version;
          this.modificado=false; this.ssClass='saved'; this.ssLabel='✓ Guardado';
        } else if (d.error==='version_conflict') {
          // Pausar autosave — hay una versión más reciente en servidor
          // No adoptar server_version automáticamente; el usuario decide explícitamente
          clearTimeout(this._saveT);
          this._conflicto = true;
          this._conflictoVerServidor = d.server_version;
          this.ssClass='conflict'; this.ssLabel='⚠ Versión más reciente en servidor';
        }
      } catch(e) {
        if (this.proy?.id !== proyId) return;
        this.ssClass='error'; this.ssLabel='✗ Error';
        setTimeout(()=>this.schedSave(), 10000);
      }
    },

    // ── recuperación de conflicto de versión ─────────────────────────────
    // Fuerza guardado explícito del canvas local sobre la versión del servidor
    async forzarGuardado() {
      if (!this._conflicto || !this.proy) return;
      this._verLocal = this._conflictoVerServidor;
      this.proy.version = this._conflictoVerServidor;
      this._conflicto = false;
      this._conflictoVerServidor = null;
      this.modificado = true;
      await this.guardar();
    },
    // Recarga el proyecto desde el servidor — descarta todas las ediciones locales
    async recargarDesdeServidor() {
      if (!this.proy) return;
      this._conflicto = false;
      this._conflictoVerServidor = null;
      await this.abrirProy(this.proy.id);
    },

    // ── helper para escribir en un nodo por ID sin tocar this.nsel ────────
    _updNodoById(id, campo, val) {
      if (!this.df) return;
      const n = this.df.getNodeFromId(id);
      if (!n) return;
      n.data = n.data || {};
      n.data[campo] = val;
      this.df.updateNodeDataFromId(id, n.data);
    },

    // ── canvas structure from AI ──────────────────────────────────────────
    async aplicarEstructuraCanvas(payload) {
      if (!payload?.nodos?.length) { this.toast('Sin nodos en la propuesta','info'); return; }
      if (!this.proy) {
        const nombre = payload.descripcion?.substring(0, 60) || 'Proyecto del Director Creativo';
        await this.crearProy({nombre, pilar:'', plantilla:'proyecto_libre', objetivo:''});
        if (!this.proy) return;
      }
      if (!this.df) return;

      const nodos = payload.nodos || [];
      const baseX = 80, baseY = 180, paso = 220;

      nodos.forEach((n, i) => {
        const tipo = n.tipo;
        if (!NMAP[tipo]) return;
        const ins  = tipo === 'idea' ? 0 : 1;
        const outs = tipo === 'resultado_final' ? 0 : 1;
        const x = n.x || (baseX + i * paso);
        const y = n.y || baseY;
        this.df.addNode(
          tipo, ins, outs, x, y, tipo,
          {titulo: n.titulo || this.label(tipo), preview:'', status:'idle', status_text:'Sin ejecutar', resultado:''},
          tipo,
        );
      });

      this.dirty();
      this.propuestaNodos = null;
      this.toast(`${nodos.length} nodo(s) agregados al canvas`, 'success');
    },

    // ── resultado ─────────────────────────────────────────────────────────
    copiar() {
      if (!this.ultimo) return;
      const txt = typeof this.ultimo.resultado==='object'
        ? JSON.stringify(this.ultimo.resultado,null,2)
        : String(this.ultimo.resultado);
      navigator.clipboard.writeText(txt).then(()=>this.toast('Copiado','success'));
    },

    copiarTexto(txt) {
      navigator.clipboard.writeText(String(txt||'')).then(()=>this.toast('Copiado','success'));
    },

    renderResultadoHtml(resultado, tipo) {
      if (resultado === null || resultado === undefined) return '';

      // Texto simple
      if (typeof resultado === 'string') {
        return `<pre class="res-box">${this.esc(resultado)}</pre>`;
      }

      // Resultado final (propuesta creada)
      if (resultado.propuesta_id) {
        return `<div style="text-align:center;padding:16px;">
          <div style="font-size:30px;margin-bottom:8px;">🎉</div>
          <div style="font-size:13px;font-weight:700;color:#22c55e;margin-bottom:4px;">Propuesta #${resultado.propuesta_id} creada</div>
          <div style="font-size:11px;color:#94a3b8;margin-bottom:12px;">${this.esc(resultado.mensaje||'')}</div>
          <a href="${this.esc(resultado.url||'#')}" target="_blank" class="btn-sm2" style="font-size:11px;text-decoration:none;">
            <i class="bi bi-arrow-up-right-square"></i> Revisar propuesta
          </a></div>`;
      }

      // Direccion artistica (14 elementos) — Fase 1C
      if (resultado.concepto_visual !== undefined) {
        return this._renderDireccionArtistica(resultado);
      }

      // Carrusel
      if (resultado.slides) {
        const slides = (resultado.slides||[]).map(s =>
          `<div class="res-slide">
            <div class="res-slide-num">${s.numero}. ${this.esc(s.tipo||'')}</div>
            <div class="res-slide-titulo">${this.esc(s.titulo||'')}</div>
            ${s.subtitulo ? `<div style="font-size:10px;color:#818cf8;">${this.esc(s.subtitulo)}</div>` : ''}
            ${s.texto ? `<div class="res-slide-texto">${this.esc(s.texto)}</div>` : ''}
          </div>`
        ).join('');
        return `<div>
          <div style="font-size:11px;color:#818cf8;font-weight:600;margin-bottom:5px;">
            🗂 ${this.esc(resultado.titulo_carrusel||'Carrusel')}
          </div>
          <div class="res-slides">${slides}</div>
        </div>`;
      }

      // Revisión editorial
      if (resultado.criterios) {
        const badge = resultado.aprobado
          ? '<span style="color:#22c55e;font-weight:700;font-size:12px;">✓ APROBADO</span>'
          : '<span style="color:#ef4444;font-weight:700;font-size:12px;">⚠ CON OBSERVACIONES</span>';
        const criterios = (resultado.criterios||[]).map(c =>
          `<div class="res-criterio ${c.resultado==='SI'?'ok':'warn'}">
            <span style="min-width:14px;">${c.resultado==='SI'?'✓':'✗'}</span>
            <span style="min-width:120px;color:#94a3b8;">${this.esc(c.nombre||'')}</span>
            <span class="res-crit-obs">${this.esc(c.observacion||'')}</span>
          </div>`
        ).join('');
        const sugs = (resultado.sugerencias||[]);
        const sugsHtml = sugs.length ? `<ul class="res-sugs">${sugs.map(s=>`<li>${this.esc(s)}</li>`).join('')}</ul>` : '';
        const bloqueo = resultado.bloqueo && resultado.bloqueo !== 'null'
          ? `<div style="color:#ef4444;font-size:10px;margin-top:5px;">⛔ ${this.esc(resultado.bloqueo)}</div>` : '';
        return `<div>
          ${badge}
          <div style="font-size:11px;color:#94a3b8;margin:5px 0;">${this.esc(resultado.resumen||'')}</div>
          <div class="res-criterios">${criterios}</div>
          ${sugsHtml}${bloqueo}
        </div>`;
      }

      // Guion / Storyboard / Prompts de video — con manejo interactivo de escenas
      if (resultado.escenas) {
        return this._renderEscenas(resultado);
      }

      // JSON genérico
      return `<pre class="res-box json">${this.esc(JSON.stringify(resultado, null, 2))}</pre>`;
    },

    _renderDireccionArtistica(r) {
      const tags = arr => (arr||[]).map(t=>`<span class="artdir-tag">${this.esc(String(t))}</span>`).join('');
      const tagsEvitar = arr => (arr||[]).map(t=>`<span class="artdir-tag evitar">${this.esc(String(t))}</span>`).join('');
      const fmts = (r.formatos||[]).map(f =>
        `<div class="artdir-fmt-row">
          <span class="artdir-fmt-tipo">${this.esc(f.tipo||'')}</span>
          <span class="artdir-fmt-ratio">${this.esc(f.ratio||'')}</span>
          <span style="font-size:9px;color:#64748b;flex:1;text-align:right;">${this.esc(f.observacion||'')}</span>
        </div>`
      ).join('');

      return `<div>
        <div style="font-size:11px;color:#d946ef;font-weight:700;margin-bottom:7px;">🎭 Dirección Artística</div>
        <div class="artdir-grid">
          <div class="artdir-item full">
            <div class="artdir-label">Concepto visual</div>
            <div class="artdir-val">${this.esc(r.concepto_visual||'')}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Narrativa</div>
            <div class="artdir-val small">${this.esc(r.narrativa||'')}</div>
          </div>
          <div class="artdir-item">
            <div class="artdir-label">Estilo</div>
            <div class="artdir-val small">${this.esc(r.estilo||'')}</div>
          </div>
          <div class="artdir-item">
            <div class="artdir-label">Iluminación</div>
            <div class="artdir-val small">${this.esc(r.iluminacion||'')}</div>
          </div>
          <div class="artdir-item">
            <div class="artdir-label">Composición</div>
            <div class="artdir-val small">${this.esc(r.composicion||'')}</div>
          </div>
          <div class="artdir-item">
            <div class="artdir-label">Fotografía</div>
            <div class="artdir-val small">${this.esc(r.fotografia||'')}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Paleta de colores</div>
            <div class="artdir-tags">${tags(r.paleta)}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Escenarios</div>
            <div class="artdir-tags">${tags(r.escenarios)}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Elementos visuales</div>
            <div class="artdir-tags">${tags(r.elementos_visuales)}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Metáforas visuales</div>
            <div class="artdir-tags">${tags(r.metaforas)}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Sensaciones</div>
            <div class="artdir-tags">${tags(r.sensaciones)}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Variantes</div>
            <div class="artdir-tags">${tags(r.variantes)}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Formatos recomendados</div>
            <div class="artdir-formats">${fmts}</div>
          </div>
          <div class="artdir-item full">
            <div class="artdir-label">Evitar (no usar)</div>
            <div class="artdir-tags">${tagsEvitar(r.evitar)}</div>
          </div>
        </div>
        <div style="display:flex;gap:5px;margin-top:8px;flex-wrap:wrap;">
          <button class="btn-sm2" onclick="window._estudio.usarContinuidadVisual()">
            <i class="bi bi-arrow-repeat"></i> Guardar como continuidad visual
          </button>
        </div>
      </div>`;
    },

    _renderEscenas(resultado) {
      const titulo = resultado.titulo || resultado.concepto_general || '';
      const escenas = resultado.escenas || [];
      const estados = {
        pendiente:     {label:'Pendiente',    color:'#374151'},
        en_referencia: {label:'En referencia', color:'#92400e'},
        generado:      {label:'Generado',      color:'#1e3a5f'},
        aprobado:      {label:'Aprobado',      color:'#064e3b'},
      };

      const escsHtml = escenas.map((s, idx) => {
        const desc = s.descripcion_visual || s.prompt_es || '';
        const promptEn = s.prompt_en || '';
        const estado = s.estado_produccion || 'pendiente';
        const est = estados[estado] || estados.pendiente;
        const nid = `esc-desc-${idx}`;
        return `<div class="res-escena">
          <div class="res-esc-header">
            <div class="res-esc-num">Escena ${s.numero || idx+1}${s.duracion?' · '+this.esc(s.duracion):''}${s.angulo_camara?' · '+this.esc(s.angulo_camara):''}</div>
            <select class="res-esc-estado" style="background:${est.color};"
                    onchange="window._estudio.setEstadoEscena(${idx},this.value)">
              ${Object.entries(estados).map(([k,v]) => `<option value="${k}"${estado===k?' selected':''}>${v.label}</option>`).join('')}
            </select>
          </div>
          <textarea id="${nid}" class="res-esc-edit"
                    onblur="window._estudio.editarEscena(${idx},this.value)"
                    rows="3">${this.esc(desc)}</textarea>
          ${s.dialogo_voz ? `<div class="res-esc-dialogo">"${this.esc(s.dialogo_voz.substring(0,120))}"</div>` : ''}
          ${promptEn ? `<div style="color:#6366f1;font-size:10px;margin-top:3px;font-style:italic;">${this.esc(promptEn.substring(0,120))}…</div>` : ''}
          <div class="res-esc-ctrl">
            ${idx > 0 ? `<button title="Subir" onclick="window._estudio.moverEscena(${idx},-1)">↑</button>` : ''}
            ${`<button title="Bajar" onclick="window._estudio.moverEscena(${idx},1)">↓</button>`}
            ${promptEn ? `<button onclick="window._estudio.copiarTexto('${this.esc(promptEn).replace(/'/g,"\\'")}')">Copiar prompt</button>` : ''}
            <button onclick="window._estudio.dupEscena(${idx})">Duplicar</button>
            <button class="del" onclick="window._estudio.delEscena(${idx})">Eliminar</button>
          </div>
        </div>`;
      }).join('');

      const notas = resultado.notas_produccion || resultado.paleta_general || '';
      return `<div>
        ${titulo ? `<div style="font-size:11px;color:#818cf8;margin-bottom:5px;font-weight:600;">${this.esc(titulo)}</div>` : ''}
        <div class="res-escenas">${escsHtml}</div>
        ${notas ? `<div style="font-size:10px;color:#64748b;margin-top:5px;">📝 ${this.esc(notas)}</div>` : ''}
        <div style="display:flex;gap:5px;margin-top:8px;flex-wrap:wrap;">
          <button class="btn-sm2" onclick="window._estudio.addEscena()">+ Agregar escena</button>
          <button class="btn-sm2" onclick="window._estudio.copiarTodosPrompts()">Copiar todos los prompts</button>
        </div>
      </div>`;
    },

    editarEscena(idx, valor) {
      const res = this._getResultadoNodo();
      if (!res?.escenas?.[idx]) return;
      res.escenas[idx].descripcion_visual = valor;
      res.escenas[idx].prompt_es = valor;
      this.updDato('resultado', res);
      this.ultimo = {...this.ultimo, resultado: res};
    },

    setEstadoEscena(idx, estado) {
      const res = this._getResultadoNodo();
      if (!res?.escenas?.[idx]) return;
      res.escenas[idx].estado_produccion = estado;
      this.updDato('resultado', res);
      this.ultimo = {...this.ultimo, resultado: res};
    },

    // ── storyboard scene CRUD (client-side) ───────────────────────────────
    _getResultadoNodo() {
      if (!this.nsel||!this.df) return null;
      return this.df.getNodeFromId(this.nsel.id)?.data?.resultado;
    },

    addEscena() {
      const res = this._getResultadoNodo();
      if (!res?.escenas) return;
      const nuevo = {
        numero: res.escenas.length + 1,
        descripcion_visual: 'Nueva escena — editar descripción',
        duracion: '5s',
        angulo_camara: 'frontal',
        movimiento: 'estatico',
        iluminacion: 'natural',
        colores_dominantes: [],
        elementos_clave: [],
        texto_en_pantalla: '',
        continuidad: '',
        prompt_es: '',
        prompt_en: '',
      };
      res.escenas.push(nuevo);
      this.updDato('resultado', res);
      this.ultimo = {...this.ultimo, resultado: res};
      this.toast('Escena agregada','success');
    },

    dupEscena(idx) {
      const res = this._getResultadoNodo();
      if (!res?.escenas) return;
      const copia = {...res.escenas[idx], numero: res.escenas.length + 1};
      res.escenas.splice(idx+1, 0, copia);
      // Renumerar
      res.escenas.forEach((e,i) => e.numero = i+1);
      this.updDato('resultado', res);
      this.ultimo = {...this.ultimo, resultado: res};
      this.toast('Escena duplicada','success');
    },

    moverEscena(idx, dir) {
      const res = this._getResultadoNodo();
      if (!res?.escenas) return;
      const target = idx + dir;
      if (target < 0 || target >= res.escenas.length) return;
      // Swap
      [res.escenas[idx], res.escenas[target]] = [res.escenas[target], res.escenas[idx]];
      res.escenas.forEach((e, i) => e.numero = i + 1);
      this.updDato('resultado', res);
      this.ultimo = {...this.ultimo, resultado: res};
    },

    delEscena(idx) {
      const res = this._getResultadoNodo();
      if (!res?.escenas || res.escenas.length <= 1) {
        this.toast('No se puede eliminar la única escena','info'); return;
      }
      res.escenas.splice(idx, 1);
      res.escenas.forEach((e,i) => e.numero = i+1);
      this.updDato('resultado', res);
      this.ultimo = {...this.ultimo, resultado: res};
      this.toast('Escena eliminada','info');
    },

    copiarTodosPrompts() {
      const res = this._getResultadoNodo();
      if (!res?.escenas) return;
      const prompts = res.escenas
        .filter(e => e.prompt_en)
        .map((e,i) => `Scene ${e.numero||i+1}: ${e.prompt_en}`)
        .join('\n\n');
      if (prompts) {
        navigator.clipboard.writeText(prompts).then(()=>this.toast('Todos los prompts copiados','success'));
      } else {
        this.toast('No hay prompts en inglés generados','info');
      }
    },

    // ── continuidad visual ────────────────────────────────────────────────
    async usarContinuidadVisual() {
      if (!this.proy || !this.ultimo?.resultado) return;
      const res = this.ultimo.resultado;
      // Si viene de storyboard, extraer; si viene de direccion_artistica, guardar directamente
      const ctx = res.escenas
        ? { paleta_general: res.paleta_general||'', referencias_esteticas: res.referencias_esteticas||[] }
        : { concepto_visual: res.concepto_visual||'', paleta: res.paleta||[], estilo: res.estilo||'', iluminacion: res.iluminacion||'' };
      await this.guardarContextoVisual(ctx);
    },

    async sincronizarContinuidadVisual(storyboardData) {
      if (!this.proy) return;
      const proyId = this.proy.id;
      try {
        const r = await fetch(`/contenido/api/proyectos/${proyId}/contexto-visual`, {
          method:'PATCH',
          headers:{'Content-Type':'application/json','X-CSRFToken':CSRF},
          body: JSON.stringify({storyboard_data: storyboardData}),
        });
        const d = await r.json();
        if (this.proy?.id !== proyId) return;
        if (d.ok) { this.contextoVisual = d.contexto_visual; }
      } catch(e) {}
    },

    async guardarContextoVisual(ctx) {
      if (!this.proy) return;
      const proyId = this.proy.id;
      try {
        const r = await fetch(`/contenido/api/proyectos/${proyId}/contexto-visual`, {
          method:'PATCH',
          headers:{'Content-Type':'application/json','X-CSRFToken':CSRF},
          body: JSON.stringify({contexto_visual: ctx}),
        });
        const d = await r.json();
        if (this.proy?.id !== proyId) return;
        if (d.ok) {
          this.contextoVisual = d.contexto_visual;
          this.toast('Continuidad visual guardada','success');
        }
      } catch(e) { this.toast('Error guardando continuidad visual','error'); }
    },

    // ── vista previa de publicacion ───────────────────────────────────────
    renderVistaPrevia() {
      if (!this.ultimo?.resultado) {
        return `<div class="nodo-empty"><i class="bi bi-eye-slash"></i><p>Ejecuta un nodo de texto o adaptacion para ver la vista previa.</p></div>`;
      }
      const res = this.ultimo.resultado;
      let texto = '';
      if (typeof res === 'string') {
        texto = res;
      } else if (res.texto_instagram||res.texto_facebook||res.texto_linkedin) {
        const mapaRed = {instagram:'texto_instagram', facebook:'texto_facebook', linkedin:'texto_linkedin'};
        texto = res[mapaRed[this.vistaRed]||'texto_instagram'] || '';
      } else {
        return `<div class="nodo-empty"><p style="font-size:11px;">Vista previa no disponible para este tipo de resultado.</p></div>`;
      }

      const redCfg = {
        instagram: { icon:'📱', acct:'@qoricash', color:'#e1306c', nombre:'Instagram', imgRatio:'1:1' },
        facebook:  { icon:'📘', acct:'QoriCash', color:'#1877f2', nombre:'Facebook', imgRatio:'4:3' },
        linkedin:  { icon:'💼', acct:'QoriCash — Casa de cambio', color:'#0a66c2', nombre:'LinkedIn', imgRatio:'16:9' },
      };
      const cfg = redCfg[this.vistaRed] || redCfg.instagram;

      // Separar hashtags del cuerpo
      const lines = texto.split('\n');
      const hashtagLine = lines.filter(l => l.trim().startsWith('#')).join(' ');
      const cuerpo = lines.filter(l => !l.trim().startsWith('#')).join('\n').trim();

      return `<div class="vista-mockup">
        <div class="vista-header">
          <div class="vista-avatar" style="background:${cfg.color}22;color:${cfg.color};">${cfg.icon}</div>
          <div>
            <div class="vista-acct">${cfg.acct}</div>
            <div class="vista-net">${cfg.nombre}</div>
          </div>
        </div>
        <div class="vista-img-ph">🖼 Imagen / video va aquí</div>
        <div class="vista-body">
          <div class="vista-text">${this.esc(cuerpo.substring(0,600))}${cuerpo.length>600?'…':''}</div>
          ${hashtagLine ? `<div class="vista-hashtags">${this.esc(hashtagLine)}</div>` : ''}
          <div class="vista-nota">Vista referencial — no refleja el diseño real de ${cfg.nombre}</div>
        </div>
      </div>`;
    },

    // ── exportar paquete final ────────────────────────────────────────────
    async exportarPaquete() {
      if (!this.proy) return;
      const proyId = this.proy.id;
      this.exportando = true;
      try {
        const r = await fetch(`/contenido/api/proyectos/${proyId}/exportar`, {
          method:'POST',
          headers:{'X-CSRFToken':CSRF},
        });
        const d = await r.json();
        if (this.proy?.id !== proyId) { this.exportando = false; return; }
        if (d.ok) {
          this.paqueteExport = d.paquete;
          this.tabD = 'export';
          this.toast('Paquete generado','success');
        } else {
          this.toast(d.error||'Error al exportar','error');
        }
      } catch(e) { this.toast('Error de conexión','error'); }
      this.exportando = false;
    },

    exportarJSON() {
      if (!this.paqueteExport) return;
      const blob = new Blob([JSON.stringify(this.paqueteExport, null, 2)], {type:'application/json'});
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `paquete_${this.proy?.nombre?.replace(/\s+/g,'_')||'qoricash'}.json`;
      a.click();
    },

    descargarZIP() {
      if (!this.proy) return;
      const nombre = (this.proy.nombre||'proyecto').replace(/\s+/g,'_');
      const a = document.createElement('a');
      a.href = `/contenido/api/proyectos/${this.proy.id}/exportar/zip`;
      a.download = `QoriCash_${nombre}.zip`;
      a.click();
    },

    renderPaquete() {
      const p = this.paqueteExport;
      if (!p) return '';
      let h = '';

      const seccion = (titulo, items) => {
        if (!items || (Array.isArray(items) ? !items.length : !Object.keys(items).length)) return '';
        return `<div class="export-section">
          <div class="export-section-title">${titulo}</div>
          ${items}
        </div>`;
      };

      const item = (label, contenido) => {
        const txt = typeof contenido==='object' ? JSON.stringify(contenido,null,2) : String(contenido||'');
        const preview = txt.substring(0,80).replace(/\n/g,' ');
        return `<div class="export-item">
          <div>
            <div class="export-item-label">${label}</div>
            <div style="font-size:9px;color:#64748b;margin-top:2px;">${this.esc(preview)}${txt.length>80?'…':''}</div>
          </div>
          <span class="export-item-copy" onclick="window._estudio.copiarTexto('${this.esc(txt).replace(/'/g,"\\'")}')">Copiar</span>
        </div>`;
      };

      // Textos
      const textos = p.textos || {};
      let textoItems = '';
      if (textos.principal) textoItems += item('Texto principal', textos.principal.contenido);
      if (textos.instagram) textoItems += item('Instagram', textos.instagram.contenido);
      if (textos.facebook)  textoItems += item('Facebook', textos.facebook.contenido);
      if (textos.linkedin)  textoItems += item('LinkedIn', textos.linkedin.contenido);
      if (textoItems) h += seccion('Textos', textoItems);

      // Imagenes
      const imgs = p.imagenes || {};
      let imgItems = '';
      if (imgs.prompt_imagen) imgItems += item('Prompt de imagen', imgs.prompt_imagen.contenido);
      if (imgs.direccion_artistica) imgItems += item('Dirección artística', imgs.direccion_artistica);
      if (imgItems) h += seccion('Imagen', imgItems);

      // Video
      const vid = p.video || {};
      let vidItems = '';
      if (vid.guion)     vidItems += item('Guion audiovisual', vid.guion);
      if (vid.storyboard) vidItems += item('Storyboard', vid.storyboard);
      if (vid.prompts)   vidItems += item('Prompts de video', vid.prompts);
      if (vidItems) h += seccion('Video', vidItems);

      // Recomendaciones
      if (p.recomendaciones?.length) {
        const recs = p.recomendaciones.map(r=>`<div class="export-rec">✓ ${this.esc(r)}</div>`).join('');
        h += `<div class="export-section"><div class="export-section-title">Recomendaciones</div>${recs}</div>`;
      }

      return h || '<div style="font-size:11px;color:#64748b;text-align:center;padding:16px;">Sin contenido generado aún — ejecuta los nodos primero.</div>';
    },

    // ── utilities ─────────────────────────────────────────────────────────
    nl2br(s) {
      return String(s||'').replace(/\n/g, '<br>');
    },

    // ── recurso multimedia ────────────────────────────────────────────────
    async subirRecurso(input) {
      if (!input.files?.length||!this.nsel||!this.proy) return;
      const file = input.files[0];
      const nk = String(this.nsel.id);
      const fd = new FormData();
      fd.append('file', file);
      try {
        const r = await fetch(`/contenido/api/proyectos/${this.proy.id}/nodo/${nk}/recurso`, {
          method:'POST', headers:{'X-CSRFToken':CSRF}, body:fd,
        });
        const d = await r.json();
        if (d.ok) {
          this.toast('Recurso subido: '+d.nombre,'success');
          this.updDato('preview','📸 '+d.nombre);
          this.schedSave();
        } else { this.toast(d.msg||'Error','error'); }
      } catch(e) { this.toast('Error al subir','error'); }
    },

    // ── canvas ────────────────────────────────────────────────────────────
    toggleFS() {
      const el=document.getElementById('canvasArea');
      document.fullscreenElement ? document.exitFullscreen() : el.requestFullscreen();
    },

    // ── Alpine CSP workaround: vanilla event delegation + DOM updates ─────
    // Alpine CSP v3.14.8 does not attach @click listeners or evaluate
    // complex :class expressions. We bridge this with delegation and $watch.
    _bindUI() {
      const root = document.getElementById('estudioApp');
      if (!root) return;

      // Delegated click handler (capture phase so it runs before bubbling stops)
      root.addEventListener('click', e => {
        const tab  = e.target.closest('.p-tab[data-tab]');
        if (tab && !e.target.closest('.p-tab-body')) {
          this.tabD = tab.dataset.tab;
          this._updateTabCSS();
          return;
        }
        // pnl-header section toggle (x-show with simple identifier works reactively)
        const hdr = e.target.closest('.pnl-header');
        if (hdr && !e.target.closest('.p-tab')) {
          const body = hdr.nextElementSibling;
          if (body) {
            const prop = body.getAttribute('x-show');
            if (prop && prop in this) { this[prop] = !this[prop]; }
          }
          return;
        }
        const pi   = e.target.closest('.proy-item[data-pid]');
        if (pi)  { this.abrirProy(parseInt(pi.dataset.pid)); return; }
        const rec  = e.target.closest('.ob-rec[data-pid]');
        if (rec) { this.cargarProyecto(parseInt(rec.dataset.pid)); return; }
        const pl   = e.target.closest('.plant-item[data-idx]');
        if (pl)  { this.crearDesdeTemplate(this.plantillas[parseInt(pl.dataset.idx)]); return; }
        const obt  = e.target.closest('.ob-tpl[data-idx]');
        if (obt) { this.crearDesdeOnboarding(this.plantillas[parseInt(obt.dataset.idx)].nombre); return; }
        const chip = e.target.closest('.pilar-chip[data-filtro]');
        if (chip) { this.filtrarIdeas(chip.dataset.filtro); return; }
        const sg   = e.target.closest('[data-sg]');
        if (sg)  { this.chatIn = sg.dataset.sg; return; }
        // data-action buttons
        const btn  = e.target.closest('[data-action]');
        if (btn) {
          const a = btn.dataset.action;
          if (a === 'ejecutar')        { this.ejecutarNodo(); return; }
          if (a === 'generar-paquete') { this.exportarPaquete(); return; }
          if (a === 'zip')             { this.descargarZIP(); return; }
          if (a === 'export-json')     { this.exportarJSON(); return; }
          if (a === 'limpiar-paquete') { this.paqueteExport = null; this._updateExportCSS(); return; }
          if (a === 'guardar-nodo')    { this.guardarNodo(); return; }
          if (a === 'dup-nodo')        { this.dupNodo(); return; }
          if (a === 'del-nodo')        { this.delNodo(); return; }
        }
      }, true);

      // Watch state changes → update DOM (bypasses broken :class reactivity)
      this.$watch('tabD',      () => this._updateTabCSS());
      this.$watch('proy',      () => this._updateProjectCSS());
      this.$watch('nsel',      () => this._updateNselCSS());
      this.$watch('ejecutando',() => this._updateNselCSS());
      this.$watch('exportando',() => this._updateExportCSS());
      this.$watch('paqueteExport', () => this._updateExportCSS());
      // x-html computed strings (Alpine CSP cannot eval function calls with args in directives)
      this.$watch('nsel',  () => { this.nodoFormHtml = this.renderForm(this.nsel); });
      this.$watch('ultimo', () => {
        this.resultadoHtml = this.renderResultadoHtml(this.ultimo?.resultado, this.ultimo?.tipo);
        this.vistaHtml = this.renderVistaPrevia();
      });
      this.$watch('vistaRed', () => { this.vistaHtml = this.renderVistaPrevia(); });
      this.$watch('paqueteExport', () => { this.paqueteHtml = this.renderPaquete(); });

      // Initial DOM state
      this._updateTabCSS();
      this._updateProjectCSS();
    },

    _updateTabCSS() {
      const t = this.tabD;
      document.querySelectorAll('.p-tab[data-tab]').forEach(el => {
        el.classList.toggle('active', el.dataset.tab === t);
      });
      document.querySelectorAll('.p-tab-body[data-tab]').forEach(el => {
        el.classList.toggle('active', el.dataset.tab === t);
      });
    },

    _updateProjectCSS() {
      const p = this.proy;
      const ob = document.querySelector('.canvas-onboarding');
      if (ob) ob.classList.toggle('hidden', !!p);
      document.querySelectorAll('.proy-item[data-pid]').forEach(el => {
        el.classList.toggle('activo', !!(p && p.id === parseInt(el.dataset.pid)));
      });
      // Enable/disable Generar paquete button
      document.querySelectorAll('[data-action="generar-paquete"]').forEach(el => {
        el.disabled = !p || this.exportando;
      });
    },

    _updateNselCSS() {
      const nsel = this.nsel;
      const btn  = document.querySelector('[data-action="ejecutar"]');
      if (btn) {
        const show = !!(nsel && this.esEjecutable(nsel.name));
        btn.style.display = show ? '' : 'none';
        btn.disabled = this.ejecutando;
      }
    },

    _updateExportCSS() {
      const hasPaq = !!this.paqueteExport;
      // Toggle generate vs results sections (x-if negation broken in Alpine CSP)
      document.querySelectorAll('[data-export-state="none"]').forEach(el => {
        el.style.display = hasPaq ? 'none' : '';
      });
      document.querySelectorAll('[data-export-state="has"]').forEach(el => {
        el.style.display = hasPaq ? '' : 'none';
      });
      document.querySelectorAll('[data-action="generar-paquete"]').forEach(el => {
        el.disabled = !this.proy || this.exportando;
      });
    },

    // ── CSP-safe tab / filter / class helpers ────────────────────────────
    setTab(t) { this.tabD = t; },
    tabActivo(t) { return this.tabD === t ? 'active' : ''; },
    proyOculto() { return this.proy ? 'hidden' : ''; },
    proyActivo(id) { return (this.proy && this.proy.id === id) ? 'activo' : ''; },
    filtroActivo(f) { return this.filtroIdeas === f ? 'active' : ''; },
    setVista(r) { this.vistaRed = r; },
    vistaActivo(r) { return this.vistaRed === r ? 'active' : ''; },

    // ── CSP-safe x-for event wrappers ─────────────────────────────────────
    abrirProyEl(e) {
      const el = e.currentTarget.closest('[data-pid]') || e.currentTarget;
      const id = parseInt(el.dataset.pid);
      if (id) this.abrirProy(id);
    },
    cargarProyectoEl(e) {
      const el = e.currentTarget.closest('[data-pid]') || e.currentTarget;
      const id = parseInt(el.dataset.pid);
      if (id) this.cargarProyecto(id);
    },
    usarIdeaEl(e) {
      const idx = parseInt(e.currentTarget.dataset.idx);
      if (!isNaN(idx)) this.usarIdea(this.ideas[idx]);
    },
    desarrollarIdeaEl(e) {
      const idx = parseInt(e.currentTarget.dataset.idx);
      if (!isNaN(idx)) this.desarrollarIdeaConAsistente(this.ideas[idx]);
    },
    dstartEl(e) {
      const tipo = e.currentTarget.dataset.tipo;
      if (tipo) this.dstart(e, tipo);
    },
    addNodoEl(e) {
      const tipo = (e.currentTarget.closest('[data-tipo]') || e.currentTarget).dataset.tipo;
      if (tipo) this.addNodo(tipo);
    },
    crearDesdeTemplateEl(e) {
      const idx = parseInt((e.currentTarget.closest('[data-idx]') || e.currentTarget).dataset.idx);
      if (!isNaN(idx)) this.crearDesdeTemplate(this.plantillas[idx]);
    },
    crearDesdeOnboardingEl(e) {
      const idx = parseInt((e.currentTarget.closest('[data-idx]') || e.currentTarget).dataset.idx);
      if (!isNaN(idx)) this.crearDesdeOnboarding(this.plantillas[idx].nombre);
    },
    setChatInEl(e) {
      const sg = (e.currentTarget.closest('[data-sg]') || e.currentTarget).dataset.sg;
      if (sg !== undefined) this.chatIn = sg;
    },
    filtrarIdeasEl(e) {
      const pilar = e.currentTarget.dataset.filtro !== undefined
        ? e.currentTarget.dataset.filtro
        : '';
      this.filtrarIdeas(pilar);
    },

    // ── CSP-safe computed helpers ─────────────────────────────────────────
    mktTitle() {
      if (!this.mercadoCtx) return '';
      return this.mercadoCtx.vigente
        ? 'Actualizado hace ' + this.mercadoCtx.age_min + ' min'
        : 'Datos desactualizados';
    },
    mktTc() {
      return this.mercadoCtx?.usdpen ? 'S/' + this.mercadoCtx.usdpen.toFixed(4) : '';
    },
    mktChg() {
      const chg = (this.mercadoCtx?.usdpen_chg || 0);
      return (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%';
    },
    pilarCls(idea) { return 'pilar-' + (idea.pilar || ''); },
    ideaAngulo(idea) { return '📊 ' + idea.angulo_sugerido; },
    dotCls(n) { return 'dot-' + n.tipo; },
    nodoLbl(n) { return n.emoji + ' ' + n.label; },
    proyDot(p) { return 'dot-' + (p.pilar || 'resultado_final'); },
    proyDate(p) { return (p.updated_at || '').split(' ')[0]; },
    plantNodosStr(pl) { return pl.nodos + ' nodos'; },
    nbCls() { return this.nsel ? 'nb-' + this.nsel.name : ''; },
    propNodosStr() {
      const ns = (this.propuestaNodos?.nodos || []);
      return ns.length + ' nodos — ' + ns.map(n => n.tipo).join(' → ');
    },

    // ── toast ─────────────────────────────────────────────────────────────
    toast(msg, tipo='info') {
      const c = document.getElementById('toasts');
      if (!c) return;
      const el = document.createElement('div');
      el.className = `ec-toast ${tipo}`;
      const _ic = {success:'✓', error:'✗', info:'ℹ'};
      el.innerHTML = `<span>${_ic[tipo]||'ℹ'}</span> <span>${msg}</span>`;
      c.appendChild(el);
      setTimeout(()=>{ el.style.opacity='0'; el.style.transition='opacity .3s'; },2500);
      setTimeout(()=>el.remove(),2800);
    },
  };
}

// Register with Alpine CSP build (x-data="estudio" without invocation parens)
document.addEventListener('alpine:init', () => Alpine.data('estudio', estudio));
