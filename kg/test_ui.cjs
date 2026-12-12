/* Run with Playwright available on NODE_PATH and KG_TEST_URL pointing to serve.py. */
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = process.env.KG_TEST_URL || 'http://127.0.0.1:8898';

(async () => {
  const browser = await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER || undefined});
  const page = await browser.newPage({viewport:{width:1512,height:982},deviceScaleFactor:1});
  const errors = [];
  page.on('pageerror', e=>errors.push(e.message));
  const ready = () => page.waitForFunction(()=>document.querySelector('#busy').hidden && document.querySelector('#displayStats').textContent.includes('노드'),{},{timeout:60000});
  try {
    await page.goto(base,{waitUntil:'domcontentloaded'});
    await ready();
    assert.match(await page.locator('#corpusStats').textContent(),/전체 논문/);
    assert.ok(await page.locator('#sphere').isVisible());
    const canvasVisible = await page.locator('#sphere').evaluate(canvas=>{
      const ctx=canvas.getContext('2d');const {data}=ctx.getImageData(0,0,canvas.width,canvas.height);
      let colored=0;for(let i=0;i<data.length;i+=4)if(data[i+3]>100 && Math.max(data[i],data[i+1],data[i+2])-Math.min(data[i],data[i+1],data[i+2])>40)colored++;
      return colored;
    });
    assert.ok(canvasVisible>100,'rendered graph has colored nodes');
    await page.click('#play');
    assert.equal(await page.locator('#play').getAttribute('aria-pressed'),'true');
    await page.click('#play');
    await page.click('[data-mode="geography"]');await ready();
    assert.match(await page.locator('#viewTitle').textContent(),/국가/);
    await page.fill('#q','KIST');
    await page.waitForSelector('[data-result]');
    await page.locator('[data-result]').first().click();await ready();
    assert.ok(await page.locator('#detail h2').textContent());
    assert.ok(await page.locator('#focusBar').isVisible());
    await page.click('[data-depth="2"]');await ready();
    await page.click('[data-view="2d"]');
    assert.ok(await page.locator('#graph canvas').count()>0,'2D WebGL renderer created');
    await page.click('[data-view="3d"]');
    await page.click('[data-mode="topic"]');await ready();
    const choices=await page.locator('#topic option').evaluateAll(options=>options.map(o=>o.value));
    assert.ok(choices.includes('ai4s') && choices.includes('scisci'));
    await page.selectOption('#topic','scisci');await ready();
    const sci=await page.locator('#viewStats').textContent();
    assert.match(await page.locator('#viewTitle').textContent(),/scisci/);
    await page.selectOption('#topic','ai4s');await ready();
    const ai=await page.locator('#viewStats').textContent();
    assert.notEqual(ai,sci,'topic switch changes underlying graph counts');
    await page.fill('#q','Agent');await page.waitForSelector('[data-result]');
    await page.locator('[data-result]').filter({has:page.locator('small',{hasText:/^논문$/})}).first().click();await ready();
    const review=page.locator('#detail a').filter({hasText:'논문 리뷰'});
    assert.equal(await review.count(),1,'selected paper offers local review');
    const response=await page.request.get(new URL(await review.getAttribute('href'),base).href);
    assert.equal(response.status(),200,'local paper review available');
    await page.screenshot({path:path.join(__dirname,'ui-verified.png'),fullPage:true});
    // Delay one view to exercise race handling while switching display modes.
    await page.route('**/views/*',async route=>{await new Promise(r=>setTimeout(r,350));await route.continue();});
    await page.click('[data-mode="geography"]');
    await page.click('[data-view="2d"]');
    await page.click('[data-mode="topic"]');
    await page.selectOption('#topic','scisci');await ready();
    assert.match(await page.locator('#viewTitle').textContent(),/scisci/);
    await page.click('#reload');await page.click('#reload');await ready();
    // Filter zero-node state is visible, recoverable and does not crash sphere.
    await page.locator('#kinds input').evaluateAll(inputs=>inputs.forEach(input=>{input.checked=false;input.dispatchEvent(new Event('change'));}));
    await ready();assert.ok(await page.locator('#empty').isVisible());
    await page.click('#emptyReset');await ready();
    assert.equal(await page.locator('#empty').isVisible(),false);
    assert.deepEqual(errors,[],'no uncaught browser errors');
    const result={overviewColorPixels:canvasVisible,ai4s:ai,scisci:sci,browserErrors:errors,passed:true};
    fs.writeFileSync(path.join(__dirname,'ui-test-result.json'),JSON.stringify(result,null,2));
    console.log(JSON.stringify(result,null,2));
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
