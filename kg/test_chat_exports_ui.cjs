/* Offline integration: real KG conversation and files. Mock all API requests, including audio. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER||undefined});
  try {
    const page=await browser.newPage({viewport:{width:1500,height:980}});
    page.setDefaultTimeout(6000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    const read=file=>fs.readFileSync(path.join(__dirname,file),'utf8');
    await page.route('**/*',r=>r.abort());
    await page.route('http://localhost/',r=>r.fulfill({contentType:'text/html; charset=utf-8',
      body:read('index.html').replace(/<link [^>]*>|<script [^>]+><\/script>/g,'')}));
    await page.goto('http://localhost/');
    for(const file of ['style','reports','chat','answers','workspace','chat_exports']){
      const style=await page.addStyleTag({content:read(file+'.css')});
      if(file==='answers')await style.evaluate(el=>el.id='answerStyles');
    }
    await page.evaluate(()=>{
      window.PaperKG={getContext:()=>({snapshot_id:'fixture',ready:true,mode:'overview',label:'전체 관계'}),displayReferences(){}};
      window.exportsSent=[];
      window.fetch=async(url,options)=>{
        if(url==='/api/chat/config')return Response.json({available:true,default_provider:'local',
          providers:[{id:'local',execution:'local',label:'테스트 모델',available:true,settings:{}}]});
        const body=JSON.parse(options.body);
        if(url==='/api/chat/plan')return Response.json({
          provider:'kg',status:'completed',snapshot_id:'fixture',answer:body.question+' 관련 연구입니다. [G1]',
          citations:[{id:'G1',kind:'paper',label:'연구 A',node_id:'n2',url:'/papers/a/index.html',excerpt:'실험 결과'}],
          context:{local_only:body.question.includes('원문')}
        });
        window.exportsSent.push({url,body});
        if(url==='/api/chat/export/obsidian')return Response.json({vault:'docs',path:'notes/kg/연구 A.md'});
        if(url==='/api/chat/export/audio'){
          if(window.failAudio)return Response.json({error:'모의 API 오류'},{status:503});
          await new Promise(resolve=>{window.endAudio=resolve;});
          return new Response('ID3_test_only',{headers:{'Content-Type':'audio/mpeg'}});
        }
        throw Error('Unexpected request '+url);
      };
    });
    for(const file of ['answers','conversation_export','chat_exports','chat_files','feedback','chat'])
      await page.addScriptTag({path:path.join(__dirname,file+'.js')});
    await page.evaluate(()=>{
      const original=KGConversationExport.completedPairs;
      KGConversationExport.completedPairs=messages=>window.livePairs=original(messages);
    });
    const $=id=>page.locator('#'+id);
    const ask=async(q,n)=>{
      await $('chatQuestion').fill(q);
      await $('chatSend').click();
      await page.waitForFunction(n=>document.querySelectorAll('#chatExportScope option').length===n+1,n);
    };
    const file=async(id,ext)=>{
      const [download]=await Promise.all([page.waitForEvent('download'),$(id).click()]);
      assert.ok(download.suggestedFilename().endsWith('.'+ext));
      return fs.readFileSync(await download.path(),'utf8');
    };
    const shots=process.env.KG_EXPORT_SHOTS;
    const capture=async(id,filename)=>{
      if(shots)await $(id).screenshot({path:path.join(shots,filename+'.png')});
    };
    assert.ok(await $('chatExportMd').isDisabled());
    await ask('소재 연구',1);
    await ask('실험 방법',2);
    await $('chatQuestion').fill('전송 전 초안');
    for(const width of [1500,390]){
      await page.setViewportSize({width,height:980});
      await capture('chatPanel','panel-'+width);
      assert.ok(await $('chatExports').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
      assert.ok(await $('chatExportAudio').isVisible());
    }
    await page.setViewportSize({width:1500,height:980});
    const md=await file('chatExportMd','md');
    assert.match(md,/소재 연구[\s\S]+실험 방법/);
    assert.doesNotMatch(md,/전송 전 초안/);
    await $('chatExportScope').selectOption('1');
    const html=await file('chatExportHtml','html');
    assert.match(html,/실험 방법/);
    assert.doesNotMatch(html,/소재 연구|전송 전 초안/);
    await $('chatExportObsidian').click();
    await $('chatExportNote').locator('a').waitFor();
    assert.match(await $('chatExportNote').locator('a').getAttribute('href'),/^obsidian:\/\/open\?vault=docs&file=notes%2Fkg%2F/);
    const requests=()=>page.evaluate(()=>window.exportsSent);
    const saved=(await requests())[0].body.markdown;
    assert.match(saved,/\[\[papers\/a\/review\|/);
    assert.doesNotMatch(saved,/소재 연구|전송 전 초안/);
    await $('chatExportAudio').click();
    await capture('kgAudioDialog','dialog');
    assert.equal((await requests()).length,1);
    assert.match(await $('kgAudioText').textContent(),/실험 방법/);
    await page.selectOption('[name=language]','en');
    await page.selectOption('[name=speakers]','1');
    await page.selectOption('[name=minutes]','3');
    await $('kgAudioGenerate').click();
    assert.ok(await $('kgAudioGenerate').isDisabled());
    const {transcript,...settings}=(await requests())[1].body;
    assert.deepEqual(settings,{language:'en',speakers:1,minutes:3,allow_online:true});
    assert.equal(transcript,await $('kgAudioText').textContent());
    assert.doesNotMatch(transcript,/전송 전 초안|소재 연구|G1|실험 결과/);
    await $('kgAudioClose').click();
    await page.evaluate(()=>window.endAudio());
    await page.waitForFunction(()=>document.getElementById('chatAudioTask').textContent.includes('MP3'));
    await $('chatAudioTask').click();
    assert.equal(await file('kgAudioDownload','mp3'),'ID3_test_only');
    // Archive the original turn while the audio dialog is open, then re-open the saved task.
    await page.evaluate(()=>{
      window.oldAnswer=window.livePairs.at(-1).answer;
      window.oldAnswer.archived=true;
      document.getElementById('kgAudioForm').requestSubmit();
    });
    assert.ok(await $('kgAudioGenerate').isDisabled());
    await $('kgAudioClose').click();
    await $('chatAudioTask').click();
    assert.ok(await $('kgAudioGenerate').isDisabled());
    assert.equal(await file('kgAudioDownload','mp3'),'ID3_test_only');
    assert.equal((await requests()).length,2);
    await page.evaluate(()=>{window.oldAnswer.archived=false;});
    await $('kgAudioClose').click();
    await $('chatExportScope').selectOption('all');
    await page.evaluate(()=>{window.failAudio=true;});
    await $('chatExportAudio').click();
    await $('kgAudioGenerate').click();
    await page.waitForFunction(()=>document.getElementById('kgAudioStatus').textContent.includes('모의 API 오류'));
    await $('kgAudioClose').click();
    await ask('원문 보기',3);
    await $('chatExportAudio').click();
    assert.ok(await $('kgAudioDialog').isHidden());
    assert.match(await $('chatExportNote').textContent(),/로컬 전용/);
    assert.equal((await requests()).length,3);
    await $('chatNew').click();
    assert.ok(await $('chatAudioTask').isHidden());
    assert.ok(await $('chatExportHtml').isDisabled());
    assert.deepEqual(errors,[]);
    console.log('KG chat export UI passed: scope, downloads, offline vault, preview, consent, resume, errors, local-only, reset.');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
