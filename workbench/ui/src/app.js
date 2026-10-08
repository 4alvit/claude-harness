import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import './style.css';

const $ = (id) => document.getElementById(id);
const state = { projects: [], providers: [], terminals: [], jobs: [], commands: [], csrf_token: '' };
let projectId = null, authenticated = false, refreshing = false, refreshAgain = false;
let activeTerminal = null, socket = null, terminal = null, fitAddon = null, terminalObserver = null;
let reconnectTimer = null, retryCount = 0, terminalGeneration = 0;
let selectedJob = null, jobDetailBusy = false, closeTerminalId = null, jobAttempt = null, signatures = {};
const selectedTerminals = new Map();
const taskEncoder = new TextEncoder();
const TASK_MAX_BYTES = 12000;
const stoppedTerminalStates = new Set(['closed', 'exited', 'failed', 'terminated', 'stopped']);
const runningJobStates = new Set(['queued', 'pending', 'running', 'starting', 'cancelling', 'canceling']);
const completeJobStates = new Set(['completed', 'complete', 'succeeded', 'success', 'process_complete', 'process-complete']);
const statusLabels = { queued: 'Queued', pending: 'Pending', running: 'Running', starting: 'Starting', cancelling: 'Cancelling', canceling: 'Cancelling', completed: 'Needs review', complete: 'Needs review', succeeded: 'Needs review', success: 'Needs review', process_complete: 'Needs review', 'process-complete': 'Needs review', accepted: 'Accepted', failed: 'Failed', error: 'Failed', cancelled: 'Cancelled', canceled: 'Cancelled', timed_out: 'Timed out', timeout: 'Timed out', uncertain: 'Needs inspection' };

function el(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = String(text);
  return element;
}
function icon(name) {
  const element = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  element.setAttribute('class', 'icon'); element.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#i-${name}`); element.append(use); return element;
}
function dot(className = '') { return el('span', `status-dot ${className}`); }
function toast(message, error = false) {
  const element = el('div', `toast${error ? ' error' : ''}`, message);
  $('toast-region').append(element); setTimeout(() => element.remove(), error ? 9000 : 4500);
}
function formError(id, error) { $(id).textContent = error ? String(error.message || error) : ''; $(id).hidden = !error; }
function project() { return state.projects.find((item) => String(item.id) === String(projectId)); }
function projectTerminals() { return state.terminals.filter((item) => String(item.project_id) === String(projectId)); }
function projectJobs() { return state.jobs.filter((item) => String(item.project_id) === String(projectId)); }
function jobStatus(job) { return String(job.status || job.state || 'unknown').toLowerCase(); }
function timestamp(value) {
  if (!value) return null;
  const parsed = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}
function age(value) {
  const time = timestamp(value); if (!time) return '';
  const minutes = Math.max(0, Math.floor((Date.now() - time.getTime()) / 60000));
  return minutes < 1 ? 'just now' : minutes < 60 ? `${minutes}m ago` : minutes < 1440 ? `${Math.floor(minutes / 60)}h ago` : `${Math.floor(minutes / 1440)}d ago`;
}
function providerName(id) { return state.providers.find((item) => String(item.id) === String(id))?.name || String(id || 'Provider'); }
function commandName(id) { return state.commands.find((item) => String(item.id) === String(id))?.name || String(id || 'Terminal'); }
function cooldown(provider) {
  const until = timestamp(provider.cooldown_until);
  return until && until.getTime() > Date.now() ? Math.ceil((until.getTime() - Date.now()) / 1000) : 0;
}
function providerReady(provider) { return provider.available === true && !cooldown(provider); }
function providerDescription(provider) {
  const seconds = cooldown(provider);
  const status = seconds ? `Cooldown · ${seconds < 60 ? `${seconds}s` : `${Math.ceil(seconds / 60)}m`}` : provider.available ? 'Installed' : (provider.status || 'Unavailable');
  return `${status} · ${String(provider.cost_class || 'cost not reported').replaceAll('_', ' ')}`;
}
function changed(key, value) {
  const signature = JSON.stringify(value); if (signatures[key] === signature) return false;
  signatures[key] = signature; return true;
}
async function api(path, options = {}) {
  const controller = new AbortController(); const timeout = setTimeout(() => controller.abort(), 20000);
  try {
    const headers = { Accept: 'application/json', ...options.headers };
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    if (options.method && options.method !== 'GET' && state.csrf_token) headers['X-CSRF-Token'] = state.csrf_token;
    const response = await fetch(path, { credentials: 'same-origin', cache: 'no-store', ...options, headers, signal: controller.signal, body: options.body === undefined ? undefined : JSON.stringify(options.body) });
    const responseText = await response.text();
    let payload; try { payload = JSON.parse(responseText); } catch { payload = { message: responseText.slice(0, 2000) }; }
    if (!response.ok) {
      const reason = payload.error?.message || payload.error || payload.detail || payload.message || `Request failed (${response.status}).`;
      const error = new Error(typeof reason === 'string' ? reason : JSON.stringify(reason)); error.status = response.status;
      if (response.status === 401 && path !== '/api/login') showLogin(authenticated ? 'Your session expired. Enter your access token to reconnect.' : '');
      throw error;
    }
    return payload;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('The host did not respond in time. The action may still have reached it. Refresh before trying again.');
    if (error instanceof TypeError) throw new Error('Cannot reach the host. Check your connection; an action may still have reached it.');
    throw error;
  } finally { clearTimeout(timeout); }
}
function connectionHealth(connected) {
  $('host-dot').className = `status-dot ${connected ? 'live' : 'amber'}`;
  $('host-status').textContent = connected ? 'Connected to host' : 'Host disconnected';
  $('connection-banner').hidden = connected;
  if (!connected) $('connection-banner').textContent = 'Connection interrupted. Reconnecting to the host; existing sessions may still be running.';
}
function showLogin(message = '') {
  authenticated = false; disposeTerminal(); $('app').hidden = true; $('boot-screen').hidden = true; $('login-screen').hidden = false;
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  formError('login-error', message); setTimeout(() => $('login-token').focus(), 0);
}
async function refreshState() {
  if (refreshing) { refreshAgain = true; return; } refreshing = true;
  try {
    const data = await api('/api/state');
    for (const key of ['projects', 'providers', 'terminals', 'jobs', 'commands']) state[key] = Array.isArray(data[key]) ? data[key] : [];
    state.csrf_token = data.csrf_token || ''; state.version = data.version || ''; authenticated = true;
    $('app').hidden = false; $('boot-screen').hidden = true; $('login-screen').hidden = true; connectionHealth(true);
    if (!project()) { projectId = state.projects[0]?.id ?? null; signatures = {}; }
    render(); if ($('job-detail-dialog').open && selectedJob) refreshJobDetail();
  } catch (error) {
    if (error.status !== 401) {
      connectionHealth(false);
      if (!authenticated) { showLogin(); formError('login-error', `${error.message} You can enter your token and try again.`); }
    }
  } finally { refreshing = false; if (refreshAgain) { refreshAgain = false; queueMicrotask(refreshState); } }
}
function render() {
  const current = project(), terminals = projectTerminals(), jobs = projectJobs(), name = current?.name || 'No workspace configured';
  $('project-name').textContent = name; $('breadcrumb-project').textContent = name;
  $('project-path').querySelector('span').textContent = current?.path || 'Add an allowed workspace in the host configuration.';
  $('project-path').disabled = !current?.path;
  $('isolation-badge').textContent = current ? String(current.isolation || 'host directory').replaceAll('_', ' ').replaceAll('-', ' ') : '';
  $('isolation-badge').hidden = !current;
  $('app-version').textContent = state.version ? `v${String(state.version).replace(/^v/, '')}` : '';
  for (const id of ['new-terminal', 'terminal-add', 'terminal-empty-start']) $(id).disabled = !current || !state.commands.length;
  for (const id of ['new-job', 'job-add']) $(id).disabled = !current;
  for (const id of ['new-project', 'sidebar-new-project']) $(id).disabled = !state.projects.length;
  for (const id of ['terminal-count', 'mobile-terminal-count']) $(id).textContent = terminals.length;
  for (const id of ['job-count', 'mobile-job-count']) $(id).textContent = jobs.length;
  const activeJobs = jobs.filter((item) => runningJobStates.has(jobStatus(item))).length;
  $('workspace-totals').textContent = `${terminals.length} terminal${terminals.length === 1 ? '' : 's'} · ${activeJobs} active job${activeJobs === 1 ? '' : 's'}`;
  document.title = current ? `${name} · Harness Workbench` : 'Harness Workbench';
  renderProjects(); renderProviders(); renderTerminals(); renderJobs();
}
function renderProjects() {
  if (!changed('projects', [projectId, state.projects, state.terminals.map((item) => item.project_id)])) return;
  const elements = state.projects.map((item) => {
    const button = el('button', `project-item${String(item.id) === String(projectId) ? ' selected' : ''}`);
    button.type = 'button'; button.title = item.path || item.name;
    button.setAttribute('aria-current', String(item.id) === String(projectId) ? 'page' : 'false');
    button.append(icon(String(item.isolation).includes('worktree') ? 'branch' : 'folder'), el('span', 'project-item-name', item.name));
    const count = state.terminals.filter((session) => String(session.project_id) === String(item.id)).length;
    if (count) button.append(el('span', 'session-number', count));
    button.addEventListener('click', () => { projectId = item.id; setSidebar(false); render(); }); return button;
  });
  if (!elements.length) elements.push(el('p', 'provider-note', 'No workspaces configured. Add one on the host.'));
  $('project-list').replaceChildren(...elements);
}
function renderProviders() {
  $('provider-count').textContent = state.providers.filter(providerReady).length;
  if (!changed('providers', state.providers.map((item) => [item.id, item.name, providerDescription(item)]))) return;
  const elements = state.providers.map((provider) => {
    const row = el('div', 'provider-row'); row.title = providerDescription(provider);
    const copy = el('div', 'provider-copy'); copy.append(el('div', 'provider-name', provider.name), el('div', 'provider-detail', providerDescription(provider)));
    row.append(el('div', 'provider-monogram', String(provider.name || provider.id).slice(0, 1).toUpperCase()), copy, dot(providerReady(provider) ? '' : cooldown(provider) ? 'amber' : 'muted')); return row;
  });
  if (!elements.length) elements.push(el('p', 'provider-note', 'No providers configured.'));
  $('provider-list').replaceChildren(...elements); if ($('job-dialog').open) updateProviderOptions();
}
function renderTerminals() {
  const terminals = projectTerminals(); let selectedId = selectedTerminals.get(String(projectId));
  if (!terminals.some((item) => String(item.id) === String(selectedId))) { selectedId = terminals[0]?.id ?? null; selectedTerminals.set(String(projectId), selectedId); }
  if (changed('terminals', [projectId, selectedId, terminals, state.commands])) {
    $('terminal-tabs').replaceChildren(...terminals.map((item, index) => {
      const active = String(item.id) === String(selectedId), tab = el('div', `terminal-tab${active ? ' active' : ''}`), button = el('button', 'terminal-tab-button');
      button.type = 'button'; button.setAttribute('role', 'tab'); button.setAttribute('aria-selected', String(active)); button.setAttribute('aria-controls', 'terminal-mount');
      button.append(dot(stoppedTerminalStates.has(item.state) ? 'muted' : ''), el('span', '', `${commandName(item.command_id)} ${index + 1}`));
      button.addEventListener('click', () => { selectedTerminals.set(String(projectId), item.id); renderTerminals(); });
      const close = el('button', 'icon-button'); close.type = 'button'; close.title = 'End host session'; close.setAttribute('aria-label', `End ${commandName(item.command_id)} session ${index + 1}`); close.append(icon('close'));
      close.addEventListener('click', () => { closeTerminalId = item.id; formError('close-terminal-error', ''); $('close-terminal-dialog').showModal(); });
      tab.append(button, close); return tab;
    }));
  }
  if (String(activeTerminal?.id ?? '') !== String(selectedId ?? '')) {
    disposeTerminal(); activeTerminal = terminals.find((item) => String(item.id) === String(selectedId)) || null; if (activeTerminal) createTerminal();
  } else if (activeTerminal) activeTerminal = terminals.find((item) => String(item.id) === String(selectedId)) || activeTerminal;
  $('terminal-empty').hidden = !!activeTerminal; $('terminal-mount').hidden = !activeTerminal; $('terminal-actions').hidden = !activeTerminal; $('terminal-keyboard').hidden = !activeTerminal;
  if (!activeTerminal) { setTerminalStatus('No active session', 'muted'); $('terminal-dimensions').textContent = ''; }
  else if (stoppedTerminalStates.has(activeTerminal.state)) { setTerminalStatus('Session ended', 'muted'); clearTimeout(reconnectTimer); socket?.close(); }
}
function statusBadge(status) {
  const badge = el('span', `job-status ${status.replace(/[^a-z0-9-]/g, '-')}`); badge.append(dot(), document.createTextNode(statusLabels[status] || status.replaceAll('_', ' '))); return badge;
}
function renderJobs() {
  const jobs = projectJobs().slice().sort((a, b) => (timestamp(b.created_at)?.getTime() || 0) - (timestamp(a.created_at)?.getTime() || 0));
  if (!changed('jobs', [projectId, jobs, Math.floor(Date.now() / 60000), state.providers.map((item) => [item.id, item.name])])) return;
  const elements = jobs.map((job) => {
    const status = jobStatus(job), card = el('button', 'job-card'), head = el('div', 'job-card-head'), footer = el('div', 'job-card-foot');
    card.type = 'button'; head.append(statusBadge(status), el('span', 'job-age', age(job.created_at))); footer.append(el('span', '', providerName(job.provider_id)), icon('arrow'));
    card.append(head, el('p', 'job-task', job.task || 'Untitled task'), footer); card.setAttribute('aria-label', `${statusLabels[status] || status}: ${job.task || 'Untitled task'}`);
    card.addEventListener('click', () => openJob(job)); return card;
  });
  if (!elements.length) {
    const empty = el('div', 'jobs-empty'), button = el('button', 'text-button', 'Start your first job'); button.append(icon('arrow')); button.disabled = !project(); button.addEventListener('click', openJobForm);
    empty.append(icon('bolt'), el('h3', '', 'A little help goes a long way.'), el('p', '', 'Hand off a focused task to an available provider. Review the output here.'), button); elements.push(empty);
  }
  $('job-list').replaceChildren(...elements);
}
function setTerminalStatus(message, kind = '') { $('terminal-status').textContent = message; $('terminal-dot').className = `status-dot ${kind}`; }
function fitTerminal() {
  if (!terminal || !fitAddon || !$('terminal-mount').getBoundingClientRect().width) return;
  try { fitAddon.fit(); $('terminal-dimensions').textContent = `${terminal.cols} × ${terminal.rows}`;
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'resize', cols: terminal.cols, rows: terminal.rows }));
  } catch { /* A hidden mobile panel is fit when it becomes visible. */ }
}
function disposeTerminal() {
  terminalGeneration += 1; clearTimeout(reconnectTimer); reconnectTimer = null; socket?.close(); socket = null;
  terminalObserver?.disconnect(); terminalObserver = null; terminal?.dispose(); terminal = null; fitAddon = null; activeTerminal = null; retryCount = 0;
  $('terminal-mount').replaceChildren(); $('terminal-overlay').hidden = true;
}
function createTerminal() {
  $('terminal-mount').hidden = false;
  terminal = new Terminal({ cursorBlink: true, fontSize: window.matchMedia('(max-width: 640px)').matches ? 11 : 12, fontFamily: '"SFMono-Regular", Consolas, "Liberation Mono", monospace', lineHeight: 1.25, scrollback: 5000, convertEol: false, allowProposedApi: false, allowTransparency: false,
    theme: { background: '#141819', foreground: '#c9d8d0', cursor: '#86cfbc', cursorAccent: '#141819', selectionBackground: '#385b4d', black: '#26332d', red: '#df8d86', green: '#94c9a2', yellow: '#d8c08c', blue: '#8cb4d3', magenta: '#bd9bc8', cyan: '#88c7bf', white: '#d1dbd5', brightBlack: '#667b6f', brightRed: '#f3a59f', brightGreen: '#b6e4bd', brightYellow: '#e8d5a8', brightBlue: '#b3d4ed', brightMagenta: '#d8b8e3', brightCyan: '#aae5dc', brightWhite: '#edf4ee' } });
  fitAddon = new FitAddon(); terminal.loadAddon(fitAddon); terminal.open($('terminal-mount'));
  terminal.onData((data) => sendInput(data, false));
  terminal.onResize(({ cols, rows }) => { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'resize', cols, rows })); });
  terminalObserver = new ResizeObserver(() => requestAnimationFrame(fitTerminal)); terminalObserver.observe($('terminal-mount')); requestAnimationFrame(fitTerminal); connectTerminal();
}
function connectTerminal() {
  if (!terminal || !activeTerminal || !authenticated) return;
  if (stoppedTerminalStates.has(activeTerminal.state)) { setTerminalStatus('Session ended', 'muted'); return; }
  if (!navigator.onLine) { setTerminalStatus('Offline · waiting to reconnect', 'amber'); return; }
  clearTimeout(reconnectTimer); const generation = ++terminalGeneration; socket?.close(); terminal.reset();
  setTerminalStatus(retryCount ? 'Reconnecting…' : 'Connecting…', 'amber');
  $('terminal-overlay').textContent = retryCount ? 'Reconnecting to the persistent host session…' : 'Connecting to your terminal…'; $('terminal-overlay').hidden = false;
  const url = new URL(`/api/terminals/${encodeURIComponent(activeTerminal.id)}/ws`, window.location.href); url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'; url.searchParams.set('csrf', state.csrf_token);
  const connection = new WebSocket(url); connection.binaryType = 'arraybuffer'; socket = connection;
  connection.addEventListener('open', () => { if (generation !== terminalGeneration) return; retryCount = 0; setTerminalStatus('Connected · host session', 'live'); $('terminal-overlay').hidden = true; fitTerminal(); terminal.focus(); });
  connection.addEventListener('message', (event) => {
    if (generation !== terminalGeneration || !terminal) return;
    if (event.data instanceof ArrayBuffer) { terminal.write(new Uint8Array(event.data)); return; }
    if (typeof event.data !== 'string') return;
    try {
      const message = JSON.parse(event.data);
      if (message.type === 'status') { const status = message.state || message.status;
        if (stoppedTerminalStates.has(status)) { activeTerminal.state = status; setTerminalStatus(message.message || 'Session ended', 'muted'); $('terminal-overlay').hidden = true; }
        else if (status || message.message) setTerminalStatus(message.message || status, status === 'error' ? 'red' : 'live'); return;
      }
      if (message.type === 'output' && typeof message.data === 'string') { terminal.write(message.data); return; }
      if (message.type === 'error') { setTerminalStatus(message.message || 'Terminal error', 'red'); return; }
    } catch { /* Non-JSON text frames are terminal output. */ }
    terminal.write(event.data);
  });
  connection.addEventListener('close', (event) => {
    if (generation !== terminalGeneration || !activeTerminal) return;
    if (stoppedTerminalStates.has(activeTerminal.state)) { setTerminalStatus('Session ended', 'muted'); $('terminal-overlay').hidden = true; return; }
    setTerminalStatus('Disconnected · retrying', 'amber'); $('terminal-overlay').textContent = 'Connection interrupted. Your session may still be running on the host.'; $('terminal-overlay').hidden = false;
    if ([1008, 4401, 4403].includes(event.code)) refreshState(); retryCount += 1; reconnectTimer = setTimeout(connectTerminal, Math.min(30000, 1000 * 2 ** Math.min(retryCount - 1, 5)));
  });
  connection.addEventListener('error', () => { if (generation === terminalGeneration) setTerminalStatus('Connection unavailable', 'amber'); });
}
function sendInput(data, focus = true) {
  if (!socket || socket.readyState !== WebSocket.OPEN) { if (focus) toast('The terminal is disconnected. Reconnect before sending input.', true); return false; }
  let chunk = '';
  for (const character of data) {
    if (chunk.length + character.length > 4096) { socket.send(JSON.stringify({ type: 'input', data: chunk })); chunk = ''; }
    chunk += character;
  }
  if (chunk) socket.send(JSON.stringify({ type: 'input', data: chunk }));
  if (focus) terminal?.focus(); return true;
}
function options(items, label) { return items.map((item) => { const option = el('option', '', label(item)); option.value = item.id; return option; }); }
function openTerminalForm() {
  if (!project()) return; $('terminal-command').replaceChildren(...options(state.commands, (command) => command.name || command.id));
  $('terminal-submit').disabled = !state.commands.length; $('terminal-project-label').textContent = project().name; formError('terminal-form-error', ''); $('terminal-dialog').showModal();
}
function updateProviderOptions() {
  const prior = $('job-provider').value;
  $('job-provider').replaceChildren(...state.providers.map((provider) => { const option = el('option', '', `${provider.name} — ${providerDescription(provider)}`); option.value = provider.id; option.disabled = !providerReady(provider); return option; }));
  $('job-provider').value = state.providers.some((item) => String(item.id) === prior && providerReady(item)) ? prior : String(state.providers.find(providerReady)?.id || '');
  $('job-submit').disabled = $('job-form').dataset.submitting === 'true' || !state.providers.some(providerReady); updateProviderNote();
}
function updateProviderNote() {
  const provider = state.providers.find((item) => String(item.id) === $('job-provider').value);
  $('job-provider-note').textContent = provider ? providerDescription(provider) : 'No provider is currently available. Check the host configuration or wait for a cooldown.';
}
function updateTaskCount() {
  const bytes = taskEncoder.encode($('job-task').value).byteLength;
  const tooLong = bytes > TASK_MAX_BYTES;
  $('task-count').textContent = `${bytes.toLocaleString()} / 12,000 bytes`;
  $('task-count').classList.toggle('over-limit', tooLong);
  $('job-task').setCustomValidity(tooLong ? 'Task must be at most 12,000 UTF-8 bytes. Shorten the task to continue.' : '');
  $('job-task').setAttribute('aria-invalid', String(tooLong));
  return bytes;
}
function openJobForm() { if (!project()) return; updateProviderOptions(); updateTaskCount(); $('job-project-label').textContent = project().name; formError('job-form-error', ''); $('job-dialog').showModal(); }
function openProjectForm() { setSidebar(false); $('project-source').replaceChildren(...options(state.projects, (item) => item.name)); $('project-source').value = String(projectId); formError('project-form-error', ''); $('project-dialog').showModal(); }
function openJob(job) { selectedJob = job.id; formError('job-detail-error', ''); renderJobDetail(job); $('job-detail-dialog').showModal(); refreshJobDetail(); }
async function refreshJobDetail() {
  if (jobDetailBusy || !selectedJob) return; const id = selectedJob; jobDetailBusy = true;
  try { const payload = await api(`/api/jobs/${encodeURIComponent(id)}`); if (selectedJob === id && $('job-detail-dialog').open) renderJobDetail(payload.job || payload); }
  catch (error) { if (selectedJob === id) formError('job-detail-error', error); } finally { jobDetailBusy = false; }
}
function renderJobDetail(job) {
  const status = jobStatus(job), meta = [statusBadge(status), el('span', '', providerName(job.provider_id)), el('span', '', timestamp(job.created_at)?.toLocaleString() || '')];
  if (job.exit_code !== undefined && job.exit_code !== null) meta.push(el('span', '', `Exit code ${job.exit_code}`));
  $('job-detail-meta').replaceChildren(...meta); $('job-detail-task').textContent = job.task || '';
  let output = job.output;
  if (output === undefined && (job.stdout !== undefined || job.stderr !== undefined)) output = [job.stdout, job.stderr].filter(Boolean).join('\n');
  if (output === undefined && job.result !== undefined) output = typeof job.result === 'string' ? job.result : JSON.stringify(job.result, null, 2);
  if (output !== undefined && typeof output !== 'string') output = JSON.stringify(output, null, 2);
  $('job-detail-output').textContent = output || (runningJobStates.has(status) ? 'Waiting for output…' : 'No output was returned.'); $('job-output-copy').disabled = !output;
  $('job-cancel').hidden = !runningJobStates.has(status); $('job-cancel').disabled = ['cancelling', 'canceling'].includes(status); $('job-accept').hidden = !completeJobStates.has(status); $('job-resolve').hidden = status !== 'uncertain';
  const truncated = job.output_truncated || job.truncated || job.stdout_truncated || job.stderr_truncated;
  const limitSeconds = Number(job.timeout_seconds) || 600;
  const limit = limitSeconds % 60 === 0 ? `${limitSeconds / 60} minute` : `${limitSeconds} second`;
  const note = status === 'accepted' ? 'You marked this result as reviewed and accepted.' : completeJobStates.has(status) ? 'The process completed. Review the task and output before accepting the result.' : runningJobStates.has(status) ? `This job has a ${limit} limit. You can close this view while it runs.` : 'Review the output and any error before starting another job.';
  $('job-detail-note').textContent = `${note}${truncated ? ' Output is truncated to the host’s display limit.' : ''}`;
  formError('job-detail-error', ['failed', 'error', 'timed_out', 'timeout', 'uncertain'].includes(status) ? (job.error || job.reason) : '');
}
async function copyText(text, success) {
  if (!text) { toast('Select some terminal text to copy.'); return; }
  try { await navigator.clipboard.writeText(text); toast(success || 'Copied to clipboard.'); }
  catch { toast('Clipboard access was blocked. Use your browser’s copy command on the selected text.', true); }
}
function setSidebar(open) { $('sidebar').classList.toggle('open', open); $('sidebar-scrim').hidden = !open; $('menu-button').setAttribute('aria-expanded', String(open)); }
function setMobileView(view) { $('workspace-grid').dataset.mobileView = view; $('mobile-terminal-tab').setAttribute('aria-selected', String(view === 'terminal')); $('mobile-jobs-tab').setAttribute('aria-selected', String(view === 'jobs')); if (view === 'terminal') requestAnimationFrame(fitTerminal); }
function actionForm(id, errorId, action) {
  $(id).addEventListener('submit', async (event) => { event.preventDefault(); const submit = $(id).querySelector('[type=submit]'); if (submit.disabled) return; submit.disabled = true; $(id).dataset.submitting = 'true'; formError(errorId, '');
    try { await action(); } catch (error) { formError(errorId, error); } finally { $(id).dataset.submitting = 'false'; submit.disabled = id === 'job-form' ? !state.providers.some(providerReady) : false; }
  });
}
actionForm('login-form', 'login-error', async () => { await api('/api/login', { method: 'POST', body: { token: $('login-token').value.trim() } }); $('login-token').value = ''; signatures = {}; await refreshState(); });
actionForm('terminal-form', 'terminal-form-error', async () => {
  const payload = await api('/api/terminals', { method: 'POST', body: { project_id: projectId, command_id: $('terminal-command').value } }); selectedTerminals.set(String(projectId), (payload.terminal || payload).id);
  $('terminal-dialog').close(); setMobileView('terminal'); await refreshState(); toast('Terminal started on the host.');
});
actionForm('job-form', 'job-form-error', async () => {
  const bytes = updateTaskCount();
  if (bytes > TASK_MAX_BYTES) throw new Error('Task must be at most 12,000 UTF-8 bytes. Shorten the task to continue.');
  const task = $('job-task').value.trim(); if (!task) throw new Error('Describe the task before starting a job.');
  const providerId = $('job-provider').value, provider = state.providers.find((item) => String(item.id) === providerId); if (!provider || !providerReady(provider)) throw new Error('Choose an available provider.');
  const signature = JSON.stringify([projectId, providerId, task]); if (!jobAttempt || jobAttempt.signature !== signature) jobAttempt = { signature, key: crypto.randomUUID() };
  await api('/api/jobs', { method: 'POST', body: { project_id: projectId, provider_id: providerId, task, timeout_seconds: 600, idempotency_key: jobAttempt.key } });
  jobAttempt = null; $('job-task').value = ''; updateTaskCount(); $('job-dialog').close(); setMobileView('jobs'); await refreshState(); toast('Job submitted. Review its result when the process completes.');
});
actionForm('project-form', 'project-form-error', async () => {
  const payload = await api('/api/projects', { method: 'POST', body: { source_id: $('project-source').value, name: $('project-label').value.trim() } }); projectId = (payload.project || payload).id;
  $('project-label').value = ''; $('project-dialog').close(); await refreshState(); toast('Worktree created. Its commands still use host permissions.');
});
actionForm('close-terminal-form', 'close-terminal-error', async () => { await api(`/api/terminals/${encodeURIComponent(closeTerminalId)}`, { method: 'DELETE' }); $('close-terminal-dialog').close(); await refreshState(); toast('Host terminal session ended.'); });
for (const id of ['new-terminal', 'terminal-add', 'terminal-empty-start']) $(id).addEventListener('click', openTerminalForm);
for (const id of ['new-job', 'job-add']) $(id).addEventListener('click', openJobForm);
for (const id of ['new-project', 'sidebar-new-project']) $(id).addEventListener('click', openProjectForm);
for (const button of document.querySelectorAll('[data-close]')) button.addEventListener('click', () => $(button.dataset.close).close());
$('job-provider').addEventListener('change', updateProviderNote);
$('job-task').addEventListener('input', updateTaskCount);
$('project-path').addEventListener('click', () => copyText(project()?.path, 'Workspace path copied.'));
$('menu-button').addEventListener('click', () => setSidebar(!$('sidebar').classList.contains('open'))); $('sidebar-scrim').addEventListener('click', () => setSidebar(false));
$('mobile-terminal-tab').addEventListener('click', () => setMobileView('terminal')); $('mobile-jobs-tab').addEventListener('click', () => setMobileView('jobs'));
$('terminal-copy').addEventListener('click', () => copyText(terminal?.getSelection()));
$('terminal-paste').addEventListener('click', async () => {
  if (socket?.readyState !== WebSocket.OPEN) { toast('Reconnect the terminal before pasting.', true); return; }
  try { const text = await navigator.clipboard.readText(); if (text) { terminal?.paste(text); terminal?.focus(); } else toast('Your clipboard is empty.'); }
  catch { toast('Clipboard access was blocked. Focus the terminal and use your browser’s paste command.', true); }
});
$('terminal-interrupt').addEventListener('click', () => sendInput('\u0003')); $('terminal-reconnect').addEventListener('click', () => { retryCount = 0; connectTerminal(); });
for (const button of $('terminal-keyboard').querySelectorAll('button')) button.addEventListener('click', () => sendInput(button.dataset.key.replace(/\\u001b/g, '\u001b').replace(/\\u0003/g, '\u0003').replace(/\\u0004/g, '\u0004').replace(/\\t/g, '\t')));
$('job-output-copy').addEventListener('click', () => copyText($('job-detail-output').textContent, 'Job output copied.'));
for (const action of ['cancel', 'accept']) $(`job-${action}`).addEventListener('click', async () => {
  const button = $(`job-${action}`); button.disabled = true; formError('job-detail-error', '');
  try { await api(`/api/jobs/${encodeURIComponent(selectedJob)}/${action}`, { method: 'POST', body: {} }); await refreshJobDetail(); await refreshState(); toast(action === 'accept' ? 'Result marked as reviewed and accepted.' : 'Cancellation requested.'); }
  catch (error) { formError('job-detail-error', error); } finally { button.disabled = false; }
});
$('job-resolve').addEventListener('click', () => { $('resolve-note').value = ''; formError('resolve-form-error', ''); $('resolve-dialog').showModal(); });
actionForm('resolve-form', 'resolve-form-error', async () => {
  const note = $('resolve-note').value.trim();
  if (note.length < 10) throw new Error('Record at least 10 characters describing your inspection.');
  await api(`/api/jobs/${encodeURIComponent(selectedJob)}/resolve`, { method: 'POST', body: { note } });
  $('resolve-dialog').close(); await refreshJobDetail(); await refreshState(); toast('Inspection recorded. The workspace queue is released.');
});
$('job-detail-dialog').addEventListener('close', () => { selectedJob = null; });
window.addEventListener('online', () => { refreshState(); if (terminal && socket?.readyState !== WebSocket.OPEN) connectTerminal(); });
window.addEventListener('offline', () => { connectionHealth(false); setTerminalStatus('Offline · waiting to reconnect', 'amber'); });
window.addEventListener('pageshow', (event) => { if (event.persisted) { refreshState(); if (terminal) connectTerminal(); } });
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && authenticated) { refreshState(); if (terminal && socket?.readyState !== WebSocket.OPEN) connectTerminal(); fitTerminal(); } });
window.visualViewport?.addEventListener('resize', fitTerminal); window.addEventListener('resize', fitTerminal);
document.addEventListener('keydown', (event) => { if (event.key === 'Escape') setSidebar(false); });
setInterval(() => { if (authenticated && document.visibilityState === 'visible') refreshState(); }, 3000);
refreshState();
