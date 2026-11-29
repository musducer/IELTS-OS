const fs=require('fs'), ts=require('typescript'), assert=require('node:assert/strict');
const source=fs.readFileSync(require('path').join(__dirname,'../src/App.template.tsx'),'utf8');
const start=source.indexOf('  const flushOfflineQueue = async () => {');
const stop=source.indexOf('  // Foreground listeners must call the latest',start);
const code=ts.transpileModule(source.slice(start,stop)+'\nmodule.exports=flushOfflineQueue;', {compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
async function scenario(switchAt) {
  const epoch={current:{uid:'a',epoch:1}}, auth={currentUser:{uid:'a'}};
  let mutations=0,clears=0;
  const swap=()=>{epoch.current={uid:'b',epoch:2};auth.currentUser={uid:'b'};};
  const env={
    currentUser:{uid:'a',email:'a@example.test'},navigator:{onLine:true},accountEpochRef:epoch,auth,
    serverWorkspaceReadyRef:{current:true},
    flushPendingWorkspaceMutations:async()=>{if(switchAt==='before-state')swap();},
    readPendingQuestSubmissions:()=>[{result:{id:'result-a'}}],
    setQuizResults:()=>{mutations++;},setQuestProgress:()=>{mutations++;},topicAssignments:[],
    syncData:async()=>{if(switchAt==='before-ack')swap();return true;},
    clearPendingQuestSubmission:()=>{clears++;}, removeOfflineResult:()=>{clears++;},
    localStorage:{getItem:()=>null},readOfflineQueue:()=>[],console:{warn:()=>{}},
  };
  const out={exports:{}};
  new Function(...Object.keys(env),'module','exports',code)(...Object.values(env),out,out.exports);
  await out.exports();return {mutations,clears};
}
(async()=>{
  assert.equal((await scenario('before-state')).mutations,0,'old account must not mutate new account UI');
  assert.equal((await scenario('before-ack')).clears,0,'old account journal must not clear after account switch');
  console.log('PASS: actual replay callback stops before UI mutation/ack across UID epochs');
})().catch(e=>{console.error(e);process.exitCode=1;});
