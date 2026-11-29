const fs=require('fs'), ts=require('typescript'), assert=require('node:assert/strict');
const out={exports:{}};
new Function('module','exports',ts.transpileModule(fs.readFileSync(require('path').join(__dirname,'../src/authenticatedMedia.ts'),'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText)(out,out.exports);
(async()=>{
  let called=false;
  const fetcher=async(url,init)=>{
    called=true;
    assert.equal(url,'/api/image_base64?url=synthetic');
    assert.equal(init.headers?.Authorization,'Bearer synthetic-token');
    return {ok:true,json:async()=>({dataUrl:'data:image/png;base64,c3ludGhldGlj'})};
  };
  assert.equal(await out.exports.fetchMediaProxyDataUrl('/api/image_base64?url=synthetic',async()=> 'synthetic-token',fetcher),'data:image/png;base64,c3ludGhldGlj');
  assert.equal(called,true);called=false;
  await assert.rejects(()=>out.exports.fetchMediaProxyDataUrl('/api/image_base64?url=synthetic',async()=>'',fetcher),/sign-in/i);
  assert.equal(called,false);
  console.log('PASS: PDF image proxy sends token, no anonymous fallback request');
})().catch(e=>{console.error(e);process.exitCode=1;});
