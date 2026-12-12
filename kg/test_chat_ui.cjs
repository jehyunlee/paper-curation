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
  const answer=()=>({answer:'선택한 논문의 확인된 근거입니다. [G2]\n\n<script>window.__unsafe=true</script>',citations:[citation],provider:'local',model:'test-model'});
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
      return json(route,{available:!offline,default_provider:offline?null:'local',providers:[
        {id:'local',label:'Qwen3.8 Flash Next',model:'test-model',available:!offline,execution:'local',reason:offline?'로컬 모델 연결을 확인해 주세요.':undefined},
        {id:'codex',label:'Codex CLI',model:'gpt-test',available:!offline,execution:'installed-cli',reason:offline?'Codex CLI에서 먼저 로그인해 주세요.':undefined},
        {id:'anthropic',label:'Claude',model:'claude-test',available:false,execution:'cloud-api',reason:'선택한 모델의 서버 인증 정보가 없습니다.'},
        {id:'google',label:'Gemini',model:'gemini-test',available:!offline,execution:'cloud-api',cost:{cap_usd:2,rates_source:'https://example.invalid/pricing'},reason:offline?'선택한 모델의 서버 인증 정보가 없습니다.':undefined},
      ]});
    }
    if (url.pathname==='/api/chat' && request.method()==='POST') {
      requests.push(request.postDataJSON());
      if (holdNext) {holdNext=false;held=route;return;}
      if (mode==='error') return json(route,{error:'모델 응답에 실패했습니다. 잠시 후 다시 시도해 주세요.'},502);
      if (mode==='insufficient') return json(route,{answer:'현재 그래프에서 답할 근거가 충분하지 않습니다.',citations:[],status:'insufficient-data'});
      return json(route,answer());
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
  const done=()=>page.waitForFunction(()=>document.querySelector('#chatPending').hidden,null,{timeout:180000});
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
      await ask('이 그래프에 논문이 몇 편 있는지 한 문장으로 답해 줘.');await done();
      assert.equal(await page.locator('#chatError').isVisible(),false,await page.locator('#chatError').textContent());
      const content=await page.locator('.chat-message.assistant .chat-text').textContent();
      assert.match(content,/8/,'Live answer must agree with selected graph count');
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
      assert.equal(await page.locator('#chatQuestion').isDisabled(),true);
      await json(held,answer());held=null;await done();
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
      await json(held,answer());held=null;await done();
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
      await json(held,answer()).catch(()=>{});held=null;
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
      // The browser names a provider and nothing else: no path, model name, credential or invented limit.
      assert.deepEqual(Object.keys(requests.at(-1)).sort(),['history','provider','question','scope']);
      // The choice is this tab's preference and survives a reload.
      await page.reload();await ready();
      assert.equal(await page.inputValue('#chatProvider'),'google');
      await page.selectOption('#chatProvider','local');
      await waitText('#chatAvailability','현재 페이지에서만 유지');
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
