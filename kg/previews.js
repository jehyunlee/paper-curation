/* Small, deterministic neighbourhoods from the same view indexes as the explorer. */
(() => {
  'use strict';
  const tau = Math.PI * 2;
  const positions = {
    overview:[[.49,.49],[.25,.32],[.73,.65],[.71,.26],[.27,.75],[.10,.55],[.9,.46]],
    geography:[[.25,.43],[.72,.41],[.48,.66],[.5,.2],[.88,.7],[.12,.75]],
    topic:[[.5,.5],[.22,.35],[.78,.35],[.35,.78],[.65,.78],[.5,.14]],
  };
  function hubsFor(idx, mode) {
    const top = (kind, count) => idx.data.nodes.filter(n=>n.kind===kind)
      .sort((a,b)=>idx.adjacency.get(b.id).length-idx.adjacency.get(a.id).length).slice(0,count);
    if (mode==='geography') return top('country',6);
    if (mode==='topic') return [...top('topic',1),...top('category',5)];
    return [...top('topic',2),...top('institution',3),...top('author',2)];
  }

  // Sample real neighbours of each hub and retain cited nodes even outside the sample.
  function sample(idx, mode, references, population, activeGroup) {
    const hubs = hubsFor(idx,mode);
    if (!hubs.length && idx.data.nodes.length) hubs.push(idx.data.nodes[0]);
    const points = new Map();
    function add(id,x,y,r) {
      if (!points.has(id)) points.set(id,{id,x,y,r,node:idx.nodes.get(id),ref:references.get(id)});
    }
    hubs.forEach((n,i)=>add(n.id,...(hubs.length===1 ? [.5,.5] : positions[mode][i]),i===0?7:5));
    hubs.forEach(({id},i)=>{
      const hub=points.get(id);
      const links=idx.adjacency.get(id);
      const count=Math.min(i===0?30:18,links.length);
      for(let j=0;j<count;j++) {
        const other=KGModel.other(links[Math.floor(j*links.length/count)],id);
        const a=(j+i*5)*2.39996, d=Math.sqrt((j+1)/count);
        add(other,hub.x+Math.cos(a)*.17*d,hub.y+Math.sin(a)*.29*d, 1.8+(j%4)*.36);
      }
    });
    // Keep cited items legible and include their own links even for low-degree papers.
    const refs=[...references.keys()].filter(id=>idx.nodes.has(id));
    refs.forEach((id,i)=>{
      const a=tau*(i+.15)/refs.length;
      const x=.5+Math.cos(a)*.33, y=.49+Math.sin(a)*.31;
      add(id,x,y,5);
      const p=points.get(id);
      if (!hubs.includes(p.node)) Object.assign(p,{x,y,r:5});
      for (const [j,e] of idx.adjacency.get(id).slice(0,5).entries()) {
        add(KGModel.other(e,id),x+.09*Math.cos(j*2.4),y+.16*Math.sin(j*2.4),2.5);
      }
    });
    if (population.size) {
      const members=[...population.keys()].filter(id=>idx.nodes.has(id));
      const focus=members.filter(id=>population.get(id)===activeGroup);
      const shown=members.filter((_,i)=>i%Math.max(1,Math.ceil(members.length/150))===0);
      for (const [i,id] of [...new Set([...shown,...focus.slice(0,75)])].entries()) {
        const angle=i*2.39996, d=Math.sqrt((i%97+1)/97);
        add(id,.5+.45*d*Math.cos(angle),.5+.43*d*Math.sin(angle),2);
      }
      for (const p of points.values()) if (population.has(p.id) && !p.ref) {
        const lit=population.get(p.id)===activeGroup;
        p.tint=lit?'#007466':'#7acbc1';p.r=lit?3.8:2.2;
      }
    }
    const links=[];
    for(const p of points.values()) {
      for(const edge of idx.adjacency.get(p.id)) {
        if (edge.source!==p.id || !points.has(edge.target)) continue;
        links.push([p,points.get(edge.target)]);
      }
    }
    return {hubs,points,links,refs};
  }

  function marker(ctx, x, y, radius, label, color) {
    const r=Math.max(5,Math.min(12,radius));
    ctx.save();
    const glow=ctx.createRadialGradient(x,y,0,x,y,r+14);
    glow.addColorStop(0,'#ffb000'); glow.addColorStop(.44,'#ffca35bb'); glow.addColorStop(1,'#ffc32400');
    ctx.fillStyle=glow;
    ctx.fillRect(x-r-14,y-r-14,2*r+28,2*r+28);
    ctx.beginPath();ctx.arc(x,y,r+2,0,tau);
    ctx.fillStyle='#ffdb60';ctx.fill();ctx.strokeStyle='#9a5300';ctx.lineWidth=1.3;ctx.stroke();
    ctx.beginPath();ctx.arc(x,y,r-1,0,tau);
    ctx.fillStyle=color;ctx.fill();ctx.strokeStyle='white';ctx.stroke();
    if(label) {
      ctx.font='bold 10px system-ui';ctx.textAlign='center';
      ctx.strokeStyle='white';ctx.lineWidth=3.5;ctx.lineJoin='round';ctx.fillStyle='#773f00';
      const ty=y>r+17 ? y-r-6 : y+r+14;
      ctx.strokeText(label,x,ty);ctx.fillText(label,x,ty);
    }
    ctx.restore();
  }
  function paint(canvas, sample, colors) {
    const {points,links,hubs,refs}=sample;
    const w=canvas.clientWidth, h=canvas.clientHeight, dpr=window.devicePixelRatio || 1;
    if (!w || !h) return;
    canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);
    const ctx=canvas.getContext('2d');
    ctx.scale(dpr,dpr);
    const clamp=(x,min,max)=>Math.max(min,Math.min(max,x));
    for (const p of points.values()) {
      p.px=clamp(p.x*(w-28)+14,9,w-9);
      p.py=clamp(p.y*(h-22)+10,6,h-9);
    }
    for (const [a,b] of links) {
      const lit=refs.length>12 ? a.ref && b.ref : a.ref || b.ref;
      ctx.lineWidth=lit ? 1.1 : .75;
      ctx.strokeStyle=lit ? '#e4a219aa' : links.length>520?'#809ba92b':'#829ca965';
      ctx.beginPath(); ctx.moveTo(a.px,a.py); ctx.lineTo(b.px,b.py); ctx.stroke();
    }
    for (const p of points.values()) {
      ctx.fillStyle=p.tint || colors[p.node.kind] || '#789';
      ctx.beginPath();ctx.arc(p.px,p.py,p.r,0,tau);ctx.fill();
      ctx.strokeStyle='#fff';ctx.lineWidth=.8;ctx.stroke();
    }
    ctx.font='600 11px system-ui';ctx.textAlign='center';ctx.lineJoin='round';
    const boxes=refs.map(id=>points.get(id)).map(p=>[p.px,p.py-6,16,19]);
    for (const n of hubs) {
      const p=points.get(n.id);
      if (p.ref) continue;
      const label=n.label, half=ctx.measureText(label).width/2;
      if (half>w*.32) continue;
      const x=clamp(p.px,half+3,w-half-3), y=p.py>h-24?p.py-14:p.py+16;
      if (boxes.some(([bx,by,bw,bh])=>Math.abs(bx-x)<bw+half+6 && Math.abs(by-y)<bh+8)) continue;
      boxes.push([x,y,half,8]);
      ctx.strokeStyle='#fff';ctx.lineWidth=4;ctx.strokeText(label,x,y+4);
      ctx.fillStyle='#2b4451';ctx.fillText(label,x,y+4);
    }
    for (const id of refs) {
      const p=points.get(id);
      marker(ctx,p.px,p.py,p.r,refs.length<=12?p.ref:'',colors[p.node.kind]);
    }
  }

  function create(button, colors) {
    const art=button.querySelector('.preview-art'), badge=button.querySelector('.preview-ref');
    const canvas=document.createElement('canvas');
    canvas.setAttribute('aria-hidden','true');
    let current;
    new ResizeObserver(()=>{if(current)paint(canvas,current,colors);}).observe(canvas);
    return {
      status(message) {
        current=null;
        art.textContent=message;
        button.querySelector('.preview-stats').textContent='';
        badge.hidden=true;
      },
      show(idx,entry,refs,population,activeGroup) {
        current=sample(idx,button.dataset.expand,refs,population,activeGroup);
        canvas.dataset.group=activeGroup;
        button.querySelector('.preview-stats').textContent='논문 '+entry.paper_count.toLocaleString('ko-KR')+'편';
        if (!canvas.isConnected) art.replaceChildren(canvas);
        canvas.dataset.references=current.refs.join(' ');
        badge.hidden=!current.refs.length;
        badge.textContent='답변 근거 '+current.refs.length;
        button.setAttribute('aria-label',button.querySelector('b').textContent+' 확대'+(badge.hidden?'':', '+badge.textContent+'개'));
        paint(canvas,current,colors);
      },
    };
  }
  window.KGPreviews=Object.freeze({create,marker});
})();
