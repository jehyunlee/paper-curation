/* Snapshot completed turns only. No drafts, plans, model handles or file payloads. */
(() => {
  'use strict';
  const list=value=>Array.isArray(value)?value:[];
  const string=value=>typeof value==='string'?value:'';
  const compact=value=>string(value).replace(/\s+/g,' ').trim();
  const ref=/^G\d+$/;
  function plain(value) {
    return string(value)
      .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g,'')
      .replace(/-----BEGIN [^\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^\n]*PRIVATE KEY-----|$)/gi,'[비공개]')
      .replace(/\b(?:sk-[\w-]{6,}|AIza[\w-]{8,}|gh[pousr]_\w+|github_pat_[\w-]+|xox[baprs]-[\w-]+|(?:AKIA|ASIA)[A-Z0-9]{16}|bearer\s+\S+)/gi,'[비공개]')
      .replace(/(?:api[_ -]?key|password|secret|token|비밀번호|(?:continuation|plan|answer|attachment)[_-]?id)["']?\s*[:=]\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s,;]+)/gi,'[비공개]')
      .replace(/(?:\bfile:|\b[a-z]:[\\/]|\\\\|~\/|\.\.\/|\/(?:Users|home|Volumes|private|tmp|var|mnt|root|etc|opt)\/)[^"'<>|\n]*/gi,'[비공개 경로]')
      .replace(/https?:\/\/[^\s/]+@[^\s]+|[?&](?:auth|key|sig|signature|x-amz-signature|code)=[^\s&]*/gi,'[비공개]')
      .replace(/(?:^|\s)@(?:"[^"\n]+"|'[^'\n]+'|[^\s]+[/.]\S+)/g,' [첨부 문서]')
      .replace(/\b(?:javascript|vbscript|obsidian|data):\S+/gi,'[링크 제외]')
      .trim();
  }
  function publicLink(raw) {
    try {
      if (!/^https?:\/\//i.test(raw) || /[\s<>\\]/.test(raw)) return '';
      const url=new URL(raw);
      if (url.username || url.password || url.origin===location.origin ||
          /^(localhost|127\..*|0\.0\.0\.0|\[::1\])$/i.test(url.hostname)) return '';
      const decoded=decodeURIComponent(url.href);
      if (plain(decoded)!==decoded || /[?&](?:auth|key|sig|signature|x-amz-signature|code)=/i.test(decoded)) return '';
      return url.href;
    } catch {return '';}
  }
  function review(raw) {
    const url=window.KGAnswers.safeReviewURL(raw);
    if (!url) return null;
    const slug=decodeURIComponent(new URL(url).pathname).split('/')[2];
    return /^[\p{L}\p{N}][\p{L}\p{M}\p{N}._+-]*$/u.test(slug) ? {url,slug} : null;
  }
  function localImage(item,paper) {
    if (!paper || !Number.isSafeInteger(item?.size) || item.size<1 || item.size>4*1024*1024) return [];
    try {
      const url=new URL(item.url,location.origin);
      const prefix=new URL('figures/',paper.url).href;
      if (!url.href.startsWith(prefix) || url.search || url.hash ||
          !/^(?!\.)[^/\\%\x00-\x1f]+\.(?:png|webp|jpe?g)$/i.test(decodeURIComponent(url.href.slice(prefix.length)))) return [];
      return [{url:url.href,size:item.size,caption:plain(item.caption)}];
    } catch {return [];}
  }
  function generatedImage(extra) {
    if (!/^data:image\/(?:png|jpeg|webp|svg\+xml);base64,[a-zA-Z0-9+/]+={0,2}$/.test(extra?.src)) return;
    if (extra.src.startsWith('data:image/svg+xml')) {
      try {
        const xml=atob(extra.src.split(',')[1]);
        if (/<!DOCTYPE|<\?xml-stylesheet|<(?:script|foreignObject|image|style|use)\b|\b(?:href|on\w+)\s*=|url\(\s*[^#]/i.test(xml)) return;
      } catch {return;}
    }
    return {src:extra.src,provider:plain(extra.provider)};
  }
  // Copy only fields consumed by the passive report renderer. Live messages
  // also carry repaint callbacks, private request IDs and provider metadata.
  const fields=new Set(('title report_title columns rows cells refs paper role methods figures kind events date label nodes name task count '+
    'representative edges a b root insights items ending summary detail landscape scope sections branches text note outline '+
    'overview motivation approach result limit body description comparison overview_refs example contribution originality '+
    'claim_evidence source_id sentence_id claim quote measurements metric value unit direction condition verification_notice '+
    'method ref effect group sub year track affiliations evidence_role reason line').split(' '));
  function visible(data) {
    if (typeof data==='string') return plain(data);
    if (Array.isArray(data)) return data.map(visible);
    if (!data || typeof data!=='object') return data;
    return Object.fromEntries(Object.keys(data).filter(k=>fields.has(k)).map(k=>[k,visible(data[k])]));
  }
  function source(c) {
    const id=ref.test(c.id)?c.id:'';
    if (c.kind==='file' || c.kind==='attachment') return {id,kind:'file',label:'첨부 문서'};
    const paper=review(c.reviewURL || c.url);
    return {id,kind:plain(c.kind),label:plain(c.label),excerpt:plain(c.excerpt),
      reviewURL:paper?.url,url:paper?.url,slug:paper?.slug,has_text:c.has_text===true,
      bibliography:{text:plain(c.bibliography?.text),title:plain(c.bibliography?.title),url:publicLink(c.bibliography?.url)},
      group:plain(c.group),sub:plain(c.sub),year:visible(c.year),track:plain(c.track),
      representative:Boolean(c.representative),evidence_role:plain(c.evidence_role),
      affiliations:list(c.affiliations).map(plain),figures:list(c.figures).flatMap(f=>localImage(f,paper)),
      reason:plain(c.reason),sections:visible(list(c.sections))};
  }
  function answerData(m) {
    const seen=new Set();
    const citations=[];
    for (const c of list(m.citations)) {
      if (!ref.test(c?.id) || seen.has(c.id)) continue;
      seen.add(c.id);
      citations.push(source(c));
    }
    const fileIDs=new Set(citations.filter(c=>c.kind==='file').map(c=>c.id));
    const view={title:'KG 답변',columns:[],rows:[],figures:[],...visible(m.view)};
    view.claim_evidence=list(view.claim_evidence).filter(item=>!fileIDs.has(item.source_id));
    view.rows=list(view.rows).filter(row=>!list(row.refs).some(id=>fileIDs.has(id)));
    view.survey_supplement=list(m.view?.survey_supplement).filter(c=>c?.kind==='paper').map(source);
    const web=m.web && {message:plain(m.web.message),retrieved:plain(m.web.retrieved),
      items:list(m.web.items).map(w=>({id:plain(w.id),label:plain(w.label),date:plain(w.date),url:publicLink(w.url),
        summary:plain(w.summary),quote:plain(w.quote||w.excerpt)})).filter(w=>w.url)};
    return {date:plain(m.date),model:plain(m.model),filterLabel:plain(m.filterLabel),scopeNote:plain(m.scopeNote),
      view,citations,web,extra:generatedImage(m.extra),methodRows:visible(list(m.methodRows)),
      additional:list(m.additional).map(source),corpus:list(m.corpus).map(source),
      hasAttachments:Boolean(m.fileContext?.length || fileIDs.size)};
  }
  function completed(m,role) {
    return m?.role===role && string(m.content).trim() && !m.pending && !m.error &&
      (m.status===undefined || m.status==='completed');
  }
  // Rendering a dropdown must not copy every paper and figure in the conversation.
  function completedPairs(messages) {
    const turns=[];
    for (let i=1;i<messages.length;i++) {
      const q=messages[i-1],a=messages[i];
      if (!completed(q,'user') || !completed(a,'assistant')) continue;
      turns.push({question:q,answer:a});
    }
    return turns;
  }
  function collect(messages) {
    return completedPairs(messages).map(({question:q,answer:a})=>{
      const archived=Boolean(q.archived || a.archived);
      const copy=m=>({role:m.role,content:plain(m.content),archived,localOnly:Boolean(m.localOnly)});
      const question=copy(q),answer=copy(a);
      if (!archived) {
        const scope=q.scope || a.scope || {};
        question.scope={mode:plain(scope.mode),topic:plain(scope.topic),label:plain(scope.label),selected_label:plain(scope.selected_label)};
        Object.assign(answer,answerData(a));
      }
      // Redact names even in archived conversation text, without consulting stale citations.
      question.hasAttachments=Boolean(q.attachments?.length);
      const names=new Set(list(q.attachments));
      if (answer.hasAttachments) {
        for(const file of list(a.fileContext))names.add(file.name);
        for(const c of list(a.citations))if(c?.kind==='file')names.add(c.label);
      }
      for (const filename of names) {
        if (typeof filename!=='string' || !filename.includes('.')) continue;
        for (const message of [question,answer]) message.content=message.content.replaceAll(filename,'[첨부 문서]');
        for (const key of ['title','report_title']) {
          if (answer.view?.[key]) answer.view[key]=answer.view[key].replaceAll(filename,'[첨부 문서]');
        }
      }
      return {question,answer};
    });
  }
  function title(turns) {
    const first=turns[0];
    const text=compact(first?.answer.view?.report_title || first?.question.content).replace(/[*#\x60[\]<>|/\\:?"!]/g,'').trim();
    return Array.from(text).slice(0,60).join('') || 'KG 대화';
  }
  function metadata(q,a) {
    if (a.archived) return '갱신 전 대화';
    const s=q.scope;
    const view=s.label || ({overview:'전체 관계',geography:'국가·기관'})[s.mode];
    return [a.date,a.model,view,s.topic && !view?.includes(s.topic)?'#'+s.topic:'',
      s.selected_label && '선택 노드 · '+s.selected_label,a.filterLabel,a.scopeNote].filter(Boolean).join(' · ');
  }
  // Neither authored text nor metadata may introduce Obsidian embeds, HTML,
  // reference definitions or executable Markdown. Only links built here are live.
  function md(value) {
    return string(value).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
      .replace(/[\\\x60*_[\]{}()!#|~$^%=]/g,'\\$&').replace(/(^|\n)(\s*)([-+]|\d+\.) /g,'$1$2\\$3 ')
      .replace(/\\\[([GW]\d+)\\\]/g,'[$1]').replace(/:/g,'&#58;');
  }
  const link=(label,url)=>'['+md(compact(label))+'](<'+url+'>)';
  function answerMarkdown(text) {
    // Keep emphasis and list structure without reinstating arbitrary links or raw HTML.
    return text.split('\n').map(line=>{
      const [,prefix,body]=line.match(/^(#{1,6} |[-*+] |\d{1,3}\. )?(.*)$/s);
      const lead=prefix?.startsWith('#') ? '#### ' : prefix || '';
      return lead+body.split(/(\*\*[^*]+\*\*)/g).map((piece,i)=>
        i%2 ? '**'+md(piece.slice(2,-2))+'**' : md(piece)).join('');
    }).join('\n');
  }
  function reference(c,obsidian) {
    const name=compact(c.bibliography?.title || c.label) || '근거 자료';
    const paper=review(c.reviewURL);
    const label=!paper?md(name):obsidian?'[[papers/'+paper.slug+'/review|'+md(name.replace(/[[\]|\\]/g,' '))+']]':link(name,paper.url);
    const bibliography=c.bibliography?.text;
    const url=publicLink(c.bibliography?.url);
    return '- ['+c.id+'] '+[label,bibliography && md(compact(bibliography)),url && link('공개 출처',url)].filter(Boolean).join(' · ');
  }
  function markdown(turns,{obsidian=false}={}) {
    const output=['# '+md(title(turns))];
    if (obsidian) output.push('## 내 메모','- ');
    for (const [index,{question:q,answer:a}] of turns.entries()) {
      output.push('## '+(index+1)+'. 질문',md(q.content),'### 답변');
      const info=metadata(q,a);
      if (info) output.push(md(info));
      if (a.view?.verification_notice) output.push(md(a.view.verification_notice));
      output.push(answerMarkdown(a.content));
      if (a.archived) continue;
      const {columns,rows}=a.view;
      if (columns.length && rows.length) {
        const line=cells=>'| '+cells.map(v=>md(compact(String(v??'')))).join(' | ')+' |';
        const citations=rows.some(row=>row.refs?.length);
        const headers=citations?[...columns,'근거']:columns;
        output.push([line(headers),line(headers.map(()=>'---')),...rows.map(row=>{
          const refs=list(row.refs).filter(id=>ref.test(id)).map(id=>'['+id+']').join(' ');
          return line(citations?[...row.cells,refs]:row.cells);
        })].join('\n'));
      }
      if (a.citations.length) output.push('### 인용 근거',a.citations.map(c=>reference(c,obsidian)).join('\n'));
      if (a.web?.items.length) output.push('### 웹 자료',a.web.items.map(w=>
        '- ['+md(w.id)+'] '+link(w.label||w.url,w.url)+(w.summary?' · '+md(compact(w.summary)):'')).join('\n'));
    }
    return output.join('\n\n')+'\n';
  }
  function spoken(value) {
    return compact(value.replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi,' ')
      .replace(/!?\[([^\]\n]*)\]\([^)\n]*\)/g,'$1')
      .replace(/https?:\/\/\S+|\[(?:[GW]\d+(?::S\d+)?|비공개(?: 경로)?|첨부 문서|링크 제외)\]|<[^>]*>/gi,' ')
      .replace(/[*#\x60_>|~]+/g,' '));
  }
  function transcript(turns) {
    const lines=[];
    for (const [index,{question,answer}] of turns.entries()) {
      const heading=spoken(answer.view?.report_title || answer.view?.title || '');
      lines.push('질문 '+(index+1)+'. '+spoken(question.content));
      if (heading && heading!=='KG 답변') lines.push(heading+'.');
      lines.push('답변. '+spoken(answer.content));
    }
    return lines.join('\n\n');
  }
  async function html(turns) {
    const {exportDocument,exportReport}=window.KGAnswers;
    const heading=title(turns);
    const doc=await exportDocument(heading);
    function el(tag,cls,text) {
      const node=doc.createElement(tag);
      node.className=cls;
      node.textContent=text;
      return node;
    }
    doc.head.append(el('style','',[
      'body{margin:0;background:#f3f7f6}.answer-report{background:#fff}',
      '.thread-title{padding-bottom:0}.thread-title h1{margin-bottom:0}',
      '.question{padding:16px 20px;background:#edf6f3;color:#16493e;border-radius:10px;white-space:pre-wrap;margin:6px 0 22px}',
      '.thread-turn h2.thread-answer{font-size:22px;border:0;padding:0;margin:0 0 10px}',
      '.thread-turn+.thread-turn{border-top:8px solid #f3f7f6}',
      '@media print{.thread-turn+.thread-turn{break-before:page}.question{break-after:avoid}}'
    ].join('\n')));
    const header=el('header','answer-report thread-title','');
    header.append(el('small','eyebrow','PAPER CURATION  /  KG 대화  ·  '+turns.length+'개 문답'),el('h1','',heading));
    doc.body.append(header);
    for (const [index,{question:q,answer:a}] of turns.entries()) {
      const article=el('article','answer-report thread-turn','');
      article.append(el('small','eyebrow','질문 '+(index+1)),el('p','question',q.content),
        el('h2','thread-answer',a.view?.report_title || a.view?.title || '답변'),el('p','answer-meta',metadata(q,a)));
      if (a.archived) {
        article.append(el('div','answer-narrative',a.content));
      } else {
        const result=await exportReport(a);
        const report=result.article;
        for (const node of report.querySelectorAll(':scope > .eyebrow, :scope > h1, :scope > .answer-meta')) node.remove();
        // Both bibliography and landscape chapter IDs restart in each answer.
        const prefix='turn-'+(index+1)+'-';
        for (const node of report.querySelectorAll('[id]')) node.id=prefix+node.id;
        for (const node of report.querySelectorAll('a[href^="#"]')) node.setAttribute('href','#'+prefix+node.getAttribute('href').slice(1));
        article.append(...report.childNodes);
        if (result.included<result.requested) article.append(el('p','answer-hint','불러오지 못한 리뷰 그림 '+(result.requested-result.included)+'개'));
      }
      doc.body.append(article);
    }
    return '<!doctype html>\n'+doc.documentElement.outerHTML;
  }
  window.KGConversationExport={completedPairs,collect,markdown,html,transcript,title};
})();
