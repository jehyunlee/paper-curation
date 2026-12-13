/* Exercise the downloadable offline document and all diagram modes without any AI calls. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const {pathToFileURL}=require('node:url');
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER||undefined});
  const context=await browser.newContext({viewport:{width:360,height:830}});
  const page=await context.newPage();
  const errors=[],requests=[];
  const setting=fs.readFileSync(path.join(__dirname,'index.html'),'utf8').match(/<select id="chatFigure"[^>]*>[\s\S]*?<\/select>/)[0];
  page.on('pageerror',e=>errors.push(e.message));
  try {
    await context.route('http://localhost/**',async route=>{
      const request=route.request(), url=new URL(request.url());
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:
        '<!doctype html><meta charset="UTF-8"><link id="answerStyles" rel="stylesheet" href="answers.css">'+setting+'<main></main><script src="answers.js"></script>'});
      if(['/answers.js','/answers.css'].includes(url.pathname))return route.fulfill({path:path.join(__dirname,url.pathname.slice(1))});
      if(url.pathname==='/papers/a/figures/fig1.png')return route.fulfill({contentType:'image/png',
        body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+sLZkAAAAASUVORK5CYII=','base64')});
      if(url.pathname==='/papers/a/figures/missing.png')return route.fulfill({status:404,body:''});
      const data=request.postDataJSON();
      requests.push(data);
      if(url.pathname==='/api/answers/hwpx'){
        assert.ok(data.images.every(i=>i.png.startsWith('iVBORw0KGgo')));
        return route.fulfill({contentType:'application/hwp+zip',body:'document'});
      }
      assert.equal(url.pathname,'/api/answers/figure');
      return route.fulfill({contentType:'application/json',body:JSON.stringify({provider:'Claude',mime:'image/svg+xml',
        content:Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="180"><text x="30" y="40">연구 개요</text></svg>').toString('base64')})});
    });
    await page.goto('http://localhost/');
    assert.equal(await page.inputValue('#chatFigure'),'offline');
    await page.evaluate(()=>localStorage.setItem('paperKG.figureMode','unknown'));
    await page.reload();
    assert.equal(await page.inputValue('#chatFigure'),'offline');
    await page.selectOption('#chatFigure','banana');
    await page.reload();
    assert.equal(await page.inputValue('#chatFigure'),'banana');
    await page.selectOption('#chatFigure','offline');
    await page.evaluate(()=>{
      const long='서로 다른 실험 환경에서 얻은 관측값과 모델의 예측을 비교해 평균 상대 개선율이 25.2%임을 확인함';
      const refs=['G1'], edges=[{a:long,b:'가설',refs},{a:'가설',b:'검증 결과',refs}];
      const view={title:'나란히 비교',columns:['비교 기준','방법 A','방법 B'],
        rows:[{cells:['검증',long+'\n재현 여부는 확인되지 않음','실험'],refs}],figures:[
          {kind:'directed',title:'인과',edges},{kind:'undirected',title:'관련',edges},
          {kind:'timeline',title:'연구 흐름',events:[{label:long,date:'2023',refs},{label:'새 연구',date:'2025-01',refs}]}]};
      document.querySelector('main').append(window.KGAnswers.mount({view,question:'연구 비교',answerId:'test',
        citations:[{id:'G1',label:'논문',excerpt:'다시 보기',kind:'paper',reviewURL:'http://localhost/papers/a/index.html',
          pdf_key:'ABC23456',has_text:true,bibliography:{title:'논문 제목',text:'A. Kim, 논문 제목 (2026).',url:'https://doi.org/10.1234/a'},
          figures:[{url:'/papers/a/figures/fig1.png',caption:'그림 설명',size:68},
                   {url:'/papers/a/figures/missing.png',caption:'누락된 그림',size:70},
                   {url:'https://example.org/figures/fig1.png',caption:'외부 그림',size:68}]}],
        corpus:[{label:'다른 연구',reviewURL:'http://localhost/papers/b/index.html',has_text:true,pdf_key:'../../bad'}],
        web:{message:'추가 검색',items:[{id:'W1',url:'https://example.org/page',label:'외부 참고',excerpt:'웹 자료'}]},
        content:'**결론**\n<script>alert(1)</script> [G1]'}));
    });
    assert.deepEqual(requests,[]);
    assert.equal(await page.locator('.directed polygon').count(),2);
    assert.equal(await page.locator('.undirected polygon').count(),0);
    assert.equal(await page.locator('.timeline g').count(),2);
    assert.equal(await page.locator('table tbody td').count(),2);
    const lead=page.locator('tbody td').first().locator('span').first();
    assert.match(await lead.innerText(),/25\.2%임을 확인함$/);
    assert.ok(await lead.evaluate(el=>el.scrollHeight<=el.clientHeight+1));
    assert.equal(await page.locator('tbody td span+span').isVisible(),false);
    await page.click('.answer-more');
    assert.equal(await page.locator('tbody td span+span').innerText(),'재현 여부는 확인되지 않음');
    for(const selector of ['.timeline','.directed','.undirected']){
      const label=await page.locator(selector+' svg g').first().locator('text').allTextContents();
      assert.match(label.join(''),/25\.2%임을\s*확인함/);
      assert.doesNotMatch(label.join(''),/…|\.{3}/);
    }
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.click('.answer-expand');await page.waitForSelector('dialog[open]');
    assert.equal(await page.locator('dialog script').count(),0);
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('.answer-online').isVisible(),false);
    await page.selectOption('#chatFigure','banana');
    await page.click('.answer-online summary');
    assert.match(await page.locator('.answer-request').innerText(),/GPT Image/);
    await page.selectOption('#chatFigure','claude');
    assert.equal(await page.locator('.answer-online').evaluate(el=>el.open),false);
    await context.setOffline(true);
    await page.waitForFunction(()=>document.querySelector('.answer-request button').disabled);
    assert.deepEqual(requests,[]);
    await context.setOffline(false);
    await page.waitForFunction(()=>!document.querySelector('.answer-request button').disabled);
    await page.click('.answer-online summary');
    assert.match(await page.locator('.answer-request').innerText(),/Claude SVG/);
    assert.doesNotMatch(await page.locator('.answer-request').innerText(),/GPT Image/);
    assert.deepEqual(requests,[]);
    await page.click('.answer-online button');
    await page.waitForSelector('.online img');
    assert.deepEqual(requests,[{answer_id:'test',engine:'claude',allow_online:true}]);
    await page.selectOption('#chatFigure','offline');
    await page.click('.answer-online summary');
    assert.equal(await page.locator('.answer-request button').isVisible(),false);
    assert.equal(await page.locator('.answer-online a').isVisible(),true);
    const grab=async selector=>{
      const event=page.waitForEvent('download');
      await page.click(selector);
      return event;
    };
    const h=await grab('.answer-hwpx');
    assert.match(h.suggestedFilename(),/\.hwpx$/);
    assert.equal(requests[1].images.length,4);
    const download=await grab('.answer-html');
    const tmp=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'kg-view-'));
    try{
      const file=path.join(tmp,'answer.html');
      await download.saveAs(file);
      await context.setOffline(true);
      await page.goto(pathToFileURL(file).href);
      assert.equal(await page.evaluate(()=>document.characterSet),'UTF-8');
      assert.equal(await page.locator('h1').innerText(),'연구 비교');
      assert.equal(await page.locator('script').count(),0);
      assert.equal(await page.locator('svg').count(),3);
      assert.equal(await page.locator('table').count(),1);
      assert.match(await page.locator('tbody').innerText(),/재현 여부는 확인되지 않음/);
      assert.doesNotMatch(await page.locator('article').innerText(),/…|\.{3}/);
      assert.equal(await page.locator('a[href="#ref-G1"]').count(),2);
      assert.equal(await page.locator('#ref-G1 .paper-title').getAttribute('href'),'http://localhost/papers/a/index.html');
      assert.equal(await page.locator('#ref-G1 .paper-pdf').getAttribute('href'),'zotero://open-pdf/library/items/ABC23456');
      assert.equal(await page.locator('#ref-G1 .paper-public').getAttribute('href'),'https://doi.org/10.1234/a');
      assert.equal(await page.locator('.landscape-list .paper-pdf').count(),0);
      assert.equal(await page.locator('.landscape-list .paper-text').getAttribute('href'),'http://localhost/papers/b/text.md');
      assert.equal(await page.locator('.review-figure').count(),1);
      assert.equal(await page.locator('.review-figure img').evaluate(img=>img.naturalWidth),1);
      assert.match(await page.locator('.review-figure img').getAttribute('src'),/^data:image\/png;base64,/);
      assert.match(await page.locator('.review-figure figcaption').innerText(),/그림 설명/);
      assert.equal(await page.locator('.answer-web a').getAttribute('href'),'https://example.org/page');
      assert.equal(await page.locator('.online img').evaluate(img=>img.naturalWidth),400);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      assert.deepEqual(errors,[]);
    }finally{fs.rmSync(tmp,{recursive:true,force:true});}
    console.log('Answer diagrams, mobile layout, consent, SVG to PNG, HTML offline and HWPX request passed.');
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
