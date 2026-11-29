const fs = require('fs');
const ts = require('typescript');
const assert = require('node:assert/strict');
const out = {exports: {}};
new Function('module','exports',ts.transpileModule(fs.readFileSync(require('path').join(__dirname,'../src/catalogMigration.ts'),'utf8'), {compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText)(out,out.exports);
const migrate=out.exports.migrateCatalogTransaction;
async function run(data, existing={}, current=()=>{}) {
  const writes=[];
  const tx={get:async ref=>({exists:()=>ref==='workspace'||!!existing[ref],data:()=>ref==='workspace'?data:existing[ref]}),set:(ref,value)=>writes.push(['set',ref,value]),update:(ref,value)=>writes.push(['update',ref,value])};
  await migrate(tx,'workspace',id=>id,current); return writes;
}
(async()=>{
  const original={students:[],quizzes:[{id:'a',title:'legacy'},{id:'b',title:'legacy b'}]};
  const writes=await run(original,{a:{title:'newer'}});
  assert.deepEqual(writes.map(w=>w.slice(0,2)),[['set','b'],['update','workspace']]);
  assert.equal(writes[1][2].quizzes,undefined);
  assert.equal(original.quizzes.length,2);
  assert.deepEqual(await run({...original,quizCatalogMigrated:true}),[]);
  let checks=0;
  await assert.rejects(()=>run(original,{},()=>{if(++checks>1)throw Error('ACCOUNT_CHANGED')}),/ACCOUNT_CHANGED/);
  await assert.rejects(()=>run({students:[],quizzes:[{id:'a'},{id:'a'}]}),/INVALID/);
  console.log('PASS: authoritative catalog, no overwrite/no clearing, UID guard, idempotence');
})().catch(e=>{console.error(e);process.exitCode=1;});
