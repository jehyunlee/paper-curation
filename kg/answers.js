/* Charts are passive, deterministic SVG. Only the opt-in illustration button calls an image service. */
(() => {
  'use strict';
  const ns='http://www.w3.org/2000/svg';
  const figureSetting=document.getElementById('chatFigure');
  const figureKey='paperKG.figureMode';
  const modeFor=value=>value==='banana'||value==='claude'?value:'offline';
  const figureMode=()=>modeFor(figureSetting?.value);

  // Save the choice of tool only. Consent always belongs to one click on one answer.
  function syncFigureTools(details) {
    const mode=figureMode();
    const offline=mode==='offline';
    const tool=mode==='banana'?'Paper Banana':'Claude SVG';
    const request=details.querySelector('.answer-request');
    details.hidden=offline && !details.querySelector('a');
    details.querySelector('summary').textContent=offline?'추가한 그림 관리':'온라인 그림 추가 · '+tool;
    request.hidden=offline;
    request.querySelector('p').textContent=!navigator.onLine
      ? '인터넷 연결이 없습니다. 기본 SVG 도식을 사용합니다.'
      : '이 답변의 표와 관계 요약을 '+tool+'로 보냅니다. 비용이 발생할 수 있습니다.'
        +(mode==='banana'?' 두 번 실패하면 GPT Image를 한 번 사용합니다.':'');
    request.querySelector('button').disabled=offline || !navigator.onLine || details.dataset.busy==='true';
  }
  function refreshFigureTools() {
    for (const details of document.querySelectorAll('details.answer-online')) {
      details.open=false;
      syncFigureTools(details);
    }
  }
  if (figureSetting) {
    try { figureSetting.value=modeFor(localStorage.getItem(figureKey)); }
    catch { figureSetting.value='offline'; }
    figureSetting.onchange=()=>{
      try { localStorage.setItem(figureKey,figureMode()); } catch { /* Keep the current page usable. */ }
      refreshFigureTools();
    };
    window.addEventListener('storage',e=>{
      if(e.key!==figureKey && e.key!==null)return;
      figureSetting.value=modeFor(e.newValue);
      refreshFigureTools();
    });
    window.addEventListener('online', refreshFigureTools);
    window.addEventListener('offline', refreshFigureTools);
  }
  function tag(name,cls,text) {
    const el=document.createElement(name);
    if(cls) el.className=cls;
    if(text!==undefined) el.textContent=text;
    return el;
  }
  function button(text,action,cls='') {
    const b=tag('button',cls,text); b.type='button'; b.onclick=action; return b;
  }
  function shape(parent,name,attrs,text) {
    const node=document.createElementNS(ns,name);
    for(const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
    if(text!==undefined) node.textContent=text;
    parent.append(node); return node;
  }
  function label(parent,x,y,text,options={}) {
    return shape(parent,'text',{x,y,'font-size':12,'font-weight':600,fill:'#18353c',...options},text);
  }
  function wrap(text,width) {
    const lines=['']; let n=0;
    for (const ch of text.replace(/\s+/g,' ').trim()) {
      const size=ch.codePointAt(0)>255 || /[MW@%]/.test(ch) ? 1 : .64;
      if(n+size>width) {
        lines.push('');n=0;
      }
      if(n || ch!==' '){lines[lines.length-1]+=ch;n+=size;}
    }
    return lines;
  }
  function diagram(fig) {
    const svg=document.createElementNS(ns,'svg');
    svg.setAttribute('role','img');svg.setAttribute('aria-label',fig.title);
    svg.setAttribute('font-family','Apple SD Gothic Neo, Noto Sans KR, sans-serif');
    const height=fig.nodes ? landscape(svg,fig) :
      fig.kind==='timeline'?metro(svg,fig.events):network(svg,fig.edges,fig.kind==='directed');
    svg.setAttribute('viewBox','0 0 350 '+height);svg.setAttribute('width',350);svg.setAttribute('height',height);
    return svg;
  }
  function landscape(svg,fig) {
    const largest=Math.max(...fig.nodes.map(n=>n.count));
    const points=new Map(fig.nodes.map((node,i)=>{
      const a=i*2*Math.PI/fig.nodes.length-Math.PI/2;
      return [node.name,{...node,x:175+113*Math.cos(a),y:173+122*Math.sin(a),r:8+21*Math.sqrt(node.count/largest)}];
    }));
    for (const {a,b,count} of fig.edges) {
      const p=points.get(a),q=points.get(b);
      const line=shape(svg,'line',{x1:p.x,y1:p.y,x2:q.x,y2:q.y,stroke:'#74a79e',opacity:.8,
        'stroke-width':.8+Math.min(6,Math.sqrt(count))});
      shape(line,'title',{},a+' · '+b+' 공통 '+count+'편');
    }
    for (const {name,x,y,r,count} of points.values()) {
      const g=shape(svg,'g',{});
      shape(g,'circle',{cx:x,cy:y,r,fill:'#127566',stroke:'#edf9f6','stroke-width':2});
      label(g,x,y+3.7,count+'',{'text-anchor':'middle','font-size':10,fill:'#fff'});
      label(g,x,y+r+13,name,{'text-anchor':'middle','font-size':10,stroke:'#f7faf9','stroke-width':3,'paint-order':'stroke'});
    }
    return 350;
  }
  function metro(svg,events) {
    const stops=[]; let y=22;
    for(const event of events) {
      const lines=wrap(event.label,17);
      stops.push({...event,lines,y}); y+=28+15*lines.length;
    }
    const years=[...new Set(stops.map(s=>s.date.slice(0,4)))];
    const color=date=>['#12776c','#365f9d','#9a5731','#754986'][years.indexOf(date.slice(0,4))%4];
    for(let i=1;i<stops.length;i++){
      shape(svg,'path',{d:'M100 '+stops[i-1].y+' V'+stops[i].y,stroke:color(stops[i-1].date),'stroke-width':5,fill:'none'});
    }
    stops.forEach(({label:title,lines,y,date,refs},i)=>{
      const transfer=i===0 || i===events.length-1 || date.slice(0,4)!==events[i-1].date.slice(0,4);
      const group=shape(svg,'g',{});
      shape(group,'title',{},date+' · '+title);
      label(group,82,y+4,date.replaceAll('-','.'),{'text-anchor':'end','font-size':11,fill:'#396263'});
      shape(group,'circle',{cx:100,cy:y,r:transfer?8:5.5,fill:'white',stroke:color(date),'stroke-width':3});
      if(transfer) shape(group,'circle',{cx:100,cy:y,r:3.5,fill:'#df8435'});
      lines.forEach((line,j)=>label(group,120,y+4+15*j,line));
      label(group,120,y+5+lines.length*15,refs.map(id=>'['+id+']').join(' '),{'font-size':10,fill:'#567977'});
    });
    return y-13;
  }
  function network(svg,edges,directed) {
    // Alternate adjacent nodes between columns. Reuse the same node at a fork or join.
    const nodes=new Map();
    for(const {a,b} of edges) {
      if(!nodes.has(a)) nodes.set(a,{name:a,side:nodes.has(b)?1-nodes.get(b).side:0});
      if(!nodes.has(b)) nodes.set(b,{name:b,side:1-nodes.get(a).side});
    }
    const sides=[0,1].map(side=>[...nodes.values()].filter(n=>n.side===side));
    // Grow each node to fit its label and distribute spare space between nodes.
    for (const n of nodes.values()) {
      n.lines=wrap(n.name,10);
      n.height=Math.max(54,14*n.lines.length+12);
    }
    const heights=sides.map(side=>side.reduce((sum,n)=>sum+n.height+22,0));
    const height=Math.max(...heights)+6;
    sides.forEach((side,i)=>{
      const gap=22+(height-6-heights[i])/Math.max(1,side.length);
      let top=3+gap/2;
      for(const n of side){
        n.x=n.side?263:87;n.y=top+n.height/2;
        top+=n.height+gap;
      }
    });
    for(const {a,b,refs} of edges) {
      const from=nodes.get(a),to=nodes.get(b);
      const same=from.side===to.side;
      const sign=from.side?-1:1, dir=same?-sign:sign;
      const start=from.x+dir*67, end=to.x+(same?dir:-dir)*67;
      const d=same?'M'+start+' '+from.y+' C'+(start+dir*22)+' '+from.y+' '+(end+dir*22)+' '+to.y+' '+end+' '+to.y:
        'M'+start+' '+from.y+' C175 '+from.y+' 175 '+to.y+' '+end+' '+to.y;
      const stroke=directed?'#b95a24':'#5d9995';
      const path=shape(svg,'path',{d,stroke,fill:'none','stroke-width':1.9});
      shape(path,'title',{},a+(directed?' → ':' — ')+b+' · '+refs.join(', '));
      if(directed) {
        const x=end+(same?dir:-dir)*9;
        shape(svg,'polygon',{points:end+','+to.y+' '+x+','+(to.y-4.5)+' '+x+','+(to.y+4.5),fill:stroke});
      }
    }
    for(const {name,x,y,side,lines,height:boxHeight} of nodes.values()) {
      const group=shape(svg,'g',{});
      shape(group,'title',{},name);
      shape(group,'rect',{x:x-67,y:y-boxHeight/2,width:134,height:boxHeight,rx:10,fill:side?'#edf2fb':'#e7f5f1',stroke:side?'#c5d6ee':'#badfd5'});
      lines.forEach((line,j)=>label(group,x,y+4+(j-(lines.length-1)/2)*14,line,
        {'text-anchor':'middle','font-size':11.5,fill:side?'#294e83':'#0d655c'}));
    }
    return height;
  }
  function table(view,full) {
    const frame=tag('div','answer-table'), t=tag('table'), tr=t.createTHead().insertRow();
    t.createCaption().textContent=view.title;
    for(const name of view.columns) {
      const h=tag('th','',name); h.scope='col';tr.append(h);
    }
    const body=t.createTBody();
    for(const {cells,refs} of view.rows) {
      const r=body.insertRow();
      cells.forEach((value,i)=>{
        const cell=tag(i?'td':'th');
        if(!i)cell.scope='row';
        for (const line of value.split('\n')) cell.append(tag('span','',line));
        if(!i)cell.append(tag('small','',refs.map(id=>'['+id+']').join(' ')));
        r.append(cell);
      });
    }
    frame.append(t);
    if(!full){
      frame.classList.add('compact');
      if(view.rows.length>3 || view.rows.some(r=>r.cells.some(c=>c.includes('\n')))) {
        const more=button('표 전체 보기 · '+view.rows.length+'행',()=>{
          const closed=frame.classList.toggle('compact');
          more.textContent=closed?'표 전체 보기 · '+view.rows.length+'행':'표 접기';
          more.setAttribute('aria-expanded',String(!closed));
        },'answer-more');
        more.setAttribute('aria-expanded','false');frame.append(more);
      }
    }
    return frame;
  }
  function figures(m,full) {
    const section=tag('div','answer-figures');
    for(const fig of m.view.figures) {
      const f=tag('figure','answer-figure '+fig.kind);
      f.append(tag('figcaption','',fig.title),diagram(fig));
      const hint=fig.nodes?'원 안은 주제별 논문 수입니다. 두 주제를 다루는 논문이 많을수록 선이 굵습니다.':
        fig.kind==='timeline'?'발표일 기준 · 같은 연도 내 날짜 미상은 뒤에 표시':
        fig.kind==='directed'?'화살표는 근거에 나온 원인에서 결과로 향합니다.':'연결선은 공통점이나 병렬 관계를 표시합니다.';
      f.append(tag('p','answer-hint',hint));
      if(fig.edges?.length){
        const details=tag('details','answer-links');
        details.append(tag('summary','','연결 근거 '+fig.edges.length+'건'));
        for(const link of fig.edges) details.append(tag('p','',link.a+(fig.kind==='directed'?' → ':' — ')+link.b+
          (link.count?' · '+link.count+'편':'')+' '+link.refs.map(id=>'['+id+']').join(' ')));
        details.open=full;f.append(details);
      }
      section.append(f);
    }
    if(m.view.rows.length)section.append(table(m.view,full));
    if(m.extra){
      const f=tag('figure','answer-figure online'), img=tag('img');
      img.src=m.extra.src;img.alt='AI 생성 도식 · '+m.extra.provider;
      f.append(tag('figcaption','',img.alt),img,tag('p','answer-hint','생성한 그림은 본문 및 원자료와 대조해 주세요.'));
      section.append(f);
    }
    return section;
  }
  function download(blob,filename) {
    const a=tag('a');a.href=URL.createObjectURL(blob);a.download=filename;
    document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
  }
  function filename(m) {
    return 'KG_'+m.question.replace(/[^\p{L}\p{N} _-]+/gu,'').trim().slice(0,50);
  }
  function corpusCSV(m) {
    const rows=[['연구 흐름','세부 과제','발표연도','학회·학술지','구분','논문명','연결 주제','로컬 리뷰']];
    for(const p of m.corpus) rows.push([p.group,p.sub,p.year,p.venue,p.track,p.label,(p.secondary||[]).join(' · '),p.reviewURL]);
    const cell=value=>{
      let s=String(value??'');
      if(/^\s*[=+\-@]/.test(s)) s="'"+s;
      return '"'+s.replaceAll('"','""')+'"';
    };
    download(new Blob(['\ufeff',rows.map(r=>r.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}),
      filename(m)+'_분석논문.csv');
  }
  function webSection(web) {
    const block=tag('section','answer-web');
    block.append(tag('h3','','웹 검색 · Exa'+(web.retrieved?'  /  '+web.retrieved:'')),tag('p','',web.message));
    for(const item of web.items || []) {
      let link;
      try {link=new URL(item.url);} catch {continue;}
      if(!['https:','http:'].includes(link.protocol) || link.username || link.password) continue;
      const entry=tag('div','web-entry'), title=tag('a','','['+item.id+'] '+item.label+' ↗');
      title.href=link.href;title.rel='noopener noreferrer';title.target='_blank';
      entry.append(title,tag('small','',[link.hostname,item.date].filter(Boolean).join(' · ')));
      if(item.summary)entry.append(tag('p','',item.summary));
      const excerpt=tag('details');
      excerpt.append(tag('summary','',item.summary?'요약 근거 보기':'검색 발췌 보기'),tag('blockquote','',item.quote || item.excerpt));
      entry.append(excerpt);block.append(entry);
    }
    return block;
  }
  function localFigures(m) {
    const items=[];
    for(const c of m.citations) {
      if(c.kind!=='paper' || !c.reviewURL || !Array.isArray(c.figures))continue;
      for(const f of c.figures) {
        try {
          const url=new URL(f.url,location.origin);
          if(url.origin!==location.origin || url.search || url.hash || url.username || url.password ||
             !/^\/papers\/[^/]+\/figures\/[^/]+\.(?:png|webp|jpe?g)$/i.test(url.pathname) ||
             !url.href.startsWith(new URL('figures/',c.reviewURL).href))continue;
          items.push({c,f,url:url.href});
        } catch { /* Ignore malformed local links. */ }
      }
    }
    return items;
  }
  async function inlineFigures(items) {
    const media=new Map();
    // Keep the export standalone. No page or image from a web search is fetched here.
    async function read({url,f}) {
      try {
        const response=await fetch(url,{mode:'same-origin',redirect:'error',signal:AbortSignal.timeout(8000)});
        if(!response.ok || Number(response.headers.get('Content-Length'))>4*1024*1024)return;
        const blob=await response.blob();
        if(!/^image\/(webp|jpeg|png)$/i.test(blob.type) || blob.size!==f.size)return;
        const uri=await new Promise((resolve,reject)=>{
          const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(blob);
        });
        const img=new Image();img.src=uri;await img.decode();
        media.set(url,uri);
      } catch { /* One missing image must not prevent the answer from being saved. */ }
    }
    for(let i=0;i<items.length;i+=4)await Promise.all(items.slice(i,i+4).map(read));
    return media;
  }
  function narrative(m,media) {
    const text=tag('div','answer-narrative');
    const paragraphs=m.content.split(/\n\n+/);
    const positions=new Map();
    // Prefer the paper's own detailed paragraph over a summary citing the whole group.
    paragraphs.forEach((part,i)=>{
      const ids=part.match(/\[G\d+\]/g) || [];
      for(const id of ids) {
        const score=part.length / (ids.length*ids.length);
        const key=id.slice(1,-1);
        if(!positions.has(key) || positions.get(key).score<score)positions.set(key,{i,score});
      }
    });
    const groups=new Map();
    for(const {c,f,url} of localFigures(m)) {
      const src=media ? media.get(url) : url;
      if(!src || !positions.has(c.id)) continue;
      const i=positions.get(c.id).i;
      if(!groups.has(i))groups.set(i,tag('div','review-gallery'));
      const figure=tag('figure','review-figure'), img=tag('img'), caption=tag('figcaption');
      img.src=src;img.alt=f.caption;img.decoding='async';
      if(!media)img.onerror=()=>figure.remove();
      const ref=tag('a','','['+c.id+']');ref.href='#ref-'+c.id;
      const paper=tag('a','review-paper',c.label+' ↗');
      paper.href=c.reviewURL;paper.target='_blank';paper.rel='noopener noreferrer';
      caption.append(ref,document.createTextNode(' '+f.caption),paper);
      figure.append(img,caption);groups.get(i).append(figure);
    }
    paragraphs.forEach((part,i)=>{
      const para=tag('p');
      for(const token of part.split(/(\*\*[^*\n]+\*\*|\[G\d+\])/g)) {
        if(token.startsWith('**') && token.endsWith('**'))para.append(tag('strong','',token.slice(2,-2)));
        else if(/^\[G\d+\]$/.test(token)){
          const link=tag('a','',token);link.href='#ref-'+token.slice(1,-1);para.append(link);
        } else para.append(document.createTextNode(token));
      }
      text.append(para);
      if(groups.has(i))text.append(groups.get(i));
    });
    return text;
  }
  function paperLinks(parent,paper) {
    const title=paper.bibliography?.title || paper.label;
    if(!paper.reviewURL){parent.append(tag('strong','',title));return;}
    function link(kind,label,url) {
      const a=tag('a',kind,label);
      a.href=url;a.rel='noopener noreferrer';
      if(kind!=='paper-pdf')a.target='_blank';
      return a;
    }
    const tools=tag('span','paper-actions');
    tools.append(link('paper-review','리뷰 ↗',paper.reviewURL));
    if(/^[A-Z0-9]{8}$/.test(paper.pdf_key || '')) {
      const pdf=link('paper-pdf','PDF · Zotero','zotero://open-pdf/library/items/'+paper.pdf_key);
      pdf.title='Zotero에서 원문 PDF 열기';
      tools.append(pdf);
    }
    if(paper.has_text)tools.append(link('paper-text','원문 텍스트',new URL('text.md',paper.reviewURL).href));
    if(/^https:\/\//.test(paper.bibliography?.url || ''))
      tools.append(link('paper-public','공개 출처 ↗',paper.bibliography.url));
    parent.append(link('paper-title',title,paper.reviewURL),tools);
  }
  function report(m,media) {
    const article=tag('article','answer-report');
    article.append(tag('small','eyebrow','PAPER CURATION   /   KG 연구 노트'),tag('h1','',m.question));
    article.append(tag('p','answer-meta',[m.date,m.model,m.filterLabel].filter(Boolean).join('  ·  ')),
                   figures(m,true),narrative(m,media));
    if(m.web)article.append(webSection(m.web));
    if(m.citations.length)article.append(tag('h2','','참고문헌과 분석 근거'));
    if(m.citations.some(c=>c.reviewURL))article.append(tag('p','answer-hint',
      '논문 제목을 누르면 Paper Curation 리뷰가 열립니다. 리뷰와 원문 텍스트는 로컬 서버에서, PDF는 Zotero에서 열립니다.'));
    for(const c of m.citations) {
      const ref=tag('section','answer-ref');ref.id='ref-'+c.id;
      ref.append(tag('b','','['+c.id+'] '));
      paperLinks(ref,c);
      if(c.bibliography?.text)ref.append(tag('p','paper-details',c.bibliography.text));
      if(c.affiliations?.length) ref.append(tag('p','','서지 소속 · '+c.affiliations.join(', ')));
      if(c.excerpt){
        const d=tag('details');
        d.append(tag('summary','',c.reviewURL?'인용한 리뷰 대목':'집계 근거'),tag('blockquote','',c.excerpt));
        ref.append(d);
      }
      article.append(ref);
    }
    const papers=m.corpus?.length?m.corpus:m.additional;
    if (papers?.length) {
      article.append(tag('h2','',(m.corpus?.length?'분석 대상 전체 ':'함께 검토한 논문 ')+papers.length+'편'));
      const list=tag('ol','landscape-list');
      for (const p of papers) {
        const info=[p.group,p.sub,p.year,p.track].filter(Boolean).join(' · ');
        const li=tag('li','',info?info+' — ':'');
        paperLinks(li,p);list.append(li);
      }
      article.append(list);
    }
    return article;
  }
  async function html(m) {
    const items=localFigures(m);
    const media=await inlineFigures(items);
    const doc=document.implementation.createHTMLDocument(m.question);
    doc.documentElement.lang='ko';
    const meta=doc.createElement('meta');meta.setAttribute('charset','utf-8');doc.head.prepend(meta);
    const policy=doc.createElement('meta');policy.httpEquiv='Content-Security-Policy';
    policy.content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'";
    const mobile=doc.createElement('meta');mobile.name='viewport';mobile.content='width=device-width, initial-scale=1';
    const css=Array.from(document.querySelector('#answerStyles').sheet.cssRules).map(r=>r.cssText).join('\n');
    doc.head.append(policy,mobile,tag('style','',css));doc.body.append(report(m,media));
    download(new Blob(['<!doctype html>\n',doc.documentElement.outerHTML],{type:'text/html;charset=utf-8'}),filename(m)+'.html');
    return items.length ? 'HTML 저장 · 리뷰 그림 '+media.size+'개 포함'+
      (items.length>media.size?' · 불러오지 못한 그림 '+(items.length-media.size)+'개':'') : 'HTML 저장 완료';
  }
  function preview(m) {
    const d=tag('dialog','answer-preview'), bar=tag('div','answer-preview-bar');
    const save=button('HTML 저장',async()=>{
      save.disabled=true;save.textContent='그림을 포함하는 중';
      try {save.textContent=await html(m);} catch {save.textContent='저장 실패 · 다시 시도';}
      finally {save.disabled=false;}
    });
    bar.append(save,button('닫기 ×',()=>d.close()));
    d.setAttribute('aria-label','답변 크게 보기');d.append(bar,report(m));document.body.append(d);
    d.onclose=()=>d.remove();d.showModal();
  }
  async function raster(uri) {
    const img=new Image();img.src=uri;await img.decode();
    const canvas=tag('canvas'),factor=Math.min(3,1800/Math.max(img.naturalWidth,img.naturalHeight));
    canvas.width=img.naturalWidth*factor;canvas.height=img.naturalHeight*factor;
    const c=canvas.getContext('2d');c.fillStyle='#fff';c.fillRect(0,0,canvas.width,canvas.height);
    c.drawImage(img,0,0,canvas.width,canvas.height);
    return canvas.toDataURL('image/png').split(',')[1];
  }
  async function post(path,data) {
    const response=await fetch('/api/answers/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
    if(!response.ok) {
      const body=await response.json().catch(()=>({}));
      throw new Error(body.error||'파일을 만들지 못했습니다. 잠시 후 다시 시도해 주세요.');
    }
    return response;
  }
  async function hwpx(m) {
    const images=[];
    for(const [index,fig] of m.view.figures.entries()) {
      const chart=diagram(fig);
      for(const el of chart.querySelectorAll('text')) {
        // Only the document builder knows final reference numbers. Cite in the editable caption.
        el.textContent=el.textContent.replace(/\s*\[G\d+\]/g,'');
      }
      const xml=new XMLSerializer().serializeToString(chart);
      const png=await raster('data:image/svg+xml;charset=utf-8,'+encodeURIComponent(xml));
      images.push({kind:'local',index,png});
    }
    if(m.extra)images.push({kind:'online',provider:m.extra.provider,png:await raster(m.extra.src)});
    const response=await post('hwpx',{answer_id:m.answerId,images});
    download(await response.blob(),filename(m)+'.hwpx');
    return '한글 초안 저장 · 확인이 필요한 항목 '+(response.headers.get('X-Review-Count')||0)+'건';
  }

  function mount(m,scopeText) {
    const wrap=tag('section','answer-tools');
    function paint() {
      wrap.replaceChildren();
      const bar=tag('div','answer-bar');
      if(m.corpus?.length) bar.append(button('분석 논문 '+m.corpus.length+'편 CSV ↓',()=>corpusCSV(m),'answer-csv'));
      if(m.view.figures.length || m.view.rows.length) {
        bar.append(button('본문 ↓',()=>wrap.nextElementSibling?.scrollIntoView({block:'start'}),'answer-jump'));
      }
      const save=button('HTML ↓',()=>run('리뷰 그림을 포함해 HTML을 만들고 있습니다.',()=>html(m)),'answer-html');
      save.disabled=!!m.busy;
      const n=localFigures(m).length;
      if(n) save.title='인용한 논문의 리뷰 그림 '+n+'개 포함';
      bar.append(button('크게 보기 ↗',()=>preview(m),'answer-expand'),save);
      const status=tag('p','answer-state',m.notice||'');status.setAttribute('role','status');
      async function run(label,fn) {
        if(m.busy)return;
        m.busy=true;m.notice=label;m.repaint();
        try {m.notice=await fn();} catch(e) {m.notice=e.message||'요청을 처리하지 못했습니다.';}
        finally {m.busy=false;m.repaint();}
      }
      if(m.answerId){
        const h=button('한글 HWPX ↓',()=>run('센터 서식으로 한글 초안 작성 중…',()=>hwpx(m)),'answer-hwpx');
        h.disabled=!!m.busy;bar.append(h);
      }
      wrap.append(bar);
      if(m.answerId) {
        const details=tag('details','answer-online'), request=tag('div','answer-request');
        details.dataset.busy=String(!!m.busy);
        const generate=button('전송하고 생성',()=>{
          const engine=figureMode();
          if(engine==='offline' || !navigator.onLine || !details.open)return;
          run('온라인 그림 생성 중…',async()=>{
            const response=await post('figure',{answer_id:m.answerId,engine,allow_online:true});
            const img=await response.json();
            if(!['image/png','image/svg+xml'].includes(img.mime))throw new Error('지원하지 않는 그림입니다.');
            m.extra={src:'data:'+img.mime+';base64,'+img.content,provider:img.provider};
            return img.provider==='GPT Image'?'Paper Banana 실패 후 GPT Image로 생성했습니다.':'그림을 추가했습니다. 저장 파일에도 포함됩니다.';
          });
        });
        request.append(tag('p'),generate);
        details.append(tag('summary'),request);
        if(m.extra){
          const remove=button('그림 빼기',()=>{delete m.extra;m.notice='';paint();});
          remove.disabled=!!m.busy;
          details.append(remove);
          const save=tag('a','','그림만 저장');save.href=m.extra.src;
          save.download=filename(m)+(m.extra.provider==='Claude'?'.svg':'.png');details.append(save);
        }
        syncFigureTools(details);
        wrap.append(details);
      }
      wrap.append(status);
      if(scopeText) wrap.append(scopeText);
      wrap.append(figures(m,false));
    }
    m.repaint=paint;paint();return wrap;
  }
  window.KGAnswers={mount,webSection};
})();
