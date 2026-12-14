/* Offline fixture. Deliver independent byte chunks and keep the response open between assertions. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER||undefined});
  try {
    const page=await browser.newPage();
    page.setDefaultTimeout(5000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',route=>route.abort());
    const html=fs.readFileSync(path.join(__dirname,'index.html'),'utf8');
    await page.route('http://localhost/',route=>route.fulfill({contentType:'text/html; charset=utf-8',
      body:html.replace(/<link [^>]*>|<script [^>]+><\/script>/g,'')}));
    await page.goto('http://localhost/');
    await page.addStyleTag({path:path.join(__dirname,'chat.css')});
    await page.addStyleTag({content:'#chatMessages{flex:none;height:220px;scroll-behavior:auto}'});
    await page.evaluate(()=>{
      window.scope={mode:'overview',ready:true,label:'Graph',snapshot_id:'fixture'};
      window.revealed=[];
      window.PaperKG={getContext:()=>scope,displayReferences(){},reveal:async node=>{revealed.push(node.node_id);return true;}};
      window.calls=[];
      window.fetch=async(url,options)=>{
        if(url==='/api/chat/config' && window.offline) return Response.json({available:false,providers:[]});
        if(url==='/api/chat/config') return Response.json({available:true,default_provider:'local',
          providers:[{id:'local',label:'Fixture',execution:'local',model:'demo',available:true,settings:{}},
            {id:'anthropic',label:'Cloud fixture',execution:'cloud-api',model:'test',available:true,settings:{}}]});
        if(url==='/api/chat/plan' && window.offline && options.headers.Prefer==='return=representation') {
          calls.push({body:JSON.parse(options.body),inline:true});
          return Response.json({...window.legacy,status:'completed'});
        }
        if(url==='/api/chat/plan' && !window.planStream) return Response.json({snapshot_id:scope.snapshot_id,plan_id:'p'.repeat(32),
          plan:{source:'procedure',route:'ranking',title:'기관 순위'}});
        if(!['/api/chat','/api/chat/plan'].includes(url)) throw new Error('unexpected request');
        calls.push({url,body:JSON.parse(options.body),accept:options.headers.Accept,prefer:options.headers.Prefer});
        if(window.legacy && url==='/api/chat') return Response.json(window.legacy);
        return new Response(new ReadableStream({
          start(c) {
            window.output=c;
            options.signal.addEventListener('abort',()=>c.error(new DOMException('abort','AbortError')));
          },
        }),{headers:{'Content-Type':'application/x-ndjson; charset=utf-8'}});
      };
    });
    for (const file of ['answers.js','chat_files.js','chat.js']) await page.addScriptTag({path:path.join(__dirname,file)});
    const ask=async text=>{
      const next=await page.evaluate(()=>calls.length+1);
      await page.fill('#chatQuestion',text);
      await page.click('#chatSend');
      await page.waitForFunction(n=>calls.length===n,next);
    };
    const send=(event,close=false)=>page.evaluate(({event,close})=>{
      const bytes=new TextEncoder().encode(JSON.stringify({snapshot_id:scope.snapshot_id,...event})+'\n');
      const split=bytes.findIndex(b=>b>=224);
      if(split>=0) output.enqueue(bytes.slice(0,split+1));
      output.enqueue(bytes.slice(split+1));
      if(close) output.close();
    },{event,close});
    const first={id:'G2',label:'자료 <img src=x>'}, citations=[first];
    const evidence={type:'evidence',first,paper_count:2};
    const lead={type:'conclusion',text:'검증 결과 [G2]',citations};
    const section={type:'section',text:'상세 내용 [G2]',citations};
    const excerpt='첫 번째 인용문\n이어지는 설명\n\n두 번째 인용문 <i>원문</i>';
    const result={answer:section.text+'\n\n'+lead.text,snapshot_id:'fixture',model:'demo',
      citations:[{id:'G1',kind:'graph',label:'범위',excerpt:'긴 집계 기준\n'.repeat(20)},
        {...first,kind:'paper',node_id:'n2',excerpt}, {id:'G3',label:'다른 자료',excerpt:'다른 근거\n'.repeat(20)}]};
    await ask('질문');
    assert.equal(await page.evaluate(()=>calls[0].accept),'application/x-ndjson');
    await send(evidence);
    const preview=page.locator('.chat-stream');
    await preview.getByText(/논문 자료 2건/).waitFor();
    assert.equal(await preview.locator('img').count(),0);
    await send(lead);
    await preview.getByText(/검증 결과/).waitFor();
    assert.equal(await preview.locator('.chat-citation').count(),1);
    assert.equal(await page.locator('.chat-message.assistant').count(),0);
    await send(section);
    await preview.getByText(/상세 내용/).waitFor();
    await send({type:'complete',result},true);
    await preview.waitFor({state:'detached'});
    const completed=page.locator('.chat-message.assistant');
    await completed.waitFor();
    const text=await completed.textContent();
    assert.ok(text.indexOf('검증 결과')>=0 && text.indexOf('검증 결과')<text.indexOf('상세 내용'));
    assert.equal(text.match(/검증 결과/g).length,1);
    const target=completed.locator('.chat-evidence li[data-ref="G2"]');
    await completed.locator('.chat-citation').first().click();
    assert.ok(await target.evaluate(item=>{
      const panel=item.closest('#chatMessages').getBoundingClientRect(), box=item.getBoundingClientRect();
      return item===document.activeElement && item.tabIndex===-1 && box.top>=panel.top && box.bottom<=panel.bottom;
    }));
    assert.equal(await target.locator('blockquote').innerText(),excerpt);
    assert.equal(await target.locator('img,i').count(),0);
    assert.deepEqual(await page.evaluate(()=>revealed),[]);
    await target.getByRole('button',{name:'그래프에서 보기'}).click();
    assert.deepEqual(await page.evaluate(()=>revealed),['n2']);
    await page.click('#chatNew');
    for(const fault of ['cancel','error','truncated','stale','bad-source']) {
      await ask(fault);
      await send(evidence);
      await preview.waitFor();
      if(fault==='cancel') await page.click('#chatStop');
      if(fault==='error') await send({type:'error',error:'만료'},true);
      if(fault==='truncated') await send(lead,true);
      if(fault==='stale') await send({...lead,snapshot_id:'other'},true);
      if(fault==='bad-source') await send({...lead,text:'누락 [G9]'},true);
      await preview.waitFor({state:'detached'});
      await page.locator('#chatError').waitFor();
      assert.equal(await page.inputValue('#chatQuestion'),fault);
      assert.equal(await completed.count(),0);
    }
    await page.evaluate(value=>{window.legacy=value;},result);
    await ask('이전 서버');
    await completed.waitFor();
    const calls=await page.evaluate(()=>window.calls);
    assert.equal(calls.length,7);
    assert.ok(calls.every(c=>!c.body.history.length));
    await page.click('#chatNew');
    const candidates={type:'candidates',papers:[
      {label:'첫 후보 <img src=x>',excerpt:'잠정 발췌 <script>태그</script>',url:'/papers/demo/index.html'},
      {label:'두 번째 후보',url:'https://other.example/papers/demo/index.html'},
      {label:'세 번째 후보',url:'javascript:alert(1)'}]};
    const plan={type:'complete',result:{snapshot_id:'fixture',plan_id:'p'.repeat(32),
      plan:{source:'procedure',route:'ranking',title:'기관 순위'}}};
    const papers=preview.locator('.chat-candidates');
    await page.evaluate(()=>{window.planStream=true;});
    await ask('계획 후 JSON');
    const planCall=await page.evaluate(()=>calls.at(-1));
    assert.equal(planCall.accept,'application/x-ndjson');
    assert.equal(planCall.prefer,'return=representation');
    await send(candidates);
    await preview.getByText(/먼저 찾은 논문/).waitFor();
    assert.equal(await papers.locator('li').count(),3);
    assert.equal(await papers.locator('img,script').count(),0);
    assert.match(await papers.innerText(),/잠정 발췌 <script>태그<\/script>/);
    assert.equal(await papers.locator('a').getAttribute('href'),'http://localhost/papers/demo/index.html');
    assert.equal(await completed.count(),0);
    await send(plan,true);
    await completed.waitFor();
    assert.doesNotMatch(await page.innerText('#chatMessages'),/잠정 발췌|첫 후보/);
    await page.evaluate(()=>{window.legacy=null;});
    await ask('계획 후 스트림');
    const history=await page.evaluate(()=>calls.at(-1).body.history);
    assert.equal(history.length,2);
    assert.doesNotMatch(JSON.stringify(history),/잠정 발췌|첫 후보/);
    await send(candidates);
    await papers.waitFor();
    await send(plan,true);
    await page.waitForFunction(()=>calls.at(-1).url==='/api/chat');
    await send(evidence);
    await preview.getByText(/논문 자료 2건/).waitFor();
    assert.equal(await papers.count(),0);
    await send({type:'complete',result},true);
    await completed.nth(1).waitFor();
    await page.click('#chatNew');
    const failed={type:'error',status:502,error:'인용을 확인할 수 없습니다.'};
    const searchOnly=page.locator('.chat-search-only');
    const switchBack=()=>page.evaluate(()=>{
      window.dispatchEvent(new CustomEvent('kg:context',{detail:{...scope,mode:'geography'}}));
      window.dispatchEvent(new CustomEvent('kg:context',{detail:scope}));
    });
    for(const fault of ['local','early','expired','stale','truncated','cancel','switch','hide','cloud','reshow','new']) {
      await page.selectOption('#chatProvider',fault==='cloud'?'anthropic':'local');
      await ask('생성 실패 '+fault);
      assert.equal(await searchOnly.count(),0);
      assert.deepEqual(await page.evaluate(()=>calls.at(-1).body.history),[]);
      await send(candidates);
      await papers.waitFor();
      await send(plan,true);
      await page.waitForFunction(()=>calls.at(-1).url==='/api/chat');
      if(fault!=='early') {
        await send(evidence);
        await preview.getByText(/논문 자료 2건/).waitFor();
      }
      if(fault==='local') {
        await send(lead);
        await preview.getByText(/검증 결과/).waitFor();
      }
      if(fault==='switch')await switchBack();
      if(fault==='hide')await page.click('[data-hide="chat"]');
      if(fault==='cancel')await page.click('#chatStop');
      else if(fault==='truncated')await page.evaluate(()=>output.close());
      else if(fault==='stale')await send({...failed,snapshot_id:'other'},true);
      else if(fault==='expired')await send({...failed,status:409},true);
      else await send(failed,true);
      await page.locator('#chatError').waitFor();
      assert.equal(await page.inputValue('#chatQuestion'),'생성 실패 '+fault);
      assert.equal(await completed.count(),0);
      if(['local','reshow','new'].includes(fault)) {
        await searchOnly.getByText('검색한 논문 · 생성 답변 없음').waitFor();
        assert.equal(await page.innerText('#chatError'),failed.error);
        assert.match(await searchOnly.innerText(),/첫 후보[\s\S]*잠정 발췌/);
        assert.doesNotMatch(await page.innerText('#chatMessages'),/검증 결과|자료 2건|기관 순위/);
        assert.equal(await searchOnly.locator('a').getAttribute('href'),'http://localhost/papers/demo/index.html');
        assert.equal(await searchOnly.locator('button,img,script,.answer-tools').count(),0);
        if(fault==='local')continue; // The next send must clear the card and omit the failed turn.
        if(fault==='reshow')await switchBack();
        if(fault==='new')await page.click('#chatNew');
      }
      assert.equal(await preview.count(),0);
    }
    for(const fault of ['cancel','error','duplicate','stale','switch','hide','close','truncated']) {
      await ask('계획 '+fault);
      await send(candidates);
      await papers.waitFor();
      if(fault==='cancel')await page.click('#chatStop');
      if(fault==='error')await send(failed,true);
      if(fault==='duplicate')await send(candidates,true);
      if(fault==='stale')await send({...plan,snapshot_id:'other'},true);
      if(fault==='truncated')await page.evaluate(()=>output.close());
      if(fault==='switch')await page.evaluate(()=>{
        window.dispatchEvent(new CustomEvent('kg:context',{detail:{...scope,mode:'geography'}}));
        if(document.querySelector('.chat-candidates'))throw Error('후보가 다른 화면에 남음');
        window.dispatchEvent(new CustomEvent('kg:context',{detail:scope}));
        if(document.querySelector('.chat-candidates'))throw Error('화면 전환 후 이전 후보가 남음');
        document.querySelector('#chatStop').click();
      });
      if(fault==='hide') {
        await page.click('[data-hide="chat"]');
        assert.equal(await papers.count(),0);
        await page.click('#chatStop');
      }
      if(fault==='close')await page.evaluate(()=>window.dispatchEvent(new Event('pagehide')));
      await preview.waitFor({state:'detached'});
      assert.equal(await completed.count(),0);
      assert.equal(await page.inputValue('#chatQuestion'),'계획 '+fault);
    }
    await ask('등록 논문 수');
    await send({type:'complete',result:{...result,provider:'kg',status:'completed',answer:'바로 조회 [G1]'}},true);
    await completed.getByText(/바로 조회/).first().waitFor();
    assert.equal(await page.evaluate(()=>calls.at(-1).url),'/api/chat/plan');
    assert.equal(await preview.count(),0);
    await page.click('#chatNew');
    await page.evaluate(value=>{window.legacy=value;window.planStream=false;},result);
    await page.evaluate(()=>{
      window.offline=true;
      window.legacy={...window.legacy,model:'KG 직접 조회',provider:'kg',answer:'등록 논문 2편 [G1]',
        citations:[{id:'G1',label:'집계',excerpt:'집계 기준'}]};
      document.querySelector('#chatReconnect').click();
    });
    await page.getByText(/확인된 DOI는 모델 없이/).waitFor();
    await ask('2024년 등록 논문 수');
    await completed.getByText(/등록 논문 2편/).first().waitFor();
    await completed.locator('.chat-citation').press('Enter');
    assert.ok(await completed.locator('.chat-evidence li[data-ref="G1"]').evaluate(item=>document.activeElement===item));
    assert.equal(await page.evaluate(()=>window.calls.at(-1).body.provider),'kg');
    assert.equal(await page.evaluate(()=>window.calls.at(-1).inline),true);
    // G1 starts over in every answer, even when both lists are already open.
    await ask('전체 등록 논문 수');
    await completed.nth(1).locator('.chat-citation').click();
    assert.ok(await completed.nth(1).locator('li[data-ref="G1"]').evaluate(item=>document.activeElement===item));
    await completed.first().locator('.chat-citation').click();
    assert.ok(await completed.first().locator('li[data-ref="G1"]').evaluate(item=>document.activeElement===item));
    assert.deepEqual(errors,[]);
    console.log('Plan candidates, inline results, streaming, citations, UTF-8 chunks, cancellation, interruption, stale replies and JSON fallback passed.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
