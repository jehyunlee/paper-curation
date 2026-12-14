/* Offline browser checks: every chat/file API is mocked; no model or user file is read. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const base=process.env.KG_TEST_URL || 'http://127.0.0.1:8888';
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER || undefined});
  const page=await browser.newPage({viewport:{width:1512,height:982}});
  const errors=[],calls=[],chats=[],plans=[];
  let sequence=0,clipboardFiles=[],held=null,holdPath=false,holdUpload=false,holdClipboard=false;
  const metadata=name=>({id:'mock-file-'+(++sequence),name,size:100,chars:73,truncated:name==='long.md'});
  const json=(route,body,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url());
    if(url.pathname==='/api/chat/config')return json(route,{available:true,default_provider:'local',providers:[
      {id:'local',label:'Mock local',model:'mock-model',execution:'local',available:true,
       settings:{effort:{default:'low',options:[{id:'low',label:'낮음'}]},max_output_tokens:{supported:true,min:256,max:4096,default:512,step:256}}}]});
    if(request.method()==='GET')return route.continue();
    const body=request.postDataJSON();calls.push({path:url.pathname,body});
    if(url.pathname==='/api/chat/files/search')return json(route,{base:'paper-curation',items:body.query.startsWith('docs/')?
      [{name:'한글 문서.md',path:'docs/한글 문서.md',directory:false}]:
      [{name:'docs',path:'docs',directory:true},{name:'readme.md',path:'readme.md',directory:false}]});
    if(url.pathname==='/api/chat/files/path'){
      if(holdPath){holdPath=false;held={route,body};return;}
      if(body.path.includes('missing'))return json(route,{error:'파일을 찾지 못했습니다. 경로를 확인해 주세요.'},404);
      return json(route,metadata(body.path.split('/').at(-1)));
    }
    if(url.pathname==='/api/chat/files/upload'){
      assert.ok(Buffer.from(body.data,'base64').length>0);
      if(holdUpload){holdUpload=false;held={route,body};return;}
      return json(route,metadata(body.name));
    }
    if(url.pathname==='/api/chat/files/clipboard'){
      assert.deepEqual(body,{});
      if(holdClipboard){holdClipboard=false;held={route,body};return;}
      return clipboardFiles.length?json(route,{files:clipboardFiles.map(metadata)}):json(route,{error:'복사된 파일이 없습니다.'},404);
    }
    if(url.pathname==='/api/chat/plan'){
      plans.push(body);
      assert.ok(!body.question.includes('/Users/'),'Absolute path must not reach the plan');
      assert.ok(!JSON.stringify(body.history).includes('/Users/'),'Absolute path must not reach the plan history');
      const names=(body.attachments || []).map(()=>'첨부 자료');
      return json(route,{snapshot_id:body.scope.snapshot_id,plan_id:'plan'+String(plans.length).padStart(28,'0'),status:'planned',provider:'local',plan:names.length
        ?{source:'model',route:'whole-kg-and-files',title:'첨부파일 질문',goal:'첨부한 자료와 그래프 연구의 차이',method:'비교',
          reviewed:['지식그래프 전체에서 찾은 근거 2건','그래프 집계',...names.map(name=>'첨부파일 ‘'+name+'’')],
          scope:'검토한 근거 2건 중 계획이 고른 1건은 그대로 쓰고 나머지는 뺌. 첨부파일 발췌도 근거로 씀.',
          queries:['sensor array'],groups:['Agent chemistry'],checks:['비교 기준'],outline:[{heading:'핵심 차이',focus:'파일과 그래프 비교'}]}
        :{source:'keywords',route:'whole-kg-keyword-and-neighbours',title:'일반 질문',goal:'',method:'',
          scope:'질문의 핵심어로 지식그래프 전체에서 근거를 찾음.',queries:[],groups:[],checks:[],outline:[]}});
    }
    if(url.pathname==='/api/chat'){
      const {plan_id:id,...asked}=body;
      assert.equal(id,'plan'+String(plans.length).padStart(28,'0'));
      assert.deepEqual(asked,plans.at(-1),'The answer is asked with exactly the planned request');
      chats.push(asked);
      assert.ok(!body.question.includes('/Users/'),'Absolute path must not reach chat/web search');
      assert.ok(!JSON.stringify(body.history).includes('/Users/'),'Absolute path must not reach follow-up history');
      assert.ok(!body.question.includes('@"'),'Relative file references must be removed');
      return json(route,{snapshot_id:body.scope.snapshot_id,answer:'첨부 근거를 확인했습니다. [G2]',citations:[{id:'G2',kind:'file',node_id:null,label:'첨부 자료',excerpt:'확인된 내용'}],
        provider:'local',model:'mock-model',context:{attachments:body.attachments?.length?[{name:'첨부 자료',chars:42,partial:true}]:[]}});
    }
    throw new Error('Unexpected mutation: '+url.pathname);
  });
  const wait=fn=>page.waitForFunction(fn,null,{timeout:20000});
  const chips=()=>page.locator('.chat-file-chip');
  const newChat=()=>page.click('#chatNew');
  async function ask(question){await page.fill('#chatQuestion',question);await wait(()=>!document.querySelector('#chatSend').disabled);await page.click('#chatSend');await wait(()=>document.querySelector('#chatPending').hidden && !document.querySelector('#chatQuestion').disabled);}
  async function paste({text='',uri='',files=[]}={}){
    await page.locator('#chatQuestion').focus();
    await page.evaluate(({text,uri,files})=>{
      const input=document.querySelector('#chatQuestion'),data=new DataTransfer();
      if(text)data.setData('text/plain',text);if(uri)data.setData('text/uri-list',uri);
      for(const file of files)data.items.add(new File([file.content || 'synthetic evidence'],file.name,{type:'text/plain'}));
      const event=new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true});
      if(input.dispatchEvent(event) && text){input.setRangeText(text,input.selectionStart,input.selectionEnd,'end');input.dispatchEvent(new Event('input'));}
    },{text,uri,files});
  }
  try {
    await page.goto(base,{waitUntil:'domcontentloaded'});
    await wait(()=>window.PaperKG?.getContext().ready && document.querySelector('#chatProvider').options.length);
    // Button uses the native multiple-file picker and preserves attachments for follow-ups.
    const chooser=page.waitForEvent('filechooser');await page.click('#chatFileButton');
    await (await chooser).setFiles([{name:'a.md',mimeType:'text/markdown',buffer:Buffer.from('alpha')},{name:'long.md',mimeType:'text/markdown',buffer:Buffer.from('beta')}]);
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===2);
    assert.match(await chips().nth(1).innerText(),/일부 텍스트만 읽음/);
    await ask('첨부 파일을 비교해 줘');assert.equal(chats.at(-1).attachments.length,2);
    const firstIds=chats.at(-1).attachments;
    assert.match(await page.locator('.chat-message.assistant').last().innerText(),/관련 부분 발췌 42자/);
    assert.match(await page.locator('.chat-message.plan').last().innerText(),/첨부파일 질문 · 모델이 세운 계획/);
    assert.equal(await page.locator('.chat-message.plan details').last().evaluate(item=>item.open),false);
    await page.locator('.chat-message.plan summary').last().click();
    assert.equal(await page.locator('.chat-message.plan details').last().evaluate(item=>item.open),true);
    const planBox=page.locator('.chat-message.plan').last();
    assert.deepEqual(await planBox.locator('dt').allTextContents(),
      ['계획 전에 검토한 자료','답변 형식','근거 수집','계획이 고른 근거','더 찾을 검색어','확인할 사항','답변 구성']);
    // The planner read the attached files, and the box says so by name.
    const reviewed=await planBox.locator('dd').first().locator('li').allTextContents();
    assert.ok(reviewed.length>2 && reviewed.slice(2).every(item=>/^첨부파일 ‘.+’$/.test(item)),JSON.stringify(reviewed));
    await ask('차이를 더 설명해 줘');assert.deepEqual(chats.at(-1).attachments,firstIds);
    await newChat();assert.equal(await chips().count(),0);

    // @ directory traversal + quoted Korean/spaced paths, with keyboard selection.
    await page.fill('#chatQuestion','@do');await page.waitForSelector('#chatFiles [role=option]');
    await page.keyboard.press('Enter');
    assert.equal(await page.inputValue('#chatQuestion'),'@"docs/');
    await page.waitForSelector('#chatFiles [role=option]');await page.keyboard.press('Tab');
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===1);
    assert.equal(await page.inputValue('#chatQuestion'),'');
    assert.equal(await page.locator('#chatSend').isDisabled(),true,'Files alone require a question');
    await ask('문서를 요약해 줘');assert.equal(chats.at(-1).question,'문서를 요약해 줘');
    await newChat();

    // Direct paths are resolved on submit and never sent as question/history/web text.
    await ask('@"docs/한글 문서.md" "/Users/test/문서/공백 파일.pdf" 핵심을 알려줘');
    assert.equal(chats.at(-1).question,'핵심을 알려줘');assert.equal(chats.at(-1).attachments.length,2);
    await ask('다음 단계는?');assert.equal(chats.at(-1).attachments.length,2);
    // Attachments belong to the conversation's graph scope, not a global bag.
    await page.evaluate(()=>window.dispatchEvent(new CustomEvent('kg:context',{detail:{...window.PaperKG.getContext(),mode:'geography',label:'기관·국가',inspect:false}})));
    assert.equal(await chips().count(),0);
    await page.evaluate(()=>window.dispatchEvent(new CustomEvent('kg:context',{detail:{...window.PaperKG.getContext(),mode:'overview',label:'전체 관계',inspect:false}})));
    assert.equal(await chips().count(),2);
    await newChat();
    await paste({text:'/Users/test/문서/공백 파일.pdf'});
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===1);
    assert.equal(await page.inputValue('#chatQuestion'),'');
    await newChat();
    await paste({uri:'file:///Users/test/%ED%95%9C%EA%B8%80%20%ED%8C%8C%EC%9D%BC.md'});
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===1);
    assert.match(await chips().first().innerText(),/한글 파일.md/);await newChat();

    // Browser File payload wins over native fallback and cannot attach twice.
    const clipboardBefore=calls.filter(c=>c.path.endsWith('/clipboard')).length;
    await page.locator('#chatQuestion').dispatchEvent('keydown',{key:'v',ctrlKey:true});
    await paste({text:'paste.md',files:[{name:'paste.md'}]});
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===1);
    await page.waitForTimeout(350);
    assert.equal(calls.filter(c=>c.path.endsWith('/clipboard')).length,clipboardBefore);
    await newChat();

    // Finder filename-only and empty paste; ordinary text stays intact on 404.
    clipboardFiles=['Finder 문서.pdf'];await paste({text:'Finder 문서.pdf'});
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===1);
    assert.equal(await page.inputValue('#chatQuestion'),'');await newChat();
    await paste();await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===1);await newChat();
    clipboardFiles=[];await paste({text:'/api/chat 응답을 설명해줘'});
    await wait(()=>!document.querySelector('.chat-file-chip.loading'));
    assert.equal(await page.inputValue('#chatQuestion'),'/api/chat 응답을 설명해줘');assert.equal(await chips().count(),0);
    await newChat();

    // Slow file IO blocks sending; new conversation aborts and ignores late results.
    holdPath=true;await paste({text:'/Users/test/slow.md'});
    await wait(()=>!!document.querySelector('.chat-file-chip.loading'));
    await page.fill('#chatQuestion','읽어줘');assert.equal(await page.locator('#chatSend').isDisabled(),true);
    await newChat();assert.equal(await chips().count(),0);
    await json(held.route,metadata('slow.md')).catch(()=>{});held=null;
    await page.waitForTimeout(150);assert.equal(await chips().count(),0);
    // A pending keydown fallback cannot attach to the new conversation.
    clipboardFiles=['stale.pdf'];const countBefore=calls.length;
    await page.locator('#chatQuestion').dispatchEvent('keydown',{key:'v',metaKey:true});
    await newChat();await page.waitForTimeout(350);
    assert.equal(calls.length,countBefore);assert.equal(await chips().count(),0);
    // Ctrl+V without any browser paste event still supports Finder file URLs.
    await page.locator('#chatQuestion').dispatchEvent('keydown',{key:'v',ctrlKey:true});
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===1);
    await newChat();

    // Unsupported formats and too-large uploads are clear, removable failures.
    await page.setInputFiles('#chatFileInput',{name:'picture.png',mimeType:'image/png',buffer:Buffer.from('not an image')});
    assert.match(await chips().first().innerText(),/지원하지 않는/);
    await page.fill('#chatQuestion','질문');assert.equal(await page.locator('#chatSend').isDisabled(),true);
    await chips().first().getByRole('button').click();assert.equal(await chips().count(),0);
    await page.setInputFiles('#chatFileInput',{name:'huge.md',mimeType:'text/plain',buffer:Buffer.alloc(20*1024*1024+1,97)});
    assert.match(await chips().first().innerText(),/20MB/);await newChat();
    // A batch cannot silently send a ninth file. Successful reads remain reviewable.
    await page.setInputFiles('#chatFileInput',Array.from({length:9},(_,i)=>({name:'batch'+i+'.txt',mimeType:'text/plain',buffer:Buffer.from('evidence')})));
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===8 && !!document.querySelector('.chat-file-chip.error'));
    assert.match(await page.locator('.chat-file-chip.error').innerText(),/최대 8개/);
    await page.locator('.chat-file-chip.error button').click();
    clipboardFiles=[];await paste({text:'여덟 파일을 요약해 줘'});
    assert.equal(await chips().count(),8);assert.equal(await page.inputValue('#chatQuestion'),'여덟 파일을 요약해 줘');
    await ask('여덟 파일을 요약해 줘');assert.equal(chats.at(-1).attachments.length,8);await newChat();

    // # remains topic-only autocomplete; emails and remote URL fragments are text.
    await page.fill('#chatQuestion','#ai4s-neurups');await page.waitForSelector('#chatTopics [role=option]');
    assert.equal(await page.isVisible('#chatFiles'),false);await page.keyboard.press('Enter');
    assert.equal(await page.inputValue('#chatQuestion'),'#ai4s-neurips2026 ');
    await ask('a@b.com https://example.org/#science 관련 질문');assert.equal('attachments' in chats.at(-1),false);
    assert.deepEqual(errors,[]);
    await newChat();await page.setInputFiles('#chatFileInput',{name:'연구 노트.md',mimeType:'text/plain',buffer:Buffer.from('synthetic evidence')});
    await wait(()=>document.querySelectorAll('.chat-file-chip.ready').length===1);
    await page.fill('#chatQuestion','@docs/');await page.waitForSelector('#chatFiles [role=option]');
    await page.screenshot({path:'/tmp/kg-chat-files-verified.png'});
    console.log(JSON.stringify({passed:true,chatRequests:chats.length,planRequests:plans.length,
      fileRequests:calls.filter(c=>c.path.startsWith('/api/chat/files/')).length,browserErrors:errors}));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
