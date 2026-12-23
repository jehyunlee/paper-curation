/* Pure graph queries shared by the browser and local regression checks. */
(function (root) {
  'use strict';
  function index(data) {
    const nodes = new Map(data.nodes.map(n => [n.id, n]));
    const adjacency = new Map(data.nodes.map(n => [n.id, []]));
    for (const e of data.edges) {
      if (!nodes.has(e.source) || !nodes.has(e.target)) throw new Error('노드가 없는 연결이 있습니다. 그래프를 다시 생성하세요.');
      adjacency.get(e.source).push(e);
      adjacency.get(e.target).push(e);
    }
    return {data, nodes, adjacency};
  }
  const other = (edge, id) => edge.source === id ? edge.target : edge.source;
  const score = (idx, id) => idx.adjacency.get(id).length;
  function search(idx, query) {
    const words = query.normalize('NFC').toLocaleLowerCase().trim().split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    return idx.data.nodes.filter(n => {
      const haystack = [n.label, n.slug, n.doi, n.essence, ...(n.authors || [])].join(' ').normalize('NFC').toLocaleLowerCase();
      return words.every(w => haystack.includes(w));
    }).sort((a, b) => {
      const exactA = a.label.toLocaleLowerCase().includes(query.toLocaleLowerCase());
      const exactB = b.label.toLocaleLowerCase().includes(query.toLocaleLowerCase());
      return Number(exactB) - Number(exactA) || score(idx, b.id) - score(idx, a.id) || a.id.localeCompare(b.id);
    });
  }
  function project(idx, {kinds, relations, limit = 800, focus = null, depth = 1, selected = null,
                         references = new Map(), population = new Map(), activeGroup = ''}) {
    const eligible = new Set(idx.data.nodes.filter(n => kinds.has(n.kind)).map(n => n.id));
    const rank = (a, b) => score(idx, b) - score(idx, a) || a.localeCompare(b);
    let candidates = [...eligible];
    if (focus && eligible.has(focus)) {
      const seen = new Set([focus]);
      let frontier = [focus];
      candidates = [focus];
      for (let step = 0; step < depth; step++) {
        const next = new Set();
        for (const id of frontier) for (const e of idx.adjacency.get(id)) {
          const target = other(e, id);
          if (relations.has(e.relation) && eligible.has(target) && !seen.has(target)) next.add(target);
        }
        frontier = [...next].sort(rank);
        frontier.forEach(id => seen.add(id));
        candidates.push(...frontier);
      }
    } else {
      candidates.sort(rank);
      // Keep both the structural hubs and papers in the initial overview.
      const structural = candidates.filter(id => !['paper', 'author'].includes(idx.nodes.get(id).kind));
      const papers = candidates.filter(id => idx.nodes.get(id).kind === 'paper');
      const primary = [...structural.slice(0, Math.floor(limit * .25)), ...papers.slice(0, Math.floor(limit * .55))];
      candidates = [...new Set([...primary, ...candidates])];
    }
    // Reserve space for evidence before applying the display budget. Respect explicit kind filters.
    const pinned = [focus, selected, ...references.keys()].filter(id=>eligible.has(id));
    if (population.size && !focus) {
      const members=[...population.keys()].filter(id=>eligible.has(id));
      members.sort((a,b)=>Number(population.get(b)===activeGroup)-Number(population.get(a)===activeGroup));
      pinned.push(...members.slice(0,Math.floor(limit*.8)));
    }
    if (pinned.length) candidates = [...new Set([...pinned,...candidates])];
    const visible = new Set(candidates.slice(0, limit));
    const allEdges = idx.data.edges.filter(e => visible.has(e.source) && visible.has(e.target) && relations.has(e.relation));
    // Preserve selected-neighbour edges first if the display budget is reached.
    if (allEdges.length>6500 && (selected || references.size)) {
      const priority = e => (e.source===selected || e.target===selected ? 4 : 0)
        + Number(references.has(e.source)) + Number(references.has(e.target));
      allEdges.sort((a,b)=>priority(b)-priority(a));
    }
    return {nodes: [...visible].map(id => idx.nodes.get(id)), edges: allEdges.slice(0, 6500), available: candidates.length, availableEdges: allEdges.length};
  }
  const year = n => Number(String(n.date || '').match(/^(?:19|20)\d{2}/)?.[0]) || null;
  const held = e => (e.relation === 'related_paper' || !!e.direction_status)
    && !['supported', 'neutral'].includes(e.direction_status);
  function relatedPapers(idx, {snapshot_id, node_id}, {kinds, relations}) {
    if (!snapshot_id || snapshot_id !== idx.data.metadata?.snapshot_id || !kinds.has('paper')) return [];
    const source = idx.nodes.get(node_id);
    if (source?.kind !== 'paper') return [];
    // Browse the filtered index, independent of the renderer's node budget.
    // A curated link never implies a citation or a particular chronology.
    const candidates = [];
    for (const edge of idx.adjacency.get(node_id)) {
      if (!relations.has(edge.relation) || edge.confirmed === false) continue;
      const paper = idx.nodes.get(other(edge, node_id));
      if (paper.kind !== 'paper' || !paper.label) continue;
      const outgoing = edge.source === node_id;
      if (edge.relation === 'cites' && !held(edge)) {
        candidates.push({paper, rank:0, relation:outgoing ? '근거 논문이 인용한 연구' : '근거 논문을 인용한 연구'});
      } else if (edge.relation === 'related_paper') {
        if (held(edge)) candidates.push({paper, rank:3, relation:'관련 논문 · 방향 보류'});
        else candidates.push({paper, rank:outgoing ? 1 : 2, relation:'관련 논문'});
      }
    }
    // Prefer a recorded citation over a parallel related-paper edge, even
    // when different entries in the graph represent the same work.
    const seen = new Set([source.work_id || source.id]), result = [];
    for (const {paper, relation} of candidates.sort((a,b) => a.rank-b.rank)) {
      const key = paper.work_id || paper.id;
      if (seen.has(key)) continue;
      seen.add(key);
      result.push({node_id:paper.id, label:paper.label, relation, kind:'paper'});
      if (result.length === 5) break;
    }
    return result;
  }
  function restrict(idx, {from, to, trusted = false}) {
    if (!from && !to && !trusted) return idx;
    const included = new Set(), queue = [];
    function include(id) {
      if (!included.has(id)) { included.add(id); queue.push(id); }
    }
    for (const node of idx.data.nodes) {
      if (node.kind !== 'paper') continue;
      const y = year(node);
      if ((!from && !to) || (y && (!from || y >= from) && (!to || y <= to))) include(node.id);
    }
    // Compact views omit the paper supporting an author–institution edge.
    // Never attribute such an edge to the selected period or confirmed set.
    const eligible = e => e.relation !== 'author_affiliated_with' && (!trusted ||
      (!held(e) && e.confirmed !== false && (e.relation !== 'affiliated_with' || e.confirmed === true)));
    for (let i = 0; i < queue.length; i++) {
      const id = queue[i];
      for (const e of idx.adjacency.get(id)) {
        if (!eligible(e)) continue;
        const target = other(e, id);
        if (idx.nodes.get(target).kind === 'paper') continue;
        if (idx.nodes.get(id).kind === 'paper' ||
            (e.source === id && ['located_in', 'part_of'].includes(e.relation))) include(target);
      }
    }
    return index({...idx.data, nodes:idx.data.nodes.filter(n => included.has(n.id)),
      edges:idx.data.edges.filter(e => included.has(e.source) && included.has(e.target) && eligible(e))});
  }
  function pathBetween(idx, start, end, {kinds, relations}) {
    if (![start, end].every(id => kinds.has(idx.nodes.get(id)?.kind))) return [];
    const parents = new Map([[start, null]]), queue = [start];
    for (let i = 0; i < queue.length; i++) {
      const id = queue[i];
      if (id === end) {
        const result = [];
        for (let to = end; to !== start;) {
          const edge = parents.get(to), from = other(edge, to);
          result.push({from, to, edge});
          to = from;
        }
        return result.reverse();
      }
      for (const e of idx.adjacency.get(id)) {
        const next = other(e,id);
        if (parents.has(next) || !relations.has(e.relation) || !kinds.has(idx.nodes.get(next).kind)) continue;
        parents.set(next,e);
        queue.push(next);
      }
    }
    return [];
  }
  function analyze({nodes, edges}, {from, to} = {}) {
    const papers = nodes.filter(n => n.kind === 'paper'), years = papers.map(year).filter(Boolean);
    const first = from || (years.length ? Math.min(...years) : null);
    const last = to || (years.length ? Math.max(...years) : null);
    const middle = first && last && first < last ? Math.floor((first+last)/2) : null;
    const byWork = new Map(), orgs = new Map(), pairs = new Map();
    for (const e of edges) if (e.relation === 'affiliated_with' && e.confirmed === true) {
      if (!orgs.has(e.source)) orgs.set(e.source,new Set());
      orgs.get(e.source).add(e.target);
    }
    for (const p of papers) {
      const key = p.work_id || p.slug || p.id;
      if (!byWork.has(key)) byWork.set(key, {year:year(p), institutions:new Set()});
      const work = byWork.get(key);
      if (year(p) && (!work.year || year(p) < work.year)) work.year = year(p);
      const ids = [...(orgs.get(p.id) || [])].sort();
      for (const id of ids) work.institutions.add(id);
      // Co-affiliation requires an actual shared record, even across versions.
      for (let i = 0; i < ids.length; i++) for (let j = i+1; j < ids.length; j++) {
        const pair = [ids[i],ids[j]], k = JSON.stringify(pair);
        if (!pairs.has(k)) pairs.set(k,{pair, works:new Set()});
        pairs.get(k).works.add(key);
      }
    }
    const periods = middle ? [[first,middle],[middle+1,last]] : [];
    const comparison = periods.map(([start,end]) => {
      const works = [...byWork.values()].filter(w => w.year && w.year >= start && w.year <= end);
      return {start,end,works:works.length,institutions:new Set(works.flatMap(w => [...w.institutions])).size};
    });
    const collaborations = [...pairs.values()].map(({pair,works}) => ({pair,works:works.size}))
      .sort((a,b) => b.works-a.works);
    return {works:byWork.size,comparison,collaborations};
  }
  const api = {index, search, project, other, restrict, pathBetween, analyze, relatedPapers, held, year};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.KGModel = api;
})(typeof window !== 'undefined' ? window : globalThis);
