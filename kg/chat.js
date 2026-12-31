/* KG chat. Evidence comes from the whole graph, with the selected view as context. */
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  // GPT's server label already names the Codex CLI.
  const EXECUTION_LABELS = {local:'로컬', 'cloud-api':'클라우드', 'subscription-cli':'구독'};
  const SUBSCRIPTION_LOGINS = {
    anthropic:{cli:'Claude Code',company:'Anthropic'},
    google:{cli:'Antigravity CLI',company:'Google'},
  };
  const PROVIDER_STORAGE_KEY = 'paperKG.chatProvider';
  const SETTINGS_STORAGE_KEY = 'paperKG.chatSettings';
  const threads = new Map();
  // Where a model runs is server-declared; the browser only ever names a published provider id.
  let preference = (() => { try { return sessionStorage.getItem(PROVIDER_STORAGE_KEY); } catch (_) { return null; } })();
  // What the user dialled in per provider, kept for this tab only. The server re-checks every value.
  let settingsMemory = (() => { try { return JSON.parse(sessionStorage.getItem(SETTINGS_STORAGE_KEY)) || {}; } catch (_) { return {}; } })();
  let context = window.PaperKG?.getContext() || {mode:'overview',topic:null,ready:false,label:'전체 관계'};
  // A validated in-place refresh keeps the same tabs and attachment buckets.
  // Any other graph switch starts a separate set of conversations.
  let conversationRoot = context.snapshot_id;
  let activeKey = keyFor(context);
  let configuration = null;
  let checking = false;
  // A model whose check is still running (an OS keychain prompt can hold the first one after a server
  // start) is asked about again in the background, a bounded number of times, without locking the form.
  const RECHECK_MS = 1500, RECHECKS = 12;
  let rechecks = 0, rechecking = false, recheckTimer = null, configurationTurn = 0;
  let pending = null;
  let preparing = null;
  let sequence = 0;
  const input=$('#chatQuestion'), choices=$('#chatTopics'), web=$('#chatWebSearch');
  const exportsUI=window.KGChatExports?.init();
  const files=window.KGChatFiles.init({input,changed:()=>controls(),hideTopics});
  files.setContext(activeKey);
  // Changing the graph also changes the conversation key for every topic.
  window.KGChatIdle=()=>!pending && !preparing && !input.value && !files.hasActivity()
    && ![...threads.values()].some(t=>t.messages.length || t.draft || t.error);
  let mention=null, highlighted=0;
  function hideTopics() {
    choices.hidden=true; mention=null; input.removeAttribute('aria-activedescendant');
    $('#chatTopicButton').setAttribute('aria-expanded','false');
  }
  function chooseTopic(id) {
    if(!mention || pending) return;
    const {start,end}=mention;
    input.setRangeText('#'+id+' ',start,end,'end');
    hideTopics(); input.focus();
    input.dispatchEvent(new Event('input'));
  }
  function selectOption(index) {
    highlighted=(index+choices.children.length)%choices.children.length;
    for(const [i,el] of [...choices.children].entries()) el.setAttribute('aria-selected',String(i===highlighted));
    const active=choices.children[highlighted];
    if(active) {input.setAttribute('aria-activedescendant',active.id); active.scrollIntoView({block:'nearest'});}
  }
  function suggestTopics() {
    const pos=input.selectionStart, token=input.value.slice(0,pos).match(/(?:^|\s)#([\w+-]*)$/);
    if(!token || pending || pos!==input.selectionEnd) return hideTopics();
    files.hide();
    const term=token[1].toLowerCase().replace(/^ai4s-neur(?:ups|tips)/,'ai4s-neurips');
    const options=[...$('#topic').options].filter(o=>o.value && o.value.toLowerCase().includes(term));
    if(!options.length) return hideTopics();
    mention={start:pos-token[1].length-1,end:pos+input.value.slice(pos).match(/^[\w+-]*/)[0].length};
    choices.replaceChildren();
    for(const o of options) {
      const choice=element('button','','#'+o.textContent);
      choice.type='button';choice.id='chatTopic'+o.index;
      choice.setAttribute('role','option');
      choice.onmousedown=e=>e.preventDefault();
      choice.onclick=()=>chooseTopic(o.value);
      choices.append(choice);
    }
    choices.hidden=false;
    $('#chatTopicButton').setAttribute('aria-expanded','true');
    selectOption(0);
  }
  $('#chatTopicButton').onclick=()=>{
    if(!choices.hidden) {hideTopics();input.focus();return;}
    input.focus();
    const pos=input.selectionStart;
    if(!/(?:^|\s)#[\w+-]*$/.test(input.value.slice(0,pos))) {
      const prefix=pos && !/\s/.test(input.value[pos-1]) ? ' #' : '#';
      const suffix=input.value.slice(input.selectionEnd).match(/^\S/) ? ' ' : '';
      input.setRangeText(prefix+suffix,pos,input.selectionEnd,'end');
      input.setSelectionRange(pos+prefix.length,pos+prefix.length);
      input.dispatchEvent(new Event('input'));
    } else suggestTopics();
  };
  input.addEventListener('click',suggestTopics);
  document.addEventListener('pointerdown',event=>{
    if(event.target!==input && !choices.contains(event.target) && !event.target.closest('#chatTopicButton'))hideTopics();
  });
  input.addEventListener('blur',()=>setTimeout(()=>{if(!choices.contains(document.activeElement))hideTopics();},120));
  web.checked=false;
  web.onchange=()=>{$('#chatWebNote').hidden=!web.checked;controls();};
  function clearOptions() {
    hideTopics(); files.hide(); web.checked=false; web.onchange();
  }
  function keyFor(scope) {
    const view=scope.mode === 'topic' ? `topic:${scope.topic}` : scope.mode;
    return conversationRoot ? `${conversationRoot}:${view}` : view;
  }
  const nodeID=/^n(?:\d+|[a-f0-9]{20})$/;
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
  function evidenceNodes(message) {
    if (!message) return [];
    const {citations,shared}=message;
    // Comparison G1 records the shared graph nodes, not the uncited survey candidates.
    const graph=citations.find(s=>s.kind==='graph' && s.id==='G1');
    const nodes=citations.filter(s=>nodeID.test(s.node_id));
    if (graph && shared.length) nodes.push(...shared.map(s=>({...s,id:graph.id})));
    return nodes;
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
      option.textContent = [item.label, EXECUTION_LABELS[item.execution], item.available ? '' : item.pending ? '확인 중' : '사용 불가'].filter(Boolean).join(' · ');
      option.title = item.available ? item.model || item.label : item.reason || '사용할 수 없습니다.';
      select.append(option);
    }
    if (selected) select.value = selected.id;
  }
  function tokenSpec(provider) { return provider?.settings?.max_output_tokens || {}; }
  function manualTokens(provider) { return provider?.id==='local' && tokenSpec(provider).supported===true; }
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
  // Only the local provider accepts a browser-selected output limit.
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
    const supported = manualTokens(provider), slider = $('#chatTokens'), readout = $('#chatTokensValue');
    $('#chatTokenSetting').hidden = !supported;
    $('#chatDials').classList.toggle('effort-only', !supported);
    if (supported) {
      slider.min = Number(tokens.min) || 256; slider.max = Number(tokens.max) || 16384; slider.step = Number(tokens.step) || 256;
      slider.value = snapToken(remembered.max_output_tokens ?? tokens.default, tokens);
      readout.textContent = formatTokens(slider.value);
      slider.title = tokens.description || '';
    } else readout.textContent = '';
  }
  function chosenSettings(provider) {
    const chosen = {};
    if (!provider?.available) return chosen;
    if (effortSpec(provider).options?.length) chosen.effort = $('#chatEffort').value;
    // A model without the knob is never sent one: the server rejects the key outright for those.
    if (manualTokens(provider)) chosen.max_output_tokens = Number($('#chatTokens').value);
    return chosen;
  }
  function subscriptionNotice(provider) {
    const login = SUBSCRIPTION_LOGINS[provider.id];
    if (!login) return `질문·최근 대화와 근거를 ${provider.label} 구독 계정으로 보냅니다.`;
    const {cli,company} = login;
    return `이 Mac의 ${cli} 로그인으로 질문·최근 대화와 근거를 ${company}에 보냅니다. ` +
      `구독 한도를 소진하면 ${company}의 유료 API로 자동 전환합니다.` +
      (provider.id==='anthropic' ? ' 계정에서 추가 사용을 켜 두면 별도 요금이 발생할 수 있습니다.' : '');
  }
  function settingsSummary(used, providerId, verificationNotice) {
    if (!used || typeof used !== 'object') return '';
    const provider = providerFor(providerId);
    const subscription = provider?.execution === 'subscription-cli';
    const fallback = subscription && SUBSCRIPTION_LOGINS[providerId] && used.api_fallback === 'subscription_limit';
    const label = (effortSpec(provider).options || []).find(item=>item.id===used.effort)?.label || used.effort;
    const parts = [];
    if (subscription && used.subscription_overage) parts.push('Claude 추가 사용 크레딧 적용');
    if (fallback) parts.push('구독 한도 소진 · 유료 API 전환');
    else if (subscription && !used.subscription_overage) parts.push('구독 계정 사용');
    if (typeof label === 'string' && label) parts.push(`추론 ${label}`);
    if (providerId==='local' && Number.isFinite(used.max_output_tokens)) parts.push(`출력 ${formatTokens(used.max_output_tokens)} 토큰`);
    if (used.plan_calls>0) parts.push(used.plan_failed ? '답변 계획 실패 · 핵심어 검색' : '답변 계획 후 검색');
    if (used.plan_calls>1) parts.push(`계획 요청 ${used.plan_calls}회`);
    if (used.evidence_retries>0) parts.push(`인용 근거 재검증 ${used.evidence_retries}회`);
    if (!verificationNotice && Number.isInteger(used.unverified_claims) && used.unverified_claims>0) parts.push(`인용 미확인 문단 ${used.unverified_claims}개 제외`);
    if (providerId!=='local' && used.calls>1) {
      if(used.sections>1)parts.push('긴 답변 분할 작성');
      else if(!subscription && used.calls-(used.synthesis_calls||0)-(used.evidence_retries||0)>1)parts.push('출력 한도 자동 확장');
      if(used.synthesis_calls)parts.push('시사점 종합');
      parts.push(`요청 ${used.calls}회`);
    }
    const basis = used.cost_basis === 'usage' ? '사용량 기준' : used.cost_basis === 'upper_estimate' ? '상한 추정' : '';
    if ((fallback || (!subscription && basis)) && Number.isFinite(used.estimated_cost_usd) && used.estimated_cost_usd >= 0) {
      const amount = new Intl.NumberFormat('en-US', {style:'currency',currency:'USD',
        minimumSignificantDigits:2,maximumSignificantDigits:4}).format(used.estimated_cost_usd);
      parts.push(`예상 API 비용 ${amount} (${basis ? basis+'; ' : ''}실제 청구액 아님)`);
    }
    return parts.join(' · ');
  }
  function controls() {
    const provider = selectedProvider();
    const available = Boolean(configuration?.available && provider?.available);
    const working=Boolean(pending || preparing);
    files.setDisabled(working);
    const question = $('#chatQuestion').value.trim();
    const deeper=thread().deepen && question.startsWith(thread().deepen.original+'\n\n') && !web.checked && !files.hasFiles();
    const note=$('#chatDeepNote');
    if(note){
      note.hidden=!deeper;
      if(deeper)note.textContent=available ? '심층 조사 · 원래 질문의 검색 조건과 선택 노드를 사용합니다. 보내면 '+provider.label+' 모델이 답합니다.'
        : '후속 질문을 보내려면 대화 모델을 연결해 주세요.';
    }
    // Only a UI hint. The server checks the complete scope before returning graph evidence.
    const evidenceTask = /다르|차이|대조|비교|\bvs\b|최선|최적|추천|가장.*좋|적용|응용|타\s*분야|접목/i.test(question);
    const lookup = !web.checked && !files.hasFiles() && (evidenceTask ||
      /원문|전문에서|text\.md|뭐였|뭐더라|읽었던|전에.{0,12}본|기억|방법|접근법|기법|달라|달랐|추이|동향|변화|연구\s*(공백|기회)|잘할|미개척|활발|최다|편수|가장\s*많/.test(question) ||
      /doi\b|디지털 객체 식별자|논문\s*(?:의\s*)?(?:건?수|총수)|몇\s*(?:편|건|개)|세\s*(?:줘|어|면|주)|합계|얼마나|how many/i.test(question));
    $('#chatSend').disabled = !context.ready || (!available && (!lookup || deeper)) || working || files.busy() || files.blocked() || checking || !question;
    const evidenceOnly=$('#chatEvidenceOnly');
    if (evidenceOnly) {
      evidenceOnly.hidden = !(available && lookup && evidenceTask && !deeper);
      evidenceOnly.disabled = $('#chatSend').disabled;
    }
    $('#chatQuestion').disabled = working;
    web.disabled=working;
    $('#chatTopicButton').disabled=working || !context.ready;
    $('#chatPending').hidden = !pending && !preparing?.progress;
    const route=pending?.message.plan?.route;
    $('#chatPending > span:nth-child(2)').textContent = preparing?.progress || (pending?.key === activeKey
      ? (!route ? '질문과 찾은 근거를 검토해 답변 계획을 세우고 있습니다.'
        : route==='research-landscape' ? '계획에 따라 논문과 리뷰를 검토하고 있습니다. 흐름별 분석은 몇 분 걸릴 수 있습니다.'
        : '계획에 따라 그래프 근거를 모으고 답변을 작성하고 있습니다.')
      : '이전 그래프의 답변을 작성하고 있습니다. 해당 그래프로 돌아가면 확인할 수 있습니다.');
    $('#chatProvider').disabled = !configuration?.providers?.length || working || checking;
    $('#chatEffort').disabled = !provider?.available || !effortSpec(provider).options?.length || working || checking;
    $('#chatTokens').disabled = !provider?.available || !manualTokens(provider) || working || checking;
    const runs = EXECUTION_LABELS[provider?.execution];
    $('#chatModel').textContent = provider?.model ? [runs, provider.label, provider.model].filter(Boolean).join(' · ')
      : checking ? '대화 모델 확인 중…' : '대화 모델 연결 필요';
    $('#chatAvailability').textContent = !context.ready ? '그래프를 불러온 뒤 질문할 수 있습니다.'
      : !available ? [provider?.reason || configuration?.error || '사용 가능한 대화 모델이 없습니다. 서버의 모델 설정을 확인해 주세요.',
                      '논문 후보, 방법별 사례, 비교 근거, 기관별 편수, 등록 논문 수와 확인된 DOI는 모델 없이 조회할 수 있습니다.',
                      provider?.pending && rechecking ? '확인되는 대로 자동으로 반영합니다.' : ''].filter(Boolean).join(' ')
      : provider.execution === 'subscription-cli' ? subscriptionNotice(provider)
      : provider.execution === 'cloud-api' ? `질문·최근 대화와 근거를 ${provider.label} 유료 API로 보냅니다. 답변 아래 예상 API 비용은 참고용이며 실제 청구액과 다를 수 있습니다.`
      : provider.execution === 'installed-cli' ? '이 Mac의 Codex 로그인으로 질문·최근 대화와 근거를 OpenAI로 보냅니다. 긴 답변은 나눠서 요청할 수 있습니다.'
      : 'KG와 논문 리뷰에 근거해 답합니다. 대화는 현재 페이지에서만 유지됩니다.';
    $('#chatReconnect').hidden = available || checking;
    $('#chatError').hidden = !thread().error;
    $('#chatError').textContent = thread().error;
  }
  // The latest request wins, so a background recheck never overwrites a newer manual one.
  async function loadConfiguration() {
    const turn = ++configurationTurn;
    let body;
    try {
      const response = await fetch('/api/chat/config',{signal:AbortSignal.timeout(15000),cache:'no-store'});
      body = await response.json().catch(()=>({}));
      if (!response.ok) throw new Error(body.error || `모델 상태를 확인하지 못했습니다 (${response.status}). KG 실행 파일을 다시 열어주세요.`);
      if (!Array.isArray(body.providers)) throw new Error('모델 상태 응답을 읽지 못했습니다.');
    } catch (error) {
      body = {available:false,providers:[],error:error.name === 'TimeoutError' ? '로컬 모델 상태 확인이 늦어지고 있습니다. 다시 확인해 주세요.' : error.message};
    }
    if (turn !== configurationTurn) return;
    // Rebuilding the list only on a change keeps an open selector from closing under the user.
    const changed = JSON.stringify(body) !== JSON.stringify(configuration);
    configuration = body;
    rechecking = body.providers.some(item => item.pending) && rechecks < RECHECKS;
    if (rechecking) {
      rechecks += 1;
      recheckTimer = setTimeout(() => { recheckTimer = null; loadConfiguration(); }, RECHECK_MS);
    }
    if (changed) { renderProviders(); renderSettings(); }
    controls();
  }
  async function checkConfiguration() {
    if (checking) return;
    clearTimeout(recheckTimer); recheckTimer = null; rechecks = 0;
    checking = true; controls();
    try { await loadConfiguration(); }
    finally { checking = false; renderProviders(); renderSettings(); controls(); }
  }
  function clearCandidates() {
    if(pending) {
      pending.candidates=null;
      pending.candidatesCleared=true;
    }
    if(pending?.preview?.querySelector('.chat-candidates')) {
      pending.preview.remove();
      pending.preview=null;
    }
    if($('#chatMessages .chat-search-only'))renderMessages();
  }
  function updateContext({refreshFrom,...next}) {
    const switched=next.snapshot_id !== context.snapshot_id;
    const refreshed=Boolean(refreshFrom && refreshFrom===context.snapshot_id && preparing &&
      next.ready && next.mode===context.mode && next.topic===context.topic && next.selected_id===context.selected_id);
    if (switched && refreshed) {
      for (const previous of threads.values()) {
        for (const turn of previous.messages) turn.archived=true;
        delete previous.continuationId;
        delete previous.deepen;
        delete previous.highlight;
      }
    } else if (switched) {
      stopWaiting();
      conversationRoot=next.snapshot_id;
    } else if (preparing && (!next.ready || keyFor(next)!==activeKey || next.selected_id!==context.selected_id)) {
      stopWaiting();
    }
    thread().draft = $('#chatQuestion').value;
    const nextKey = keyFor(next);
    if(nextKey!==activeKey || next.selected_id!==context.selected_id)clearCandidates();
    const inspecting=!switched && next.inspect && nextKey!==activeKey && Boolean(thread().messages.length || thread().draft || thread().error || files.hasFiles());
    $('#chatUseView').hidden=!inspecting;
    if (inspecting) {
      $('#chatUseView').textContent=next.label+' 기준으로 전환';
      $('#chatUseView').disabled=!next.ready;
      return;
    }
    context = next;
    const changed = nextKey !== activeKey;
    activeKey = nextKey;
    files.setContext(activeKey);
    $('#chatScope').textContent = context.label || '그래프 확인 중…';
    $('#chatSelection').hidden = !context.selected_id;
    $('#chatSelectedLabel').textContent = context.selected_label || '';
    if (switched && refreshed) {
      hideTopics();
      renderMessages();
    } else if (changed) {
      delete thread().continuationId;
      clearOptions(); $('#chatQuestion').value = thread().draft; renderMessages();
    }
    controls();
  }
  const EXAMPLES=[
    ['논문 찾기','전에 읽었던 논문인데, LLM 여러 개가 토론하면서 가설을 만드는 논문이 뭐였지?'],
    ['방법 탐색','AI가 과학적 가설을 생성하는 방법에는 어떤 것들이 있지?'],
    ['조건별 추천','적은 실험 데이터로 물성을 예측하려면 어떤 방법이 가장 좋을까?'],
    ['논문 비교','Google의 AI Co-Scientist와 Sakana의 AI Scientist는 무엇이 다르지?'],
    ['연도별 변화','2025년과 2026년의 AI4S 연구는 어떻게 달라졌지?'],
    ['연구 기회','아직 충분히 연구되지 않았으면서 KIST가 잘할 수 있는 분야는 무엇일까?'],
    ['분야 간 적용','신약 개발에서 사용한 연구 방법을 배터리 소재 개발에 적용할 수 있을까?'],
    ['기관 순위','최근 3년간 자율실험실 연구를 가장 활발하게 수행한 기관은 어디지?'],
    ['토픽 비교','#ai4s-neurips2026 에서 발표된 AI for Science 연구 내용들과, #ai4s+scisci 에 등장하는 과거 논문들과 구분되는 차이점은?'],
    ['기관 연구','Google의 AI Scientist 연구 현황은?'],
  ];
  function welcome() {
    const box = element('div','chat-welcome');
    box.append(element('h3','','질문 예시'),element('p','','질문을 고른 뒤 입력창에서 수정하거나 그대로 보내세요.'));
    const suggestions = element('div','chat-suggestions');
    const questions=context.mode==='geography' ? [
      ['국가·기관','어떤 기관과 국가에 논문이 많이 연결되어 있나요?'],
      ['기관 연결','선택한 기관에 연결된 논문들을 설명해 줘.'],...EXAMPLES,
    ] : EXAMPLES;
    for (const [label,question] of questions) {
      const button=element('button');button.type='button';
      button.setAttribute('aria-label',question);
      button.append(element('strong','',label),element('span','',question));
      button.onclick=()=>{
        if (pending || preparing)return;
        input.value=question;input.dispatchEvent(new Event('input'));input.focus();
      };
      suggestions.append(button);
    }
    box.append(suggestions); return box;
  }
  async function reveal(source, scope) {
    if (!source.node_id) return;
    if (source.in_scope===false) {
      if (['paper','institution','author','topic'].includes(source.kind)) scope={...scope,mode:'overview',topic:null};
      else if (source.topic) scope={...scope,mode:'topic',topic:source.topic};
    }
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
  const safeReviewURL=raw=>window.KGAnswers.safeReviewURL(raw);
  function elapsedText(message) {
    // Read the clock rather than counting ticks. Inactive tabs may skip updates.
    const waiting=message.elapsedMs===undefined;
    const ms=waiting ? performance.now()-message.startedAt : message.elapsedMs;
    const tenths=Math.floor(ms/100);
    const pad=n=>String(n).padStart(2,'0');
    const time=pad(Math.floor(tenths/600))+':'+pad(Math.floor(tenths/10)%60);
    return waiting ? '답변 대기 중 · '+time : '답변 소요 시간 · '+time+'.'+(tenths%10);
  }
  // The server's plan box: what it reviewed, what the answer must establish and how its evidence is gathered.
  const PLAN_SOURCES={model:'모델이 세운 계획',procedure:'정해진 분석 절차',keywords:'계획 실패 · 핵심어 검색'};
  const scopeNote=value=>typeof value==='string' ? value.trim().slice(0,1600) : '';
  function appliedScope(text) {
    const note=element('span','chat-applied-scope');
    note.append(element('strong','','적용한 검색 범위'), ' ', text);
    return note;
  }
  function planCard(raw) {
    if (!raw || typeof raw!=='object') return null;
    const text=(value,limit)=>typeof value==='string' ? value.trim().slice(0,limit) : '';
    const list=(value,count,limit)=>Array.isArray(value) ? value.map(item=>text(item,limit)).filter(Boolean).slice(0,count) : [];
    const outline=Array.isArray(raw.outline) ? raw.outline.filter(item=>item && typeof item==='object')
      .map(item=>({heading:text(item.heading,80),focus:text(item.focus,300)})).filter(item=>item.heading).slice(0,8) : [];
    // Evidence numbers in the plan's text arrive as titles, so the text limits leave room for them.
    const card={source:Object.hasOwn(PLAN_SOURCES,raw.source) ? raw.source : '',route:text(raw.route,60),title:text(raw.title,60),
      goal:text(raw.goal,400),method:text(raw.method,400),reviewed:list(raw.reviewed,16,300),scope:text(raw.scope,1600),
      queries:list(raw.queries,10,80),groups:list(raw.groups,24,400),checks:list(raw.checks,5,240),outline,
      scopeNote:scopeNote(raw.scope_note),failure:text(raw.failure,600)};
    return card.source && card.title ? card : null;
  }
  function planView(message) {
    const plan=message.plan, box=element('article','chat-message plan'), details=element('details','chat-plan');
    // Open while the answer is made; afterwards the answer gets the room unless the reader chose otherwise.
    details.open=message.planOpen ?? message.elapsedMs===undefined;
    const summary=element('summary');
    summary.append(element('span','chat-plan-label','답변 계획'),element('span','chat-plan-route',plan.title+' · '+PLAN_SOURCES[plan.source]));
    // Keep the scope visible during streaming, then show it once with the completed reply.
    if (plan.scopeNote && message.elapsedMs===undefined) summary.append(appliedScope(plan.scopeNote));
    if (plan.goal) summary.append(element('span','chat-plan-goal',plan.goal));
    summary.addEventListener('click',()=>{message.planOpen=!details.open;});
    const rows=element('dl','chat-plan-body');
    const row=(term,content)=>{rows.append(element('dt','',term));const value=element('dd');value.append(content);rows.append(value);};
    const items=(tag,values,className='')=>{const list=element(tag,className);for(const value of values)list.append(value instanceof Node ? value : element('li','',value));return list;};
    if (plan.failure) row('계획 실패 사유',plan.failure);
    if (plan.reviewed.length) row('계획 전에 검토한 자료',items('ul',plan.reviewed,'chat-plan-chips'));
    if (plan.method) row(plan.source==='model' ? '답변 형식' : '분석 방법',plan.method);
    if (plan.scope) row('근거 수집',plan.scope);
    if (plan.groups.length) row(plan.source==='model' ? '계획이 고른 근거' : plan.route==='research-landscape' ? '연구 흐름'
      : plan.route==='paper-comparison' ? '비교 논문' : '분석 묶음',items(plan.source==='model' ? 'ol' : 'ul',plan.groups,
        plan.source==='model' ? '' : 'chat-plan-chips'));
    if (plan.queries.length) row('더 찾을 검색어',items('ul',plan.queries,'chat-plan-chips'));
    if (plan.checks.length) row('확인할 사항',items('ol',plan.checks));
    if (plan.outline.length) row('답변 구성',items('ol',plan.outline.map(item=>{
      const entry=element('li');entry.append(element('strong','',item.heading));
      if (item.focus) entry.append(document.createTextNode(' — '+item.focus));
      return entry;
    })));
    details.append(summary,rows);box.append(details);return box;
  }
  function readingScope(scope) {
    const details=element('details','chat-reading-scope'), summary=element('summary');
    const counts=Array.isArray(scope.counts) ? scope.counts.filter(item=>typeof item?.label==='string'
      && Number.isSafeInteger(item.count) && item.count>=0) : [];
    const exclusions=Array.isArray(scope.exclusions) ? scope.exclusions.filter(reason=>typeof reason==='string') : [];
    summary.append(element('strong','',exclusions.length?'검색 범위와 제외 사유':'검색 범위'));
    if(typeof scope.label==='string')summary.append('  ·  '+scope.label);
    const data=element('div','chat-counts');
    for(const item of counts)data.append(element('span','',item.label+' '+item.count.toLocaleString('ko-KR')+'편'));
    summary.append(data);
    details.append(summary);
    if(exclusions.length) {
      const reasons=element('ul');
      for(const text of exclusions)reasons.append(element('li','',text));
      details.append(reasons);
    } else {
      details.append(element('p','','별도로 기록된 제외 사유가 없습니다.'));
    }
    return details;
  }
  function followUp(message,notice) {
    if(pending || preparing) {notice.textContent='진행 중인 답변이 끝나면 다시 선택해 주세요.';return;}
    if(input.value.trim()) {
      notice.textContent='작성 중인 질문을 유지했습니다. 입력창을 비운 다음 다시 선택해 주세요.';
      input.focus();return;
    }
    const focus={
      'paper-recall':'가장 유력한 후보와 다른 후보가 각각 어떤 단서와 일치하고 어디서 어긋나는지',
      'topic-contrast':'두 자료의 연구 방법과 검증 방식이 어떻게 다른지, 자료 구성 차이가 결과에 미칠 영향은 무엇인지',
      'year-contrast':'두 연도의 연구 방법과 검증 방식이 어떻게 다른지, 수록 범위에 따른 편향은 무엇인지',
      ranking:'기관별 대표 연구와 공동 연구의 기여를 구분하고 편수로 판단하기 어려운 점을',
      transfer:'적용에 필요한 조건과 실패 사례, 검증할 기준선을',
      opportunities:'후보별 선행 연구와 기관 역량의 근거, 반례와 검증 과제를',
    }[message.route] || '접근법별 작동 원리와 검증 조건, 반례와 한계를';
    const original=message.original || message.question;
    const request=original+'\n\n'+focus+' 근거 논문을 인용해 더 깊게 조사해 줘. 확인한 사실과 추론을 구분해 줘.';
    if(input.maxLength>0 && request.length>input.maxLength) {
      notice.textContent='원래 질문이 길어 초안을 넣을 수 없습니다. 질문을 짧게 작성해 주세요.';return;
    }
    input.value=request;
    thread().deepen={original,scope:message.scope};
    input.dispatchEvent(new Event('input'));
    input.focus();
    notice.textContent='후속 질문 초안을 넣었습니다. 내용을 확인한 뒤 선택한 모델로 전송하세요.';
  }
  function readingActions(message,box) {
    const papers=message.citations.filter(c=>c.kind==='paper');
    const panel=element('section','chat-reading'), bar=element('div','chat-reading-actions');
    const tray=element('div','chat-reading-tray'), notice=element('div','chat-action-notice');
    notice.setAttribute('role','status');tray.hidden=true;
    const action=(label,cls,callback)=>{
      const b=element('button',cls,label);b.type='button';
      b.onclick=()=>{notice.textContent='';callback(b);};
      bar.append(b);return b;
    };
    const disclosure=(label,cls,render)=>{
      const toggle=action(label,cls,b=>{
        const open=b.getAttribute('aria-expanded')!=='true';
        for(const other of bar.querySelectorAll('[aria-expanded]'))other.setAttribute('aria-expanded','false');
        tray.replaceChildren();tray.hidden=!open;
        if(open){b.setAttribute('aria-expanded','true');render();}
      });
      toggle.setAttribute('aria-expanded','false');
    };
    if(papers.length) {
      const original=papers.some(p=>p.reviewURL && (p.has_text===true || /^[A-Z0-9]{8}$/.test(p.pdf_key)));
      disclosure(original?'근거 원문 보기':'근거 보기','chat-show-papers',()=>{
        const list=element('ol','chat-paper-list');
        for(const paper of papers) {
          const item=element('li');
          const entry=element('button','chat-reading-title','['+paper.id+'] '+paper.label);
          entry.type='button';entry.title='이 답변에서 인용한 근거로 이동';
          entry.onclick=()=>window.KGAnswers.focusEvidence(box,paper.id);
          item.append(entry);
          const links=window.KGAnswers.paperActions(paper,'논문 리뷰 ↗');
          if(!links.querySelector('.paper-text,.paper-pdf'))links.append(element('span','','소장 원문 미확인'));
          item.append(links);list.append(item);
        }
        tray.append(list);
      });
    } else if(message.citations.length) {
      action('근거 보기','chat-show-papers',()=>window.KGAnswers.focusEvidence(box,message.citations[0].id));
    }
    const nodes=papers.filter(c=>nodeID.test(c.node_id));
    if(nodes.length && window.PaperKG?.relatedPapers)disclosure('관련 연구 연결 보기','chat-show-related',()=>{
      const select=element('select'), list=element('ul','chat-related-list');
      select.setAttribute('aria-label','연결을 확인할 근거 논문');
      for(const paper of nodes)select.add(new Option('['+paper.id+'] '+paper.label,paper.node_id));
      select.onchange=()=>{
        list.replaceChildren();
        // A graph can be inspected while the conversation stays on another view.
        const graphScope=window.PaperKG.getContext();
        if(graphScope.snapshot_id!==message.scope.snapshot_id) {
          list.append(element('li','',STALE));return;
        }
        const links=window.PaperKG.relatedPapers({snapshot_id:message.scope.snapshot_id,node_id:select.value});
        for(const paper of links) {
          const item=element('li'), link=element('button','chat-reading-title',paper.label);
          link.type='button';link.onclick=()=>reveal(paper,graphScope);
          item.append(element('small','',paper.relation),link);list.append(item);
        }
        if(!links.length)list.append(element('li','','현재 그래프와 필터에서 직접 연결된 논문이 없습니다.'));
      };
      select.onchange();tray.append(select,list);
    });
    if(!message.localOnly && !message.fileContext.length && papers.length) {
      const deep=action('더 깊게 조사','chat-deepen',()=>followUp(message,notice));
      deep.title='전송 전에 수정할 수 있는 후속 질문을 작성합니다.';
    }
    panel.append(bar,tray,notice);
    return panel;
  }
  function messageView(message) {
    const box=element('article',`chat-message ${message.role}`);
    box.append(element('div','chat-author',message.role==='user'?'나':message.direct?'KG 직접 조회 · 모델 호출 없음':'KG 답변'));
    if (message.role==='user') {
      box.append(element('div','chat-text',message.content));
      if(message.attachments?.length)box.append(element('div','chat-message-files','첨부: '+message.attachments.join(' · ')));
      const elapsed=element('div','chat-elapsed',elapsedText(message));
      if (message.elapsedMs===undefined) {
        elapsed.setAttribute('role','timer');
        elapsed.setAttribute('aria-live','off');
      }
      box.append(elapsed);
      if (message.scope.selected_label) box.append(element('div','chat-message-scope',`선택 노드 · ${message.scope.selected_label}`));
      return box;
    }
    if (message.archived) {
      // Read-only transcript. Old evidence buttons, graph highlights, figure
      // generation and follow-up handles must not act on the replacement KG.
      box.append(element('div','chat-message-scope','갱신 전 답변 · 새 질문에 이전 대화는 전달되지 않습니다. 필요한 맥락은 질문에 포함해 주세요.'),
        element('div','chat-text',message.content));
      return box;
    }
    if(message.verificationNotice)box.append(element('aside','answer-verification-notice',message.verificationNotice));
    if(message.scopeNote) box.append(appliedScope(message.scopeNote));
    else if(message.filterLabel && !message.readingScope) box.append(element('p','chat-filter-label',message.filterLabel));
    const citations=message.citations || [];
    const evidence=element('details','chat-evidence');
    const references=evidenceNodes(message);
    if(references.length) {
      const replay=element('button','chat-ref-button','그래프에 근거 표시');
      replay.type='button';
      replay.setAttribute('aria-pressed',String(thread().highlight===message));
      replay.onclick=()=>{
        const active=thread().highlight===message;
        thread().highlight=active ? null : message;
        for (const btn of document.querySelectorAll('.chat-ref-button')) btn.setAttribute('aria-pressed',String(!active && btn===replay));
        window.PaperKG.displayReferences(active ? [] : references,active ? [] : message.corpus);
      };
      box.firstElementChild.append(replay);
    }
    const narrative=text=>answerText(text,citations,source=>window.KGAnswers.focusEvidence(box,source.id));
    const landscape=message.view?.landscape;
    // Use only complete, already verified passages. History and exports retain the authored text.
    const insights=!landscape && message.view?.insights?.items.length;
    const lead=message.lead;
    if(insights)box.append(window.KGAnswers.insightsBlock(message,true,narrative));
    if(lead) {
      const intro=element('section','chat-conclusion');
      intro.append(narrative(lead));box.append(intro);
    }
    if(message.readingScope)box.append(readingScope(message.readingScope));
    const quality=message.quality;
    const excluded=!message.verificationNotice && quality?.excluded_claims;
    if(quality && (quality.cited_papers || excluded || quality.graph_sources)) {
      const note=element('details','chat-quality');
      const counts=['근거 확인'];
      if(quality.cited_papers) counts.push('인용 논문 '+quality.cited_papers+'편 중 발췌 '+quality.excerpt_papers+'편');
      if(quality.graph_sources) counts.push('KG 자료 '+quality.graph_sources+'건');
      if(quality.checked_measurements) counts.push('수치 대조 '+quality.checked_measurements+'건');
      if(excluded) counts.push('제외 문단 '+excluded+'개');
      note.append(element('summary','',counts.join(' · ')));
      if(quality.guidance) note.append(element('p','',quality.guidance));
      for(const item of quality.contrasts || []) {
        note.append(narrative(item.metric+' 증가 ['+item.up+'] · 감소 ['+item.down+'] — '+item.caution));
      }
      note.open=!!(excluded || quality.contrasts?.length);
      box.append(note);
    }
    if(message.timing) {
      const labels={retrieval:'검색',web:'웹',plan:'계획',refinement:'재검색',generation:'답변 생성·검증'};
      const steps=Object.entries(message.timing).filter(([k,v])=>labels[k] && Number.isFinite(v));
      if(steps.length)box.append(element('div','chat-elapsed',steps.map(([k,v])=>labels[k]+' '+Math.round(v)+'ms').join(' · ')));
    }
    if(citations.length)box.append(readingActions(message,box));
    if (landscape) {
      const linked=(text,refs=[])=>{
        const value=String(text??'');
        const suffix=(Array.isArray(refs)?refs:[]).filter(id=>!value.includes('['+id+']')).map(id=>'['+id+']');
        return narrative([value,...suffix].filter(Boolean).join(' '));
      };
      const research=element('section','landscape-chat-chapter');
      research.append(element('h3','','I. 연구 흐름'));
      research.append(element('h4','','1. 범위와 분포'));
      if(landscape.scope)research.append(narrative(landscape.scope+' [G1]'));
      research.append(window.KGAnswers.mount(message));
      research.append(element('h4','','2. 주요 방법 계열'));
      const families=element('ul','landscape-method-families');
      for(const section of landscape.sections||[]) {
        const family=element('li','landscape-method-family');
        const name=section.title||'연구 흐름';
        family.append(element('strong','',`(${name}${section.count===undefined?'':`: ${section.count}편`})`));
        const branches=element('ul','landscape-branches');
        for(const branch of section.branches||[]) {
          const item=element('li');
          if(branch.text)item.append(linked(branch.text,branch.refs));
          else if(branch.refs?.length)item.append(linked('',branch.refs));
          if(branch.note) {
            const notes=element('ul','landscape-branch-notes'),note=element('li');
            note.append(document.createTextNode('※ '),linked(branch.note));
            notes.append(note);item.append(notes);
          }
          if(item.textContent.trim())branches.append(item);
        }
        if(branches.childElementCount)family.append(branches);
        families.append(family);
      }
      if(families.childElementCount)research.append(families);
      box.append(research);

      const detail=element('section','landscape-chat-chapter');
      detail.append(element('h3','','II. 방법론별 상세'));
      const order=[['overview','개관'],['motivation','동기'],['approach','접근'],['result','결과'],['limit','한계']];
      for (const [i,section] of (landscape.sections||[]).entries()) {
        const flow=element('section','landscape-section');
        flow.dataset.ref=section.representative||section.example?.ref||'';
        flow.tabIndex=-1;
        flow.append(element('h4','',`${i+1}. ${section.title||'연구 흐름'}`));
        const outline=section.outline||{};
        const hasOutline=order.some(([key])=>Array.isArray(outline[key])&&outline[key].length);
        if(hasOutline){
          const list=element('ol','landscape-outline');
          for(const [key,label] of order) {
            const claims=Array.isArray(outline[key])?outline[key]:[];
            if(!claims.length)continue;
            const step=element('li','landscape-outline-step');
            step.append(element('strong','',`(${label}) `));
            for(const [index,claim] of claims.entries()){
              if(index)step.append(document.createTextNode(' '));
              if(claim?.text || claim?.refs?.length)step.append(linked(claim?.text,claim?.refs));
            }
            list.append(step);
          }
          flow.append(list);
        }else{
          const legacy=[['기존 개관',section.overview,section.overview_refs],
            ['기존 비교',section.comparison,section.refs]].filter(([,text])=>typeof text==='string'&&text.trim());
          if(!legacy.length && typeof section.body==='string'&&section.body.trim())
            legacy.push(['기존 상세',section.body,section.refs]);
          if(!legacy.length && typeof section.description==='string'&&section.description.trim())
            legacy.push(['기존 설명',section.description,section.refs]);
          if(legacy.length){
            const list=element('ul','landscape-outline landscape-outline-legacy');
            for(const [label,text,refs] of legacy){
              const item=element('li','landscape-outline-step');
              item.append(element('strong','',`(${label}) `),linked(text,refs));list.append(item);
            }
            flow.append(list);
          }
        }
        const example=section.example||{},ref=example.ref||section.representative;
        if(example.title||example.text||ref) {
          const representative=element('article','landscape-representative');
          representative.append(element('p','landscape-report-label','대표 논문'));
          const source=citations.find(item=>item.id===ref),reference=source?.bibliography?.text;
          representative.append(reference ? element('p','landscape-reference',reference)
            : element('h4','',example.title||source?.label||'대표 논문'));
          if(ref)representative.append(linked('['+ref+']'));
          const points=window.KGAnswers?.representativePoints?.(example)||[];
          if(points.length) {
            const list=element('ul','landscape-representative-points');
            for(const [label,text] of points) {
              const item=element('li');
              item.append(element('strong','',`(${label}) `),linked(text));
              list.append(item);
            }
            representative.append(list);
          } else if(example.text) representative.append(linked(example.text));
          flow.append(representative);
        }
        detail.append(flow);
      }
      box.append(detail);
    } else {
      if(message.view)box.append(window.KGAnswers.mount(message));
      const main=window.KGAnswers.mainText(message);
      const body=lead ? main.split('\n\n').filter(p=>p!==lead).join('\n\n') : main;
      if(body && message.direct && ['method-examples','paper-recall'].includes(message.route)) {
        const details=element('details','chat-full-answer');
        details.append(element('summary','','사례별 발췌와 선정 기준'),narrative(body));
        box.append(details);
      } else if(body)box.append(narrative(body));
    }
    if(message.web) box.append(window.KGAnswers.webSection(message.web));
    if(!landscape && message.view?.insights?.items.length)box.append(window.KGAnswers.insightsBlock(message,false,narrative));
    function sourceList(details, sources, label) {
      if (!sources?.length) return;
      details.append(element('summary','',label));
      const list=element('ol');
      for (const source of sources) {
        const item=element('li');
        if(source.id){item.dataset.ref=source.id;item.tabIndex=-1;}
        const prefix=(source.id ? '['+source.id+'] ' : '')+
          (source.group ? source.group+(source.representative?' · 대표 논문':'')+' / ' : '');
        const title=element(source.node_id?'button':'div','chat-source-title',prefix+source.label);
        if (source.node_id) {title.type='button';title.onclick=()=>reveal(source,message.scope);}
        item.append(title);
        if (source.evidence_path) item.append(element("div","chat-message-scope","검색 근거 · "+source.evidence_path));
        if (Array.isArray(source.affiliations)) item.append(element('div','chat-message-scope','서지 소속 · '+source.affiliations.join(', ')));
        if (source.excerpt) item.append(element('blockquote','',source.excerpt));
        const links=element('div','chat-source-links');
        if (source.node_id) {
          const nodeLink=element('button','','그래프에서 보기'); nodeLink.type='button';nodeLink.onclick=()=>reveal(source,message.scope);links.append(nodeLink);
        }
        const url=safeReviewURL(source.url);
        if (url)links.append(window.KGAnswers.paperActions({...source,reviewURL:url},'논문 리뷰 ↗'));
        item.append(links); list.append(item);
      }
      details.append(list);box.append(details);
    }
    sourceList(evidence,citations,landscape?'참고문헌 '+citations.filter(c=>c.kind==='paper').length+'편 · 집계 근거 1건':
      '참고한 근거 '+citations.length+'개');
    const supplement=window.KGAnswers.surveySupplement(message);
    if(supplement)box.append(supplement);
    if (message.shared?.length) {
      sourceList(element('details','chat-evidence'),message.shared,'공통 노드 '+message.shared.length+'개 보기');
    }
    if (message.additional?.length) {
      sourceList(element('details','chat-evidence'),message.additional,'함께 찾은 자료 '+message.additional.length+
        (supplement?'건 · 검색 결과에만 포함':'건 · 본문 인용 제외'));
    }
    if(window.KGFeedback)box.append(window.KGFeedback.panel(message,element));
    // The server answers with the settings it actually used, so a dial is checked against the reply.
    if (message.settings) box.append(element('div','chat-message-settings',`이 답변 설정 · ${message.settings}`));
    for(const file of message.fileContext || []) {
      const listed=message.route==='topic-contrast' && Number.isSafeInteger(file.listed_count) && file.listed_count>0;
      const detail=listed ? `Natural/Applied Science 논문 링크 ${file.listed_count.toLocaleString('ko-KR')}편 확인`
        : `${file.partial?'관련 부분 발췌':'전달한 텍스트'} ${Number(file.chars).toLocaleString('ko-KR')}자`;
      box.append(element('div','chat-message-settings',`${file.name} · ${detail}`));
    }
    return box;
  }
  function renderMessages(searchOnly=null) {
    const messages=$('#chatMessages');messages.replaceChildren();
    const items=thread().messages;
    exportsUI?.update(thread());
    window.PaperKG.displayReferences(evidenceNodes(thread().highlight),thread().highlight?.corpus);
    if (!items.length && !searchOnly) {
      messages.append(welcome());
      messages.scrollTop=0;
      return;
    }
    for (const message of items) {
      messages.append(messageView(message));
      if (message.plan && !message.archived) messages.append(planView(message));
    }
    if (pending?.key===activeKey && pending.preview) messages.append(pending.preview);
    if(searchOnly) {
      // Keep only the original search list in this render, outside history and answer exports.
      const card=element('article','chat-message chat-stream chat-search-only');
      card.append(element('div','chat-author','검색한 논문 · 생성 답변 없음'),searchOnly);
      messages.append(card);
    }
    const last = messages.lastElementChild;
    const question=last?.classList.contains('plan') ? last.previousElementSibling
      : last?.previousElementSibling?.classList.contains('plan') ? last.previousElementSibling.previousElementSibling : last?.previousElementSibling;
    if ((last?.classList.contains('assistant') || last?.classList.contains('plan') || last?.classList.contains('chat-stream')) && question?.classList.contains('user')) {
      // Keep the elapsed time in view and reserve most of the panel for the reply.
      const start=question.offsetHeight<=messages.clientHeight/3 ? question : question.querySelector('.chat-elapsed');
      messages.scrollTop += (start || last).getBoundingClientRect().top - messages.getBoundingClientRect().top - 8;
    } else {
      messages.scrollTop=messages.scrollHeight;
    }
  }
  const STREAM='application/x-ndjson';
  const STALE='화면과 응답의 지식그래프 버전이 다릅니다. 새로고침한 뒤 질문을 다시 보내 주세요.';
  async function streamedReply(response,request,scope,planning) {
    const reader=response.body.getReader(), decode=new TextDecoder('utf-8',{fatal:true});
    const broken=()=>new Error('답변 전송이 중단되었습니다. 질문을 다시 보내 주세요.');
    let buffer='', result=null, lead='', preview=null, sawEvidence=false;
    const publish=(label,body)=>{
      preview=element('article','chat-message chat-stream');
      preview.append(element('div','chat-author',label),body);
      request.preview=preview;
      request.message.planOpen ??= false;
      if(request.key===activeKey) renderMessages();
    };
    function accept(event) {
      if(request!==pending || request.controller.signal.aborted) throw broken();
      if(event?.snapshot_id!==scope.snapshot_id) throw new Error(STALE);
      if(result || !event) throw broken();
      if(event.type==='error') {
        if(typeof event.error!=='string' || !event.error.trim())throw broken();
        request.generationFailed=!planning && sawEvidence && Boolean(scope.snapshot_id) && event.status===502;
        throw new Error(event.error);
      }
      if(event.type==='complete') {
        result=event.result;
        if(!result || result.snapshot_id!==scope.snapshot_id) throw new Error(STALE);
        if(lead && !result.answer?.split('\n\n').includes(lead)) throw broken();
        return;
      }
      if(planning) {
        if(event.type!=='candidates' || preview || !Array.isArray(event.papers) ||
            !event.papers.length || event.papers.length>3) throw broken();
        // The temporary preview belongs only to the pending request, never a conversation turn.
        const list=element('ol','chat-candidates');
        for(const paper of event.papers) {
          if(typeof paper?.label!=='string' || !paper.label.trim() ||
              (paper.excerpt!=null && typeof paper.excerpt!=='string')) throw broken();
          const item=element('li'), url=safeReviewURL(paper.url);
          item.append(element('strong','',paper.label));
          if(url) {
            const link=element('a','','논문 리뷰 ↗');
            link.href=url;link.target='_blank';link.rel='noopener';
            link.setAttribute('aria-label',paper.label+' 논문 리뷰 새 창에서 열기');
            item.append(' ',link);
          }
          if(paper.excerpt)item.append(element('div','chat-stream-source',paper.excerpt));
          list.append(item);
        }
        if(!request.candidatesCleared && request.key===activeKey) {
          request.candidates=list;
          publish('먼저 찾은 논문 · 답변 근거 검토 중',list);
        }
        return;
      }
      if(event.type==='evidence' && !preview) {
        sawEvidence=true;
        const body=element('div','chat-text','그래프에서 답변 근거를 찾았습니다.');
        if(Number.isSafeInteger(event.paper_count) && event.paper_count>0 &&
            /^G\d+$/.test(event.first?.id) && typeof event.first?.label==='string') {
          body.textContent='검토할 논문 자료 '+event.paper_count.toLocaleString('ko-KR')+'건';
          const papers=Array.isArray(event.papers) && event.papers.length ? event.papers.slice(0,5) : [event.first];
          for(const p of papers)if(/^G\d+$/.test(p?.id) && typeof p.label==='string')
            body.append(element('div','chat-stream-source','['+p.id+'] '+p.label));
        }
        publish('검색한 근거',body);
        return;
      }
      if(event.type!==(lead?'section':'conclusion') || typeof event.text!=='string' ||
          !Array.isArray(event.citations) || !event.citations.length) throw broken();
      const ids=event.text.match(/\[G\d+\]/g) || [];
      if(!ids.length || !ids.every(ref=>event.citations.some(c=>c?.id===ref.slice(1,-1) && typeof c.label==='string'))) throw broken();
      const source=element('div','chat-stream-source');
      const show=c=>{source.textContent='['+c.id+'] '+c.label;};
      const section=element('section','chat-stream-section');
      section.append(answerText(event.text,event.citations,show),source);
      show(event.citations[0]);
      if(!lead) {
        lead=event.text;
        publish('핵심 답변',section);
      } else preview.append(section);
    }
    try {
      for(;;) {
        const {value,done}=await reader.read();
        buffer+=decode.decode(value,{stream:!done});
        let end;
        while((end=buffer.indexOf('\n'))>=0) {
          const line=buffer.slice(0,end);
          buffer=buffer.slice(end+1);
          let event;
          try {event=JSON.parse(line);} catch {throw broken();}
          accept(event);
        }
        if(done) break;
      }
      if(!result || buffer.trim()) throw broken();
      return {result,lead};
    } finally {
      await reader.cancel().catch(()=>{});
      reader.releaseLock();
    }
  }
  function stopWaiting() {
    if (preparing) {
      const request=preparing;
      preparing=null;
      request.controller.abort();
      thread(request.key).error='질문 전송을 중지했습니다. 그래프 갱신은 서버에서 계속될 수 있습니다.';
      controls();
    }
    if (!pending) return;
    const request=pending;
    clearInterval(request.clock);
    pending=null; ++sequence;request.controller.abort();
    const previous=thread(request.key);
    previous.error='응답 대기를 중지했습니다. 서버의 계산은 잠시 계속될 수 있습니다.';
    previous.draft=request.question;
    // An unanswered user turn must not become evidence for a follow-up.
    previous.messages=previous.messages.filter(message=>message!==request.message);
    if (request.key===activeKey) {$('#chatQuestion').value=previous.draft;renderMessages();}
    controls();
  }
  async function prepare(reload=false) {
    if (pending || preparing || files.busy()) throw new Error('진행 중인 작업이 끝나면 다시 시도해 주세요.');
    const scope=context, key=activeKey, current=thread();
    const job={key,controller:new AbortController()};
    preparing=job;
    current.error='';
    controls();
    try {
      let attached;
      if (!reload) {
        attached=await files.prepare(input.value.trim(),key);
        if (job!==preparing || key!==activeKey) return;
        input.value=current.draft=attached.question;
      }
      const follow=current.deepen;
      if (window.PaperKG.ensureFresh) {
        await window.PaperKG.ensureFresh({scope,reload,signal:job.controller.signal,question:attached?.question,
          progress(text){job.progress=text;controls();}});
      }
      if (job!==preparing || key!==activeKey || current!==thread()) return;
      if (!reload && (!context.ready || attached.question!==input.value))
        throw new Error('대화 기준이나 질문이 바뀌었습니다. 확인한 뒤 다시 보내 주세요.');
      if (!reload && scope.snapshot_id!==context.snapshot_id && (follow || current.messages.length))
        throw new Error('그래프를 갱신했습니다. 이전 대화는 새 답변에 전달되지 않습니다. 필요한 맥락을 질문에 넣고 다시 보내 주세요.');
      return attached;
    } catch (error) {
      if (job!==preparing) return;
      current.error=error.message;
      if (reload) throw error;
    } finally {
      if (job===preparing) {preparing=null;controls();}
    }
  }
  window.KGChatReload=()=>prepare(true);
  async function send(event, evidenceOnly=false) {
    event.preventDefault();
    if ($('#chatSend').disabled) return;
    if (!input.value.trim()) return;
    clearCandidates();
    const current=thread(), key=activeKey;
    const provider=evidenceOnly ? null : selectedProvider(), chosen=chosenSettings(provider);
    const attached=await prepare();
    if (!attached || key!==activeKey || current!==thread()) return;
    const question=attached.question;
    const history=current.messages.filter(item=>!item.localOnly && !item.archived && item.scope.snapshot_id===context.snapshot_id)
      .slice(-8).map(message=>({role:message.role,content:(message.role==='user' && message.scope.selected_label ? `[당시 선택 노드: ${message.scope.selected_label}]\n` : '')+message.content.slice(0,2500)}));
    const search=web.checked;
    const follow=provider?.available && !search && !attached.ids.length && current.deepen &&
      question.startsWith(current.deepen.original+'\n\n') ? current.deepen : null;
    const scope={...(follow?.scope || context)};
    clearOptions();
    const message={role:'user',content:question,scope,attachments:attached.names,startedAt:performance.now()};
    const id=++sequence,controller=new AbortController();
    const clock=setInterval(()=>{
      if (key!==activeKey || id!==sequence) return;
      const elapsed=$('#chatMessages .chat-elapsed[role=timer]');
      if (elapsed) elapsed.textContent=elapsedText(message);
    },1000);
    pending={id,key,controller,question,message,clock};
    current.messages.push(message);current.draft='';current.error='';$('#chatQuestion').value='';controls();renderMessages();
    const body={question,history,scope:{mode:scope.mode,topic:scope.topic,selected_id:scope.selected_id || null,snapshot_id:scope.snapshot_id},
      provider:configuration?.available && provider?.available ? provider.id : 'kg',...chosen,
      ...(current.continuationId ? {continuation_id:current.continuationId} : {}),
      ...(follow ? {deepen:follow.original} : {}),
      ...(search ? {web_search:true} : {}),...(attached.ids.length?{attachments:attached.ids}:{})};
    // Local answers were measured at 15초~4분, and the owner asked to triple the original 5분 wait,
    // so each step waits 15분: the plan (300초 a call, 600초 at 최대·Ultra), then the answer it frames
    // (the server ends one within 870초 and caps a request at 1,200초).
    let lead='';
    const post=async(path,payload)=>{
      const timer=setTimeout(()=>controller.abort('timeout'),900000);
      try {
        const headers={'Content-Type':'application/json'};
        if (path==='/api/chat/plan') headers.Prefer='return=representation';
        if (window.ReadableStream && window.TextDecoder) headers.Accept=STREAM;
        const response=await fetch(path,{method:'POST',headers,signal:controller.signal,body:JSON.stringify(payload)});
        if (headers.Accept && response.ok && response.headers?.get('Content-Type')?.split(';')[0].trim().toLowerCase()===STREAM) {
          if (id!==sequence) return;
          const streamed=await streamedReply(response,pending,scope,path==='/api/chat/plan');
          lead=streamed.lead;
          return streamed.result;
        }
        const result=await response.json().catch(()=>({}));
        if (id===sequence && !response.ok) throw new Error(typeof result.error==='string' ? result.error : result.error?.message || `답변을 받지 못했습니다 (${response.status}).`);
        if (result.snapshot_id !== scope.snapshot_id)
          throw new Error(STALE);
        return result;
      } finally {clearTimeout(timer);}
    };
    try {
      // The plan comes first and is shown while the evidence it calls for is gathered and answered.
      const planned=await post('/api/chat/plan',body);
      if (id!==sequence) return;
      let result=planned;
      if (planned.provider!=='kg' || planned.status!=='completed') {
        const plan=planCard(planned.plan);
        if (!plan || typeof planned.plan_id!=='string') throw new Error('답변 계획을 읽지 못했습니다. 다시 질문해 주세요.');
        if(plan.failure || plan.source==='keywords' || (planned.provider && planned.provider!==body.provider))clearCandidates();
        message.plan=plan;controls();
        if (key===activeKey) renderMessages();
        result=await post('/api/chat',{...body,plan_id:planned.plan_id});
      }
      if (id!==sequence) return;
      if (typeof result.answer!=='string' || !result.answer.trim() || !Array.isArray(result.citations)) throw new Error('답변 형식을 읽지 못했습니다. 다시 질문해 주세요.');
      message.elapsedMs=performance.now()-message.startedAt;
      const seen=new Set();
      const citations=result.citations.filter(source=>{
        if (!source || !/^G\d+$/.test(source.id) || seen.has(source.id) || typeof source.label!=='string') return false;
        seen.add(source.id);return true;
      });
      const nodes=items=>Array.isArray(items) ? items.filter(source=>typeof source?.label==='string' && nodeID.test(source.node_id)) : [];
      const additional=nodes(result.context?.additional_papers).map(p=>({...p,reviewURL:safeReviewURL(p.url)}));
      const shared=nodes(result.context?.shared_nodes);
      for(const citation of citations) citation.reviewURL=safeReviewURL(citation.url);
      const view=result.presentation || {title:'핵심 내용',columns:[],rows:[],figures:[]};
      const verificationNotice=window.KGAnswers.verificationNotice(view);
      const direct=result.provider==='kg';
      const paragraphs=result.answer.split('\n\n');
      const headline=paragraphs.find(p=>/^\*\*(?:핵심 답변|결론|핵심 요약|종합 판단)\*\*/.test(p));
      if(headline)lead=headline;
      else if(!lead && citations.length && !view.landscape && !view.insights?.items.length)
        lead=paragraphs.find(p=>!p.startsWith('**분석 범위**') && /\[G\d+\]/.test(p)) || '';
      if(view.insights?.items.length && !view.landscape && !headline)lead='';
      const corpus=nodes(result.context?.corpus).map(p=>({...p,reviewURL:safeReviewURL(p.url)}));
      current.deepen=null;
      message.localOnly=!!result.context?.local_only;
      if (result.status==='completed' && !message.localOnly && typeof result.continuation_id==='string' &&
          /^[A-Za-z0-9_-]{32}$/.test(result.continuation_id)) current.continuationId=result.continuation_id;
      else delete current.continuationId;
      current.messages.push({role:'assistant',status:result.status,localOnly:message.localOnly,content:result.answer,lead,citations,scope,additional,shared,corpus,
        standalone:!history.length && !scope.selected_id && !search && !attached.ids.length && !follow,
        route:result.context?.retrieval,timing:result.context?.timings_ms,quality:result.context?.evidence_quality,readingScope:result.context?.answer_scope,original:body.deepen,
        methodRows:Array.isArray(result.context?.method_rows) ? result.context.method_rows : [],
        scopeNote:scopeNote(result.context?.scope_note) || message.plan?.scopeNote,
        filterLabel:result.context?.filter_label,web:result.context?.web_search,
        fileContext:(result.context?.attachments || []).filter(file=>typeof file.name==='string' && Number.isFinite(file.chars)),
        // A saved figure preference must not send a direct lookup or a supplement-only result.
        view,question,answerId:result.answer_id,direct,figureAuto:direct || result.context?.survey_supplement_only ? false : undefined,
        model:result.model || (direct ? 'KG 직접 조회' : provider?.label || 'KG'),
        date:new Date().toLocaleDateString('ko-KR'),
        verificationNotice,settings:direct ? '' : settingsSummary(result.settings, result.provider || provider?.id,verificationNotice)});
      current.highlight=current.messages.at(-1);
      if (current.messages.length>40) current.messages.splice(0,current.messages.length-40);
    } catch (error) {
      if (id!==sequence) return;
      current.messages=current.messages.filter(item=>item!==message);
      current.draft=question;
      current.error=controller.signal.aborted ? '응답 시간이 길어 대기를 중지했습니다. 모델 상태를 확인한 뒤 다시 질문해 주세요.'
        : error.message || '서버에 연결하지 못했습니다. KG 서버와 모델 연결을 확인해 주세요.';
      if (key===activeKey) $('#chatQuestion').value=question;
    } finally {
      clearInterval(clock);
      if (id===sequence) {
        const searchOnly=body.provider==='local' && !controller.signal.aborted && pending.generationFailed
          ? pending.candidates : null;
        pending=null;
        controls();
        if (key===activeKey) renderMessages(searchOnly);
      }
    }
  }
  $('#chatUseView').onclick=()=>updateContext({...window.PaperKG.getContext(),inspect:false});
  $('#chatSelectedInfo').onclick=()=>window.PaperKG.reveal({...context,node_id:context.selected_id});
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
    if (!manualTokens(provider)) return;
    rememberSettings(provider.id,{max_output_tokens:Number($('#chatTokens').value)});
  };
  $('#chatForm').onsubmit=send;
  $('#chatEvidenceOnly')?.addEventListener('click',event=>send(event,true));
  $('#chatQuestion').oninput=()=>{
    const current=thread();
    current.draft=input.value;
    if(current.deepen && !current.draft.startsWith(current.deepen.original+'\n\n'))current.deepen=null;
    controls();suggestTopics();files.suggest();
  };
  $('#chatQuestion').onkeydown=event=>{
    if(files.keydown(event))return;
    if(!choices.hidden && !event.isComposing) {
      if(event.key==='Escape'){event.preventDefault();hideTopics();return;}
      if(event.key==='ArrowDown' || event.key==='ArrowUp'){
        event.preventDefault();selectOption(highlighted+(event.key==='ArrowDown'?1:-1));return;
      }
      if(event.key==='Enter' || (event.key==='Tab' && !event.shiftKey)) {
        event.preventDefault();choices.children[highlighted]?.click();return;
      }
    }
    if (event.key==='Enter' && !event.shiftKey && !event.isComposing) {event.preventDefault();$('#chatForm').requestSubmit();}
  };
  $('#chatStop').onclick=stopWaiting;
  $('#chatNew').onclick=()=>{
    exportsUI?.clear(thread());
    clearOptions();
    if(preparing?.key===activeKey || pending?.key===activeKey) stopWaiting();
    files.clear();
    threads.set(activeKey,{messages:[],draft:'',error:''});$('#chatQuestion').value='';renderMessages();controls();$('#chatQuestion').focus();
  };
  $('#chatReconnect').onclick=checkConfiguration;
  $('[data-hide="chat"]')?.addEventListener('click',clearCandidates);
  $('[data-panel="chat"]')?.addEventListener('change',event=>{if(!event.target.checked)clearCandidates();});
  window.addEventListener('kg:context',event=>updateContext(event.detail));
  window.addEventListener('pagehide',()=>{
    clearCandidates();stopWaiting();
    for (const item of threads.values()) delete item.continuationId;
  });
  renderMessages();updateContext(context);checkConfiguration();
})();
