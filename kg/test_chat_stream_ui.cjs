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
    await page.setContent(html.replace(/<link [^>]*>|<script [^>]+><\/script>/g,''));
    await page.evaluate(()=>{
      window.scope={mode:'overview',ready:true,label:'Graph',snapshot_id:'fixture'};
      window.PaperKG={getContext:()=>scope,displayReferences(){},reveal:async()=>true};
      window.calls=[];
      window.fetch=async(url,options)=>{
        if(url==='/api/chat/config' && window.offline) return Response.json({available:false,providers:[]});
        if(url==='/api/chat/config') return Response.json({available:true,default_provider:'local',
          providers:[{id:'local',label:'Fixture',execution:'local',model:'demo',available:true,settings:{}}]});
        if(url==='/api/chat/plan' && window.offline && options.headers.Prefer==='return=representation') {
          calls.push({body:JSON.parse(options.body),inline:true});
          return Response.json({...window.legacy,status:'completed'});
        }
        if(url==='/api/chat/plan') return Response.json({snapshot_id:scope.snapshot_id,plan_id:'p'.repeat(32),
          plan:{source:'procedure',route:'ranking',title:'기관 순위'}});
        if(url!=='/api/chat') throw new Error('unexpected request');
        calls.push({body:JSON.parse(options.body),accept:options.headers.Accept});
        if(window.legacy) return Response.json(window.legacy);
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
    const result={answer:section.text+'\n\n'+lead.text,citations,snapshot_id:'fixture',model:'demo'};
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
    await page.evaluate(()=>{
      window.offline=true;
      window.legacy={...window.legacy,model:'KG 직접 조회',provider:'kg',answer:'등록 논문 2편 [G1]',
        citations:[{id:'G1',label:'집계',excerpt:'집계 기준'}]};
      document.querySelector('#chatReconnect').click();
    });
    await page.getByText(/확인된 DOI는 모델 없이/).waitFor();
    await ask('2024년 등록 논문 수');
    await completed.getByText(/등록 논문 2편/).first().waitFor();
    assert.equal(await page.evaluate(()=>window.calls.at(-1).body.provider),'kg');
    assert.equal(await page.evaluate(()=>window.calls.at(-1).inline),true);
    assert.deepEqual(errors,[]);
    console.log('Streaming, citations, UTF-8 chunks, cancellation, expiry, interrupted/stale replies and JSON fallback passed.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
