/* Chromium fixture, no model or network. Optional directory holds {question,result} JSON responses. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const cases=process.env.KG_READING_CASES;
const question='#science 2025년 물성 예측 방법을 비교해 줘.';
const synthetic={
  provider:'kg',status:'completed',answer:'**핵심 답변**\n검토한 방법입니다. [G2]\n데이터가 제한적입니다. [G1]',
  citations:[
    {id:'G1',kind:'graph',label:'범위',excerpt:'두 논문을 찾음'},
    {id:'G2',kind:'paper',label:'연구 A',node_id:'n2',url:'/papers/a/index.html',excerpt:'실험 결과',pdf_key:'ABC12345',has_text:true,evidence_role:'간접 근거'},
    {id:'G3',kind:'paper',label:'연구 B',node_id:'n3',url:'/papers/a%2Fsecret/index.html',pdf_key:'../../bad',has_text:true}
  ],
  context:{retrieval:'method',
    evidence_quality:{cited_papers:2,excerpt_papers:1,graph_sources:1,guidance:'수치를 확인하세요.',contrasts:[]},
    answer_scope:{label:'#science · 2025년',counts:[{label:'검색 범위',count:4},{label:'근거 논문',count:2}],exclusions:['중복 2편']},
    method_rows:[
      {ref:'G2',method:'모델 A',approach:'데이터를 학습한다.',effect:'<b>정확도</b> 85%',limit:''},
      {ref:'G3',method:'모델 B',approach:'추가 검증한다.',effect:'',limit:'평가 범위가 좁다.'},
      {ref:'G9',method:'잘못된 인용',approach:'표시 금지'}
    ]},
  presentation:{title:'리뷰 발췌',columns:['구분','근거'],rows:[{cells:['방법','실험 결과'],refs:['G2']}],figures:[]}
};

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.KG_TEST_BROWSER||undefined});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:1000}});
    page.setDefaultTimeout(5000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',r=>r.abort());
    const read=file=>fs.readFileSync(path.join(__dirname,file),'utf8');
    await page.route('http://localhost/',r=>r.fulfill({contentType:'text/html; charset=utf-8',
      body:read('index.html').replace(/<link [^>]*>|<script [^>]+><\/script>/g,'')}));
    await page.goto('http://localhost/');
    for(const file of ['style','reports','chat','answers','workspace']){
      const style=await page.addStyleTag({content:read(file+'.css')});
      if(file==='answers')await style.evaluate(el=>el.id='answerStyles');
    }
    await page.addStyleTag({content:'#chatMessages{scroll-behavior:auto}'});
    await page.evaluate(()=>{
      window.scope={snapshot_id:'fixture',ready:true,mode:'overview',label:'전체 관계'};
      window.revealed=[];window.calls=[];
      window.PaperKG={getContext:()=>window.inspected || scope,displayReferences(nodes){window.highlighted=nodes.map(n=>n.node_id);},
        relatedPapers:({snapshot_id,node_id})=>snapshot_id==='fixture' && node_id==='n2'?
          [{label:'관련 연구 <img src=x>',kind:'paper',node_id:'n9',relation:'근거 논문이 인용한 연구'}]:[],
        reveal:async({node_id,mode,topic})=>{revealed.push([node_id,mode,topic]);return true;}};
      window.fetch=async(url,options)=>{
        if(url==='/api/chat/config')return Response.json({available:true,default_provider:'local',
          providers:[{id:'local',execution:'local',label:'테스트 모델',available:true,settings:{}}]});
        if(url==='/api/chat/feedback'){window.rating=JSON.parse(options.body);return Response.json({saved:true});}
        if(url==='/api/answers/figure'){window.automaticFigure=true;throw Error('허용되지 않은 그림 생성');}
        if(url==='/api/chat')return Response.json({...fixture,snapshot_id:scope.snapshot_id});
        if(url!=='/api/chat/plan')throw Error('허용되지 않은 경로');
        calls.push(JSON.parse(options.body));
        if(fixture.provider==='local')return Response.json({snapshot_id:scope.snapshot_id,plan_id:'p'.repeat(32),
          plan:{source:'procedure',route:'institution-survey',title:'연구기관 동향'}});
        return Response.json({...fixture,snapshot_id:scope.snapshot_id});
      };
    });
    for(const file of ['answers.js','chat_files.js','feedback.js','chat.js'])await page.addScriptTag({path:path.join(__dirname,file)});
    for(const width of [1440,390]){
      await page.setViewportSize({width,height:1000});
      const examples=page.locator('.chat-suggestions button');
      assert.equal(await examples.count(),10);
      assert.equal(await page.locator('#chatMessages').evaluate(e=>e.scrollTop),0);
      if(cases)await page.locator('#chatPanel').screenshot({path:path.join(cases,'examples-'+width+'.png')});
      for(let i=0;i<await examples.count();i++){
        const choice=examples.nth(i), text=await choice.locator('span').innerText();
        if(cases && i<9){
          const record=JSON.parse(fs.readFileSync(path.join(cases,'ABCDEFGHI'[i]+'.json'),'utf8'));
          assert.equal(text,record.question);
        }
        await choice.click();
        assert.equal(await page.inputValue('#chatQuestion'),text);
        assert.ok(await page.locator('#chatQuestion').evaluate(e=>e===document.activeElement));
      }
      assert.equal(await page.evaluate(()=>calls.length),0);
      await page.click('#chatNew');
      await page.waitForFunction(()=>document.querySelector('#chatMessages').scrollTop===0);
    }
    await page.setViewportSize({width:1440,height:1000});
    const answer=page.locator('.chat-message.assistant');
    const ask=async(q,result)=>{
      await page.click('#chatNew');
      await page.evaluate(result=>{window.fixture=result;},result);
      await page.fill('#chatQuestion',q);
      await page.click('#chatSend');
      await answer.waitFor();
    };
    const noOverflow=async()=>assert.ok(await page.locator('#chatMessages').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
    await ask(question,synthetic);
    const methods=answer.locator('.answer-methods');
    assert.equal(await methods.locator('tbody tr').count(),2);
    assert.equal(await methods.locator('b').count(),0);
    assert.equal(await methods.locator('.method-role').innerText(),'간접 근거');
    assert.match(await methods.innerText(),/리뷰에서 미확인/);
    assert.doesNotMatch(await methods.innerText(),/표시 금지/);
    await answer.locator('.chat-reading-scope summary').click();
    assert.match(await answer.innerText(),/중복 2편/);
    assert.match(await answer.locator('.chat-quality summary').innerText(),/인용 논문 2편 중 발췌 1편/);
    await methods.locator('.chat-citation').first().click();
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.ref),'G2');
    await answer.locator('.chat-feedback summary').click();
    assert.equal(await answer.locator('.chat-feedback input').isChecked(),false);
    await answer.locator('.chat-feedback button').click();
    await page.waitForFunction(()=>window.rating);
    assert.deepEqual(await page.evaluate(()=>rating),{rating:'helpful',route:'method'});
    await answer.locator('.chat-show-papers').click();
    const papers=answer.locator('.chat-paper-list');
    assert.equal(await papers.locator('.paper-pdf').getAttribute('href'),'zotero://open-pdf/library/items/ABC12345');
    assert.equal(await papers.locator('.paper-text').getAttribute('href'),'http://localhost/papers/a/text.md');
    assert.equal(await papers.locator('li').last().locator('a').count(),0);
    await page.evaluate(()=>{window.inspected={...scope,mode:'topic',topic:'science',inspect:true};});
    await answer.locator('.chat-show-related').click();
    const related=answer.locator('.chat-related-list');
    assert.equal(await related.locator('img').count(),0);
    assert.match(await related.innerText(),/인용한 연구/);
    await related.locator('button').click();
    assert.deepEqual(await page.evaluate(()=>revealed),[['n9','topic','science']]);
    await answer.locator('.chat-reading-tray select').selectOption('n3');
    assert.match(await related.innerText(),/직접 연결된 논문이 없습니다/);
    await page.fill('#chatQuestion','보존할 초안');
    await answer.locator('.chat-deepen').click();
    assert.equal(await page.inputValue('#chatQuestion'),'보존할 초안');
    await page.fill('#chatQuestion','');
    await answer.locator('.chat-deepen').click();
    assert.ok((await page.inputValue('#chatQuestion')).startsWith(question+'\n\n'));
    assert.ok(await page.locator('#chatDeepNote').isVisible());
    assert.equal(await page.evaluate(()=>calls.length),1);
    await page.click('#chatSend');
    await page.waitForFunction(()=>calls.length===2);
    const follow=await page.evaluate(()=>calls.at(-1));
    assert.equal(follow.deepen,question);
    assert.equal(follow.scope.mode,'overview');
    assert.equal(follow.provider,'local');
    assert.ok(!follow.web_search && !follow.attachments);
    assert.doesNotMatch(JSON.stringify(follow.history),/정확도|소장 원문|검색 범위/);
    for(const width of [1440,390]){
      await page.setViewportSize({width,height:1000});
      await ask(question,synthetic);
      await noOverflow();
      assert.equal(await answer.locator('.answer-verification-notice').count(),0);
      assert.equal(await answer.locator('.survey-supplement').count(),0);
      if(width===390)assert.equal(await methods.locator('tbody td').first().evaluate(e=>getComputedStyle(e,'::before').content),'"작동 원리"');
      const verification='검증한 문단 2개를 표시합니다. 인용을 확인할 수 없는 문단 1개를 제외했습니다.';
      await ask(question,{...synthetic,presentation:{...synthetic.presentation,verification_notice:verification}});
      await noOverflow();
      assert.deepEqual(await answer.locator('.answer-verification-notice').allTextContents(),[verification]);
      assert.ok(await answer.locator('.answer-verification-notice ~ .chat-conclusion').isVisible());
      if(!cases)continue;
      for(const letter of 'ABCDEFGHI'){
        const {question:q,result}=JSON.parse(fs.readFileSync(path.join(cases,letter+'.json'),'utf8'));
        await ask(q,result);
        await noOverflow();
        assert.ok((await answer.locator('.chat-conclusion').innerText()).includes('핵심 답변'));
        assert.equal(await methods.locator('tbody tr').count(),result.context.method_rows?.length||0);
        assert.ok(await answer.locator('.chat-reading-scope').isVisible());
        if(['B','D','I'].includes(letter)) {
          await page.locator('#chatPanel').screenshot({path:path.join(cases,letter+'-'+width+'.png')});
          if(letter==='B'){
            await methods.evaluate(e=>e.scrollIntoView({block:'start'}));
            await page.locator('#chatMessages').screenshot({path:path.join(cases,'methods-'+width+'.png')});
          }
        }
        await answer.locator('.chat-show-papers').click();
        assert.equal(await papers.locator('.paper-text').count(),result.citations.filter(c=>c.kind==='paper' && c.has_text).length);
      }
    }
    const excerpt='리뷰 원문 <img src=x> [G2]\n**결과를 그대로 보존**';
    const supplement=[
      {id:'G4',kind:'paper',node_id:'n4',label:'보충 논문 A <script>',url:'/papers/supplement/index.html',
        bibliography:{text:'저자, 보충 논문 A, DOI 10.1234/example',url:'https://doi.org/10.1234/example'},
        pdf_key:'ABCD1234',has_text:true,affiliations:['보충 연구소'],reason:'validation',sections:[
          {label:'개요',text:excerpt,line:23},{label:'한계',text:'외부 검증 필요',line:34}]},
      {id:'G5',kind:'paper',node_id:'n5',label:'보충 논문 B',url:'javascript:alert(1)',reviewURL:'javascript:alert(2)',
        reason:'not_cited',sections:[]},
      {id:'G2',kind:'paper',node_id:'n2',label:'이미 인용된 논문',reason:'validation',sections:[]}
    ];
    const survey={...synthetic,context:{retrieval:'institution-survey',
      additional_papers:[{node_id:'n6',label:'검색 후보 C'}]},
      presentation:{...synthetic.presentation,survey_supplement:supplement}};
    async function checkSupplement(container,chat=false){
      const group=container.locator('.survey-supplement');
      assert.equal(await group.locator('h2').innerText(),'보충 참고문헌과 리뷰 발췌');
      assert.equal(await group.locator('.supplement-counts').innerText(),'본문 인용 2편 · 보충 자료 2편');
      const items=group.locator('li');
      assert.equal(await items.count(),2);
      assert.match(await items.first().innerText(),/인용 검증을 통과하지 못해 제외/);
      assert.match(await items.first().innerText(),/보충 연구소/);
      assert.match(await items.last().innerText(),/본문에서 인용하지 않았습니다/);
      assert.match(await items.last().innerText(),/서지정보만 표시/);
      assert.equal(await items.last().locator('a').count(),0);
      assert.equal(await items.first().locator('.paper-title').getAttribute('href'),'http://localhost/papers/supplement/index.html');
      assert.equal(await group.locator('img,script,.chat-citation,[data-ref],a[href^="#ref-"]').count(),0);
      assert.match(await group.locator('summary').innerText(),/Paper Curation 리뷰 발췌 2건/);
      if(chat)await group.locator('summary').click();
      else {
        assert.match(await group.locator('.paper-details').innerText(),/DOI 10.1234\/example/);
        assert.equal(await group.locator('.paper-public').getAttribute('href'),'https://doi.org/10.1234/example');
        assert.equal(await group.locator('.paper-pdf').getAttribute('href'),'zotero://open-pdf/library/items/ABCD1234');
        assert.equal(await group.locator('.paper-text').getAttribute('href'),'http://localhost/papers/supplement/text.md');
      }
      assert.ok(await group.locator('blockquote').first().isVisible());
      assert.deepEqual(await group.locator('blockquote').allTextContents(),[excerpt,'외부 검증 필요']);
      assert.match(await group.innerText(),/개요 · 리뷰 23행/);
      assert.doesNotMatch(await group.innerText(),/검색 후보|이미 인용/);
      assert.match(await container.innerText(),/검색 결과에만 포함/);
    }
    await ask('기관 연구 결과 정리',survey);
    await checkSupplement(answer,true);
    await noOverflow();
    assert.deepEqual(await page.evaluate(()=>highlighted),['n2','n3']);
    assert.equal(await answer.locator('.chat-evidence [data-ref]').count(),3);
    await answer.locator('.answer-expand').click();
    const preview=page.locator('.answer-preview .answer-report');
    await checkSupplement(preview);
    assert.equal(await preview.locator('.answer-ref').count(),3);
    const downloading=page.waitForEvent('download');
    await page.locator('.answer-preview-bar button').first().click();
    const saved=fs.readFileSync(await (await downloading).path(),'utf8');
    const offline=await browser.newPage();
    await offline.route('**/*',route=>route.abort());
    await offline.setContent(saved);
    await checkSupplement(offline.locator('.answer-report'));
    assert.equal(await offline.locator('script,#ref-G4,#ref-G5').count(),0);
    await offline.close();
    await page.locator('.answer-preview-bar button').last().click();
    await page.fill('#chatQuestion','다음 질문');
    await page.click('#chatSend');
    await page.waitForFunction(()=>calls.at(-1).question==='다음 질문');
    const history=await page.evaluate(()=>calls.at(-1).history);
    assert.equal(history.at(-1).content,synthetic.answer);
    assert.doesNotMatch(JSON.stringify(history),/보충 논문|리뷰 원문|검색 후보/);
    await page.selectOption('#chatFigure','banana');
    await ask('기관 참고문헌 확인',{...survey,provider:'local',answer_id:'s'.repeat(32),
      context:{...survey.context,survey_supplement_only:true},
      answer:'**검색 범위**\n기관 논문을 찾았습니다. [G1]',citations:[synthetic.citations[0]],
      presentation:{rows:[],figures:[],survey_supplement:supplement.slice(0,2)}});
    assert.equal(await answer.locator('.supplement-counts').innerText(),'본문 인용 0편 · 보충 자료 2편');
    assert.deepEqual(await page.evaluate(()=>highlighted),[]);
    await answer.locator('.chat-show-papers').click();
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.ref),'G1');
    assert.equal(await answer.locator('.chat-show-related,.chat-deepen').count(),0);
    assert.equal(await page.evaluate(()=>!!window.automaticFigure),false);
    assert.deepEqual(errors,[]);
    console.log('Conclusion, scope, methods, citation links, graph neighbours and editable follow-up passed at 1440px and 390px.'+(cases?' 9 local replies replayed per width.':''));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
