const assert=require('node:assert/strict');
const m=require('../dist/oil-monitor.js'), p=require('../dist/oil-data.json');
m.validate(p);
assert.ok(p.rows.filter(m.good).length>=69);
const seed=p.rows.filter(r=>r.date<='2026-12-21');
const a=m.prepare(seed,7,5), r=a.at(-1);
assert.equal(r.s,27000);assert.equal(r.change,-9900);assert.equal(r.ma,57360);
assert.ok(Math.abs(r.z+1.4404805749)<1e-8);
assert.equal(m.prepare(seed,5,5).at(-1).s,1184000);
assert.equal(m.prepare(seed,6,5).at(-1).s,605500);
for(let i=0;i<a.length;i++){
  if(i===0||!m.same(a[i-1],a[i])){assert.equal(a[i].connected,false);assert.equal(a[i].ma,null);assert.equal(a[i].change,null);}
  if(!m.good(a[i]))assert.equal(a[i].s,null);
}
const selected=m.prepare(p.rows,7,5,'2027-05');
assert.equal(selected.filter(x=>x.s!==null).length,p.rows.filter(x=>x.dubai_contract==='2027-05').length);
assert.ok(selected.every(x=>x.dubai_contract==='2027-05'||x.s===null));
assert.throws(()=>m.validate({...p,data_date:'2026-12-20'}));
console.log('Oil chart tests passed');
