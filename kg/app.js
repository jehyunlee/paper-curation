/* Independent Paper Curation explorer. Only the local server publishes graph updates. */
(() => {
  'use strict';
  const $ = s => document.querySelector(s);
  const $$ = s => [...document.querySelectorAll(s)];
  const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = n => Number(n || 0).toLocaleString('ko-KR');
  const tick = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const kinds = {paper:'논문',author:'저자',institution:'기관',institution_parent:'상위기관',country:'국가',topic:'토픽',category:'분류',subcategory:'세부분류'};
  const colors = {paper:'#2f8d83',author:'#8393b3',institution:'#d79943',institution_parent:'#b47132',country:'#5579b4',topic:'#876bb0',category:'#ce777c',subcategory:'#c8a66a'};
  const relations = {authored:'논문–저자',classified_in:'논문–토픽',category:'논문–분류',subcategory:'논문–세부분류',located_in:'기관–국가',part_of:'상위 구조',affiliated_with:'논문–기관',author_affiliated_with:'저자–기관',related_paper:'관련 논문',has_category:'토픽–분류',has_subcategory:'분류–세부분류'};
  const descriptions = {
    overview:'모든 토픽의 논문과 저자·기관·주제를 함께 탐색합니다.',
    geography:'서지정보에 기록된 논문 소속을 국가·기관·상위기관으로 연결합니다.',
    topic:'선택한 토픽의 논문과 기존 분류·세부분류, 관련 논문을 함께 표시합니다.',
  };
  const initialDetail = $('#detail').innerHTML;
  Object.assign(kinds,{method:'방법',dataset:'데이터셋',limitation:'한계',metric:'평가 지표',model:'모델',benchmark:'벤치마크'});
  Object.assign(colors,{method:'#2685ad',dataset:'#9473b9',limitation:'#c55353',metric:'#337462',model:'#7655a8',benchmark:'#8c6432'});
  Object.assign(relations,{cites:'인용',uses_method:'사용 방법',uses_dataset:'사용 데이터셋',reports_limitation:'보고한 한계',reports_metric:'보고한 지표',uses_model:'사용 모델',evaluated_on:'벤치마크 평가'});
  const relatedLabels={foundation:'기반 연구',extension:'확장 연구',application:'응용 연구',alternative:'대안',counterpoint:'대조 연구'};
  const directionNotes={date_uncertain:'발행 시점이 불분명합니다.',chronology_conflict:'발행 순서와 설명이 일치하지 않습니다.',
    conflicting_directions:'양쪽의 관계 설명이 서로 모순됩니다.',preprint_uncertain:'사전 공개본과 정식 출판본의 선후관계가 불확실합니다.'};
  const state = {catalog:null, mode:'overview', topic:'', view:'3d', idx:null, data:null, graph:null,
    renderer:null, sphere:null, visible:new Set(), edgeIds:new Set(), labelNodes:new Set(), layoutVersion:0,
    kinds:new Set(), relations:new Set(), selected:null, hovered:null, focus:null, depth:1,
    limit:800, request:0, render:0, initialization:0, catalogController:null, cache:new Map(), detailLimit:40, loading:true,
    expanded:false,drawer:false,inspect:false,references:new Map(),hasVisibleRefs:false,
    population:new Map(),activeGroup:'',base:null,filters:{},origin:null};

  const modes=['overview','geography','topic'];
  const previews=new Map($$('[data-expand]').map(b=>[b.dataset.expand,KGPreviews.create(b,colors)]));
  const panelNames=[...modes,'chat','detail'];
  const panelKey='paper-kg.panels.v1';
  const hidden=new Set();
  try {
    const saved=JSON.parse(localStorage.getItem(panelKey));
    if (Array.isArray(saved)) for (const name of saved) if (panelNames.includes(name)) hidden.add(name);
  } catch { /* Private browsing may disable storage. */ }

  function layout() {
    const expanded=state.expanded;
    $('#previews').hidden=expanded || modes.every(m=>hidden.has(m));
    for (const card of $$('[data-card]')) card.hidden=hidden.has(card.dataset.card);
    $('.stage').hidden=!expanded;
    $('.layout').classList.toggle('expanded',expanded);
    $('.right-sidebar').hidden=hidden.has('chat');
    $('#nodePanel').hidden=expanded ? !state.drawer : hidden.has('detail');
    $('#noPanels').hidden=expanded || hidden.size!==panelNames.length;
    for (const box of $$('[data-panel]')) box.checked=box.dataset.panel==='detail' && expanded
      ? state.drawer : !hidden.has(box.dataset.panel);
  }
  function savePanels() {
    try {localStorage.setItem(panelKey,JSON.stringify([...hidden]));} catch {}
    layout();
  }
  function showNodePanel() {
    if (state.expanded) {state.drawer=true;layout();}
    else if (hidden.delete('detail')) savePanels();
    $('#detail').scrollTop=0;
    if (matchMedia('(max-width:850px)').matches) $('#nodePanel').scrollIntoView({block:'nearest'});
  }
  function collapse() {
    if (!state.expanded) return;
    state.expanded=state.drawer=false;
    ++state.render;
    state.sphere?.hide();
    state.renderer?.kill();
    state.renderer=state.graph=null;
    state.hovered=null;
    $('#hoverLabel').hidden=$('#busy').hidden=true;
    layout();
    const button=$('[data-expand="'+state.mode+'"]');
    (button.offsetWidth ? button : $('#panelsOpen')).focus({preventScroll:true});
  }
  async function expand(mode) {
    state.expanded=true;
    state.drawer=false;
    layout();
    $('#collapseGraph').focus({preventScroll:true});
    if (matchMedia('(max-width:850px)').matches) $('.stage').scrollIntoView({block:'start'});
    if (!state.catalog) return;
    if (mode===state.mode && state.idx) await renderGraph();
    else {
      state.mode=mode;
      await loadView(true);
    }
  }
  function setPanel(name, show) {
    if (name==='detail' && state.expanded) {
      state.drawer=show;
      if (!show) {layout();return;}
    }
    if (show) hidden.delete(name); else hidden.add(name);
    if (!show && name===state.mode && state.expanded) collapse();
    savePanels();
    if (show && modes.includes(name)) updatePreview(name);
  }
  for (const b of $$('[data-expand]')) b.onclick=()=>expand(b.dataset.expand);
  for (const b of $$('[data-hide]')) b.onclick=()=>setPanel(b.dataset.hide,false);
  for (const box of $$('[data-panel]')) box.onchange=()=>setPanel(box.dataset.panel,box.checked);
  $('#restorePanels').onclick=()=>{
    hidden.clear();collapse();savePanels();updatePreviews();$('#panelOptions').hidePopover();
  };
  $('#collapseGraph').onclick=collapse;
  document.addEventListener('keydown',event=>{
    if (event.key!=='Escape' || !state.expanded || $('dialog[open], :popover-open')) return;
    if (state.drawer) {state.drawer=false;layout();$('#collapseGraph').focus();}
    else collapse();
  });
  for(const [button,popover] of [['#filtersOpen','#filters'],['#panelsOpen','#panelOptions']]) {
    $(popover).addEventListener('beforetoggle',e=>{
      if(e.newState!=='open') return;
      const rect=$(button).getBoundingClientRect();
      $(popover).style.setProperty('--anchor-top',Math.max(8,rect.bottom+8)+'px');
      $(popover).style.setProperty('--anchor-right',Math.max(8,innerWidth-rect.right)+'px');
    });
  }
  $('#filters').addEventListener('toggle',e=>{if(e.newState==='open') $('#q').focus();});
  layout();

  // Share each in-flight fetch and index between a preview and its full view.
  function indexFor(entry) {
    const file=entry.file;
    if (!state.cache.has(file)) {
      const version=state.catalog.snapshot_id;
      const task=fetchJSON(file,state.catalogController.signal).then(view=>{
        if (view.metadata?.snapshot_id !== version || version !== state.catalog?.snapshot_id)
          throw new Error('그래프 자료가 변경됐습니다. 새로고침해 주세요.');
        return KGModel.index(view);
      });
      state.cache.set(file,task);
      task.catch(()=>{if(state.cache.get(file)===task) state.cache.delete(file);});
      const keep=new Set(modes.map(m=>descriptor(m)?.file));
      for(const key of state.cache.keys()) if(!keep.has(key)) state.cache.delete(key);
    }
    return state.cache.get(file);
  }
  async function updatePreview(mode) {
    const preview=previews.get(mode), entry=descriptor(mode);
    if (hidden.has(mode) || !entry) return;
    if(!state.cache.has(entry.file)) preview.status('자료 불러오는 중');
    try {
      const idx=await indexFor(entry);
      if (entry===descriptor(mode)) preview.show(idx,entry,state.references,state.population,state.activeGroup);
    } catch(e) {
      if (entry===descriptor(mode) && e.name!=='AbortError') preview.status('불러오기 실패 · 눌러서 다시 시도');
    }
  }
  function updatePreviews() {for (const m of modes) updatePreview(m);}

  function displayReferences(sources,corpus=[],activeGroup='') {
    const next=new Map();
    for (const s of sources) {
      if (/^n(?:\d+|[a-f0-9]{20})$/.test(s.node_id) && /^G\d+$/.test(s.id) && !next.has(s.node_id)) next.set(s.node_id,s.id);
    }
    if (state.activeGroup===activeGroup && state.population.size===corpus.length &&
        corpus.every(p=>state.population.get(p.node_id)===p.group) &&
        next.size===state.references.size && [...next].every(([id,label])=>state.references.get(id)===label)) return;
    state.population=new Map(corpus.map(p=>[p.node_id,p.group]));
    state.activeGroup=activeGroup;
    state.references=next;
    updatePreviews();
    if (!state.selected) nodeList();
    if (state.expanded && state.idx) renderGraph();
  }

  function nodeList() {
    $('#detail').innerHTML=initialDetail;
    if (!state.idx) return;
    const idx=state.idx;
    const enabled=id=>state.kinds.has(idx.nodes.get(id)?.kind);
    const refs=[...state.references.keys()].filter(enabled);
    const ids=refs.length ? refs : [...idx.nodes.keys()].filter(enabled).sort((a,b)=>idx.adjacency.get(b).length-idx.adjacency.get(a).length).slice(0,7);
    $('#nodeListTitle').textContent=refs.length ? '답변 근거 · '+num(refs.length)+'개' :
      (state.references.size ? '이 그래프에 해당 근거 없음 · ' : chatContext().label+' · ')+'연결이 많은 노드';
    $('#nodeList').innerHTML=ids.map(id=>{
      const n=idx.nodes.get(id);
      const label=state.references.get(id);
      return '<button data-node="'+esc(id)+'"><span class="swatch" style="background:'+colors[n.kind]+'"></span><span>'+
        (label?'<strong>'+esc(label)+'</strong> ':'')+esc(n.label)+'</span><small>'+num(idx.adjacency.get(id).length)+'</small></button>';
    }).join('');
    for (const b of $$('#nodeList button')) b.onclick=()=>select(b.dataset.node,true);
  }


  function chatContext() {
    return {mode:state.mode, topic:state.mode === 'topic' ? state.topic : null, snapshot_id:state.catalog?.snapshot_id,
      selected_id:state.selected, selected_label:state.idx?.nodes.get(state.selected)?.label || '',
      label:state.mode === 'topic' ? `${state.topic} · 토픽` : state.mode === 'geography' ? '국가·기관' : '전체 관계',
      inspect:state.inspect, ready:!state.loading && Boolean(state.idx)};
  }
  function notifyContext(refreshFrom) {
    const detail=chatContext();
    if (refreshFrom) detail.refreshFrom=refreshFrom;
    window.dispatchEvent(new CustomEvent('kg:context', {detail}));
  }
  // Expose context and explicit navigation, never the mutable graph state.
  function relatedPapers(query) {
    if (state.loading || !state.idx || !query?.snapshot_id || query.snapshot_id !== state.catalog?.snapshot_id) return [];
    return KGModel.relatedPapers(state.idx, query, state);
  }
  window.PaperKG = Object.freeze({getContext:chatContext, ensureFresh, displayReferences, showNodePanel, relatedPapers, async reveal({mode, topic, node_id, snapshot_id}) {
    if (!state.catalog || snapshot_id !== state.catalog.snapshot_id || !['overview','geography','topic'].includes(mode)) return false;
    if (mode === 'topic' && !state.catalog.topics.some(t => t.id === topic)) return false;
    if (state.mode !== mode || (mode === 'topic' && state.topic !== topic)) {
      state.mode = mode;
      if (mode === 'topic') state.topic = topic;
      await loadView(true);
    }
    if (snapshot_id !== state.catalog?.snapshot_id || state.mode !== mode || (mode === 'topic' && state.topic !== topic)) return false;
    if (!state.idx?.nodes.has(node_id)) return false;
    showNodePanel();
    await select(node_id, true);
    return true;
  }});

  function busy(message, error = false, hint = '') {
    $('#loadError').hidden=!error || state.expanded;
    $('#loadError span').textContent=error ? message+' '+hint : '';
    $('#busy').hidden = false;
    $('#busy').classList.toggle('error', error);
    $('#busyText').textContent = message;
    $('#busyHint').textContent = hint || (error ? '다시 시도하거나 바탕화면의 KG 실행 파일을 열어주세요.' : '저장된 그래프 자료를 불러옵니다.');
    $('#retry').hidden = !error;
  }
  async function fetchJSON(file, signal) {
    const r = await fetch(file, {signal, cache:'no-cache'});
    if (!r.ok) throw new Error(`${file}: HTTP ${r.status}`);
    return r.json();
  }
  function updateHash() {
    const params = new URLSearchParams({graph:state.mode, view:state.view});
    if (state.mode === 'topic') params.set('topic', state.topic);
    history.replaceState(null, '', `#${params}`);
  }
  function descriptor(mode=state.mode) {
    return mode==='topic' ? state.catalog?.topics.find(t=>t.id===state.topic) : state.catalog?.views.find(v=>v.id===mode);
  }
  function updateModes() {
    $$('.mode').forEach(b => { const on = b.dataset.mode === state.mode; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
    $('#topicField').hidden = state.mode !== 'topic';
    $('#topic').value = $('#previewTopic').value = state.topic;
    for(const b of $$('[data-expand]')) b.classList.toggle('current',b.dataset.expand===state.mode);
    $('#modeDescription').textContent = descriptions[state.mode];
    $('#viewTitle').textContent = state.mode === 'topic' ? `${state.topic} · 토픽` : (state.mode === 'geography' ? '국가·기관' : '전체 관계');
    updateHash();
  }
  function clearSelection() {
    state.selected = null;
    state.hovered = null;
    nodeList();
    notifyContext();
    refresh();
  }
  async function loadView(inspect=false, replacement=null) {
    if (!state.catalog) return;
    state.inspect=inspect;
    const request = ++state.request;
    ++state.render;
    if (!replacement) state.drawer=false;
    layout();
    state.loading = true;
    state.idx = null;
    state.base = state.origin = null;
    if (!replacement) {
      state.filters = {};
      $('#graphFilter').reset();
      $('#graphFilterStatus').textContent = '';
      $('#q').value = '';
      state.focus = state.selected = null;
      state.depth = 1;
    }
    $('#graphAnalysis').open = false;
    state.sphere?.hide();
    state.renderer?.kill();
    state.renderer = null;
    state.graph = null;
    state.visible = new Set();
    state.edgeIds = new Set();
    $('#q').disabled = true;
    $('#searchResults').hidden = true;
    $('#focusBar').hidden = true;
    $('#hoverLabel').hidden = true;
    state.hovered = null;
    $('#detail').innerHTML = initialDetail;
    updateModes();
    if (!replacement) notifyContext();
    busy(`${$('#viewTitle').textContent} 그래프를 불러오는 중…`);
    try {
      const entry = descriptor();
      if (!entry) throw new Error('선택한 그래프의 데이터가 없습니다.');
      const idx=replacement?.idx || await indexFor(entry);
      if (request !== state.request) return;
      state.base=idx;
      state.idx=replacement?.filtered || idx;
      yearControls(idx);
      state.data=idx.data;
      const data=state.data;
      state.kinds = new Set(data.nodes.map(n => n.kind));
      state.relations = new Set(data.edges.map(e => e.relation));
      if (replacement) {
        // Keep the user's exclusions, allowing newly added kinds and relations.
        for (const box of $$('[data-kind]:not(:checked)')) state.kinds.delete(box.dataset.kind);
        for (const box of $$('[data-relation]:not(:checked)')) state.relations.delete(box.dataset.relation);
        if (!state.idx.nodes.has(state.focus)) state.focus=null;
        if (Object.keys(state.filters).length) filterStatus();
        search();
      }
      if (state.selected) showDetail(); else nodeList();
      updatePreview(state.mode);
      $('#viewStats').textContent = `논문 ${num(entry.paper_count)}편 · 노드 ${num(data.nodes.length)} · 연결 ${num(data.edges.length)}`;
      buildFilters();
      state.loading = false;
      $('#q').disabled = false;
      notifyContext(replacement?.from);
      await renderGraph();
    } catch (e) {
      if (e.name === 'AbortError' || request !== state.request) return;
      state.loading = false;
      notifyContext();
      busy('그래프를 불러오지 못했습니다', true, e.message);
    }
  }
  function buildFilters() {
    const counts = {};
    const edges = {};
    for (const n of state.idx.data.nodes) counts[n.kind] = (counts[n.kind] || 0) + 1;
    for (const e of state.idx.data.edges) edges[e.relation] = (edges[e.relation] || 0) + 1;
    $('#kindTotal').textContent = `${Object.keys(counts).length}종`;
    $('#kinds').innerHTML = Object.entries(counts).sort((a,b) => Object.keys(kinds).indexOf(a[0]) - Object.keys(kinds).indexOf(b[0])).map(([kind,n]) => `<label><input type="checkbox" data-kind="${esc(kind)}" ${state.kinds.has(kind)?'checked':''}><span class="swatch" style="background:${colors[kind] || '#789'}"></span>${esc(kinds[kind] || kind)}<span class="count">${num(n)}</span></label>`).join('');
    $('#relations').innerHTML = Object.entries(edges).map(([rel,n]) => `<label><input type="checkbox" data-relation="${esc(rel)}" ${state.relations.has(rel)?'checked':''}>${esc(relations[rel] || rel)}<span class="count">${num(n)}</span></label>`).join('');
    $$('[data-kind]').forEach(input => input.onchange = () => {
      input.checked ? state.kinds.add(input.dataset.kind) : state.kinds.delete(input.dataset.kind);
      if (state.selected && !state.kinds.has(state.idx.nodes.get(state.selected)?.kind)) {state.focus = null; clearSelection();}
      changedFilters();
    });
    $$('[data-relation]').forEach(input => input.onchange = () => {
      input.checked ? state.relations.add(input.dataset.relation) : state.relations.delete(input.dataset.relation);
      changedFilters();
    });
  }
  function hash(text) {
    let h = 2166136261;
    for (const c of text) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
    return (h >>> 0) / 4294967296;
  }
  async function renderGraph() {
    if (!state.idx || state.loading) return;
    if (!state.expanded) {$('#busy').hidden=true;return;}
    const render = ++state.render;
    busy('연결을 배치하는 중…');
    await tick();
    if (render !== state.render) return;
    try {
      const projection = KGModel.project(state.idx, state);
      state.sphere?.hide();
      state.renderer?.kill();
      state.renderer = null;
      const graph = new graphology.MultiDirectedGraph();
      const n = projection.nodes.length;
      projection.nodes.forEach((node, i) => {
        const angle = hash(node.id) * Math.PI * 2;
        const radius = 15 + 85 * Math.sqrt((i + 1) / Math.max(1, n));
        const degree = state.idx.adjacency.get(node.id).length;
        const base = node.kind === 'paper' ? 2.4 : node.kind === 'author' ? 2.8 : 4.5;
        graph.addNode(node.id, {label:node.label,kind:node.kind,color:colors[node.kind] || '#789',
          size:Math.min(node.kind === 'paper' ? 5 : 13, base + Math.log2(1 + degree) * .7),
          x:Math.cos(angle)*radius,y:Math.sin(angle)*radius});
      });
      projection.edges.forEach((edge,i) => graph.addDirectedEdgeWithKey(String(i), edge.source, edge.target, {
        relation:edge.relation,label:relations[edge.relation] || edge.relation,
        color:edge.relation === 'related_paper' ? '#b6c8c4' : '#c6d1d6', size:.5,
        weight:edge.relation === 'related_paper' ? .5 : 1,
      }));
      if (graph.order > 1 && graph.size) {
        const fa2 = graphologyLibrary.layoutForceAtlas2;
        fa2.assign(graph, {iterations:65,settings:{...fa2.inferSettings(graph),barnesHutOptimize:true,gravity:1,scalingRatio:10,slowDown:3}});
        graphologyLibrary.layoutNoverlap.assign(graph,{maxIterations:25,settings:{ratio:1.1,margin:2}});
      }
      state.graph = graph;
      state.visible = new Set(graph.nodes());
      state.edgeIds = new Set(graph.edges());
      state.labelNodes = new Set(projection.nodes.filter(n=>n.kind==='paper').slice(0,12).map(n=>n.id));
      state.layoutVersion++;
      const count=[...state.references.keys()].filter(id=>state.visible.has(id)).length;
      state.hasVisibleRefs=count>0;
      $('#stageRefs').hidden=!state.references.size;
      $('#stageRefs').textContent='답변 근거 '+num(count)+' / '+num(state.references.size);
      $('#stageRefs').title='현재 그래프에 표시된 근거 / 답변의 전체 근거 · 근거 목록 보기';
      setView(state.view);
      $('#empty').hidden = graph.order > 0;
      $('#displayStats').textContent = `표시 ${num(graph.order)} / ${num(projection.available)} 노드 · ${num(graph.size)} 연결${projection.availableEdges > graph.size ? ` (총 ${num(projection.availableEdges)} 중)` : ''}`;
      $('#focusBar').hidden = !state.focus;
      if (state.focus) $('#focusLabel').textContent = state.idx.nodes.get(state.focus)?.label || '';
      $$('[data-depth]').forEach(b => b.classList.toggle('on', Number(b.dataset.depth) === state.depth));
      $('#busy').hidden = true;
      if (state.selected && state.view==='3d') state.sphere.center(state.selected);
    } catch (e) {
      busy('그래프 표시 중 문제가 발생했습니다', true, e.message);
    }
  }
  function nodeReducer(id, data) {
    if (state.references.has(id)) return {...data,reference:state.references.get(id),size:Math.max(7,data.size),zIndex:3,
      highlighted:id===state.selected || id===state.hovered, label:id===state.hovered ? data.label : ''};
    const active = state.hovered || state.selected;
    if (state.population.has(id) && id!==active) {
      const lit=state.population.get(id)===state.activeGroup;
      return {...data,color:lit?'#007466':'#7acbc1',size:lit?6:4,zIndex:lit?2:1,label:''};
    }
    if (!active || !state.graph?.hasNode(active)) {
      if (state.hasVisibleRefs) return {...data,size:data.size*.8,label:data.size>=11 && data.label.length<=24 ? data.label:'',color:'#b8cbcf'};
      return data;
    }
    if (id === active) return {...data,highlighted:true,forceLabel:true,zIndex:2};
    if (state.graph.areNeighbors(active, id)) return {...data,zIndex:1,forceLabel:data.size >= 6 || state.labelNodes.has(id)};
    return {...data,color:'#dfe6e7',label:'',zIndex:0};
  }
  function edgeReducer(id, data) {
    if (state.hasVisibleRefs && state.graph.extremities(id).every(n=>state.references.has(n)))
      return {...data,color:'#d59719',size:1.7,label:'',zIndex:2};
    const active = state.hovered || state.selected;
    if (!active || !state.graph?.hasNode(active)) return {...data,label:'',color:state.hasVisibleRefs?'#e2e9eb':data.color};
    if (!state.graph.hasExtremity(id, active)) return {...data,hidden:true};
    return {...data,label:'',color:'#6f9490',size:1,zIndex:1};
  }
  function hover(id) {
    if (!state.idx || state.loading) return;
    state.hovered = id;
    $('#hoverLabel').hidden = !id;
    if (id) $('#hoverLabel').textContent = state.idx.nodes.get(id)?.label || '';
    refresh();
  }
  function drawReferences() {
    const canvas=$('#glow');
    if (canvas.hidden || !state.renderer) return;
    const dpr=window.devicePixelRatio || 1;
    const w=canvas.clientWidth, h=canvas.clientHeight;
    if (canvas.width!==Math.round(w*dpr) || canvas.height!==Math.round(h*dpr)) {
      canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);
    }
    const ctx=canvas.getContext('2d');
    ctx.setTransform(dpr,0,0,dpr,0,0);
    ctx.clearRect(0,0,w,h);
    for (const [id,ref] of state.references) {
      if (!state.visible.has(id)) continue;
      const node=state.graph.getNodeAttributes(id);
      const {x,y}=state.renderer.graphToViewport(node);
      KGPreviews.marker(ctx,x,y,node.size,ref,node.color);
    }
  }
  function createRenderer() {
    if (state.view === '3d') return; // 3D canvas also works on devices without WebGL.
    state.renderer = new Sigma(state.graph, $('#graph'), {
      nodeReducer,edgeReducer,zIndex:true,renderEdgeLabels:false,enableEdgeEvents:true,labelRenderedSizeThreshold:8,
      labelSize:11,labelWeight:'500',labelFont:'Apple SD Gothic Neo, system-ui, sans-serif',
      minCameraRatio:.03,maxCameraRatio:5,defaultEdgeType:'line',allowInvalidContainer:true,
    });
    state.renderer.on('afterRender',drawReferences);
    state.renderer.on('enterNode', ({node}) => hover(node));
    state.renderer.on('leaveNode', () => hover(null));
    state.renderer.on('clickNode', ({node}) => select(node));
    state.renderer.on('clickEdge', ({edge}) => inspectEdge(edge));
    state.renderer.on('doubleClickNode', e => {e.preventSigmaDefault();focus(e.node);});
    state.renderer.on('clickStage', clearSelection);
  }
  function createSphere() {
    return window.createSphereView($('#sphere'), {
      graph:() => state.graph,visible:() => state.visible,base:() => state.visible,
      edges:() => state.edgeIds,layoutVersion:() => state.layoutVersion,
      node:id => nodeReducer(id,state.graph.getNodeAttributes(id)),
      edge:id => edgeReducer(id,state.graph.getEdgeAttributes(id)),
      hover,click:id => id ? select(id) : clearSelection(),clickEdge:inspectEdge,dblclick:focus,
      spinChanged:playing => {
        $('#play').setAttribute('aria-pressed',String(playing));
        $('#playIcon').textContent = playing ? 'Ⅱ' : '▶';
        $('#playText').textContent = playing ? '일시정지' : '자동 회전';
      },
    });
  }
  function refresh() {
    if (!state.graph) return;
    if (state.view === '3d') state.sphere?.refresh();
    else state.renderer?.refresh();
  }
  function setView(view) {
    state.view = view;
    $$('[data-view]').forEach(b => {const on=b.dataset.view===view;b.classList.toggle('on',on);b.setAttribute('aria-pressed',String(on));});
    $('#graph').style.visibility = view === '3d' ? 'hidden' : 'visible';
    $('#playback').hidden = view !== '3d';
    $('#glow').hidden = view !== '2d' || !state.references.size;
    $('#viewHint').textContent = view === '3d' ? '드래그: 회전 · Shift+드래그: 이동 · 휠: 확대 · 두 번 클릭: 이웃 보기' : '드래그: 이동 · 휠: 확대 · 두 번 클릭: 이웃 보기';
    if (state.graph && state.expanded) {
      if (view === '3d') {state.sphere ||= createSphere();state.sphere.show();}
      else {
        state.sphere?.hide();
        try {if (!state.renderer) createRenderer();state.renderer.refresh();}
        catch (e) {busy('2D 화면을 열지 못했습니다',true,`${e.message} · 3D 구 보기로 다시 선택할 수 있습니다.`);}
      }
    }
    updateHash();
  }
  function fit() {
    if (state.loading) return;
    if (state.view === '3d') state.sphere?.reset();
    else state.renderer?.getCamera().animatedReset({duration:350});
  }
  function zoom(factor) {
    if (state.loading) return;
    if (state.view === '3d') state.sphere?.zoomBy(factor);
    else if (state.renderer) {const c=state.renderer.getCamera();c.animate({ratio:c.ratio/factor},{duration:250});}
  }
  async function select(id, fromSearch = false) {
    if (!state.idx?.nodes.has(id)) return;
    state.selected = id;
    state.hovered = null;
    state.detailLimit = 40;
    $('#hoverLabel').hidden = true;
    const kind = state.idx.nodes.get(id).kind;
    if (!state.kinds.has(kind)) {state.kinds.add(kind);buildFilters();}
    if (fromSearch || !state.graph?.hasNode(id)) {state.focus=id;state.depth=1;await renderGraph();}
    else refresh();
    if (state.selected!==id) return;
    if (state.view === '3d') state.sphere?.center(id);
    showDetail();
    if (state.expanded) showNodePanel();
    notifyContext();
  }
  async function focus(id) {
    if (!state.idx?.nodes.has(id)) return;
    state.focus = id;state.selected = id;state.depth=1;state.detailLimit=40;
    state.expanded=true;state.drawer=false;layout();
    await renderGraph();showDetail();notifyContext();
  }
  function showDetail() {
    const id = state.selected;
    const n = state.idx?.nodes.get(id);
    if (!n) return;
    $('#detail').scrollTop=0;
    const links = state.idx.adjacency.get(id);
    const adjacent = new Map();
    for (const e of links) {
      const target = KGModel.other(e,id);
      if (!state.relations.has(e.relation) || !state.kinds.has(state.idx.nodes.get(target).kind)) continue;
      if (!adjacent.has(target)) adjacent.set(target,{node:state.idx.nodes.get(target),relations:new Set(),provenance:new Set()});
      const item=adjacent.get(target);item.relations.add(e.relation);
      for (const p of [e.provenance].flat().filter(Boolean)) item.provenance.add(typeof p === 'string' ? p : JSON.stringify(p));
    }
    const sorted = [...adjacent.values()].sort((a,b) => Number(b.node.kind==='paper') - Number(a.node.kind==='paper') || a.node.label.localeCompare(b.node.label));
    const paperCount = sorted.filter(x=>x.node.kind==='paper').length;
    const topics = (n.topics || (n.topic ? [n.topic] : [])).filter(t=>state.catalog.topics.some(x=>x.id===t));
    const paperLink = n.slug ? `/papers/${encodeURIComponent(n.slug)}/index.html` : '';
    const doi = String(n.doi || '').replace(/^https?:\/\/(?:dx\.)?doi\.org\//i,'');
    $('#detail').innerHTML = `<button class="close" id="detailClose" aria-label="선택 해제">×</button><div class="kind-badge"><span class="swatch" style="background:${colors[n.kind] || '#789'}"></span>${esc(kinds[n.kind] || n.kind)}</div><h2>${esc(n.label)}</h2>${n.date ? `<div class="meta">${esc(n.date)}</div>` : ''}${n.authors?.length ? `<p class="meta">${esc(n.authors.join(' · '))}</p>` : ''}<div class="detail-stat"><div><strong>${num(adjacent.size)}</strong><span>직접 연결된 노드</span></div><div><strong>${num(paperCount)}</strong><span>직접 연결 논문</span></div></div>${n.essence ? `<p class="essence">${esc(n.essence)}</p>` : ''}<div class="actions"><button id="detailFocus">이웃 그래프 보기</button>${paperLink ? `<a href="${esc(paperLink)}" target="_blank" rel="noopener">논문 리뷰 ↗</a>` : ''}${doi ? `<a href="${esc('https://doi.org/'+encodeURI(doi))}" target="_blank" rel="noopener noreferrer">DOI ↗</a>` : ''}</div>${topics.length ? `<div class="chips">${topics.map(t=>`<button data-topic-link="${esc(t)}">${esc(t)} ↗</button>`).join('')}</div>` : ''}<h3>이 그래프의 연결 · ${num(adjacent.size)}</h3><p class="hint">화면 표시 상한과 관계없이 모든 직접 연결을 조회합니다.</p><ul class="links">${sorted.slice(0,state.detailLimit).map(item=>`<li><button data-neighbor="${esc(item.node.id)}"><span>${esc(item.node.label)}</span><small>${esc(kinds[item.node.kind] || item.node.kind)} · ${esc([...item.relations].map(r=>relations[r] || r).join(', '))}</small>${item.provenance.size ? `<small>출처: ${esc([...item.provenance].join(', '))}</small>` : ''}</button></li>`).join('')}</ul>${sorted.length>state.detailLimit ? `<button class="more" id="moreLinks">다음 연결 40개 더 보기 (${num(sorted.length-state.detailLimit)}개 남음)</button>` : ''}`;
    $('#detailClose').onclick = clearSelection;
    $('#detailFocus').onclick = () => focus(id);
    addPaths(id);
    $$('[data-neighbor]').forEach(b=>{
      const other = b.dataset.neighbor;
      b.onclick=()=>select(other,true);
      const evidence=document.createElement('button');
      evidence.textContent='근거 보기';
      evidence.className='kg-evidence-button';
      evidence.onclick=()=>showEvidence(id,other);
      b.after(evidence);
    });
    $$('[data-topic-link]').forEach(b=>b.onclick=()=>{state.mode='topic';state.topic=b.dataset.topicLink;loadView(true);});
    if ($('#moreLinks')) $('#moreLinks').onclick=()=>{state.detailLimit+=40;showDetail();};
  }
  let searchTimer;
  function search() {
    if (!state.idx) return;
    const query = $('#q').value.trim();
    $('#searchResults').hidden = !query;
    if (!query) return;
    const found = KGModel.search(state.idx,query).filter(n=>state.kinds.has(n.kind));
    $('#searchResults').innerHTML = `<p class="hint">${num(found.length)}개 검색됨${found.length>40?' · 상위 40개 표시':''}</p>` + found.slice(0,40).map(n=>`<button data-result="${esc(n.id)}">${esc(n.label)}<small>${esc(kinds[n.kind] || n.kind)}</small></button>`).join('');
    $$('[data-result]').forEach(b=>b.onclick=()=>{
      $('#filters').hidePopover();
      showNodePanel();
      select(b.dataset.result,true);
    });
  }
  function changedFilters() {
    if (!state.idx) return;
    if (state.origin && !state.kinds.has(state.idx.nodes.get(state.origin)?.kind)) state.origin=null;
    if (!state.kinds.has(state.idx.nodes.get(state.focus)?.kind)) state.focus=null;
    if (state.selected && state.idx.nodes.has(state.selected)) showDetail();
    else clearSelection();
    search();
    renderGraph();
    if ($('#graphAnalysis').open) summarizeGraph();
  }
  function yearControls(idx) {
    const years=idx.data.nodes.filter(n=>n.kind==='paper').map(KGModel.year).filter(Boolean);
    const min=years.reduce((a,b)=>Math.min(a,b),Infinity);
    const max=years.reduce((a,b)=>Math.max(a,b),-Infinity);
    $('#yearSliders').hidden=min>=max;
    if (min>=max) return;
    for (const [suffix,initial] of [['From',min],['To',max]]) {
      const slider=$('#range'+suffix), field=$('#graph'+suffix);
      slider.min=min;
      slider.max=max;
      slider.defaultValue=slider.value=initial;
      slider.oninput=()=>{field.value=slider.value;};
      field.oninput=()=>{slider.value=field.value || initial;};
    }
  }
  $('#graphFilter').onsubmit = event => {
    event.preventDefault();
    if (!state.base || !state.idx) return;
    const from=Number($('#graphFrom').value)||null, to=Number($('#graphTo').value)||null;
    if (from && to && from>to) {
      $('#graphFilterStatus').textContent='시작 연도가 더 늦습니다.';
      return;
    }
    state.filters={from,to,trusted:$('#graphTrust').checked};
    state.idx=KGModel.restrict(state.base,state.filters);
    filterStatus();
    buildFilters();
    changedFilters();
  };
  function filterStatus() {
    const count=state.idx.data.nodes.filter(n=>n.kind==='paper').length;
    $('#graphFilterStatus').textContent=num(count)+'편 · '+num(state.idx.data.edges.length)+'개 연결';
  }
  function summarizeGraph(download=false) {
    if (!state.idx) return;
    // Re-project here: a collapsed graph need not have an active renderer.
    const {nodes,edges,available,availableEdges}=KGModel.project(state.idx,state);
    const result=KGModel.analyze({nodes,edges},state.filters);
    const name=id=>state.idx.nodes.get(id)?.label || id;
    const summary=$('#graphSummary');
    summary.replaceChildren();
    function line(value) {
      const p=document.createElement('p');
      p.textContent=value;
      summary.append(p);
    }
    line('표시 범위 '+num(nodes.length)+' / '+num(available)+'개 노드 · '+num(edges.length)+' / '+num(availableEdges)+'개 연결 · 고유 논문 '+num(result.works)+'편');
    line('기간을 전·후반으로 나눕니다. 연도 미상은 비교에서 제외하며 여러 판본은 가장 이른 발행 연도로 셉니다.');
    for (const p of result.comparison) line(p.start+'–'+p.end+'년 · '+num(p.works)+'편 · '+num(p.institutions)+'개 기관');
    if (!result.comparison.length) line('두 연도 이상의 논문이나 비교 기간을 선택하세요.');
    line('공동연구 상위 5쌍 · 한 논문에서 확인한 소속 기준');
    for (const row of result.collaborations.slice(0,5)) line(row.pair.map(name).join(' × ')+' · '+num(row.works)+'편');
    if (!result.collaborations.length) line('표시 범위에 확인된 기관 쌍이 없습니다.');
    if (!download) return;
    const data={snapshot_id:state.catalog.snapshot_id,view:state.mode,topic:state.mode==='topic'?state.topic:null,
      filters:{...state.filters,kinds:[...state.kinds],relations:[...state.relations],limit:state.limit,focus:state.focus,depth:state.depth},
      available,availableEdges,nodes,edges:edges.map(e=>KGModel.held(e) ? {source:e.source,target:e.target,relation:e.relation,
        direction_status:e.direction_status||'unknown',direction_held:true} : e),analysis:result};
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
    a.download='paper-kg-'+state.mode+'.json';
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }
  $('#graphAnalysis').ontoggle=()=>{if ($('#graphAnalysis').open) summarizeGraph();};
  $('#graphExport').onclick=()=>summarizeGraph(true);

  function addPaths(id) {
    const actions=$('#detail .actions'), start=state.origin;
    const button=document.createElement('button');
    button.textContent=!start?'경로 시작점 지정':start===id?'시작점 해제':'여기로 시작점 변경';
    button.onclick=()=>{state.origin=start===id?null:id;showDetail();};
    actions.append(button);
    const route=document.createElement('div'), evidence=document.createElement('section');
    route.className='kg-route';
    evidence.className='kg-evidence';
    evidence.setAttribute('aria-live','polite');
    actions.after(route,evidence);
    if (!start) return;
    if (start===id) {route.textContent='검색하거나 이웃을 눌러 도착점을 선택하세요.';return;}
    const path=KGModel.pathBetween(state.idx,start,id,state);
    route.textContent='시작점 '+state.idx.nodes.get(start).label+' · '+(path.length?'최단 경로 '+path.length+'단계 (방향 무관)':'선택한 필터에서 경로 없음');
    for (const {from,to,edge} of path) {
      const step=document.createElement('button');
      step.textContent=(relations[edge.relation]||edge.relation)+' · '+state.idx.nodes.get(to).label+' · 근거';
      step.onclick=()=>showEvidence(from,to);
      route.append(step);
    }
  }
  async function inspectEdge(key) {
    const graph=state.graph;
    if (!graph?.hasEdge(key)) return;
    const [a,b]=graph.extremities(key);
    const from=state.selected===b?b:a;
    await select(from);
    if (state.selected===from && graph===state.graph) showEvidence(a,b);
  }
  async function showEvidence(source,target) {
    const panel=$('#detail .kg-evidence');
    if (!panel) return;
    const version=state.catalog.snapshot_id;
    const box=document.createElement('div');
    box.textContent='관계 근거를 읽는 중…';
    panel.replaceChildren(box);
    panel.scrollIntoView({block:'nearest'});
    const pair=[source,target].map(id=>state.idx.nodes.get(id));
    const query=new URLSearchParams({snapshot_id:version,source,target});
    try {
      const data=await fetchJSON('/api/kg/edges?'+query,state.catalogController.signal);
      if (!box.isConnected || version!==state.catalog?.snapshot_id) return;
      if (data.snapshot_id!==version) throw new Error('snapshot changed');
      box.replaceChildren();
      function append(tag,text) {
        const element=document.createElement(tag);
        element.textContent=text;
        box.append(element);
        return element;
      }
      append('strong',pair.map(n=>n.label).join(' ↔ '));
      for (const n of pair) if (n.kind==='paper' && n.slug && !/[/\\]/.test(n.slug) && !['.','..'].includes(n.slug)) {
        const a=append('a','리뷰 ↗ '+n.label);
        a.href='/papers/'+encodeURIComponent(n.slug)+'/index.html';
        a.target='_blank';a.rel='noopener';
      }
      const visible=state.idx.adjacency.get(source).filter(e=>KGModel.other(e,source)===target);
      const edges=data.edges.filter(e=>state.relations.has(e.relation) &&
        (state.mode!=='topic' || !e.topics?.length || e.topics.includes(state.topic)) && visible.some(v=>
        v.source===e.source && v.target===e.target && v.relation===e.relation &&
        (!state.filters.trusted || (!KGModel.held(e) && e.confirmed!==false))));
      if (!edges.length) append('p','표시 가능한 근거가 없습니다.');
      for (const e of edges) {
        const held=KGModel.held(e);
        const label=relations[e.relation]||e.relation;
        const title=held?label+' · 방향 보류':(relatedLabels[e.relation_label]||e.relation_label||label);
        append('h4',title+(e.confirmed===false?' · 소속 미확정':''));
        if (held) append('p',directionNotes[e.direction_status]||'발행 시점이나 근거가 불확실해 선후·반박 방향을 표시하지 않습니다.');
        else {
          if (e.relation==='cites') append('p',state.idx.nodes.get(e.source).label+' → '+state.idx.nodes.get(e.target).label);
          if (e.relation==='related_paper') append('p','기준 논문 · '+state.idx.nodes.get(e.source).label+' / 상대 논문 · '+state.idx.nodes.get(e.target).label);
          if (e.reason) append('p',e.reason);
          if (e.evidence?.quote) append('blockquote',e.evidence.quote);
          if (e.evidence?.source_quote) append('blockquote','기준 논문 · '+e.evidence.source_quote);
          if (e.evidence?.target_quote) append('blockquote','상대 논문 · '+e.evidence.target_quote);
        }
        const row=e.evidence?.line||e.line;
        const origin=({summary:'리뷰 요약',original_text:'원문 인용',retrieval:'검색',unknown:'근거 유형 미상'})[e.evidence_source] || e.evidence_source;
        const meta=[origin,e.provenance,e.topics,e.model,e.generated_at && '생성 '+e.generated_at,
          e.imported_at && '등록 '+e.imported_at,e.source_topics?.length?'검색 토픽 '+e.source_topics.join(', '):'',
          e.doi,e.evidence?.section,row?row+'행':''].flat().filter(Boolean)
          .map(v=>typeof v==='object'?JSON.stringify(v):v);
        if (meta.length) append('small','출처 · '+meta.join(' · '));
      }
      panel.scrollIntoView({block:'nearest'});
    } catch (error) {
      if (box.isConnected) box.textContent='관계 근거를 확인할 수 없습니다. 자료를 새로고침하세요.';
    }
  }

  function reset() {
    if (!state.idx) return;
    state.idx=state.base;
    state.filters={};
    state.origin=null;
    $('#graphFilter').reset();
    $('#graphFilterStatus').textContent='';
    state.kinds = new Set(state.data.nodes.map(n=>n.kind));
    state.relations = new Set(state.data.edges.map(e=>e.relation));
    state.focus=null;state.depth=1;state.limit=800;
    $('#limit').value='800';$('#limitOut').textContent='800';$('#q').value='';$('#searchResults').hidden=true;
    state.selected=null;
    buildFilters();changedFilters();
  }
  function defaultTopic(catalog) {
    return catalog.topics.find(t=>t.id==='ai4s')?.id || catalog.topics[0]?.id || '';
  }
  let refreshing=false;
  const changedScope='그래프나 선택한 노드가 바뀌었습니다. 대화 기준을 확인한 뒤 다시 시도해 주세요.';
  const changedVersion='갱신 중 다른 그래프가 준비됐습니다. 새로 불러오기를 다시 눌러 주세요.';
  async function ensureFresh({scope,signal,progress,question='',reload=false}) {
    if (refreshing) throw new Error('그래프를 갱신하고 있습니다. 잠시 기다려 주세요.');
    const {catalog:previous,idx:before,request,selected,topic}=state;
    const check=()=>{
      signal.throwIfAborted();
      if (request!==state.request || before!==state.idx || selected!==state.selected ||
          previous!==state.catalog || topic!==state.topic) throw new Error(changedScope);
    };
    const buttons=[$('#reload'),$('#reloadData'),$('#retry')];
    const label=buttons[0].textContent;
    const report=text=>{buttons[0].textContent=text;progress(text);};
    refreshing=true;
    buttons.forEach(b=>b.disabled=true);
    const timeout=ms=>AbortSignal.any([signal,AbortSignal.timeout(ms)]);
    try {
      report('그래프 확인 중…');
      let info=await fetchJSON('/snapshot-status.json',timeout(30000));
      check();
      if (info?.status==='stale') {
        report('최신 논문으로 그래프 갱신 중…');
        const response=await fetch('/api/kg/refresh',{method:'POST',mode:'same-origin',redirect:'error',
          headers:{'Content-Type':'application/json'},body:'{}',signal:timeout(180000)});
        info=await response.json();
        check();
        if (!response.ok) throw new Error(typeof info?.error==='string' ? info.error : '그래프를 갱신하지 못했습니다. 잠시 후 다시 시도해 주세요.');
      }
      if (info?.status!=='fresh' || typeof info.snapshot_id!=='string' || !/^[a-zA-Z0-9_-]{1,100}$/.test(info.snapshot_id))
        throw new Error('논문 자료와 그래프를 확인하지 못했습니다. 자료를 확인하고 새로 불러오기를 눌러 주세요.');
      // A failed view load has no index, but still owns the catalog and its
      // conversations. Only a failed first catalog load needs a cold start.
      if (reload && !previous) return await initialize();
      if (previous?.snapshot_id!==scope.snapshot_id) throw new Error(changedScope);
      if (!before && (!reload || state.loading || scope.selected_id)) throw new Error(changedScope);
      if (info.snapshot_id===scope.snapshot_id && !reload) return;
      const restoreChat=reload && !before && state.inspect;
      if (!restoreChat && (scope.mode!==state.mode || scope.topic!==chatContext().topic || scope.selected_id!==selected))
        throw new Error('현재 그래프와 대화 기준이 다릅니다. 대화 기준으로 돌아가서 다시 시도해 주세요.');
      // Stage the exact view before changing any state. A deleted topic must never
      // silently turn into the default topic or an unscoped question.
      report('같은 대화 기준으로 그래프 불러오는 중…');
      const catalog=await fetchJSON('catalog.json',timeout(30000));
      check();
      if (catalog?.snapshot_id!==info.snapshot_id) throw new Error(changedVersion);
      const isTopic=scope.mode==='topic';
      const entry=(isTopic ? catalog.topics : catalog.views).find(item=>item.id===(isTopic ? scope.topic : scope.mode));
      if (!entry) throw new Error('새 그래프에 같은 토픽이나 보기가 없습니다. 그래프를 다시 선택해 주세요.');
      for (const [,id] of question.matchAll(/(?:^|\s)#([\w+-]+)/g)) {
        const matches=t=>t.id.toLowerCase()===id.toLowerCase();
        if (previous.topics.some(matches) && !catalog.topics.some(matches))
          throw new Error('새 그래프에서 #'+id+' 토픽을 찾지 못했습니다. 질문의 토픽을 확인해 주세요.');
      }
      const view=await fetchJSON(entry.file,timeout(60000));
      check();
      const meta=view?.metadata;
      if (meta?.snapshot_id!==info.snapshot_id || meta.id!==entry.id ||
          (meta.topic ?? null)!==scope.topic) throw new Error(changedVersion);
      const idx=KGModel.index(view);
      const filtered=Object.keys(state.filters).length ? KGModel.restrict(idx,state.filters) : idx;
      if (selected) {
        const old=before.nodes.get(selected), next=filtered.nodes.get(selected);
        if (!old || !next || ['kind','slug','label'].some(k=>next[k]!==old[k]))
          throw new Error('새 그래프에서 선택한 노드를 확인하지 못했습니다. 선택을 해제하거나 다시 선택해 주세요.');
      }
      await initialize({catalog,file:entry.file,idx,filtered,from:scope.snapshot_id,scope});
      signal.throwIfAborted();
      if (!chatContext().ready || state.idx!==filtered || state.selected!==selected) throw new Error(changedScope);
    } catch (error) {
      if (error.name==='TimeoutError') throw new Error('그래프 갱신을 기다리다 시간이 초과됐습니다. 잠시 후 다시 시도해 주세요.');
      if (error.name==='TypeError' || error.name==='SyntaxError' || error.message.includes(': HTTP '))
        throw new Error('그래프 자료를 읽지 못했습니다. KG 서버 연결을 확인하고 다시 시도해 주세요.');
      throw error;
    } finally {
      refreshing=false;
      buttons.forEach(b=>b.disabled=false);
      buttons[0].textContent=label;
    }
  }
  async function initialize(prepared=null) {
    const replacing=Boolean(prepared?.from);
    const initialization = ++state.initialization;
    $('#snapshotNotice').hidden=true;
    ++state.request;
    ++state.render;
    state.cache.clear();
    state.catalogController?.abort();
    state.catalogController = new AbortController();
    state.loading = true;
    state.catalog = null;
    state.idx = null;
    if (!replacing) notifyContext();
    state.sphere?.hide();
    $('#q').disabled = true;
    busy('그래프 목록을 불러오는 중…');
    try {
      if (typeof graphology === 'undefined' || typeof KGModel === 'undefined') throw new Error('그래프 표시 파일을 불러오지 못했습니다. 실행 파일을 다시 열어주세요.');
      const catalog = prepared?.catalog || await fetchJSON('catalog.json', state.catalogController.signal);
      if (initialization !== state.initialization) return;
      if (prepared) state.cache.set(prepared.file,Promise.resolve(prepared.idx));
      state.catalog = catalog;
      const c = state.catalog;
      const warnings = c.warnings || c.metadata?.warnings || [];
      $('#dataNotice').hidden = !warnings.length;
      $('#dataNotice').textContent = warnings.map(w => typeof w === 'string' ? w : (w.message || JSON.stringify(w))).join(' · ');
      if (!replacing) fetchJSON('/snapshot-status.json',state.catalogController.signal).catch(()=>null).then(info=>{
        if (initialization!==state.initialization || (info?.status==='fresh' && info.snapshot_id===c.snapshot_id)) return;
        const notice=$('#dataNotice');
        notice.hidden=false;
        notice.textContent=['갱신 필요 · 현재 그래프가 최신 자료와 일치하는지 확인할 수 없습니다.',notice.textContent].filter(Boolean).join(' ');
      });
      $('#corpusStats').innerHTML=`전체 논문 <strong>${num(c.paper_count)}</strong>편 · <strong>${num(c.topics.length)}</strong>개 토픽`;
      $('#topic').innerHTML=c.topics.map(t=>`<option value="${esc(t.id)}">${esc(t.label || t.id)} · ${num(t.paper_count)}편</option>`).join('');
      if (!replacing) {
        const params = new URLSearchParams(location.hash.slice(1));
        state.mode=['overview','geography','topic'].includes(params.get('graph'))?params.get('graph'):'overview';
        state.view=params.get('view')==='2d'?'2d':'3d';
        state.topic=params.get('topic');
      } else {
        state.mode=prepared.scope.mode;
        if (state.mode==='topic') state.topic=prepared.scope.topic;
      }
      if (!c.topics.some(t=>t.id===state.topic)) state.topic=defaultTopic(c);
      $('#previewTopic').innerHTML=$('#topic').innerHTML;
      $('#topic').disabled=$('#previewTopic').disabled=!c.topics.length;
      for(const b of $$('[data-expand]')) b.disabled=!descriptor(b.dataset.expand);
      if (!c.topics.length && state.mode==='topic') state.mode='overview';
      $('#updated').textContent=`자료 생성 ${new Date(c.generated_at).toLocaleString('ko-KR')}`;
      const active=loadView(state.inspect,replacing ? prepared : null);
      for(const m of modes) if(m!==state.mode) updatePreview(m);
      await active;
    } catch (e) {if(e.name !== 'AbortError' && initialization === state.initialization) busy('그래프 목록을 불러오지 못했습니다',true,e.message);}
  }
  $$('.mode').forEach(b=>b.onclick=()=>{
    if(state.mode!==b.dataset.mode){state.mode=b.dataset.mode;loadView();}
    else {state.inspect=false;notifyContext();}
  });
  $('#topic').onchange=()=>{state.topic=$('#topic').value;loadView();};
  $('#previewTopic').onchange=()=>{
    state.topic=$('#topic').value=$('#previewTopic').value;
    if (state.mode==='topic') loadView(true);
    else updatePreview('topic');
  };
  $('#stageRefs').onclick=()=>{clearSelection();showNodePanel();};
  $$('[data-view]').forEach(b=>b.onclick=()=>{if(!state.loading && state.idx && state.graph){$('#busy').hidden=true;setView(b.dataset.view);}});
  $('#zoomIn').onclick=()=>zoom(1.3);$('#zoomOut').onclick=()=>zoom(1/1.3);$('#fit').onclick=fit;
  $('#play').onclick=()=>{if(!state.loading)state.sphere?.toggleSpin();};
  $('#q').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(search,120);};
  $('#q').onkeydown=e=>{if(e.key==='Enter'){clearTimeout(searchTimer);search();$('#searchResults [data-result]')?.click();}};
  $('#limit').oninput=()=>{$('#limitOut').textContent=num($('#limit').value);};
  $('#limit').onchange=()=>{state.limit=Number($('#limit').value);renderGraph();if ($('#graphAnalysis').open) summarizeGraph();};
  $('#focusOff').onclick=()=>{state.focus=null;renderGraph();};
  $$('[data-depth]').forEach(b=>b.onclick=()=>{state.depth=Number(b.dataset.depth);renderGraph();});
  $('#reset').onclick=reset;$('#emptyReset').onclick=reset;
  $('#reload').onclick=$('#retry').onclick=$('#reloadData').onclick=async()=>{
    if (refreshing) return;
    try {
      if (window.KGChatReload) await window.KGChatReload();
      else await ensureFresh({scope:chatContext(),signal:new AbortController().signal,progress(){},reload:true});
    } catch (error) {
      $('#loadError span').textContent=error.message;
      $('#loadError').hidden=false;
    }
  };
  function idle() {
    return window.KGChatIdle?.() && state.mode==='overview' && state.topic===defaultTopic(state.catalog)
      && !state.expanded && !state.inspect && !state.selected && !state.focus && !state.references.size
      && !Object.keys(state.filters).length && state.limit===800 && !$('#q').value
      && !$('#graphFrom').value && !$('#graphTo').value && !$('#graphTrust').checked
      && !$('[data-kind]:not(:checked), [data-relation]:not(:checked), dialog[open], :popover-open, textarea:focus, input:focus');
  }
  let checkingSnapshot=false;
  async function checkSnapshot() {
    const previous=state.catalog;
    const active=()=>!refreshing && !document.hidden && !state.loading && state.idx && previous===state.catalog;
    if (checkingSnapshot || !previous || !active()) return;
    checkingSnapshot=true;
    const notice=$('#snapshotNotice');
    let changed=false;
    try {
      // The small catalog follows the atomic graph pointer. Polling the full
      // snapshot status would rescan every paper on each focus event.
      const catalog=await fetchJSON('catalog.json',AbortSignal.timeout(10000));
      if (!active() || typeof catalog?.snapshot_id!=='string' ||
          !/^[a-zA-Z0-9_-]{1,100}$/.test(catalog.snapshot_id)) return;
      changed=catalog.snapshot_id!==previous.snapshot_id;
      if (!changed || !idle()) {notice.hidden=!changed;return;}
      // Keep the current graph usable until its replacement is ready. A draft
      // or selection can arrive during the download, so recheck before switching.
      const file=catalog.views.find(v=>v.id==='overview').file;
      const view=await fetchJSON(file,AbortSignal.timeout(30000));
      if (!active()) return;
      if (!idle() || view.metadata?.snapshot_id!==catalog.snapshot_id) {notice.hidden=false;return;}
      await initialize({catalog,file,idx:KGModel.index(view)});
    } catch {
      if (changed && active()) notice.hidden=false;
    } finally {checkingSnapshot=false;}
  }
  window.addEventListener('focus',checkSnapshot);
  window.addEventListener('kg:peer-synced',checkSnapshot);
  document.addEventListener('visibilitychange',checkSnapshot);
  setInterval(checkSnapshot,30000);
  for(const b of $$('[data-expand]')) b.disabled=true;
  initialize();
})();
