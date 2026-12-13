/* Mock by default. Each live mode sends one chat request to the local provider. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const base=process.env.KG_TEST_URL || 'http://127.0.0.1:8898';
const survey=process.argv.includes('--live-survey');
const compare=process.argv.includes('--live-comparison');
const pairQuestion='Co-Scientist와 ScientistTwo의 관계는?';
const landscape=process.argv.includes('--live-landscape');
const live=survey || compare || landscape || process.argv.includes('--live-local');
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER || undefined});
  const context=await browser.newContext({viewport:{width:1512,height:982}});
  const page=await context.newPage();
  const errors=[],requests=[];
  let held=null,holdNext=false,mode='ok';
  let citation={id:'G2',node_id:null,label:'검증 출처',kind:'paper',excerpt:'검증용 근거'};
  page.on('pageerror',error=>errors.push(error.message));
  const json=(route,value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
  // Echoes back what the browser asked for, the way the server's response reports the settings it used.
  const answer=(body={})=>({answer:'선택한 논문의 확인된 근거입니다. [G2]\n\n<script>window.__unsafe=true</script>',citations:[citation],
    provider:body.provider||'local',model:'test-model',settings:{max_output_tokens:body.provider==='google'?16384:body.max_output_tokens ?? null,
      calls:body.provider==='google'?2:1,sections:1,effort:body.effort ?? null}});
  const levels=(...ids)=>ids.map(id=>({none:{id:'none',label:'없음'},low:{id:'low',label:'낮음'},medium:{id:'medium',label:'보통'},
    high:{id:'high',label:'높음'},xhigh:{id:'xhigh',label:'매우 높음'},max:{id:'max',label:'최대'}}[id]));
  const automatic={supported:false,automatic:true,default:null};
  const tokens=(extra={})=>({min:512,max:16384,step:256,default:4096,supported:true,...extra});
  await context.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url());
    if (live) {
      if (request.method()==='POST') {
        const body=request.postDataJSON();
        if (landscape && url.pathname==='/api/answers/hwpx') return route.continue();
        assert.equal(url.pathname,'/api/chat');assert.equal(body.provider,'local');
        requests.push(body);assert.equal(requests.length,1,'Only one local chat request allowed');
      }
      return route.continue();
    }
    if (url.pathname==='/api/chat/config') {
      // The same four providers the server publishes; which ones run is the server's answer alone.
      const offline=mode==='offline';
      // Only local accepts a manually selected output limit.
      return json(route,{available:!offline,default_provider:offline?null:'local',providers:[
        {id:'local',label:'Qwen3.8 Flash Next',model:'test-model',available:!offline,execution:'local',reason:offline?'로컬 모델 연결을 확인해 주세요.':undefined,
          settings:{max_output_tokens:tokens({description:'표시 답변 한도; 선택한 추론 예산은 별도로 추가됩니다.'}),effort:{options:levels('none','low','medium','high'),default:'low'}}},
        {id:'codex',label:'GPT (Codex CLI)',model:'gpt-test',available:!offline,execution:'installed-cli',reason:offline?'Codex CLI에서 먼저 로그인해 주세요.':undefined,
          settings:{max_output_tokens:automatic,effort:{options:levels('low','medium','high'),default:'medium'}}},
        {id:'anthropic',label:'Claude',model:'claude-test',available:mode==='with-claude',execution:'cloud-api',cost:{cap_usd:2},reason:mode==='with-claude'?undefined:'선택한 모델의 서버 인증 정보가 없습니다.',
          settings:{max_output_tokens:automatic,effort:{options:levels('low','medium','high','xhigh','max'),default:'medium'}}},
        {id:'google',label:'Gemini',model:'gemini-test',available:!offline,execution:'cloud-api',cost:{cap_usd:2,rates_source:'https://example.invalid/pricing'},reason:offline?'선택한 모델의 서버 인증 정보가 없습니다.':undefined,
          settings:{max_output_tokens:automatic,effort:{options:levels('low','medium','high','xhigh'),default:'medium'}}},
      ]});
    }
    if (url.pathname==='/api/chat' && request.method()==='POST') {
      const body=request.postDataJSON();
      requests.push(body);
      if(body.web_search) return json(route,{...answer(body),context:{filter_label:'@ai4s-neurips2026',
        web_search:{status:'ok',message:'검색 결과',items:[
          {id:'W1',label:'추가 출처',url:'https://example.org/paper',excerpt:'공개 발췌문',summary:'추가 조사 결과임.'},
          {id:'W2',label:'unsafe',url:'javascript:alert(1)',excerpt:'forbidden'}]}}});
      if (holdNext) {holdNext=false;held=route;return;}
      if (mode==='error') return json(route,{error:'모델 응답에 실패했습니다. 잠시 후 다시 시도해 주세요.'},502);
      if (mode==='comparison') return json(route,{...answer(body),answer:'두 연구의 검증 방식을 비교합니다. [G2]',
        context:{shared_nodes:[{node_id:'n32',label:'공통 기관'}, {node_id:'invalid',label:'누락'}]}});
      if (mode==='survey') return json(route,{...answer(body),answer:'**연구 동향**\n'+('연구 결과와 한계를 비교합니다. [G2]\n\n').repeat(80),
        context:{additional_papers:[{node_id:'n32',label:'추가 후보',affiliations:['Google DeepMind'],url:'/papers/extra/index.html'}]}});
      if (mode==='insufficient') return json(route,{answer:'현재 그래프에서 답할 근거가 충분하지 않습니다.',citations:[],status:'insufficient-data'});
      return json(route,answer(body));
    }
    if (request.method()!=='GET') throw new Error('Unexpected mutation in browser test');
    return route.continue();
  });
  const ready=()=>page.waitForFunction(()=>window.PaperKG?.getContext().ready && document.querySelector('#busy').hidden,null,{timeout:60000});
  const lit=selector=>page.waitForFunction(selector=>{
    const c=document.querySelector(selector);
    if (!c?.clientWidth || !c.width) return false;
    const px=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
    let gold=0;
    for(let i=0;i<px.length;i+=4) if(px[i]===255 && px[i+1]===219 && px[i+2]===96 && px[i+3]===255) gold++;
    return gold>4;
  },selector);
  const highlights=()=>page.locator('[data-card=overview] canvas').getAttribute('data-references');
  const waitText=(selector,text)=>page.waitForFunction(({selector,text})=>document.querySelector(selector).textContent.includes(text),{selector,text});
  const ask=async question=>{
    await page.fill('#chatQuestion',question);
    await page.waitForFunction(()=>!document.querySelector('#chatSend').disabled);
    await page.click('#chatSend');
  };
  // Longer than the page's own wait, so a slow real answer is reported by the page, not by the test.
  const done=()=>page.waitForFunction(()=>document.querySelector('#chatPending').hidden,null,{timeout:990000});
  try {
    await page.goto(base,{waitUntil:'domcontentloaded'});await ready();
    await page.waitForFunction(()=>document.querySelector('#chatModel').textContent.includes('로컬'));
    assert.equal(await page.locator('#chatPanel').isVisible(),true);
    assert.equal(await page.inputValue('#chatFigure'),'offline');
    assert.equal(await page.locator('#detail').isVisible(),true);
    if (landscape) {
      assert.equal(await page.inputValue('#chatProvider'),'local');
      const response=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/chat',{timeout:990000});
      await page.getByRole('button',{name:/NeurIPS/}).click();
      await page.click('#chatSend');await done();
      const data=await (await response).json();
      assert.equal(data.status,'completed',data.error?.message);
      const {groups,corpus,matched_count:count,retrieval}=data.context;
      assert.equal(retrieval,'research-landscape');
      assert.equal(corpus.length,count);
      assert.equal(new Set(corpus.map(p=>p.node_id)).size,count);
      assert.equal(groups.reduce((n,g)=>n+g.count,0),count);
      assert.ok(groups.length>=2 && groups.every(g=>g.refs.length));
      assert.equal(await page.locator('.undirected svg circle').count(),groups.length);
      assert.equal(await page.locator('.answer-table tbody tr').count(),groups.length);
      const sections=page.locator('.landscape-section');
      assert.equal(await sections.count(),groups.length);
      await page.screenshot({path:path.join(__dirname,'landscape-verified.png')});
      await sections.first().locator(':scope > summary').click();
      await page.waitForFunction(name=>document.querySelector('[data-card=overview] canvas').dataset.group===name,groups[0].name);
      await sections.first().locator('.landscape-list summary').click();
      await page.waitForFunction(n=>document.querySelectorAll('.landscape-list li').length===n,groups[0].count);
      assert.equal(await sections.first().locator('.landscape-list a').count(),groups[0].count);
      await sections.nth(1).locator(':scope > summary').click();
      await page.waitForFunction(()=>document.querySelectorAll('.landscape-section[open]').length===1);
      assert.ok((await highlights()).split(' ').length>=2);
      for(const format of ['csv','html','hwpx']) {
        const dl=page.waitForEvent('download',{timeout:110000});
        await page.click('.answer-'+format);
        const download=await dl;
        const content=require('node:fs').readFileSync(await download.path());
        if(format==='csv') assert.equal(content.toString().split('\r\n').length,count+1);
        if(format==='html') {
          assert.ok(content.includes('분석 대상 전체 '+count+'편'));
          for (const s of data.presentation.landscape.sections) assert.ok(content.includes(s.title));
        }
        if(format==='hwpx') assert.equal(content.subarray(0,2).toString(),'PK');
        if(process.env.KG_TEST_OUTPUT) await download.saveAs(path.join(process.env.KG_TEST_OUTPUT,'landscape.'+format));
      }
      console.log(JSON.stringify({mode:'landscape',passed:true,count,groups:groups.length,requests:requests.length,browserErrors:errors}));
    } else if (compare) {
      assert.equal(await page.inputValue('#chatProvider'),'local');
      const response=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/chat' && r.request().method()==='POST',{timeout:990000});
      await page.getByRole('button',{name:pairQuestion}).click();
      await page.click('#chatSend');await done();
      const data=await (await response).json();
      assert.equal(data.status,'completed',data.error?.message ?? String(data.error ?? data.status));
      assert.equal(data.provider,'local');
      assert.equal(data.context.retrieval,'paper-comparison');
      assert.match(data.citations[1].label,/Accelerating scientific discovery with Co-Scientist/);
      assert.match(data.citations[2].label,/ScientistTwo: Pioneering/);
      assert.ok(data.context.shared_nodes.some(n=>n.kind==='institution' && n.label==='Google'));
      assert.ok(data.context.shared_nodes.some(n=>n.kind==='topic' && n.label==='ai4s'));
      assert.ok(!data.context.shared_nodes.some(n=>n.label==='Novel'));
      assert.ok(!data.context.unconfirmed_institutions.includes('Novel'));
      await lit('[data-card=overview] canvas');
      await lit('[data-card=geography] canvas');
      await lit('[data-card=topic] canvas');
      const ids=(await highlights()).split(' ');
      for (const n of [...data.citations.slice(1),...data.context.shared_nodes.filter(n=>['Google','ai4s'].includes(n.label))]) {
        assert.ok(ids.includes(n.node_id),n.label+' highlighted in the overview');
      }
      await page.screenshot({path:path.join(__dirname,'chat-evidence-verified.png')});
      await page.click('[data-expand=overview]');await ready();await lit('#sphere');
      await page.screenshot({path:path.join(__dirname,'chat-sphere-verified.png')});
      await page.click('[data-view="2d"]');await lit('#glow');
      await page.click('#collapseGraph');
      assert.match(data.answer,/\[G1\]/);
      assert.ok((data.answer.match(/\[G2\] \[G3\]/g)||[]).length>=3);
      assert.match(data.answer,/Co-Scientist/i);
      assert.match(data.answer,/ScientistTwo/i);
      const lead=data.answer.split('\n\n')[0];
      assert.match(lead,/(?:사람|인간|연구자|과학자).{0,30}(?:문제|과제|목표)|(?:문제|과제|목표).{0,20}(?:사람|인간|연구자|과학자)/);
      assert.doesNotMatch(data.answer,/개입 없이 문제를 설정|스스로 (?:연구 )?문제를 (?:설정|정의)/);
      assert.equal(await page.locator('.chat-source-links a').count(),2);
      for (const paper of data.citations.slice(1)) {
        assert.ok(paper.excerpt);
        assert.equal((await page.request.get(new URL(paper.url,base).href)).status(),200);
      }
      const shared=page.locator('.chat-evidence').filter({hasText:'공통 노드'});
      const nodes=shared.filter({has:page.locator('summary',{hasText:'공통 노드'})});
      await nodes.locator('summary').click();
      await nodes.locator('.chat-source-title',{hasText:'Google'}).first().click();
      await page.waitForFunction(id=>window.PaperKG.getContext().selected_id===id,data.context.shared_nodes.find(n=>n.label==='Google').node_id);
      assert.deepEqual(errors,[]);
      console.log(JSON.stringify({mode:'live-comparison',passed:true,answer:data.answer,requests:requests.length,browserErrors:errors}));
    } else if (survey) {
      assert.equal(await page.inputValue('#chatProvider'),'local');
      const response=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/chat' && r.request().method()==='POST',{timeout:990000});
      await page.getByRole('button',{name:'Google의 AI Scientist 연구 현황은?'}).click();
      await page.click('#chatSend');await done();
      const data=await (await response).json();
      assert.equal(data.status,'completed',data.error?.message ?? String(data.error ?? data.status));
      assert.equal(data.provider,'local');
      assert.equal(data.context.retrieval,'institution-survey');
      assert.ok(data.context.institution_papers>=data.context.matched_count);
      const papers=data.citations.filter(c=>c.kind==='paper');
      assert.ok(new Set(papers.map(c=>c.node_id)).size>=8);
      for (const title of ['Towards an AI co-scientist','Accelerating scientific discovery with Co-Scientist']) {
        assert.ok(papers.some(c=>c.label.includes(title)),title);
      }
      assert.ok(papers.every(c=>c.affiliations.length && c.excerpt && c.date && data.answer.includes('['+c.id+']')));
      const words=data.answer.trim().split(/\s+/).length;
      assert.ok(words>=800 && words<=1250,'Unexpected report length '+words);
      assert.ok(await page.locator('.chat-citation').count()>=papers.length);
      const extra=data.context.additional_papers;
      assert.equal(await page.locator('.chat-evidence').filter({hasText:'함께 찾은 자료'}).locator('li').count(),extra.length);
      assert.deepEqual(errors,[]);
      console.log(JSON.stringify({mode:'live-survey',passed:true,words,papers:papers.length,additional:extra.length,requests:requests.length}));
    } else if (live) {
      await page.click('#filtersOpen');
      await page.click('[data-mode="topic"]');await ready();
      await page.selectOption('#topic','ai-literacy');await ready();await page.keyboard.press('Escape');
      // One real inference only, and only on the server's default provider: never a paid provider.
      assert.equal(await page.inputValue('#chatProvider'),'local','Live run uses the default provider');
      // Retrieval is whole-graph whatever is on screen, so the live answer has to name both ranges:
      // the 8 papers of this topic view and the whole knowledge graph's paper count.
      await ask('이 화면에 표시된 논문 편수와 지식그래프 전체 논문 편수를 한 문장으로 비교해 줘.');await done();
      assert.equal(await page.locator('#chatError').isVisible(),false,await page.locator('#chatError').textContent());
      const content=await page.locator('.chat-message.assistant .chat-text').textContent();
      assert.match(content,/8/,'Live answer must give the papers shown in this view');
      assert.match(content,/6[, ]?781/,'Live answer must give the whole knowledge graph paper count');
      assert.ok(await page.locator('.chat-citation').count()>0,'Live answer cites validated evidence');
      await page.screenshot({path:path.join(__dirname,'chat-live-verified.png'),fullPage:true});
      console.log(JSON.stringify({mode:'live-local',passed:true,answer:content,requests:requests.length,browserErrors:errors}));
    } else {
      await page.click('#filtersOpen');
      await page.fill('#q','Agent');await page.waitForSelector('[data-result]');
      await page.locator('[data-result]').filter({has:page.locator('small',{hasText:/^논문$/})}).first().click();await ready();
      const selected=await page.evaluate(()=>PaperKG.getContext());
      assert.ok(selected.selected_id);
      assert.equal(await page.locator('#chatSelection').isVisible(),true);
      assert.equal(await page.locator('#chatPanel').isVisible(),true,'Selecting a graph node keeps chat visible');
      await page.click('#chatSelectedInfo');assert.equal(await page.locator('#detail').isVisible(),true);
      const url=await page.locator('#detail a').filter({hasText:'논문 리뷰'}).getAttribute('href');
      citation={...citation,node_id:selected.selected_id,label:selected.selected_label,url,excerpt:'<img src=x onerror="window.__unsafe=true"> 정확한 인용문'};
      assert.equal(await page.isVisible('#chatPanel'),true);
      holdNext=true;await ask('선택한 논문을 설명해 줘.');
      await page.waitForFunction(()=>!document.querySelector('#chatPending').hidden);
      await page.evaluate(()=>document.querySelector('#chatForm').requestSubmit());
      assert.equal(requests.length,1);
      assert.equal(requests[0].scope.selected_id,selected.selected_id);
      assert.equal(requests[0].scope.mode,'overview');
      // The dials the server published for this provider are already in the first request.
      assert.equal(requests[0].effort,'low');
      assert.equal(requests[0].max_output_tokens,4096);
      assert.equal(await page.locator('#chatQuestion').isDisabled(),true);
      await json(held,{...answer(requests.at(-1)),answer_id:'test'});held=null;await done();
      assert.equal(requests[0].provider,'local');
      assert.equal(await page.locator('.answer-online').isVisible(),false);
      await page.selectOption('#chatFigure','banana');
      assert.match(await page.locator('.answer-online summary').innerText(),/Paper Banana/);
      assert.equal(await page.inputValue('#chatProvider'),'local');
      assert.equal(requests.length,1);
      assert.equal(await page.locator('.chat-message.assistant').count(),1);
      assert.equal(await page.locator('.chat-message script,.chat-message img').count(),0);
      assert.equal(await page.evaluate(()=>window.__unsafe),undefined);
      await lit('[data-card=overview] canvas');
      assert.equal(await highlights(),selected.selected_id);
      await page.click('.chat-ref-button');
      assert.equal(await highlights(),'');
      await page.click('.chat-ref-button');
      assert.equal(await highlights(),selected.selected_id);
      await page.fill('#chatQuestion','보존할 초안');
      await page.click('[data-expand=geography]');await ready();
      assert.equal(await page.locator('.chat-message.assistant').count(),1);
      assert.equal(await page.inputValue('#chatQuestion'),'보존할 초안');
      assert.equal(await page.isVisible('#detail'),false);
      assert.ok(await page.isVisible('#chatUseView'));
      await lit('#sphere');
      assert.match(await page.innerText('#stageRefs'),/1 \/ 1/);
      await page.click('[data-view="2d"]');await lit('#glow');
      await page.click('#stageRefs');
      await page.waitForSelector('#nodeList button[data-node="'+selected.selected_id+'"]');
      await page.keyboard.press('Escape');await page.keyboard.press('Escape');
      assert.ok(await page.isVisible('#previews'));
      assert.equal(await page.inputValue('#chatQuestion'),'보존할 초안');
      await page.locator('.chat-citation').click();await ready();
      assert.equal(await page.locator('.chat-evidence').getAttribute('open'),'');
      assert.equal(await page.locator('.chat-source-links a').getAttribute('href'),base+url);
      await ask('그 연구의 한계는?');await done();
      assert.equal(requests[1].history.length,2);
      assert.match(requests[1].history[0].content,/당시 선택 노드/);
      assert.equal(requests[1].history[1].role,'assistant');
      // A pending overview answer stays with overview even after changing graph modes.
      holdNext=true;await ask('연결도 설명해 줘.');
      await page.click('#filtersOpen');await page.click('[data-mode="geography"]');await ready();
      assert.equal(await page.locator('.chat-message').count(),0);
      assert.equal(await highlights(),'');
      await json(held,answer(requests.at(-1)));held=null;await done();
      assert.equal(await page.locator('.chat-message').count(),0,'Late answer cannot leak across graph scopes');
      assert.equal(await highlights(),'');
      await page.click('[data-mode="overview"]');await ready();await page.keyboard.press('Escape');
      assert.equal(await page.locator('.chat-message.assistant').count(),3);
      assert.equal(await highlights(),selected.selected_id);
      // Failed answers remain visible as errors, restore the question, and never auto retry.
      mode='error';await ask('실패 응답 테스트');await done();
      assert.equal(await page.locator('#chatError').isVisible(),true);
      assert.equal(await page.locator('#chatQuestion').inputValue(),'실패 응답 테스트');
      assert.equal(requests.length,4);
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-error-verified.png')});
      mode='insufficient';await ask('자료에 없는 질문');await done();
      await waitText('#chatMessages','근거가 충분하지');
      assert.equal(await highlights(),'');
      await page.locator('.chat-ref-button').first().click();
      assert.equal(await highlights(),selected.selected_id);
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-insufficient-verified.png')});
      mode='ok';holdNext=true;await ask('대기 중지 테스트');
      await page.click('#chatStop');await done();
      assert.equal(await page.locator('#chatQuestion').inputValue(),'대기 중지 테스트');
      await waitText('#chatError','대기를 중지');
      await json(held,answer(requests.at(-1))).catch(()=>{});held=null;
      assert.equal(await page.locator('.chat-message.assistant').count(),4);
      await page.click('#chatNew');assert.equal(await page.locator('.chat-message').count(),0);
      assert.equal(await highlights(),'');
      assert.equal(await page.locator('#chatQuestion').inputValue(),'');
      mode='survey';
      await page.getByRole('button',{name:'Google의 AI Scientist 연구 현황은?'}).click();
      assert.equal(await page.inputValue('#chatQuestion'),'Google의 AI Scientist 연구 현황은?');
      await page.click('#chatSend');await done();
      await page.waitForFunction(()=>document.querySelector('.chat-message.assistant strong')?.textContent==='연구 동향');
      assert.ok(await page.locator('#chatMessages').evaluate(box=>{
        const first=box.querySelector('.assistant strong').getBoundingClientRect(), frame=box.getBoundingClientRect();
        return box.scrollHeight>2*box.clientHeight && first.top>=frame.top && first.bottom<=frame.bottom;
      }),'A long report opens at the start of the answer');
      const additional=page.locator('.chat-evidence').filter({hasText:'함께 찾은 자료 1건'});
      await additional.locator('summary').click();
      assert.match(await additional.innerText(),/Google DeepMind/);
      assert.equal(await additional.locator('a').getAttribute('href'),new URL('/papers/extra/index.html',base).href);
      assert.equal(await additional.locator('.chat-citation').count(),0);
      assert.equal(await highlights(),selected.selected_id,'Additional candidates are not cited nodes');
      mode='comparison';await page.click('#chatNew');
      await page.getByRole('button',{name:pairQuestion}).click();
      assert.equal(await page.inputValue('#chatQuestion'),pairQuestion);
      await page.click('#chatSend');await done();
      const shared=page.locator('.chat-evidence').filter({hasText:'공통 노드 1개'});
      await shared.locator('summary').click();
      assert.equal(await shared.locator('.chat-source-title').textContent(),'공통 기관');
      mode='ok';await page.click('#chatNew');
      // Topic selection creates isolated histories and sends the actual topic ID.
      await page.click('#filtersOpen');
      await page.click('[data-mode="topic"]');await ready();await page.selectOption('#topic','scisci');await ready();
      await page.keyboard.press('Escape');
      await ask('토픽의 구조를 설명해 줘.');await done();
      assert.equal(requests.at(-1).scope.topic,'scisci');assert.deepEqual(requests.at(-1).history,[]);
      // Providers come from the server's list: all are shown, and one it declared unusable is not choosable.
      assert.deepEqual(await page.locator('#chatProvider option').evaluateAll(options=>options.map(o=>`${o.value}:${o.disabled}`)),
        ['local:false','codex:false','anthropic:true','google:false']);
      assert.equal(await page.inputValue('#chatProvider'),'local');
      await assert.rejects(page.selectOption('#chatProvider','anthropic',{timeout:1000}),/Timeout/,'An unavailable provider cannot be chosen');
      await page.selectOption('#chatProvider','google');
      await waitText('#chatAvailability','2 USD 이하');
      assert.match(await page.locator('#chatModel').textContent(),/클라우드 · Gemini · gemini-test/);
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-provider-verified.png')});
      await ask('클라우드 provider 선택 테스트');await done();
      assert.equal(requests.at(-1).provider,'google');
      const noManualLimit=async()=>{
        assert.equal(await page.locator('#chatTokenSetting').isVisible(),false);
        assert.equal(await page.locator('#chatTokens').isDisabled(),true);
        assert.equal(await page.locator('label[for="chatTokens"]').isVisible(),false);
        assert.equal(await page.locator('#chatEffort').isVisible(),true);
        assert.deepEqual(Object.keys(requests.at(-1)).sort(),['effort','history','provider','question','scope']);
        assert.doesNotMatch(await page.locator('.chat-message-settings').last().innerText(),/토큰/);
      };
      await noManualLimit();
      assert.equal(requests.at(-1).effort,'medium','Gemini ladder default');
      assert.match(await page.locator('.chat-message-settings').last().innerText(),/출력 한도 자동 확장 · 요청 2회/);
      await page.selectOption('#chatEffort','xhigh');
      await ask('Gemini 추론 단계 테스트');await done();
      assert.equal(requests.at(-1).provider,'google');
      assert.equal(requests.at(-1).effort,'xhigh');
      // The choice is this tab's preference and survives a reload.
      await page.evaluate(()=>{
        const key='paperKG.chatSettings', remembered=JSON.parse(sessionStorage.getItem(key));
        remembered.google.max_output_tokens=512;
        remembered.anthropic={max_output_tokens:512};
        sessionStorage.setItem(key,JSON.stringify(remembered));
      });
      mode='with-claude';
      await page.reload();await ready();
      assert.equal(await page.inputValue('#chatProvider'),'google');
      assert.equal(await page.inputValue('#chatFigure'),'banana');
      await page.selectOption('#chatFigure','offline');
      assert.equal(await page.inputValue('#chatProvider'),'google');
      assert.equal(await page.inputValue('#chatEffort'),'xhigh');
      assert.equal(await page.locator('#chatTokenSetting').isVisible(),false);
      await page.selectOption('#chatProvider','anthropic');
      await waitText('#chatAvailability','Claude 유료 API');
      assert.equal(await page.inputValue('#chatEffort'),'medium');
      await page.selectOption('#chatEffort','max');
      await ask('Claude 설정 테스트');await done();
      assert.equal(requests.at(-1).provider,'anthropic');
      assert.equal(requests.at(-1).effort,'max');
      await noManualLimit();
      mode='ok';
      await page.selectOption('#chatProvider','local');
      await waitText('#chatAvailability','현재 페이지에서만 유지');
      // Each provider publishes its own ladder and range; the screen shows exactly those.
      // The local ladder carries thinking off as **없음**, which the server publishes by label.
      assert.deepEqual(await page.locator('#chatEffort option').evaluateAll(options=>options.map(o=>`${o.value}:${o.textContent}`)),
        ['none:없음','low:낮음','medium:보통','high:높음']);
      assert.equal(await page.inputValue('#chatEffort'),'low');
      assert.deepEqual(await page.locator('#chatTokens').evaluate(el=>[el.min,el.max,el.step,el.value,el.title]),
        ['512','16384','256','4096','표시 답변 한도; 선택한 추론 예산은 별도로 추가됩니다.']);
      assert.equal(await page.locator('#chatTokensValue').textContent(),'4,096');
      // Turning both dials sends them, and the answer reports the settings the server used.
      await page.selectOption('#chatEffort','high');
      await page.evaluate(()=>{const slider=document.querySelector('#chatTokens');slider.value='8192';
        slider.dispatchEvent(new Event('input',{bubbles:true}));slider.dispatchEvent(new Event('change',{bubbles:true}));});
      assert.equal(await page.locator('#chatTokensValue').textContent(),'8,192');
      await ask('설정 변경 테스트');await done();
      assert.equal(await page.locator('#chatPending').isVisible(),false,'The waiting row disappears with the answer');
      assert.equal(requests.at(-1).effort,'high');
      assert.equal(requests.at(-1).max_output_tokens,8192);
      assert.equal(await page.locator('.chat-message.assistant .chat-message-settings').last().textContent(),
        '이 답변 설정 · 추론 높음 · 출력 8,192 토큰','The answer reports the dials the server used');
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-settings-verified.png')});
      // Cloud providers and Codex show only the reasoning control.
      await page.selectOption('#chatProvider','codex');
      await waitText('#chatModel','GPT (Codex CLI)');
      assert.equal(await page.locator('#chatProvider option:checked').textContent(),'GPT (Codex CLI)');
      assert.equal(await page.locator('#chatModel').textContent(),'GPT (Codex CLI) · gpt-test');
      await waitText('#chatAvailability','OpenAI');
      assert.equal(await page.locator('#chatTokens').isVisible(),false);
      assert.equal(await page.inputValue('#chatEffort'),'medium','Codex ladder default');
      await ask('Codex 설정 테스트');await done();await noManualLimit();
      assert.deepEqual(Object.keys(requests.at(-1)).sort(),['effort','history','provider','question','scope']);
      assert.equal(requests.at(-1).effort,'medium');
      assert.equal(await page.locator('.chat-message.assistant .chat-message-settings').last().textContent(),
        '이 답변 설정 · 추론 보통','An answer without an output limit reports only the ladder');
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-settings-unavailable-verified.png')});
      // Dialed settings stay with the provider they were set for, across reloads.
      await page.selectOption('#chatProvider','local');
      assert.equal(await page.inputValue('#chatEffort'),'high');
      assert.equal(await page.inputValue('#chatTokens'),'8192');
      assert.equal(await page.locator('#chatTokenSetting').isVisible(),true);
      // Thinking off is an ordinary rung of the local ladder: it is sent and reported like any other.
      await page.selectOption('#chatEffort','none');
      await ask('사고 없이 답변 테스트');await done();
      assert.equal(requests.at(-1).effort,'none','Thinking off is sent as effort none');
      assert.equal(requests.at(-1).max_output_tokens,8192);
      assert.equal(await page.locator('.chat-message.assistant .chat-message-settings').last().textContent(),
        '이 답변 설정 · 추론 없음 · 출력 8,192 토큰','An answer without thinking reports thinking off');
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-thinking-off-verified.png')});
      // The switch is remembered for its own provider like the other dials.
      await page.reload();await ready();
      assert.equal(await page.inputValue('#chatProvider'),'local');
      assert.equal(await page.inputValue('#chatEffort'),'none');
      assert.equal(await page.inputValue('#chatTokens'),'8192');
      assert.equal(await page.inputValue('#chatFigure'),'offline');
      await page.screenshot({path:path.join(__dirname,'chat-mock-verified.png'),fullPage:true});
      assert.equal(await page.isChecked('#chatWebSearch'),false);
      await page.click('#chatTopicButton');
      await page.waitForSelector('#chatTopics [role=option]');
      assert.equal(await page.locator('#chatTopics [role=option]').count(),await page.locator('#topic option').count());
      await page.fill('#chatQuestion','@ai4s-neurups');
      await page.waitForSelector('#chatTopics [role=option]');
      assert.equal(await page.locator('#chatTopics [role=option]').count(),1);
      await page.keyboard.press('Enter');
      assert.equal(await page.inputValue('#chatQuestion'),'@ai4s-neurips2026 ');
      await page.keyboard.insertText('연구 동향');
      await page.check('#chatWebSearch');
      assert.match(await page.innerText('#chatWebNote'),/Exa/);
      await page.click('#chatSend');await done();
      assert.equal(requests.at(-1).web_search,true);
      assert.equal(requests.at(-1).question,'@ai4s-neurips2026 연구 동향');
      assert.equal(await page.isChecked('#chatWebSearch'),false);
      assert.equal(await page.innerText('.chat-filter-label'),'@ai4s-neurips2026');
      assert.equal(await page.locator('.answer-web a').count(),1);
      assert.equal(await page.locator('.answer-web a').getAttribute('href'),'https://example.org/paper');
      await ask('기본 모드 확인');await done();
      assert.equal('web_search' in requests.at(-1),false);
      await page.click('#chatNew');
      await page.setViewportSize({width:390,height:844});
      assert.equal(await page.locator('.right-sidebar').evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-mobile-verified.png')});
      await page.click('[data-hide=detail]');assert.equal(await page.isVisible('#detail'),false);
      assert.equal(await page.isVisible('#chatPanel'),true);
      await page.click('#panelsOpen');await page.check('[data-panel=detail]');
      assert.equal(await page.isVisible('#detail'),true);
      // A fresh page with unavailable model leaves graph exploration intact.
      mode='offline';await page.reload();await ready();await page.waitForSelector('#chatReconnect');
      await page.fill('#chatQuestion','모델 연결 전 질문');assert.equal(await page.locator('#chatSend').isDisabled(),true);
      await waitText('#chatAvailability','로컬 모델 연결');
      mode='ok';await page.click('#chatReconnect');await page.waitForFunction(()=>!document.querySelector('#chatSend').disabled);
      console.log(JSON.stringify({mode:'mock',passed:true,requests:requests.length,browserErrors:errors}));
    }
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
