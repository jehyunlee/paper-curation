/* NODE_PATH must expose Playwright. All mutations are mocked, including in live mode. */
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const base = process.env.KG_TEST_URL || 'http://127.0.0.1:8898';
const live = process.argv.includes('--live-readonly');
const clone = value => JSON.parse(JSON.stringify(value));
const job = (id, state, question) => ({id,state,question,depth:'standard',web:true,generate_images:false,started:'2026-12-12T10:30:00',log:'자료를 확인하고 있습니다.'});
const report = {dir:'test-report',title:'검증용 보고서',question:'검증 질문',date:'2026-12-12',depth:'standard',web:true,pages:{body:15,references:3},references:12,seconds:120,review:{approved_at:null,items:2},graph:{state:'none'},figures:{count:1,warnings:1,warning_details:['그림 수집 경고 <img src=x onerror=alert(1)>']}};

(async () => {
  const browser = await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER || undefined});
  const context = await browser.newContext({viewport:{width:1512,height:982},deviceScaleFactor:1});
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const posts = [];
  let data = {jobs:[job('running-1','running','기존 진행 작업'),job('failed-1','failed','기존 실패 작업 <img src=x onerror=alert(1)>')],reports:[clone(report)],examples:{examples:[{name:'예시.hwpx'}],unreadable:[],writing_guide:{status:'ready'}},errors:[]};
  let disconnected = false, holdNextGet = false, heldGet = null, approvalRejected = true, abortPost = false;
  const json = (route, body, status=200) => route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  await context.route('**/api/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (live) {
      if (request.method() !== 'GET') { posts.push({blocked:request.method(),url:url.pathname}); return route.abort('blockedbyclient'); }
      return route.continue();
    }
    if (request.method() === 'GET' && url.pathname === '/api/research') {
      if (holdNextGet) { holdNextGet=false; heldGet={route,body:clone(data)}; return; }
      if (disconnected) return json(route,{error:'AI4S 보고서 서버에 연결할 수 없습니다. AI4S를 실행한 뒤 다시 확인해 주세요.'},502);
      return json(route, data);
    }
    // The chat panel reads its provider catalog when the page loads. It stays read-only here,
    // and an unavailable catalog keeps this report test independent of any running model.
    if (request.method() === 'GET' && url.pathname === '/api/chat/config') {
      return json(route, {available:false, default_provider:null, providers:[]});
    }
    if (request.method() === 'POST') {
      const body = request.postDataJSON(); posts.push({url:url.pathname,body});
      if (abortPost) { abortPost=false; return route.abort('failed'); }
      if (url.pathname === '/api/research') {
        const accepted = {...job('new-job','running',body.question),...body};
        data.jobs.unshift(accepted);
        return json(route,accepted,201);
      }
      if (url.pathname === '/api/research/delete') {
        assert.equal(body.id,'failed-1');
        data.jobs=data.jobs.filter(j=>j.id!==body.id);
        return json(route,{deleted:body.id});
      }
      if (url.pathname === '/api/research/approve') {
        assert.equal(body.dir,'test-report');
        if (approvalRejected) return json(route,{error:'첫 페이지에 검토 전 안내가 남아 있습니다.'},400);
        data.reports[0].review.approved_at='2026-12-12T10:35:00';
        data.reports[0].graph={state:'running',running:true,step:'queued'};
        return json(route,{revision:{imported:true},graph:data.reports[0].graph});
      }
    }
    throw new Error(`Unexpected API request: ${request.method()} ${url.pathname}`);
  });
  const refresh = async () => {
    await page.waitForFunction(()=>!document.querySelector('#researchRefresh').disabled);
    const received=page.waitForResponse(response=>response.url()===`${base}/api/research` && response.request().method()==='GET');
    await page.click('#researchRefresh'); await received;
    await page.waitForFunction(()=>!document.querySelector('#researchRefresh').disabled);
  };
  const waitText = (selector,text) => page.waitForFunction(({selector,text})=>document.querySelector(selector).textContent.includes(text),{selector,text});
  try {
    await page.goto(base,{waitUntil:'domcontentloaded'});
    await page.click('#researchOpen');
    await page.waitForFunction(()=>!document.querySelector('#rstart').disabled);
    assert.equal(await page.locator('#research').getAttribute('open'),'');
    assert.match(await page.locator('.report-sources').textContent(),/현재 토픽·검색 필터는 보고서의 자료 범위를 제한하지 않습니다/);
    assert.match(await page.locator('.report-note').textContent(),/AI4S 지식그래프/);
    if (live) {
      assert.match(await page.locator('#rexampleSummary').textContent(),/예시 보고서 \d+건 · 저장된 작성 지침 적용/);
      assert.ok(await page.locator('#rreports .t').count()>0);
      const link=await page.locator('#rreports a').filter({hasText:'HWPX 내려받기'}).first().getAttribute('href');
      const response=await context.request.get(base+link);
      assert.equal(response.status(),200);
      assert.match(response.headers()['content-type'],/hwp|zip/);
      assert.match(response.headers()['content-disposition'],/attachment/);
      assert.ok((await response.body()).length>1000);
      await page.locator('#research').screenshot({path:path.join(__dirname,'reports-live-verified.png')});
      assert.equal(posts.length,0,'Live verification must perform zero mutations');
    } else {
      await waitText('#rjobs','기존 진행 작업');
      assert.equal(await page.locator('#rjobs img').count(),0,'Stored text must not execute HTML');
      assert.equal(await page.locator('#rreports img').count(),0);
      assert.match(await page.locator('#rexampleSummary').textContent(),/예시 보고서 1건/);
      assert.equal(await page.locator('#rimages').isChecked(),false);
      assert.equal(await page.locator('#rweb').isChecked(),true);
      await page.fill('#rq','보고서 UI 테스트');
      await page.selectOption('#rdepth','quick');
      await page.uncheck('#rweb'); await page.check('#rimages');
      // Hold a stale GET across the accepted POST; its response must not erase the job.
      holdNextGet=true;
      await page.click('#researchRefresh');
      await page.waitForFunction(()=>document.querySelector('#researchRefresh').disabled);
      await page.evaluate(()=>{document.querySelector('#researchForm').requestSubmit();document.querySelector('#researchForm').requestSubmit();});
      await waitText('#rmsg','접수했습니다');
      assert.equal(posts.length,1,'Double submit must send only one request');
      assert.deepEqual(posts[0].body,{question:'보고서 UI 테스트',depth:'quick',web:false,generate_images:true});
      assert.ok(heldGet,'Refresh request was held');
      await json(heldGet.route,heldGet.body); heldGet=null;
      await page.waitForFunction(()=>!document.querySelector('#researchRefresh').disabled);
      await waitText('#rjobs','보고서 UI 테스트');
      await page.click('#researchClose');
      assert.equal(await page.locator('#research').isVisible(),false);
      assert.match(await page.locator('#researchActivity').textContent(),/진행 2/);
      await page.click('#researchOpen'); await refresh();
      await page.locator('[data-delete-job="failed-1"]').click();
      await page.waitForSelector('[data-delete-job="failed-1"]',{state:'detached'});
      assert.equal(posts.filter(p=>p.url.endsWith('/delete')).length,1);
      await page.locator('.approve').click();
      await waitText('#rreports','검토 전 안내가 남아');
      assert.equal(await page.locator('#rreports .state.done').count(),0);
      // A failed status read must disable cached approval and start actions, without erasing jobs.
      disconnected=true; await refresh();
      assert.equal(await page.locator('#rstart').isDisabled(),true);
      assert.equal(await page.locator('.approve').isDisabled(),true);
      assert.equal(await page.locator('#rstatus > .warn').isVisible(),true);
      await waitText('#rjobs','보고서 UI 테스트');
      disconnected=false; await refresh();
      assert.equal(await page.locator('.approve').isDisabled(),false);
      data.errors=[{section:'reports',dir:'test-report',message:'검토 상태를 확인할 수 없습니다'}];
      await refresh();
      assert.equal(await page.locator('.approve').count(),0);
      await waitText('#rjobs','기존 진행 작업');
      data.errors=[]; await refresh();
      // Job-list errors cannot hide healthy reports; they block new submissions.
      const healthyJobs=data.jobs; data.jobs=[null]; await refresh();
      assert.equal(await page.locator('#rstart').isDisabled(),true);
      assert.ok(await page.locator('#rreports .t').count());
      data.jobs=healthyJobs; await refresh();
      approvalRejected=false;
      await page.locator('.approve').click();
      await waitText('#rreports','AI4S 그래프 반영 중');
      assert.ok(await page.locator('#rreports .state.done').count());
      assert.equal(await page.locator('.approve').count(),0);
      abortPost=true;
      await page.fill('#rq','응답 확인 실패 검증');
      await page.click('#rstart');
      await waitText('#rmsg','중복 실행을 피하려면');
      assert.equal(await page.locator('#rq').inputValue(),'응답 확인 실패 검증');
      assert.equal(posts.filter(p=>p.url==='/api/research').length,2,'Failed mutation must not auto retry');
      await page.locator('#research').screenshot({path:path.join(__dirname,'reports-mock-verified.png')});
      await page.setViewportSize({width:390,height:844});
      await page.evaluate(()=>document.querySelector('#research').scrollTop=0);
      assert.equal(await page.locator('#research').evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
      await page.locator('#research').screenshot({path:path.join(__dirname,'reports-mobile-verified.png')});
      await page.keyboard.press('Escape');
      assert.equal(await page.locator('#research').isVisible(),false);
    }
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({mode:live?'live-readonly':'mock',passed:true,postRequests:posts.length,browserErrors:errors}));
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
