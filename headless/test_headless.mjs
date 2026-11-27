import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import net from 'node:net';
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {CATALOG,Session,parseOrigins,allowedURL,validate,readUpload,createScopeProxy} from './headless-mcp.mjs';
import {observeChild,boundedWait,childTask,requestArrival,stopChild} from './fixture-lifecycle.mjs';
const root=path.dirname(fileURLToPath(import.meta.url));
const listen=server=>new Promise(resolve=>server.listen(0,'127.0.0.1',()=>resolve(`http://127.0.0.1:${server.address().port}`)));
const stop=server=>new Promise(resolve=>{server.closeAllConnections?.();server.close(resolve);});
const data=result=>JSON.parse(result.content[0].text);
const success=result=>{assert.equal(result.isError,false,JSON.stringify(result));return data(result);};

test('strict origin and tool schemas reject scope expansion',()=>{
  const origins=parseOrigins('["http://localhost:7000", "https://example.com"]');
  assert.equal(allowedURL('https://example.com/a?x=1',origins),true);
  for (const url of ['https://example.com.evil','http://example.com','https://u:p@example.com','https://example.com:444','file:///etc/passwd','data:text/html,hello','javascript:alert(1)']) assert.equal(allowedURL(url,origins),false,url);
  for (const raw of ['[]','null','{}','["https://example.com/path"]','["https://*.example.com"]','["https://a:b@example.com"]','[1]']) assert.throws(()=>parseOrigins(raw));
  const schema=CATALOG.find(x=>x.name==='headless_act').inputSchema;
  assert.throws(()=>validate({action:'evaluate',selector:'body',snapshot_id:'1'},schema));
  assert.throws(()=>validate({action:'click',selector:'body',snapshot_id:'1',script:'doBadThing()'},schema));
  assert.throws(()=>validate(JSON.parse('{"action":"click","selector":"body","snapshot_id":"1","toString":"hidden"}'),schema));
  assert.throws(()=>validate({action:'click',selector:'body',snapshot_id:'1',frame:['a','b','c','d','e']},schema));
});

test('upload bytes stay below pinned workdir and reject symlinks/special files',()=>{
  const directory=fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(),'harness-headless-unit-')));
  try {
    const workdir=path.join(directory,'work');fs.mkdirSync(workdir);
    fs.writeFileSync(path.join(workdir,'fixture.txt'),'fixture');fs.writeFileSync(path.join(directory,'outside.txt'),'outside');
    assert.equal(readUpload(workdir,'fixture.txt').buffer.toString(),'fixture');
    assert.throws(()=>readUpload(workdir,'../outside.txt'));
    fs.symlinkSync(path.join(directory,'outside.txt'),path.join(workdir,'link.txt'));
    fs.symlinkSync(directory,path.join(workdir,'linked-directory'));
    assert.throws(()=>readUpload(workdir,'link.txt'));
    assert.throws(()=>readUpload(workdir,'linked-directory/outside.txt'));
    assert.throws(()=>readUpload(workdir,'.'));
    fs.writeFileSync(path.join(workdir,'oversized.txt'),Buffer.alloc(5*1024*1024+1));
    assert.throws(()=>readUpload(workdir,'oversized.txt'));
  } finally {fs.rmSync(directory,{recursive:true,force:true});}
});

test('proxy blocks foreign HTTP and CONNECT without reaching destination',async()=>{
  let hits=0; const destination=http.createServer((_request,response)=>{hits++;response.end('ok');});
  const origin=await listen(destination);const proxy=await createScopeProxy(new Set([origin]));
  const request=url=>new Promise((resolve,reject)=>{
    http.get(proxy.url,{path:url},response=>{response.resume();response.once('end',()=>resolve(response.statusCode));}).on('error',reject);
  });
  try {
    assert.equal(await request(`${origin}/a`),200);assert.equal(hits,1);
    assert.equal(await request('http://127.0.0.1:1/denied'),403);assert.equal(hits,1);
    const response=await new Promise((resolve,reject)=>{
      const socket=net.connect(Number(new URL(proxy.url).port),'127.0.0.1',()=>socket.write('CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n'));
      let output='';socket.on('data',chunk=>output+=chunk);socket.on('end',()=>resolve(output));socket.on('error',reject);
    });
    assert.match(response,/403 Forbidden/);
  } finally {await proxy.close();await stop(destination);}
});

test('MCP discovery requires no Playwright install and excludes escape hatches',{timeout:10000},async t=>{
  const child=spawn(process.execPath,[path.join(root,'headless-mcp.mjs')],{env:{...process.env,HEADLESS_PLAYWRIGHT_ROOT:'/does/not/exist'},stdio:['pipe','pipe','pipe']});
  const observed=observeChild(child);
  let output='';child.stdout.on('data',chunk=>output+=chunk);
  try {
    child.stdin.end('null\n'+JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})+'\n');
    await boundedWait(observed.exited,{signal:t.signal,timeoutMs:8000,label:'MCP discovery exit'});
    const messages=output.trim().split('\n').map(x=>JSON.parse(x));assert.equal(messages[0].error.code,-32600);
    const reply=messages[1];assert.equal(reply.result.tools.length,6);
    assert.equal(reply.result.tools.some(x=>/eval|attach|shell|storage/.test(x.name)),false);
  } finally {await stopChild(child,observed);}
});

test('MCP cancellation removes a queued request before any dispatch',{timeout:10000},async t=>{
  const child=spawn(process.execPath,[path.join(root,'headless-mcp.mjs')],{env:{...process.env,HEADLESS_PLAYWRIGHT_ROOT:'/does/not/exist'},stdio:['pipe','pipe','pipe']});
  const observed=observeChild(child);
  let output='';child.stdout.on('data',chunk=>output+=chunk);
  try {
    child.stdin.end([
      {jsonrpc:'2.0',id:1,method:'tools/list'},
      {jsonrpc:'2.0',id:2,method:'tools/call',params:{name:'headless_open',arguments:{url:'http://127.0.0.1:1'}}},
      {jsonrpc:'2.0',method:'notifications/cancelled',params:{requestId:2}},
    ].map(value=>JSON.stringify(value)).join('\n')+'\n');
    await boundedWait(observed.exited,{signal:t.signal,timeoutMs:8000,label:'MCP queued cancellation exit'});
    const messages=output.trim().split('\n').map(x=>JSON.parse(x));
    assert.equal(messages.find(x=>x.id===1).result.tools.length,6);
    assert.equal(messages.find(x=>x.id===2).error.code,-32800);
  } finally {await stopChild(child,observed);}
});

const live=process.env.HARNESS_TEST_HEADLESS==='1';
test('snapshot identity rejects identical replacements and same-URL documents before dispatch',{skip:!live,timeout:30000},async t=>{
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'harness-headless-identity-'));
  let holdFrameResponse;
  const fixture=http.createServer((request,response)=>{
    response.setHeader('Content-Type','text/html');
    response.setHeader('Connection','close');
    const send=()=>response.end(`<!doctype html><button id="go" onclick="window.dispatches=(window.dispatches||0)+1">Apply</button>${request.url==='/frame' ? '' : '<iframe id="frame" src="/frame"></iframe>'}`);
    if (request.url==='/frame' && holdFrameResponse) {
      const hold=holdFrameResponse;holdFrameResponse=null;hold(send);
    } else send();
  });
  const origin=await listen(fixture);
  const session=new Session({CLAUDE_HARNESS_HEADLESS_ORIGINS:JSON.stringify([origin]),CLAUDE_HARNESS_WORKDIR:directory,CLAUDE_HARNESS_ARTIFACT_DIR:directory,CLAUDE_HARNESS_RUN_ID:'fixture-identity'});
  const readyFrame=async(frame=[])=>{
    let scope=session.page;
    for (const selector of frame) scope=scope.frameLocator(selector);
    // Wait for fixture content before asking the production origin guard to
    // inspect a newly attached frame whose navigation may not have committed.
    await scope.locator('#go').waitFor({timeout:5000});
    return session.frame(frame);
  };
  const fresh=async(frame=[])=>{
    success(await session.call('headless_open',{url:origin}));
    await readyFrame(frame);
    return success(await session.call('headless_snapshot',{frame}));
  };
  const rejected=async(snap,frame=[])=>{
    const result=await session.call('headless_act',{snapshot_id:snap.snapshot_id,frame,selector:'#go',action:'click'});
    assert.equal(data(result).error,'STALE_SNAPSHOT',JSON.stringify(result));
    assert.equal(await (await session.frame(frame)).evaluate(()=>window.dispatches || 0),0,'A stale action must not dispatch.');
  };
  try {
    await t.test('identical target clone before target resolution',async()=>{
      const snap=await fresh();
      await session.page.locator('#go').evaluate(node=>node.replaceWith(node.cloneNode(true)));
      await rejected(snap);
    });
    await t.test('same URL main-document reload',async()=>{
      const snap=await fresh();await session.page.reload();await rejected(snap);
    });
    await t.test('same URL iframe-document reload',async()=>{
      const snap=await fresh(['#frame']);
      const frame=await session.frame(['#frame']);await frame.goto(origin+'/frame');
      await rejected(snap,['#frame']);
    });
    await t.test('identical iframe replacement',async subtest=>{
      const snap=await fresh(['#frame']);
      let releaseFrame;
      const arrived=new Promise(resolve=>{holdFrameResponse=send=>{releaseFrame=send;resolve();};});
      try {
        await session.page.locator('#frame').evaluate(node=>node.replaceWith(node.cloneNode(true)));
        await boundedWait(arrived,{signal:subtest.signal,timeoutMs:5000,label:'replacement iframe request'});
        await assert.rejects(session.frame(['#frame']),{code:'ORIGIN_DENIED'});
        releaseFrame();releaseFrame=null;
        await readyFrame(['#frame']);
        await rejected(snap,['#frame']);
      } finally {holdFrameResponse=null;releaseFrame?.();}
    });
    await t.test('unrelated DOM changes retain the original target',async()=>{
      const snap=await fresh();
      await session.page.evaluate(()=>document.body.appendChild(document.createElement('p')).textContent='Unrelated update');
      success(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#go',action:'click'}));
      assert.equal(await session.page.evaluate(()=>window.dispatches),1);
    });
    await t.test('private snapshot handles are released on replacement, consumption and close',async()=>{
      await fresh();const replaced=session.snapshot.identity;
      const snap=success(await session.call('headless_snapshot',{}));
      await assert.rejects(replaced.evaluate(()=>true));
      assert.equal(session.page.isClosed(),false);
      const consumed=session.snapshot.identity;
      const next=success(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#go',action:'click'}));
      await assert.rejects(consumed.evaluate(()=>true));
      assert.notEqual(next.snapshot_id,snap.snapshot_id);
      assert.equal(await session.page.evaluate(()=>window.dispatches),1);
      assert.equal(data(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#go',action:'click'})).error,'STALE_SNAPSHOT');
      assert.equal(await session.page.evaluate(()=>window.dispatches),1,'A consumed snapshot must not repeat its action.');
      const closed=session.snapshot.identity;await session.close();
      await assert.rejects(closed.evaluate(()=>true));
      assert.equal(session.snapshot,null);
    });
  } finally {await session.close();await stop(fixture);fs.rmSync(directory,{recursive:true,force:true});}
});

test('real isolated browser: frames, upload, dialogs, redirect guard, stale targets and cancellation',{skip:!live,timeout:90000},async()=>{
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'harness-headless-live-'));const artifacts=path.join(directory,'artifacts');fs.mkdirSync(artifacts);fs.writeFileSync(path.join(directory,'fixture.txt'),'upload evidence');
  let deniedHits=0;const denied=http.createServer((_q,r)=>{deniedHits++;r.end('outside');});const deniedOrigin=await listen(denied);
  const fixture=http.createServer((request,response)=>{
    if (request.url==='/redirect') {response.writeHead(302,{location:deniedOrigin+'/redirected'}).end();return;}
    if (request.url==='/frame') {response.setHeader('Content-Type','text/html');response.end('<button id="inside" onclick="this.textContent=\'Frame done\'">Frame action</button>');return;}
    response.setHeader('Content-Type','text/html');response.end(`<!doctype html><title>Fixture</title><main>
      <h1>Owned browser fixture</h1><input id="name" placeholder="Name"><button id="go" onclick="document.querySelector('#result').textContent='Hello '+document.querySelector('#name').value">Apply</button><p id="result">Waiting</p>
      <input id="upload" type="file" onchange="document.querySelector('#result').textContent=this.files[0].name">
      <button id="dialog" onclick="document.querySelector('#result').textContent=confirm('Continue fixture?')?'Accepted':'Dismissed'">Confirm</button>
      <button id="prompt" onclick="document.querySelector('#result').textContent=prompt('Fixture text?')">Prompt</button>
      <input id="password" type="password" value="PRIVATE-FIXTURE"><iframe id="frame" src="/frame"></iframe>
      <a id="foreign" href="${deniedOrigin}/clicked">Foreign link</a><a id="redirect" href="/redirect">Redirect link</a>
      <button id="popup" onclick="window.open('${deniedOrigin}/popup')">Foreign popup</button>
      <button id="change" onclick="document.querySelector('#go').textContent='Different'">Change target</button>
      <div id="many">${Array.from({length:140},(_,i)=>'<p>Row '+i+'</p>').join('')}</div></main>`);
  });
  const origin=await listen(fixture);
  const env={CLAUDE_HARNESS_HEADLESS_ORIGINS:JSON.stringify([origin]),CLAUDE_HARNESS_WORKDIR:directory,CLAUDE_HARNESS_ARTIFACT_DIR:artifacts,CLAUDE_HARNESS_RUN_ID:'fixture-owned'};
  const session=new Session(env);let second;
  try {
    let snap=success(await session.call('headless_open',{url:origin}));
    assert.equal(JSON.stringify(snap).includes('PRIVATE-FIXTURE'),false);
    snap=success(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#name',action:'fill',value:'Ada'}));
    snap=success(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#go',action:'click'}));
    assert.ok(snap.nodes.some(x=>x.text==='Hello Ada'));
    assert.equal(data(await session.call('headless_act',{snapshot_id:'old',selector:'#go',action:'click'})).error,'STALE_SNAPSHOT');
    snap=success(await session.call('headless_upload',{snapshot_id:snap.snapshot_id,selector:'#upload',path:'fixture.txt'}));
    assert.ok(snap.nodes.some(x=>x.text==='fixture.txt'));
    snap=success(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#dialog',action:'click',dialog:{action:'accept'}}));
    assert.ok(snap.nodes.some(x=>x.text==='Accepted'));assert.equal(snap.dialogs[0].handled_as,'accept');
    snap=success(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#prompt',action:'click',dialog:{action:'accept',prompt:'Typed'}}));
    assert.ok(snap.nodes.some(x=>x.text==='Typed'));
    const unexpected=await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#dialog',action:'click'});
    assert.equal(unexpected.isError,true);assert.equal(data(unexpected).error,'UNEXPECTED_DIALOG');
    snap=success(await session.call('headless_snapshot',{frame:['#frame']}));
    snap=success(await session.call('headless_act',{snapshot_id:snap.snapshot_id,frame:['#frame'],selector:'#inside',action:'click'}));
    assert.ok(snap.nodes.some(x=>x.text==='Frame done'));
    snap=success(await session.call('headless_snapshot',{selector:'#many',limit:3}));assert.equal(snap.nodes.length,3);assert.equal(snap.has_more,true);
    const next=success(await session.call('headless_snapshot',{selector:'#many',offset:snap.next_offset,limit:3}));assert.equal(next.nodes[0].text,'Row 3');
    await session.page.locator('#many').evaluate(element=>{element.replaceChildren(...Array.from({length:70},(_,i)=>{const p=document.createElement('p');p.id='long-'+i;p.textContent=String(i).padStart(3,'0')+' '+('x'.repeat(290));return p;}));});
    const observed=[];let offset=0;
    do {
      const page=success(await session.call('headless_snapshot',{selector:'#many',offset,limit:100}));
      observed.push(...page.nodes.map(node=>node.text));offset=page.next_offset;
    } while(offset!==null);
    assert.equal(observed.length,70);assert.equal(new Set(observed.map(text=>text.slice(0,3))).size,70);
    await session.page.locator('#many').evaluate(element=>{element.innerHTML='<p id="'+('x'.repeat(15000))+'">Oversized selector</p><p id="retained-row">Retained row</p>';});
    const oversized=success(await session.call('headless_snapshot',{selector:'#many',limit:100}));
    assert.equal(oversized.omitted_oversized_nodes,1);assert.equal(oversized.nodes[0].text,'Retained row');
    await session.page.locator('#many').evaluate(element=>{element.innerHTML='<span></span>'.repeat(12100)+'<p>Past scan cap</p>';});
    const capped=success(await session.call('headless_snapshot',{selector:'#many',limit:100}));
    assert.equal(capped.scan_limit_reached,true);assert.equal(capped.next_offset,null);

    snap=success(await session.call('headless_snapshot',{}));
    await session.page.locator('#foreign').evaluate(element=>element.setAttribute('href','/different-destination?token=PRIVATE-URL-CANARY'));
    assert.equal(data(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#foreign',action:'click'})).error,'STALE_SNAPSHOT');
    snap=success(await session.call('headless_snapshot',{}));assert.equal(JSON.stringify(snap).includes('PRIVATE-URL-CANARY'),false);
    const image=await session.call('headless_screenshot',{});assert.equal(image.isError,false);assert.equal(image.content[1].type,'image');assert.ok(fs.statSync(data(image).path).size>0);
    second=new Session({...env,CLAUDE_HARNESS_RUN_ID:'fixture-other'});let other=success(await second.call('headless_open',{url:origin}));
    assert.equal(other.nodes.find(x=>x.selector==='#name').value,'');
    assert.equal(data(await session.call('headless_open',{url:deniedOrigin})).error,'ORIGIN_DENIED');
    snap=success(await session.call('headless_snapshot',{}));
    await session.page.locator('#go').evaluate(element=>element.textContent='Changed independently');
    assert.equal(data(await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#go',action:'click'})).error,'STALE_SNAPSHOT');
    snap=success(await session.call('headless_snapshot',{}));
    const originalTarget=session.target.bind(session);
    session.context.setDefaultTimeout(100);
    session.target=async args=>{
      const observed=await originalTarget(args);
      await session.page.locator(args.selector).evaluate(element=>element.replaceWith(element.cloneNode(true)));
      return observed;
    };
    const replaced=await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#go',action:'click'});
    assert.equal(replaced.isError,true,'A same-selector replacement must not receive the observed action.');
    session.target=originalTarget;session.context.setDefaultTimeout(8000);
    const redirected=await session.call('headless_open',{url:origin+'/redirect'});assert.equal(redirected.isError,true);assert.equal(deniedHits,0);
    snap=success(await session.call('headless_open',{url:origin}));
    await session.call('headless_act',{snapshot_id:snap.snapshot_id,selector:'#popup',action:'click'});assert.equal(deniedHits,0);
    const context=session.context;await session.close();assert.equal(context.pages().length,0);
    assert.equal(data(await session.call('headless_open',{url:origin})).error,'SESSION_CLOSED');
    other=success(await second.call('headless_snapshot',{}));assert.ok(other.nodes.some(x=>x.text==='Owned browser fixture'));
  } finally {await session.close();await second?.close();await stop(fixture);await stop(denied);fs.rmSync(directory,{recursive:true,force:true});}
});


test('MCP cancellation interrupts pending navigation and closes its owned session',{skip:!live,timeout:30000},async t=>{
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'harness-headless-cancel-'));
  let arrived;
  const requestArrived=new Promise(resolve=>arrived=resolve);
  const fixture=http.createServer((_request,_response)=>arrived());
  const origin=await listen(fixture);
  const child=spawn(process.execPath,[path.join(root,'headless-mcp.mjs')],{env:{...process.env,
    CLAUDE_HARNESS_HEADLESS_ORIGINS:JSON.stringify([origin]),CLAUDE_HARNESS_WORKDIR:directory,
    CLAUDE_HARNESS_ARTIFACT_DIR:directory,CLAUDE_HARNESS_RUN_ID:'fixture-cancel'},stdio:['pipe','pipe','pipe']});
  const observed=observeChild(child);
  let buffer='';const replies=new Map(),waiters=new Map();
  child.stdout.on('data',chunk=>{buffer+=chunk;while(buffer.includes('\n')){const n=buffer.indexOf('\n'),r=JSON.parse(buffer.slice(0,n));buffer=buffer.slice(n+1);replies.set(r.id,r);waiters.get(r.id)?.(r);}});
  const reply=id=>replies.has(id) ? Promise.resolve(replies.get(id)) : new Promise(resolve=>waiters.set(id,resolve));
  const send=value=>child.stdin.write(JSON.stringify(value)+'\n');
  try {
    send({jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'headless_open',arguments:{url:origin}}});
    const describeOpen=result=>{
      if (!result?.result?.isError) return 'browser open completed before fixture request';
      try {return `the open tool failed with ${data(result).error}`;} catch {return 'the open tool failed';}
    };
    // An early tool error is not an early completion: report which one happened.
    const opened=reply(1).then(result=>{throw new Error(`Cancellation fixture request: ${describeOpen(result)}`);});
    await requestArrival(requestArrived,opened,observed,{signal:t.signal,timeoutMs:20000,label:'Cancellation fixture request'});
    send({jsonrpc:'2.0',method:'notifications/cancelled',params:{requestId:1}});
    assert.equal((await childTask(reply(1),observed,{signal:t.signal,timeoutMs:5000,label:'Cancelled open reply'})).result.isError,true);
    send({jsonrpc:'2.0',id:2,method:'tools/call',params:{name:'headless_snapshot',arguments:{}}});
    assert.equal(data((await childTask(reply(2),observed,{signal:t.signal,timeoutMs:5000,label:'Closed session reply'})).result).error,'SESSION_CLOSED');
  } finally {
    try {await stopChild(child,observed);}
    finally {await stop(fixture);fs.rmSync(directory,{recursive:true,force:true});}
  }
});


test('startup cancellation closes a browser acquired after cancellation',{skip:!live,timeout:15000},async()=>{
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'harness-headless-start-cancel-'));
  const session=new Session({CLAUDE_HARNESS_HEADLESS_ORIGINS:'["http://127.0.0.1:1"]',CLAUDE_HARNESS_WORKDIR:directory,CLAUDE_HARNESS_ARTIFACT_DIR:directory,CLAUDE_HARNESS_RUN_ID:'startup-cancel'});
  try {
    const starting=session.start();
    await new Promise(resolve=>setTimeout(resolve,10));
    await session.close();
    await assert.rejects(starting);
    assert.equal(session.browser,null);assert.equal(session.context,null);assert.equal(session.proxy,null);
  } finally {await session.close();fs.rmSync(directory,{recursive:true,force:true});}
});

test('browser startup failure has its own bounded error and leaks no runtime detail',async()=>{
  const directory=fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(),'harness-headless-start-failure-')));
  const runtime=path.join(directory,'playwright');fs.mkdirSync(runtime);
  fs.writeFileSync(path.join(runtime,'package.json'),JSON.stringify({name:'playwright',version:'1.65.0',main:'index.js'}));
  fs.writeFileSync(path.join(runtime,'index.js'),"module.exports={chromium:{launch:async()=>{throw new Error('mock launch failure at https://private.example/?token=PRIVATE-CANARY');}}};\n");
  // runtime() reads the process environment, not the Session environment.
  const previous=process.env.HEADLESS_PLAYWRIGHT_ROOT;
  process.env.HEADLESS_PLAYWRIGHT_ROOT=runtime;
  const session=new Session({CLAUDE_HARNESS_HEADLESS_ORIGINS:'["http://127.0.0.1:1"]',CLAUDE_HARNESS_WORKDIR:directory,CLAUDE_HARNESS_ARTIFACT_DIR:directory,CLAUDE_HARNESS_RUN_ID:'start-failure'});
  try {
    const result=await session.call('headless_open',{url:'http://127.0.0.1:1'});
    assert.equal(result.isError,true);
    assert.equal(data(result).error,'BROWSER_START_FAILED');
    assert.equal(JSON.stringify(result).includes('PRIVATE-CANARY'),false);
    assert.equal(session.browser,null);assert.equal(session.context,null);assert.equal(session.proxy,null);
  } finally {
    await session.close();
    if (previous===undefined) delete process.env.HEADLESS_PLAYWRIGHT_ROOT;
    else process.env.HEADLESS_PLAYWRIGHT_ROOT=previous;
    fs.rmSync(directory,{recursive:true,force:true});
  }
});

test('text budget rejects a further operation before browser startup',async()=>{
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'harness-headless-budget-'));
  const session=new Session({CLAUDE_HARNESS_HEADLESS_ORIGINS:'["http://127.0.0.1:1"]',CLAUDE_HARNESS_WORKDIR:directory,CLAUDE_HARNESS_ARTIFACT_DIR:directory,CLAUDE_HARNESS_RUN_ID:'budget'});
  try {
    session.outputBytes=200*1024;
    assert.equal(data(await session.call('headless_open',{url:'http://127.0.0.1:1'})).error,'OUTPUT_BUDGET');
    assert.equal(session.browser,null);
  } finally {await session.close();fs.rmSync(directory,{recursive:true,force:true});}
});
