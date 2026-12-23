/* Explicit ratings only. Do not serialize the message or its conversation. */
(() => {
  'use strict';
  const labels = {helpful:'도움 됨',wrong_paper:'논문이 다름',wrong_evidence:'근거가 다름',
    incomplete:'답변이 부족함',slow:'너무 느림'};
  function payload(message, rating, optIn) {
    const body={rating,route:message.route || 'unknown'};
    if(optIn && message.standalone && !message.localOnly && message.question) {
      body.question=message.question;
      const slugs=new Set();
      for(const item of message.citations || []) {
        if(item.kind!=='paper' || !item.reviewURL)continue;
        try {
          const path=decodeURIComponent(new URL(item.reviewURL).pathname).normalize('NFC');
          const match=/^\/papers\/([\p{L}\p{N}][\p{L}\p{N}_-]{0,159})\/index\.html$/u.exec(path);
          if(match)slugs.add(match[1]);
        } catch { /* Invalid paper links are never replay targets. */ }
        if(slugs.size===5)break;
      }
      if(slugs.size)body.targets=[...slugs];
    }
    return body;
  }
  function panel(message, element) {
    const view=element('details','chat-feedback');
    const title=element('summary','',message.rated?'평가 저장됨 · '+labels[message.rated]:'답변 평가');
    view.append(title);
    if(message.rated)return element('small','chat-feedback',title.textContent);
    const row=element('div','chat-feedback-row');
    const select=element('select');
    select.setAttribute('aria-label','답변 평가 항목');
    for(const [id,label] of Object.entries(labels)) {
      const option=element('option','',label);
      option.value=id;select.append(option);
    }
    const submit=element('button','','저장');
    submit.type='button';
    row.append(select,submit);
    const check=element('input');
    check.type='checkbox';check.checked=false;
    const info=element('small','','기본으로 평가와 검색 유형만 이 컴퓨터에 저장합니다.');
    view.append(row,info);
    if(message.standalone && !message.localOnly) {
      const label=element('label');
      label.append(check,' 질문과 인용 논문 ID도 로컬에 저장');
      view.append(label,element('small','','인용 논문이 있는 독립 질문을 ‘도움 됨’으로 함께 저장하면 그래프 갱신 후 다시 검색합니다.'));
    }
    const status=element('small');
    status.setAttribute('role','status');
    view.append(status);
    submit.onclick=async()=>{
      if(message.ratingPending || message.rated)return;
      const data=payload(message,select.value,check.checked);
      message.ratingPending=submit.disabled=select.disabled=check.disabled=true;
      status.textContent='저장 중…';
      try {
        const response=await fetch('/api/chat/feedback',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify(data),signal:AbortSignal.timeout(8000)});
        if(!response.ok || !(await response.json()).saved)throw Error();
        message.rated=data.rating;
        view.replaceWith(element('small','chat-feedback','평가 저장됨 · '+labels[data.rating]));
      } catch {
        status.textContent='저장하지 못했습니다. 질문에 개인정보가 있으면 평가만 저장해 주세요.';
        submit.disabled=select.disabled=check.disabled=false;
      } finally {message.ratingPending=false;}
    };
    return view;
  }
  if(typeof module!=='undefined')module.exports={payload,panel};
  else window.KGFeedback={panel};
})();
