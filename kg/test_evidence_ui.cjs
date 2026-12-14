/* Local fixture only. Intercept every request, without starting a graph or model server. */
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');

const snapshot_id='fixture-snapshot';
const nodes=[
  {id:'n1',kind:'paper',label:'Alpha',slug:'001_A',date:'2024'},
  {id:'n2',kind:'paper',label:'Beta',slug:'002_B',date:'2025'},
  {id:'n3',kind:'institution',label:'Example Lab'},
  {id:'n4',kind:'method',label:'Gamma'},
];
const edges=[
  {source:'n1',target:'n2',relation:'related_paper',direction_status:'conflicting_directions'},
  {source:'n1',target:'n3',relation:'affiliated_with',confirmed:true},
  {source:'n2',target:'n3',relation:'affiliated_with',confirmed:false},
  {source:'n1',target:'n4',relation:'uses_method'},
];
const catalog={snapshot_id,paper_count:2,generated_at:'2025-06-01',topics:[],
  views:[{id:'overview',file:'views/overview.json',paper_count:2}]};
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER||undefined});
  try {
    const page=await browser.newPage({viewport:{width:1360,height:900}});
    page.setDefaultTimeout(5500);
    const errors=[];
    let stale=false;
    page.on('pageerror',err=>errors.push(err.message));
    await page.route('**/*',async route=>{
      const url=new URL(route.request().url()), name=url.pathname;
      if (url.origin!=='https://fixture.invalid') return route.abort();
      if (name==='/') {
        const html=fs.readFileSync(path.join(__dirname,'index.html'),'utf8').replace(/<script src="(?:chat|answers|reports|chat_files)\.js[^<]+<\/script>/g,'');
        return route.fulfill({contentType:'text/html',body:html});
      }
      if (/^\/(?:vendor\/)?[a-z0-9._-]+\.(js|css)$/i.test(name)) return route.fulfill({path:path.join(__dirname,name)});
      if (name==='/catalog.json') return route.fulfill({json:catalog});
      if (name==='/snapshot-status.json') return route.fulfill({json:{snapshot_id,status:'stale'}});
      if (name==='/views/overview.json') return route.fulfill({json:{metadata:{snapshot_id},nodes,edges}});
      if (name==='/api/kg/edges') {
        assert.equal(url.searchParams.get('snapshot_id'),snapshot_id);
        const details=edges.map(e=>({...e,provenance:['local'],reason:e.relation==='related_paper'?'unsafe direction':'<i>literal</i>',
          evidence:{quote:'source text',line:3}}));
        return route.fulfill({json:{snapshot_id:stale?'other':snapshot_id,edges:details}});
      }
      return route.abort();
    });
    await page.goto('https://fixture.invalid/');
    await page.waitForFunction(()=>window.PaperKG?.getContext().ready);
    assert.match(await page.textContent('#dataNotice'),/갱신 필요/);
    await page.click('[data-node=n1]');
    const detail=page.locator('.kg-evidence');
    const open=id=>page.click('[data-neighbor='+id+'] + .kg-evidence-button');
    await open('n2');
    await detail.getByText(/방향 보류/).waitFor();
    assert.doesNotMatch(await detail.textContent(),/unsafe direction|source text/);
    assert.equal(await detail.locator('a').count(),2);
    await open('n4');
    await detail.getByText('source text').waitFor();
    assert.equal(await detail.locator('i').count(),0);
    assert.match(await detail.textContent(),/local · 3행/);
    stale=true;
    await open('n4');
    await detail.getByText(/새로고침/).waitFor();
    assert.equal(await detail.locator('blockquote').count(),0);
    await page.getByText('경로 시작점 지정').click();
    await page.click('[data-neighbor=n2]');
    assert.match(await page.textContent('.kg-route'),/최단 경로 1단계/);
    await page.click('#filtersOpen');
    await page.fill('#graphFrom','2024');
    await page.focus('#rangeTo');
    await page.keyboard.press('Home');
    assert.equal(await page.inputValue('#graphTo'),'2024');
    await page.check('#graphTrust');
    await page.click('#graphFilter button');
    assert.match(await page.textContent('#graphFilterStatus'),/1편 · 2개 연결/);
    await page.click('#graphAnalysis summary');
    await page.locator('#graphSummary').getByText(/고유 논문 1편/).waitFor();
    const [download]=await Promise.all([page.waitForEvent('download'),page.click('#graphExport')]);
    const data=JSON.parse(fs.readFileSync(await download.path(),'utf8'));
    assert.equal(data.snapshot_id,snapshot_id);
    assert.deepEqual(data.nodes.map(n=>n.id).sort(),['n1','n3','n4']);
    await page.click('#reset');
    await page.keyboard.press('Escape');
    stale=false;
    await page.evaluate(()=>{
      const create=window.createSphereView;
      window.createSphereView=(canvas,host)=>{
        window.graphHost=host;
        return create(canvas,host);
      };
      const Sigma=window.Sigma;
      window.Sigma=class extends Sigma {
        constructor(...args) {super(...args);window.fixtureRenderer=this;}
      };
    });
    await page.click('[data-expand=overview]');
    await page.waitForFunction(()=>window.graphHost && document.querySelector('#busy').hidden);
    const edge=await page.evaluate(()=>{
      const graph=window.graphHost.graph();
      return graph.edges().find(id=>graph.getEdgeAttribute(id,'relation')==='uses_method');
    });
    await page.evaluate(key=>window.graphHost.clickEdge(key),edge);
    await detail.getByText('source text').waitFor();
    await page.click('#detailClose');
    await page.click('[data-view="2d"]');
    await page.waitForFunction(()=>window.fixtureRenderer);
    await page.evaluate(key=>window.fixtureRenderer.emit('clickEdge',{edge:key}),edge);
    await detail.getByText('source text').waitFor();
    assert.deepEqual(errors,[]);
    console.log('Evidence, stale responses, graph filters, path, JSON export and 3D/2D edge events passed.');
  } finally {await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
