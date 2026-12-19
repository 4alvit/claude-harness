import { t, getLocale } from './i18n.js';
// Optional review UI. Candidate text remains inert, even when it contains HTML.
export function createComparisonPanel({ el, api, getAuthGeneration, openJob }) {
  const style = el('link'); style.rel = 'stylesheet';
  style.href = new URL('./comparisons.css', import.meta.url).href; document.head.append(style);
  const dialog = el('dialog', 'dialog comparison-dialog'); dialog.id = 'comparison-dialog';
  dialog.setAttribute('aria-labelledby', 'comparison-title'); document.body.append(dialog);
  let session = null;
  const pendingCreates = new Map(), encoder = new TextEncoder();
  const alive = (value) => value === session && value.auth === getAuthGeneration() && dialog.open;
  const button = (text, action, className = 'button secondary') => {
    const node = el('button', className, text); node.type = 'button';
    node.addEventListener('click', action); return node;
  };
  function close() { session = null; dialog.replaceChildren(); dialog.close(); }
  dialog.addEventListener('close', () => { if (!dialog.open) { session = null; dialog.replaceChildren(); } });
  function field(parent, label, input, id) {
    input.id = id; const title = el('label', '', label); title.htmlFor = id; parent.append(title, input); return input;
  }
  function byteLimit(input, limit) {
    input.maxLength = limit;
    input.addEventListener('input', () => input.setCustomValidity(encoder.encode(input.value).length > limit ? t("Use at most {limit} UTF-8 bytes.", { limit }) : ''));
  }
  async function perform(value, action) {
    if (!alive(value) || value.busy) return;
    value.busy = true; value.error.textContent = ''; value.error.hidden = true;
    for (const input of dialog.querySelectorAll('input, select, textarea, button[type=submit]')) input.disabled = true;
    try { await action(); }
    catch (error) { if (alive(value)) { value.error.textContent = error.message; value.error.hidden = false; } }
    finally {
      value.busy = false;
      if (alive(value)) for (const input of dialog.querySelectorAll('input, select, textarea, button[type=submit]')) input.disabled = false;
    }
  }
  async function loadHistory(value) {
    const rows = await api('/api/comparisons'); if (!alive(value)) return;
    value.history.replaceChildren(el('h3', '', t('Saved comparisons')));
    const saved = rows.filter((row) => row.project_id === value.project.id);
    if (!saved.length) value.history.append(el('p', 'field-help', t('No comparisons saved for this workspace.')));
    for (const row of saved) value.history.append(button(`${row.status === 'voted' ? t('Reviewed') : t('Awaiting vote')} · ${row.criterion || row.id}`, () => perform(value, async () => {
      const comparison = await api(`/api/comparisons/${encodeURIComponent(row.id)}`);
      if (alive(value)) render(value, comparison);
    }), 'text-button comparison-saved'));
  }
  function render(value, comparison) {
    value.create.hidden = true; value.review.replaceChildren();
    const content = value.review;
    content.append(el('h3', '', comparison.criterion), el('p', 'job-detail-task', comparison.task));
    content.append(el('p', 'field-help', t('Provider and job identities are hidden until you vote. Text can still identify its author. Matching prompts and time limits do not prove matching repository state or tool access.')));
    const grid = el('div', 'comparison-grid');
    for (const candidate of comparison.candidates) {
      const card = el('section', 'comparison-candidate'); card.setAttribute('aria-label', t("Candidate {label}", { label: candidate.label }));
      card.append(el('h3', '', t("Candidate {label}", { label: candidate.label })));
      const text = el('pre', 'comparison-text', candidate.text); text.tabIndex = 0; card.append(text);
      for (const check of candidate.checks || []) card.append(el('p', 'field-help', `${check.name}: ${check.status.replaceAll('_', ' ')}`));
      grid.append(card);
    }
    content.append(grid);
    if (comparison.status === 'voted') {
      content.append(el('h3', '', comparison.vote.choice === 'tie' ? t('Vote: tie') : t("Vote: Candidate {label}", { label: comparison.vote.choice })),
        el('p', '', comparison.vote.note), el('p', 'field-help', t('This vote is a preference record. It does not accept either job.')));
      for (const [label, identity] of Object.entries(comparison.reveal || {})) {
        const card = el('section', 'comparison-reveal');
        card.append(el('strong', '', `${label}: ${identity.provider_id}`), button(t('Open source job'), () => { close(); openJob({ id: identity.job_id, task: t('Loading source job…') }); }, 'text-button'));
        const evidence = el('details'), title = el('summary', '', t('Frozen evidence hashes')); evidence.append(title);
        for (const key of ['job_id', 'provider_policy_sha256', 'result_sha256', 'stdout_sha256', 'stderr_sha256']) evidence.append(el('p', 'comparison-hash', `${key}: ${identity[key]}`));
        card.append(evidence); content.append(card);
      }
    } else {
      const form = el('form'), choices = el('select');
      choices.required = true;
      const placeholder = el('option', '', t('Choose a result or a tie')); placeholder.value = ''; placeholder.disabled = true; placeholder.selected = true; choices.append(placeholder);
      for (const [key, text] of [['A', t('Candidate A')], ['B', t('Candidate B')], ['tie', t('Tie')]]) { const option = el('option', '', text); option.value = key; choices.append(option); }
      field(form, t('Which result best meets your criterion?'), choices, 'comparison-choice');
      const note = field(form, t('Evidence and reason for your choice'), el('textarea'), 'comparison-note');
      note.required = true; note.minLength = 10; note.rows = 3; byteLimit(note, 2048);
      const submit = el('button', 'button primary', t('Save vote and reveal sources')); submit.type = 'submit'; form.append(submit);
      form.addEventListener('submit', (event) => {
        event.preventDefault(); const choice = choices.value, reason = note.value.trim();
        void perform(value, async () => {
          const result = await api(`/api/comparisons/${encodeURIComponent(comparison.id)}/vote`, { method: 'POST', body: { choice, note: reason } });
          if (alive(value)) { render(value, result); await loadHistory(value); }
        });
      }); content.append(form);
    }
    content.append(button(t('New comparison'), () => { if (!value.busy) { value.review.replaceChildren(); value.create.hidden = false; } }));
  }
  function open(project, jobs) {
    close();
    const value = { project, auth: getAuthGeneration(), busy: false }; session = value;
    const header = el('div', 'dialog-header'), title = el('h2', '', t('Compare results')); title.id = 'comparison-title';
    header.append(title, button(t('Close'), close, 'text-button'));
    value.error = el('p', 'form-error'); value.error.setAttribute('role', 'alert'); value.error.hidden = true;
    value.create = el('form'); value.review = el('section'); value.history = el('section', 'comparison-history');
    dialog.append(header, value.create, value.review, value.error, value.history);
    value.create.append(el('p', 'dialog-description', t('Compare two completed answers to the same task. Define your criterion before reading them. This uses existing results and starts no workers.')));
    const eligible = jobs.filter((job) => ['completed', 'accepted'].includes(job.status));
    const inputs = [0, 1].map((index) => {
      const select = el('select'); select.required = true;
      for (const job of eligible) { const option = el('option', '', `${job.provider_id} · ${job.task} · ${job.id}`); option.value = job.id; select.append(option); }
      select.selectedIndex = Math.min(index, eligible.length - 1);
      return field(value.create, t("Source job {number}", { number: index + 1 }), select, `comparison-job-${index + 1}`);
    });
    const criterion = field(value.create, t('Evaluation criterion'), el('textarea'), 'comparison-criterion');
    criterion.required = true; criterion.rows = 2; byteLimit(criterion, 512);
    criterion.placeholder = t('For example: Correctness, completeness of evidence, and a reproducible test.');
    const submit = el('button', 'button primary', t('Hide sources and compare')); submit.type = 'submit'; value.create.append(submit);
    if (eligible.length < 2) { submit.disabled = true; value.create.append(el('p', 'field-help', t('You need two successful jobs in this workspace with exactly the same task and time limit.'))); }
    value.create.addEventListener('submit', (event) => {
      event.preventDefault();
      const request = { job_ids: inputs.map((input) => input.value), criterion: criterion.value.trim() };
      const signature = JSON.stringify([value.project.id, [...request.job_ids].sort((a, b) => a.localeCompare(b)), request.criterion]);
      if (!pendingCreates.has(signature)) pendingCreates.set(signature, crypto.randomUUID());
      const key = pendingCreates.get(signature);
      void perform(value, async () => {
        const result = await api('/api/comparisons', { method: 'POST', body: { ...request, idempotency_key: key } });
        if (alive(value)) { pendingCreates.delete(signature); render(value, result); await loadHistory(value); }
      });
    });
    dialog.showModal(); loadHistory(value).catch((error) => { if (alive(value)) { value.error.textContent = error.message; value.error.hidden = false; } });
  }
  return { open, close };
}
