import {test} from 'node:test';
import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {observeChild,boundedWait,childTask,requestArrival,stopChild} from './fixture-lifecycle.mjs';

const pending = () => new Promise(() => {});
const options = signal => ({signal, timeoutMs:100, label:'Mock fixture'});
class FakeChild extends EventEmitter {
  pid=42; exitCode=null; signalCode=null; signals=[]; ends=0;
  constructor({onEnd, exitOnSignal}={}) {
    super();
    this.exitOnSignal=exitOnSignal;
    this.stdin={destroyed:false,writableEnded:false,end:()=>{
      this.ends++;this.stdin.writableEnded=true;onEnd?.(this);
    }};
  }
  exit(code=0,signal=null) {this.exitCode=code;this.signalCode=signal;this.emit('exit',code,signal);}
  kill(signal) {this.signals.push(signal);if(signal===this.exitOnSignal)this.exit(null,signal);return true;}
}

test('fixture arrival succeeds without waiting for the deliberately pending navigation',async()=>{
  const observed=observeChild(new FakeChild());
  await requestArrival(Promise.resolve('arrived'),pending(),observed,options());
});

test('an early browser-open error fails before waiting indefinitely for fixture traffic',async()=>{
  const observed=observeChild(new FakeChild());
  await assert.rejects(requestArrival(pending(),Promise.resolve({result:{isError:true}}),observed,options()),/browser open completed before fixture request/);
});

test('child exit before fixture traffic rejects the pending wait',async()=>{
  const child=new FakeChild();const observed=observeChild(child);
  const result=requestArrival(pending(),pending(),observed,options());
  child.exit(1);
  await assert.rejects(result,/child exited before completion/);
});

test('spawn error also rejects the pending wait without an exit event',async()=>{
  const child=new FakeChild();child.pid=undefined;const observed=observeChild(child);
  const result=childTask(pending(),observed,options());
  child.emit('error',new Error('mock spawn failure'));
  await assert.rejects(result,/child process error/);
  assert.equal(observed.finished,true);
});

test('test abort releases an in-flight fixture wait',async()=>{
  const abort=new AbortController();const observed=observeChild(new FakeChild());
  const result=requestArrival(pending(),pending(),observed,options(abort.signal));
  abort.abort();
  await assert.rejects(result,/test aborted/);
});

test('already-aborted context cannot accept even an already-resolved result',async()=>{
  const abort=new AbortController();abort.abort();
  await assert.rejects(boundedWait(Promise.resolve('late'),options(abort.signal)),/test aborted/);
});

test('a missing reply has a finite independent wait',async()=>{
  await assert.rejects(childTask(pending(),observeChild(new FakeChild()),{...options(),timeoutMs:2}),/deadline exceeded/);
});

test('cleanup recognizes a child that exited before observation',async()=>{
  const child=new FakeChild();child.exit(0);
  await stopChild(child,observeChild(child),{graceMs:2});
  assert.equal(child.ends,0);assert.deepEqual(child.signals,[]);
});

test('cleanup subscribes before stdin EOF can trigger synchronous exit',async()=>{
  const child=new FakeChild({onEnd:child=>child.exit(0)});
  await stopChild(child,observeChild(child),{graceMs:2});
  assert.equal(child.ends,1);assert.deepEqual(child.signals,[]);
});

test('cleanup escalates only the owned child and stops once it exits',async()=>{
  const child=new FakeChild({exitOnSignal:'SIGTERM'});
  await stopChild(child,observeChild(child),{graceMs:2});
  assert.deepEqual(child.signals,['SIGTERM']);
});

test('cleanup has a final forced termination stage',async()=>{
  const child=new FakeChild({exitOnSignal:'SIGKILL'});
  await stopChild(child,observeChild(child),{graceMs:2});
  assert.deepEqual(child.signals,['SIGTERM','SIGKILL']);
});

test('cleanup fails explicitly when even forced termination has no exit confirmation',async()=>{
  const child=new FakeChild();
  await assert.rejects(stopChild(child,observeChild(child),{graceMs:2}),/Owned child cleanup: deadline exceeded/);
  assert.deepEqual(child.signals,['SIGTERM','SIGKILL']);
});


test('a live-child error aborts work without treating the process as exited',async()=>{
  const child=new FakeChild({exitOnSignal:'SIGKILL'});const observed=observeChild(child);
  const result=childTask(pending(),observed,options());
  child.emit('error',new Error('mock kill failure'));
  await assert.rejects(result,/child process error/);
  assert.equal(observed.finished,false);
  await stopChild(child,observed,{graceMs:2});
  assert.deepEqual(child.signals,['SIGTERM','SIGKILL']);
  assert.equal(observed.finished,true);
  assert.equal(child.listenerCount('exit'),0);
  assert.equal(child.listenerCount('error'),0);
});

test('repeated kill errors cannot substitute for an exit confirmation',async()=>{
  const child=new FakeChild();const observed=observeChild(child);
  child.kill=signal=>{child.signals.push(signal);child.emit('error',new Error('mock kill failure'));return false;};
  await assert.rejects(stopChild(child,observed,{graceMs:2}),/Owned child cleanup: deadline exceeded/);
  assert.equal(observed.finished,false);
  assert.deepEqual(child.signals,['SIGTERM','SIGKILL']);
  child.exit(1);
});

test('synchronous stream and signal errors still require bounded exit confirmation',async()=>{
  const child=new FakeChild();const observed=observeChild(child);
  child.stdin.end=()=>{throw new Error('mock broken input');};
  child.kill=signal=>{child.signals.push(signal);if(signal==='SIGKILL')child.exit(null,signal);else throw new Error('mock kill failure');};
  await stopChild(child,observed,{graceMs:2});
  assert.equal(observed.finished,true);
  assert.deepEqual(child.signals,['SIGTERM','SIGKILL']);
});


test('already-aborted child work still observes a later child-exit rejection',async()=>{
  const abort=new AbortController();abort.abort();
  const child=new FakeChild();const observed=observeChild(child);
  await assert.rejects(childTask(pending(),observed,options(abort.signal)),/test aborted/);
  child.exit(1);
  await new Promise(resolve=>setImmediate(resolve));
});

test('already-aborted child work still observes a later child-error rejection',async()=>{
  const abort=new AbortController();abort.abort();
  const child=new FakeChild();const observed=observeChild(child);
  await assert.rejects(childTask(pending(),observed,options(abort.signal)),/test aborted/);
  child.emit('error',new Error('mock child error'));
  await new Promise(resolve=>setImmediate(resolve));
  child.exit(1);
});
