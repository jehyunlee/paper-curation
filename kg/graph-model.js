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
  const api = {index, search, project, other};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.KGModel = api;
})(typeof window !== 'undefined' ? window : globalThis);
