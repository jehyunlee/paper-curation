/* Run entirely against intercepted responses. No models, note vaults or KG server. */
const {test,before,after}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');
const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+sLZkAAAAASUVORK5CYII=','base64');
let browser,page;
const unexpected=[],images=[];
before(async()=>{
  browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER||undefined});
  page=await browser.newPage();
  page.on('pageerror',error=>unexpected.push(error.message));
  await page.route('**/*',route=>{
    const url=route.request().url();
    if(url==='http://localhost/')return route.fulfill({contentType:'text/html',body:
      '<!doctype html><meta charset="utf-8"><link id="answerStyles" rel="stylesheet" href="answers.css">'});
    if(url==='http://localhost/answers.css')return route.fulfill({path:path.join(__dirname,'answers.css')});
    if(url==='http://localhost/papers/alpha/figures/test.png'){
      images.push(url);
      return route.fulfill({contentType:'image/png',body:png});
    }
    unexpected.push(url);return route.abort();
  });
  await page.goto('http://localhost/');
  for(const name of ['answers.js','conversation_export.js'])await page.addScriptTag({path:path.join(__dirname,name)});
});
after(async()=>{
  await browser?.close();
  assert.deepEqual(unexpected,[]);
});

test('only finished adjacent turns are snapshotted, including legacy and archived text',async()=>{
  const data=await page.evaluate(async()=>{
    const api=window.KGConversationExport;
    const q=content=>({role:'user',content});
    const a=(content,rest)=>({role:'assistant',content,...rest});
    const old=a('갱신 전 답변',{archived:true,localOnly:true});
    for(const key of ['citations','view','fileContext','extra','web']) {
      Object.defineProperty(old,key,{get(){throw Error('An old message must not read '+key);}});
    }
    const latest=a('새 답변',{status:'completed',view:{title:'제목'},repaint(){}});
    const messages=[a('orphan'),q('failed'),a('failed',{error:'error'}),q('pending'),a('waiting',{pending:true}),
      q('bad'),a('not completed',{status:'insufficient-data'}),q('other'),a('empty',{status:null}),
      {...q('기존 질문 abc.html'),attachments:['abc.html']},old,q('legacy'),a('legacy ok'),q('새 질문'),latest,q('미완료')];
    old.content+=' abc.html';
    const turns=api.collect(messages);
    latest.content='변경';latest.view.title='변경';
    return {turns,html:await api.html(turns),text:api.transcript(turns)};
  });
  assert.deepEqual(data.turns.map(t=>t.question.content),['기존 질문 [첨부 문서]','legacy','새 질문']);
  assert.doesNotMatch(JSON.stringify(data),/abc\.html/);
  assert.equal(data.turns[0].answer.localOnly,true);
  assert.equal(data.turns[0].question.archived,true);
  assert.equal(data.turns[2].answer.view.title,'제목');
  assert.ok(data.html.includes('갱신 전 답변'));
  assert.doesNotMatch(data.html,/미완료|not completed|변경/);
  assert.match(data.text,/새 질문[\s\S]*새 답변/);
});

test('offline reports namespace repeated citations and chapter IDs and embed only local paper figures',async()=>{
  const result=await page.evaluate(async size=>{
    const q={role:'user',content:'논문 비교',scope:{topic:'ai4s',mode:'topic',label:'AI for Science',selected_label:'KIST'}};
    const a={role:'assistant',content:'비교한 결과 [G1].',date:'2026-12-25',model:'시험 모델',filterLabel:'비교 범위',
      view:{title:'성능 차이',columns:['대상','점수'],rows:[{cells:['연구 A','42'],refs:['G1']}],
        figures:[{kind:'directed',title:'관계',edges:[{a:'시작',b:'끝',refs:['G1']}]}]},
      web:{items:[{id:'W1',label:'웹 자료',url:'https://example.org/news',summary:'추가 정보'}]},
      citations:[{id:'G1',kind:'paper',label:'논문',url:'/papers/alpha/index.html',excerpt:'연구 근거 원문',
        bibliography:{title:'연구 제목',text:'서지사항',url:'https://doi.org/10.1000/abc'},
        figures:[{url:'/papers/alpha/figures/test.png',caption:'리뷰 그림',size},
          {url:'https://untrusted.invalid/image.png',size},{url:'/papers/alpha/figures/a%2fb.png',size}]}]};
    const landscape={...a,view:{...a.view,landscape:{scope:'논문 분포',sections:[{title:'초기 연구',body:'주요 발견 [G1]'}]}}};
    const api=KGConversationExport, turns=api.collect([q,a,q,landscape,q,landscape]);
    const html=await api.html(turns);
    const doc=new DOMParser().parseFromString(html,'text/html');
    return {title:api.title(turns),md:api.markdown(turns),note:api.markdown(turns,{obsidian:true}),
      speech:api.transcript(turns),html,csp:doc.querySelector('meta[http-equiv="Content-Security-Policy"]').content,
      refs:[...doc.querySelectorAll('.answer-ref')].map(r=>r.id),
      anchors:[...doc.querySelectorAll('a[href^="#"]')].every(a=>
        a.closest('.thread-turn')===doc.getElementById(a.getAttribute('href').slice(1))?.closest('.thread-turn')),
      counts:['.thread-turn','table','svg','.answer-web a','.landscape-flow','.review-figure img'].map(s=>doc.querySelectorAll(s).length),
      images:[...doc.images].map(img=>img.src)};
  },png.length);
  assert.equal(result.title,'논문 비교');
  assert.match(result.csp,/default-src 'none'.*img-src data:/);
  assert.deepEqual(result.refs,['turn-1-ref-G1','turn-2-ref-G1','turn-3-ref-G1']);
  assert.equal(result.anchors,true);
  assert.deepEqual(result.counts,[3,3,3,3,2,3]);
  assert.deepEqual(result.images,Array(3).fill('data:image/png;base64,'+png.toString('base64')));
  assert.ok(images.length>0);
  for(const text of [result.html,result.md,result.note]){
    for(const field of ['AI for Science','KIST','시험 모델','2026-12-25','비교 범위','서지사항','https://example.org/news','42'])
      assert.ok(text.includes(field),field);
  }
  assert.ok(result.note.includes('[[papers/alpha/review|연구 제목]]'));
  assert.ok(result.note.includes('## 내 메모'));
  assert.ok(result.md.includes('http://localhost/papers/alpha/index.html'));
  assert.doesNotMatch(result.md,/\[\[papers/);
  assert.match(result.speech,/논문 비교[\s\S]+성능 차이[\s\S]+비교한 결과/);
  assert.doesNotMatch(result.speech,/G1|연구 근거 원문|서지사항|웹 자료|http:/);
});

test('secrets and attachment evidence stay private, user markup and malicious URLs stay inert',async()=>{
  const result=await page.evaluate(async()=>{
    const q={role:'user',content:'secret.html 비교해 줘\n/Users/person/Private Folder/secret.html',
      attachments:['secret.html'],plan:{reviewed:['SECRET_PAYLOAD']}};
    const a={role:'assistant',content:'<script>bad()</script> ![[hidden]] ![bad](https://bad.invalid/track.png) [link](javascript:alert(1))\nBearer SECRET_TOKEN\n~/other/hidden.md',
      fileContext:[{name:'secret.html',text:'SECRET_PAYLOAD'}],answerId:'SECRET_SERVER',continuation_id:'SECRET_SERVER',
      extra:{src:'https://bad.invalid/track.png',provider:'no'},
      view:{title:'secret.html 가짜 </title><img src=x onerror=bad()>',
        columns:['첨부'],rows:[{refs:['G1'],cells:['SECRET_PAYLOAD']}],claim_evidence:[
        {source_id:'G1',sentence_id:'G1:S1',claim:'첨부 인용',quote:'SECRET_PAYLOAD'}]},
      citations:[{kind:'file',id:'G1',label:'secret.html',excerpt:'SECRET_PAYLOAD',text:'SECRET_PAYLOAD'},
        {kind:'paper',id:'G2',label:'other]] ![[other',reviewURL:'/papers/alpha/index.html',pdf_key:'SECRET_KEY',
          bibliography:{url:'https://evil.invalid/path?token=PRIVATE_TOKEN'}},
        {kind:'paper',id:'G3',label:'unsafe',reviewURL:'javascript:alert(2)'}],
      web:{items:[{id:'W1',url:'file:///home/person/file'},{id:'W2',url:'javascript:alert(3)'},
        {id:'W3',url:'https://person:PRIVATE_KEY@example.org'},{id:'W4',url:'https://example.org/?key=PRIVATE_TOKEN'}]}};
    const api=KGConversationExport, turns=api.collect([q,a]);
    const html=await api.html(turns);
    const doc=new DOMParser().parseFromString(html,'text/html');
    return {turns,html,note:api.markdown(turns,{obsidian:true}),speech:api.transcript(turns),
      unsafe:doc.querySelectorAll('script,iframe,object,embed,img,[onerror],.answer-web a').length};
  });
  assert.equal(result.unsafe,0);
  assert.equal(result.turns[0].answer.hasAttachments,true);
  assert.doesNotMatch(JSON.stringify(result),/secret\.html|SECRET_|PRIVATE_|\/Users\/|hidden\.md|javascript:|file:\/\/|~\/other/i);
  assert.doesNotMatch(result.note,/!\[|<script>|<img|\[\[hidden|\[\[other/);
  assert.doesNotMatch(result.speech,/비공개|첨부 문서|https:|G1|SECRET/);
});
