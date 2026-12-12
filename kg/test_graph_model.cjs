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
test('corrupted endpoint fails visibly instead of silently losing relationships',()=>{
  assert.throws(()=>M.index({nodes,edges:[{source:'pdf',target:'i1'}]}),/노드가 없는/);
});
