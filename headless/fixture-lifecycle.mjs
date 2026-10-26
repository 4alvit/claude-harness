/** Test-only lifecycle helpers. They never launch a process or a browser. */
export function observeChild(child) {
  let finished = false;
  let resolve;
  const exited = new Promise(done => { resolve = done; });
  let resolveError;
  const failed = new Promise(done => { resolveError = done; });
  const finish = result => {
    if (finished) return;
    finished = true;
    child.removeListener('exit', onExit);
    child.removeListener('error', onError);
    resolve(result);
  };
  const onExit = (code, signal) => finish({code, signal});
  const onError = () => {
    resolveError();
    // A kill/send error does not prove that an existing process exited.
    if (child.pid == null) finish({error: true});
  };
  child.once('exit', onExit);
  child.on('error', onError);
  if (child.exitCode != null || child.signalCode != null) {
    finish({code: child.exitCode, signal: child.signalCode});
  }
  return {exited, failed, get finished() { return finished; }};
}

export async function boundedWait(task, {signal, timeoutMs, label}) {
  if (signal?.aborted) {
    // The already-created task may still reject after this wait is aborted.
    Promise.resolve(task).catch(() => {});
    throw new Error(`${label}: test aborted`);
  }
  let timer;
  let abort;
  const stopped = new Promise((_, reject) => {
    abort = () => reject(new Error(`${label}: test aborted`));
    signal?.addEventListener('abort', abort, {once: true});
    timer = setTimeout(() => reject(new Error(`${label}: deadline exceeded`)), timeoutMs);
  });
  try {
    return await Promise.race([task, stopped]);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}

export function childTask(task, observed, options) {
  return boundedWait(Promise.race([
    task,
    observed.failed.then(() => { throw new Error(`${options.label}: child process error`); }),
    observed.exited.then(() => { throw new Error(`${options.label}: child exited before completion`); }),
  ]), options);
}

export function requestArrival(arrived, opening, observed, options) {
  return childTask(Promise.race([
    arrived,
    opening.then(() => { throw new Error(`${options.label}: browser open completed before fixture request`); }),
  ]), observed, options);
}

export async function stopChild(child, observed, {graceMs = 1000} = {}) {
  if (observed.finished) return;
  try {
    if (!child.stdin.destroyed && !child.stdin.writableEnded) child.stdin.end();
  } catch {
    // A broken input stream still leaves a process to terminate.
  }
  for (const signal of [null, 'SIGTERM', 'SIGKILL']) {
    if (observed.finished) return;
    try {
      if (signal) child.kill(signal);
    } catch {
      // Keep waiting for exit and escalate within the same finite budget.
    }
    try {
      await boundedWait(observed.exited, {timeoutMs: graceMs, label: 'Owned child cleanup'});
      return;
    } catch (error) {
      if (signal === 'SIGKILL') throw error;
    }
  }
}
