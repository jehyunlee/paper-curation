const assert = require('node:assert/strict');
const {test} = require('node:test');
const M = require('./graph-model.js');

const nodes = [
  {id:'p1',kind:'paper',label:'Agent discovery',topics:['ai4s'],authors:['Alice']},
  {id:'p2',kind:'paper',label:'Scientific teams',topics:['scisci']},
  {id:'i1',kind:'institution',label:'KIST'},
  {id:'c1',kind:'country',label:'Korea'},
  {id:'a1',kind:'author',label:'Alice'},
];
const edges = [
  {source:'p1',target:'i1',relation:'affiliated_with',provenance:'pdf'},
  {source:'p2',target:'i1',relation:'affiliated_with'},
  {source:'i1',target:'c1',relation:'located_in'},
  {source:'p1',target:'a1',relation:'authored'},
];
const idx = M.index({nodes,edges});
const filters = {kinds:new Set(nodes.map(n=>n.kind)),relations:new Set(edges.map(e=>e.relation)),limit:20};
test('one-step and two-step neighborhoods follow only enabled relationships',()=>{
  assert.deepEqual(new Set(M.project(idx,{...filters,focus:'p1',depth:1}).nodes.map(n=>n.id)),new Set(['p1','i1','a1']));
  assert.equal(M.project(idx,{...filters,focus:'p1',depth:2}).nodes.length,5);
  const p=M.project(idx,{...filters,focus:'p1',relations:new Set(['authored'])});
  assert.deepEqual(new Set(p.nodes.map(n=>n.id)),new Set(['p1','a1']));
});
test('kind filters remove nodes and all incident edges; empty filters remain empty',()=>{
  const p=M.project(idx,{...filters,kinds:new Set(['paper','author'])});
  assert.equal(p.edges.length,1);
  assert.ok(p.nodes.every(n=>['paper','author'].includes(n.kind)));
  assert.equal(M.project(idx,{...filters,kinds:new Set()}).nodes.length,0);
});
test('display budget never removes selected node and endpoints stay present',()=>{
  const p=M.project(idx,{...filters,limit:2,selected:'a1'});
  assert.equal(p.nodes.length,2);
  assert.ok(p.nodes.some(n=>n.id==='a1'));
  const ids=new Set(p.nodes.map(n=>n.id));
  assert.ok(p.edges.every(e=>ids.has(e.source)&&ids.has(e.target)));
});
test('search covers papers outside display subset and author metadata',()=>{
  assert.equal(M.search(idx,'agent')[0].id,'p1');
  assert.equal(M.search(idx,'Alice').length,2);
  assert.equal(M.search(idx,'not present').length,0);
});
test('survey papers respect the display limit and prioritize active groups behind citations',()=>{
  const population=new Map([['p1','bio'],['p2','physics']]);
  const options={...filters,population,activeGroup:'physics',limit:2};
  const result=M.project(idx,options);
  assert.equal(result.nodes.length,2);
  assert.equal(result.nodes[0].id,'p2');
  assert.deepEqual(M.project(idx,{...options,references:new Map([['p1','G2']])}).nodes.map(n=>n.id),['p1','p2']);
});
test('corrupted endpoint fails visibly instead of silently losing relationships',()=>{
  assert.throws(()=>M.index({nodes,edges:[{source:'pdf',target:'i1'}]}),/노드가 없는/);
});
test('a cited paper remains visible beyond the display budget and neighbourhood',()=>{
  const references=new Map([['p2','G3'],['unknown','G9']]);
  const projected=M.project(idx,{...filters,limit:2,selected:'p1',focus:'p1',references});
  assert.deepEqual(projected.nodes.map(n=>n.id),['p1','p2']);
  assert.equal(projected.available,4);
  const filtered=M.project(idx,{...filters,kinds:new Set(['institution']),references});
  assert.deepEqual(filtered.nodes.map(n=>n.id),['i1']);
});

const evidence = M.index({nodes:[
  {id:'p1',kind:'paper',date:'2023-08-06',work_id:'a'},
  {id:'p2',kind:'paper',date:'2024',work_id:'a'},
  {id:'p3',kind:'paper',date:'2025',work_id:'b'},
  {id:'p4',kind:'paper'},
  {id:'i1',kind:'institution'},{id:'i2',kind:'institution'},
  {id:'i3',kind:'institution'},{id:'parent',kind:'institution_parent'},
  {id:'country',kind:'country'},{id:'a1',kind:'author'},
],edges:[
  {source:'p1',target:'p2',relation:'related_paper',direction_status:'conflict'},
  {source:'p2',target:'p3',relation:'related_paper',direction_status:'supported'},
  {source:'p1',target:'i1',relation:'affiliated_with',confirmed:true},
  {source:'p1',target:'i2',relation:'affiliated_with',confirmed:true},
  {source:'p2',target:'i1',relation:'affiliated_with',confirmed:true},
  {source:'p2',target:'i2',relation:'affiliated_with',confirmed:true},
  {source:'p2',target:'i3',relation:'affiliated_with',confirmed:false},
  {source:'p2',target:'a1',relation:'authored'},
  {source:'p3',target:'i3',relation:'affiliated_with',confirmed:true},
  {source:'a1',target:'i1',relation:'author_affiliated_with'},
  {source:'i1',target:'parent',relation:'part_of'},
  {source:'parent',target:'country',relation:'located_in'},
  {source:'i3',target:'country',relation:'located_in'},
]});

test('date bounds retain ancestors, exclude unknown years and do not expand to other papers or countries',()=>{
  assert.equal(M.restrict(evidence,{}),evidence);
  const filtered=M.restrict(evidence,{from:2024,to:2024,trusted:true});
  assert.deepEqual([...filtered.nodes.keys()],['p2','i1','i2','parent','country','a1']);
  assert.equal(filtered.data.edges.some(e=>e.relation==='author_affiliated_with'),false);
  assert.equal(M.restrict(evidence,{from:2026}).nodes.size,0);
  assert.equal(evidence.data.nodes.length,10);
});
test('strict mode drops uncertain links and unmarked related papers, retaining neutral links',()=>{
  assert.equal(M.held({relation:'related_paper'}),true);
  assert.equal(M.held({relation:'related_paper',direction_status:'neutral'}),false);
  const filtered=M.restrict(evidence,{trusted:true});
  assert.deepEqual(filtered.data.edges.filter(e=>e.relation==='related_paper').map(e=>e.source),['p2']);
  assert.ok(filtered.nodes.has('p4'));
});
test('answer neighbours distinguish citation direction and withhold uncertain claims',()=>{
  const graph=M.index({metadata:{snapshot_id:'v1'}, nodes:[
    ...nodes.slice(1), {...nodes[0],id:'preprint',work_id:'w1'}, {...nodes[0],work_id:'w1'},
    {id:'p3',kind:'paper',label:'Later'}, {id:'p4',kind:'paper',label:'Disputed'},
    {id:'p5',kind:'paper',label:'Neighbour'}
  ], edges:[
    ...edges, {source:'p1',target:'p4',relation:'related_paper',direction_status:'conflicting_directions'},
    {source:'p1',target:'p5',relation:'related_paper',direction_status:'neutral'},
    {source:'p1',target:'p2',relation:'related_paper',direction_status:'supported'},
    {source:'p1',target:'p2',relation:'cites'}, {source:'p3',target:'p1',relation:'cites'},
    {source:'p1',target:'preprint',relation:'cites'}
  ]});
  const query={node_id:'p1',snapshot_id:'v1'};
  const enabled={kinds:filters.kinds,relations:new Set(graph.data.edges.map(e=>e.relation))};
  const result=M.relatedPapers(graph,query,enabled);
  assert.deepEqual(result,[
    {node_id:'p2',label:'Scientific teams',relation:'근거 논문이 인용한 연구',kind:'paper'},
    {node_id:'p3',label:'Later',relation:'근거 논문을 인용한 연구',kind:'paper'},
    {node_id:'p5',label:'Neighbour',relation:'관련 논문',kind:'paper'},
    {node_id:'p4',label:'Disputed',relation:'관련 논문 · 방향 보류',kind:'paper'},
  ]);
  assert.deepEqual(M.relatedPapers(graph,{...query,snapshot_id:'v0'},enabled),[]);
  assert.deepEqual(M.relatedPapers(graph,{...query,node_id:'a1'},enabled),[]);
  assert.deepEqual(M.relatedPapers(graph,query,{...enabled,kinds:new Set()}),[]);
  assert.deepEqual(M.relatedPapers(graph,query,{...enabled,relations:new Set(['cites'])}),result.slice(0,2));
  assert.deepEqual(M.relatedPapers(M.restrict(graph,{trusted:true}),query,enabled),result.slice(0,3));
});
test('answer neighbours bound large lists and avoid exposing mutable graph data',()=>{
  const papers=Array.from({length:12},(_,i)=>({id:'p'+i,kind:'paper',label:'Paper '+i}));
  const graph=M.index({metadata:{snapshot_id:'v1'},nodes:papers,
    edges:papers.slice(1).map(p=>({source:'p0',target:p.id,relation:'related_paper',direction_status:'neutral'}))});
  const result=M.relatedPapers(graph,{node_id:'p0',snapshot_id:'v1'},{kinds:filters.kinds,relations:new Set(['related_paper'])});
  assert.equal(result.length,5);
  result[0].label='Changed';
  assert.equal(graph.nodes.get('p1').label,'Paper 1');
});
test('shortest path respects kinds, allowed edge labels and both orientations',()=>{
  const path=M.pathBetween(idx,'p2','a1',filters);
  assert.deepEqual(path.map(s=>s.to),['i1','p1','a1']);
  assert.equal(path[1].edge.source,'p1');
  assert.deepEqual(M.pathBetween(idx,'p2','a1',{...filters,relations:new Set(['authored'])}),[]);
  assert.deepEqual(M.pathBetween(idx,'p2','a1',{...filters,kinds:new Set(['paper','author'])}),[]);
});
test('period and institution summaries count each work once and only trust recorded co-affiliations',()=>{
  const result=M.analyze(evidence.data);
  assert.equal(result.works,3);
  assert.deepEqual(result.comparison,[{start:2023,end:2024,works:1,institutions:2},{start:2025,end:2025,works:1,institutions:1}]);
  assert.deepEqual(result.collaborations,[{pair:['i1','i2'],works:1}]);
  const split=M.analyze({nodes:evidence.data.nodes,edges:evidence.data.edges.filter(e=>
    (e.source==='p1'&&e.target==='i1')||(e.source==='p2'&&e.target==='i2'))});
  assert.deepEqual(split.collaborations,[]);
});
