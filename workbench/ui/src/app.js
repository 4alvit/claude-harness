import { t, getLocale, initializeLanguage, onLocaleChange } from './i18n.js';
import { stateRefreshDelay } from './polling.js';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import './style.css';

let initialTicket = new URLSearchParams(location.hash.slice(1)).get('connect');
if (initialTicket !== null) history.replaceState(null, '', location.pathname + location.search);
await initializeLanguage();

const $ = (id) => document.getElementById(id);
const state = { projects: [], providers: [], terminals: [], jobs: [], commands: [], plans: [], captains: [], environments: [], environment_capability: {}, captain_pool: {}, csrf_token: '' };
let projectId = null, authenticated = false, refreshing = false, refreshAgain = false;
let lastSnapshotAt = null, snapshotConnected = false;
let activeTerminal = null, socket = null, terminal = null, fitAddon = null, terminalObserver = null;
let reconnectTimer = null, retryCount = 0, terminalGeneration = 0;
let terminalStatusPresentation = null, terminalOverlayMessage = '';
let jobPanel = null, jobPanelLoad = null, jobOpenGeneration = 0, closeTerminalId = null, jobAttempt = null, signatures = {};
let comparisonPanel = null, comparisonLoad = null, jobOrigin = null;
let selectedPlan = null, planGeneration = 0, planDetailBusy = false, planActionBusy = false, planAttempt = null, planFormProject = null, environmentFormProject = null, environmentAttempt = null;
let prRepairAttempts = [], prRepairNotice = '', prRepairLoading = false, prRepairLoadedAt = 0;
let prRepairDetail = null, prRepairDetailGeneration = 0, prRepairDetailTask = null;
let selectedCaptain = null, captainGeneration = 0, captainDetailBusy = false, captainActionBusy = false, captainAttempt = null, captainFormProject = null, renderedCaptain = null;
let fileEnvironmentId = null;
let attentionPage = 0, attentionProject = null;
let authGeneration = 0, accessGeneration = 0, accessData = null, accessLoading = false, accessActionBusy = false, accessConfirmation = null;
let stateRefreshTimer = null, stateRefreshFailures = 0, pageActive = true, departingNavigation = null;
const pendingStateReads = new Set();
let hostObservationGeneration = 0, hostConnected = false;
const environmentActions = new Set();
const selectedTerminals = new Map();
const taskEncoder = new TextEncoder();
const TASK_MAX_BYTES = 12000;
const OBJECTIVE_MAX_BYTES = 4096;
const CAPTAIN_GOAL_MAX_BYTES = 8192;
const CAPTAIN_CRITERIA_MAX_BYTES = 2048;
const stoppedTerminalStates = new Set(['closed', 'exited', 'failed', 'terminated', 'stopped']);
const runningJobStates = new Set(['queued', 'pending', 'running', 'starting', 'cancelling', 'canceling']);
const completeJobStates = new Set(['completed', 'complete', 'succeeded', 'success', 'process_complete', 'process-complete']);
const statusLabels = { queued: 'Queued', pending: 'Pending', running: 'Running', starting: 'Starting', cancelling: 'Cancelling', canceling: 'Cancelling', completed: 'Needs review', complete: 'Needs review', succeeded: 'Needs review', success: 'Needs review', process_complete: 'Needs review', 'process-complete': 'Needs review', accepted: 'Accepted', failed: 'Failed', error: 'Failed', cancelled: 'Cancelled', canceled: 'Cancelled', timed_out: 'Timed out', timeout: 'Timed out', uncertain: 'Needs inspection' };
Object.assign(statusLabels, { planning: 'Planning', ready: 'Ready to run', needs_review: 'Needs review', blocked: 'Blocked', creating: 'Creating', stopped: 'Stopped', missing: 'Missing' });
Object.assign(statusLabels, { dispatching: 'Dispatching', done: 'Done', ready_for_review: 'Ready for review', needs_host: 'Needs host', halted: 'Halted' });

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
function projectPlans() { return state.plans.filter((item) => String(item.project_id) === String(projectId)); }
function projectCaptains() { return state.captains.filter((item) => String(item.project_id) === String(projectId)); }
function projectById(id) { return state.projects.find((item) => String(item.id) === String(id)); }
function projectType(item = project()) { return item?.environment_id || item?.isolation === 'virtual-machine' ? 'vm' : 'host'; }
function projectReady(item = project()) { return !!item && (projectType(item) === 'host' || state.environments.some((environment) => String(environment.id) === String(item.environment_id || item.id) && environment.status === 'running' && environment.provisioned === true)); }
function allowedForProject(item, target = project()) { return item.project_types ? item.project_types.includes(projectType(target)) : projectType(target) === 'host'; }
function projectProviders(target = project()) { return state.providers.filter((item) => allowedForProject(item, target)); }
function projectCommands(target = project()) { return state.commands.filter((item) => allowedForProject(item, target)); }
function jobStatus(job) { return String(job.status || job.state || 'unknown').toLowerCase(); }
function timestamp(value) {
  if (!value) return null;
  const parsed = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}
function age(value) {
  const time = timestamp(value); if (!time) return '';
  const minutes = Math.max(0, Math.floor((Date.now() - time.getTime()) / 60000));
  return minutes < 1 ? t('just now') : minutes < 60 ? t("{count}m ago", { count: minutes }) : minutes < 1440 ? t("{count}h ago", { count: Math.floor(minutes / 60) }) : t("{count}d ago", { count: Math.floor(minutes / 1440) });
}
function duration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return '';
  const minutes = Math.floor(seconds / 60);
  return minutes < 1 ? t("<1m") : minutes < 60 ? t("{count}m", { count: minutes }) : t("{hours}h {minutes}m", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}
function jobObservation(job) {
  const observation = job.observation || {}, status = jobStatus(job), active = runningJobStates.has(status);
  const start = timestamp(job.started_at || (['queued', 'pending'].includes(status) ? job.created_at : null));
  const end = timestamp(job.finished_at), elapsed = duration(observation.elapsed_seconds ?? (start && (end || active) ? ((end?.getTime() || Date.now()) - start.getTime()) / 1000 : null));
  const parts = elapsed ? [t("{duration} {state}", { duration: elapsed, state: ['queued', 'pending'].includes(status) ? t('waiting') : t('elapsed') })] : [];
  if (active && Number.isFinite(observation.quiet_seconds)) parts.push(t("No output observed for {duration}", { duration: duration(observation.quiet_seconds) }));
  else if (observation.last_output_at) parts.push(t("Last output {age}", { age: age(observation.last_output_at) }));
  else parts.push(observation.output_bytes === 0 ? t('No output observed') : t('Output timing unavailable'));
  const fallback = completeJobStates.has(status) ? t('Process completed. Result awaits acceptance.') : status === 'uncertain' ? t('Execution needs inspection.') : status === 'accepted' ? t('Result explicitly accepted.') : t(statusLabels[status] || status);
  return { reason: observation.reason || job.reason || fallback, timing: parts.join(' · ') };
}
function attentionItems() {
  const items = [], managedJobs = new Set();
  for (const plan of state.plans) if (['planning', 'ready', 'running', 'needs_review', 'accepted'].includes(plan.status)) {
    if (plan.planner_job_id) managedJobs.add(plan.planner_job_id);
    for (const step of planSteps(plan)) if (step.job_id) managedJobs.add(step.job_id);
  }
  for (const [kind, rows] of [['job', state.jobs], ['plan', state.plans]]) for (const item of rows) {
    const status = jobStatus(item);
    if (kind === 'job' && (item.resolved_at || item.error_code === 'operator_resolved' || item.attention_acknowledged_at)) continue;
    if (kind === 'job' && completeJobStates.has(status) && managedJobs.has(item.id)) continue;
    const priority = ['uncertain', 'blocked'].includes(status) ? 0 : ['failed', 'error', 'timed_out', 'timeout'].includes(status) ? 1 : completeJobStates.has(status) || status === 'needs_review' ? 2 : kind === 'plan' && status === 'ready' ? 3 : -1;
    if (priority >= 0) items.push({ kind, item, status, priority, key: `${kind}:${item.id || item.plan_id}` });
  }
  return items.sort((a, b) => a.priority - b.priority || (timestamp(b.item.created_at)?.getTime() || 0) - (timestamp(a.item.created_at)?.getTime() || 0) || a.key.localeCompare(b.key));
}
function replaceCards(container, elements) {
  const key = container.contains(document.activeElement) ? document.activeElement.dataset.cardKey : null;
  container.replaceChildren(...elements);
  if (key) elements.find((item) => item.dataset.cardKey === key)?.focus({ preventScroll: true });
}
function renderAttention(items) {
  const currentOnly = $('attention-project-filter').value === 'current';
  if (currentOnly && attentionProject !== projectId) attentionPage = 0;
  attentionProject = projectId;
  const filtered = currentOnly ? items.filter(({ item }) => String(item.project_id) === String(projectId)) : items;
  $('attention-count').textContent = filtered.length;
  const active = (currentOnly ? projectJobs() : state.jobs).filter((job) => runningJobStates.has(jobStatus(job))).length;
  $('attention-overview').textContent = currentOnly ? t("Current workspace · Active jobs: {jobs}", { jobs: active }) : t("All workspaces · Active jobs: {jobs} · Workspaces: {workspaces}", { jobs: active, workspaces: state.projects.length });
  const empty = String(items.length === 0), center = $('attention-center');
  if (center.dataset.empty !== empty) center.open = empty === 'false';
  center.dataset.empty = empty;
  attentionPage = Math.min(attentionPage, Math.max(0, Math.ceil(filtered.length / 12) - 1));
  const offset = attentionPage * 12, visible = filtered.slice(offset, offset + 12);
  $('attention-range').textContent = filtered.length ? t("{first}–{last} of {total}", { first: offset + 1, last: Math.min(offset + 12, filtered.length), total: filtered.length }) : t('No items need attention');
  $('attention-prev').disabled = attentionPage === 0;
  $('attention-next').disabled = offset + 12 >= filtered.length;
  const rows = visible.map((entry) => {
    const { kind, item } = entry, observation = kind === 'job' ? jobObservation(item) : {
      reason: item.reason || ({ ready: t('Review the proposed steps before starting.'), needs_review: t('Completed steps await your review and acceptance.'), blocked: t('Inspect the blocked plan and its jobs.') })[entry.status] || t('Inspect the plan details.'), timing: age(item.created_at)
    };
    return { ...entry, ...observation, title: kind === 'job' ? jobCardTitle(item) : item.title || item.objective || t('Plan'), project: projectById(item.project_id)?.name || t('Unavailable workspace'), provider: providerName(item.provider_id || item.planner_provider_id) };
  });
  if (!changed('attention', [currentOnly, attentionPage, rows.map(({ item, ...display }) => display)])) return;
  const cards = rows.map((row) => {
    const button = el('button', 'attention-item'), heading = el('span', 'attention-item-heading');
    button.type = 'button'; button.dataset.attentionKey = row.key; button.dataset.cardKey = row.key;
    heading.append(statusBadge(row.status), el('span', 'attention-item-project', `${row.project} · ${row.provider}`));
    button.append(heading, el('span', 'attention-item-title', `${row.kind === 'job' ? t('Job') : t('Plan')}: ${row.title}`), el('span', 'attention-item-reason', row.reason), el('span', 'attention-item-timing', row.timing));
    button.addEventListener('click', () => {
      const target = projectById(row.item.project_id);
      if (target) { projectId = target.id; setSidebar(false); if (row.kind === 'job') setMobileView('jobs'); render(); }
      if (row.kind === 'job') void openJob(row.item); else openPlan(row.item);
    }); return button;
  });
  if (!cards.length) cards.push(el('p', 'attention-empty', currentOnly ? t('This workspace has no jobs or plans awaiting action.') : t('No jobs or plans awaiting action across your workspaces.')));
  replaceCards($('attention-list'), cards);
}
function providerName(id) { return state.providers.find((item) => String(item.id) === String(id))?.name || String(id || t('Provider')); }
function commandName(id) { return state.commands.find((item) => String(item.id) === String(id))?.name || String(id || t('Terminal')); }
function cooldown(provider) {
  const until = timestamp(provider.cooldown_until);
  return until && until.getTime() > Date.now() ? Math.ceil((until.getTime() - Date.now()) / 1000) : 0;
}
function providerReady(provider) { return provider.available === true && !cooldown(provider); }
function providerDescription(provider) {
  const seconds = cooldown(provider);
  const status = seconds ? t("Cooldown · {seconds}s", { seconds }) : provider.available ? (provider.project_types?.includes('vm') ? t('Guest route configured') : t('Installed')) : (provider.status || t('Unavailable'));
  return `${status} · ${String(provider.cost_class || t('cost not reported')).replaceAll('_', ' ')}`;
}
function changed(key, value) {
  const signature = JSON.stringify(value); if (signatures[key] === signature) return false;
  signatures[key] = signature; return true;
}
async function api(path, options = {}) {
  const generation = authGeneration, { responseType, ...requestOptions } = options;
  const stateRead = path === '/api/state' && (options.method || 'GET').toUpperCase() === 'GET';
  if (stateRead && !pageActive) throw new DOMException('Page is leaving', 'AbortError');
  const controller = new AbortController();
  if (stateRead) pendingStateReads.add(controller);
  const timeout = setTimeout(() => controller.abort(), 20000);
  try {
    const headers = { Accept: 'application/json', ...options.headers };
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    if (options.method && options.method !== 'GET' && state.csrf_token) headers['X-CSRF-Token'] = state.csrf_token;
    const response = await fetch(path, { credentials: 'same-origin', cache: 'no-store', ...requestOptions, headers, signal: controller.signal, body: options.body === undefined ? undefined : JSON.stringify(options.body) });
    if (response.ok && responseType === 'blob') return await response.blob();
    const responseText = await response.text();
    let payload; try { payload = JSON.parse(responseText); } catch { payload = { message: responseText.slice(0, 2000) }; }
    if (!response.ok) {
      const reason = payload.error?.message || payload.error || payload.detail || payload.message || t("Request failed ({status}).", { status: response.status });
      const error = new Error(typeof reason === 'string' ? reason : JSON.stringify(reason)); error.status = response.status;
      if (response.status === 401 && generation === authGeneration && path !== '/api/login') showLogin(authenticated ? t('Your session expired. Enter your access token to reconnect.') : '');
      throw error;
    }
    return payload;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error(t('The host did not respond in time. The action may still have reached it. Refresh before trying again.'));
    if (error instanceof TypeError) throw new Error(t('Cannot reach the host. Check your connection; an action may still have reached it.'));
    throw error;
  } finally { clearTimeout(timeout); pendingStateReads.delete(controller); }
}
function connectionHealth(connected) {
  hostConnected = connected;
  snapshotConnected = connected;
  const offline = !connected && navigator.onLine === false;
  $('host-dot').className = `status-dot ${connected ? 'live' : 'amber'}`;
  $('host-status').textContent = connected ? t('Connected to host') : offline ? t('Browser offline') : t('Refresh unavailable');
  $('connection-banner').hidden = connected;
  if (!connected) $('connection-banner').textContent = offline ? t('Browser offline. Displayed observations may be outdated; jobs and terminal sessions may still be running on the host.') : t('Could not refresh observations. Retrying; displayed data may be outdated. Existing jobs and terminal sessions may still be running.');
  $('snapshot-status').dataset.state = connected ? 'current' : lastSnapshotAt ? 'stale' : 'unavailable';
  const observed = $('snapshot-time');
  observed.textContent = lastSnapshotAt ? t("Last refreshed {time}", { time: lastSnapshotAt.toLocaleString(getLocale(), { timeZoneName: 'short' }) }) : t('No successful refresh yet.');
  if (lastSnapshotAt) observed.dateTime = lastSnapshotAt.toISOString(); else observed.removeAttribute('datetime');
}
function showLogin(message = '') {
  clearTimeout(stateRefreshTimer);
  authGeneration++; jobOpenGeneration++; jobPanel?.close(); comparisonPanel?.close(); jobOrigin = null; state.csrf_token = ''; accessData = null;
  resetPlanView(); resetCaptainView(); resetPrRepairView();
  lastSnapshotAt = null; snapshotConnected = false;
  connectionHealth(false);
  authenticated = false; disposeTerminal(); $('app').hidden = true; $('boot-screen').hidden = true; $('login-screen').hidden = false;
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  formError('login-error', message); setTimeout(() => $('login-token').focus(), 0);
}
async function refreshState() {
  clearTimeout(stateRefreshTimer);
  if (!pageActive) return;
  if (refreshing) { refreshAgain = true; return; } refreshing = true;
  const generation = authGeneration, observationGeneration = hostObservationGeneration;
  try {
    const data = await api('/api/state');
    if (generation !== authGeneration || observationGeneration !== hostObservationGeneration) return;
    const next = workspaceSnapshot(data), previous = { ...state }, previousProject = projectId, wasAuthenticated = authenticated;
    const previousTerminals = new Map(selectedTerminals), previousAttention = [attentionPage, attentionProject, $('attention-center').open];
    Object.assign(state, next); authenticated = true;
    try {
      if (!project()) { projectId = state.projects[0]?.id ?? null; signatures = {}; }
      render();
    } catch (error) {
      Object.assign(state, previous); projectId = previousProject; authenticated = wasAuthenticated;
      selectedTerminals.clear(); for (const [id, terminalId] of previousTerminals) selectedTerminals.set(id, terminalId);
      [attentionPage, attentionProject] = previousAttention; signatures = {};
      render(); $('attention-center').open = previousAttention[2];
      throw error;
    }
    stateRefreshFailures = 0;
    lastSnapshotAt = new Date();
    $('app').hidden = false; $('boot-screen').hidden = true; $('login-screen').hidden = true; connectionHealth(true);
    jobPanel?.refresh();
    void refreshPrRepair();
    if ($('plan-detail-dialog').open && selectedPlan) void refreshPlanDetail();
    if ($('captain-detail-dialog').open && selectedCaptain) void refreshCaptainDetail();
  } catch (error) {
    if (generation !== authGeneration || observationGeneration !== hostObservationGeneration) return;
    stateRefreshFailures++;
    if (error.status !== 401) {
      jobPanel?.markUnavailable();
      connectionHealth(false);
      if (!authenticated) { showLogin(); formError('login-error', t("{error} You can enter your token and try again.", { error: error.message })); }
    }
  } finally {
    refreshing = false;
    if (refreshAgain) { refreshAgain = false; queueMicrotask(refreshState); }
    else scheduleStateRefresh();
  }
}
function scheduleStateRefresh() {
  clearTimeout(stateRefreshTimer);
  if (!pageActive) return;
  const delay = stateRefreshDelay({ authenticated, visible: document.visibilityState === 'visible',
    failures: stateRefreshFailures, inspecting: $('job-detail-dialog').open || $('plan-detail-dialog').open || $('captain-detail-dialog').open || $('pr-repair-dialog').open, state });
  if (delay !== null) stateRefreshTimer = setTimeout(refreshState, delay);
}
function workspaceSnapshot(data) {
  const record = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
  const records = (value) => Array.isArray(value) && value.every(record);
  const collections = ['projects', 'providers', 'terminals', 'jobs', 'commands', 'plans', 'captains', 'environments'];
  if (!record(data) || collections.some((key) => !records(data[key])) || typeof data.csrf_token !== 'string' || !data.csrf_token
    || [...data.providers, ...data.commands].some((row) => row.project_types != null && !Array.isArray(row.project_types))
    || data.plans.some((row) => typeof row.status !== 'string' || (row.steps != null && !records(row.steps)))) {
    throw new Error(t('The host returned an incomplete workspace snapshot.'));
  }
  return { ...Object.fromEntries(collections.map((key) => [key, data[key]])), csrf_token: data.csrf_token,
    version: data.version || '', environment_capability: record(data.environment_capability) ? data.environment_capability : {},
    captain_pool: record(data.captain_pool) ? data.captain_pool : {},
    pr_repair: record(data.pr_repair) ? { configured: data.pr_repair.configured === true } : { configured: false } };
}
function render() {
  const current = project(), terminals = projectTerminals(), jobs = projectJobs(), name = current?.name || t('No workspace configured');
  $('project-name').textContent = name; $('breadcrumb-project').textContent = name;
  $('project-path').querySelector('span').textContent = current?.guest_path || current?.path || t('Add an allowed workspace in the host configuration.');
  $('project-path').disabled = !current?.path && !current?.guest_path;
  $('isolation-badge').textContent = current ? String(current.isolation || t('host directory')).replaceAll('_', ' ').replaceAll('-', ' ') : '';
  $('isolation-badge').hidden = !current;
  $('app-version').textContent = state.version ? `v${String(state.version).replace(/^v/, '')}` : '';
  for (const id of ['new-terminal', 'terminal-add', 'terminal-empty-start']) $(id).disabled = !projectReady() || !projectCommands().length;
  for (const id of ['new-job', 'job-add']) $(id).disabled = !projectReady();
  for (const id of ['new-project', 'sidebar-new-project']) $(id).disabled = !state.projects.some((item) => projectType(item) === 'host');
  $('new-plan').disabled = !projectReady() || !projectProviders().some(providerReady);
  $('new-captain').disabled = !projectReady() || projectType() === 'vm' || state.captain_pool?.available !== true;
  $('compare-results').disabled = !current;
  $('new-environment').disabled = !current || projectType() === 'vm' || state.environment_capability.available === false;
  const hostNotice = document.querySelector('.host-notice span');
  hostNotice.replaceChildren(el('strong', '', projectType() === 'vm' ? t('Linux virtual machine. ') : t('Local host workspace. ')), document.createTextNode(projectType() === 'vm' ? t('Commands run inside the guest. The host home directory and credentials are not mounted.') : t('A worktree separates files, not permissions. Commands are not sandboxed.')));
  for (const id of ['terminal-count', 'mobile-terminal-count']) $(id).textContent = terminals.length;
  for (const id of ['job-count', 'mobile-job-count']) $(id).textContent = jobs.length;
  const activeJobs = jobs.filter((item) => runningJobStates.has(jobStatus(item))).length;
  $('workspace-totals').textContent = t("Terminals: {terminals} · Active jobs: {jobs}", { terminals: terminals.length, jobs: activeJobs });
  document.title = current ? `${name} · Harness Workbench` : 'Harness Workbench';
  const attention = attentionItems();
  renderProjects(attention); renderAttention(attention); renderProviders(); renderJobs(); renderPrRepair(); renderPlans(); renderCaptains(); renderEnvironments();
  // Reconcile live terminal connections only after the data-driven renderers succeed.
  renderTerminals();
}
function renderProjects(attention) {
  if (!changed('projects', [projectId, state.projects, state.terminals.map((item) => item.project_id), attention.map(({ key, item }) => [key, item.project_id])])) return;
  const elements = state.projects.map((item) => {
    const button = el('button', `project-item${String(item.id) === String(projectId) ? ' selected' : ''}`);
    button.type = 'button'; button.dataset.cardKey = String(item.id); button.title = item.path || item.name;
    button.setAttribute('aria-current', String(item.id) === String(projectId) ? 'page' : 'false');
    button.append(icon(projectType(item) === 'vm' ? 'shield' : String(item.isolation).includes('worktree') ? 'branch' : 'folder'), el('span', 'project-item-name', item.name));
    const count = state.terminals.filter((session) => String(session.project_id) === String(item.id)).length;
    if (count) { const sessions = el('span', 'session-number', count); sessions.title = t("Terminal sessions: {count}", { count }); button.append(sessions); }
    const needsAttention = attention.filter(({ item: entry }) => String(entry.project_id) === String(item.id)).length;
    if (needsAttention) { const badge = el('span', 'project-attention-count', needsAttention); badge.title = t("Items needing attention: {count}", { count: needsAttention }); badge.setAttribute('aria-label', badge.title); button.append(badge); }
    button.addEventListener('click', () => { projectId = item.id; setSidebar(false); render(); }); return button;
  });
  if (!elements.length) elements.push(el('p', 'provider-note', t('No workspaces configured. Add one on the host.')));
  replaceCards($('project-list'), elements);
}
function renderProviders() {
  const providers = projectProviders();
  $('provider-count').textContent = providers.filter(providerReady).length;
  if (!changed('providers', [projectId, providers.map((item) => [item.id, item.name, providerDescription(item)])])) return;
  const elements = providers.map((provider) => {
    const row = el('div', 'provider-row'); row.title = providerDescription(provider);
    const copy = el('div', 'provider-copy'); copy.append(el('div', 'provider-name', provider.name), el('div', 'provider-detail', providerDescription(provider)));
    row.append(el('div', 'provider-monogram', String(provider.name || provider.id).slice(0, 1).toUpperCase()), copy, dot(providerReady(provider) ? '' : cooldown(provider) ? 'amber' : 'muted')); return row;
  });
  if (!elements.length) elements.push(el('p', 'provider-note', t('No providers configured.')));
  $('provider-list').replaceChildren(...elements); if ($('job-dialog').open) updateProviderOptions();
  if ($('plan-dialog').open) updatePlanProviders();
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
      const close = el('button', 'icon-button'); close.type = 'button'; close.title = t('End host session'); close.setAttribute('aria-label', t("End {command} session {number}", { command: commandName(item.command_id), number: index + 1 })); close.append(icon('close'));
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
function statusBadge(status, label) {
  const badge = el('span', `job-status ${status.replace(/[^a-z0-9-]/g, '-')}`); badge.append(dot(), document.createTextNode(label || t(statusLabels[status] || status).replaceAll('_', ' '))); return badge;
}
function jobCardTitle(job) {
  for (const plan of state.plans) {
    if (plan.planner_job_id === job.id) return t("Plan proposal: {title}", { title: plan.title || t('Preparing steps') });
    const step = planSteps(plan).find((item) => item.job_id === job.id);
    if (step) return step.title || step.id;
  }
  return job.task || t('Untitled task');
}
function renderJobs() {
  const jobs = projectJobs().slice().sort((a, b) => (timestamp(b.created_at)?.getTime() || 0) - (timestamp(a.created_at)?.getTime() || 0));
  if (!changed('jobs', [projectId, projectReady(), jobs.map((job) => [job.id, jobStatus(job), jobCardTitle(job), age(job.created_at), jobObservation(job), providerName(job.provider_id)])])) return;
  const elements = jobs.map((job) => {
    const status = jobStatus(job), card = el('button', 'job-card'), head = el('div', 'job-card-head'), footer = el('div', 'job-card-foot');
    card.type = 'button'; card.dataset.cardKey = job.id; head.append(statusBadge(status), el('span', 'job-age', age(job.created_at))); footer.append(el('span', '', providerName(job.provider_id)), icon('arrow'));
    const title = jobCardTitle(job), observation = jobObservation(job);
    card.append(head, el('p', 'job-task', title), el('p', 'job-observation-reason', observation.reason), el('p', 'job-observation-timing', observation.timing), footer); card.setAttribute('aria-label', `${t(statusLabels[status] || status)}: ${title}`);
    card.addEventListener('click', () => openJob(job)); return card;
  });
  if (!elements.length) {
    const empty = el('div', 'jobs-empty'), button = el('button', 'text-button', t('New job')); button.append(icon('arrow')); button.disabled = !projectReady(); button.addEventListener('click', openJobForm);
    empty.append(icon('bolt'), el('h3', '', t('No jobs in this view')), el('p', '', t('There are no jobs for this workspace in the current snapshot. Older history may be omitted.')), button); elements.push(empty);
  }
  replaceCards($('job-list'), elements);
}
function planSteps(plan) { return Array.isArray(plan.steps) ? plan.steps : []; }
function planProgress(plan) {
  const steps = planSteps(plan), completed = steps.filter((step) => ['completed', 'accepted'].includes(step.status)).length;
  return { total: steps.length, completed };
}
function prRepairUrl(attempt) {
  const repository = String(attempt?.repository || ''), number = attempt?.pull_request;
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repository) || !Number.isInteger(number) || number < 1) return null;
  return `https://github.com/${repository}/pull/${number}`;
}
function decodePrRepairBase64(value) {
  if (typeof value !== 'string' || !value) return '';
  try {
    const binary = atob(value);
    if (binary.length > 4 * 1024 * 1024) return '';
    const bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index++) bytes[index] = binary.charCodeAt(index);
    return new TextDecoder('utf-8', { fatal: false }).decode(bytes);
  } catch { return ''; }
}
function resetPrRepairView() {
  prRepairDetailGeneration++; prRepairDetail = null; prRepairDetailTask = null;
  prRepairAttempts = []; prRepairNotice = ''; prRepairLoading = false; prRepairLoadedAt = 0;
  if ($('pr-repair-dialog').open) $('pr-repair-dialog').close();
  $('pr-repair-dialog').replaceChildren();
  const panel = $('pr-repair-panel');
  panel.hidden = true; panel.replaceChildren();
}
function renderPrRepair() {
  const panel = $('pr-repair-panel');
  const configured = state.pr_repair?.configured === true;
  if (!configured) {
    if (prRepairAttempts.length || prRepairNotice || prRepairLoadedAt || prRepairDetail || $('pr-repair-dialog').open || panel.childElementCount) resetPrRepairView();
    delete signatures.prRepair; panel.hidden = true;
    return;
  }
  const focused = panel.contains(document.activeElement) ? document.activeElement : null;
  const focusKey = focused?.id === 'pr-repair-refresh' ? 'refresh' : focused?.dataset?.cardKey || null;
  const loadingPlaceholder = !prRepairAttempts.length && (prRepairLoading || (!prRepairLoadedAt && !prRepairNotice));
  if (!changed('prRepair', [prRepairAttempts, prRepairNotice, prRepairLoading, loadingPlaceholder, Boolean(prRepairLoadedAt)])) return;
  panel.hidden = false;
  const count = el('span', 'count-badge', prRepairAttempts.length); count.id = 'pr-repair-count';
  const title = el('h2'); title.id = 'pr-repair-heading'; title.append(document.createTextNode(t('PR repair runs') + ' '), count);
  const headingCopy = el('div'); headingCopy.append(title, el('p', '', t('PR repair attempts from the private controller. Session transcripts are untrusted and are not acceptance evidence.')));
  const refresh = el('button', 'button secondary'); refresh.type = 'button'; refresh.id = 'pr-repair-refresh'; refresh.append(icon('refresh'), document.createTextNode(t('Refresh')));
  refresh.addEventListener('click', () => { refresh.focus({ preventScroll: true }); void refreshPrRepair(true); });
  const heading = el('div', 'workflow-heading'); heading.append(headingCopy, refresh);
  const notice = prRepairNotice ? el('p', 'field-help pr-repair-panel-notice', prRepairNotice) : null;
  const list = el('div', 'plan-list'); list.id = 'pr-repair-list';
  if (!prRepairAttempts.length) {
    if (loadingPlaceholder) list.append(el('p', 'workflow-empty', t('Loading PR repair sessions…')));
    else if (!prRepairNotice) list.append(el('p', 'workflow-empty', t('No PR repair attempts recorded yet.')));
  } else {
    for (const attempt of prRepairAttempts) {
      const card = el('button', 'plan-card'); card.type = 'button'; card.dataset.cardKey = String(attempt?.task_id || '');
      const head = el('div', 'job-card-head');
      const name = el('h3', '', `${String(attempt?.repository || '')} #${String(attempt?.pull_request ?? '')}`);
      const status = String(attempt?.status || attempt?.session?.outcome?.status || 'unknown');
      head.append(name, statusBadge(status.replaceAll('_', '-'), status.replaceAll('_', ' ')));
      card.append(head, el('p', 'plan-summary', t('Attempt {number}', { number: attempt?.attempt ?? '—' })));
      const timing = timestamp(attempt?.updated_at);
      if (timing) card.append(el('p', 'plan-summary', timing.toLocaleString(getLocale(), { timeZoneName: 'short' })));
      const session = attempt?.session;
      if (session?.available) {
        const omitted = (Array.isArray(session.runs) ? session.runs : []).reduce((total, run) => total + (Number(run?.omitted_bytes) || 0), 0);
        const size = t('{retained} of {limit} bytes retained', { retained: Number(session.retained_bytes || 0).toLocaleString(getLocale()), limit: Number(session.raw_byte_limit || 0).toLocaleString(getLocale()) });
        card.append(el('p', 'plan-summary', session.truncated ? `${size} · ${t('Truncated: {bytes} bytes omitted.', { bytes: omitted.toLocaleString(getLocale()) })}` : size));
      } else {
        card.append(el('p', 'plan-summary', t('No session transcript is retained for this attempt.')));
      }
      card.append(el('span', 'text-button', t('Open session')));
      card.addEventListener('click', () => void openPrRepairSession(attempt));
      list.append(card);
    }
  }
  const children = [heading];
  if (notice) children.push(notice);
  if (prRepairAttempts.length || !prRepairNotice) children.push(list);
  panel.replaceChildren(...children);
  if (focusKey) {
    const target = focusKey === 'refresh' ? panel.querySelector('#pr-repair-refresh')
      : [...panel.querySelectorAll('[data-card-key]')].find((node) => node.dataset.cardKey === focusKey);
    target?.focus({ preventScroll: true });
  }
}
async function refreshPrRepair(force = false) {
  if (!state.pr_repair?.configured || !authenticated || !pageActive) { renderPrRepair(); return; }
  if (!force && (prRepairLoading || Date.now() - prRepairLoadedAt < 10000)) return;
  if (prRepairLoading) return;
  const generation = authGeneration;
  prRepairLoading = true; renderPrRepair();
  try {
    const payload = await api('/api/pr-repair/attempts');
    if (generation !== authGeneration || !authenticated) return;
    const attempts = Array.isArray(payload.attempts) ? payload.attempts : [];
    const notice = typeof payload.notice === 'string' ? payload.notice : '';
    if (!notice || attempts.length) prRepairAttempts = attempts;
    prRepairNotice = notice;
    prRepairLoadedAt = Date.now();
  } catch (error) {
    if (generation !== authGeneration) return;
    prRepairNotice = t('PR repair session feed is unavailable.');
    prRepairLoadedAt = Date.now();
  } finally {
    if (generation === authGeneration) {
      prRepairLoading = false;
      renderPrRepair();
    }
  }
}
function renderPrRepairDialog(attempt, session, loading, errorMessage = '') {
  const dialog = $('pr-repair-dialog');
  const headerCopy = el('div');
  const heading = el('h2'); heading.id = 'pr-repair-dialog-heading'; heading.textContent = t('Untrusted PR repair session');
  headerCopy.append(el('p', 'eyebrow', t('PR repair runs')), heading);
  const close = el('button', 'icon-button'); close.type = 'button'; close.setAttribute('aria-label', t('Close')); close.append(icon('close')); close.addEventListener('click', () => dialog.close());
  const header = el('div', 'dialog-header'); header.append(headerCopy, close);
  const notice = el('p', 'field-help pr-repair-notice', t('Untrusted session transcripts. Private data; not acceptance evidence.'));
  const meta = el('div', 'job-detail-meta');
  meta.append(el('span', '', `${String(attempt?.repository || '')} #${String(attempt?.pull_request ?? '')}`), el('span', '', t('Attempt {number}', { number: attempt?.attempt ?? '—' })));
  if (attempt?.status) meta.append(statusBadge(String(attempt.status).replaceAll('_', '-'), String(attempt.status).replaceAll('_', ' ')));
  const link = prRepairUrl(attempt);
  const children = [header, notice, meta];
  if (link) {
    const anchor = el('a', 'pr-repair-link', t('View pull request')); anchor.href = link; anchor.target = '_blank'; anchor.rel = 'noopener noreferrer';
    children.push(el('p', 'field-help')); children[children.length - 1].append(anchor);
  }
  if (loading) children.push(el('p', 'field-help', t('Loading PR repair session…')));
  if (errorMessage) { const error = el('p', 'form-error', errorMessage); error.setAttribute('role', 'alert'); children.push(error); }
  if (session && typeof session === 'object') {
    const runs = Array.isArray(session.runs) ? session.runs : [];
    children.push(el('p', 'field-help', t('{retained} of {limit} bytes retained', { retained: Number(session.retained_bytes || 0).toLocaleString(getLocale()), limit: Number(session.raw_byte_limit || 0).toLocaleString(getLocale()) })));
    if (!runs.length) children.push(el('p', 'field-help', t('No session transcript is retained for this attempt.')));
    for (const run of runs) {
      const item = el('section', 'plan-step');
      const runHead = el('div', 'pr-repair-run-head');
      runHead.append(el('h3', '', t('Run {role}, round {round}, {bytes} bytes', { role: String(run?.role || ''), round: run?.round ?? '', bytes: Number(run?.original_bytes || 0).toLocaleString(getLocale()) })));
      const runStatus = String(run?.status || 'unknown'); runHead.append(statusBadge(runStatus, runStatus.replaceAll('_', ' ')));
      item.append(runHead, el('p', 'field-help', String(run?.run_id || '')));
      if (runStatus === 'retained') {
        let transcript = decodePrRepairBase64(run?.head_base64);
        if (run?.truncated === true) transcript += `\n\n${t('Truncated: {bytes} bytes omitted.', { bytes: Number(run?.omitted_bytes || 0).toLocaleString(getLocale()) })}\n\n`;
        transcript += decodePrRepairBase64(run?.tail_base64);
        item.append(el('pre', 'job-detail-output', transcript));
      } else if (runStatus === 'scan_limit') {
        item.append(el('p', 'field-help', t('Truncated: {bytes} bytes omitted.', { bytes: Number(run?.original_bytes || 0).toLocaleString(getLocale()) })));
      }
      children.push(item);
    }
  }
  const actions = el('div', 'dialog-actions'); const closeBottom = el('button', 'button secondary', t('Close')); closeBottom.type = 'button'; closeBottom.addEventListener('click', () => dialog.close()); actions.append(closeBottom); children.push(actions);
  dialog.replaceChildren(...children);
}
async function openPrRepairSession(attempt) {
  const taskId = String(attempt?.task_id || '');
  if (!/^[0-9a-f]{32}$/.test(taskId)) return;
  const generation = ++prRepairDetailGeneration, auth = authGeneration;
  prRepairDetailTask = taskId; prRepairDetail = attempt;
  renderPrRepairDialog(attempt, null, true);
  const dialog = $('pr-repair-dialog'); if (!dialog.open) dialog.showModal();
  scheduleStateRefresh();
  try {
    const payload = await api(`/api/pr-repair/attempts/${encodeURIComponent(taskId)}/session`);
    if (generation !== prRepairDetailGeneration || auth !== authGeneration || !dialog.open) return;
    prRepairDetail = payload.attempt || attempt;
    renderPrRepairDialog(prRepairDetail, payload.session, false);
  } catch (error) {
    if (generation !== prRepairDetailGeneration || auth !== authGeneration || !dialog.open) return;
    renderPrRepairDialog(attempt, null, false, t('PR repair session is unavailable.'));
  }
}
function renderPlans() {
  const plans = projectPlans().slice().sort((a, b) => (timestamp(b.created_at)?.getTime() || 0) - (timestamp(a.created_at)?.getTime() || 0));
  $('plan-count').textContent = plans.length;
  if (!changed('plans', [projectId, plans, Math.floor(Date.now() / 60000)])) return;
  const cards = plans.map((plan) => {
    const card = el('button', 'plan-card'), head = el('div', 'job-card-head'), footer = el('div', 'job-card-foot'), progress = planProgress(plan), bar = el('div', 'plan-progress'), fill = el('span');
    card.type = 'button'; head.append(statusBadge(plan.status), el('span', 'job-age', age(plan.created_at)));
    fill.style.width = `${progress.total ? progress.completed / progress.total * 100 : 0}%`; bar.append(fill); bar.setAttribute('aria-hidden', 'true');
    const budget = plan.budgets || {};
    footer.append(el('span', '', t("{completed}/{total} steps complete · {used}/{max} jobs", { completed: progress.completed, total: progress.total, used: budget.jobs_submitted ?? 0, max: budget.max_jobs ?? '—' })), icon('arrow'));
    card.append(head, el('h3', '', plan.title || plan.objective || t('Plan')), bar, footer);
    card.setAttribute('aria-label', `${t(statusLabels[plan.status] || plan.status)}: ${plan.title || plan.objective || t('Plan')}`);
    card.addEventListener('click', () => openPlan(plan)); return card;
  });
  if (!cards.length) cards.push(el('p', 'workflow-empty', t('Start with an objective. The planner proposes a dependency map; you decide when the workers begin.')));
  $('plan-list').replaceChildren(...cards);
}
function resetPlanView() { planGeneration++; selectedPlan = null; planDetailBusy = false; planActionBusy = false; delete signatures['plan-detail']; }
function currentPlanView(id, generation, auth) { return authenticated && auth === authGeneration && generation === planGeneration && selectedPlan === id && $('plan-detail-dialog').open; }
function openPlan(plan) { resetPlanView(); selectedPlan = plan.id || plan.plan_id; formError('plan-detail-error', ''); renderPlanDetail(plan); $('plan-detail-dialog').showModal(); void refreshPlanDetail(); scheduleStateRefresh(); }
async function refreshPlanDetail() {
  if (planDetailBusy || !selectedPlan) return; const id = selectedPlan, generation = planGeneration, auth = authGeneration; planDetailBusy = true;
  try { const payload = await api(`/api/plans/${encodeURIComponent(id)}`); if (currentPlanView(id, generation, auth)) renderPlanDetail(payload.plan || payload); }
  catch (error) { if (currentPlanView(id, generation, auth)) formError('plan-detail-error', error); }
  finally { if (currentPlanView(id, generation, auth)) planDetailBusy = false; }
}
function jobLink(id, label) {
  const button = el('button', 'text-button', label); button.type = 'button'; button.append(icon('arrow'));
  button.addEventListener('click', () => openJob(state.jobs.find((job) => String(job.id) === String(id)) || { id, task: t('Loading job…') })); return button;
}
function renderPlanDetail(plan) {
  if (!changed('plan-detail', [selectedPlan, plan, planActionBusy])) return;
  const status = plan.status || 'unknown', budget = plan.budgets || {}, steps = planSteps(plan), progress = planProgress(plan);
  $('plan-detail-meta').replaceChildren(statusBadge(status), el('span', '', `${providerName(plan.planner_provider_id)} → ${providerName(plan.provider_id)}`), el('span', '', timestamp(plan.created_at)?.toLocaleString(getLocale()) || ''));
  $('plan-detail-objective').textContent = plan.objective || '';
  const budgetParts = [t("{completed}/{total} steps complete", { completed: progress.completed, total: progress.total }), t("{used}/{max} jobs used", { used: budget.jobs_submitted ?? 0, max: budget.max_jobs ?? '—' }), t("Step maximum: {max}", { max: budget.max_steps ?? '—' })];
  if (budget.timeout_seconds) budgetParts.push(t("{minutes} min per job", { minutes: Math.ceil(budget.timeout_seconds / 60) }));
  if (plan.deadline) budgetParts.push(t("Deadline {time}", { time: timestamp(plan.deadline)?.toLocaleTimeString(getLocale()) || plan.deadline }));
  else if (budget.total_timeout_seconds) budgetParts.push(t("{minutes} min total budget", { minutes: Math.ceil(budget.total_timeout_seconds / 60) }));
  $('plan-detail-budget').replaceChildren(...budgetParts.map((part) => el('span', '', part)));
  const notes = {
    planning: t('The planner is proposing steps. Workers do not start until you review and run the plan.'),
    ready: t('Review every step, its dependencies, and acceptance criteria. Run only when the proposal matches your objective.'),
    running: t('The coordinator starts eligible steps with fresh contexts and compact dependency results. You can close this view while it runs.'),
    needs_review: t('The planned jobs completed. Review the changed files, tests, and linked job output before accepting the whole result.'),
    accepted: t('You marked this plan’s result as reviewed and accepted.'),
    blocked: t('The plan stopped before completing its objective. Inspect the step and job details before deciding what to do next.'),
    cancelled: t('The plan is cancelled. Check job details and workspace changes for work that completed before cancellation.')
  };
  $('plan-detail-note').textContent = notes[status] || t('Review the plan state and linked job output.');
  $('plan-detail-jobs').replaceChildren(...(plan.planner_job_id ? [jobLink(plan.planner_job_id, t('Inspect planner job'))] : []));
  $('plan-detail-steps').replaceChildren(...steps.map((step, index) => {
    const item = el('li', 'plan-step'), head = el('div', 'plan-step-heading');
    const number = el('span', 'plan-step-number', index + 1); number.setAttribute('aria-hidden', 'true');
    head.append(number, el('h3', '', step.title || step.id || t('Step')), statusBadge(step.status || 'pending', step.status === 'completed' ? t('Completed') : undefined)); item.append(head, el('p', 'plan-step-copy', step.task || ''));
    const dependencies = el('p', 'field-help'), acceptance = el('p', 'field-help');
    dependencies.append(el('strong', '', t('Depends on: ')), document.createTextNode(Array.isArray(step.depends_on) && step.depends_on.length ? step.depends_on.join(', ') : t('No prior step')));
    acceptance.append(el('strong', '', t('Acceptance: ')), document.createTextNode(step.acceptance || t('Not provided'))); item.append(dependencies, acceptance);
    if (step.summary) {
      item.append(el('p', 'field-help', t('Worker report · not independently verified')));
      item.append(el('p', 'plan-step-evidence', typeof step.summary === 'string' ? step.summary : JSON.stringify(step.summary, null, 2)));
    }
    if (step.error_code) item.append(el('p', 'environment-error', step.error_code));
    if (step.job_id) item.append(jobLink(step.job_id, t('Inspect step job'))); return item;
  }));
  $('plan-run').hidden = status !== 'ready'; $('plan-accept').hidden = status !== 'needs_review'; $('plan-cancel').hidden = !['planning', 'ready', 'running', 'blocked'].includes(status);
  for (const action of ['run', 'accept', 'cancel']) $(`plan-${action}`).disabled = planActionBusy;
  formError('plan-detail-error', ['blocked', 'failed', 'uncertain'].includes(status) ? plan.reason || plan.error_code || '' : '');
}
const captainPhaseLabels = { planning: 'Planning', dispatching: 'Dispatching', executing: 'Executing', deciding: 'Deciding', finished: 'Finished' };
function captainPhase(phase) { return t(captainPhaseLabels[phase] || phase || ''); }
function captainPoolNote() {
  const pool = state.captain_pool || {};
  if (pool.available === true) return t('Coordinator pool: {path}. Workspaces must be inside its allowed roots.', { path: pool.pool || '' });
  if (pool.reason === 'not_configured') return t('Captains are off: set coordinator_state_dir in the Workbench config.json to a coordinator pool.');
  if (pool.reason === 'missing_pool') return t('Captains are off: the coordinator pool database was not found at {path}.', { path: pool.pool || '' });
  return t('Captains are off: the coordinator pool configuration could not be read.');
}
function renderCaptains() {
  const captains = projectCaptains().slice().sort((a, b) => (timestamp(b.created_at)?.getTime() || 0) - (timestamp(a.created_at)?.getTime() || 0));
  $('captain-count').textContent = captains.length;
  $('captain-pool-note').textContent = captainPoolNote();
  if (!changed('captains', [projectId, captains, Math.floor(Date.now() / 60000)])) return;
  const cards = captains.map((captain) => {
    const status = captain.state || 'unknown', card = el('button', 'plan-card'), head = el('div', 'job-card-head'), footer = el('div', 'job-card-foot'), bar = el('div', 'plan-progress'), fill = el('span');
    const used = captain.jobs_used ?? 0, max = captain.max_jobs ?? '—', title = captain.plan_title || captain.goal_preview || t('Captain');
    card.type = 'button';
    head.append(statusBadge(status), el('span', 'job-age', age(captain.created_at)));
    fill.style.width = `${Number.isFinite(Number(max)) && Number(max) > 0 ? Math.min(100, used / Number(max) * 100) : 0}%`;
    bar.append(fill); bar.setAttribute('aria-hidden', 'true');
    footer.append(el('span', '', t("{used}/{max} jobs used", { used, max })), icon('arrow'));
    card.append(head, el('h3', '', title), bar, footer);
    card.setAttribute('aria-label', `${t(statusLabels[status] || status)}: ${title}`);
    card.addEventListener('click', () => openCaptain(captain));
    return card;
  });
  if (!cards.length) cards.push(el('p', 'workflow-empty', t('Start with a goal and fixed limits. The host captain plans steps and records decisions; you run it and review the evidence.')));
  $('captain-list').replaceChildren(...cards);
}
function resetCaptainView() { captainGeneration++; selectedCaptain = null; captainDetailBusy = false; captainActionBusy = false; renderedCaptain = null; delete signatures['captain-detail']; }
function currentCaptainView(id, generation, auth) { return authenticated && auth === authGeneration && generation === captainGeneration && selectedCaptain === id && $('captain-detail-dialog').open; }
function openCaptain(captain) { resetCaptainView(); selectedCaptain = captain.captain_id; formError('captain-detail-error', ''); renderCaptainDetail(captain); $('captain-detail-dialog').showModal(); void refreshCaptainDetail(); scheduleStateRefresh(); }
async function refreshCaptainDetail() {
  if (captainDetailBusy || !selectedCaptain) return;
  const id = selectedCaptain, generation = captainGeneration, auth = authGeneration;
  captainDetailBusy = true;
  try {
    const payload = await api(`/api/captains/${encodeURIComponent(id)}`);
    if (currentCaptainView(id, generation, auth)) renderCaptainDetail(payload);
  } catch (error) { if (currentCaptainView(id, generation, auth)) formError('captain-detail-error', error); }
  finally { if (currentCaptainView(id, generation, auth)) captainDetailBusy = false; }
}
function renderCaptainDetail(captain) {
  renderedCaptain = captain;
  if (!changed('captain-detail', [selectedCaptain, captain, captainActionBusy])) return;
  const status = captain.state || 'unknown', limits = captain.limits || {}, steps = Array.isArray(captain.steps) ? captain.steps : [];
  const decisions = Array.isArray(captain.decisions) ? captain.decisions : [];
  $('captain-detail-meta').replaceChildren(statusBadge(status), el('span', '', captainPhase(captain.phase)), el('span', '', timestamp(captain.created_at)?.toLocaleString(getLocale()) || ''));
  $('captain-detail-goal').textContent = captain.goal || '';
  $('captain-detail-criteria').textContent = captain.acceptance_criteria || '';
  const budgetParts = [
    t("{used}/{max} jobs used", { used: captain.jobs_used ?? 0, max: limits.max_jobs ?? '—' }),
    t("{used}/{max} replans", { used: captain.replans ?? 0, max: limits.max_replans ?? '—' }),
    t("Step maximum: {max}", { max: limits.max_steps ?? '—' }),
    t("{minutes} min per job", { minutes: Math.ceil((limits.per_job_timeout ?? 0) / 60) }),
    t("{minutes} min total budget", { minutes: Math.ceil((limits.total_timeout ?? 0) / 60) }),
  ];
  if (Number.isFinite(captain.remaining_seconds)) budgetParts.push(t("Remaining {duration}", { duration: duration(captain.remaining_seconds) }));
  $('captain-detail-budget').replaceChildren(...budgetParts.map((part) => el('span', '', part)));
  $('captain-detail-reason').textContent = captain.reason ? t("Saved stop or review note: {reason}", { reason: captain.reason }) : '';
  $('captain-detail-reason').hidden = !captain.reason;
  const notes = {
    running: t('The captain driver advances one transition at a time; closing this view does not stop it.'),
    cancelling: t('Cancellation was requested. Inspect any step that may still be live.'),
    ready_for_review: t('Every planned step finished. Inspect each step and its evidence yourself; the captain does not accept work.'),
    needs_host: t('The captain stopped for a host decision. Read the saved reason and step evidence before deciding what to do next.'),
    halted: t('The captain time budget was exhausted. Inspect retained evidence and any active step.'),
    uncertain: t('Execution or evidence is uncertain. Inspect the original step and retained evidence; do not replay it.'),
    cancelled: t('The captain was cancelled. Inspect any completed effects before starting new work.'),
  };
  let note = notes[status] || t('Review the captain state, steps and recorded decisions.');
  if (status === 'running' && captain.driver_running !== true) note = t('The captain is waiting. Run it to plan and dispatch the next step.');
  $('captain-detail-note').textContent = note;
  $('captain-detail-steps').hidden = !steps.length;
  $('captain-detail-steps-empty').hidden = !!steps.length;
  $('captain-detail-steps').replaceChildren(...steps.map((step, index) => {
    const item = el('li', 'plan-step'), head = el('div', 'plan-step-heading');
    const number = el('span', 'plan-step-number', index + 1); number.setAttribute('aria-hidden', 'true');
    head.append(number, el('h3', '', step.title || step.id || t('Step')), statusBadge(step.state || 'pending'));
    const meta = el('p', 'field-help');
    meta.append(el('strong', '', t('Step')), document.createTextNode(`: ${step.id || ''} · ${step.kind || ''}`));
    item.append(head, meta, el('p', 'field-help', t("Attempts: {count}", { count: step.attempts ?? 0 })));
    if (step.candidate_id) item.append(el('p', 'field-help', t("Candidate: {id}", { id: step.candidate_id })));
    if (step.reason) item.append(el('p', 'plan-step-evidence', step.reason));
    return item;
  }));
  $('captain-detail-decisions').hidden = !decisions.length;
  $('captain-detail-decisions-empty').hidden = !!decisions.length;
  $('captain-detail-decisions-note').hidden = captain.decisions_truncated !== true;
  $('captain-detail-decisions-note').textContent = captain.decisions_truncated === true ? t('Showing the most recent decisions only.') : '';
  $('captain-detail-decisions').replaceChildren(...decisions.slice().reverse().map((item) => {
    const entry = el('li', 'plan-step'), head = el('div', 'plan-step-heading');
    head.append(el('h3', '', t("Decision #{number}: {decision}", { number: item.number ?? '—', decision: item.decision || '' })));
    entry.append(head, el('p', 'plan-step-evidence', item.reason || ''));
    if (item.recorded_at) entry.append(el('p', 'field-help', timestamp(item.recorded_at)?.toLocaleString(getLocale()) || String(item.recorded_at)));
    return entry;
  }));
  $('captain-run').hidden = status !== 'running';
  $('captain-cancel').hidden = !['running', 'cancelling'].includes(status);
  $('captain-run').disabled = captainActionBusy || captain.driver_running === true;
  $('captain-cancel').disabled = captainActionBusy || status === 'cancelling' || captain.cancel_requested === true;
  formError('captain-detail-error', captain.driver_error || '');
}
function renderEnvironments() {
  $('environment-count').textContent = state.environments.length;
  const capability = state.environment_capability;
  $('environment-capability').textContent = capability.available === false ? capability.reason || t('Virtual machines are unavailable. Check the host setup in the Workbench guide.') : t('Dedicated Linux guests. No host home or credential mounts. Create from a host workspace’s committed HEAD.');
  if (!changed('environments', [projectId, state.environments, [...environmentActions]])) return;
  const cards = state.environments.map((environment) => {
    const card = el('article', 'environment-card'), head = el('div', 'job-card-head'), actions = el('div', 'environment-actions'), environmentProject = projectById(environment.project_id || environment.id);
    head.append(statusBadge(environment.status || 'unknown'), el('span', 'job-age', age(environment.created_at))); card.append(head, el('h3', '', environment.name || environment.id));
    card.append(el('p', 'environment-resources', t("{cpus} CPUs · {memory} GiB RAM · {disk} GiB disk", { cpus: environment.cpus ?? 2, memory: environment.memory_gib ?? 2, disk: environment.disk_gib ?? 10 })));
    if (environment.source_commit) card.append(el('p', 'environment-resources', t("Committed snapshot {commit}", { commit: String(environment.source_commit).slice(0, 12) })));
    if (environment.last_operation_error || environment.error) card.append(el('p', 'environment-error', environment.last_operation_error || environment.error));
    const open = el('button', 'button secondary', t('Open workspace')); open.type = 'button'; open.disabled = !environmentProject;
    open.addEventListener('click', () => { projectId = environmentProject.id; render(); document.querySelector('.workspace-heading').scrollIntoView({ block: 'start', behavior: 'instant' }); }); actions.append(open);
    const read = el('button', 'button secondary', t('Read file')); read.type = 'button'; read.disabled = environment.status !== 'running' || environment.provisioned !== true || environmentActions.has(environment.id);
    read.addEventListener('click', () => { fileEnvironmentId = environment.id; $('read-file-environment').textContent = t("Read from {name}: {path}", { name: environment.name || environment.id, path: environment.guest_path || '/home/workbench/workspace' }); $('read-file-path').value = ''; $('read-file-output').textContent = ''; $('read-file-copy').disabled = true; formError('read-file-error', ''); $('read-file-dialog').showModal(); }); actions.append(read);
    const action = environment.status === 'running' ? 'stop' : 'start', control = el('button', 'button secondary', action === 'stop' ? t('Stop VM') : t('Start VM')); control.type = 'button';
    control.disabled = environmentActions.has(environment.id) || !['running', 'stopped', 'error'].includes(environment.status) || (action === 'start' && environment.provisioned !== true);
    control.addEventListener('click', async () => {
      environmentActions.add(environment.id); renderEnvironments();
      try { await api(`/api/environments/${encodeURIComponent(environment.id)}/${action}`, { method: 'POST', body: {} }); await refreshState(); toast(action === 'stop' ? t('VM stop requested.') : t('VM start requested.')); }
      catch (error) { toast(error.message, true); } finally { environmentActions.delete(environment.id); renderEnvironments(); }
    }); actions.append(control); card.append(actions); return card;
  });
  if (!cards.length) cards.push(el('p', 'workflow-empty', t('No virtual machines yet. Create one to work on a committed snapshot in a separate Linux guest.')));
  $('environment-list').replaceChildren(...cards);
}
function setTerminalStatus(message, kind = '', authored = true) {
  terminalStatusPresentation = { message, kind, authored };
  $('terminal-status').textContent = authored ? t(message) : message;
  $('terminal-dot').className = `status-dot ${kind}`;
}
function setTerminalOverlay(message) { terminalOverlayMessage = message; $('terminal-overlay').textContent = t(message); }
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
  if (!pageActive || !terminal || !activeTerminal || !authenticated) return;
  if (stoppedTerminalStates.has(activeTerminal.state)) { setTerminalStatus('Session ended', 'muted'); return; }
  if (!navigator.onLine) { setTerminalStatus('Offline · waiting to reconnect', 'amber'); return; }
  clearTimeout(reconnectTimer); const generation = ++terminalGeneration; socket?.close(); terminal.reset();
  setTerminalStatus(retryCount ? 'Reconnecting…' : 'Connecting…', 'amber');
  setTerminalOverlay(retryCount ? 'Reconnecting to the persistent host session…' : 'Connecting to your terminal…'); $('terminal-overlay').hidden = false;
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
        if (stoppedTerminalStates.has(status)) { activeTerminal.state = status; setTerminalStatus(message.message || 'Session ended', 'muted', !message.message); $('terminal-overlay').hidden = true; }
        else if (status || message.message) setTerminalStatus(message.message || status, status === 'error' ? 'red' : 'live', false); return;
      }
      if (message.type === 'output' && typeof message.data === 'string') { terminal.write(message.data); return; }
      if (message.type === 'error') { setTerminalStatus(message.message || 'Terminal error', 'red', !message.message); return; }
    } catch { /* Non-JSON text frames are terminal output. */ }
    terminal.write(event.data);
  });
  connection.addEventListener('close', (event) => {
    if (!pageActive || generation !== terminalGeneration || !activeTerminal) return;
    if (stoppedTerminalStates.has(activeTerminal.state)) { setTerminalStatus('Session ended', 'muted'); $('terminal-overlay').hidden = true; return; }
    setTerminalStatus('Disconnected · retrying', 'amber'); setTerminalOverlay('Connection interrupted. Your session may still be running on the host.'); $('terminal-overlay').hidden = false;
    if ([1008, 4401, 4403].includes(event.code)) void refreshState(); retryCount += 1; reconnectTimer = setTimeout(connectTerminal, Math.min(30000, 1000 * 2 ** Math.min(retryCount - 1, 5)));
  });
  connection.addEventListener('error', () => { if (generation === terminalGeneration) setTerminalStatus('Connection unavailable', 'amber'); });
}
function sendInput(data, focus = true) {
  if (!socket || socket.readyState !== WebSocket.OPEN) { if (focus) toast(t('The terminal is disconnected. Reconnect before sending input.'), true); return false; }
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
  if (!project()) return;
  $('terminal-environment').replaceChildren(...state.projects.map((item) => { const option = el('option', '', `${item.name} · ${projectType(item) === 'vm' ? t('Linux VM') : t('Host')}`); option.value = item.id; option.disabled = !projectReady(item); return option; }));
  $('terminal-environment').value = String(projectId); updateTerminalTarget(); formError('terminal-form-error', ''); $('terminal-dialog').showModal();
}
function updateTerminalTarget() {
  const target = projectById($('terminal-environment').value), commands = projectCommands(target);
  $('terminal-command').replaceChildren(...options(commands, (command) => command.name || command.id));
  $('terminal-submit').disabled = !projectReady(target) || !commands.length;
  $('terminal-environment-note').textContent = projectType(target) === 'vm' ? t('Runs inside the Linux guest. Host credentials and home files are not mounted.') : t("Runs in {workspace} with your host permissions.", { workspace: target?.name || t('the workspace') });
}
function updateProviderOptions() {
  const prior = $('job-provider').value, providers = projectProviders();
  $('job-provider').replaceChildren(...providers.map((provider) => { const option = el('option', '', `${provider.name} — ${providerDescription(provider)}`); option.value = provider.id; option.disabled = !providerReady(provider); return option; }));
  $('job-provider').value = providers.some((item) => String(item.id) === prior && providerReady(item)) ? prior : String(providers.find(providerReady)?.id || '');
  $('job-submit').disabled = $('job-form').dataset.submitting === 'true' || !projectReady() || !providers.some(providerReady); updateProviderNote();
}
function updateProviderNote() {
  const provider = state.providers.find((item) => String(item.id) === $('job-provider').value);
  $('job-provider-note').textContent = provider ? providerDescription(provider) : t('No provider is currently available. Check the host configuration or wait for a cooldown.');
}
function updateTaskCount() {
  const bytes = taskEncoder.encode($('job-task').value).byteLength;
  const tooLong = bytes > TASK_MAX_BYTES;
  $('task-count').textContent = t("{used} / {max} bytes", { used: bytes.toLocaleString(getLocale()), max: TASK_MAX_BYTES.toLocaleString(getLocale()) });
  $('task-count').classList.toggle('over-limit', tooLong);
  $('job-task').setCustomValidity(tooLong ? t('Task must be at most 12,000 UTF-8 bytes. Shorten the task to continue.') : '');
  $('job-task').setAttribute('aria-invalid', String(tooLong));
  return bytes;
}
function openJobForm(origin = null) {
  jobOrigin = origin?.id ? origin : null;
  if (jobOrigin) { projectId = jobOrigin.project_id; render(); }
  if (!projectReady()) return;
  updateProviderOptions(); updateTaskCount(); $('job-project-label').textContent = project().name;
  $('job-origin-note').textContent = jobOrigin ? t("The result will return to the original task: {task}", { task: jobOrigin.task }) : '';
  $('job-origin-note').hidden = !jobOrigin;
  formError('job-form-error', ''); $('job-dialog').showModal();
}
function openProjectForm() { setSidebar(false); const projects = state.projects.filter((item) => projectType(item) === 'host'); $('project-source').replaceChildren(...options(projects, (item) => item.name)); $('project-source').value = String(projects.some((item) => String(item.id) === String(projectId)) ? projectId : projects[0]?.id || ''); formError('project-form-error', ''); $('project-dialog').showModal(); }
function updatePlanCount() {
  const bytes = taskEncoder.encode($('plan-objective').value).byteLength, tooLong = bytes > OBJECTIVE_MAX_BYTES;
  $('plan-objective-count').textContent = t("{used} / {max} bytes", { used: bytes.toLocaleString(getLocale()), max: OBJECTIVE_MAX_BYTES.toLocaleString(getLocale()) }); $('plan-objective-count').classList.toggle('over-limit', tooLong);
  $('plan-objective').setCustomValidity(tooLong ? t('Objective must be at most 4,096 UTF-8 bytes.') : ''); $('plan-objective').setAttribute('aria-invalid', String(tooLong)); return bytes;
}
function updatePlanProviders() {
  const target = projectById(planFormProject), providers = projectProviders(target);
  for (const id of ['plan-planner', 'plan-worker']) {
    const prior = $(id).value;
    $(id).replaceChildren(...providers.map((provider) => { const option = el('option', '', `${provider.name} — ${providerDescription(provider)}`); option.value = provider.id; option.disabled = !providerReady(provider); return option; }));
    const preferred = id === 'plan-planner' ? 'planner' : 'worker';
    const fallback = providers.find((item) => item.role === preferred && providerReady(item)) || providers.find(providerReady);
    $(id).value = providers.some((item) => String(item.id) === prior && providerReady(item)) ? prior : String(fallback?.id || '');
  }
  $('plan-submit').disabled = $('plan-form').dataset.submitting === 'true' || !projectReady(target) || !providers.some(providerReady); updatePlanProviderNote();
}
function updatePlanProviderNote() {
  const planner = state.providers.find((item) => String(item.id) === $('plan-planner').value), worker = state.providers.find((item) => String(item.id) === $('plan-worker').value);
  $('plan-provider-note').textContent = planner && worker ? t("Planner: {planner}. Worker: {worker}. Check account limits before starting.", { planner: providerDescription(planner), worker: providerDescription(worker) }) : t('No provider is available for this workspace.');
}
function openPlanForm() { if (!projectReady()) return; planFormProject = projectId; updatePlanProviders(); updatePlanCount(); formError('plan-form-error', ''); $('plan-dialog').showModal(); }
function updateCaptainCount() {
  const goalBytes = taskEncoder.encode($('captain-goal').value).byteLength, criteriaBytes = taskEncoder.encode($('captain-criteria').value).byteLength;
  const goalTooLong = goalBytes > CAPTAIN_GOAL_MAX_BYTES, criteriaTooLong = criteriaBytes > CAPTAIN_CRITERIA_MAX_BYTES;
  $('captain-goal-count').textContent = t("{used} / {max} bytes", { used: goalBytes.toLocaleString(getLocale()), max: CAPTAIN_GOAL_MAX_BYTES.toLocaleString(getLocale()) });
  $('captain-goal-count').classList.toggle('over-limit', goalTooLong);
  $('captain-goal').setCustomValidity(goalTooLong ? t('Goal must be at most 8,192 UTF-8 bytes.') : '');
  $('captain-goal').setAttribute('aria-invalid', String(goalTooLong));
  $('captain-criteria-count').textContent = t("{used} / {max} bytes", { used: criteriaBytes.toLocaleString(getLocale()), max: CAPTAIN_CRITERIA_MAX_BYTES.toLocaleString(getLocale()) });
  $('captain-criteria-count').classList.toggle('over-limit', criteriaTooLong);
  $('captain-criteria').setCustomValidity(criteriaTooLong ? t('Acceptance criteria must be at most 2,048 UTF-8 bytes.') : '');
  $('captain-criteria').setAttribute('aria-invalid', String(criteriaTooLong));
  return { goalBytes, criteriaBytes };
}
function openCaptainForm() {
  const pool = state.captain_pool || {};
  if (!projectReady() || projectType() === 'vm' || pool.available !== true) return;
  captainFormProject = projectId; updateCaptainCount();
  $('captain-workspace-note').textContent = t("Workspace: {name}. It must be inside the coordinator pool's allowed roots.", { name: project().name });
  formError('captain-form-error', ''); $('captain-dialog').showModal();
}
function openEnvironmentForm() { if (!project() || projectType() === 'vm') return; environmentFormProject = projectId; $('environment-project-label').textContent = t("Source: {name}. Only files in the committed HEAD are copied.", { name: project().name }); formError('environment-form-error', ''); $('environment-dialog').showModal(); }
async function openJob(job) {
  const generation = authGeneration, request = ++jobOpenGeneration;
  try {
    jobPanelLoad ||= import('./job-detail.js').catch((error) => { jobPanelLoad = null; throw error; });
    const module = await jobPanelLoad;
    if (!authenticated || generation !== authGeneration || request !== jobOpenGeneration) return;
    jobPanel ||= module.createJobPanel({ $, el, api, formError, statusBadge, jobStatus, jobObservation, providerName, timestamp,
      runningJobStates, completeJobStates, copyText, toast, refreshState, getAuthGeneration: () => authGeneration,
      openRelated: (origin) => { jobPanel.close(); openJobForm(origin); }, openJob });
    jobPanel.open(job, { initiallyUnavailable: !hostConnected });
    scheduleStateRefresh();
  } catch (error) { if (generation === authGeneration && request === jobOpenGeneration) toast(t('Could not load the result view. Refresh the page and try again.'), true); }
}
async function copyText(text, success) {
  if (!text) { toast(t('Select some terminal text to copy.')); return; }
  try { await navigator.clipboard.writeText(text); toast(success || t('Copied to clipboard.')); }
  catch { toast(t('Clipboard access was blocked. Use your browser’s copy command on the selected text.'), true); }
}
function setSidebar(open) { $('sidebar').classList.toggle('open', open); $('sidebar-scrim').hidden = !open; $('menu-button').setAttribute('aria-expanded', String(open)); }
function currentAccessSession(session) { return session.current === true || session.id === accessData?.current_session_id; }
function otherAccessSessions() { return (accessData?.sessions || []).filter((session) => !currentAccessSession(session)); }
function accessTime(value) { return timestamp(value)?.toLocaleString(getLocale(), { dateStyle: 'medium', timeStyle: 'short' }) || t('Not available'); }
function updateAccessButtons() {
  $('access-refresh').disabled = accessLoading || accessActionBusy;
  $('access-revoke-others').disabled = accessLoading || accessActionBusy || !otherAccessSessions().length;
  $('access-sign-out').disabled = accessActionBusy;
  $('access-sign-out').textContent = accessActionBusy && accessConfirmation?.kind === 'current' ? t('Signing out…') : t('Sign out this browser');
  for (const button of $('access-sessions').querySelectorAll('button')) button.disabled = accessLoading || accessActionBusy;
}
function renderAccess() {
  const sessions = accessData.sessions || [], current = sessions.find(currentAccessSession), others = otherAccessSessions();
  const local = current?.transport === 'local', proxy = current?.transport === 'public', lan = accessData.lan || {};
  $('access-transport').textContent = current ? (local ? t('Local · HTTP') : proxy ? t('Reverse proxy · HTTPS') : t('LAN · HTTPS')) : t('Not available');
  $('access-connection-note').textContent = current ? (local ? t('Connected through the host’s local listener. This local address works on the host or through an SSH tunnel.') : proxy ? t('Connected through the configured HTTPS reverse proxy.') : t('Connected through the configured HTTPS listener on your local network.')) : t('This browser’s session was not included in the response. Refresh to check its connection.');
  $('access-address-label').textContent = proxy ? t('Public address') : t('Local address');
  $('access-local-url').textContent = (proxy ? accessData.public_url : accessData.local_url) || t('Not available');
  $('access-lan-state').textContent = lan.configured ? t('Configured') : t('Off');
  $('access-lan-state').classList.toggle('configured', lan.configured === true);
  $('access-lan-note').textContent = lan.configured ? t('Use the configured HTTPS address on a trusted device that has the host’s certificate installed. Anyone signed in has the owner’s Workbench permissions.') : t('Other devices cannot connect directly over your local network. Local access on the host remains available.');
  const details = [];
  for (const [label, value] of [[t('HTTPS address'), lan.url], [t('Allowed subnet'), lan.allowed_subnet]]) {
    if (!lan.configured || !value) continue;
    const row = el('div'); row.append(el('dt', '', label), el('dd', '', value)); details.push(row);
  }
  $('access-lan-details').replaceChildren(...details); $('access-lan-details').hidden = !details.length;
  $('access-session-count').textContent = sessions.length;
  $('access-sessions').replaceChildren(...sessions.slice().sort((a, b) => Number(currentAccessSession(b)) - Number(currentAccessSession(a))).map((session) => {
    const isCurrent = currentAccessSession(session), row = el('li', `access-session${isCurrent ? ' current' : ''}`), head = el('div', 'access-session-heading'), title = el('div', 'access-session-title');
    title.append(el('h4', '', session.label || t('Unknown browser')));
    if (isCurrent) title.append(el('span', 'access-current', t('This browser')));
    head.append(title);
    if (!isCurrent) {
      const button = el('button', 'text-button access-revoke', t('Sign out')); button.type = 'button'; button.setAttribute('aria-label', t("Sign out {browser}", { browser: session.label || t('unknown browser') }));
      button.addEventListener('click', () => confirmAccessAction({ kind: 'one', id: session.id, label: session.label || t('Unknown browser') })); head.append(button);
    }
    const meta = el('div', 'access-session-meta');
    meta.append(el('span', '', session.remember ? t('Remembered') : t('Temporary')), el('span', '', session.transport === 'lan' ? t('LAN · HTTPS') : session.transport === 'public' ? t('Reverse proxy · HTTPS') : t('Local · HTTP')));
    const dates = el('dl', 'access-session-dates');
    for (const [label, value] of [[t('Signed in'), session.created_at], [t('Expires'), session.expires_at]]) {
      const pair = el('div'); pair.append(el('dt', '', label), el('dd', '', accessTime(value))); dates.append(pair);
    }
    row.append(head, meta, dates); return row;
  }));
  $('access-empty').hidden = sessions.length > 0;
  $('access-other-note').textContent = others.length ? t("Other browser sessions with access: {count}. This browser stays signed in when you remove their access.", { count: others.length }) : t('Only this browser has access. There are no other browser sessions to sign out.');
  if (!sessions.length) $('access-other-note').textContent = t('Refresh the session list before managing other browsers.');
  updateAccessButtons();
}
async function refreshAccess(message = '') {
  if (!$('access-dialog').open) return;
  const generation = ++accessGeneration; accessLoading = true; formError('access-error', '');
  $('access-status').textContent = accessData ? t('Refreshing browser access…') : '';
  $('access-loading').hidden = !!accessData; $('access-content').hidden = !accessData;
  $('access-content').setAttribute('aria-busy', 'true'); updateAccessButtons();
  try {
    const data = await api('/api/access');
    if (generation !== accessGeneration || !$('access-dialog').open) return;
    accessData = data; renderAccess(); $('access-content').hidden = false;
    $('access-status').textContent = message || t('Browser access is up to date.');
  } catch (error) {
    if (generation !== accessGeneration || !$('access-dialog').open) return;
    formError('access-error', error); $('access-status').textContent = accessData ? t('Showing the last loaded browser access. Refresh to try again.') : t('Could not load browser access. Refresh to try again.');
  } finally {
    if (generation === accessGeneration) {
      accessLoading = false; $('access-loading').hidden = true; $('access-content').setAttribute('aria-busy', 'false'); updateAccessButtons();
    }
  }
}
function openAccess() {
  if (!authenticated) return;
  setSidebar(false); accessData = null; $('access-dialog').showModal(); void refreshAccess();
}
function confirmAccessAction(action) {
  if (accessActionBusy || (accessLoading && action.kind !== 'current')) return;
  if (action.kind === 'one' && !otherAccessSessions().some((session) => session.id === action.id)) return;
  if (action.kind === 'others' && !otherAccessSessions().length) return;
  accessConfirmation = action; formError('access-confirm-error', '');
  const current = action.kind === 'current', all = action.kind === 'others';
  $('access-confirm-title').textContent = current ? t('Sign out this browser?') : all ? t('Sign out other browsers?') : t("Sign out {browser}?", { browser: action.label });
  $('access-confirm-description').textContent = current ? t('This browser will return to the sign-in screen. Your terminals and running jobs will keep running. Use a fresh connection link or your Workbench token to sign in again.') : t("{browsers} will lose access and need a fresh connection link or the Workbench token to sign in again. This browser stays signed in. Terminals and running jobs keep running.", { browsers: all ? t('Other browser sessions: {count}', { count: otherAccessSessions().length }) : action.label });
  $('access-confirm-submit').textContent = all ? t('Sign out other browsers') : t('Sign out');
  $('access-confirm-pending').hidden = true; $('access-confirm-dialog').showModal(); $('access-confirm-cancel').focus();
}
async function submitAccessAction(event) {
  event.preventDefault(); if (accessActionBusy || !accessConfirmation) return;
  const action = accessConfirmation; accessActionBusy = true; formError('access-confirm-error', '');
  $('access-confirm-pending').hidden = false;
  for (const id of ['access-confirm-submit', 'access-confirm-cancel', 'access-confirm-close']) $(id).disabled = true;
  updateAccessButtons();
  try {
    if (action.kind === 'current') {
      await api('/api/logout', { method: 'POST', body: {} }); showLogin(); toast(t('Signed out of this browser. Your work is still running on the host.'));
    } else {
      const result = await api(action.kind === 'others' ? '/api/access/revoke-others' : `/api/access/sessions/${encodeURIComponent(action.id)}`, { method: action.kind === 'others' ? 'POST' : 'DELETE', ...(action.kind === 'others' ? { body: {} } : {}) });
      $('access-confirm-dialog').close();
      await refreshAccess(action.kind === 'others' ? t("Browser sessions signed out: {count}. This browser is still connected.", { count: result.revoked ?? t('the other') }) : t('Browser signed out. This browser is still connected.'));
    }
  } catch (error) { formError('access-confirm-error', error); }
  finally {
    accessActionBusy = false; $('access-confirm-pending').hidden = true;
    for (const id of ['access-confirm-submit', 'access-confirm-cancel', 'access-confirm-close']) $(id).disabled = false;
    updateAccessButtons();
    if (action.kind !== 'current' && $('access-dialog').open && !$('access-confirm-dialog').open) $('access-refresh').focus();
  }
}
function setMobileView(view) { $('workspace-grid').dataset.mobileView = view; $('mobile-terminal-tab').setAttribute('aria-selected', String(view === 'terminal')); $('mobile-jobs-tab').setAttribute('aria-selected', String(view === 'jobs')); if (view === 'terminal') requestAnimationFrame(fitTerminal); }
function actionForm(id, errorId, action) {
  $(id).addEventListener('submit', async (event) => { event.preventDefault(); const submit = $(id).querySelector('[type=submit]'); if (submit.disabled) return; submit.disabled = true; $(id).dataset.submitting = 'true'; formError(errorId, '');
    try { await action(); } catch (error) { formError(errorId, error); } finally {
      $(id).dataset.submitting = 'false'; submit.disabled = false;
      if (id === 'job-form') updateProviderOptions();
      if (id === 'plan-form') updatePlanProviders();
      if (id === 'terminal-form') updateTerminalTarget();
    }
  });
}
actionForm('login-form', 'login-error', async () => { await api('/api/login', { method: 'POST', body: { token: $('login-token').value.trim(), remember: $('login-remember').checked } }); $('login-token').value = ''; signatures = {}; await refreshState(); });
actionForm('terminal-form', 'terminal-form-error', async () => {
  const targetId = $('terminal-environment').value, target = projectById(targetId);
  if (!projectReady(target)) throw new Error(t('Start this environment before opening a terminal.'));
  const payload = await api('/api/terminals', { method: 'POST', body: { project_id: targetId, command_id: $('terminal-command').value } }); projectId = targetId; selectedTerminals.set(String(projectId), (payload.terminal || payload).id);
  $('terminal-dialog').close(); setMobileView('terminal'); await refreshState(); toast(projectType(target) === 'vm' ? t('Terminal started in the Linux guest.') : t('Terminal started on the host.'));
});
actionForm('job-form', 'job-form-error', async () => {
  const bytes = updateTaskCount();
  if (bytes > TASK_MAX_BYTES) throw new Error(t('Task must be at most 12,000 UTF-8 bytes. Shorten the task to continue.'));
  const task = $('job-task').value.trim(); if (!task) throw new Error(t('Describe the task before starting a job.'));
  const providerId = $('job-provider').value, provider = projectProviders().find((item) => String(item.id) === providerId); if (!projectReady() || !provider || !providerReady(provider)) throw new Error(t('Choose an available provider in a running environment.'));
  const origin = jobOrigin;
  const signature = JSON.stringify([projectId, providerId, task, origin?.id]); if (!jobAttempt || jobAttempt.signature !== signature) jobAttempt = { signature, key: crypto.randomUUID() };
  await api('/api/jobs', { method: 'POST', body: { project_id: projectId, provider_id: providerId, task, timeout_seconds: 600, idempotency_key: jobAttempt.key, ...(origin ? { origin_job_id: origin.id } : {}) } });
  jobAttempt = null; jobOrigin = null; $('job-task').value = ''; updateTaskCount(); $('job-dialog').close(); setMobileView('jobs'); await refreshState();
  if (origin) await openJob(origin);
  toast(origin ? t('Background job submitted. Its result will return here.') : t('Job submitted. Review its result when the process completes.'));
});
actionForm('project-form', 'project-form-error', async () => {
  const payload = await api('/api/projects', { method: 'POST', body: { source_id: $('project-source').value, name: $('project-label').value.trim() } }); projectId = (payload.project || payload).id;
  $('project-label').value = ''; $('project-dialog').close(); await refreshState(); toast(t('Worktree created. Its commands still use host permissions.'));
});
actionForm('plan-form', 'plan-form-error', async () => {
  if (updatePlanCount() > OBJECTIVE_MAX_BYTES) throw new Error(t('Objective must be at most 4,096 UTF-8 bytes.'));
  const objective = $('plan-objective').value.trim(), target = projectById(planFormProject), providers = projectProviders(target);
  if (!objective) throw new Error(t('Describe the objective and acceptance criteria.'));
  if (!projectReady(target)) throw new Error(t('Start this environment before planning.'));
  const providerId = $('plan-worker').value, plannerProviderId = $('plan-planner').value;
  if (![providerId, plannerProviderId].every((id) => providers.some((provider) => String(provider.id) === id && providerReady(provider)))) throw new Error(t('Choose available planner and worker providers.'));
  const maxSteps = Number($('plan-max-steps').value), maxJobs = Number($('plan-max-jobs').value), minutes = Number($('plan-deadline').value);
  if (!Number.isInteger(maxSteps) || maxSteps < 1 || maxSteps > 8) throw new Error(t('Choose 1 to 8 steps.'));
  if (!Number.isInteger(maxJobs) || maxJobs < 2 || maxJobs > 9) throw new Error(t('Choose 2 to 9 jobs, including the planner.'));
  if (maxJobs < maxSteps + 1) throw new Error(t('Allow at least one planner job plus one job for each step.'));
  if (!Number.isInteger(minutes) || minutes < 1 || minutes > 480) throw new Error(t('Choose a time budget from 1 to 480 minutes.'));
  const body = { project_id: planFormProject, provider_id: providerId, planner_provider_id: plannerProviderId, objective, max_steps: maxSteps, max_jobs: maxJobs, timeout_seconds: Math.min(600, minutes * 60), total_timeout_seconds: minutes * 60 };
  const signature = JSON.stringify(body); if (!planAttempt || planAttempt.signature !== signature) planAttempt = { signature, key: crypto.randomUUID() };
  const payload = await api('/api/plans', { method: 'POST', body: { ...body, idempotency_key: planAttempt.key } });
  planAttempt = null; $('plan-objective').value = ''; updatePlanCount(); $('plan-dialog').close(); await refreshState(); openPlan(payload.plan || payload); toast(t('Planner started. Review its proposed steps before running the plan.'));
});
actionForm('captain-form', 'captain-form-error', async () => {
  const bytes = updateCaptainCount();
  if (bytes.goalBytes > CAPTAIN_GOAL_MAX_BYTES) throw new Error(t('Goal must be at most 8,192 UTF-8 bytes.'));
  if (bytes.criteriaBytes > CAPTAIN_CRITERIA_MAX_BYTES) throw new Error(t('Acceptance criteria must be at most 2,048 UTF-8 bytes.'));
  const goal = $('captain-goal').value.trim(), criteria = $('captain-criteria').value.trim(), target = projectById(captainFormProject);
  if (!goal || !criteria) throw new Error(t('Describe the captain goal and acceptance criteria.'));
  if (!projectReady(target)) throw new Error(t('Start this environment before planning.'));
  if (projectType(target) === 'vm') throw new Error(t('Choose a host workspace; virtual machines cannot run captains.'));
  if (state.captain_pool?.available !== true) throw new Error(t('Captains are off: set coordinator_state_dir in the Workbench config.json to a coordinator pool.'));
  const maxSteps = Number($('captain-max-steps').value), maxJobs = Number($('captain-max-jobs').value);
  const retries = Number($('captain-max-retries').value), replans = Number($('captain-max-replans').value);
  const turns = Number($('captain-max-turns').value), jobTimeout = Number($('captain-job-timeout').value), totalMinutes = Number($('captain-total-minutes').value);
  if (!Number.isInteger(maxSteps) || maxSteps < 1 || maxSteps > 8) throw new Error(t('Choose 1 to 8 steps.'));
  if (!Number.isInteger(maxJobs) || maxJobs < 3 || maxJobs > 40) throw new Error(t('Choose 3 to 40 jobs.'));
  if (!Number.isInteger(retries) || retries < 0 || retries > 2) throw new Error(t('Choose 0 to 2 retries per step.'));
  if (!Number.isInteger(replans) || replans < 0 || replans > 2) throw new Error(t('Choose 0 to 2 replans.'));
  if (!Number.isInteger(turns) || turns < 1 || turns > 100) throw new Error(t('Choose 1 to 100 turns per job.'));
  if (!Number.isInteger(jobTimeout) || jobTimeout < 1 || jobTimeout > 7200) throw new Error(t('Choose a per-job limit from 1 to 7,200 seconds.'));
  if (!Number.isInteger(totalMinutes) || totalMinutes < 1 || totalMinutes > 1440) throw new Error(t('Choose a total budget from 1 to 1,440 minutes.'));
  const model = $('captain-model').value.trim();
  if (model.length > 128) throw new Error(t('Model route must be at most 128 characters.'));
  const body = { project_id: captainFormProject, goal, acceptance_criteria: criteria, max_steps: maxSteps, max_jobs: maxJobs, max_retries_per_step: retries, max_replans: replans, max_turns: turns, per_job_timeout: jobTimeout, total_timeout: totalMinutes * 60 };
  if (model) body.model = model;
  const signature = JSON.stringify(body); if (!captainAttempt || captainAttempt.signature !== signature) captainAttempt = { signature, key: crypto.randomUUID() };
  const payload = await api('/api/captains', { method: 'POST', body: { ...body, idempotency_key: captainAttempt.key } });
  captainAttempt = null; $('captain-goal').value = ''; $('captain-criteria').value = ''; $('captain-model').value = ''; updateCaptainCount(); $('captain-dialog').close(); await refreshState(); openCaptain(payload); toast(t('Captain created. Review its limits, then run it to start planning.'));
});
actionForm('environment-form', 'environment-form-error', async () => {
  const body = { source_id: environmentFormProject, name: $('environment-name').value.trim() }, signature = JSON.stringify(body);
  if (!environmentAttempt || environmentAttempt.signature !== signature) environmentAttempt = { signature, key: crypto.randomUUID() };
  await api('/api/environments', { method: 'POST', body: { ...body, idempotency_key: environmentAttempt.key } });
  environmentAttempt = null; $('environment-name').value = ''; $('environment-dialog').close(); await refreshState(); toast(t('VM creation started. Its status will update here.'));
});
actionForm('read-file-form', 'read-file-error', async () => {
  const path = $('read-file-path').value.trim(), environmentId = fileEnvironmentId;
  if (!path || path.startsWith('/') || path.split('/').includes('..')) throw new Error(t('Use a relative path inside the VM workspace.'));
  $('read-file-output').textContent = ''; $('read-file-copy').disabled = true;
  const payload = await api(`/api/environments/${encodeURIComponent(environmentId)}/file?path=${encodeURIComponent(path)}`);
  if (environmentId === fileEnvironmentId && $('read-file-dialog').open) { $('read-file-output').textContent = payload.text || t('(Empty file)'); $('read-file-copy').disabled = !payload.text; }
});
actionForm('close-terminal-form', 'close-terminal-error', async () => { await api(`/api/terminals/${encodeURIComponent(closeTerminalId)}`, { method: 'DELETE' }); $('close-terminal-dialog').close(); await refreshState(); toast(t('Host terminal session ended.')); });
for (const id of ['new-terminal', 'terminal-add', 'terminal-empty-start']) $(id).addEventListener('click', openTerminalForm);
for (const id of ['new-job', 'job-add']) $(id).addEventListener('click', openJobForm);
for (const id of ['new-project', 'sidebar-new-project']) $(id).addEventListener('click', openProjectForm);
for (const id of ['open-access', 'sidebar-access']) $(id).addEventListener('click', openAccess);
$('access-refresh').addEventListener('click', () => refreshAccess());
$('access-revoke-others').addEventListener('click', () => confirmAccessAction({ kind: 'others' }));
$('access-sign-out').addEventListener('click', () => confirmAccessAction({ kind: 'current' }));
$('access-confirm-form').addEventListener('submit', submitAccessAction);
$('access-confirm-dialog').addEventListener('cancel', (event) => { if (accessActionBusy) event.preventDefault(); });
$('access-confirm-dialog').addEventListener('close', () => { accessConfirmation = null; });
$('access-dialog').addEventListener('close', () => { accessGeneration++; accessLoading = false; accessData = null; $('access-sessions').replaceChildren(); });
$('new-plan').addEventListener('click', openPlanForm);
$('new-captain').addEventListener('click', openCaptainForm);
$('compare-results').addEventListener('click', async () => {
  const generation = authGeneration, target = projectId;
  try {
    comparisonLoad ||= import('./comparisons.js').catch((error) => { comparisonLoad = null; throw error; });
    const module = await comparisonLoad;
    if (!authenticated || generation !== authGeneration || target !== projectId) return;
    comparisonPanel ||= module.createComparisonPanel({ el, api, getAuthGeneration: () => authGeneration, openJob });
    comparisonPanel.open(project(), projectJobs());
  } catch (error) { if (generation === authGeneration) toast(error.message, true); }
});
$('attention-project-filter').addEventListener('change', () => { attentionPage = 0; renderAttention(attentionItems()); });
for (const [id, step] of [['attention-prev', -1], ['attention-next', 1]]) $(id).addEventListener('click', () => { attentionPage += step; renderAttention(attentionItems()); });
$('new-environment').addEventListener('click', openEnvironmentForm);
for (const button of document.querySelectorAll('[data-close]')) button.addEventListener('click', () => $(button.dataset.close).close());
$('terminal-environment').addEventListener('change', updateTerminalTarget);
$('job-provider').addEventListener('change', updateProviderNote);
$('job-task').addEventListener('input', updateTaskCount);
$('plan-objective').addEventListener('input', updatePlanCount);
$('captain-goal').addEventListener('input', updateCaptainCount);
$('captain-criteria').addEventListener('input', updateCaptainCount);
$('read-file-copy').addEventListener('click', () => copyText($('read-file-output').textContent, t('File content copied.')));
for (const id of ['plan-planner', 'plan-worker']) $(id).addEventListener('change', updatePlanProviderNote);
$('project-path').addEventListener('click', () => copyText(project()?.guest_path || project()?.path, t('Workspace path copied.')));
$('menu-button').addEventListener('click', () => setSidebar(!$('sidebar').classList.contains('open'))); $('sidebar-scrim').addEventListener('click', () => setSidebar(false));
$('mobile-terminal-tab').addEventListener('click', () => setMobileView('terminal')); $('mobile-jobs-tab').addEventListener('click', () => setMobileView('jobs'));
$('terminal-copy').addEventListener('click', () => copyText(terminal?.getSelection()));
$('terminal-paste').addEventListener('click', async () => {
  if (socket?.readyState !== WebSocket.OPEN) { toast(t('Reconnect the terminal before pasting.'), true); return; }
  try { const text = await navigator.clipboard.readText(); if (text) { terminal?.paste(text); terminal?.focus(); } else toast(t('Your clipboard is empty.')); }
  catch { toast(t('Clipboard access was blocked. Focus the terminal and use your browser’s paste command.'), true); }
});
$('terminal-interrupt').addEventListener('click', () => sendInput('\u0003')); $('terminal-reconnect').addEventListener('click', () => { retryCount = 0; connectTerminal(); });
for (const button of $('terminal-keyboard').querySelectorAll('button')) button.addEventListener('click', () => sendInput(button.dataset.key.replace(/\\u001b/g, '\u001b').replace(/\\u0003/g, '\u0003').replace(/\\u0004/g, '\u0004').replace(/\\t/g, '\t')));
$('plan-detail-dialog').addEventListener('close', () => { if (!$('plan-detail-dialog').open) resetPlanView(); scheduleStateRefresh(); });
$('captain-detail-dialog').addEventListener('close', () => { if (!$('captain-detail-dialog').open) resetCaptainView(); scheduleStateRefresh(); });
$('job-detail-dialog').addEventListener('close', scheduleStateRefresh);
$('pr-repair-dialog').addEventListener('close', () => {
  prRepairDetailGeneration++; prRepairDetail = null; prRepairDetailTask = null;
  if (!$('pr-repair-dialog').open) $('pr-repair-dialog').replaceChildren();
  scheduleStateRefresh();
});
for (const action of ['run', 'cancel', 'accept']) $(`plan-${action}`).addEventListener('click', async () => {
  if (!selectedPlan || planActionBusy) return; const id = selectedPlan, generation = planGeneration, auth = authGeneration; planActionBusy = true;
  for (const name of ['run', 'cancel', 'accept']) $(`plan-${name}`).disabled = true; formError('plan-detail-error', '');
  try {
    await api(`/api/plans/${encodeURIComponent(id)}/${action}`, { method: 'POST', body: {} });
    if (!currentPlanView(id, generation, auth)) return;
    await refreshPlanDetail();
    if (!currentPlanView(id, generation, auth)) return;
    await refreshState();
    if (currentPlanView(id, generation, auth)) toast(action === 'run' ? t('Plan started. Each step receives a fresh bounded context.') : action === 'accept' ? t('Plan result marked as reviewed and accepted.') : t('Plan cancellation requested.'));
  } catch (error) { if (currentPlanView(id, generation, auth)) formError('plan-detail-error', error); }
  finally { if (currentPlanView(id, generation, auth)) { planActionBusy = false; for (const name of ['run', 'cancel', 'accept']) $(`plan-${name}`).disabled = false; } }
});
for (const action of ['run', 'cancel']) $(`captain-${action}`).addEventListener('click', async () => {
  if (!selectedCaptain || captainActionBusy) return;
  const id = selectedCaptain, generation = captainGeneration, auth = authGeneration;
  captainActionBusy = true;
  for (const name of ['run', 'cancel']) $(`captain-${name}`).disabled = true;
  formError('captain-detail-error', '');
  try {
    const payload = await api(`/api/captains/${encodeURIComponent(id)}/${action}`, { method: 'POST', body: {} });
    if (!currentCaptainView(id, generation, auth)) return;
    renderCaptainDetail(payload);
    await refreshState();
    if (currentCaptainView(id, generation, auth)) toast(action === 'run' ? t('Captain driver started.') : t('Captain cancellation requested.'));
  } catch (error) { if (currentCaptainView(id, generation, auth)) formError('captain-detail-error', error); }
  finally {
    if (currentCaptainView(id, generation, auth)) {
      captainActionBusy = false;
      const current = renderedCaptain || {};
      $('captain-run').disabled = current.driver_running === true;
      $('captain-cancel').disabled = current.state === 'cancelling' || current.cancel_requested === true;
    }
  }
});
function suspendPage() {
  if (!pageActive) return;
  pageActive = false; hostObservationGeneration++; refreshAgain = false;
  clearTimeout(stateRefreshTimer); clearTimeout(reconnectTimer); reconnectTimer = null;
  // Cancel owned polling only; panel reads and submitted host actions may finish.
  for (const controller of pendingStateReads) controller.abort();
}
function resumePage() {
  departingNavigation = null; pageActive = true; void refreshState();
  if (terminal && socket?.readyState !== WebSocket.OPEN) connectTerminal();
}
window.navigation?.addEventListener('navigate', (event) => {
  if (event.destination.sameDocument || event.downloadRequest != null) return;
  departingNavigation = event; suspendPage();
  event.signal.addEventListener('abort', () => queueMicrotask(() => {
    // A cancelled navigation may resume this document; a superseding one may not.
    if (departingNavigation === event) resumePage();
  }), { once: true });
});
window.addEventListener('pagehide', () => { departingNavigation = null; suspendPage(); });
window.addEventListener('online', () => { void refreshState(); if (terminal && socket?.readyState !== WebSocket.OPEN) connectTerminal(); });
window.addEventListener('offline', () => { hostObservationGeneration++; connectionHealth(false); jobPanel?.markUnavailable(); setTerminalStatus('Offline · waiting to reconnect', 'amber'); });
window.addEventListener('pageshow', (event) => { if (event.persisted) resumePage(); });
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && authenticated) { void refreshState(); if (terminal && socket?.readyState !== WebSocket.OPEN) connectTerminal(); fitTerminal(); } else clearTimeout(stateRefreshTimer); });
window.visualViewport?.addEventListener('resize', fitTerminal); window.addEventListener('resize', fitTerminal);
document.addEventListener('keydown', (event) => { if (event.key === 'Escape') setSidebar(false); });
async function connectOnOpen() {
  let ticket = initialTicket ?? new URLSearchParams(location.hash.slice(1)).get('connect');
  initialTicket = null;
  if (ticket !== null) {
    // Remove the one-use capability before awaiting anything or rendering it.
    history.replaceState(null, '', location.pathname + location.search);
    try { await api('/api/connect', { method: 'POST', body: { ticket, remember: true } }); }
    catch (error) { showLogin(error.message); return; }
    finally { ticket = null; }
  }
  await refreshState();
}
window.addEventListener('hashchange', connectOnOpen);
void connectOnOpen();
onLocaleChange(() => {
  signatures = {};
  if (authenticated) { render(); connectionHealth(snapshotConnected); if (accessData) renderAccess(accessData); }
  updateTaskCount(); updatePlanCount(); updateCaptainCount();
  if (terminalStatusPresentation) {
    const { message, kind, authored } = terminalStatusPresentation;
    setTerminalStatus(message, kind, authored);
  }
  if (terminalOverlayMessage) setTerminalOverlay(terminalOverlayMessage);
});
