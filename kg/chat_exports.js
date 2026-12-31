/* Export from the current conversation, never from a rendered or streaming DOM fragment. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const formats=window.KGConversationExport;
  const shorten=(s,n)=>Array.from(String(s || '').replace(/\s+/g,' ').trim()).slice(0,n).join('');
  function name(title,extension) {
    const stamp=new Date().toISOString().slice(0,19).replace(/[T:]/g,'-');
    const slug=shorten(title,55).replace(/[/\\:*?"<>|\x00-\x1f]/g,' ').replace(/\s+/g,'-');
    return ['KG',stamp,slug].filter(Boolean).join('_')+'.'+extension;
  }
  function download(text,title,ext,type) {
    const link=document.createElement('a');
    const url=URL.createObjectURL(new Blob([text],{type:type+';charset=utf-8'}));
    link.href=url;
    link.download=name(title,ext);
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(()=>URL.revokeObjectURL(url),30000);
  }
  async function post(action,body) {
    const response=await fetch('/api/chat/export/'+action,{
      method:'POST',mode:'same-origin',redirect:'error',cache:'no-store',
      headers:{'Content-Type':'application/json'},body:JSON.stringify(body),
    });
    if(!response.ok) {
      const info=await response.json().catch(()=>({}));
      throw new Error(typeof info.error==='string' ? info.error : '내보내기에 실패했습니다. KG 서버 상태를 확인해 주세요.');
    }
    return response;
  }
  function init() {
    const select=$('chatExportScope');
    if(!formats || !select)return;
    const note=$('chatExportNote'), audioButton=$('chatExportAudio'), taskButton=$('chatAudioTask');
    const buttons=[$('chatExportMd'),$('chatExportHtml'),$('chatExportObsidian')];
    const dialog=$('kgAudioDialog'), form=$('kgAudioForm'), player=$('kgAudioPlayer');
    const generate=$('kgAudioGenerate'), status=$('kgAudioStatus'), link=$('kgAudioDownload');
    const tasks=new WeakMap();
    let owner, count=0, lastAnswer, saving=false, generating=null, preview=null, audioURL=null;
    function report(text,error=false) {
      note.replaceChildren(text);
      note.toggleAttribute('data-error',error);
      note.hidden=!text;
    }
    function controls() {
      select.disabled=count<2 || saving;
      for(const b of buttons)b.disabled=!count || saving;
      const task=tasks.get(owner);
      audioButton.disabled=!count || Boolean(generating && generating!==task);
      audioButton.title=generating && generating!==task ? '다른 대화의 오디오를 생성하고 있습니다.' : '오디오 오버뷰 만들기';
      taskButton.hidden=!task;
      if(task)taskButton.textContent=(task.busy ? '오디오 생성 중' : task.blob ? 'MP3 듣기 · 저장' : '오디오 오류 확인')+'  ·  '+shorten(task.title,42);
    }
    function update(next) {
      const pairs=formats.completedPairs(next.messages);
      if(owner!==next || pairs.length!==count || lastAnswer!==pairs.at(-1)?.answer) {
        if(owner!==next && dialog.open)dialog.close();
        owner=next;
        count=pairs.length;
        lastAnswer=pairs.at(-1)?.answer;
        report('');
        select.replaceChildren(new Option(count ? '대화 전체 · '+count : '대화 전체','all'));
        pairs.forEach(({question},i)=>select.add(new Option((i+1)+'. '+shorten(question.content,48),String(i))));
      }
      controls();
      if(dialog.open && preview && !generate.disabled && !canGenerate(preview))paintAudio(preview);
    }
    function selection() {
      // Re-read at click time to include figures added after an answer first appeared.
      const pairs=formats.completedPairs(owner.messages);
      return select.value==='all' ? pairs : pairs.slice(Number(select.value),Number(select.value)+1);
    }
    const snapshot=pairs=>formats.collect(pairs.flatMap(p=>[p.question,p.answer]));
    select.onchange=()=>report('');
    async function save(kind) {
      if(saving)return;
      const current=owner;
      saving=true;
      controls();
      try {
        const turns=snapshot(selection());
        if(!turns.length)return;
        const title=shorten(formats.title(turns),120) || 'KG 대화';
        if(kind==='obsidian') {
          report('Obsidian에 저장하는 중…');
          const markdown=formats.markdown(turns,{obsidian:true});
          if(Array.from(markdown).length>1000000)throw new Error('노트가 너무 깁니다. 문답을 하나씩 선택해 저장해 주세요.');
          const result=await (await post('obsidian',{title,markdown})).json();
          if(result.vault!=='docs' || typeof result.path!=='string' || !/^notes\/kg\/[^/\\\x00-\x1f]+\.md$/i.test(result.path))
            throw new Error('저장 위치를 확인하지 못했습니다. docs/notes/kg 폴더를 확인해 주세요.');
          if(current!==owner)return;
          report('저장됨 · '+result.path);
          const open=document.createElement('a');
          open.textContent='Obsidian에서 열기 ↗';
          open.href='obsidian://open?vault=docs&file='+encodeURIComponent(result.path);
          note.append(open);
          return;
        }
        if(kind==='html') {
          report('그림과 참고문헌을 HTML에 담는 중…');
          const html=await formats.html(turns);
          download(html,title,'html','text/html');
        } else {
          download(formats.markdown(turns),title,'md','text/markdown');
        }
        if(current===owner)report('문답 '+turns.length+'건 · .'+kind+' 다운로드를 시작했습니다.');
      } catch(e) {
        if(current===owner)report(e instanceof TypeError ? '저장하지 못했습니다. KG 서버 연결을 확인해 주세요.' : e.message,true);
      } finally {
        saving=false;
        controls();
      }
    }
    buttons.forEach((button,i)=>{button.onclick=()=>save(['md','html','obsidian'][i]);});
    function releasePlayer() {
      if(!audioURL)return;
      player.pause();
      player.removeAttribute('src');
      player.load();
      link.removeAttribute('href');
      URL.revokeObjectURL(audioURL);
      audioURL=null;
    }
    const allowed=({question,answer})=>!question.archived && !answer.archived && !question.localOnly && !answer.localOnly;
    function canGenerate(task) {
      // A graph refresh or history rollover can invalidate a still-open preview.
      const live=formats.completedPairs(owner.messages).filter(p=>task.sources.has(p.answer));
      return live.length===task.count && live.every(allowed);
    }
    function paintAudio(task) {
      releasePlayer();
      const expired=!canGenerate(task);
      $('kgAudioSummary').textContent=task.title+' · 문답 '+task.count+'건';
      $('kgAudioText').textContent=task.text;
      $('kgAudioOptions').disabled=generate.disabled=!!task.busy || expired;
      generate.textContent=task.busy ? '생성 중…' : task.blob ? '새로 생성' : '오디오 생성';
      status.toggleAttribute('data-error',Boolean(task.error) || expired);
      status.textContent=task.busy ? '대본과 음성을 만들고 있습니다. 이 탭을 열어 두면 창을 닫아도 계속 진행됩니다.'
        : expired ? '더 이상 전송할 수 없는 문답입니다. 현재 대화에서 다른 문답을 선택해 주세요.'
        : task.error || (task.blob ? '오디오가 준비됐습니다.' : '');
      $('kgAudioResult').hidden=!task.blob;
      if(task.blob) {
        audioURL=URL.createObjectURL(task.blob);
        player.src=audioURL;
        link.href=audioURL;
        link.download=task.filename;
      }
    }
    function show(task) {
      preview=task;
      $('kgAudioSource').open=false;
      if(task.options)for(const [key,value] of Object.entries(task.options))form.elements[key].value=value;
      paintAudio(task);
      dialog.showModal();
    }
    taskButton.onclick=()=>show(tasks.get(owner));
    audioButton.onclick=()=>{
      const current=tasks.get(owner);
      if(current?.busy)return show(current);
      try {
        const pairs=selection();
        if(!pairs.length)return;
        if(!pairs.every(allowed))
          return report('갱신 전 문답과 로컬 전용 원문은 Gemini에 전송하지 않습니다. 다른 문답을 선택해 주세요.',true);
        const turns=snapshot(pairs);
        const text=formats.transcript(turns);
        if(!text.trim())return report('오디오로 만들 문답이 없습니다.',true);
        if(Array.from(text).length>100000)return report('대화가 10만 자를 넘습니다. 문답을 하나씩 선택해 주세요.',true);
        report('');
        show(current?.text===text && canGenerate(current) ? current : {
          title:shorten(formats.title(turns),100) || 'KG 대화',count:turns.length,text,
          sources:new WeakSet(pairs.map(p=>p.answer))
        });
      } catch {report('오디오용 문답을 준비하지 못했습니다.',true);}
    };
    $('kgAudioClose').onclick=()=>dialog.close();
    dialog.addEventListener('close',()=>{
      if(dialog.open)return;
      releasePlayer();
      preview=null;
      $('kgAudioText').textContent='';
      $('kgAudioSummary').textContent='';
    });
    form.onsubmit=async event=>{
      event.preventDefault();
      if(!preview || generating || !dialog.open)return;
      if(!canGenerate(preview))return paintAudio(preview);
      const task=preview, current=owner;
      const {language,speakers,minutes}=form.elements;
      task.options={language:language.value,speakers:Number(speakers.value),minutes:Number(minutes.value)};
      task.busy=true;
      task.error='';
      generating=task;
      tasks.set(current,task);
      controls();
      paintAudio(task);
      try {
        const response=await post('audio',{allow_online:true,transcript:task.text,...task.options});
        const blob=await response.blob();
        if(!blob.size || blob.type.split(';')[0]!=='audio/mpeg')throw new Error('MP3 파일을 확인할 수 없습니다.');
        task.blob=blob;
        task.filename=name(task.title,'mp3');
      } catch(e) {
        task.error=e instanceof TypeError ? '서버 연결이 끊겼습니다. 이미 요청한 생성에 요금이 발생했을 수 있습니다.' : e.message;
        if(task.blob)task.error+=' 아래 MP3는 이전에 생성한 파일입니다.';
      } finally {
        generating=null;
        task.busy=false;
        controls();
        if(preview===task && dialog.open)paintAudio(task);
      }
    };
    window.addEventListener('pagehide',releasePlayer);
    return {update,clear(thread){tasks.delete(thread);if(thread===owner && dialog.open)dialog.close();}};
  }
  window.KGChatExports={init};
})();
