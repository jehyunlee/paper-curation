/* Exercise the browser's actual refresh handlers offline against two graph generations. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const KGModel=require('./graph-model.js');
const scripts=['app.js','chat_files.js','chat.js'].map(file=>fs.readFileSync(path.join(__dirname,file),'utf8'));

async function tab(topic=false) {
  const elements=new Map(),events={},requests=[];
  const element=()=>({value:'',innerHTML:'',children:[],checked:false,hidden:true,classList:{toggle(){}},reset(){},
    focus(){},after(){},addEventListener(){},append(...items){this.children.push(...items);},replaceChildren(){this.children=[];},
    getAttribute(){},setAttribute(){},removeAttribute(){}});
  const $=selector=>{
    if(selector.includes(':not(:checked)'))return null;
    if(!elements.has(selector))elements.set(selector,element());
    return elements.get(selector);
  };
  const addEventListener=(event,fn)=>{events[event]=fn;};
  const document={addEventListener,querySelector:$,createElement:element,createTextNode:text=>({textContent:text}),
    querySelectorAll:s=>s==='[data-expand]'?(topic?['overview','topic']:['overview']).map(expand=>({dataset:{expand},classList:{toggle(){}}})):[]};
  const paper={id:'n123',label:'Test paper',slug:'test',kind:'paper'};
  const server={version:'old',status:'fresh',plans:[],answers:[],refreshes:[],nodes:[paper],
    topics:topic?[{id:'test-topic',file:'topic.json'},{id:'second',file:'second.json'}]:[]};
  const window={addEventListener,dispatchEvent:event=>events[event.type]?.(event),
    KGAnswers:{verificationNotice(){},mount:element,mainText:m=>m.content,surveySupplement(){}}};
  async function fetch(url,options) {
    requests.push(url);
    const snapshot_id=server.version;
    if (url==='overview.json') await server.beforeView?.();
    if (server.unavailable) throw Error('offline');
    if (url==='/api/kg/refresh') {
      server.refreshes.push(options);
      await server.beforeRefresh?.();
      if (server.failure) return {ok:false,json:async()=>({error:server.failure})};
      server.status='fresh';
      server.version='new';
      return {ok:true,json:async()=>({status:'fresh',snapshot_id:'new'})};
    }
    if (url==='/api/chat/plan') server.plans.push(JSON.parse(options.body));
    if (url==='/api/chat') server.answers.push(JSON.parse(options.body));
    return {ok:true,json:async()=>({
      '/api/chat/config':{available:true,providers:[{id:'local',label:'Mock',available:true}]},
      '/api/chat/files/path':{name:'list.html',id:'opaque',chars:45},
      '/api/chat/plan':{snapshot_id,plan_id:'plan-'+server.version,plan:{title:'Plan',source:'procedure'}},
      '/api/chat':{snapshot_id,status:'completed',answer:'reply-'+server.version,citations:[],continuation_id:'a'.repeat(32)},
      'catalog.json':{snapshot_id,topics:server.topics,views:[{id:'overview',file:'overview.json'}]},
      '/snapshot-status.json':{status:server.status,snapshot_id},
      'overview.json':{metadata:{snapshot_id:server.version,id:'overview'},nodes:server.nodes,edges:[]},
      'topic.json':{metadata:{snapshot_id:server.version,id:'test-topic',topic:'test-topic'},nodes:server.nodes,edges:[]},
      'second.json':{metadata:{snapshot_id:server.version,id:'second',topic:'second'},nodes:server.nodes,edges:[]},
    })[url]};
  }
  const context=vm.createContext({document,window,fetch,AbortController,AbortSignal,clearTimeout,setTimeout,clearInterval,
    matchMedia:()=>({matches:false}),performance,
    FileReader:class {readAsDataURL(){}},
    CustomEvent:class {constructor(type,{detail}){this.type=type;this.detail=detail;}},
    URLSearchParams,location:{hash:topic?'#graph=topic&topic=test-topic':''},history:{replaceState(){}},graphology:{},KGModel,
    KGPreviews:{create:()=>({show(){},status(){}})},setInterval:(fn,ms)=>{if(ms===30000)events.tick=fn;}});
  for(const script of scripts)vm.runInContext(script,context);
  await new Promise(resolve=>setImmediate(resolve));
  const version=()=>window.PaperKG.getContext().snapshot_id;
  assert.equal(version(),'old');
  assert.equal(window.PaperKG.getContext().ready,true);
  requests.length=0;
  server.version='new';
  const send=async question=>{
    if (question) {$('#chatQuestion').value=question;$('#chatQuestion').oninput();}
    await $('#chatForm').onsubmit({preventDefault(){}});
  };
  return {server,document,requests,events,version,$,notice:$('#snapshotNotice'),send,graph:window.PaperKG};
}

test('one local refresh before planning preserves the exact topic, selection, web option and attachment',async()=>{
  const {server,requests,version,$,send,graph}=await tab(true);
  server.version='old';server.status='stale';
  await graph.reveal({...graph.getContext(),node_id:'n123'});
  $('#chatWebSearch').checked=true;
  await send('비교해 줘 @list.html');
  assert.equal($('#chatError').textContent,'');
  assert.equal(version(),'new');
  assert.equal(server.refreshes.length,1);
  const refresh=server.refreshes[0];
  assert.equal(refresh.method,'POST');
  assert.equal(refresh.headers['Content-Type'],'application/json');
  assert.equal(refresh.body,'{}');
  assert.equal(refresh.mode,'same-origin');
  assert.deepEqual(requests.filter(url=>url.startsWith('/')),['/api/chat/files/path','/snapshot-status.json','/api/kg/refresh','/api/chat/plan','/api/chat']);
  assert.equal(server.plans.length,1);
  assert.deepEqual(server.plans[0].scope,{mode:'topic',topic:'test-topic',snapshot_id:'new',selected_id:'n123'});
  assert.deepEqual(server.plans[0].attachments,['opaque']);
  assert.equal(server.plans[0].web_search,true);
  assert.deepEqual(server.answers,[{...server.plans[0],plan_id:'plan-new'}]);
});

test('stopping a refresh, changing selection or starting a new conversation discards late results',async()=>{
  for (const action of ['chatStop','chatNew','selection']) {
    const {server,events,version,$,send,graph}=await tab();
    server.version='old';server.status='stale';
    let finish;
    server.beforeRefresh=()=>new Promise(resolve=>{finish=resolve;});
    const sending=send('확인해 줘');
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal($('#chatPending').hidden,false);
    assert.match($('#chatPending > span:nth-child(2)').textContent,/갱신/);
    await Promise.all([send(),$('#reload').onclick(),events.tick()]);
    assert.equal(server.refreshes.length,1);
    if (action==='selection') await graph.reveal({...graph.getContext(),node_id:'n123'});
    else $('#'+action).onclick();
    assert.equal(server.refreshes[0].signal.aborted,true);
    finish();await sending;
    assert.equal(version(),'old');
    assert.equal(server.plans.length,0);
    assert.equal($('#chatQuestion').value,action==='chatNew'?'':'확인해 줘');
    assert.equal($('#chatPending').hidden,true);
  }
});

test('a new graph keeps the previous transcript on screen without sending its history, continuation or plan',async()=>{
  const {server,$,send}=await tab();
  server.version='old';
  await send('처음 질문 @list.html');
  assert.equal($('#chatError').textContent,'');
  server.version='new';
  await send('앞에서 말한 논문은?');
  assert.match($('#chatError').textContent,/이전 대화/);
  assert.match(JSON.stringify($('#chatMessages').children),/reply-old/);
  assert.equal($('#chatQuestion').value,'앞에서 말한 논문은?');
  assert.equal(server.plans.length,1);
  await send('논문 A는?');
  assert.equal(server.refreshes.length,0);
  assert.equal(server.plans.length,2);
  const planned=server.plans[1];
  assert.deepEqual(planned.history,[]);
  assert.equal(planned.continuation_id,undefined);
  assert.equal(planned.plan_id,undefined);
  assert.deepEqual(planned.attachments,['opaque']);
  assert.equal(planned.scope.snapshot_id,'new');
  assert.equal(server.answers[1].plan_id,'plan-new');
});

test('manual reload rebuilds once and retains the draft without sending it',async()=>{
  const {server,version,$}=await tab();
  server.version='old';server.status='stale';
  $('#chatQuestion').value='작성 중인 질문';
  await $('#reloadData').onclick();
  assert.equal(version(),'new');
  assert.equal(server.refreshes.length,1);
  assert.equal($('#chatQuestion').value,'작성 중인 질문');
  assert.equal(server.plans.length,0);
});

test('retrying a failed topic switch preserves the original conversation, draft and attachment',async()=>{
  for (const picker of ['#topic','#previewTopic']) {
    const {server,version,$,send,graph}=await tab(true);
    server.version='old';
    await send('첫 질문 @list.html');
    $('#chatQuestion').value='기존 초안';
    server.unavailable=true;
    $(picker).value='second';
    $(picker).onchange();
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(graph.getContext().ready,false);
    server.unavailable=false;
    server.version='new';
    await $('#reloadData').onclick();
    assert.equal(version(),'new');
    assert.equal(graph.getContext().ready,true);
    if (picker==='#topic') {
      assert.equal(graph.getContext().topic,'second');
      assert.equal($('#chatQuestion').value,'');
      $('#topic').value='test-topic';
      $('#topic').onchange();
      await new Promise(resolve=>setImmediate(resolve));
    }
    assert.equal(graph.getContext().topic,'test-topic');
    assert.equal($('#chatQuestion').value,'기존 초안');
    assert.match(JSON.stringify($('#chatMessages').children),/reply-old/);
    assert.equal($('#chatAttachments').hidden,false);
    assert.equal(server.plans.length,1);
  }
});

test('ambiguous or unavailable inputs and changing generations keep the old screen and never invoke a plan',async()=>{
  for (const problem of ['unavailable','failed','missing topic','selection','racing view']) {
    const {server,version,$,send,graph}=await tab(problem==='missing topic');
    server.version='old';server.status=problem==='unavailable'?'unavailable':'stale';
    if (problem==='failed') server.failure='색인을 확인하지 못했습니다.';
    if (problem==='missing topic') server.topics=[];
    if (problem==='selection') {
      await graph.reveal({...graph.getContext(),node_id:'n123'});
      server.nodes=[];
    }
    if (problem==='racing view') server.beforeView=()=>{server.version='another';};
    await send('질문 @list.html');
    assert.ok($('#chatError').textContent);
    if (server.failure) assert.equal($('#chatError').textContent,server.failure);
    assert.equal(version(),'old');
    assert.equal(server.plans.length,0);
    assert.equal(server.refreshes.length,problem==='unavailable'?0:1);
    assert.equal($('#chatQuestion').value,'질문');
    assert.equal($('#chatAttachments').hidden,false);
    assert.equal($('#chatSend').disabled,false);
  }
});

test('hidden tabs skip polling, visible tabs stage the new view once and reuse it',async()=>{
  const {document,requests,events,version,notice}=await tab();
  document.hidden=true;
  await events.tick();
  assert.deepEqual(requests,[]);
  document.hidden=false;
  await Promise.all([events.visibilitychange(),events.focus()]);
  assert.equal(version(),'new');
  assert.equal(notice.hidden,true);
  assert.deepEqual(requests,['catalog.json','overview.json','/snapshot-status.json']);
  await events.tick();
  assert.deepEqual(requests.slice(3),['catalog.json']);
});

test('chat activity, search and graph filters keep the old screen with a notice',async()=>{
  const {requests,events,version,$,notice}=await tab();
  $('#chatQuestion').value='draft';
  await events.focus();
  assert.equal(notice.hidden,false);
  assert.equal($('#chatQuestion').value,'draft');
  $('#chatQuestion').value='';
  $('#q').value='query';
  await events.tick();
  assert.equal($('#q').value,'query');
  $('#q').value='';
  $('#graphTrust').checked=true;
  await events.tick();
  assert.equal(version(),'old');
  assert.deepEqual(requests,['catalog.json','catalog.json','catalog.json']);
  await $('#reload').onclick();
  assert.equal(version(),'new');
  assert.equal(notice.hidden,true);
});

test('a draft or attachment in another conversation also blocks automatic switching',async()=>{
  for (const work of ['draft','upload']) {
    const {requests,events,version,$,notice}=await tab();
    if(work==='draft') $('#chatQuestion').value='important question';
    else {
      $('#chatFileInput').files=[{name:'study.pdf',size:400}];
      $('#chatFileInput').onchange();
    }
    events['kg:context']({detail:{mode:'geography',snapshot_id:'old',ready:true}});
    assert.equal($('#chatQuestion').value,'');
    await events.tick();
    assert.equal(version(),'old');
    assert.equal(notice.hidden,false);
    assert.deepEqual(requests,['catalog.json']);
  }
});

test('new activity or a different generation mid-download cannot replace the active graph',async()=>{
  const {server,events,version,notice,$}=await tab();
  server.beforeView=()=>{$('#chatQuestion').value='draft';};
  await events.focus();
  assert.equal(notice.hidden,false);
  $('#chatQuestion').value='';
  server.beforeView=()=>{server.version='newer';};
  await events.tick();
  assert.equal(version(),'old');
  server.unavailable=true;
  await events.tick();
  assert.equal(version(),'old');
  server.unavailable=false;
  await events.tick();
  assert.equal(version(),'newer');
});
