import { t, getLocale } from './i18n.js';
// Loaded only when the owner opens a job. Never interpret report or artifact text as HTML.
export function createJobPanel({ $, el, api, formError, statusBadge, jobStatus, jobObservation, providerName, timestamp,
  runningJobStates, completeJobStates, copyText, toast, refreshState, getAuthGeneration, openRelated, openJob }) {
  const stylesheet = el('link'); stylesheet.rel = 'stylesheet';
  stylesheet.href = new URL('./job-detail.css', import.meta.url).href; document.head.append(stylesheet);
  const dialog = $('job-detail-dialog'), panel = $('job-result-panel'), progress = $('job-progress-panel');
  let session = null;
  const alive = (value) => session === value && value?.auth === getAuthGeneration() && dialog.open;
  const endpoint = (value) => `/api/jobs/${encodeURIComponent(value.id)}`;
  const button = (label, action, className = 'button secondary') => {
    const node = el('button', className, label); node.type = 'button'; node.addEventListener('click', action); return node;
  };
  function clear() {
    if (session) for (const url of session.urls) URL.revokeObjectURL(url);
    session = null; panel.replaceChildren(); progress.replaceChildren();
    for (const id of ['job-detail-output', 'job-detail-task', 'job-detail-meta', 'job-detail-note', 'job-detail-observation']) $(id).replaceChildren();
    $('job-output-copy').disabled = true; formError('job-detail-error', '');
    $('job-deliveries').replaceChildren(); $('job-related').disabled = true;
  }
  function close() { clear(); dialog.close(); $('resolve-dialog').close(); }
  function open(job, { initiallyUnavailable = false } = {}) {
    clear();
    session = { id: job.id, auth: getAuthGeneration(), busy: false, action: false, signature: '', progressSignature: '', observationGeneration: 0, preview: 0, urls: new Set() };
    panel.append(el('p', 'result-status', t('Loading report and artifacts…')));
    $('job-raw-details').open = false; renderJob(job);
    if (!dialog.open) dialog.showModal();
    if (initiallyUnavailable) markUnavailable();
    void refresh();
  }
  function renderJob(job) {
    session.job = job;
    renderProgress(session, job);
    $('job-related').disabled = !job.project_id;
    renderOrigin(session);
    const status = jobStatus(job), meta = [statusBadge(status), el('span', '', providerName(job.provider_id)), el('span', '', timestamp(job.created_at)?.toLocaleString(getLocale()) || '')];
    if (job.exit_code !== undefined && job.exit_code !== null) meta.push(el('span', '', t("Exit code {code}", { code: job.exit_code })));
    $('job-detail-meta').replaceChildren(...meta); $('job-detail-task').textContent = job.task || '';
    $('job-detail-observation').textContent = Object.values(jobObservation(job)).join(' · ');
    let output = job.output;
    if (output === undefined && (job.stdout !== undefined || job.stderr !== undefined)) output = [job.stdout, job.stderr].filter(Boolean).join('\n');
    if (output === undefined && job.result !== undefined) output = job.result;
    if (output !== undefined && typeof output !== 'string') output = JSON.stringify(output, null, 2);
    $('job-detail-output').textContent = output || (runningJobStates.has(status) ? t('Waiting for output…') : t('No output was returned.')); $('job-output-copy').disabled = !output;
    $('job-cancel').hidden = !runningJobStates.has(status); $('job-cancel').disabled = session.action || ['cancelling', 'canceling'].includes(status);
    $('job-accept').hidden = !completeJobStates.has(status); $('job-accept').disabled = session.action;
    $('job-resolve').hidden = status !== 'uncertain'; $('job-resolve').disabled = session.action;
    $('job-acknowledge').hidden = !['failed', 'timed_out'].includes(status) || Boolean(job.attention_acknowledged_at || job.resolved_at || job.error_code === 'operator_resolved');
    $('job-acknowledge').disabled = session.action;
    const truncated = job.output_truncated || job.truncated || job.stdout_truncated || job.stderr_truncated;
    const seconds = Number(job.timeout_seconds) || 600, limit = seconds % 60 === 0 ? t("{count} minute", { count: seconds / 60 }) : t("{count} second", { count: seconds });
    const note = status === 'accepted' ? t('You marked this result as reviewed and accepted.') : completeJobStates.has(status) ? t('The process completed. Review the task, evidence and output before accepting the result.') : runningJobStates.has(status) ? t("This job has a {limit} limit. You can close this view while it runs.", { limit }) : t('Review the output and any error before starting another job.');
    const reviewed = job.attention_acknowledged_at ? t(" Failure review recorded: {note}", { note: job.attention_note || '' }) : '';
    $('job-detail-note').textContent = `${note}${reviewed}${truncated ? t(' Output is truncated to the host’s display limit.') : ''}`;
    formError('job-detail-error', ['failed', 'error', 'timed_out', 'timeout', 'uncertain'].includes(status) ? (job.error || job.reason) : '');
  }
  function renderProgress(value, job, unavailable = false) {
    const guidance = job?.observation?.guidance;
    const phases = {
      queued: t('Queued'), executing: t('Executing'), stopping: t('Stopping'),
      review: t('Ready for review'), inspection: t('Inspection needed'),
      finished: t('Finished'), unknown: t('State not confirmed'),
    };
    const actions = {
      wait: t('Wait for the next host update. You can close this view while the job continues.'),
      inspect_output: t('Inspect the output and host state. Quiet output alone does not prove that a job is stuck.'),
      review_result: t('Review the objective, evidence and output before accepting the result.'),
      inspect_effects: t('Inspect process state and workspace changes before submitting another job.'),
      review_failure: t('Review the failure and any effects before starting another job.'),
      none: t('No further action is requested by the recorded job state.'),
    };
    const valid = !unavailable && guidance?.schema_version === 1 &&
      Object.hasOwn(phases, guidance.phase) && Object.hasOwn(actions, guidance.next_action);
    const phase = valid ? guidance.phase : 'unknown';
    const next = valid ? actions[guidance.next_action] : t('Refresh to obtain host guidance. Inspect the retained evidence before taking action.');
    const limit = job?.timeout_seconds, bytes = job?.observation?.output_bytes;
    const related = valid && typeof guidance.related_job_id === 'string' &&
      /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(guidance.related_job_id) && guidance.related_job_id !== value.id
      ? guidance.related_job_id : null;
    const signature = JSON.stringify([getLocale(), phase, next, unavailable, limit, bytes, related]);
    if (value.progressSignature === signature) return;
    value.progressSignature = signature;
    const restoreFocus = progress.contains(document.activeElement) && document.activeElement.dataset.progressAction;
    const heading = el('div', 'task-progress-heading'), badge = el('span', `task-phase task-phase-${phase}`, unavailable ? t('Observation unavailable') : phases[phase]);
    heading.append(el('h3', '', t('Task progress')), badge);
    const action = el('div', 'task-next-step');
    action.append(el('h4', '', t('Next step')), el('p', '', next));
    progress.replaceChildren(heading, action);
    const facts = el('dl', 'task-progress-facts');
    if (typeof limit === 'number' && Number.isFinite(limit) && limit > 0) {
      const fact = el('div'); fact.append(el('dt', '', t('Execution limit')), el('dd', '', t('{count} seconds', { count: new Intl.NumberFormat(getLocale()).format(limit) }))); facts.append(fact);
    }
    if (typeof bytes === 'number' && Number.isSafeInteger(bytes) && bytes >= 0) {
      const fact = el('div'); fact.append(el('dt', '', t('Output received')), el('dd', '', formatBytes(bytes))); facts.append(fact);
    }
    if (facts.childElementCount) progress.append(facts);
    progress.append(el('p', 'task-progress-help', t('Host observations describe execution, not task quality or a completion percentage.')));
    if (related) {
      const link = button(t('Open blocking job'), () => openJob({ id: related, task: t('Loading job…') }), 'text-button');
      link.dataset.progressAction = 'blocker'; progress.append(link);
      if (restoreFocus === 'blocker') link.focus({ preventScroll: true });
    }
  }
  async function refresh() {
    const value = session;
    if (!alive(value) || value.busy) return;
    value.busy = true;
    const observationGeneration = value.observationGeneration;
    try {
      await Promise.all([
        api(endpoint(value)).then((payload) => { if (alive(value) && observationGeneration === value.observationGeneration) renderJob(payload.job || payload); })
          .catch((error) => { if (alive(value) && observationGeneration === value.observationGeneration) { renderProgress(value, value.job, true); $('job-detail-observation').textContent = t('Current observation unavailable. Refresh to check this job.'); formError('job-detail-error', error); } }),
        api(`${endpoint(value)}/result`).then((payload) => {
          if (!alive(value)) return;
          if (String(payload.job_id) !== String(value.id)) throw new Error(t('The host returned a result for another job. Refresh before reviewing.'));
          const signature = JSON.stringify(payload);
          if (value.signature !== signature) { value.signature = signature; renderResult(value, payload); }
          panel.querySelector('.result-error')?.remove();
        }).catch((error) => {
          if (!alive(value)) return;
          if (!value.signature) panel.replaceChildren();
          panel.querySelector('.result-error')?.remove();
          const notice = el('p', 'result-error form-error', t("Report and artifacts unavailable. {error} Raw output remains below.", { error: error.message }));
          notice.setAttribute('role', 'status'); panel.prepend(notice);
        }),
        api(`${endpoint(value)}/deliveries`).then((rows) => {
          if (!alive(value)) return;
          const signature = JSON.stringify([rows, value.job?.origin_job_id]);
          if (value.deliveries !== signature) { value.deliveries = signature; renderDeliveries(value, rows); }
          $('job-deliveries').querySelector('.delivery-error')?.remove();
        }).catch((error) => {
          if (!alive(value)) return;
          $('job-deliveries').querySelector('.delivery-error')?.remove();
          $('job-deliveries').append(el('p', 'delivery-error form-error', t("Background results unavailable. {error}", { error: error.message })));
        }),
      ]);
    } finally { value.busy = false; }
  }
  function renderOrigin(value) {
    const container = $('job-deliveries'), previous = container.querySelector('[data-origin]');
    if (previous && previous.dataset.origin === value.job?.origin_job_id) return;
    previous?.remove();
    if (value.job?.origin_job_id) {
      const link = button(t('Return to original task'), () => openJob({ id: value.job.origin_job_id, task: t('Loading original task…') }), 'text-button');
      link.dataset.origin = value.job.origin_job_id; container.prepend(link);
    }
  }
  function renderDeliveries(value, rows) {
    const container = $('job-deliveries'); container.replaceChildren();
    renderOrigin(value);
    if (!rows.length) return;
    container.append(el('h3', '', t("Background results ({count} unread)", { count: rows.filter((row) => !row.acknowledged_at).length })),
      el('p', 'field-help', t('Open the evidence before accepting a result. Marking it read only clears this notification.')));
    for (const row of rows) {
      const card = el('section', 'result-report'), actions = el('div', 'result-artifact-actions');
      card.append(el('p', '', row.summary), el('p', 'field-help', t("Current status: {status}", { status: row.current_status })));
      actions.append(button(t('Open evidence'), () => openJob({ id: row.child_job_id, task: t('Loading background task…') }), 'text-button'));
      if (!row.acknowledged_at) {
        const seen = button(t('Mark read'), async () => {
          seen.disabled = true;
          try {
            await api(`/api/deliveries/${encodeURIComponent(row.id)}/acknowledge`, { method: 'POST', body: {} });
            if (alive(value)) { value.deliveries = null; await refresh(); }
          } catch (error) { if (alive(value)) formError('job-detail-error', error); }
          finally { if (seen.isConnected) seen.disabled = false; }
        }, 'text-button'); actions.append(seen);
      } else actions.append(el('span', 'field-help', t('Read')));
      card.append(actions); container.append(card);
    }
  }
  function renderResult(value, result) {
    value.preview++;
    panel.replaceChildren();
    const heading = el('div', 'result-heading'); heading.append(el('h3', '', t('Result')));
    const accepted = result.independently_accepted === true;
    const label = accepted ? t('Accepted by owner') : result.report ? t('Needs independent review') :
      runningJobStates.has(jobStatus(result)) ? t('Awaiting a report') : t('No report retained');
    heading.append(el('span', `result-review${accepted ? ' accepted' : ''}`, label));
    panel.append(heading, el('p', 'result-status', accepted ? t('Owner acceptance is recorded separately from the worker report.') : t('A worker report and process completion do not establish that the task succeeded.')));
    for (const notice of result.notices || []) panel.append(el('p', 'result-notice', notice));
    if (result.report) {
      const report = result.report, card = el('section', 'result-report');
      const source = result.report_source ? ` · ${result.report_source}` : '';
      card.append(el('p', 'result-source', t("Worker report{source}", { source })), el('h4', '', String(report.outcome || t('Outcome not reported')).replaceAll('_', ' ')), el('p', 'result-summary', report.summary || t('No summary was provided.')));
      for (const [key, title] of [['evidence', t('Evidence reported')], ['changes', t('Changes reported')], ['blockers', t('Blockers')]]) {
        if (!Array.isArray(report[key]) || !report[key].length) continue;
        const list = el('ul', 'result-list');
        for (const item of report[key]) list.append(el('li', '', item));
        card.append(el('h5', '', title), list);
      }
      panel.append(card);
    } else panel.append(el('p', 'result-status', t('No structured report is available. Inspect the raw output and task evidence.')));
    const artifacts = Array.isArray(result.artifacts) ? result.artifacts : [];
    panel.append(el('h4', 'result-artifacts-heading', t("Artifacts ({count}{extra})", { count: artifacts.length, extra: result.artifacts_truncated ? '+' : '' })));
    if (!artifacts.length) panel.append(el('p', 'result-status', t('No retained artifacts are available for this job.')));
    const list = el('ul', 'result-artifacts'), preview = el('section', 'result-preview'); preview.hidden = true;
    preview.setAttribute('aria-label', t('Artifact preview')); preview.setAttribute('aria-live', 'polite');
    for (const artifact of artifacts) {
      const row = el('li'), copy = el('div', 'result-artifact-copy');
      copy.append(el('strong', '', artifact.name), el('span', '', `${artifact.media_type} · ${formatBytes(artifact.bytes)}`));
      if (artifact.sha256) { const hash = el('span', 'result-hash', `SHA-256 ${artifact.sha256}`); hash.title = artifact.sha256; copy.append(hash); }
      const actions = el('div', 'result-artifact-actions');
      if (artifact.preview_kind === 'text' || (artifact.preview_kind === 'image' && raster(artifact.media_type))) {
        const show = button(t('Preview'), () => loadArtifact(value, artifact, preview, false)); show.setAttribute('aria-label', t("Preview {name}", { name: artifact.name })); actions.append(show);
      }
      const download = button(t('Download'), () => loadArtifact(value, artifact, preview, true), 'text-button'); download.setAttribute('aria-label', t("Download {name}", { name: artifact.name })); actions.append(download);
      row.append(copy, actions); list.append(row);
    }
    panel.append(list, preview);
    if (result.artifacts_truncated) panel.append(el('p', 'result-notice', t('The artifact list reached the host’s display limit. Inspect retained run files for additional outputs.')));
  }
  const raster = (type) => ['image/png', 'image/jpeg', 'image/gif', 'image/webp'].includes(String(type).split(';')[0].toLowerCase());
  const formatBytes = (bytes) => Number.isFinite(bytes) ? bytes < 1024 ? `${bytes} B` : bytes < 1024 ** 2 ? `${(bytes / 1024).toFixed(1)} KiB` : `${(bytes / 1024 ** 2).toFixed(1)} MiB` : t('Size unavailable');
  async function loadArtifact(value, artifact, preview, download) {
    const token = ++value.preview;
    const current = () => alive(value) && token === value.preview && preview.isConnected;
    const heading = el('div', 'result-heading');
    heading.append(el('h4', '', artifact.name), button(t('Close preview'), () => { value.preview++; preview.hidden = true; preview.replaceChildren(); }, 'text-button'));
    preview.hidden = false; preview.replaceChildren(heading, el('p', 'result-status', download ? t('Preparing download…') : t('Loading preview…')));
    try {
      const blob = await api(`${endpoint(value)}/artifacts/${encodeURIComponent(artifact.id)}`, { responseType: 'blob', headers: { Accept: '*/*' } });
      if (!current()) return;
      if (download) {
        // A download is an explicit user action; it is never navigated or embedded.
        const url = URL.createObjectURL(new Blob([blob], { type: 'application/octet-stream' })); value.urls.add(url);
        const link = el('a'); link.href = url; link.download = String(artifact.name || 'artifact').replaceAll(/[\\/]/g, '_'); document.body.append(link); link.click(); link.remove();
        setTimeout(() => { URL.revokeObjectURL(url); value.urls.delete(url); }, 1000);
        preview.replaceChildren(heading, el('p', 'result-status', t('Download started.')));
      } else if (artifact.preview_kind === 'text') {
        const text = await blob.slice(0, 256 * 1024).text();
        if (!current()) return;
        const output = el('pre', 'result-text', text || t('(Empty file)')); output.tabIndex = 0;
        preview.replaceChildren(heading, output);
        if (blob.size > 256 * 1024) preview.append(el('p', 'result-notice', t('Preview limited to the first 256 KiB. Download the file for the full content.')));
      } else {
        if (!raster(blob.type) || blob.size > 8 * 1024 ** 2) throw new Error(t('Inline images must be PNG, JPEG, GIF or WebP up to 8 MiB. Download this artifact to inspect it.'));
        const source = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = () => reject(new Error(t('Could not read image bytes.'))); reader.readAsDataURL(blob); });
        if (!current()) return;
        const image = el('img', 'result-image'); image.alt = artifact.name; image.src = source;
        image.addEventListener('error', () => { if (current()) preview.replaceChildren(heading, el('p', 'form-error', t('The image could not be decoded. Download it to inspect the file.'))); });
        preview.replaceChildren(heading, image);
      }
    } catch (error) { if (current()) { const message = el('p', 'form-error', error.message); message.setAttribute('role', 'alert'); preview.replaceChildren(heading, message); } }
  }
  async function act(action, body = {}) {
    const value = session;
    if (!alive(value) || value.action) return;
    value.action = true; formError('job-detail-error', '');
    const inspection = ['resolve', 'acknowledge'].includes(action);
    for (const name of ['cancel', 'accept', 'resolve', 'acknowledge']) $(`job-${name}`).disabled = true;
    try {
      await api(`${endpoint(value)}/${action}`, { method: 'POST', body });
      if (!alive(value)) return;
      if (inspection) $('resolve-dialog').close();
      value.action = false; await refresh(); await refreshState();
      if (alive(value)) toast(action === 'accept' ? t('Result marked as reviewed and accepted.') : action === 'acknowledge' ? t('Failure review recorded. Original outcome retained.') : action === 'resolve' ? t('Inspection recorded. The workspace queue is released.') : t('Cancellation requested.'));
    } catch (error) { if (alive(value)) formError(inspection ? 'resolve-form-error' : 'job-detail-error', error); }
    finally {
      value.action = false;
      if (alive(value)) for (const name of ['cancel', 'accept', 'resolve', 'acknowledge']) $(`job-${name}`).disabled = false;
    }
  }
  $('job-output-copy').addEventListener('click', () => copyText($('job-detail-output').textContent, t('Job output copied.')));
  $('job-related').addEventListener('click', () => { if (alive(session) && session.job?.project_id) openRelated(session.job); });
  for (const action of ['cancel', 'accept']) $(`job-${action}`).addEventListener('click', () => act(action));
  for (const action of ['resolve', 'acknowledge']) $(`job-${action}`).addEventListener('click', () => {
    if (!alive(session) || session.action) return;
    session.inspection = action;
    const acknowledge = action === 'acknowledge';
    $('resolve-eyebrow').textContent = acknowledge ? t('FAILED EXECUTION') : t('UNCERTAIN EXECUTION');
    $('resolve-title').textContent = acknowledge ? t('Record your failure review') : t('Record your inspection');
    $('resolve-description').textContent = acknowledge ? t('Record what you checked. This removes the job from Attention while retaining its failed or timed-out status, output and error. It does not accept or retry the job.') : t('First inspect the host for any active process and workspace changes. Record what you verified. This releases blocked jobs in this workspace; it does not rerun or accept this job.');
    $('resolve-submit').textContent = acknowledge ? t('Record failure review') : t('Record and release queue');
    $('resolve-note').value = ''; formError('resolve-form-error', ''); $('resolve-dialog').showModal();
  });
  $('resolve-form').addEventListener('submit', async (event) => {
    event.preventDefault(); const submit = $('resolve-form').querySelector('[type=submit]');
    if (submit.disabled) return;
    const note = $('resolve-note').value.trim();
    if (note.length < 10) { formError('resolve-form-error', t('Record at least 10 characters describing your inspection.')); return; }
    if (!alive(session) || !['resolve', 'acknowledge'].includes(session.inspection)) return;
    submit.disabled = true; try { await act(session.inspection, { note }); } finally { submit.disabled = false; }
  });
  function markUnavailable() {
    if (!alive(session)) return;
    session.observationGeneration++;
    renderProgress(session, session.job, true);
    $('job-detail-observation').textContent = t('Current observation unavailable. Refresh to check this job.');
  }
  dialog.addEventListener('close', clear);
  return { open, close, refresh, markUnavailable };
}
