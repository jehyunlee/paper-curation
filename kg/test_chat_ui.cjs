/* Mock by default. --live-local performs one bounded request to the configured local model. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const base=process.env.KG_TEST_URL || 'http://127.0.0.1:8898';
const live=process.argv.includes('--live-local');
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
    provider:body.provider||'local',model:'test-model',settings:{max_output_tokens:body.max_output_tokens ?? null,effort:body.effort ?? null}});
  const levels=(...ids)=>ids.map(id=>({none:{id:'none',label:'없음'},low:{id:'low',label:'낮음'},medium:{id:'medium',label:'보통'},
    high:{id:'high',label:'높음'},xhigh:{id:'xhigh',label:'매우 높음'},max:{id:'max',label:'최대'}}[id]));
  const tokens=(extra={})=>({min:512,max:16384,step:256,default:4096,supported:true,...extra});
  await context.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url());
    if (live) {
      if (request.method()==='POST') {
        const body=request.postDataJSON();
        assert.equal(url.pathname,'/api/chat');assert.equal(body.provider,'local');
        requests.push(body);assert.equal(requests.length,1,'Only one local inference allowed');
      }
      return route.continue();
    }
    if (url.pathname==='/api/chat/config') {
      // The same four providers the server publishes; which ones run is the server's answer alone.
      const offline=mode==='offline';
      // Settings are published per provider exactly as the server publishes them: Codex has no output-limit knob.
      return json(route,{available:!offline,default_provider:offline?null:'local',providers:[
        {id:'local',label:'Qwen3.8 Flash Next',model:'test-model',available:!offline,execution:'local',reason:offline?'로컬 모델 연결을 확인해 주세요.':undefined,
          settings:{max_output_tokens:tokens({description:'표시 답변 한도; 선택한 추론 예산은 별도로 추가됩니다.'}),effort:{options:levels('none','low','medium','high'),default:'low'}}},
        {id:'codex',label:'Codex CLI',model:'gpt-test',available:!offline,execution:'installed-cli',reason:offline?'Codex CLI에서 먼저 로그인해 주세요.':undefined,
          settings:{max_output_tokens:tokens({default:null,supported:false,reason:'설치된 Codex CLI는 답변의 최대 출력 토큰을 직접 지정하는 옵션을 제공하지 않습니다.'}),effort:{options:levels('low','medium','high'),default:'medium'}}},
        {id:'anthropic',label:'Claude',model:'claude-test',available:false,execution:'cloud-api',reason:'선택한 모델의 서버 인증 정보가 없습니다.',
          settings:{max_output_tokens:tokens({default:8192,description:'추론과 답변을 합친 API 출력 한도'}),effort:{options:levels('low','medium','high','xhigh','max'),default:'medium'}}},
        {id:'google',label:'Gemini',model:'gemini-test',available:!offline,execution:'cloud-api',cost:{cap_usd:2,rates_source:'https://example.invalid/pricing'},reason:offline?'선택한 모델의 서버 인증 정보가 없습니다.':undefined,
          settings:{max_output_tokens:tokens({default:8192,description:'추론과 답변을 합친 API 출력 한도'}),effort:{options:levels('low','medium','high'),default:'medium'}}},
      ]});
    }
    if (url.pathname==='/api/chat' && request.method()==='POST') {
      const body=request.postDataJSON();
      requests.push(body);
      if (holdNext) {holdNext=false;held=route;return;}
      if (mode==='error') return json(route,{error:'모델 응답에 실패했습니다. 잠시 후 다시 시도해 주세요.'},502);
      if (mode==='insufficient') return json(route,{answer:'현재 그래프에서 답할 근거가 충분하지 않습니다.',citations:[],status:'insufficient-data'});
      return json(route,answer(body));
    }
    if (request.method()!=='GET') throw new Error('Unexpected mutation in browser test');
    return route.continue();
  });
  const ready=()=>page.waitForFunction(()=>window.PaperKG?.getContext().ready && document.querySelector('#busy').hidden,null,{timeout:60000});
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
    assert.equal(await page.locator('#detail').isVisible(),false);
    if (live) {
      await page.click('[data-mode="topic"]');await ready();
      await page.selectOption('#topic','ai-literacy');await ready();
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
      await page.fill('#q','Agent');await page.waitForSelector('[data-result]');
      await page.locator('[data-result]').filter({has:page.locator('small',{hasText:/^논문$/})}).first().click();await ready();
      const selected=await page.evaluate(()=>PaperKG.getContext());
      assert.ok(selected.selected_id);
      assert.equal(await page.locator('#chatSelection').isVisible(),true);
      assert.equal(await page.locator('#chatPanel').isVisible(),true,'Selecting a graph node keeps chat visible');
      await page.click('#chatSelectedInfo');assert.equal(await page.locator('#detail').isVisible(),true);
      const url=await page.locator('#detail a').filter({hasText:'논문 리뷰'}).getAttribute('href');
      citation={...citation,node_id:selected.selected_id,label:selected.selected_label,url,excerpt:'<img src=x onerror="window.__unsafe=true"> 정확한 인용문'};
      await page.click('#chatTab');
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
      await json(held,answer(requests.at(-1)));held=null;await done();
      assert.equal(await page.locator('.chat-message.assistant').count(),1);
      assert.equal(await page.locator('.chat-message script,.chat-message img').count(),0);
      assert.equal(await page.evaluate(()=>window.__unsafe),undefined);
      await page.locator('.chat-citation').click();await ready();
      assert.equal(await page.locator('.chat-evidence').getAttribute('open'),'');
      assert.equal(await page.locator('.chat-source-links a').getAttribute('href'),base+url);
      await ask('그 연구의 한계는?');await done();
      assert.equal(requests[1].history.length,2);
      assert.match(requests[1].history[0].content,/당시 선택 노드/);
      assert.equal(requests[1].history[1].role,'assistant');
      // A pending overview answer stays with overview even after changing graph modes.
      holdNext=true;await ask('연결도 설명해 줘.');
      await page.click('[data-mode="geography"]');await ready();
      assert.equal(await page.locator('.chat-message').count(),0);
      await json(held,answer(requests.at(-1)));held=null;await done();
      assert.equal(await page.locator('.chat-message').count(),0,'Late answer cannot leak across graph scopes');
      await page.click('[data-mode="overview"]');await ready();
      assert.equal(await page.locator('.chat-message.assistant').count(),3);
      // Failed answers remain visible as errors, restore the question, and never auto retry.
      mode='error';await ask('실패 응답 테스트');await done();
      assert.equal(await page.locator('#chatError').isVisible(),true);
      assert.equal(await page.locator('#chatQuestion').inputValue(),'실패 응답 테스트');
      assert.equal(requests.length,4);
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-error-verified.png')});
      mode='insufficient';await ask('자료에 없는 질문');await done();
      await waitText('#chatMessages','근거가 충분하지');
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-insufficient-verified.png')});
      mode='ok';holdNext=true;await ask('대기 중지 테스트');
      await page.click('#chatStop');await done();
      assert.equal(await page.locator('#chatQuestion').inputValue(),'대기 중지 테스트');
      await waitText('#chatError','대기를 중지');
      await json(held,answer(requests.at(-1))).catch(()=>{});held=null;
      assert.equal(await page.locator('.chat-message.assistant').count(),4);
      await page.click('#chatNew');assert.equal(await page.locator('.chat-message').count(),0);
      assert.equal(await page.locator('#chatQuestion').inputValue(),'');
      // Topic selection creates isolated histories and sends the actual topic ID.
      await page.click('[data-mode="topic"]');await ready();await page.selectOption('#topic','scisci');await ready();
      await ask('토픽의 구조를 설명해 줘.');await done();
      assert.equal(requests.at(-1).scope.topic,'scisci');assert.deepEqual(requests.at(-1).history,[]);
      // Providers come from the server's list: all are shown, and one it declared unusable is not choosable.
      assert.deepEqual(await page.locator('#chatProvider option').evaluateAll(options=>options.map(o=>`${o.value}:${o.disabled}`)),
        ['local:false','codex:false','anthropic:true','google:false']);
      assert.equal(await page.inputValue('#chatProvider'),'local');
      await assert.rejects(page.selectOption('#chatProvider','anthropic'),()=>true,'An unavailable provider cannot be chosen');
      await page.selectOption('#chatProvider','google');
      await waitText('#chatAvailability','2 USD 이하');
      assert.match(await page.locator('#chatModel').textContent(),/클라우드 · Gemini · gemini-test/);
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-provider-verified.png')});
      await ask('클라우드 provider 선택 테스트');await done();
      assert.equal(requests.at(-1).provider,'google');
      // The browser names a provider, its published dials and nothing else: no path, model name or credential.
      assert.deepEqual(Object.keys(requests.at(-1)).sort(),['effort','history','max_output_tokens','provider','question','scope']);
      assert.equal(requests.at(-1).effort,'medium','Gemini ladder default');
      assert.equal(requests.at(-1).max_output_tokens,8192,'Gemini output default comes from the server');
      // The choice is this tab's preference and survives a reload.
      await page.reload();await ready();
      assert.equal(await page.inputValue('#chatProvider'),'google');
      assert.equal(await page.inputValue('#chatEffort'),'medium');
      assert.equal(await page.inputValue('#chatTokens'),'8192');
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
      // A provider without the output knob shows why, and is never sent one.
      await page.selectOption('#chatProvider','codex');
      assert.equal(await page.locator('#chatTokens').isVisible(),false);
      assert.equal(await page.locator('#chatTokensUnsupported').isVisible(),true,'The screen states the setting is not adjustable');
      assert.equal(await page.locator('#chatTokensUnsupported').getAttribute('title'),'설치된 Codex CLI는 답변의 최대 출력 토큰을 직접 지정하는 옵션을 제공하지 않습니다.');
      assert.equal(await page.inputValue('#chatEffort'),'medium','Codex ladder default');
      await ask('Codex 설정 테스트');await done();
      assert.deepEqual(Object.keys(requests.at(-1)).sort(),['effort','history','provider','question','scope']);
      assert.equal(requests.at(-1).effort,'medium');
      assert.equal(await page.locator('.chat-message.assistant .chat-message-settings').last().textContent(),
        '이 답변 설정 · 추론 보통','An answer without an output limit reports only the ladder');
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-settings-unavailable-verified.png')});
      // Dialed settings stay with the provider they were set for, across reloads.
      await page.selectOption('#chatProvider','local');
      assert.equal(await page.inputValue('#chatEffort'),'high');
      assert.equal(await page.inputValue('#chatTokens'),'8192');
      assert.equal(await page.locator('#chatTokensUnsupported').isVisible(),false,'A provider with the knob shows no refusal');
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
      await page.screenshot({path:path.join(__dirname,'chat-mock-verified.png'),fullPage:true});
      await page.setViewportSize({width:390,height:844});
      assert.equal(await page.locator('.right-sidebar').evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
      await page.locator('.right-sidebar').screenshot({path:path.join(__dirname,'chat-mobile-verified.png')});
      await page.click('#detailTab');assert.equal(await page.locator('#detail').isVisible(),true);
      await page.keyboard.press('ArrowLeft');assert.equal(await page.locator('#chatPanel').isVisible(),true);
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
