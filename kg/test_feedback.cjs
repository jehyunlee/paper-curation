/* Exercise the exact rating form and request body without a browser or model. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {payload,panel}=require('./feedback.js');

const message={question:'Agent chemistry의 평가 조건은?',standalone:true,route:'method',
  content:'private answer',citations:[
    {kind:'paper',reviewURL:'http://localhost/papers/12_Science/index.html',excerpt:'private quote'},
    {kind:'paper',reviewURL:'http://localhost/papers/a%2Fb/index.html'},
    {kind:'paper',reviewURL:'http://localhost/papers/12_Science/index.html'}]};

test('opt-in permits just question and unique paper IDs on independent questions',()=>{
  const minimal={rating:'helpful',route:'method'};
  assert.deepEqual(payload(message,'helpful',false),minimal);
  assert.deepEqual(payload({...message,standalone:false},'helpful',true),minimal);
  assert.deepEqual(payload({...message,localOnly:true},'helpful',true),minimal);
  assert.deepEqual(payload(message,'helpful',true),{...minimal,question:message.question,targets:['12_Science']});
});

test('form defaults to rating only, retries a failed save and prevents duplicates',async t=>{
  const entries={};
  function element(tag,cls,text) {
    const node={textContent:text,setAttribute(){},append(){},replaceWith(other){this.replaced=other;}};
    entries[tag]=node;return node;
  }
  const sent=[];
  t.mock.method(globalThis,'fetch',async(url,options)=>{
    assert.equal(url,'/api/chat/feedback');
    sent.push(JSON.parse(options.body));
    return {ok:sent.length>1,json:async()=>({saved:true})};
  });
  const instance={...message};
  const view=panel(instance,element);
  assert.equal(entries.input.checked,false);
  entries.select.value='wrong_evidence';
  await entries.button.onclick();
  assert.equal(entries.button.disabled,false);
  entries.input.checked=true;
  await Promise.all([entries.button.onclick(),entries.button.onclick()]);
  assert.equal(sent.length,2);
  assert.deepEqual(sent[0],{rating:'wrong_evidence',route:'method'});
  assert.equal(sent[1].question,message.question);
  assert.equal(instance.rated,'wrong_evidence');
  assert.match(view.replaced.textContent,/저장됨/);
});
