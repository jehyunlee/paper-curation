/* Exercise the browser's actual refresh handlers offline against two graph generations. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const KGModel=require('./graph-model.js');
const scripts=['app.js','chat_files.js','chat.js'].map(file=>fs.readFileSync(path.join(__dirname,file),'utf8'));

async function tab() {
  const elements=new Map(),events={},requests=[];
  const element=()=>({value:'',innerHTML:'',checked:false,hidden:true,classList:{toggle(){}},reset(){},
    addEventListener(){},append(){},replaceChildren(){},getAttribute(){},setAttribute(){},removeAttribute(){}});
  const $=selector=>{
    if(selector.includes(':not(:checked)'))return null;
    if(!elements.has(selector))elements.set(selector,element());
    return elements.get(selector);
  };
  const addEventListener=(event,fn)=>{events[event]=fn;};
  const document={addEventListener,querySelector:$,createElement:element,
    querySelectorAll:s=>s==='[data-expand]'?[{dataset:{expand:'overview'},classList:{toggle(){}}}]:[]};
  const server={version:'old'};
  const window={addEventListener,dispatchEvent:event=>events[event.type]?.(event)};
  async function fetch(url) {
    requests.push(url);
    const snapshot_id=server.version;
    if (url==='overview.json') await server.beforeView?.();
    if (server.unavailable) throw Error('offline');
    return {ok:true,json:()=>({
      '/api/chat/config':{providers:[]},
      'catalog.json':{snapshot_id,topics:[],views:[{id:'overview',file:'overview.json'}]},
      '/snapshot-status.json':{status:'fresh',snapshot_id},
      'overview.json':{metadata:{snapshot_id:server.version},nodes:[],edges:[]},
    })[url]};
  }
  const context=vm.createContext({document,window,fetch,AbortController,AbortSignal,clearTimeout,
    FileReader:class {readAsDataURL(){}},
    CustomEvent:class {constructor(type,{detail}){this.type=type;this.detail=detail;}},
    URLSearchParams,location:{hash:''},history:{replaceState(){}},graphology:{},KGModel,
    KGPreviews:{create:()=>({show(){},status(){}})},setInterval:fn=>{events.tick=fn;}});
  for(const script of scripts)vm.runInContext(script,context);
  await new Promise(resolve=>setImmediate(resolve));
  const version=()=>window.PaperKG.getContext().snapshot_id;
  assert.equal(version(),'old');
  assert.equal(window.PaperKG.getContext().ready,true);
  requests.length=0;
  server.version='new';
  return {server,document,requests,events,version,$,notice:$('#snapshotNotice')};
}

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
