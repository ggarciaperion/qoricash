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
    // Computed boolean props — Alpine CSP cannot evaluate negations/compounds in directives
    nselEmpty: true,     // !nsel
    noProy: true,        // !proy
    noIdeas: false,      // !cargandoIdeas && ideas.length===0
    noProyectos: false,  // proyectos.length===0
    hasProyectos: _PROYECTOS.length > 0,
    proyectosRecientes: _PROYECTOS.slice(0, 6),
    ideasHtml: '',       // rendered by _renderIdeasHtml()
    proyectosHtml: '',   // rendered by _renderProyectosHtml()
    noMsgs: true,        // chatMsgs.length===0
    noUltimo: true,      // !ultimo
    noVisual: true,      // !contextoVisual || !Object.keys(contextoVisual).length
    hasVisual: false,    // contextoVisual && Object.keys(contextoVisual).length
    hasColores: false,   // contextoVisual.colores_recurrentes?.length
    _dfError: '',        // set when Drawflow init fails; shown on canvas actions
    nselLbl: '',         // precomputed nselLabel() — Alpine CSP warns on method calls with args

    init() {
      window._estudio = this;
      this.cargarMercadoCtx();
      this.$nextTick(() => {
        // initDF() MUST NOT block _bindUI() — wrap so any Drawflow failure is
        // isolated to canvas-only features while all other controls keep working.
        try { this.initDF(); } catch(e) {
          this._dfError = 'Canvas no disponible (' + e.message + ')';
          console.error('[estudio] initDF error:', e);
        }
        this._bindUI();  // always runs, independent of canvas
      });
    },

    initDF() {
      const el = document.getElementById('drawflow');
      if (!el) return;
      if (typeof Drawflow === 'undefined') {
        throw new Error('Drawflow no cargado — verifica drawflow.min.js');
      }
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
            `<div style="font-size:11px;color:#526177;margin-top:4px;">
              📎 <a href="${r.path}" target="_blank" style="color:#3d53a2;">${r.nombre}</a>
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

      this.chatMsgs.push({role:'user', content:msg, html: this.esc(msg)});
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
          const html = this.nl2br(this.esc(d.respuesta));
          this.chatMsgs.push({role:'assistant', content: d.respuesta, html});
          if (d.tipo === 'canvas_estructura' && d.payload?.nodos?.length) {
            this.propuestaNodos = d.payload;
          }
        } else {
          const errMsg = '⚠️ '+(d.error||'Error desconocido');
          this.chatMsgs.push({role:'assistant', content:errMsg, html:this.esc(errMsg)});
        }
      } catch(e) {
        const connErr = '⚠️ Error de conexión. Intenta nuevamente.';
        this.chatMsgs.push({role:'assistant', content:connErr, html:this.esc(connErr)});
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
        if (d.ok) this.ideas = this._processIdeas(d.ideas);
      } catch(e) {}
      this.cargandoIdeas = false;
    },

    async filtrarIdeas(pilar) {
      this.filtroIdeas = pilar;
      this._updateChipsCSS();
      await this.recargarIdeas();
    },

    _updateChipsCSS() {
      const f = this.filtroIdeas;
      document.querySelectorAll('.pilar-chip[data-filtro]').forEach(el => {
        el.classList.toggle('active', el.dataset.filtro === f);
      });
    },

    _processIdeas(ideas) {
      return (ideas || []).map(idea => ({
        ...idea,
        pilar_cls:   'pilar-' + (idea.pilar || ''),
        pilar_label: idea.pilar_label || idea.pilar || '',
      }));
    },

    _escHtml(str) {
      return String(str || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
    },

    _renderIdeasHtml() {
      return (this.ideas || []).map((idea, idx) => {
        const cls    = 'pilar-' + (idea.pilar || '');
        const label  = this._escHtml(idea.pilar_label || idea.pilar || '');
        const titulo = this._escHtml(idea.titulo || '');
        const desc   = this._escHtml(idea.descripcion || '');
        const angulo = idea.angulo_sugerido
          ? `<div style="font-size:9px;color:#146785;margin-top:2px;">${this._escHtml(idea.angulo_sugerido)}</div>`
          : '';
        return `<div class="idea-card">
  <div class="idea-pilar ${cls}">${label}</div>
  <div class="idea-titulo">${titulo}</div>
  <div class="idea-desc">${desc}</div>
  ${angulo}
  <div class="idea-acciones">
    <button data-action="usar-idea" data-idx="${idx}">↗ Crear proyecto</button>
    <button data-action="desarrollar-idea" data-idx="${idx}">💬 Explorar</button>
  </div>
</div>`;
      }).join('');
    },

    _renderProyectosHtml() {
      return (this.proyectos || []).map(p => {
        const activo = (this.proy && this.proy.id === p.id) ? ' activo' : '';
        const dot    = 'dot-' + (p.pilar || 'resultado_final');
        const fecha  = this._escHtml((p.updated_at || '').split(' ')[0]);
        const nombre = this._escHtml(p.nombre || '');
        return `<div class="proy-item${activo}" data-pid="${p.id}">
  <div class="nodo-dot ${dot}"></div>
  <span class="proy-nombre">${nombre}</span>
  <span style="font-size:9px;color:#4b586d;">${fecha}</span>
</div>`;
      }).join('');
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
          <div style="font-size:13px;font-weight:700;color:#14704a;margin-bottom:4px;">Propuesta #${resultado.propuesta_id} creada</div>
          <div style="font-size:11px;color:#48576c;margin-bottom:12px;">${this.esc(resultado.mensaje||'')}</div>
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
            ${s.subtitulo ? `<div style="font-size:10px;color:#3d53a2;">${this.esc(s.subtitulo)}</div>` : ''}
            ${s.texto ? `<div class="res-slide-texto">${this.esc(s.texto)}</div>` : ''}
          </div>`
        ).join('');
        return `<div>
          <div style="font-size:11px;color:#3d53a2;font-weight:600;margin-bottom:5px;">
            🗂 ${this.esc(resultado.titulo_carrusel||'Carrusel')}
          </div>
          <div class="res-slides">${slides}</div>
        </div>`;
      }

      // Revisión editorial
      if (resultado.criterios) {
        const badge = resultado.aprobado
          ? '<span style="color:#14704a;font-weight:700;font-size:12px;">✓ APROBADO</span>'
          : '<span style="color:#b42335;font-weight:700;font-size:12px;">⚠ CON OBSERVACIONES</span>';
        const criterios = (resultado.criterios||[]).map(c =>
          `<div class="res-criterio ${c.resultado==='SI'?'ok':'warn'}">
            <span style="min-width:14px;">${c.resultado==='SI'?'✓':'✗'}</span>
            <span style="min-width:120px;color:#48576c;">${this.esc(c.nombre||'')}</span>
            <span class="res-crit-obs">${this.esc(c.observacion||'')}</span>
          </div>`
        ).join('');
        const sugs = (resultado.sugerencias||[]);
        const sugsHtml = sugs.length ? `<ul class="res-sugs">${sugs.map(s=>`<li>${this.esc(s)}</li>`).join('')}</ul>` : '';
        const bloqueo = resultado.bloqueo && resultado.bloqueo !== 'null'
          ? `<div style="color:#b42335;font-size:10px;margin-top:5px;">⛔ ${this.esc(resultado.bloqueo)}</div>` : '';
        return `<div>
          ${badge}
          <div style="font-size:11px;color:#48576c;margin:5px 0;">${this.esc(resultado.resumen||'')}</div>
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
          <span style="font-size:9px;color:#526177;flex:1;text-align:right;">${this.esc(f.observacion||'')}</span>
        </div>`
      ).join('');

      return `<div>
        <div style="font-size:11px;color:#943a94;font-weight:700;margin-bottom:7px;">🎭 Dirección Artística</div>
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
        pendiente:     {label:'Pendiente',    color:'#4b586d'},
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
          ${promptEn ? `<div style="color:#3856b1;font-size:10px;margin-top:3px;font-style:italic;">${this.esc(promptEn.substring(0,120))}…</div>` : ''}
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
        ${titulo ? `<div style="font-size:11px;color:#3d53a2;margin-bottom:5px;font-weight:600;">${this.esc(titulo)}</div>` : ''}
        <div class="res-escenas">${escsHtml}</div>
        ${notas ? `<div style="font-size:10px;color:#526177;margin-top:5px;">📝 ${this.esc(notas)}</div>` : ''}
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
            <div style="font-size:9px;color:#526177;margin-top:2px;">${this.esc(preview)}${txt.length>80?'…':''}</div>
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

      return h || '<div style="font-size:11px;color:#526177;text-align:center;padding:16px;">Sin contenido generado aún — ejecuta los nodos primero.</div>';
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
    // Alpine CSP v3.14.8 cannot evaluate ternaries, negations, compound &&/||,
    // assignments, or function calls with loop variables in directives.
    // A pageerror from any broken directive aborts the entire component init,
    // silencing even valid @click="simpleMethod()" bindings.
    // Fix: replace all broken directives with data-action + vanilla delegation.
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
        // Skip if clicking a [data-action] child (e.g. recargar-ideas button inside header)
        const hdr = e.target.closest('.pnl-header');
        if (hdr && !e.target.closest('.p-tab') && !e.target.closest('[data-action]')) {
          const body = hdr.nextElementSibling;
          if (body) {
            const prop = body.getAttribute('x-show');
            if (prop && prop in this) {
              this[prop] = !this[prop];
              // Update chevron icon (ternary :class broken in Alpine CSP)
              const chevron = hdr.querySelector('.pnl-chevron');
              if (chevron) {
                if (chevron.dataset.open) {
                  chevron.textContent = this[prop] ? chevron.dataset.open : chevron.dataset.closed;
                } else {
                  chevron.classList.toggle('bi-chevron-up', this[prop]);
                  chevron.classList.toggle('bi-chevron-down', !this[prop]);
                }
              }
            }
          }
          return;
        }
        const pi   = e.target.closest('.proy-item[data-pid]');
        if (pi)  { this.abrirProy(parseInt(pi.dataset.pid)); return; }
        const rec  = e.target.closest('.ob-rec[data-pid]');
        if (rec) { this.cargarProyecto(parseInt(rec.dataset.pid)); return; }
        // :data-idx="$index" breaks Alpine CSP ($index is not CSP-safe) — use DOM position fallback
        const pl   = e.target.closest('.plant-item');
        if (pl) {
          let idx = parseInt(pl.dataset.idx);
          if (isNaN(idx)) idx = [...document.querySelectorAll('.plant-item')].indexOf(pl);
          if (idx >= 0 && idx < this.plantillas.length) this.crearDesdeTemplate(this.plantillas[idx]);
          return;
        }
        const obt  = e.target.closest('.ob-tpl');
        if (obt) {
          let idx = parseInt(obt.dataset.idx);
          if (isNaN(idx)) idx = [...document.querySelectorAll('.ob-tpl')].indexOf(obt);
          if (idx >= 0 && idx < this.plantillas.length) this.crearDesdeOnboarding(this.plantillas[idx].nombre);
          return;
        }
        const chip = e.target.closest('.pilar-chip[data-filtro]');
        if (chip) { this.filtrarIdeas(chip.dataset.filtro); return; }
        const sg   = e.target.closest('[data-sg]');
        if (sg)  { this.chatIn = sg.dataset.sg; return; }
        // data-action buttons
        const btn  = e.target.closest('[data-action]');
        if (btn) {
          const a = btn.dataset.action;
          // layout panel toggles
          if (a === 'toggle-pizq')   { this.pizqV = !this.pizqV; this._updatePanelCSS(); return; }
          if (a === 'toggle-pder')   { this.pderV = !this.pderV; this._updatePanelCSS(); return; }
          // onboarding & project creation
          if (a === 'nuevo')         { this.abrirModal(); return; }
          if (a === 'rapido')        { this.abrirModoRapido(); return; }
          if (a === 'director')      { this.abrirDirectorCreativo(); return; }
          if (a === 'dup')           { this.duplicar(); return; }
          if (a === 'guardar')       { this.guardar(); return; }
          if (a === 'forzar-guardado')   { this.forzarGuardado(); return; }
          if (a === 'recargar-servidor') { this.recargarDesdeServidor(); return; }
          // canvas toolbar
          if (a === 'zoom-in')  { this.df && this.df.zoom_in(); return; }
          if (a === 'zoom-out') { this.df && this.df.zoom_out(); return; }
          if (a === 'zoom-fit') { this.df && this.df.zoom_refresh(); return; }
          if (a === 'fullscreen') { this.toggleFS(); return; }
          // nodo panel
          if (a === 'ejecutar')        { this.ejecutarNodo(); return; }
          if (a === 'guardar-nodo')    { this.guardarNodo(); return; }
          if (a === 'dup-nodo')        { this.dupNodo(); return; }
          if (a === 'del-nodo')        { this.delNodo(); return; }
          // director creativo / chat
          if (a === 'enviar-chat')    { this.enviarChat(); return; }
          if (a === 'aplicar-canvas') { if (this.propuestaNodos) this.aplicarEstructuraCanvas(this.propuestaNodos); return; }
          if (a === 'descartar-propuesta') { this.propuestaNodos = null; return; }
          // resultado
          if (a === 'usar-resultado') { this.usarResultadoEnChat(); return; }
          if (a === 'copiar')         { this.copiar(); return; }
          // vista
          if (a === 'set-vista') { this.vistaRed = btn.dataset.vista || 'instagram'; this._updateVistaCSS(); return; }
          // exportar
          if (a === 'generar-paquete') { this.exportarPaquete(); return; }
          if (a === 'zip')             { this.descargarZIP(); return; }
          if (a === 'export-json')     { this.exportarJSON(); return; }
          if (a === 'limpiar-paquete') { this.paqueteExport = null; this._updateExportCSS(); return; }
          // continuidad visual
          if (a === 'limpiar-visual')  { this.guardarContextoVisual({}); return; }
          // ideas
          if (a === 'buscar-tema')     { this.buscarTema(); return; }
          if (a === 'recargar-ideas')  { this.recargarIdeas(); return; }
          if (a === 'usar-idea') {
            const idx = parseInt(btn.dataset.idx);
            if (!isNaN(idx) && idx < this.ideas.length) this.usarIdea(this.ideas[idx]);
            return;
          }
          if (a === 'desarrollar-idea') {
            const idx = parseInt(btn.dataset.idx);
            if (!isNaN(idx) && idx < this.ideas.length) this.desarrollarIdeaConAsistente(this.ideas[idx]);
            return;
          }
        }
      }, true);

      // Keydown for chat textarea (complex handler breaks Alpine CSP)
      const chatInput = document.getElementById('chatInput');
      if (chatInput) {
        chatInput.addEventListener('keydown', e => {
          if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); this.enviarChat(); }
        });
      }

      // Watch state changes → update DOM (bypasses broken :class reactivity)
      this.$watch('tabD',      () => this._updateTabCSS());
      this.$watch('proy',      () => { this._updateProjectCSS(); this.noProy = !this.proy; });
      this.$watch('nsel',      () => { this.nselEmpty = !this.nsel; this.nselLbl = this.nselLabel(); this._updateNselCSS(); });
      this.$watch('ejecutando',() => this._updateNselCSS());
      this.$watch('modificado',() => this._updateModificadoCSS());
      this.$watch('exportando',() => this._updateExportCSS());
      this.$watch('paqueteExport', () => this._updateExportCSS());
      this.$watch('mercadoCtx',    () => this._updateMktCSS());
      this.$watch('ideas',  () => {
        this.noIdeas = !this.cargandoIdeas && this.ideas.length === 0;
        this.ideasHtml = this._renderIdeasHtml();
      });
      this.$watch('cargandoIdeas', () => { this.noIdeas = !this.cargandoIdeas && this.ideas.length === 0; });
      this.$watch('proyectos', () => {
        this.noProyectos        = this.proyectos.length === 0;
        this.hasProyectos       = this.proyectos.length > 0;
        this.proyectosRecientes = this.proyectos.slice(0, 6);
        this.proyectosHtml      = this._renderProyectosHtml();
      });
      this.$watch('chatMsgs',  () => { this.noMsgs = this.chatMsgs.length === 0; this._updateChatCSS(); });
      this.$watch('chatIn',    () => this._updateChatCSS());
      this.$watch('chatSending',() => this._updateChatCSS());
      this.$watch('ultimo',    () => { this.noUltimo = !this.ultimo; });
      this.$watch('contextoVisual', () => this._updateContextoVisualCSS());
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
      this._updatePanelCSS();
      this._updateMktCSS();
      this._updateVistaCSS();
      this._updateChatCSS();
      this.noProyectos        = this.proyectos.length === 0;
      this.hasProyectos       = this.proyectos.length > 0;
      this.proyectosRecientes = this.proyectos.slice(0, 6);
      this.noIdeas            = !this.cargandoIdeas && this.ideas.length === 0;
      // Preprocess initial ideas (pilar_cls, pilar_label) then render HTML
      this.ideas = this._processIdeas(this.ideas);
      this.ideasHtml     = this._renderIdeasHtml();
      this.proyectosHtml = this._renderProyectosHtml();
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
      // proyecto-nombre-input: value and disabled (ternary/negation break Alpine CSP)
      const inp = document.getElementById('proyNombreInput');
      if (inp) { inp.value = p ? (p.nombre || '') : ''; inp.disabled = !p; }
      // btnDup: visible only when project active
      const dup = document.getElementById('btnDup');
      if (dup) dup.style.display = p ? '' : 'none';
      // btnGuardar: visible only when project active AND modified
      this._updateModificadoCSS();
      // Enable/disable Generar paquete button
      document.querySelectorAll('[data-action="generar-paquete"]').forEach(el => {
        el.disabled = !p || this.exportando;
      });
    },

    _updateModificadoCSS() {
      const btn = document.getElementById('btnGuardar');
      if (btn) btn.style.display = (this.proy && this.modificado) ? '' : 'none';
    },

    _updateNselCSS() {
      const nsel = this.nsel;
      const btn  = document.querySelector('[data-action="ejecutar"]');
      if (btn) {
        const show = !!(nsel && this.esEjecutable(nsel.name));
        btn.style.display = show ? '' : 'none';
        btn.disabled = this.ejecutando;
      }
      // spnEjecutar / spnEjecutando (x-show negation broken in Alpine CSP)
      const spnOk = document.getElementById('spnEjecutar');
      const spnWk = document.getElementById('spnEjecutando');
      if (spnOk) spnOk.style.display = this.ejecutando ? 'none' : '';
      if (spnWk) spnWk.style.display = this.ejecutando ? '' : 'none';
    },

    _updatePanelCSS() {
      const pi = document.getElementById('panelIzq');
      if (pi) pi.classList.toggle('collapsed', !this.pizqV);
      const pd = document.getElementById('panelDer');
      if (pd) pd.classList.toggle('collapsed', !this.pderV);
    },

    _updateMktCSS() {
      const ctx = this.mercadoCtx;
      const pill = document.getElementById('mktPill');
      const noData = document.getElementById('mktNoData');
      const show = !!(ctx && ctx.disponible && ctx.usdpen);
      if (pill) pill.style.display = show ? '' : 'none';
      if (noData) noData.style.display = show ? 'none' : '';
      if (show && ctx) {
        const tc  = document.getElementById('mktTc');
        const chg = document.getElementById('mktChg');
        const ts  = document.getElementById('mktTs');
        const tr  = document.getElementById('mktTrend');
        if (tc)  tc.textContent  = 'S/' + ctx.usdpen.toFixed(4);
        if (chg) {
          const v = ctx.usdpen_chg || 0;
          chg.textContent = (v >= 0 ? '+' : '') + v.toFixed(2) + '%';
          chg.className = 'mkt-chg ' + (v >= 0 ? 'up' : 'down');
        }
        if (ts)  ts.textContent  = ctx.captured_at_str || '';
        if (tr && ctx.analisis) {
          const t = ctx.analisis.trend;
          tr.textContent = t === 'alza' ? '↑' : t === 'baja' ? '↓' : '→';
          tr.style.color = t === 'alza' ? '#14704a' : t === 'baja' ? '#b42335' : '#48576c';
          tr.style.display = '';
        }
        if (pill) pill.title = this.mktTitle();
      }
    },

    _updateVistaCSS() {
      const r = this.vistaRed;
      document.querySelectorAll('.vista-btn[data-vista]').forEach(el => {
        el.classList.toggle('active', el.dataset.vista === r);
      });
    },

    _updateChatCSS() {
      const btn = document.getElementById('btnEnviarChat');
      if (btn) btn.disabled = this.chatSending || !this.chatIn.trim();
    },

    _updateContextoVisualCSS() {
      const cv = this.contextoVisual;
      const hasCtx = !!(cv && Object.keys(cv).length);
      this.noVisual  = !hasCtx;
      this.hasVisual = hasCtx;
      this.hasColores = !!(hasCtx && cv.colores_recurrentes && cv.colores_recurrentes.length);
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
    _ideaIdxFromEl(el) {
      // :data-idx="$index" breaks Alpine CSP — fall back to position among idea-card elements
      let idx = parseInt(el.dataset.idx);
      if (isNaN(idx)) {
        const card = el.closest('.idea-card');
        if (card) idx = [...document.querySelectorAll('.idea-card')].indexOf(card);
      }
      return isNaN(idx) ? -1 : idx;
    },
    usarIdeaEl(e) {
      const idx = this._ideaIdxFromEl(e.currentTarget);
      if (idx >= 0 && idx < this.ideas.length) this.usarIdea(this.ideas[idx]);
    },
    desarrollarIdeaEl(e) {
      const idx = this._ideaIdxFromEl(e.currentTarget);
      if (idx >= 0 && idx < this.ideas.length) this.desarrollarIdeaConAsistente(this.ideas[idx]);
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
      // :data-idx="$index" breaks Alpine CSP — use DOM position fallback
      const el = e.currentTarget.closest('.plant-item') || e.currentTarget;
      let idx = parseInt(el.dataset.idx);
      if (isNaN(idx)) idx = [...document.querySelectorAll('.plant-item')].indexOf(el);
      if (idx >= 0 && idx < this.plantillas.length) this.crearDesdeTemplate(this.plantillas[idx]);
    },
    crearDesdeOnboardingEl(e) {
      const el = e.currentTarget.closest('.ob-tpl') || e.currentTarget;
      let idx = parseInt(el.dataset.idx);
      if (isNaN(idx)) idx = [...document.querySelectorAll('.ob-tpl')].indexOf(el);
      if (idx >= 0 && idx < this.plantillas.length) this.crearDesdeOnboarding(this.plantillas[idx].nombre);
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
    // nselLabel() — CSP-safe no-arg replacement for nsel?label(nsel.name):'' ternary
    nselLabel() { return this.nsel ? this.label(this.nsel.name) : ''; },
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


// ══════════════════════════════════════════════════════════════════════════════
// BANDEJA DE PROPUESTAS — Oficina de Marketing Automatizada
// Vanilla JS (no Alpine) para evitar limitaciones CSP en el módulo principal.
// ══════════════════════════════════════════════════════════════════════════════

(function () {
  'use strict';

  const PILAR_ICONS = {
    mercados:  'bi-graph-up-arrow',
    educacion: 'bi-mortarboard',
    marca:     'bi-gem',
    comercial: 'bi-megaphone',
    comunidad: 'bi-people',
  };
  const METRICA_ICONS = {
    guardado:   'bi-bookmark',
    compartido: 'bi-share',
    comentario: 'bi-chat',
    clic:       'bi-cursor',
  };
  const STATUS_LABEL = {
    borrador:   'Borrador',
    aprobado:   'Aprobado',
    rechazado:  'Descartado',
    programado: 'Programado',
  };

  const _esc = s => String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');

  function _post(url, data) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': (typeof CSRF !== 'undefined' ? CSRF : '') },
      body: JSON.stringify(data || {}),
    }).then(r => r.json());
  }

  function _cardHtml(p) {
    const pilarCls  = `bd-pilar-${p.pilar || 'comercial'}`;
    const icon      = PILAR_ICONS[p.pilar] || 'bi-file-text';
    const canalIcon = {linkedin:'bi-linkedin', instagram:'bi-instagram', facebook:'bi-facebook',
                       reel:'bi-camera-video'}[p.canal] || 'bi-megaphone';
    const statusCls = { aprobado: 'aprobado', rechazado: 'rechazado', borrador: '' }[p.status] || '';
    const metricaIcon = METRICA_ICONS[p.objetivo_metrica] || 'bi-bookmark';

    const imgHtml = p.image_url
      ? `<img src="${_esc(p.image_url)}" alt="Vista previa" loading="lazy">`
      : `<div class="bd-preview-placeholder"><i class="bi ${icon}"></i><span>Sin imagen aún</span></div>`;

    const revNota = p.revisor_notas
      ? `<div class="bd-revisor-nota">${_esc(p.revisor_notas.substring(0,120))}</div>` : '';

    const corrBadge = p.correcciones && p.correcciones.length
      ? `<div class="bd-correccion-badge"><i class="bi bi-wrench"></i> ${p.correcciones.length} corrección(es) aplicada(s)</div>` : '';

    const metHtml = p.objetivo_metrica
      ? `<div class="bd-metrica"><i class="bi ${metricaIcon}"></i> Meta: ${_esc(p.objetivo_metrica)}</div>` : '';

    const statusBadgeColor = { aprobado:'#14704a', rechazado:'#b42335', borrador:'#526177' }[p.status] || '#526177';

    return `
<div class="bd-card ${statusCls}" data-proposal-id="${p.id}">
  <div class="bd-card-header">
    <span class="bd-pilar-badge ${pilarCls}"><i class="bi ${icon}"></i> ${_esc(p.pilar || '—')}</span>
    <span class="bd-card-topic" title="${_esc(p.topic)}">${_esc(p.topic)}</span>
    <i class="bi ${canalIcon} bd-canal-icon" title="${_esc(p.canal)}"></i>
  </div>
  <div class="bd-card-preview" onclick="window._bandeja.verPreview(${p.id})" title="Ver copia completa">
    ${imgHtml}
    ${p.carousel_zip_url ? '<span style="position:absolute;top:4px;right:4px;background:#3856b1;color:#fff;font-size:9px;padding:2px 6px;border-radius:4px;">CARRUSEL</span>' : ''}
  </div>
  <div class="bd-card-body">
    <div class="bd-copy-text">${_esc(p.text_body)}</div>
    ${metHtml}
    ${revNota}
    ${corrBadge}
    <div style="font-size:9px;color:${statusBadgeColor};margin-top:4px;font-weight:600;">${_esc(STATUS_LABEL[p.status] || p.status)}</div>
  </div>
  <div class="bd-card-actions">
    ${p.status !== 'aprobado' && p.status !== 'rechazado'
      ? `<button class="bd-btn aprobar" onclick="window._bandeja.aprobar(${p.id})"><i class="bi bi-check-lg"></i> Aprobar</button>
         <button class="bd-btn ajuste"   onclick="window._bandeja.pedirAjuste(${p.id},'${_esc(p.text_body).replace(/'/g,"\\'")}')"><i class="bi bi-pencil"></i> Ajustar</button>
         <button class="bd-btn descartar" onclick="window._bandeja.descartar(${p.id})"><i class="bi bi-x-lg"></i> Descartar</button>`
      : ''}
    <button class="bd-btn canvas" onclick="window._bandeja.abrirCanvas(${p.id})"><i class="bi bi-diagram-3"></i> Canvas</button>
    <button class="bd-btn" onclick="window._bandeja.descargar(${p.id})" title="Descargar ZIP"><i class="bi bi-download"></i></button>
    ${p.carousel_zip_url ? `<a class="bd-btn" href="${_esc(p.carousel_zip_url)}" download title="Descargar carrusel ZIP"><i class="bi bi-files"></i></a>` : ''}
  </div>
</div>`;
  }

  const _bandeja = {
    _proposals: [],
    _collapsed: false,
    _diagVisible: false,

    async init() {
      await this.cargar();
    },

    async cargar() {
      const loading = document.getElementById('bdLoading');
      const cards   = document.getElementById('bdCards');
      const empty   = document.getElementById('bdEmpty');
      if (loading) loading.style.display = '';
      if (cards)   cards.style.display   = 'none';
      if (empty)   empty.style.display   = 'none';

      try {
        const r = await fetch('/contenido/api/bandeja-hoy');
        const d = await r.json();
        this._lastData = d;
        this._renderStatus(d);

        if (!d.proposals || d.proposals.length === 0) {
          if (loading) loading.style.display = 'none';
          if (empty)   empty.style.display   = '';
          return;
        }

        this._proposals = d.proposals;
        const html = d.proposals.map(p => _cardHtml(p)).join('');
        if (cards) { cards.innerHTML = html; cards.style.display = ''; }
        if (loading) loading.style.display = 'none';

      } catch (e) {
        if (loading) { loading.innerHTML = `<span style="color:#b42335;">Error al cargar: ${_esc(String(e))}</span>`; }
      }
    },

    _renderStatus(d) {
      const badge = document.getElementById('bdStatusBadge');
      const fecha = document.getElementById('bdFecha');
      const btnForzar = document.getElementById('bdBtnForzar');
      if (fecha) fecha.textContent = d.fecha || '';

      const labels = { listo:'Listo', generando:'Generando…', parcial:'Parcial', error:'Error', sin_entrega:'Sin entrega' };
      if (badge) {
        badge.textContent = labels[d.status] || d.status;
        badge.className   = `bandeja-badge ${d.status || ''}`;
      }
      if (btnForzar) btnForzar.style.display = (d.status === 'sin_entrega' || d.status === 'error') ? '' : 'none';
    },

    async aprobar(id) {
      const r = await _post(`/contenido/api/propuesta/${id}/bandeja-aprobar`);
      if (r.ok) this._refreshCard(id, 'aprobado');
    },

    async descartar(id) {
      if (!confirm('¿Descartar esta propuesta?')) return;
      const r = await _post(`/contenido/api/propuesta/${id}/bandeja-descartar`);
      if (r.ok) this._refreshCard(id, 'rechazado');
    },

    async pedirAjuste(id, textoActual) {
      this._showAjusteModal(id, textoActual);
    },

    _showAjusteModal(id, textoActual) {
      const existing = document.getElementById('bdAjusteModal');
      if (existing) existing.remove();

      const div = document.createElement('div');
      div.id = 'bdAjusteModal';
      div.className = 'bd-ajuste-modal';
      div.innerHTML = `
<div class="bd-ajuste-box">
  <h4><i class="bi bi-pencil-square"></i> Solicitar ajuste</h4>
  <p style="font-size:11px;color:#526177;margin:0 0 10px;">
    Indica qué quieres cambiar. El agente revisará y entregará una nueva versión.
  </p>
  <textarea id="bdAjusteText" placeholder="Ej: El gancho es muy genérico. Hazlo más concreto con el dato del TC de hoy."></textarea>
  <div class="bd-ajuste-actions">
    <button class="bd-btn" onclick="document.getElementById('bdAjusteModal').remove()">Cancelar</button>
    <button class="bd-btn aprobar" id="bdAjusteEnviar"><i class="bi bi-send"></i> Enviar ajuste</button>
  </div>
</div>`;
      document.body.appendChild(div);

      document.getElementById('bdAjusteEnviar').addEventListener('click', async () => {
        const instruccion = document.getElementById('bdAjusteText').value.trim();
        if (!instruccion) return;
        const btn = document.getElementById('bdAjusteEnviar');
        btn.disabled = true; btn.textContent = 'Ajustando…';
        try {
          const r = await _post(`/contenido/api/propuesta/${id}/bandeja-ajuste`, { instruccion });
          if (r.ok) {
            div.remove();
            await this.cargar();
          } else {
            btn.disabled = false; btn.textContent = 'Error — reintentar';
          }
        } catch(e) { btn.disabled = false; btn.textContent = 'Error'; }
      });
    },

    async abrirCanvas(id) {
      const r = await _post(`/contenido/api/propuesta/${id}/abrir-canvas`);
      if (r.ok) {
        // Si el Estudio está abierto, cargar el proyecto en el canvas
        if (window._estudio && r.proyecto_id) {
          window._estudio.cargarProy(r.proyecto_id);
        }
        this.toggle(false);  // colapsar bandeja para mostrar canvas
      }
    },

    descargar(id) {
      window.location.href = `/contenido/api/propuesta/${id}/bandeja-descargar`;
    },

    verPreview(id) {
      const p = this._proposals.find(x => x.id === id);
      if (!p) return;
      const win = window.open('', '_blank');
      if (!win) return;
      const slides = p.slides && p.slides.length
        ? p.slides.map((s, i) => `<div style="margin-top:16px;padding:12px;background:#f7f9fc;border-radius:8px;">
            <b style="font-size:12px;">Lámina ${i+1}: ${_esc(s.titulo||'')}</b><br>
            <span style="font-size:11px;color:#526177;">${_esc(s.cuerpo||'')}</span>
          </div>`).join('')
        : '';
      win.document.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>${_esc(p.topic)}</title>
<style>body{font-family:system-ui,sans-serif;max-width:680px;margin:40px auto;padding:20px;color:#243249;}
img{max-width:100%;border-radius:8px;}h2{font-size:18px;}
.meta{font-size:11px;color:#526177;margin-bottom:16px;}
.copy{font-size:13px;line-height:1.6;white-space:pre-wrap;background:#f7f9fc;padding:16px;border-radius:8px;}</style>
</head><body>
<h2>${_esc(p.topic)}</h2>
<div class="meta">Pilar: ${_esc(p.pilar)} · Canal: ${_esc(p.canal)} · Meta: ${_esc(p.objetivo_metrica)}</div>
${p.image_url ? `<img src="${_esc(p.image_url)}" alt="Imagen">` : ''}
<div class="copy">${_esc(p.text_body)}</div>
${p.cta ? `<p style="font-size:12px;color:#3856b1;margin-top:12px;">CTA: ${_esc(p.cta)}</p>` : ''}
${p.hashtags ? `<p style="font-size:11px;color:#526177;">${_esc(p.hashtags)}</p>` : ''}
${slides ? `<h3 style="font-size:14px;margin-top:20px;">Láminas del carrusel</h3>${slides}` : ''}
${p.flow_prompt ? `<details style="margin-top:16px;"><summary style="font-size:11px;cursor:pointer;">Prompt visual</summary>
<pre style="font-size:10px;color:#526177;white-space:pre-wrap;background:#f2f5fa;padding:12px;border-radius:6px;">${_esc(p.flow_prompt)}</pre></details>` : ''}
${p.sources && p.sources.length ? `<div style="margin-top:12px;font-size:10px;color:#4b586d;">Fuentes: ${p.sources.map(s=>`<a href="${_esc(s.url||'#')}">${_esc(s.title||s.url)}</a>`).join(', ')}</div>` : ''}
</body></html>`);
    },

    async forzarGeneracion() {
      const btn = document.getElementById('bdBtnForzar');
      if (btn) { btn.disabled = true; btn.textContent = 'Generando…'; }
      try {
        const r = await _post('/contenido/api/bandeja/forzar', { force: false });
        if (!r.ok && r.msg) alert(r.msg);
        await this.cargar();
      } catch (e) {
        alert('Error al generar: ' + e);
      } finally {
        if (btn) { btn.disabled = false; btn.innerHTML = '<i class="bi bi-arrow-clockwise"></i> Generar ahora'; }
      }
    },

    toggle(forcedOpen) {
      const wrap = document.getElementById('bandejaWrap');
      const icon = document.getElementById('bdToggleIcon');
      if (!wrap) return;
      if (forcedOpen === false) {
        wrap.classList.add('collapsed');
        this._collapsed = true;
      } else {
        this._collapsed = !this._collapsed;
        wrap.classList.toggle('collapsed', this._collapsed);
      }
      if (icon) {
        icon.className = this._collapsed ? 'bi bi-chevron-down' : 'bi bi-chevron-up';
      }
    },

    async toggleDiag() {
      this._diagVisible = !this._diagVisible;
      const panel = document.getElementById('bdDiagPanel');
      if (!panel) return;
      if (this._diagVisible) {
        const r = await fetch('/contenido/api/bandeja-hoy?diagnostico=1');
        const d = await r.json();
        const pre = document.getElementById('bdDiagText');
        if (pre) pre.textContent = JSON.stringify(d.diagnostico || d, null, 2);
        panel.style.display = '';
      } else {
        panel.style.display = 'none';
      }
    },

    _refreshCard(id, newStatus) {
      const p = this._proposals.find(x => x.id === id);
      if (p) p.status = newStatus;
      const wrap = document.querySelector(`.bd-card[data-proposal-id="${id}"]`);
      if (!wrap) return;
      // Update status and action buttons by re-rendering the card
      this.cargar();  // simplest: full reload
    },
  };

  // Auto-inicializar cuando el DOM esté listo
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => _bandeja.init());
  } else {
    _bandeja.init();
  }

  window._bandeja = _bandeja;
})();
