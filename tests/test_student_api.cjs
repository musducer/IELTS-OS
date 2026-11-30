const fs=require('fs'),ts=require('typescript'),assert=require('node:assert/strict');
const out={exports:{}};
new Function('module','exports',ts.transpileModule(fs.readFileSync(require('path').join(__dirname,'../src/studentApi.ts'),'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText)(out,out.exports);
(async()=>{
  let calls=0;
  const fixture={schemaVersion:1,uid:'a',profile:{id:'s-a'},announcement:'',history:[],results:[],exams:[],schedules:[],sharedLinks:[],topicAssignments:[],questProgress:[],realExamPackages:[],giftCatalog:[],rewardMechanisms:[],liveSessions:[]};
  const fetcher=async(url,init)=>{calls++;assert.equal(url,'/api/student/bootstrap');assert.equal(init.headers.Authorization,'Bearer token-a');return {ok:true,json:async()=>fixture};};
  const identity=async()=>({uid:'a',token:'token-a'});
  const data=await out.exports.fetchStudentBootstrap('a',identity,()=> 'a',fetcher);
  assert.equal(data.uid,'a');assert.equal(calls,1);
  await assert.rejects(()=>out.exports.fetchStudentBootstrap('a',async()=>({uid:'a',token:''}),()=> 'a',fetcher),/sign-in/i);assert.equal(calls,1);
  await assert.rejects(()=>out.exports.fetchStudentBootstrap('a',identity,()=> 'b',fetcher),/account changed/i);
  await assert.rejects(()=>out.exports.fetchStudentBootstrap('a',identity,()=> 'a',async()=>({ok:true,json:async()=>({...fixture,uid:'b'})})),/identity mismatch/i);
  console.log('PASS student bootstrap token, UID and stale-account guards');
})().catch(e=>{console.error(e);process.exitCode=1});
