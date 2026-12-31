/* Charts are passive, deterministic SVG. Only an online figure method calls an image service. */
(() => {
  'use strict';
  const ns='http://www.w3.org/2000/svg';
  const figureSetting=document.getElementById('chatFigure');
  const figureKey='paperKG.figureMode';
  const modeFor=value=>value==='banana'||value==='claude'?value:'offline';
  const figureMode=()=>modeFor(figureSetting?.value);
  const figureTool={banana:'Paper Banana',claude:'Claude SVG'};

  // The chosen online method draws each new answer once, without another click. Answers that quote
  // attached files, and answers already on screen when the method changes, are sent from their own button.
  // The offline SVG diagrams are drawn only under 오프라인 · SVG; an online method shows its own figure.
  const drawsSVG=()=>figureMode()==='offline';
  const fileNotice='첨부 파일을 근거로 한 답변은 자동으로 보내지 않습니다. 온라인 그림에서 전송하거나 '+
    '그림 방식을 오프라인 · SVG로 바꾸면 기본 도식이 보입니다.';
  function syncFigureTools(details) {
    const mode=figureMode();
    const offline=mode==='offline';
    const tool=figureTool[mode];
    const request=details.querySelector('.answer-request');
    details.hidden=offline && !details.querySelector('a');
    details.querySelector('summary').textContent=offline?'추가한 그림 관리':'온라인 그림 · '+tool;
    request.hidden=offline;
    request.querySelector('p').textContent=!navigator.onLine
      ? '인터넷 연결이 없어 그림을 만들 수 없습니다. 기본 SVG 도식은 그림 방식을 오프라인 · SVG로 바꾸면 보입니다.'
      : '이 답변의 표와 관계 요약을 '+tool+'로 보냅니다. 비용이 발생할 수 있습니다.'
        +(mode==='banana'?' 두 번 실패하면 GPT Image를 한 번 사용합니다.':'');
    request.querySelector('button').disabled=offline || !navigator.onLine || details.dataset.busy==='true';
  }
  function refreshFigureTools() {
    // The method decides which figures an answer shows, so every answer on screen is drawn again.
    for (const wrap of document.querySelectorAll('section.answer-tools')) wrap.paintAnswer?.();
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
  // Use the same font metrics on screen and in both exports. Keep each Korean
  // eojeol (including its particle), number with unit and model name intact.
  const measure=document.createElement('canvas').getContext('2d');
  function wrapLabel(text,preferred,size,weight=600) {
    measure.font=weight+' '+size+'px "Apple SD Gothic Neo","Noto Sans KR",sans-serif';
    const words=text.trim().split(/[ \t\r\n]+/);
    const widths=words.map(word=>measure.measureText(word).width);
    const space=measure.measureText(' ').width;
    const limit=Math.min(preferred*2,Math.max(preferred,...widths));
    // Prefer fewer lines, then balance their widths so a short final word isn't stranded.
    const best=Array(words.length+1);
    best[words.length]={count:0,cost:0};
    for(let i=words.length-1;i>=0;i--) {
      let width=0;
      for(let j=i;j<words.length;j++) {
        width+=widths[j]+(j>i?space:0);
        if(j>i && width>limit)break;
        const tail=best[j+1],count=tail.count+1;
        const cost=tail.cost+(limit-width)**2;
        if(!best[i] || count<best[i].count || (count===best[i].count && cost<best[i].cost))
          best[i]={count,cost,next:j+1};
      }
    }
    const lines=[];
    for(let i=0;i<words.length;i=best[i].next) {
      const value=words.slice(i,best[i].next).join(' ');
      // For an exceptional unspaced string, fit only that line to the expanded box.
      const fit=measure.measureText(value).width>limit?{textLength:limit,lengthAdjust:'spacingAndGlyphs'}:{};
      lines.push({value,fit});
    }
    return {lines,width:Math.ceil(limit)};
  }
  function diagram(fig,paper=false) {
    const svg=document.createElementNS(ns,'svg');
    svg.setAttribute('role','img');svg.setAttribute('aria-label',fig.title);
    svg.setAttribute('font-family','Apple SD Gothic Neo, Noto Sans KR, sans-serif');
    const {width,height}=fig.kind==='timeline'?timeline(svg,fig.events,paper):
      fig.kind==='mindmap'?mindMap(svg,fig):
      fig.nodes?{width:350,height:landscape(svg,fig)}:network(svg,fig.edges,fig.kind==='directed');
    svg.setAttribute('viewBox','0 0 '+width+' '+height);svg.setAttribute('width',width);svg.setAttribute('height',height);
    return svg;
  }
  function mindMap(svg,fig) {
    const colors=['#036959','#275b96','#744998','#984519','#326632','#8e4061','#42566f'];
    // The map is drawn on a 16:9 canvas, the frame used on screen and in HWPX. Wider
    // branch boxes need fewer lines, so the rows and both columns fill the same canvas.
    const pad=8,rootWidth=120,reach=80,rows=Math.ceil(fig.nodes.length/2);
    let layout=null;
    for(let preferred=175;preferred<=320;preferred+=5) {
      const nodes=fig.nodes.map((node,i)=>({...node,color:colors[i%colors.length],
        title:wrapLabel(node.name,preferred-20,15,700),subtitle:wrapLabel(node.task,preferred-20,12)}));
      // A long unbroken name can widen its line. The box always contains every line.
      const box=Math.max(preferred,...nodes.flatMap(n=>[n.title.width,n.subtitle.width]).map(w=>w+20));
      const pitch=Math.max(...nodes.map(n=>47+n.title.lines.length*19+n.subtitle.lines.length*15))+16;
      const unit=Math.ceil(Math.max(Math.max(164,pitch*rows)/9,(2*box+2*reach+rootWidth+2*pad)/16));
      const gap=(16*unit-2*box-rootWidth-2*pad)/2;
      if(!layout || unit<layout.unit || (unit===layout.unit && Math.abs(gap-reach)<Math.abs(layout.gap-reach)))
        layout={unit,box,nodes,pitch,gap};
    }
    const {box,nodes,pitch}=layout,width=16*layout.unit,height=9*layout.unit,mid=width/2,cy=height/2;
    // Rows share any spare height, close enough to read as one map.
    const slot=Math.min(pitch*1.35,Math.max(pitch,(height-2*pad)/rows));
    function write(g,lines,x,y,size,weight,fill) {
      for(const line of lines){
        label(g,x,y,line.value,{'text-anchor':'middle','font-size':size,'font-weight':weight,fill,...line.fit});
        y+=size+4;
      }
      return y;
    }
    nodes.forEach((n,i)=>{
      const side=i%2===0?-1:1,amount=Math.ceil((nodes.length-i%2)/2);
      const x=side<0?pad:width-box-pad,y=cy+slot*(Math.floor(i/2)-(amount-1)/2);
      const start=mid+side*51,end=side<0?x+box:x,bend=Math.abs(end-start)/2;
      shape(svg,'path',{d:'M'+start+' '+cy+' C'+(start+side*bend)+' '+cy+' '+(end-side*bend)+' '+y+' '+end+' '+y,
        stroke:n.color,'stroke-width':3,opacity:.8,fill:'none'});
      const g=shape(svg,'g',{class:'map-branch','data-ref':n.representative,transform:'translate('+x+' '+y+')'});
      const h=pitch-16;
      shape(g,'rect',{x:0,y:-h/2,width:box,height:h,rx:13,fill:'#fff',stroke:n.color,'stroke-width':1.5});
      const next=write(g,n.title.lines,box/2,19-h/2,15,700,n.color);
      write(g,n.subtitle.lines,box/2,next-2,12,600,'#354e55');
      label(g,14,h/2-11,n.count+'편',{'font-size':14,'font-weight':700,fill:n.color});
      const compact=n.count>12;
      if(compact){
        label(g,box-13,h/2-11,(100*n.count/fig.count).toFixed(1)+'%',{'text-anchor':'end',fill:n.color});
      }else{
        n.refs.forEach((ref,j)=>{
          const lead=ref===n.representative;
          shape(g,'circle',{class:lead?'map-paper representative':'map-paper',cx:box-15-9*(n.count-1-j),
            cy:h/2-16,r:lead?3.9:3.1,fill:lead?'#dd8a18':n.color,stroke:lead?'#884800':'none'});
        });
      }
    });
    const root=wrapLabel(fig.root,106,15,700), h=48+root.lines.length*19;
    shape(svg,'rect',{x:mid-60,y:cy-h/2,width:120,height:h,rx:18,fill:'#133c42'});
    write(svg,root.lines,mid,cy-h/2+23,15,700,'#fff');
    label(svg,mid,cy+h/2-14,fig.count+'편',{'font-size':21,'text-anchor':'middle',fill:'#b6f4e9'});
    return {width,height};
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

  // Slide labels only. Subtracting one slot per label turns minimum separation
  // into a nondecreasing sequence. Pool adjacent violations to share the shift.
  function placeTimelineLabels(side,width) {
    const blocks=[];
    let occupied=0;
    for(const stop of side) {
      stop.offset=occupied+stop.slot/2;
      occupied+=stop.slot;
      let sum=stop.x-stop.offset, count=1;
      while(blocks.length && blocks.at(-1).mean>sum/count) {
        const prev=blocks.pop();
        sum+=prev.mean*prev.count;
        count+=prev.count;
      }
      blocks.push({mean:sum/count,count});
    }
    const left=12, right=width-occupied-left;
    let i=0;
    for(const {mean,count} of blocks) {
      const start=Math.min(right,Math.max(left,mean));
      for(let j=0;j<count;j++,i++)side[i].labelX=start+side[i].offset;
    }
    // All leaders on one side share a clear band between the axis and text.
    const shift=Math.max(0,...side.map(s=>Math.abs(s.labelX-s.x)));
    const stem=32+Math.min(112,shift*.34);
    for(const stop of side)stop.stem=stem;
    return stem+Math.max(0,...side.map(s=>s.height));
  }
  function timeline(svg,events,paper) {
    if(!events.length)return {width:420,height:40};
    const columns=Math.ceil(events.length/2);
    const span=paper?Math.max(124,Math.min(196,Math.floor(756/columns))):events.length<=4?222:184;
    const stops=events.map(event=>{
      const [year,month,day]=event.date.split('-').map(Number);
      // UTC avoids daylight-saving offsets. Preserve the original date precision in the label.
      const time=day?Date.UTC(year,month-1,day):Date.UTC(year,month||12,0);
      const {lines,width}=wrapLabel(event.label,span-14,14);
      const refs=paper?[]:wrapLabel(event.refs.map(id=>'['+id+']').join(' '),span-14,11,500).lines;
      return {event,time,lines,refs,slot:width+14,height:22+lines.length*20+refs.length*16};
    }).sort((a,b)=>a.time-b.time || b.event.date.length-a.event.date.length);
    const sides=[0,1].map(parity=>stops.filter((s,i)=>i%2===parity));
    const needed=Math.max(...sides.map(side=>side.reduce((sum,s)=>sum+s.slot,0)))+24;
    const width=paper?Math.max(needed,440,columns*span+36):
      Math.max(needed,events.length<=3?420:660,(events.length-1)*(span/2+14)+span+36);
    const pad=span/2+18;
    const first=stops[0].time, duration=stops.at(-1).time-first;
    stops.forEach((s,i)=>{
      s.x=duration ? pad+(s.time-first)/duration*(width-2*pad) : width/2;
      s.above=i%2===0;
    });
    const y=16+placeTimelineLabels(sides[0],width);
    let height=y+placeTimelineLabels(sides[1],width)+22;
    shape(svg,'line',{class:'time-axis',x1:18,x2:width-18,y1:y,y2:y,stroke:'#24404a','stroke-width':2});
    const points=[...new Set(stops.map(s=>s.x))];
    for(const {event,lines,refs,stem,above,x,labelX,height:boxHeight} of stops) {
      const g=shape(svg,'g',{'data-date':event.date});
      shape(g,'title',{},event.date+' · '+event.label);
      const sign=above?-1:1, end=y+sign*stem;
      shape(g,'polyline',{points:[[x,y],[x,y+sign*9],[labelX,end-sign*8],[labelX,end]].join(' '),
        fill:'none',stroke:'#cb6048','stroke-width':1.6,'stroke-linejoin':'round'});
      const center={'text-anchor':'middle'};
      let ty=(above?end-boxHeight:end+5)+13;
      label(g,labelX,ty,event.date.replaceAll('-','.'),{...center,'font-size':13,'font-weight':700,fill:'#a33d26'});
      for(const {value,fit} of lines)label(g,labelX,ty+=20,value,{...center,...fit,'font-size':14});
      for(const {value,fit} of refs)label(g,labelX,ty+=16,value,{...center,...fit,'font-size':11,'font-weight':500,fill:'#436d69'});
    }
    // Simultaneous events share one marker. Close dates get smaller dots, never extra time.
    points.forEach((x,i)=>{
      const gap=Math.min(x-(points[i-1]??-Infinity),(points[i+1]??Infinity)-x);
      const r=Math.min(5.3,gap*.37);
      shape(svg,'circle',{cx:x,cy:y,r,fill:r<2?'#24404a':'white',stroke:'#24404a','stroke-width':Math.min(2,r*.55)});
    });
    if(paper && events.some(e=>e.date.length<10)) {
      label(svg,width/2,height+4,'월·일 미상은 해당 연도 또는 월의 마지막 날에 표시',
        {'text-anchor':'middle','font-size':11,fill:'#436d69'});
      height+=14;
    }
    svg.style.minWidth=width+'px';
    return {width,height};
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
      const {lines,width}=wrapLabel(n.name,114,11.5);
      n.lines=lines;
      n.width=width+20;
      n.height=Math.max(54,16*n.lines.length+16);
    }
    const widths=sides.map(side=>Math.max(134,...side.map(n=>n.width)));
    const width=widths[0]+82+widths[1], center=widths[0]+41;
    const heights=sides.map(side=>side.reduce((sum,n)=>sum+n.height+22,0));
    const height=Math.max(...heights)+6;
    sides.forEach((side,i)=>{
      const gap=22+(height-6-heights[i])/Math.max(1,side.length);
      let top=3+gap/2;
      for(const n of side){
        n.x=n.side?width-20-widths[1]/2:20+widths[0]/2;
        n.y=top+n.height/2;
        top+=n.height+gap;
      }
    });
    for(const {a,b,refs} of edges) {
      const from=nodes.get(a),to=nodes.get(b);
      const same=from.side===to.side;
      const sign=from.side?-1:1, dir=same?-sign:sign;
      const start=from.x+dir*from.width/2, end=to.x+(same?dir:-dir)*to.width/2;
      const d=same?'M'+start+' '+from.y+' C'+(start+dir*22)+' '+from.y+' '+(end+dir*22)+' '+to.y+' '+end+' '+to.y:
        'M'+start+' '+from.y+' C'+center+' '+from.y+' '+center+' '+to.y+' '+end+' '+to.y;
      const stroke=directed?'#b95a24':'#5d9995';
      const path=shape(svg,'path',{d,stroke,fill:'none','stroke-width':1.9});
      shape(path,'title',{},a+(directed?' → ':' — ')+b+' · '+refs.join(', '));
      if(directed) {
        const x=end+(same?dir:-dir)*9;
        shape(svg,'polygon',{points:end+','+to.y+' '+x+','+(to.y-4.5)+' '+x+','+(to.y+4.5),fill:stroke});
      }
    }
    for(const {name,x,y,side,lines,height:boxHeight,width:boxWidth} of nodes.values()) {
      const group=shape(svg,'g',{});
      shape(group,'title',{},name);
      shape(group,'rect',{x:x-boxWidth/2,y:y-boxHeight/2,width:boxWidth,height:boxHeight,rx:10,fill:side?'#edf2fb':'#e7f5f1',stroke:side?'#c5d6ee':'#badfd5'});
      lines.forEach(({value,fit},j)=>label(group,x,y+4+(j-(lines.length-1)/2)*16,value,
        {...fit,'text-anchor':'middle','font-size':11.5,fill:side?'#294e83':'#0d655c'}));
    }
    return {width,height};
  }
  function table(view,full,citations) {
    const frame=tag('div','answer-table'), t=tag('table'), tr=t.createTHead().insertRow();
    t.createCaption().textContent=view.title;
    for(const name of view.columns) {
      const h=tag('th','',name); h.scope='col';tr.append(h);
    }
    const body=t.createTBody();
    for(const {cells,refs,paper,role} of view.rows) {
      const r=body.insertRow();
      cells.forEach((value,i)=>{
        const cell=tag(i?'td':'th');
        if(!i)cell.scope='row';
        if(view.methods && !i && role)cell.append(tag('div','method-role',role));
        if(view.methods && i)cell.dataset.field=view.columns[i];
        for (const line of String(value??'').split('\n')) {
          const span=tag('span');
          if(view.landscape){
            for(const token of line.split(/(\[G\d+\])/g))
              span.append(/^\[G\d+\]$/.test(token)?answerReferenceMark(token.slice(1,-1),view,citations,full):document.createTextNode(token));
          }else span.textContent=line;
          cell.append(span);
        }
        if(view.methods && !i && paper)cell.append(tag('div','method-paper',paper));
        r.append(cell);
      });
      if(!view.landscape && refs?.length){
        const marks=tag('small');
        for(const id of refs) {
          if(marks.childNodes.length)marks.append(' ');
          marks.append(citations?.some(c=>c.id===id) ? answerReferenceMark(id,view,citations,full) : '['+id+']');
        }
        r.cells[0].append(marks);
      }
      if(view.landscape && refs?.length){
        const text=cells.join('\n'),present=new Set((text.match(/\[G\d+\]/g)||[]).map(id=>id.slice(1,-1)));
        const remaining=[...new Set(refs.filter(id=>/^G\d+$/.test(id)&&!present.has(id)))];
        if(remaining.length){
          const marks=tag('small','landscape-citations');
          remaining.forEach((id,index)=>{
            if(index)marks.append(document.createTextNode(' '));
            marks.append(answerReferenceMark(id,view,citations,full));
          });
          r.cells[r.cells.length-1].append(marks);
        }
      }
    }
    frame.append(t);
    if(!full && !view.landscape){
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
  function methodComparison(m,full) {
    const rows=[];
    for(const entry of m.methodRows || []) {
      const source=m.citations.find(c=>c.id===entry?.ref && c.kind==='paper');
      if(!source)continue;
      const plain=value=>typeof value==='string'?value.trim():'';
      const method=plain(entry.method), title=plain(source.bibliography?.title)||source.label;
      const findings=[entry.approach,entry.effect,entry.limit].map(plain);
      if(!findings.some(Boolean))continue;
      rows.push({cells:[method||title,...findings.map(t=>t||'리뷰에서 미확인')],
        paper:method && method!==title ? title : '',role:plain(source.evidence_role),refs:[source.id]});
    }
    if(!rows.length)return null;
    const comparison=table({methods:true,title:'접근법별 비교',columns:['접근법 · 근거 논문','작동 원리','보고된 효과','한계'],rows},full,m.citations);
    comparison.classList.add('answer-methods');
    comparison.prepend(tag('p','answer-hint','논문별 리뷰에서 발췌했습니다. 평가 조건이 다르면 수치를 직접 비교하기 어렵습니다.'));
    return comparison;
  }
  function claimEvidence(view,citations,full) {
    if(!Array.isArray(view.claim_evidence))return null;
    const sources=new Map((citations||[]).map(c=>[c.id,c.label]));
    const items=view.claim_evidence.filter(item=>item && sources.has(item.source_id)
      && /^G\d+:S[1-9]\d*$/.test(item.sentence_id)
      && item.sentence_id.startsWith(item.source_id+':')
      && typeof item.claim==='string' && typeof item.quote==='string');
    if(!items.length)return null;
    const block=tag('details','answer-links claim-evidence');
    block.append(tag('summary','','주장별 근거 문장 '+items.length+'건'),
      tag('p','answer-hint','문장 번호는 인용 자료의 발췌문 순서입니다. 정성적 해석은 인용 대목과 직접 대조해 주세요.'));
    for(const item of items) {
      const detail=tag('details','claim-passage');
      detail.append(tag('summary','','['+item.sentence_id+'] '+item.claim));
      const source=tag('p','answer-hint');
      source.append(answerReferenceMark(item.source_id,view,citations,full),
        document.createTextNode(' '+sources.get(item.source_id)));
      detail.append(source,tag('blockquote','',item.quote));
      for(const fact of Array.isArray(item.measurements)?item.measurements:[]) {
        const labels=[fact.metric,String(fact.value)+(fact.unit||''),fact.direction];
        if(fact.comparison?.length)labels.push('비교 대상 '+fact.comparison.join(', '));
        if(fact.condition?.length)labels.push('조건 '+fact.condition.join(', '));
        detail.append(tag('p','answer-hint',labels.filter(Boolean).join(' · ')));
      }
      block.append(detail);
    }
    return block;
  }
  function figures(m,full) {
    const section=tag('div','answer-figures');
    const methods=methodComparison(m,full);
    if(methods)section.append(methods);
    // A figure made online leads. The evidence-linked SVG diagrams follow only under 오프라인 · SVG.
    if(m.extra){
      const f=tag('figure','answer-figure online'), img=tag('img');
      img.src=m.extra.src;img.alt='AI 생성 도식 · '+m.extra.provider;
      f.append(tag('figcaption','',img.alt),img,tag('p','answer-hint','생성한 그림은 본문 및 원자료와 대조해 주세요.'));
      section.append(f);
    }
    for(const fig of drawsSVG()?m.view.figures:[]) {
      const f=tag('figure','answer-figure '+fig.kind);
      f.append(tag('figcaption','',fig.title));
      if(m.view.landscape){
        const frame=tag('div','landscape-chart-frame');
        frame.append(diagram(fig));f.append(frame);
      }else if(fig.kind==='timeline'){
        const track=tag('div','time-track');
        track.tabIndex=0;track.setAttribute('aria-label','시계열 도식 가로 스크롤');
        track.append(diagram(fig));f.append(track);
      }else f.append(diagram(fig));
      if(fig.kind==='mindmap'){
        const chart=f.querySelector('svg');
        if(!full)chart.setAttribute('role','group');
        for(const branch of chart.querySelectorAll('.map-branch')){
          const id=branch.dataset.ref, ref=m.citations.find(c=>c.id===id);
          if(!ref)continue;
          const title='대표 논문 ['+id+'] '+ref.label;
          shape(branch,'title',{},title);
          if(full)continue;
          branch.setAttribute('role','button');branch.setAttribute('tabindex','0');
          branch.setAttribute('aria-label',ref.group+' 펼치기. '+title);
          branch.onclick=()=>{
            const target=section.closest('.chat-message')?.querySelector('.landscape-section[data-ref="'+id+'"]');
            if(target)target.scrollIntoView({block:'nearest'});
          };
          branch.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();branch.onclick();}};
        }
      }
      const hint=fig.kind==='mindmap'?'각 논문은 주된 연구 질문 한 곳에만 집계했습니다. '+
        (fig.nodes.some(n=>n.count<=12)?'점 하나가 한 편이며 금색은 대표 논문입니다. ':'')+
        (full?'':'가지를 누르면 해당 흐름의 해설이 열립니다.'):
        fig.nodes?'원 안은 주제별 논문 수입니다. 두 주제를 다루는 논문이 많을수록 선이 굵습니다.':
        fig.kind==='timeline'?'점 사이 거리는 경과 일수에 비례합니다. 같은 날은 한 점에 표시합니다.'+
          (fig.events.some(e=>e.date.length<10)?' 월·일 미상은 해당 기간 끝에 표시합니다.':''):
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
    if(m.view.rows.length) {
      const original=table(m.view,full,m.citations);
      if(methods && m.direct && !full) {
        const details=tag('details','method-extracts');
        details.append(tag('summary','','검색 당시 리뷰 발췌 보기'),original);
        section.append(details);
      } else section.append(original);
    }
    const evidence=claimEvidence(m.view,m.citations,full);
    if(evidence)section.append(evidence);
    return section;
  }
  function download(blob,filename) {
    const a=tag('a');a.href=URL.createObjectURL(blob);a.download=filename;
    document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
  }
  function reportTitle(m) {
    return m.view.report_title || m.view.title || '연구 분석';
  }
  function filename(m) {
    return 'KG_'+reportTitle(m).replace(/[^\p{L}\p{N} ·~+_-]+/gu,'').trim().slice(0,50);
  }
  function corpusCSV(m) {
    const reps=new Set(m.citations.filter(c=>c.representative).map(c=>c.id));
    const rows=[['연구 흐름','세부 과제','발표연도','학회·학술지','구분','논문명','연결 주제','로컬 리뷰','인용 번호','대표 논문','상세 분석','검토 메모']];
    for(const p of m.corpus) rows.push([p.group,p.sub,p.year,p.venue,p.track,p.label,(p.secondary||[]).join(' · '),p.reviewURL,p.ref,
      reps.has(p.ref)?'대표':'',p.detail?'상세':'',p.note||'']);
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
  function mainText(m) {
    const end=m.view?.insights?.ending;
    return end && m.content.endsWith(end)?m.content.slice(0,-end.length).trimEnd():m.content;
  }
  function insightsBlock(m,brief,render) {
    const section=tag('section',brief?'answer-takeaways':'answer-conclusion');
    section.append(tag('h2','',brief?'핵심 요약':'시사점'));
    for(const item of m.view.insights.items) {
      const row=tag('div','insight-row');
      row.append(tag('strong','',item.label==='시사점'?(brief?'해석 · 시사점':'해석 · 의미와 과제'):item.label));
      const text=brief?item.summary:item.detail;
      if(render)row.append(render(text+' '+item.refs.map(id=>'['+id+']').join(' ')));
      else {
        const body=tag('p','',text);
        for(const id of item.refs){
          const a=tag('a','insight-source','['+id+']');a.href='#ref-'+id;body.append(a);
        }
        row.append(body);
      }
      section.append(row);
    }
    return section;
  }
  function narrative(m,media) {
    const text=tag('div','answer-narrative');
    const paragraphs=mainText(m).split(/\n\n+/);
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
  function safeReviewURL(raw) {
    if (typeof raw !== 'string') return null;
    try {
      const url=new URL(raw,location.origin);
      const path=decodeURIComponent(url.pathname);
      if (url.origin===location.origin && !url.username && !url.password &&
          /^\/papers\/(?![._])[^/\\\0]+\/index\.html$/.test(path) && !url.search && !url.hash) return url.href;
    } catch (_) { /* A malformed source link is displayed as text only. */ }
    return null;
  }
  function paperLink(kind,label,url) {
    const a=tag('a',kind,label);
    a.href=url;a.rel='noopener noreferrer';
    if(kind!=='paper-pdf')a.target='_blank';
    return a;
  }
  function paperActions(paper,reviewLabel='리뷰 ↗') {
    const tools=tag('span','paper-actions');
    if(!paper.reviewURL)return tools;
    tools.append(paperLink('paper-review',reviewLabel,paper.reviewURL));
    if(/^[A-Z0-9]{8}$/.test(paper.pdf_key || '')) {
      const pdf=paperLink('paper-pdf','PDF · Zotero','zotero://open-pdf/library/items/'+paper.pdf_key);
      pdf.title='Zotero에서 원문 PDF 열기';
      tools.append(pdf);
    }
    if(paper.has_text===true)tools.append(paperLink('paper-text','원문 텍스트',new URL('text.md',paper.reviewURL).href));
    if(/^https:\/\//.test(paper.bibliography?.url || ''))
      tools.append(paperLink('paper-public','공개 출처 ↗',paper.bibliography.url));
    return tools;
  }
  function paperLinks(parent,paper) {
    const title=paper.bibliography?.title || paper.label;
    if(!paper.reviewURL){parent.append(tag('strong','',title));return;}
    parent.append(paperLink('paper-title',title,paper.reviewURL),paperActions(paper));
  }
  // Render source excerpts literally, outside citation lookup, highlights and conversation text.
  function surveySupplement(m,full=false) {
    const papers=m.view?.survey_supplement;
    if(!Array.isArray(papers) || !papers.length)return null;
    const seen=new Set(m.citations.map(c=>c.id));
    const nodes=new Set(m.citations.map(c=>c.node_id).filter(Boolean));
    const list=tag('ol');
    for(const p of papers) {
      if(p?.kind!=='paper' || typeof p.label!=='string' || !p.label.trim() || !/^G\d+$/.test(p.id) ||
          seen.has(p.id) || nodes.has(p.node_id) || !['validation','not_cited'].includes(p.reason))continue;
      seen.add(p.id);
      if(p.node_id)nodes.add(p.node_id);
      const item=tag('li');
      paperLinks(item,{...(full?p:{label:p.label}),reviewURL:safeReviewURL(p.url)});
      if(full && p.bibliography?.text)item.append(tag('p','paper-details',p.bibliography.text));
      item.append(tag('p','supplement-reason',p.reason==='validation'
        ? '모델이 작성한 문단은 인용 검증을 통과하지 못해 제외했습니다.'
        : '분석 대상으로 선별했으나 본문에서 인용하지 않았습니다.'));
      if(Array.isArray(p.affiliations) && p.affiliations.length)
        item.append(tag('p','supplement-affiliations','서지 소속 · '+p.affiliations.join(', ')));
      const sections=Array.isArray(p.sections)?p.sections.filter(s=>typeof s?.text==='string' && s.text.trim()):[];
      if(sections.length) {
        const excerpts=tag('details');
        excerpts.open=full;
        excerpts.append(tag('summary','','Paper Curation 리뷰 발췌 '+sections.length+'건'));
        for(const section of sections) {
          const line=Number.isSafeInteger(section.line) && section.line>0 ? ' · 리뷰 '+section.line+'행' : '';
          excerpts.append(tag('strong','supplement-label',(section.label || '리뷰')+line),tag('blockquote','',section.text));
        }
        item.append(excerpts);
      } else item.append(tag('p','supplement-empty','리뷰 발췌가 없어 서지정보만 표시합니다.'));
      list.append(item);
    }
    if(!list.childElementCount)return null;
    const block=tag('section','survey-supplement');
    const cited=m.citations.filter(c=>c.kind==='paper').length;
    block.append(tag('h2','','보충 참고문헌과 리뷰 발췌'),
      tag('p','supplement-counts','본문 인용 '+cited+'편 · 보충 자료 '+list.childElementCount+'편'),list);
    return block;
  }
  function referenceMark(id) {
    const link=tag('a','landscape-ref','['+id+']');
    link.href='#ref-'+id;
    return link;
  }
  function focusEvidence(message,id) {
    // Citation IDs restart in every reply. Keep the lookup inside this answer.
    const evidence=message?.querySelector('.chat-evidence');
    if(!evidence)return;
    evidence.open=true;
    const item=[...evidence.querySelectorAll('li[data-ref]')].find(entry=>entry.dataset.ref===id)
      || evidence.querySelector('summary');
    if(!item)return;
    item.focus({preventScroll:true});
    item.scrollIntoView({block:'start',inline:'nearest'});
  }
  function answerReferenceMark(id,view,citations,full) {
    if(full)return referenceMark(id);
    const source=citations?.find(item=>item.id===id),citation=tag('button','chat-citation','['+id+']');
    citation.type='button';citation.title=source?.label||id;
    citation.setAttribute('aria-label','['+id+'] '+(source?.label||'근거 보기'));
    citation.onclick=()=>focusEvidence(citation.closest('.chat-message'),id);
    return citation;
  }
  function appendReferenceMarks(parent,ids) {
    const refs=[...new Set((Array.isArray(ids)?ids:[]).filter(id=>typeof id==='string' && id))];
    if(!refs.length)return;
    const marks=tag('p','landscape-citations','근거 논문 ');
    refs.forEach((id,index)=>{
      if(index)marks.append(document.createTextNode(' '));
      marks.append(referenceMark(id));
    });
    parent.append(marks);
  }
  function appendReportInline(parent,value) {
    for(const token of String(value??'').split(/(\*\*[^*\n]+\*\*|\[G\d+\])/g)) {
      if(token.startsWith('**') && token.endsWith('**'))parent.append(tag('strong','',token.slice(2,-2)));
      else if(/^\[G\d+\]$/.test(token))parent.append(referenceMark(token.slice(1,-1)));
      else parent.append(document.createTextNode(token.replaceAll('**','')));
    }
  }
  function appendReportRefsInline(parent,ids,usedText='') {
    const refs=[...new Set((Array.isArray(ids)?ids:[]).filter(id=>/^G\d+$/.test(id) && !usedText.includes('['+id+']')))];
    for(const id of refs)parent.append(document.createTextNode(' '),referenceMark(id));
  }
  function representativePoints(example) {
    return [['contribution','기여점'],['originality','독창성']]
      .filter(([key])=>typeof example?.[key]==='string'&&example[key].trim())
      .map(([key,label])=>[label,example[key].trim()]);
  }
  function appendReportText(parent,value) {
    const paragraphs=String(value??'').trim().split(/\n\s*\n+/).filter(Boolean);
    for(const paragraph of paragraphs) {
      const p=tag('p');appendReportInline(p,paragraph);parent.append(p);
    }
  }
  function appendPaperFigures(parent,id,media,items,letterbox=false) {
    const matching=items.filter(item=>item.c.id===id);
    if(!matching.length)return false;
    const gallery=tag('div','review-gallery');
    for(const {c,f,url} of matching) {
      const src=media ? media.get(url) : url;
      if(!src)continue;
      const figure=tag('figure','review-figure'),img=tag('img'),caption=tag('figcaption');
      img.src=src;img.alt=f.caption;img.decoding='async';
      if(!media)img.onerror=()=>figure.remove();
      caption.append(referenceMark(c.id),document.createTextNode(' '+f.caption));
      if(c.reviewURL) {
        const paper=tag('a','review-paper',c.label+' ↗');
        paper.href=c.reviewURL;paper.target='_blank';paper.rel='noopener noreferrer';
        caption.append(paper);
      }
      if(letterbox){
        const frame=tag('div','landscape-image-frame');frame.append(img);figure.append(frame,caption);
      }else figure.append(img,caption);
      gallery.append(figure);
    }
    if(!gallery.childElementCount)return false;
    parent.append(gallery);
    return true;
  }
  function landscapeReport(article,m,media) {
    const landscape=m.view.landscape;
    const sections=Array.isArray(landscape.sections)?landscape.sections:[];
    const figureItems=localFigures(m),figuresShown=new Set();
    const range=tag('section','landscape-report-range');
    range.append(tag('h2','','I. 연구 흐름'));
    range.append(tag('h3','','1. 범위와 분포'));
    const scope=tag('p','landscape-scope');
    scope.append(document.createTextNode(String(landscape.scope||'')));
    scope.append(document.createTextNode(' '),referenceMark('G1'));
    range.append(scope,figures(m,true));
    range.append(tag('h3','','2. 주요 방법 계열'));
    const methods=tag('ul','landscape-method-families');
    for(const section of sections){
      const family=tag('li','landscape-method-family');
      const name=section.title||'연구 흐름';
      family.append(tag('strong','',`(${name}${section.count===undefined?'':`: ${section.count}편`})`));
      const branches=tag('ul','landscape-branches');
      for(const branch of section.branches||[]){
        const item=tag('li');
        if(branch.text)appendReportText(item,branch.text);
        appendReferenceMarks(item,branch.refs);
        if(branch.note){
          const notes=tag('ul','landscape-branch-notes'),note=tag('li');
          appendReportText(note,'※ '+branch.note);
          notes.append(note);item.append(notes);
        }
        if(item.textContent.trim())branches.append(item);
      }
      if(branches.childElementCount)family.append(branches);
      methods.append(family);
    }
    if(methods.childElementCount)range.append(methods);
    article.append(range);

    const flows=tag('section','landscape-report-flows');
    flows.append(tag('h2','','II. 방법론별 상세'));
    if(sections.length) {
      const toc=tag('nav','landscape-flow-toc');
      toc.setAttribute('aria-label','방법론별 상세 목차');
      const list=tag('ol');
      sections.forEach((section,index)=>{
        const id='landscape-flow-'+(index+1),item=tag('li'),link=tag('a','',section.title||'연구 흐름');
        link.href='#'+id;
        item.append(link);
        list.append(item);
      });
      toc.append(list);
      flows.append(toc);
    }
    const outlineSteps=[['overview','개관'],['motivation','동기'],['approach','접근'],['result','결과'],['limit','한계']];
    sections.forEach((section,index)=>{
      const flow=tag('section','landscape-flow'),heading=tag('h3');
      heading.id='landscape-flow-'+(index+1);
      heading.append(document.createTextNode((index+1)+'. '+(section.title||'연구 흐름')));
      flow.append(heading);
      const outline=section.outline||{};
      const hasOutline=outlineSteps.some(([key])=>Array.isArray(outline[key])&&outline[key].length);
      if(hasOutline){
        const list=tag('ol','landscape-outline');
        for(const [key,label] of outlineSteps){
          const claims=Array.isArray(outline[key])?outline[key]:[];
          if(!claims.length)continue;
          const step=tag('li','landscape-outline-step');
          step.append(tag('strong','',`(${label}) `));
          for(const [claimIndex,claim] of claims.entries()){
            if(claimIndex)step.append(document.createTextNode(' '));
            if(claim?.text)appendReportInline(step,claim.text);
            appendReportRefsInline(step,claim?.refs,claim?.text||'');
          }
          list.append(step);
        }
        flow.append(list);
      }else{
        const legacy=[['overview','기존 개관',section.overview,section.overview_refs],
          ['comparison','기존 비교',section.comparison,section.refs]]
          .filter(([, ,text])=>typeof text==='string'&&text.trim());
        if(!legacy.length && typeof section.body==='string'&&section.body.trim())legacy.push(['body','기존 상세',section.body,section.refs]);
        if(!legacy.length && typeof section.description==='string'&&section.description.trim())
          legacy.push(['description','기존 설명',section.description,section.refs]);
        if(legacy.length){
          const list=tag('ul','landscape-outline landscape-outline-legacy');
          for(const [,label,text,refs] of legacy){
            const item=tag('li','landscape-outline-step');
            item.append(tag('strong','',`(${label}) `));appendReportInline(item,text);
            appendReportRefsInline(item,refs,text);list.append(item);
          }
          flow.append(list);
        }
      }
      const example=section.example||{},ref=example.ref||section.representative;
      if(example.title||example.text||ref){
        const representative=tag('article','landscape-representative');
        representative.append(tag('p','landscape-report-label','대표 논문'));
        // The Elsevier reference names the paper; without one the title stands in.
        const citation=m.citations.find(item=>item.id===ref),reference=citation?.bibliography?.text;
        const title=tag(reference?'p':'h4',reference?'landscape-reference':'');
        if(ref)title.append(referenceMark(ref),document.createTextNode(' '));
        title.append(reference?document.createTextNode(reference):tag('strong','',example.title||citation?.label||'대표 논문'));
        representative.append(title);
        const points=representativePoints(example);
        if(points.length){
          const list=tag('ul','landscape-representative-points');
          for(const [label,text] of points){
            const item=tag('li');item.append(tag('strong','',`(${label}) `));appendReportInline(item,text);list.append(item);
          }
          representative.append(list);
        }else if(example.text)appendReportText(representative,example.text);
        if(ref && !figuresShown.has(ref) && appendPaperFigures(representative,ref,media,figureItems,true))
          figuresShown.add(ref);
        flow.append(representative);
      }
      flows.append(flow);
    });
    article.append(flows);
    if(m.web)article.append(webSection(m.web));

    return {figureItems,figuresShown};
  }
  // Keep the server's disclosure separate from the authored text and citations.
  function verificationNotice(view) {
    return typeof view?.verification_notice==='string' ? view.verification_notice.trim() : '';
  }
  function report(m,media) {
    const article=tag('article','answer-report');
    article.append(tag('small','eyebrow','PAPER CURATION   /   KG 연구 노트'),tag('h1','',reportTitle(m)));
    article.append(tag('p','answer-meta',[m.date,m.model,m.filterLabel].filter(Boolean).join('  ·  ')));
    const notice=verificationNotice(m.view);
    if(notice)article.append(tag('aside','answer-verification-notice',notice));
    const flowMedia=m.view.landscape?.scope ? landscapeReport(article,m,media) : null;
    if(!flowMedia) {
      if(m.view.insights?.items.length)article.append(insightsBlock(m,true));
      article.append(figures(m,true),narrative(m,media));
      if(m.web)article.append(webSection(m.web));
      if(m.view.insights?.items.length)article.append(insightsBlock(m,false));
    }
    const bibliography=tag('section',flowMedia?'landscape-bibliography':'');
    if(m.citations.length)bibliography.append(tag('h2','',flowMedia?'참고문헌':'참고문헌과 분석 근거'));
    if(m.citations.some(c=>c.reviewURL))bibliography.append(tag('p','answer-hint',
      '논문 제목을 누르면 Paper Curation 리뷰가 열립니다. 리뷰와 원문 텍스트는 로컬 서버에서, PDF는 Zotero에서 열립니다.'));
    for(const c of m.citations) {
      const ref=tag('section','answer-ref');ref.id='ref-'+c.id;
      ref.append(tag('b','','['+c.id+'] '));
      if(c.group)ref.append(tag('strong','',c.group+(c.representative?' · 대표 논문':'')+' / '));
      paperLinks(ref,c);
      if(c.bibliography?.text)ref.append(tag('p','paper-details',c.bibliography.text));
      if(c.affiliations?.length) ref.append(tag('p','','서지 소속 · '+c.affiliations.join(', ')));
      if(c.excerpt){
        const d=tag('details');
        d.append(tag('summary','',c.reviewURL?'인용한 리뷰 대목':'집계 근거'),tag('blockquote','',c.excerpt));
        ref.append(d);
      }
      if(flowMedia && !flowMedia.figuresShown.has(c.id))appendPaperFigures(ref,c.id,media,flowMedia.figureItems,true);
      bibliography.append(ref);
    }
    article.append(bibliography);
    const supplement=surveySupplement(m,true);
    if(supplement)article.append(supplement);
    const papers=m.corpus?.length?m.corpus:m.additional;
    if (papers?.length && !flowMedia) {
      const listTitle=(m.corpus?.length?'분석 대상 전체 ':supplement?'검색 결과에만 포함된 논문 ':'함께 검토한 논문 ')+papers.length+'편';
      const appendix=flowMedia?tag('details','landscape-list'):article;
      appendix.append(tag(flowMedia?'summary':'h2','',listTitle));
      const list=tag('ol','landscape-list');
      for (const p of papers) {
        const info=[p.group,p.sub,p.year,p.track].filter(Boolean).join(' · ');
        const li=tag('li','',info?info+' — ':'');
        paperLinks(li,p);list.append(li);
      }
      appendix.append(list);
      if(flowMedia)bibliography.append(appendix);
    }
    return article;
  }
  // Shared with the conversation export. Building a report never invokes a
  // figure provider or downloads a file until the caller explicitly saves it.
  async function exportDocument(title) {
    const doc=document.implementation.createHTMLDocument(title);
    doc.documentElement.lang='ko';
    const meta=doc.createElement('meta');meta.setAttribute('charset','utf-8');doc.head.prepend(meta);
    const policy=doc.createElement('meta');policy.httpEquiv='Content-Security-Policy';
    policy.content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'";
    const mobile=doc.createElement('meta');mobile.name='viewport';mobile.content='width=device-width, initial-scale=1';
    const style=document.querySelector('#answerStyles');
    let css;
    try {
      css=style ? Array.from(style.sheet.cssRules).map(r=>r.cssText).join('\n') : '';
    } catch {
      // Read only our local stylesheet when the browser denies access to cssRules.
      const response=await fetch(style.href,{mode:'same-origin',redirect:'error',signal:AbortSignal.timeout(8000)});
      if(!response.ok || !response.headers.get('Content-Type')?.startsWith('text/css'))
        throw new Error('답변 서식을 읽지 못했습니다. 화면을 새로고침한 뒤 다시 저장해 주세요.');
      css=await response.text();
    }
    doc.head.append(policy,mobile,tag('style','',css));
    return doc;
  }
  async function exportReport(m) {
    const items=localFigures(m);
    const media=await inlineFigures(items);
    return {article:report(m,media),requested:items.length,included:media.size};
  }
  async function html(m) {
    const doc=await exportDocument(reportTitle(m));
    const {article,requested,included}=await exportReport(m);
    doc.body.append(article);
    download(new Blob(['<!doctype html>\n',doc.documentElement.outerHTML],{type:'text/html;charset=utf-8'}),filename(m)+'.html');
    return requested ? 'HTML 저장 · 리뷰 그림 '+included+'개 포함'+
      (requested>included?' · 불러오지 못한 그림 '+(requested-included)+'개':'') : 'HTML 저장 완료';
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
    // The figures on screen, in the same order: one made online, then the SVG diagrams under 오프라인 · SVG.
    const images=m.extra?[{kind:'online',provider:m.extra.provider,png:await raster(m.extra.src)}]:[];
    for(const [index,fig] of (drawsSVG()?m.view.figures:[]).entries()) {
      const chart=diagram(fig,true);
      for(const el of chart.querySelectorAll('text')) {
        // Only the document builder knows final reference numbers. Cite in the editable caption.
        el.textContent=el.textContent.replace(/\s*\[G\d+\]/g,'');
      }
      const xml=new XMLSerializer().serializeToString(chart);
      const png=await raster('data:image/svg+xml;charset=utf-8,'+encodeURIComponent(xml));
      images.push({kind:'local',index,png});
    }
    const response=await post('hwpx',{answer_id:m.answerId,images});
    download(await response.blob(),filename(m)+'.hwpx');
    return '한글 초안 저장 · 확인이 필요한 항목 '+(response.headers.get('X-Review-Count')||0)+'건';
  }

  function mount(m,scopeText) {
    const wrap=tag('section','answer-tools');
    async function run(label,fn) {
      if(m.busy)return;
      m.busy=true;m.notice=label;m.repaint();
      try {m.notice=await fn();} catch(e) {m.notice=e.message||'요청을 처리하지 못했습니다.';}
      finally {m.busy=false;m.repaint();}
    }
    const illustrate=engine=>run(figureTool[engine]+' 그림을 만들고 있습니다. '+
      (engine==='banana'?'1분 안팎이':'수십 초가')+' 걸립니다.',async()=>{
      const response=await post('figure',{answer_id:m.answerId,engine,allow_online:true});
      const img=await response.json();
      if(!['image/png','image/svg+xml'].includes(img.mime))throw new Error('지원하지 않는 그림입니다.');
      m.extra={src:'data:'+img.mime+';base64,'+img.content,provider:img.provider};
      return img.provider==='GPT Image'?'Paper Banana 실패 후 GPT Image로 생성했습니다.':img.provider+' 그림을 추가했습니다. 저장 파일에도 포함됩니다.';
    });
    function paint() {
      // Once the SVG diagrams are drawn, the note on how to see them is done.
      if(m.notice===fileNotice && drawsSVG())m.notice='';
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
      if(m.answerId){
        const h=button('한글 HWPX ↓',()=>run('센터 서식으로 한글 초안 작성 중…',()=>hwpx(m)),'answer-hwpx');
        h.disabled=!!m.busy;bar.append(h);
      }
      wrap.append(bar);
      if(m.answerId) {
        const details=tag('details','answer-online'), request=tag('div','answer-request');
        details.dataset.busy=String(!!m.busy);
        const generate=button(m.extra?'다시 생성':'전송하고 생성',()=>{
          const engine=figureMode();
          if(engine==='offline' || !navigator.onLine || !details.open)return;
          illustrate(engine);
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
    m.repaint=wrap.paintAnswer=paint;paint();
    // Decided once, when the answer first appears: switching methods later never sends answers in bulk.
    if(m.answerId && m.figureAuto===undefined) {
      const engine=figureMode();
      m.figureAuto=engine!=='offline' && navigator.onLine && !m.extra && !m.fileContext?.length &&
        !(m.citations||[]).some(c=>c.kind==='file');
      if(m.figureAuto)illustrate(engine);
      else if(engine!=='offline' && navigator.onLine && !m.extra){
        m.notice=fileNotice;
        paint();
      }
    }
    return wrap;
  }
  window.KGAnswers={mount,webSection,insightsBlock,mainText,representativePoints,focusEvidence,paperActions,
    safeReviewURL,verificationNotice,surveySupplement,exportDocument,exportReport};
})();
