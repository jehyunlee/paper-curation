/* Exercise the downloadable offline document and all diagram modes without any AI calls. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const zlib=require('node:zlib');
const {pathToFileURL}=require('node:url');
function testPng(width,height) {
  function crc32(buffer) {
    let crc=0xffffffff;
    for(const byte of buffer){crc^=byte;for(let bit=0;bit<8;bit++)crc=(crc>>>1)^(crc&1?0xedb88320:0);}
    return (crc^0xffffffff)>>>0;
  }
  function chunk(type,data) {
    const name=Buffer.from(type),size=Buffer.alloc(4),checksum=Buffer.alloc(4),body=Buffer.concat([name,data]);
    size.writeUInt32BE(data.length);checksum.writeUInt32BE(crc32(body));
    return Buffer.concat([size,body,checksum]);
  }
  const header=Buffer.alloc(13);header.writeUInt32BE(width,0);header.writeUInt32BE(height,4);
  header[8]=8;header[9]=6;
  const pixels=Buffer.alloc(height*(1+width*4));
  for(let y=0;y<height;y++)for(let x=0;x<width;x++){
    const at=y*(1+width*4)+1+x*4;pixels[at]=40;pixels[at+1]=120;pixels[at+2]=100;pixels[at+3]=255;
  }
  return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',header),
    chunk('IDAT',zlib.deflateSync(pixels)),chunk('IEND',Buffer.alloc(0))]);
}
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER||undefined});
  const context=await browser.newContext({viewport:{width:360,height:830}});
  const page=await context.newPage();
  const errors=[],requests=[],chatRequests=[],planRequests=[];
  const portraitPng=testPng(12,36);
  const setting=fs.readFileSync(path.join(__dirname,'index.html'),'utf8').match(/<select id="chatFigure"[^>]*>[\s\S]*?<\/select>/)[0];
  const chatOutline=(prefix,ref)=>Object.fromEntries([
    ['overview','개관'],['motivation','동기'],['approach','접근'],['result','결과'],['limit','한계']
  ].map(([key,label])=>[key,[{text:`${prefix} ${label} claim.`,refs:[ref]}]]));
  const chatView={title:'Synthetic chat landscape',columns:['연구 흐름','논문 수와 비중','세부 방법','설명'],rows:[
    {cells:['Synthetic Chat Alpha','2편 (66.7%)','Method A','Chat row description A.'],refs:['G2']},
    {cells:['Synthetic Chat Alpha','2편 (66.7%)','Method B','Chat row description B.'],refs:['G2']},
    {cells:['Synthetic Chat Beta','1편 (33.3%)','Method C','Chat row description C.'],refs:['G3']},
    {cells:['Synthetic Chat Beta','1편 (33.3%)','Method D','Chat row description D.'],refs:['G3']}
  ],figures:[{kind:'mindmap',title:'Synthetic chat flow chart',root:'Synthetic field',count:3,nodes:[
    {name:'Synthetic Chat Alpha',task:'Method A',count:2,refs:['G2'],representative:'G2'},
    {name:'Synthetic Chat Beta',task:'Method C',count:1,refs:['G3'],representative:'G3'}
  ]}],landscape:{scope:'Synthetic chat scope.',sections:[
    {title:'Synthetic Chat Alpha',count:2,branches:[{text:'Chat branch Alpha.',note:'Chat nested note.',refs:['G2']}],
      outline:chatOutline('Chat Alpha','G2'),example:{ref:'G2',title:'Chat Paper Alpha',text:'Chat representative Alpha.',
        contribution:'Chat contribution Alpha.',originality:'Chat originality Alpha.'},representative:'G2'},
    {title:'Synthetic Chat Beta',count:1,branches:[{text:'Chat branch Beta.',refs:['G3']}],
      overview:'Legacy chat overview.',overview_refs:['G3'],comparison:'Legacy chat comparison.',
      example:{ref:'G3',title:'Chat Paper Beta',text:'Chat representative Beta.'},representative:'G3'}
  ]}};
  const verification='근거가 확인된 3개 문단을 담고 수치가 일치하지 않는 1개 문단은 제외했습니다. <b>확인</b> [G2]';
  const chatResponse={answer:'Synthetic answer [G2]',citations:[
    {id:'G1',kind:'scope',label:'Synthetic scope'},
    {id:'G2',kind:'paper',label:'Chat Paper Alpha',url:'http://localhost/papers/a/index.html',group:'Synthetic Chat Alpha',representative:true},
    {id:'G3',kind:'paper',label:'Chat Paper Beta',url:'http://localhost/papers/a/index.html',group:'Synthetic Chat Beta'}
  ],provider:'local',model:'synthetic',settings:{unverified_claims:1,max_output_tokens:4096},
    presentation:{...chatView,verification_notice:verification},
    context:{evidence_quality:{excluded_claims:1,cited_papers:2,excerpt_papers:2},corpus:[
    {node_id:'n2',label:'Chat Paper Alpha',kind:'paper',group:'Synthetic Chat Alpha',note:'DO NOT RENDER MEMO CATALOGUE'},
    {node_id:'n3',label:'Chat Paper Beta',kind:'paper',group:'Synthetic Chat Beta',note:'DO NOT RENDER MEMO CATALOGUE'}
  ]}};
  const chatHarness=`<!doctype html><meta charset="utf-8"><link id="answerStyles" rel="stylesheet" href="/answers.css">
    <select id="chatFigure"><option value="offline">Offline</option></select><select id="topic"></select>
    <p id="chatModel"></p><p id="chatAvailability"></p><p id="chatScope"></p><p id="chatSelectedLabel"></p>
    <div id="chatSelection"><button id="chatSelectedInfo" type="button"></button></div><button id="chatUseView" type="button"></button>
    <div id="chatMessages"></div><div id="chatPending"><span></span><span></span><button id="chatStop"></button></div>
    <p id="chatError"></p><button id="chatNew" type="button"></button><button id="chatReconnect" type="button"></button>
    <form id="chatForm"><button id="chatTopicButton" type="button"></button><input id="chatWebSearch" type="checkbox">
      <p id="chatWebNote"></p><div id="chatTopics"></div><textarea id="chatQuestion"></textarea><button id="chatSend" type="submit"></button>
      <select id="chatProvider"></select><select id="chatEffort"></select><input id="chatTokens" type="range">
      <output id="chatTokensValue"></output><div id="chatTokenSetting"></div><div id="chatDials"></div></form>
    <script>window.PaperKG={getContext:()=>({mode:'overview',topic:null,ready:true,label:'Synthetic graph'}),
      displayReferences(){},reveal:async()=>true};window.KGChatFiles={init:()=>({setContext(){},setDisabled(){},busy(){return false},
      blocked(){return false},hasFiles(){return false},hide(){},clear(){},suggest(){},keydown(){return false},
      prepare:async question=>({question,names:[],ids:[]})})};</script>
    <script src="/answers.js"></script><script src="/chat.js"></script>`;
  page.on('pageerror',e=>errors.push(e.message));
  try {
    await context.route('http://localhost/**',async route=>{
      const request=route.request(), url=new URL(request.url());
      if(url.pathname==='/chat')return route.fulfill({contentType:'text/html',body:chatHarness});
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:
        '<!doctype html><meta charset="UTF-8"><link id="answerStyles" rel="stylesheet" href="answers.css">'+setting+'<main></main><script src="answers.js"></script>'});
      if(['/answers.js','/answers.css','/chat.js'].includes(url.pathname))return route.fulfill({path:path.join(__dirname,url.pathname.slice(1))});
      if(url.pathname==='/api/chat/config')return route.fulfill({contentType:'application/json',body:JSON.stringify({available:true,
        default_provider:'local',providers:[{id:'local',label:'Synthetic local model',model:'synthetic',available:true,execution:'local',settings:{}}]})});
      if(url.pathname==='/api/chat/plan'){
        const data=request.postDataJSON();planRequests.push(data);
        return route.fulfill({contentType:'application/json',body:JSON.stringify({plan_id:'p'.repeat(32),status:'planned',provider:'local',
          plan:{source:'procedure',route:'research-landscape',title:'연구 동향 보고서',goal:'Synthetic 연구를 주된 방법론에 따라 흐름별로 정리',
            method:'',scope:'대상 논문 4편을 검토.',queries:[],groups:['예측 2편 · 상세 2편','설계 2편'],checks:[],
            outline:[{heading:'분석 범위',focus:'대상 논문 수'},{heading:'흐름별 분석',focus:'흐름마다 설명'}]}})});
      }
      if(url.pathname==='/api/chat'){
        const {plan_id:id,...data}=request.postDataJSON();chatRequests.push(data);
        assert.equal(id,'p'.repeat(32));
        assert.deepEqual(data,planRequests.at(-1));
        assert.equal(data.question,'Synthetic landscape UI question');
        return route.fulfill({contentType:'application/json',body:JSON.stringify(chatResponse)});
      }
      if(url.pathname==='/papers/a/figures/fig1.png')return route.fulfill({contentType:'image/png',
        body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+sLZkAAAAASUVORK5CYII=','base64')});
      if(url.pathname==='/papers/a/figures/portrait.png')return route.fulfill({contentType:'image/png',body:portraitPng});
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
    await page.evaluate(portraitSize=>{
      const long='서로 다른 실험 환경에서 얻은 관측값과 모델의 예측을 비교해 평균 상대 개선율이 25.2%임을 확인함';
      const term='신경망기반고해상도시공간예측시스템의 성능 검증';
      const refs=['G1'], edges=[{a:long,b:'가설',refs},{a:'가설',b:term,refs}];
      const events=['2024-02-28','2024-03-10','2024-02','2024-03-01','2024-03-20',
        '2024-03-20','2024-03-21','2024-03-16','2024-03-13','2024-03-17']
        .map((date,i)=>({date,label:[long,term,'Co-Scientist와 ScientistTwo의 비교'][i]||'연구 '+i,refs}));
      const view={title:'나란히 비교',report_title:'NeurIPS 2026 전후 소재 분야 AI 연구의 변화',columns:['비교 기준','방법 A','방법 B'],
        rows:[{cells:['검증',long+'\n재현 여부는 확인되지 않음','실험'],refs}],figures:[
          {kind:'directed',title:'인과',edges},{kind:'undirected',title:'관련',edges},
          {kind:'timeline',title:'연구 흐름',events}]};
      const ending='**시사점**\n공통 과제는 외부 검증 [G1]';
      view.insights={ending,items:[{label:'전체 흐름',summary:'외부 검증의 필요성',detail:'공통 과제는 외부 검증',refs}]};
      document.querySelector('main').append(window.KGAnswers.mount({view,question:'소재 분야만 한정해서 정리해봐',answerId:'test',
        citations:[{id:'G1',label:'논문',excerpt:'다시 보기',kind:'paper',reviewURL:'http://localhost/papers/a/index.html',
          pdf_key:'ABC23456',has_text:true,bibliography:{title:'논문 제목',text:'A. Kim, 논문 제목 (2026).',url:'https://doi.org/10.1234/a'},
          figures:[{url:'/papers/a/figures/fig1.png',caption:'그림 설명',size:68},
                   {url:'/papers/a/figures/missing.png',caption:'누락된 그림',size:70},
                   {url:'https://example.org/figures/fig1.png',caption:'외부 그림',size:68}]}],
        corpus:[{label:'다른 연구',reviewURL:'http://localhost/papers/b/index.html',has_text:true,pdf_key:'../../bad'}],
        web:{message:'추가 검색',items:[{id:'W1',url:'https://example.org/page',label:'외부 참고',excerpt:'웹 자료'}]},
        content:'**결론**\n<script>alert(1)</script> [G1]\n\n'+ending}));
      const outline=(prefix,ref)=>({
        overview:[{text:prefix+' overview claim.',refs:[ref]}],
        motivation:[{text:prefix+' motivation claim.',refs:[ref]}],
        approach:[{text:prefix+' approach claim.',refs:[ref]}],
        result:[{text:prefix+' result claim.',refs:[ref]}],
        limit:[{text:prefix+' limitation claim.',refs:[ref]}]
      });
      const landscapeView={...view,title:'Synthetic landscape table',
        columns:['연구 흐름','논문 수와 비중','세부 방법','설명'],
        rows:[
          {cells:['Synthetic Flow Alpha','2편 (66.7%)','Feature extraction','First complete description.'],refs:['G2']},
          {cells:['Synthetic Flow Alpha','2편 (66.7%)','Representation learning','Second complete description.'],refs:['G2','G3']},
          {cells:['Synthetic Flow Beta','1편 (33.3%)','Evaluation loop','Third complete description.'],refs:['G3']},
          {cells:['Synthetic Flow Beta','1편 (33.3%)','Human review','Fourth complete description.'],refs:['G3']}
        ],figures:[{kind:'mindmap',title:'Synthetic flow chart',root:'Synthetic field',count:3,nodes:[
          {name:'Synthetic Flow Alpha',task:'Feature extraction',count:2,refs:['G2','G3'],representative:'G2'},
          {name:'Synthetic Flow Beta',task:'Evaluation loop',count:1,refs:['G3'],representative:'G3'}
        ]}],landscape:{
        scope:'Synthetic scope for rendering only. No publications.',
        summary:'**분석 범위**\nDUPLICATE LANDSCAPE INTRO [G1]\n\nDUPLICATE FLOW HIGHLIGHT',
        sections:[
          {title:'Synthetic Flow Alpha',count:2,description:'Synthetic Alpha family description.',
            branches:[{text:'Alpha method branch.',note:'Alpha nested technique example.',refs:['G2']}],outline:outline('Alpha','G2'),
            example:{ref:'G2',title:'Synthetic Paper Two',text:'Verified synthetic representative.',
              contribution:'Synthetic contribution sentence.',originality:'Synthetic originality sentence.'},
            body:'**Raw legacy section body**\nDO NOT RENDER [G2]',refs:['G2','G3'],
            topics:[{title:'DO NOT RENDER ANALYSIS-PAPER LIST',papers:[{ref:'G3',title:'Old list entry',text:'Old list text.'}]}],
            representative:'G2',all_refs:['G2','G3'],reviewed:true},
          {title:'Synthetic Flow Beta',count:1,description:'Synthetic Beta family description.',
            branches:[{text:'Beta method branch.',refs:['G3']}],
            example:{ref:'G3',title:'Synthetic Paper Three',text:'Second synthetic representative.'},
            overview:'Legacy synthetic overview.',overview_refs:['G3'],
            comparison:'Legacy synthetic comparison.',body:'**Raw legacy section body**',refs:['G3'],
            representative:'G3',all_refs:['G3'],reviewed:true}
        ],conclusion:'**Synthetic implication**\nA synthetic cross-flow finding [G1]'
      }};
      landscapeView.claim_evidence=[{source_id:'G2',sentence_id:'G2:S2',claim:'정확도 90% 확인.',
        quote:'<script>unexpected()</script> 정확도 90% 확인.',
        measurements:[{metric:'정확도',value:'90',unit:'%',condition:['test'],comparison:['base']}]},
        {source_id:'G9',sentence_id:'G9:S1',claim:'Invalid reference',quote:'Private'}];
      const landscapeFixture=document.createElement('section');landscapeFixture.id='landscapeFixture';
      landscapeFixture.append(window.KGAnswers.mount({view:landscapeView,question:'Synthetic landscape',
        citations:[
          {id:'G1',kind:'scope',label:'Synthetic corpus scope',excerpt:'Synthetic scope evidence.'},
          {id:'G2',kind:'paper',label:'Synthetic Paper Two',group:'Synthetic Flow Alpha',representative:true,
            reviewURL:'http://localhost/papers/a/index.html',bibliography:{title:'Synthetic Paper Two',
              text:'Synthetic author (2026).',url:'https://doi.org/10.1234/synthetic'},
            pdf_key:'ABC23456',has_text:true,
            figures:[{url:'/papers/a/figures/portrait.png',caption:'Synthetic portrait figure',size:portraitSize}]},
          {id:'G3',kind:'paper',label:'Synthetic Paper Three',group:'Synthetic Flow Alpha',
            reviewURL:'http://localhost/papers/a/index.html',
            bibliography:{title:'Synthetic Paper Three',text:'Synthetic author (2025).'},
            figures:[{url:'/papers/a/figures/portrait.png',caption:'Synthetic representative portrait',size:portraitSize}]},
          {id:'G4',kind:'paper',label:'Synthetic Paper Four',group:'Synthetic Flow Alpha',
            reviewURL:'http://localhost/papers/a/index.html',
            bibliography:{title:'Synthetic Paper Four',text:'Synthetic author (2024).'},
            figures:[{url:'/papers/a/figures/portrait.png',caption:'Synthetic bibliography portrait',size:portraitSize}]}
        ],corpus:[{label:'Synthetic Paper Two'},{label:'Synthetic Paper Three'}],
        content:'**DUPLICATE LANDSCAPE INTRO**\nRaw legacy summary [G1]'}));
      document.querySelector('main').append(landscapeFixture);
    },portraitPng.length);
    const evidence=page.locator('#landscapeFixture .claim-evidence');
    await evidence.locator(':scope > summary').click();
    assert.equal(await evidence.locator('.claim-passage').count(),1);
    await evidence.locator('.claim-passage summary').click();
    assert.match(await evidence.innerText(),/G2:S2/);
    assert.match(await evidence.innerText(),/비교 대상 base · 조건 test/);
    assert.equal(await evidence.locator('script').count(),0);
    await evidence.locator(':scope > summary').click();
    assert.deepEqual(requests,[]);
    assert.equal(await page.locator('.directed polygon').count(),2);
    assert.equal(await page.locator('.undirected polygon').count(),0);
    // Feb 2024 includes leap day. Mar 20 has two events sharing one point.
    const checkDates=async svg=>{
      const data=await svg.evaluate(el=>({
        axes:el.querySelectorAll('.time-axis').length,
        dots:Array.from(el.querySelectorAll('circle'),c=>+c.getAttribute('cx')),
        starts:Array.from(el.querySelectorAll('polyline'),p=>p.points.getItem(0).x)
      }));
      assert.equal(data.axes,1);
      assert.equal(data.dots.length,9);
      assert.equal(data.starts.length,10);
      const days=[0,1,2,11,14,17,18,21,21,22];
      const first=data.dots[0],unit=(data.dots.at(-1)-first)/22;
      assert.ok(unit>0);
      days.forEach((d,i)=>{
        const expected=first+d*unit;
        assert.ok(Math.abs(data.starts[i]-expected)<.001);
        assert.ok(data.dots.some(x=>Math.abs(x-expected)<.001));
      });
    };
    await checkDates(page.locator('.timeline svg'));
    // Joining the displayed lines with spaces must recover every original word,
    // including attaching particles, percentages and long scientific compounds.
    const checkWords=async selector=>{
      const labels=await page.locator(selector).evaluateAll(svgs=>svgs.flatMap(svg=>
        Array.from(svg.querySelectorAll('g'),g=>{
          const title=g.querySelector('title').textContent;
          const original=g.dataset.date?title.slice(g.dataset.date.length+3):title;
          const texts=Array.from(g.querySelectorAll('text')).filter(t=>!g.dataset.date || t.getAttribute('font-size')==='14');
          const box=g.querySelector('rect')?.getBBox() || svg.viewBox.baseVal;
          const fits=texts.every(t=>{
            const b=t.getBBox();
            return b.x>=box.x && b.x+b.width<=box.x+box.width && b.y>=box.y && b.y+b.height<=box.y+box.height;
          });
          return {original,shown:texts.map(t=>t.textContent).join(' '),fits};
        })));
      assert.equal(labels.length,16);
      for(const {original,shown,fits} of labels) {
        assert.equal(shown,original);
        assert.ok(fits,'Label out of bounds: '+original);
      }
    };
    await checkWords('main > .answer-tools .answer-figures figure:not(.online) svg');
    assert.equal(await page.locator('main > .answer-tools table tbody td').count(),2);
    const lead=page.locator('main > .answer-tools tbody td').first().locator('span').first();
    assert.match(await lead.innerText(),/25\.2%임을 확인함$/);
    assert.ok(await lead.evaluate(el=>el.scrollHeight<=el.clientHeight+1));
    assert.equal(await page.locator('main > .answer-tools tbody td span+span').isVisible(),false);
    await page.click('.answer-more');
    assert.equal(await page.locator('main > .answer-tools tbody td span+span').innerText(),'재현 여부는 확인되지 않음');
    for(const selector of ['.timeline','.directed','.undirected']){
      const label=await page.locator(selector+' svg g').first().locator('text').allTextContents();
      assert.match(label.join(''),/25\.2%임을\s*확인함/);
      assert.doesNotMatch(label.join(''),/…|\.{3}/);
    }
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    const geometry=await page.evaluate(()=>{
      const events=Array.from({length:12},(_,i)=>({
        date:['2025','2025-12','2025-12-31'][Math.min(i,2)],refs:['G1','G2','G3'],
        label:'동일한 날짜의 긴 연구 제목 '+i+' WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW'
      }));
      const view={title:'밀집 연표',columns:[],rows:[],figures:[{kind:'timeline',title:'밀집 연표',events}]};
      const box=window.KGAnswers.mount({view,question:'시간순',citations:[],content:'검사'});
      document.querySelector('main').append(box);
      const track=box.querySelector('.time-track'),svg=track.querySelector('svg');
      const {width,height}=svg.viewBox.baseVal;
      const labels=Array.from(svg.querySelectorAll('text'),t=>t.getBBox());
      const dots=Array.from(svg.querySelectorAll('circle'),c=>[c.cx.baseVal.value,c.cy.baseVal.value]);
      const result={
        simultaneous:dots.length===1 && dots[0][0]===width/2 && svg.querySelectorAll('g').length===12 &&
          Array.from(svg.querySelectorAll('polyline')).every(p=>p.points.getItem(0).x===dots[0][0]),
        order:svg.querySelector('g').dataset.date,
        scrollable:track.scrollWidth>track.clientWidth && document.documentElement.scrollWidth<=innerWidth,
        inside:labels.every(b=>b.x>=0 && b.y>=0 && b.x+b.width<=width && b.y+b.height<=height),
        separate:labels.every((b,i)=>labels.slice(i+1).every(c=>b.x+b.width<=c.x || c.x+c.width<=b.x ||
          b.y+b.height<=c.y || c.y+c.height<=b.y))
      };
      box.remove();
      return result;
    });
    assert.deepEqual(geometry,{simultaneous:true,order:'2025-12-31',scrollable:true,inside:true,separate:true});
    await page.click('#landscapeFixture .answer-expand');await page.waitForSelector('dialog[open]');
    const landscapeReport=page.locator('dialog .answer-report');
    assert.deepEqual(await landscapeReport.locator('h2').allTextContents(),
      ['I. 연구 흐름','II. 방법론별 상세','참고문헌']);
    assert.deepEqual(await landscapeReport.locator('.landscape-report-range > h3').allTextContents(),
      ['1. 범위와 분포','2. 주요 방법 계열']);
    assert.equal(await landscapeReport.locator('.landscape-flow').count(),2);
    assert.equal(await landscapeReport.locator('.landscape-flow-toc a').count(),2);
    assert.equal(await landscapeReport.locator('.landscape-flow-toc ol li').count(),2);
    assert.equal(await landscapeReport.locator('.landscape-flow-toc a').first().getAttribute('href'),'#landscape-flow-1');
    assert.deepEqual(await landscapeReport.locator('.landscape-flow').first()
      .locator('.landscape-outline-step > strong').allTextContents(),
    ['(개관) ','(동기) ','(접근) ','(결과) ','(한계) ']);
    assert.match(await landscapeReport.locator('.landscape-flow').nth(1).innerText(),/Legacy synthetic overview\.|Legacy synthetic comparison\./);
    assert.match(await landscapeReport.locator('.landscape-method-families').innerText(),/\(Synthetic Flow Alpha: 2편\)/);
    assert.match(await landscapeReport.locator('.landscape-method-families').innerText(),/※ Alpha nested technique example\./);
    assert.equal(await landscapeReport.locator('.landscape-representative').count(),2);
    const leadReport=landscapeReport.locator('.landscape-representative').first();
    assert.equal(await leadReport.locator('.landscape-reference').innerText(),'[G2] Synthetic author (2026).');
    assert.deepEqual(await leadReport.locator('.landscape-representative-points li').allInnerTexts(),
      ['(기여점) Synthetic contribution sentence.','(독창성) Synthetic originality sentence.']);
    assert.doesNotMatch(await leadReport.innerText(),/Verified synthetic representative/);
    const plainReport=landscapeReport.locator('.landscape-representative').nth(1);
    assert.equal(await plainReport.locator('.landscape-representative-points').count(),0);
    assert.match(await plainReport.innerText(),/Synthetic author \(2025\)\.[\s\S]*Second synthetic representative\./);
    assert.equal(await landscapeReport.locator('.landscape-chart-frame').count(),1);
    assert.equal(await landscapeReport.locator('.landscape-image-frame').count(),3);
    assert.equal(await landscapeReport.locator('.answer-table tbody tr').count(),4);
    assert.match(await landscapeReport.locator('.answer-table tbody').innerText(),/Fourth complete description\./);
    assert.ok(await landscapeReport.locator('.answer-table a[href="#ref-G2"]').count()>0);
    assert.match(await landscapeReport.locator('.landscape-representative .review-figure figcaption').first().innerText(),
      /Synthetic portrait figure/);
    assert.deepEqual(await landscapeReport.locator('.landscape-image-frame img').evaluateAll(imgs=>
      imgs.map(img=>[img.naturalWidth,img.naturalHeight])),[[12,36],[12,36],[12,36]]);
    assert.match(await landscapeReport.locator('#ref-G4 .review-figure figcaption').innerText(),/Synthetic bibliography portrait/);
    const frameRatios=await landscapeReport.locator('.landscape-chart-frame,.landscape-image-frame').evaluateAll(frames=>
      frames.map(frame=>frame.getBoundingClientRect().width/frame.getBoundingClientRect().height));
    assert.ok(frameRatios.length===4 && frameRatios.every(ratio=>Math.abs(ratio-16/9)<.03));
    assert.deepEqual(await landscapeReport.locator('.landscape-image-frame img').evaluateAll(imgs=>
      imgs.map(img=>getComputedStyle(img).objectFit)),['contain','contain','contain']);
    assert.ok(await landscapeReport.locator('.landscape-image-frame img').evaluateAll(imgs=>imgs.every(img=>{
      const frame=img.parentElement.getBoundingClientRect(),image=img.getBoundingClientRect();
      return Math.abs(frame.width-image.width)<=2 && Math.abs(frame.height-image.height)<=2;
    })));
    const landscapePreviewText=await landscapeReport.innerText();
    assert.match(landscapePreviewText,/Synthetic scope for rendering only/);
    assert.doesNotMatch(landscapePreviewText,/DUPLICATE LANDSCAPE INTRO|DUPLICATE FLOW HIGHLIGHT|DO NOT RENDER|Raw legacy|Old list entry|DO NOT RENDER ANALYSIS-PAPER LIST|\*\*/);
    assert.equal(await landscapeReport.locator('.landscape-list,.landscape-paper-example').count(),0);
    await page.keyboard.press('Escape');
    // A ten-flow trend map fills the 16:9 frame instead of a portrait column in its middle.
    const tenFlows=await page.evaluate(()=>{
      const nodes=Array.from({length:10},(_,i)=>({name:'합성 방법 흐름 '+(i+1)+'과 검증 체계',
        task:'세부 방법 '+(i+1),count:40-i,refs:['G2'],representative:'G2'}));
      nodes[9].name='Equivariantgraphneuralnetworksurrogate';
      const mounted=window.KGAnswers.mount({question:'Ten flows',citations:[],view:{rows:[],landscape:{sections:[]},
        figures:[{kind:'mindmap',title:'Ten flows',root:'Synthetic field',count:355,nodes}]}});
      document.querySelector('main').append(mounted);
      const frame=mounted.querySelector('.landscape-chart-frame'),svg=frame.querySelector('svg');
      const view=svg.viewBox.baseVal,drawn=svg.getBBox(),shown=frame.getBoundingClientRect();
      const boxes=Array.from(svg.querySelectorAll('.map-branch'),g=>{
        const rect=g.querySelector('rect').getBBox(),m=g.transform.baseVal.consolidate().matrix;
        const fits=Array.from(g.querySelectorAll('text'),t=>t.getBBox()).every(b=>
          b.x>=rect.x && b.x+b.width<=rect.x+rect.width && b.y>=rect.y && b.y+b.height<=rect.y+rect.height);
        return {x:m.e+rect.x,y:m.f+rect.y,width:rect.width,height:rect.height,fits};
      });
      mounted.remove();
      return {view:view.width/view.height,frame:shown.width/shown.height,width:drawn.width/view.width,
        height:drawn.height/view.height,boxes,inside:boxes.every(b=>b.x>=0 && b.y>=0 &&
          b.x+b.width<=view.width && b.y+b.height<=view.height)};
    });
    assert.ok(Math.abs(tenFlows.view-16/9)<.01 && Math.abs(tenFlows.frame-16/9)<.03,JSON.stringify(tenFlows));
    assert.ok(tenFlows.width>.95 && tenFlows.height>.9 && tenFlows.inside,JSON.stringify(tenFlows));
    assert.equal(tenFlows.boxes.length,10);
    assert.ok(tenFlows.boxes.every(b=>b.fits),'Mindmap label outside its branch');
    for(const side of [0,1]){
      const column=tenFlows.boxes.filter((_,i)=>i%2===side);
      column.slice(1).forEach((b,i)=>assert.ok(b.y>=column[i].y+column[i].height,'Mindmap branches overlap'));
    }
    await page.click('.answer-expand');await page.waitForSelector('dialog[open]');
    assert.equal(await page.locator('dialog script').count(),0);
    await page.keyboard.press('Escape');
    const chatPage=await context.newPage();chatPage.on('pageerror',e=>errors.push(e.message));
    await chatPage.goto('http://localhost/chat');
    await chatPage.waitForFunction(()=>document.querySelector('#chatProvider option')?.value==='local');
    await chatPage.fill('#chatQuestion','Synthetic landscape UI question');
    await chatPage.waitForFunction(()=>!document.querySelector('#chatSend').disabled);
    await chatPage.click('#chatSend');
    await chatPage.waitForSelector('.chat-message.assistant .landscape-chat-chapter');
    async function checkNotice(box,after) {
      const notice=box.locator(after+' + .answer-verification-notice');
      assert.deepEqual(await notice.allTextContents(),[verification]);
      assert.equal(await notice.locator('*').count(),0);
      assert.equal((await box.textContent()).split(verification).length,2);
      assert.ok(await notice.isVisible());
    }
    const assistant=chatPage.locator('.chat-message.assistant');
    await checkNotice(assistant,'.chat-author');
    assert.doesNotMatch(await assistant.innerText(),/인용 미확인 문단|제외 문단/);
    assert.match(await assistant.locator('.chat-quality summary').innerText(),/인용 논문 2편/);
    await assistant.locator('.answer-expand').click();
    await checkNotice(chatPage.locator('.answer-preview .answer-report'),'.answer-meta');
    const saving=chatPage.waitForEvent('download');
    await chatPage.locator('.answer-preview-bar button').first().click();
    const partialDownload=await saving;
    await chatPage.locator('.answer-preview-bar button').last().click();
    await chatPage.locator('.answer-preview').waitFor({state:'detached'});
    assert.deepEqual(await chatPage.locator('.chat-message.assistant .landscape-chat-chapter > h3').allTextContents(),
      ['I. 연구 흐름','II. 방법론별 상세']);
    assert.deepEqual(await chatPage.locator('.landscape-chat-chapter').first().locator(':scope > h4').allTextContents(),
      ['1. 범위와 분포','2. 주요 방법 계열']);
    assert.equal(await chatPage.locator('.chat-message.assistant .answer-table').count(),1);
    assert.equal(await chatPage.locator('.chat-message.assistant .answer-table tbody tr').count(),4);
    assert.match(await chatPage.locator('.chat-message.assistant .answer-table tbody').innerText(),/Chat row description D\./);
    assert.equal(await chatPage.locator('.chat-message.assistant .landscape-chart-frame').count(),1);
    assert.equal(await chatPage.locator('.chat-message.assistant .landscape-section').count(),2);
    assert.deepEqual(await chatPage.locator('.landscape-section').first().locator('.landscape-outline-step > strong').allTextContents(),
      ['(개관) ','(동기) ','(접근) ','(결과) ','(한계) ']);
    assert.match(await chatPage.locator('.landscape-section').nth(1).innerText(),/Legacy chat overview\.|Legacy chat comparison\./);
    assert.match(await chatPage.locator('.landscape-method-families').innerText(),/\(Synthetic Chat Alpha: 2편\)/);
    assert.match(await chatPage.locator('.landscape-method-families').innerText(),/※ Chat nested note\./);
    assert.equal(await chatPage.locator('.landscape-representative').count(),2);
    assert.deepEqual(await chatPage.locator('.landscape-representative').first().locator('.landscape-representative-points li').allInnerTexts(),
      ['(기여점) Chat contribution Alpha.','(독창성) Chat originality Alpha.']);
    assert.match(await chatPage.locator('.landscape-representative').nth(1).innerText(),/Chat Paper Beta[\s\S]*Chat representative Beta\./);
    assert.equal(await chatPage.locator('.landscape-list,.landscape-note').count(),0);
    assert.doesNotMatch(await chatPage.locator('.chat-message.assistant').innerText(),/DO NOT RENDER MEMO CATALOGUE/);
    assert.ok(await chatPage.locator('.chat-message.assistant .answer-table .chat-citation').count()>0);
    assert.ok(await chatPage.locator('.landscape-method-families .chat-citation').count()>0);
    await chatPage.locator('.chat-message.assistant .answer-table .chat-citation').first().click();
    assert.equal(await chatPage.locator('.chat-message.assistant details.chat-evidence').evaluate(item=>item.open),true);
    const citedRow=chatPage.locator('.chat-message.assistant details.chat-evidence li[data-ref="G2"]');
    assert.ok(await citedRow.evaluate(item=>document.activeElement===item));
    assert.equal(await chatPage.locator('.chat-message.assistant details.chat-evidence ol li').count(),3);
    assert.equal(chatRequests.length,1);
    assert.equal(planRequests.length,1);
    assert.deepEqual(await chatPage.locator('#chatMessages > .chat-message').evaluateAll(items=>items.map(item=>item.className)),
      ['chat-message user','chat-message plan','chat-message assistant']);
    assert.match(await chatPage.locator('.chat-message.plan summary').innerText(),/연구 동향 보고서 · 정해진 분석 절차/);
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
    // Under an online method only its figure is drawn: no offline SVG diagram on screen, in HTML or in HWPX.
    const shown=()=>page.locator('main > .answer-tools .answer-figures > figure').evaluateAll(items=>items.map(f=>f.className));
    assert.deepEqual(await shown(),['answer-figure online']);
    assert.equal(await page.locator('main > .answer-tools table').count(),1,'The table does not depend on the figure method');
    assert.equal(await page.locator('.answer-request button').textContent(),'다시 생성');
    const grab=async selector=>{
      const event=page.waitForEvent('download');
      await page.click(selector);
      return event;
    };
    const onlineFiles=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'kg-online-'));
    try{
      const saved=path.join(onlineFiles,'online.html');
      await (await grab('main > .answer-tools .answer-html')).saveAs(saved);
      const exported=fs.readFileSync(saved,'utf8');
      assert.equal((exported.match(/<svg/g)||[]).length,0);
      assert.equal((exported.match(/class="answer-figure online"/g)||[]).length,1);
      assert.match(exported,/<table/);
    }finally{fs.rmSync(onlineFiles,{recursive:true,force:true});}
    await grab('main > .answer-tools .answer-hwpx');
    assert.deepEqual(requests[1].images.map(i=>i.kind+':'+(i.provider??i.index)),['online:Claude']);
    // Back on 오프라인 · SVG the diagrams return below the figure already made.
    await page.selectOption('#chatFigure','offline');
    assert.deepEqual(await shown(),['answer-figure online','answer-figure directed','answer-figure undirected','answer-figure timeline']);
    await page.click('.answer-online summary');
    assert.equal(await page.locator('.answer-request button').isVisible(),false);
    assert.equal(await page.locator('.answer-online a').isVisible(),true);
    // Inspect the exact chart sent to the HWPX rasterizer before it becomes a PNG.
    await page.evaluate(()=>{
      const serialize=XMLSerializer.prototype.serializeToString;
      XMLSerializer.prototype.serializeToString=function(node){
        if(node.querySelector?.('g title')) {
          const copy=node.cloneNode(true);
          copy.classList.add('paper-chart');
          copy.style.cssText='visibility:hidden;position:fixed;top:0;left:0';
          document.body.append(copy);
          if(node.querySelector('.time-axis')) {
            copy.id='paperTimeline';
            XMLSerializer.prototype.serializeToString=serialize;
          }
        }
        return serialize.call(this,node);
      };
    });
    const h=await grab('.answer-hwpx');
    assert.equal(h.suggestedFilename(),'KG_NeurIPS 2026 전후 소재 분야 AI 연구의 변화.hwpx');
    await checkDates(page.locator('#paperTimeline'));
    await checkWords('.paper-chart');
    assert.deepEqual(requests[2].images.map(i=>i.kind+':'+(i.provider??i.index)),['online:Claude','local:0','local:1','local:2']);
    const tmp=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'kg-view-'));
    try{
      const landscapeRequestCount=requests.length;
      const landscapeDownload=await grab('#landscapeFixture .answer-html');
      const landscapeFile=path.join(tmp,'landscape.html');
      await landscapeDownload.saveAs(landscapeFile);
      assert.equal(requests.length,landscapeRequestCount);
      const download=await grab('main > .answer-tools .answer-html');
      assert.equal(download.suggestedFilename(),'KG_NeurIPS 2026 전후 소재 분야 AI 연구의 변화.html');
      const file=path.join(tmp,'answer.html');
      await download.saveAs(file);
      const partialFile=path.join(tmp,'partial.html');
      await partialDownload.saveAs(partialFile);
      assert.equal(requests.length,3);
      await context.setOffline(true);
      const offline=await context.newPage();
      await offline.goto(pathToFileURL(partialFile).href);
      await checkNotice(offline.locator('.answer-report'),'.answer-meta');
      await offline.close();
      await page.goto(pathToFileURL(file).href);
      assert.equal(await page.evaluate(()=>document.characterSet),'UTF-8');
      assert.equal(await page.locator('.answer-verification-notice').count(),0);
      assert.equal(await page.locator('h1').innerText(),'NeurIPS 2026 전후 소재 분야 AI 연구의 변화');
      assert.equal(await page.title(),await page.locator('h1').innerText());
      assert.doesNotMatch(await page.content(),/한정해서 정리해봐/);
      assert.equal(await page.locator('script').count(),0);
      assert.equal(await page.locator('svg').count(),3);
      await checkDates(page.locator('.timeline svg'));
      await checkWords('.answer-figures figure:not(.online) svg');
      assert.equal(await page.locator('table').count(),1);
      assert.match(await page.locator('tbody').innerText(),/재현 여부는 확인되지 않음/);
      assert.doesNotMatch(await page.locator('article').innerText(),/…|\.{3}/);
      assert.equal(await page.locator('a[href="#ref-G1"]').count(),5);
      assert.equal(await page.locator('table a[href="#ref-G1"]').count(),1);
      assert.match(await page.locator('.answer-takeaways').innerText(),/외부 검증의 필요성/);
      assert.equal(await page.locator('.answer-conclusion h2').innerText(),'시사점');
      assert.equal((await page.locator('article').innerText()).split('공통 과제는 외부 검증').length,2);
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
      const landscapePage=await context.newPage();
      landscapePage.on('pageerror',e=>errors.push(e.message));
      await landscapePage.goto(pathToFileURL(landscapeFile).href);
      assert.equal(await landscapePage.evaluate(()=>document.characterSet),'UTF-8');
      assert.equal(await landscapePage.locator('script').count(),0);
      assert.match(await landscapePage.locator('.claim-passage blockquote').textContent(),/정확도 90% 확인/);
      assert.equal(await landscapePage.locator('.claim-passage a').getAttribute('href'),'#ref-G2');
      assert.deepEqual(await landscapePage.locator('h2').allTextContents(),
        ['I. 연구 흐름','II. 방법론별 상세','참고문헌']);
      assert.deepEqual(await landscapePage.locator('.landscape-report-range > h3').allTextContents(),
        ['1. 범위와 분포','2. 주요 방법 계열']);
      assert.equal(await landscapePage.locator('.landscape-flow-toc a').count(),2);
      assert.equal(await landscapePage.locator('.landscape-flow-toc ol li').count(),2);
      assert.equal(await landscapePage.locator('.answer-table tbody tr').count(),4);
      assert.deepEqual(await landscapePage.locator('.answer-table thead th').allTextContents(),
        ['연구 흐름','논문 수와 비중','세부 방법','설명']);
      assert.match(await landscapePage.locator('.answer-table tbody').innerText(),/Fourth complete description\./);
      assert.equal(await landscapePage.locator('.landscape-chart-frame').count(),1);
      assert.equal(await landscapePage.locator('.landscape-representative').count(),2);
      assert.equal(await landscapePage.locator('.landscape-image-frame').count(),3);
      assert.deepEqual(await landscapePage.locator('.landscape-representative .landscape-image-frame img')
        .evaluateAll(imgs=>imgs.map(img=>[img.naturalWidth,img.naturalHeight])),[[12,36],[12,36]]);
      assert.match(await landscapePage.locator('.landscape-representative .review-figure figcaption').first().innerText(),
        /Synthetic portrait figure/);
      assert.match(await landscapePage.locator('.landscape-representative .review-figure figcaption').nth(1).innerText(),
        /Synthetic representative portrait/);
      assert.match(await landscapePage.locator('#ref-G4 .review-figure figcaption').innerText(),
        /Synthetic bibliography portrait/);
      const savedFrameRatios=await landscapePage.locator('.landscape-chart-frame,.landscape-image-frame').evaluateAll(frames=>
        frames.map(frame=>frame.getBoundingClientRect().width/frame.getBoundingClientRect().height));
      assert.ok(savedFrameRatios.length===4 && savedFrameRatios.every(ratio=>Math.abs(ratio-16/9)<.03));
      assert.deepEqual(await landscapePage.locator('.landscape-image-frame img').evaluateAll(imgs=>
        imgs.map(img=>getComputedStyle(img).objectFit)),['contain','contain','contain']);
      assert.ok(await landscapePage.locator('.landscape-image-frame img').evaluateAll(imgs=>imgs.every(img=>{
        const frame=img.parentElement.getBoundingClientRect(),image=img.getBoundingClientRect();
        return Math.abs(frame.width-image.width)<=2 && Math.abs(frame.height-image.height)<=2;
      })));
      const exportedLandscape=await landscapePage.locator('article.answer-report').innerText();
      assert.match(exportedLandscape,/Synthetic scope for rendering only/);
      assert.match(exportedLandscape,/Alpha overview claim\.|Beta result claim\.|Legacy synthetic overview\./);
      assert.doesNotMatch(exportedLandscape,/DUPLICATE LANDSCAPE INTRO|DUPLICATE FLOW HIGHLIGHT|DO NOT RENDER|Raw legacy|Old list entry|DO NOT RENDER ANALYSIS-PAPER LIST|\*\*/);
      assert.equal(await landscapePage.locator('.landscape-list,.landscape-paper-example').count(),0);
      assert.ok(await landscapePage.locator('a[href="#ref-G2"]').count()>0);
      assert.equal(await landscapePage.locator('#ref-G2 .paper-title').getAttribute('href'),'http://localhost/papers/a/index.html');
      assert.equal(await landscapePage.locator('#ref-G2 .paper-pdf').getAttribute('href'),'zotero://open-pdf/library/items/ABC23456');
      assert.equal(await landscapePage.locator('#ref-G2 .paper-text').getAttribute('href'),'http://localhost/papers/a/text.md');
      assert.equal(await landscapePage.locator('#ref-G2 .paper-public').getAttribute('href'),'https://doi.org/10.1234/synthetic');
      assert.equal(await landscapePage.locator('a[href="#ref-G1"]').count()>0,true);
      assert.ok(await landscapePage.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      // A new answer under an online method is drawn once without a click. Answers quoting attached
      // files wait for their own button, and switching methods afterwards sends nothing.
      await context.setOffline(false);
      const autoPage=await context.newPage();
      autoPage.on('pageerror',e=>errors.push(e.message));
      await autoPage.goto('http://localhost/');
      await autoPage.selectOption('#chatFigure','claude');
      const sent=requests.length;
      await autoPage.evaluate(()=>{
        const view={title:'자동 그림',columns:[],rows:[],figures:[{kind:'undirected',title:'관련',
          edges:[{a:'가',b:'나',refs:['G1']}]}]};
        const paper={id:'G1',label:'논문',kind:'paper'};
        for(const [answerId,citations] of [['auto',[paper]],['private',[paper,{id:'G2',label:'내부 문서',kind:'file'}]]]){
          const box=document.createElement('section');box.id=answerId;
          box.append(window.KGAnswers.mount({view,question:'자동',answerId,citations,content:'본문 [G1]'}));
          document.querySelector('main').append(box);
        }
      });
      const kinds=id=>autoPage.locator('#'+id+' .answer-figures > figure').evaluateAll(items=>items.map(f=>f.className));
      // The SVG diagrams are not drawn while the online figure is on its way.
      assert.equal(await autoPage.locator('#auto .answer-figures > figure:not(.online)').count(),0);
      await autoPage.waitForSelector('#auto .online img');
      assert.deepEqual(requests.slice(sent),[{answer_id:'auto',engine:'claude',allow_online:true}]);
      assert.deepEqual(await kinds('auto'),['answer-figure online']);
      assert.match(await autoPage.locator('#auto .answer-state').innerText(),/Claude 그림을 추가했습니다/);
      assert.deepEqual(await kinds('private'),[]);
      assert.match(await autoPage.locator('#private .answer-state').innerText(),/첨부 파일[\s\S]*오프라인 · SVG/);
      assert.equal(await autoPage.locator('#private .answer-online').isVisible(),true);
      await autoPage.selectOption('#chatFigure','banana');
      await autoPage.waitForTimeout(300);
      assert.equal(requests.length,sent+1);
      assert.deepEqual(await kinds('private'),[]);
      // 오프라인 · SVG draws the diagrams again on every answer already on screen, and sends nothing.
      await autoPage.selectOption('#chatFigure','offline');
      assert.deepEqual(await kinds('auto'),['answer-figure online','answer-figure undirected']);
      assert.deepEqual(await kinds('private'),['answer-figure undirected']);
      assert.equal(await autoPage.locator('#private .answer-state').innerText(),'');
      assert.equal(requests.length,sent+1);
      await autoPage.close();
      assert.deepEqual(errors,[]);
    }finally{fs.rmSync(tmp,{recursive:true,force:true});}
    console.log('Answer diagrams, mobile layout, online figure method, SVG to PNG, HTML offline and HWPX request passed.');
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
