/* Offline browser test: all assets are local and no request reaches a server. */
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');

(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.KG_TEST_BROWSER || undefined});
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(6000);
    const errors=[], starts=[];
    let version='initial', peer={state:'none'};
    page.on('pageerror', error=>errors.push(error.message));
    await page.route('**/*', route=>{
      const request=route.request(), url=new URL(request.url());
      const name=url.pathname.slice(1) || 'index.html';
      if (url.origin!=='http://localhost') return route.abort();
      if (/^(?:vendor\/)?[\w.-]+\.(?:css|js|html)$/.test(name)) {
        return route.fulfill({path:path.join(__dirname, name)});
      }
      if (name==='api/kg/peer') {
        if (request.method()==='POST') {
          starts.push(request.postDataJSON());
          peer={state:'queued'};
          return route.fulfill({status:202,json:peer});
        }
        return route.fulfill({json:peer});
      }
      const data={
        'api/chat/config':{providers:[]},
        'catalog.json':{snapshot_id:version, topics:[], views:[{id:'overview',file:'overview.json'}],
          paper_count:6836, generated_at:'2026-12-17T10:35:00'},
        'overview.json':{metadata:{snapshot_id:version}, nodes:[], edges:[]},
        'snapshot-status.json':{status:'fresh',snapshot_id:version},
      };
      return data[name] ? route.fulfill({json:data[name]}) : route.abort();
    });
    await page.goto('http://localhost/');
    await page.waitForFunction(()=>window.PaperKG?.getContext().ready && !document.querySelector('#peerStart').disabled);
    const refresh=()=>page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
    const button=page.locator('#peerStart'), status=page.locator('#peerStatus');
    for(const width of [1440,1201,1024,851,390]) {
      await page.setViewportSize({width,height:900});
      assert.ok(await button.isVisible());
      assert.ok(await page.locator('.top').evaluate(el=>el.scrollWidth<=el.clientWidth), 'header overflow at '+width);
    }
    assert.deepEqual(starts, []);
    await page.fill('#chatQuestion','지우면 안 되는 초안');
    await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'),button.click()]);
    await status.getByText(/시작 준비/).waitFor();
    await page.waitForFunction(()=>document.querySelector('#peerStart').disabled);
    assert.deepEqual(starts,[{}]);
    peer={state:'running',step:'reviews'};
    await refresh();
    await status.getByText(/리뷰와 색인/).waitFor();
    version='after-sync';
    peer={state:'done',finished:'2026-12-17T11:00:00',
          reviews:{total:6836,to_primary:55,to_replica:1,deleted:2,conflicts:0}};
    await refresh();
    await status.getByText(/6,836편.*맥미니로 55편.*맥북으로 1편.*삭제 2편/).waitFor();
    await page.locator('#snapshotNotice').waitFor();
    assert.equal(await page.inputValue('#chatQuestion'),'지우면 안 되는 초안');
    assert.equal(await page.evaluate(()=>PaperKG.getContext().snapshot_id),'initial');
    assert.ok(await button.isEnabled());
    peer={state:'running',step:'waiting',reverse:true};
    await refresh();
    await status.getByText(/맥북 응답 대기/).waitFor();
    peer={state:'running',step:'database',reverse:true};
    await refresh();
    await status.getByText(/그래프 데이터 반영/).waitFor();
    peer={state:'failed',error:'연결을 확인해 주세요.'};
    await refresh();
    await status.getByText(/동기화 실패.*연결/).waitFor();
    assert.ok(await button.isEnabled());
    await page.fill('#chatQuestion','');
    await page.locator('#chatQuestion').blur();
    peer={state:'done',finished:'2026-12-17T11:02:00',reviews:{state:'skipped'}};
    await refresh();
    await status.getByText(/리뷰 동기화는 건너뛰었습니다/).waitFor();
    await page.waitForFunction(()=>PaperKG.getContext().snapshot_id==='after-sync');
    assert.ok(await page.locator('#snapshotNotice').isHidden());
    assert.equal(starts.length,1);
    assert.deepEqual(errors,[]);
    console.log('Peer sync UI: protected draft, refresh notice, progress, counts, failed retry and header widths passed.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
