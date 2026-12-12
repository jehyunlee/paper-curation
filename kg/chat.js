/* KG chat. Evidence is retrieved on the server from the selected graph view. */
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const EXECUTION_LABELS = {'installed-cli':'CLI', local:'로컬', 'cloud-api':'클라우드'};
  const PROVIDER_STORAGE_KEY = 'paperKG.chatProvider';
  const SETTINGS_STORAGE_KEY = 'paperKG.chatSettings';
  const threads = new Map();
  // Where a model runs is server-declared; the browser only ever names a published provider id.
  let preference = (() => { try { return sessionStorage.getItem(PROVIDER_STORAGE_KEY); } catch (_) { return null; } })();
  // What the user dialled in per provider, kept for this tab only. The server re-checks every value.
  let settingsMemory = (() => { try { return JSON.parse(sessionStorage.getItem(SETTINGS_STORAGE_KEY)) || {}; } catch (_) { return {}; } })();
  let context = window.PaperKG?.getContext() || {mode:'overview',topic:null,ready:false,label:'전체 관계'};
  let activeKey = keyFor(context);
  let configuration = null;
  let checking = false;
  let pending = null;
  let sequence = 0;
  function keyFor(scope) { return scope.mode === 'topic' ? `topic:${scope.topic}` : scope.mode; }
  function thread(key=activeKey) {
    if (!threads.has(key)) threads.set(key,{messages:[],draft:'',error:''});
    return threads.get(key);
  }
  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }
  function tab(name, focus=false) {
    const chat = name === 'chat';
    $('#chatTab').setAttribute('aria-selected', String(chat));
    $('#detailTab').setAttribute('aria-selected', String(!chat));
    $('#chatTab').tabIndex = chat ? 0 : -1;
    $('#detailTab').tabIndex = chat ? -1 : 0;
    $('#chatPanel').hidden = !chat;
    $('#detail').hidden = chat;
    if (focus) $(chat ? '#chatTab' : '#detailTab').focus();
  }
  function providerFor(id) { return configuration?.providers?.find(item => item.id === id); }
  function selectedProvider() {
    return providerFor($('#chatProvider').value) || providerFor(preference)
      || providerFor(configuration?.default_provider) || configuration?.providers?.[0];
  }
  // Every provider the server published is listed; one it declared unusable stays visible but
  // unselectable, so the reason is on screen instead of a model silently disappearing.
  function renderProviders() {
    const select = $('#chatProvider'), selected = selectedProvider();
    select.replaceChildren();
    for (const item of configuration?.providers || []) {
      const option = document.createElement('option');
      option.value = item.id;
      option.disabled = !item.available;
      option.textContent = `${item.label} · ${EXECUTION_LABELS[item.execution] || '모델'}${item.available ? '' : ' · 사용 불가'}`;
      option.title = item.available ? item.model || item.label : item.reason || '사용할 수 없습니다.';
      select.append(option);
    }
    if (selected) select.value = selected.id;
  }
  function tokenSpec(provider) { return provider?.settings?.max_output_tokens || {}; }
  function effortSpec(provider) { return provider?.settings?.effort || {}; }
  function formatTokens(value) { return new Intl.NumberFormat('ko-KR').format(Number(value)); }
  function snapToken(raw, spec) {
    const min = Number(spec.min) || 256, max = Number(spec.max) || 16384, step = Number(spec.step) || 256;
    const value = Number(raw);
    if (!Number.isFinite(value)) return min;
    return Math.min(max, Math.max(min, min + Math.round((Math.min(max, Math.max(min, value)) - min) / step) * step));
  }
  function rememberSettings(providerId, value) {
    settingsMemory[providerId] = {...settingsMemory[providerId], ...value};
    // Only the published option id and the dialled number are kept; a storage-less tab keeps them for this page.
    try { sessionStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settingsMemory)); } catch (_) { /* Keep the dials for this page. */ }
  }
  // A provider publishes the dials it has; one it did not publish stays off with the server's reason,
  // so the screen can never offer a setting the selected model would reject.
  function renderSettings() {
    const provider = selectedProvider(), remembered = settingsMemory[provider?.id] || {};
    const tokens = tokenSpec(provider), options = effortSpec(provider).options || [];
    const select = $('#chatEffort');
    select.replaceChildren();
    for (const option of options) {
      const item = document.createElement('option');
      item.value = option.id; item.textContent = option.label || option.id;
      select.append(item);
    }
    const effortChoice = options.some(item=>item.id===remembered.effort) ? remembered.effort : effortSpec(provider).default;
    if (options.some(item=>item.id===effortChoice)) select.value = effortChoice;
    const supported = tokens.supported === true, slider = $('#chatTokens'), readout = $('#chatTokensValue');
    const unsupported = $('#chatTokensUnsupported');
    slider.hidden = !supported; unsupported.hidden = supported;
    if (supported) {
      slider.min = Number(tokens.min) || 256; slider.max = Number(tokens.max) || 16384; slider.step = Number(tokens.step) || 256;
      slider.value = snapToken(remembered.max_output_tokens ?? tokens.default, tokens);
      readout.textContent = formatTokens(slider.value);
      slider.title = tokens.description || '';
    } else {
      readout.textContent = '';
      unsupported.textContent = '직접 설정 불가';
      unsupported.title = tokens.reason || '서버가 이 모델의 출력 한도 설정을 공개하지 않았습니다.';
    }
  }
  function chosenSettings(provider) {
    const chosen = {};
    if (!provider?.available) return chosen;
    if (effortSpec(provider).options?.length) chosen.effort = $('#chatEffort').value;
    // A model without the knob is never sent one: the server rejects the key outright for those.
    if (tokenSpec(provider).supported === true) chosen.max_output_tokens = Number($('#chatTokens').value);
    return chosen;
  }
  function settingsSummary(used, providerId) {
    if (!used || typeof used !== 'object') return '';
    const label = (effortSpec(providerFor(providerId)).options || []).find(item=>item.id===used.effort)?.label || used.effort;
    const parts = [];
    if (typeof label === 'string' && label) parts.push(`추론 ${label}`);
    if (Number.isFinite(used.max_output_tokens)) parts.push(`출력 ${formatTokens(used.max_output_tokens)} 토큰`);
    return parts.join(' · ');
  }
  function controls() {
    const provider = selectedProvider();
    const available = Boolean(configuration?.available && provider?.available);
    $('#chatSend').disabled = !context.ready || !available || Boolean(pending) || checking || !$('#chatQuestion').value.trim();
    $('#chatQuestion').disabled = Boolean(pending);
    $('#chatPending').hidden = !pending;
    $('#chatPending > span:nth-child(2)').textContent = pending?.key === activeKey
      ? '그래프 근거를 확인하고 답변을 작성하고 있습니다…'
      : '이전 그래프의 답변을 작성하고 있습니다. 해당 그래프로 돌아가면 확인할 수 있습니다.';
    $('#chatProvider').disabled = !configuration?.providers?.length || Boolean(pending) || checking;
    $('#chatEffort').disabled = !provider?.available || !effortSpec(provider).options?.length || Boolean(pending) || checking;
    $('#chatTokens').disabled = !provider?.available || tokenSpec(provider).supported !== true || Boolean(pending) || checking;
    const runs = EXECUTION_LABELS[provider?.execution];
    $('#chatModel').textContent = provider?.model ? [runs, provider.label, provider.model].filter(Boolean).join(' · ')
      : checking ? '대화 모델 확인 중…' : '대화 모델 연결 필요';
    $('#chatAvailability').textContent = !context.ready ? '그래프를 불러온 뒤 질문할 수 있습니다.'
      : !available ? provider?.reason || configuration?.error || '사용 가능한 대화 모델이 없습니다. 서버의 모델 설정을 확인해 주세요.'
      : provider.cost?.cap_usd ? `유료 클라우드 API입니다. 서버가 요청 비용을 추정해 ${provider.cost.cap_usd} USD 이하로만 실행하고, 넘으면 실행 전에 거절합니다.`
      : 'KG와 논문 리뷰에 근거해 답합니다. 대화는 현재 페이지에서만 유지됩니다.';
    $('#chatReconnect').hidden = available || checking;
    $('#chatError').hidden = !thread().error;
    $('#chatError').textContent = thread().error;
  }
  async function checkConfiguration() {
    if (checking) return;
    checking = true; controls();
    try {
      const response = await fetch('/api/chat/config',{signal:AbortSignal.timeout(15000),cache:'no-store'});
      const body = await response.json().catch(()=>({}));
      if (!response.ok) throw new Error(body.error || `모델 상태를 확인하지 못했습니다 (${response.status}). KG 실행 파일을 다시 열어주세요.`);
      if (!Array.isArray(body.providers)) throw new Error('모델 상태 응답을 읽지 못했습니다.');
      configuration = body;
    } catch (error) {
      configuration = {available:false,providers:[],error:error.name === 'TimeoutError' ? '로컬 모델 상태 확인이 늦어지고 있습니다. 다시 확인해 주세요.' : error.message};
    } finally { checking = false; renderProviders(); renderSettings(); controls(); }
  }
  function updateContext(next) {
    thread().draft = $('#chatQuestion').value;
    context = next;
    const nextKey = keyFor(context);
    const changed = nextKey !== activeKey;
    activeKey = nextKey;
    $('#chatScope').textContent = context.label || '그래프 확인 중…';
    $('#chatSelection').hidden = !context.selected_id;
    $('#detailDot').hidden = !context.selected_id;
    $('#chatSelectedLabel').textContent = context.selected_label || '';
    if (changed) { $('#chatQuestion').value = thread().draft; renderMessages(); }
    controls();
  }
  function welcome() {
    const box = element('div','chat-welcome');
    box.append(element('span','chat-symbol','✧'),element('h3','', '연결을 따라 대화해 보세요'));
    box.append(element('p','', '논문을 비교하거나 연구 흐름, 기관의 연결을 물어보세요. 노드를 선택하면 그 노드를 질문의 맥락으로 사용합니다.'));
    const suggestions = element('div','chat-suggestions');
    const questions = context.mode === 'geography'
      ? ['어떤 기관과 국가에 논문이 많이 연결되어 있나요?', '선택한 기관에 연결된 논문들을 설명해 줘.']
      : ['이 그래프의 주요 연구 주제와 구조를 설명해 줘.', '선택한 논문과 연결된 연구들의 공통점은 무엇인가요?'];
    for (const question of questions) {
      const button=element('button','',question); button.type='button';
      button.onclick=()=>{if (pending) return;$('#chatQuestion').value=question;thread().draft=question;controls();$('#chatQuestion').focus();};
      suggestions.append(button);
    }
    box.append(suggestions); return box;
  }
  async function reveal(source, scope) {
    if (!source.node_id) return;
    const found = await window.PaperKG?.reveal({...scope,node_id:source.node_id});
    if (!found) { thread().error = '이 출처의 노드를 현재 자료에서 찾지 못했습니다. 그래프를 새로 불러와 주세요.'; controls(); }
  }
  function answerText(text, citations, onCitation) {
    const body=element('div','chat-text');
    const sources=new Map(citations.map(source=>[source.id,source]));
    const pattern=/\[G\d+\]|\*\*([^*\n]+)\*\*/g;
    let end=0;
    for (const match of text.matchAll(pattern)) {
      body.append(document.createTextNode(text.slice(end,match.index)));
      const source=sources.get(match[0].slice(1,-1));
      if (source) {
        const button=element('button','chat-citation',match[0]); button.type='button';
        button.title=source.label; button.setAttribute('aria-label',`${match[0]} ${source.label} 근거 보기`);
        button.onclick=()=>onCitation(source); body.append(button);
      } else if (match[1]) body.append(element('strong','',match[1]));
      else body.append(document.createTextNode(match[0]));
      end=match.index+match[0].length;
    }
    body.append(document.createTextNode(text.slice(end))); return body;
  }
  function safeReviewURL(raw) {
    if (typeof raw !== 'string') return null;
    try {
      const url=new URL(raw,location.origin);
      if (url.origin===location.origin && /^\/papers\/[^/]+\/index\.html$/.test(url.pathname) && !url.search && !url.hash) return url.href;
    } catch (_) { /* A malformed source link is displayed as text only. */ }
    return null;
  }
  function messageView(message) {
    const box=element('article',`chat-message ${message.role}`);
    box.append(element('div','chat-author',message.role==='user'?'나':'KG 답변'));
    if (message.role==='user') {
      box.append(element('div','chat-text',message.content));
      if (message.scope.selected_label) box.append(element('div','chat-message-scope',`선택 노드 · ${message.scope.selected_label}`));
      return box;
    }
    const citations=message.citations || [];
    const evidence=element('details','chat-evidence');
    box.append(answerText(message.content,citations,source=>{
      evidence.open=true;
      if (source.node_id) reveal(source,message.scope);
      else evidence.scrollIntoView({block:'nearest'});
    }));
    if (citations.length) {
      evidence.append(element('summary','',`참고한 근거 ${citations.length}개`));
      const list=element('ol');
      for (const source of citations) {
        const item=element('li');
        const title=element(source.node_id?'button':'div','chat-source-title',`[${source.id}] ${source.label}`);
        if (source.node_id) {title.type='button';title.onclick=()=>reveal(source,message.scope);}
        item.append(title);
        if (source.excerpt) item.append(element('blockquote','',String(source.excerpt).slice(0,1400)));
        const links=element('div','chat-source-links');
        if (source.node_id) {
          const nodeLink=element('button','','그래프에서 보기'); nodeLink.type='button';nodeLink.onclick=()=>reveal(source,message.scope);links.append(nodeLink);
        }
        const url=safeReviewURL(source.url);
        if (url) {const link=element('a','','논문 리뷰 ↗');link.href=url;link.target='_blank';link.rel='noopener';links.append(link);}
        item.append(links); list.append(item);
      }
      evidence.append(list);box.append(evidence);
    }
    // The server answers with the settings it actually used, so a dial is checked against the reply.
    if (message.settings) box.append(element('div','chat-message-settings',`이 답변 설정 · ${message.settings}`));
    return box;
  }
  function renderMessages() {
    const messages=$('#chatMessages');messages.replaceChildren();
    const items=thread().messages;
    if (!items.length) messages.append(welcome());
    else for (const message of items) messages.append(messageView(message));
    messages.scrollTop=messages.scrollHeight;
  }
  function stopWaiting() {
    if (!pending) return;
    const request=pending;
    pending=null; ++sequence;request.controller.abort();
    const previous=thread(request.key);
    previous.error='응답 대기를 중지했습니다. 서버의 계산은 잠시 계속될 수 있습니다.';
    previous.draft=request.question;
    // An unanswered user turn must not become evidence for a follow-up.
    previous.messages=previous.messages.filter(message=>message!==request.message);
    if (request.key===activeKey) {$('#chatQuestion').value=previous.draft;renderMessages();}
    controls();
  }
  async function send(event) {
    event.preventDefault();
    if ($('#chatSend').disabled) return;
    const question=$('#chatQuestion').value.trim();
    if (!question) return;
    const current=thread(), key=activeKey, scope={...context};
    const provider=selectedProvider(), chosen=chosenSettings(provider);
    const history=current.messages.slice(-8).map(message=>({role:message.role,content:(message.role==='user' && message.scope.selected_label ? `[당시 선택 노드: ${message.scope.selected_label}]\n` : '')+message.content.slice(0,2500)}));
    const message={role:'user',content:question,scope};
    const id=++sequence,controller=new AbortController();
    pending={id,key,controller,question,message};
    current.messages.push(message);current.draft='';current.error='';$('#chatQuestion').value='';renderMessages();controls();
    // Local answers were measured at 15초~4분, and the owner asked to triple the original 5분 wait,
    // so the page now waits 15분; the server itself caps a request at 1,800초 and gives up after that.
    const timer=setTimeout(()=>controller.abort('timeout'),900000);
    try {
      const response=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},signal:controller.signal,
        body:JSON.stringify({question,history,scope:{mode:scope.mode,topic:scope.topic,selected_id:scope.selected_id || null},provider:provider.id,...chosen})});
      const result=await response.json().catch(()=>({}));
      if (id!==sequence) return;
      if (!response.ok) throw new Error(typeof result.error==='string' ? result.error : result.error?.message || `답변을 받지 못했습니다 (${response.status}).`);
      if (typeof result.answer!=='string' || !result.answer.trim() || !Array.isArray(result.citations)) throw new Error('답변 형식을 읽지 못했습니다. 다시 질문해 주세요.');
      const seen=new Set();
      const citations=result.citations.filter(source=>{
        if (!source || !/^G\d+$/.test(source.id) || seen.has(source.id) || typeof source.label!=='string') return false;
        seen.add(source.id);return true;
      });
      current.messages.push({role:'assistant',content:result.answer,citations,scope,
        settings:settingsSummary(result.settings, result.provider || provider.id)});
      if (current.messages.length>40) current.messages.splice(0,current.messages.length-40);
    } catch (error) {
      if (id!==sequence) return;
      current.messages=current.messages.filter(item=>item!==message);
      current.draft=question;
      current.error=controller.signal.aborted ? '응답 시간이 길어 대기를 중지했습니다. 모델 상태를 확인한 뒤 다시 질문해 주세요.'
        : error.message || '서버에 연결하지 못했습니다. KG 서버와 모델 연결을 확인해 주세요.';
      if (key===activeKey) $('#chatQuestion').value=question;
    } finally {
      clearTimeout(timer);
      if (id===sequence) {
        pending=null;
        if (key===activeKey) renderMessages();
        controls();
      }
    }
  }
  $('#chatTab').onclick=()=>tab('chat');$('#detailTab').onclick=()=>tab('detail');
  for (const id of ['chatTab','detailTab']) $('#'+id).onkeydown=event=>{
    if (['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) {event.preventDefault();tab(event.key==='Home'?'chat':event.key==='End'?'detail':id==='chatTab'?'detail':'chat',true);}
  };
  $('#chatSelectedInfo').onclick=()=>tab('detail',true);
  $('#chatProvider').onchange=()=>{
    preference=$('#chatProvider').value;
    // Only the published provider id is remembered, and the server re-checks it on every request.
    try{sessionStorage.setItem(PROVIDER_STORAGE_KEY,preference);}catch(_){ /* Storage-less tabs keep the choice for this page. */ }
    // Each model has its own ladder and defaults, so the dials are redrawn from what it publishes.
    renderSettings();controls();
  };
  $('#chatEffort').onchange=()=>{
    const provider=selectedProvider();
    if (!provider) return;
    rememberSettings(provider.id,{effort:$('#chatEffort').value});
  };
  $('#chatTokens').oninput=()=>{
    $('#chatTokensValue').textContent=formatTokens($('#chatTokens').value);
  };
  $('#chatTokens').onchange=()=>{
    const provider=selectedProvider();
    if (!provider) return;
    rememberSettings(provider.id,{max_output_tokens:Number($('#chatTokens').value)});
  };
  $('#chatForm').onsubmit=send;
  $('#chatQuestion').oninput=()=>{thread().draft=$('#chatQuestion').value;controls();};
  $('#chatQuestion').onkeydown=event=>{
    if (event.key==='Enter' && !event.shiftKey && !event.isComposing) {event.preventDefault();$('#chatForm').requestSubmit();}
  };
  $('#chatStop').onclick=stopWaiting;
  $('#chatNew').onclick=()=>{
    if (pending?.key===activeKey) stopWaiting();
    threads.set(activeKey,{messages:[],draft:'',error:''});$('#chatQuestion').value='';renderMessages();controls();$('#chatQuestion').focus();
  };
  $('#chatReconnect').onclick=checkConfiguration;
  window.addEventListener('kg:context',event=>updateContext(event.detail));
  window.addEventListener('pagehide',()=>pending?.controller.abort());
  renderMessages();updateContext(context);checkConfiguration();
})();
