/* Local file references. Only opaque attachment IDs leave this controller for chat. */
(() => {
  'use strict';
  const MAX_FILES=8, MAX_BYTES=20*1024*1024;
  const EXTENSIONS='txt|md|markdown|csv|tsv|json|jsonl|yaml|yml|toml|ini|cfg|log|py|js|mjs|cjs|ts|tsx|jsx|css|html|htm|xml|rst|tex|sql|r|sh|zsh|bash|c|h|cc|cpp|hpp|java|go|rs|swift|kt|ipynb|bib|srt|vtt|org|adoc|typ|vue|svelte|scss|less|rb|php|jl|m|pdf|docx|hwpx';
  const supported=new RegExp('\\.(?:'+EXTENSIONS+')$','i');
  const supportedFile=name=>supported.test(name) || /^(?:readme|license|makefile|dockerfile)$/i.test(name);
  function element(tag, cls, text) {
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(text!==undefined)node.textContent=text;
    return node;
  }
  function localPath(value) {
    let path=value.trim().replace(/^(["'])([\s\S]*)\1$/,'$2');
    if(/^file:\/\//i.test(path)) {
      try {
        const url=new URL(path);
        if(url.hostname && url.hostname!=='localhost')throw new Error();
        path=decodeURIComponent(url.pathname);
      } catch(_) {throw new Error('로컬 파일 주소를 읽지 못했습니다. 파일 첨부 버튼을 사용해 주세요.');}
    }
    return path;
  }
  function references(text) {
    // Quoted paths preserve spaces. Unquoted absolute paths can include spaces up to
    // a supported extension; URLs/emails have no leading whitespace boundary here.
    const absolute='(?:file:\\/\\/|~\\/|\\/)';
    const spaced=absolute+'[^\\n"\'<>]*?\\.(?:'+EXTENSIONS+')(?=$|[\\s),;])';
    const pattern=new RegExp('(^|[\\s(])(?:@(?:"([^"\\n]+)"|\'([^\'\\n]+)\'|([^\\s"\'<>]+))|"('+absolute+'[^"\\n]+)"|\'('+absolute+'[^\'\\n]+)\'|('+spaced+'|'+absolute+'[^\\s"\'<>]+))','gi');
    return [...text.matchAll(pattern)].map(m=>({start:m.index+m[1].length,end:m.index+m[0].length,
      path:localPath(m.slice(2).find(v=>v!==undefined))}));
  }
  function withoutReferences(text, refs) {
    for(const ref of [...refs].reverse())text=text.slice(0,ref.start)+text.slice(ref.end);
    return text.replace(/[ \t]{2,}/g,' ').trim();
  }
  window.KGChatFiles={init({input,changed,hideTopics}) {
    const $=s=>document.querySelector(s), list=$('#chatAttachments'), picker=$('#chatFileInput');
    const choices=$('#chatFiles'), button=$('#chatFileButton');
    picker.accept=EXTENSIONS.split('|').map(ext=>'.'+ext).join(',');
    const states=new Map();
    let key='',disabled=false,serial=0,searchTimer=null,searchController=null,mention=null,highlighted=0,pasteTimer=null;
    const state=(id=key)=>{
      if(!states.has(id))states.set(id,{entries:[],controllers:new Set(),preparing:false,epoch:0});
      return states.get(id);
    };
    function notify(id=key) {if(id===key){render();changed();}}
    function hide() {
      ++serial;clearTimeout(searchTimer);searchController?.abort();searchController=null;
      choices.hidden=true;mention=null;
      if(input.getAttribute('aria-activedescendant')?.startsWith('chatFileChoice'))input.removeAttribute('aria-activedescendant');
    }
    function render() {
      list.replaceChildren();
      for(const entry of state().entries) {
        const row=element('div','chat-file-chip '+entry.status);
        const info=element('span','chat-file-info');
        info.append(element('strong','',entry.name));
        info.append(element('span','chat-file-detail',entry.status==='loading'?'파일 읽는 중…':entry.error ||
          (entry.truncated?'긴 파일 · 일부 텍스트만 읽음':`${Number(entry.chars || 0).toLocaleString('ko-KR')}자 읽음`)));
        const remove=element('button','', '×');remove.type='button';remove.disabled=disabled;
        remove.setAttribute('aria-label',entry.name+' 첨부 제거');
        remove.onclick=()=>{
          entry.controller?.abort();
          state().entries=state().entries.filter(item=>item!==entry);notify();
        };
        row.append(info,remove);list.append(row);
      }
      list.hidden=!state().entries.length;
      button.disabled=disabled || state().entries.length>=MAX_FILES;
      picker.disabled=disabled;
    }
    async function api(action, body, controller) {
      const response=await fetch('/api/chat/files/'+action,{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(body),signal:AbortSignal.any([controller.signal,AbortSignal.timeout(120000)])});
      const data=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(typeof data.error==='string'?data.error:data.error?.message || '파일을 읽지 못했습니다. 다시 첨부해 주세요.');
      return data;
    }
    function validMetadata(data) {
      if(!data || typeof data.id!=='string' || !data.id || typeof data.name!=='string')throw new Error('첨부 결과를 읽지 못했습니다. 다시 첨부해 주세요.');
      return data;
    }
    function addError(message,id=key,name='파일 첨부') {
      const s=state(id);
      const existing=s.entries.find(e=>e.status==='error' && e.error===message && e.name===name);
      if(!existing)s.entries.push({status:'error',name,error:message});
      notify(id);
    }
    function ensureSlot(s) {
      if(s.entries.length>=MAX_FILES)throw new Error('파일은 대화마다 최대 8개까지 첨부할 수 있습니다. 기존 첨부를 제거해 주세요.');
    }
    async function add(action,body,name,dedup,id=key) {
      const s=state(id), previous=s.entries.find(e=>e.dedup===dedup && e.status!=='error');
      if(previous)return previous.promise || previous;
      ensureSlot(s);
      const entry={name,dedup,status:'loading',controller:new AbortController()};
      const epoch=s.epoch;
      s.entries.push(entry);s.controllers.add(entry.controller);notify(id);
      entry.promise=(async()=>{
        try {
          const payload=typeof body==='function'?await body():body;
          const data=validMetadata(await api(action,payload,entry.controller));
          if(s.epoch!==epoch || !s.entries.includes(entry))return null;
          const duplicate=s.entries.find(e=>e!==entry && e.id===data.id);
          if(duplicate){s.entries=s.entries.filter(e=>e!==entry);return duplicate;}
          Object.assign(entry,data,{status:'ready'});return entry;
        } catch(error) {
          if(s.epoch===epoch && s.entries.includes(entry)) {
            entry.status='error';entry.error=error.name==='AbortError'?'파일 읽기를 중지했습니다. 다시 첨부해 주세요.':error.message;
          }
          return null;
        } finally {s.controllers.delete(entry.controller);notify(id);}
      })();
      return entry.promise;
    }
    async function addPath(path,id=key) {
      try{path=localPath(path);return await add('path',{path},path.split('/').filter(Boolean).at(-1) || '파일','path:'+path,id);}
      catch(error){addError(error.message,id);return null;}
    }
    function readFile(file) {
      return new Promise((resolve,reject)=>{
        const reader=new FileReader();
        reader.onload=()=>resolve({name:file.name,data:String(reader.result).split(',')[1]});
        reader.onerror=()=>reject(new Error('선택한 파일을 읽지 못했습니다. 다시 선택해 주세요.'));
        reader.readAsDataURL(file);
      });
    }
    async function upload(files,id=key) {
      const s=state(id),epoch=s.epoch;
      for(const file of files) {
        if(disabled || s.epoch!==epoch)break;
        if(file.size>MAX_BYTES){addError('파일당 최대 20MB까지 첨부할 수 있습니다.',id,file.name);continue;}
        if(!supportedFile(file.name)){addError('지원하지 않는 파일 형식입니다. PDF·DOCX·HWPX·HTML·MD(Markdown)·텍스트 파일을 선택해 주세요.',id,file.name);continue;}
        try {await add('upload',()=>readFile(file),file.name,`upload:${file.name}:${file.size}:${file.lastModified}`,id);}
        catch(error){addError(error.message,id);break;}
      }
    }
    async function clipboard(id=key,quiet=false) {
      const s=state(id);
      if(s.entries.some(e=>e.dedup==='clipboard' && e.status==='loading'))return;
      try {ensureSlot(s);}catch(error){if(!quiet)addError(error.message,id);return false;}
      const entry={name:'복사한 파일',dedup:'clipboard',status:'loading',controller:new AbortController()},epoch=s.epoch;
      s.entries.push(entry);s.controllers.add(entry.controller);notify(id);
      try {
        const data=await api('clipboard',{},entry.controller);
        if(s.epoch!==epoch || !s.entries.includes(entry))return;
        if(!Array.isArray(data.files))throw new Error('복사된 파일 정보를 읽지 못했습니다.');
        if(!data.files.length) {
          s.entries=s.entries.filter(e=>e!==entry);
          if(!quiet)addError('복사된 파일을 찾지 못했습니다. Finder에서 파일을 복사하거나 파일 첨부 버튼을 사용해 주세요.',id);
          return false;
        }
        const files=data.files.map(validMetadata);
        if(s.entries.length-1+files.filter(f=>!s.entries.some(e=>e.id===f.id)).length>MAX_FILES)throw new Error('파일은 대화마다 최대 8개까지 첨부할 수 있습니다.');
        s.entries=s.entries.filter(e=>e!==entry);
        for(const file of files)if(!s.entries.some(e=>e.id===file.id))s.entries.push({...file,status:'ready'});
        return true;
      } catch(error) {
        if(s.epoch===epoch && s.entries.includes(entry)) {
          if(quiet)s.entries=s.entries.filter(e=>e!==entry);
          else {entry.status='error';entry.error=error.message;}
        }
        return false;
      } finally {s.controllers.delete(entry.controller);notify(id);}
    }
    function token() {
      const pos=input.selectionStart;
      if(disabled || pos!==input.selectionEnd)return null;
      const m=input.value.slice(0,pos).match(/(?:^|\s)@(?:"([^"\n]*)|'([^'\n]*)|([^\s"']*))$/);
      if(!m)return null;
      const query=m[1] ?? m[2] ?? m[3], quote=m[1]!==undefined?'"':m[2]!==undefined?"'":'';
      const suffix=input.value.slice(pos), tail=quote?suffix.match(new RegExp('^[^'+quote+'\\n]*'+quote+'?'))[0]:suffix.match(/^[^\s]*/)[0];
      return {query,start:pos-query.length-1-(quote?1:0),end:pos+tail.length};
    }
    function select(index) {
      const options=choices.querySelectorAll('[role=option]');
      if(!options.length)return;
      highlighted=(index+options.length)%options.length;
      options.forEach((node,i)=>node.setAttribute('aria-selected',String(i===highlighted)));
      input.setAttribute('aria-activedescendant',options[highlighted].id);options[highlighted].scrollIntoView({block:'nearest'});
    }
    function suggest() {
      hide();const found=token();if(!found)return;
      hideTopics();const request=serial,origin=key;
      searchTimer=setTimeout(async()=>{
        const controller=new AbortController();searchController=controller;
        try {
          const data=await api('search',{query:found.query},controller);
          if(request!==serial || key!==origin || disabled)return;
          mention=found;choices.replaceChildren();
          choices.append(element('div','chat-files-base','paper-curation에서 파일 선택'));
          for(const [index,item] of (data.items || []).entries()) {
            if(typeof item.path!=='string' || typeof item.name!=='string')continue;
            const option=element('button','',`${item.directory?'▸':'↳'} ${item.name}`);
            option.type='button';option.id='chatFileChoice'+index;option.setAttribute('role','option');
            option.onmousedown=e=>e.preventDefault();
            option.onclick=async()=>{
              const current=mention;if(!current || disabled)return;
              const original=input.value,origin=key;
              hide();
              if(item.directory) {
                input.setRangeText('@"'+item.path.replace(/\/$/,'')+'/',current.start,current.end,'end');
                input.focus();input.dispatchEvent(new Event('input'));return;
              }
              const result=await addPath(item.path,origin);
              if(result && origin===key && input.value===original){input.setRangeText('',current.start,current.end,'end');input.dispatchEvent(new Event('input'));}
              if(origin===key)input.focus();
            };
            choices.append(option);
          }
          if(!choices.querySelector('[role=option]'))choices.append(element('div','chat-files-base','일치하는 파일이 없습니다. 경로를 확인해 주세요.'));
          choices.hidden=false;select(0);
        } catch(error) {
          if(controller.signal.aborted || request!==serial)return;
          choices.replaceChildren(element('div','chat-files-base',error.message));choices.hidden=false;
        }
      },160);
    }
    async function prepare(text,id=key) {
      const s=state(id),epoch=s.epoch,refs=references(text);
      s.preparing=true;hide();notify(id);
      try {
        for(const ref of refs) {
          if(s.epoch!==epoch)throw new Error('첨부 준비를 중지했습니다.');
          if(!await addPath(ref.path,id))throw new Error('읽지 못한 첨부 파일을 확인해 주세요.');
        }
        if(s.epoch!==epoch)throw new Error('첨부 준비를 중지했습니다.');
        if(s.entries.some(e=>e.status!=='ready'))throw new Error('첨부 파일의 로딩 또는 오류를 확인해 주세요.');
        const question=withoutReferences(text,refs);
        if(!question)throw new Error('파일과 함께 질문을 입력해 주세요.');
        return {question,ids:s.entries.map(e=>e.id),names:s.entries.map(e=>e.name)};
      } finally {s.preparing=false;notify(id);}
    }
    button.onclick=()=>picker.click();
    picker.onchange=()=>{const files=[...picker.files];picker.value='';hide();void upload(files);};
    input.addEventListener('paste',event=>{
      clearTimeout(pasteTimer);pasteTimer=null;
      if(disabled)return;
      const data=event.clipboardData;if(!data)return;
      const files=[...data.files];
      if(!files.length)for(const item of data.items || [])if(item.kind==='file'){const file=item.getAsFile();if(file)files.push(file);}
      if(files.length){event.preventDefault();hide();void upload(files);return;}
      const plain=data.getData('text/plain'),uri=data.getData('text/uri-list');
      const paths=(uri || plain).split(/\r?\n/).filter(v=>v.trim() && !v.startsWith('#'));
      const isPath=value=>{
        const text=value.trim();
        return /^file:\/\//i.test(text) || /^["'](?:\/|~\/)[\s\S]+["']$/.test(text) ||
          /^(?:\/|~\/)[^\n]*\.[a-z0-9]{1,12}$/i.test(text);
      };
      if(paths.length && paths.every(isPath)) {
        event.preventDefault();hide();const origin=key;
        const s=state(origin),epoch=s.epoch;
        void (async()=>{for(const path of paths){if(s.epoch!==epoch)return;await addPath(path,origin);}})();return;
      }
      if(!plain && !uri){event.preventDefault();hide();void clipboard();}
      else if(plain) {
        // Finder sometimes exposes only a filename as text. Let normal text paste
        // happen immediately, and remove that exact insertion only if native file
        // URLs were found and the user has not since edited/moved to another draft.
        const origin=key,s=state(),epoch=s.epoch,original=input.value,start=input.selectionStart,end=input.selectionEnd;
        const expected=original.slice(0,start)+plain+original.slice(end),caret=start+plain.length;
        void clipboard(origin,true).then(found=>{
          if(found && key===origin && s.epoch===epoch && input.value===expected && input.selectionStart===caret && input.selectionEnd===caret) {
            input.value=original;input.setSelectionRange(start,end);input.dispatchEvent(new Event('input'));
          }
        });
      }
    });
    input.addEventListener('click',suggest);
    input.addEventListener('blur',()=>setTimeout(()=>{if(document.activeElement!==input && !choices.contains(document.activeElement))hide();},120));
    document.addEventListener('pointerdown',event=>{if(event.target!==input && !choices.contains(event.target))hide();});
    return {
      setContext(id){if(id!==key){key=id;hide();render();}},
      setDisabled(value){if(value!==disabled){disabled=value;if(value)hide();render();}},
      busy(){return state().preparing || state().entries.some(e=>e.status==='loading');},
      blocked(){return state().entries.some(e=>e.status==='error');},
      hasFiles(id=key){return state(id).entries.length>0;},
      hasActivity(){return pasteTimer!==null || [...states.values()].some(s=>s.preparing || s.entries.length || s.controllers.size);},
      prepare,suggest,hide,
      clear(id=key){const s=state(id);++s.epoch;s.controllers.forEach(c=>c.abort());s.controllers.clear();s.entries=[];s.preparing=false;if(id===key){hide();clearTimeout(pasteTimer);pasteTimer=null;}notify(id);},
      keydown(event) {
        if(event.isComposing)return false;
        if((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==='v' && !event.shiftKey && !disabled) {
          clearTimeout(pasteTimer);const origin=key,s=state(),epoch=s.epoch;
          pasteTimer=setTimeout(()=>{pasteTimer=null;if(!disabled && origin===key && s.epoch===epoch)void clipboard(origin);},300);
        }
        if(choices.hidden)return false;
        if(event.key==='Escape'){event.preventDefault();hide();return true;}
        if(event.key==='ArrowDown' || event.key==='ArrowUp'){event.preventDefault();select(highlighted+(event.key==='ArrowDown'?1:-1));return true;}
        if(event.key==='Enter' || (event.key==='Tab' && !event.shiftKey)) {
          event.preventDefault();choices.querySelectorAll('[role=option]')[highlighted]?.click();return true;
        }
        return false;
      }
    };
  }};
})();
