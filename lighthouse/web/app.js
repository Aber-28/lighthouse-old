// Lighthouse web page: polls /api/state and draws roles, the task board, approvals and skills.
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = (n) => '$' + (n || 0).toFixed(2);
const ago = (t) => { const s = Date.now() / 1000 - t; return s < 60 ? 'just now' : s < 3600 ? Math.floor(s / 60) + ' min ago' : s < 86400 ? Math.floor(s / 3600) + ' h ago' : Math.floor(s / 86400) + ' d ago'; };

let state = { roles: [], tasks: [], skills: [], providers: {} };
let lastJson = '';
let openDetail = null;

async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Lighthouse': '1' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Something went wrong (' + r.status + ')');
  return data;
}

async function refresh() {
  try {
    const json = JSON.stringify(await api('/api/state'));
    if (json !== lastJson) { lastJson = json; state = JSON.parse(json); render(); }
    if (openDetail) showDetail(openDetail, true);
  } catch (e) { if (!(e instanceof TypeError && /fetch/i.test(e.message))) console.error(e); }
}

const COLUMNS = [
  ['queued', 'Queued'], ['running', 'Running'], ['needs_you', 'Needs you'], ['done', 'Done'],
];

function roleName(id) { return (state.roles.find((r) => r.id === id) || {}).name || 'No role'; }

function render() {
  $('#version').textContent = 'v' + state.version;
  const provs = Object.values(state.providers);
  $('#providers').innerHTML = Object.entries(state.providers).map(([k, p]) => {
    const t = toolStage(k, p);
    const label = { missing: 'not installed · Install', installing: 'installing' + (p.job?.progress != null ? ` ${Math.round(p.job.progress)}%` : '…'),
      installed: 'installed, not signed in · Sign in', signing: 'signing in…', ready: 'signed in', unknown: p.text }[t];
    return `<button class="pill ${p.ok ? 'ok' : 'missing'}" data-tool="${k}" title="Click to ${p.ok ? 'manage' : t === 'missing' ? 'install' : 'sign in'}">${esc(p.name)}: ${esc(label)}</button>`;
  }).join('');
  if ($('#tool-dialog').open) renderTool();
  const problems = provs.filter((p) => !p.ok);
  $('#signin').hidden = !problems.length;
  $('#signin').innerHTML = problems.map((p) => `<p><b>${esc(p.name)} ${esc(p.text)}.</b> ${esc(p.help)}</p>`).join('')
    + '<p class="small muted">Lighthouse only runs agents on your own sign-ins, never on API keys.</p>';

  $('#roles').innerHTML = state.roles.map((r) => {
    const pct = r.budget > 0 ? Math.min(100, (r.spent / r.budget) * 100) : 0;
    const status = r.working_on ? `Working on #${r.working_on}` : 'Idle';
    return `<button class="card role" data-role="${r.id}">
      <div class="row between"><strong>${esc(r.name)}</strong><span class="muted small">${status}</span></div>
      <div class="muted small">${esc(r.job)}</div>
      ${r.budget > 0 ? `<div class="bar"><div style="width:${pct}%" class="${pct >= 100 ? 'over' : ''}"></div></div>
      <div class="row between small muted"><span>Est. spend / budget</span><span class="mono">${money(r.spent)} / ${money(r.budget)}</span></div>`
      : `<div class="row between small muted"><span>Est. spend this month</span><span class="mono">${money(r.spent)}</span></div>`}
      <div class="small muted">${r.provider === 'codex' ? 'Codex' : 'Claude Code'}${r.model ? ' · ' + esc(r.model) : ''} · ${r.access === 'full' ? 'full access' : 'safe'} · ${r.skills} skill${r.skills === 1 ? "" : "s"}</div>
    </button>`;
  }).join('') || '<p class="muted">No roles yet.</p>';

  $('#board').innerHTML = COLUMNS.map(([key, title]) => {
    const tasks = state.tasks.filter((t) => key === 'done' ? (t.status === 'done' || t.status === 'failed') : t.status === key)
      .sort((a, b) => key === 'queued' ? a.id - b.id : b.updated - a.updated).slice(0, key === 'done' ? 25 : 100);
    return `<section class="column"><h3>${title} <span class="muted small">${tasks.length}</span></h3>
      ${tasks.map((t) => `<button class="card task ${t.status}" data-task="${t.id}">
        <div class="task-title">${esc(t.title)}</div>
        <div class="row wrap gap6">
          <span class="tag">${esc(roleName(t.role_id))}</span>
          ${t.status === 'failed' ? '<span class="tag bad">Failed</span>' : ''}
          ${t.cost ? `<span class="mono small muted">${money(t.cost)}</span>` : t.tokens ? `<span class="mono small muted">${t.tokens.toLocaleString()} tok</span>` : ''}
          <span class="small muted">#${t.id}</span>
        </div></button>`).join('') || '<p class="muted small empty">Nothing here</p>'}
    </section>`;
  }).join('');

  const notes = {}; document.querySelectorAll('[data-note]').forEach((n) => { notes[n.dataset.note] = n.value; });
  const focused = document.activeElement?.dataset?.note;
  const waiting = state.tasks.filter((t) => t.status === 'needs_you');
  $('#approvals').innerHTML = waiting.map((t) => `<div class="card ask">
      <div class="small muted">#${t.id} · ${esc(roleName(t.role_id))} · ${esc(t.title)}</div>
      <div class="question">${esc(t.question)}</div>
      <input class="note" data-note="${t.id}" placeholder="Optional note for the agent" aria-label="Note for task ${t.id}">
      <div class="row gap8"><button class="primary grow" data-approve="${t.id}">Approve</button><button class="ghost grow" data-decline="${t.id}">Decline</button></div>
    </div>`).join('') || '<p class="muted small">Nothing is waiting for you.</p>';

  document.querySelectorAll('[data-note]').forEach((n) => { if (notes[n.dataset.note]) n.value = notes[n.dataset.note]; if (n.dataset.note === focused) n.focus(); });

  $('#skills').innerHTML = state.skills.slice(0, 12).map((s) => `<button class="skill" data-skill-role="${s.role_id}" data-skill="${esc(s.name)}">
      <span class="mono">${esc(s.name)}</span><span class="small muted">${esc(s.role)} · ${ago(s.mtime)}${s.about ? ' · ' + esc(s.about) : ''}</span></button>`).join('')
    || '<p class="muted small">Agents save what they learn here as they finish tasks.</p>';
}

// Task detail
async function showDetail(id, quiet) {
  let t;
  try { t = await api('/api/tasks/' + id); } catch (e) { if (!quiet) alert(e.message); return; }
  openDetail = id;
  const html = `<h3>#${t.id} ${esc(t.title)}</h3>
    <div class="row wrap gap8 small muted"><span class="tag">${esc(roleName(t.role_id))}</span><span>${t.status.replace('_', ' ')}</span>
      <span class="mono">${money(t.cost)} · ${t.tokens.toLocaleString()} tokens</span>${t.parent_id ? `<span>from #${t.parent_id}</span>` : ''}</div>
    ${t.details ? `<h4>Details</h4><pre>${esc(t.details)}</pre>` : ''}
    ${t.output ? `<h4>Result</h4><pre>${esc(t.output)}</pre>` : ''}
    <h4>Activity</h4><div class="log">${t.log.map((l) => `<div class="log-${l.kind}"><span class="muted mono">${new Date(l.ts * 1000).toLocaleTimeString()}</span> <b>${esc(l.kind)}</b> ${esc(l.text)}</div>`).join('')}</div>
    <div class="row gap8 end">
      ${['queued', 'running', 'needs_you'].includes(t.status) ? `<button class="ghost danger" data-cancel="${t.id}">Cancel task</button>` : ''}
      ${['done', 'failed'].includes(t.status) ? `<button class="ghost" data-retry="${t.id}">Run again</button>` : ''}
    </div>`;
  const box = $('#detail');
  if (box.innerHTML !== html) {
    const log = box.querySelector('.log'); const atEnd = !log || log.scrollTop + log.clientHeight >= log.scrollHeight - 10;
    box.innerHTML = html;
    const nl = box.querySelector('.log'); if (atEnd && nl) nl.scrollTop = nl.scrollHeight;
  }
  if (!$('#detail-dialog').open) $('#detail-dialog').showModal();
}
$('#detail-dialog').addEventListener('close', () => { openDetail = null; });

async function showSkill(roleId, name) {
  const s = await api(`/api/skill?role=${roleId}&name=${encodeURIComponent(name)}`);
  openDetail = null;
  $('#detail').innerHTML = `<h3 class="mono">${esc(s.name)}</h3><p class="small muted">Written by ${esc(s.role)}. It lives in that role's skills folder; edit or delete the file to change it.</p><pre>${esc(s.content)}</pre>`;
  if (!$('#detail-dialog').open) $('#detail-dialog').showModal();
}

// Installing and signing in Claude Code / Codex. Both follow the same steps:
// not installed → installing (progress bar) → installed, not signed in → signing in → signed in.
let openTool = null;
const submitting = {};   // cli -> log length when a code was sent; the form stays locked until Claude answers
const lastLine = (log) => (log || '').split(/\n|> /).map((l) => l.trim()).filter(Boolean).pop() || '';

function toolStage(cli, p) {
  const j = p.job, running = j && j.status === 'running';
  if (running && j.kind === 'install') return 'installing';
  if (running && j.kind === 'login') return 'signing';
  if (p.ok) return 'ready';
  if (p.text === 'not installed') return 'missing';
  if (p.text === 'installed, not signed in') return 'installed';
  return 'unknown';
}

const bar = (pct) => pct == null
  ? '<div class="progress indeterminate" role="progressbar" aria-label="Working"><div></div></div>'
  : `<div class="progress" role="progressbar" aria-valuenow="${Math.round(pct)}" aria-valuemin="0" aria-valuemax="100"><div style="width:${pct}%"></div></div>`;
const mmss = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;

function stepper(stage) {
  const steps = [['Install', ['missing', 'installing']], ['Sign in', ['installed', 'signing']], ['Ready', ['ready']]];
  const at = steps.findIndex(([, st]) => st.includes(stage));
  return `<ol class="stepper">${steps.map(([name], i) => `<li class="${i < at ? 'done' : i === at ? 'now' : ''}">${name}</li>`).join('')}</ol>`;
}

function renderTool() {
  const cli = openTool, p = state.providers[cli];
  if (!p) return;
  const j = p.job || {};
  const stage = toolStage(cli, p);
  if (cli in submitting && (stage !== 'signing' || ((j.log || '').length > submitting[cli] && j.needs_code && !j.code_sent))) delete submitting[cli];
  let body = `<h3>${esc(p.name)}</h3>${stepper(stage)}`;

  if (stage === 'missing') {
    body += `<p>${esc(p.name)} is not installed on this computer yet. Lighthouse installs it for your user only, no admin password needed.</p>`;
    if (j.status === 'failed' && j.kind === 'install') body += `<p class="error">${esc(j.error)}</p>`;
    body += `<button class="primary" data-tool-install="${cli}">${j.status === 'failed' ? 'Try again' : 'Install ' + esc(p.name)}</button>`;
  } else if (stage === 'installing') {
    body += `<p><b>Installing ${esc(p.name)}…</b></p>${bar(j.progress)}
      <p class="small muted row between"><span>${esc(j.step)}</span><span class="mono">${mmss(j.elapsed || 0)}</span></p>
      <p class="small muted">This usually takes a minute or two.</p>
      <button class="ghost danger" data-tool-cancel="${cli}">Cancel</button>`;
  } else if (stage === 'installed') {
    body += `<p class="success">✓ ${esc(p.name)} is installed.</p><p>Now sign in with your ${cli === 'claude' ? 'Claude subscription' : 'ChatGPT account'}. Agents only ever use your sign-in, never an API key.</p>`;
    if (j.status === 'failed' && j.kind === 'login') body += `<p class="error">${esc(j.error)}</p>`;
    body += `<button class="primary" data-tool-login="${cli}">Sign in</button>`;
  } else if (stage === 'signing' && (cli in submitting || (cli === 'claude' && j.code_sent))) {
    body += `<p><b>Signing in…</b></p>${bar(null)}<p class="small muted">Checking your code with Anthropic. This takes a few seconds.</p>`;
  } else if (stage === 'signing' && cli === 'claude') {
    const msg = lastLine(j.log);
    body += j.url ? `<ol class="steps"><li><a class="button primary" href="${esc(j.url)}" target="_blank" rel="noopener">Open the Claude sign-in page</a></li>
        <li>Sign in with your Claude account and approve. Use your Claude subscription, not the Console.</li>
        <li>Copy the code it shows you and paste it here:</li></ol>
        <form class="row gap8" id="code-form"><input id="tool-code" class="note" placeholder="Paste the code" aria-label="Sign-in code" autocomplete="off" required><button class="primary">Sign in</button></form>
        ${msg && !/paste code|visit:|^https/i.test(msg) ? `<p class="error small">${esc(msg)}</p>` : ''}`
      : `<p><b>Starting the sign-in…</b></p>${bar(null)}`;
    body += `<button class="ghost danger" data-tool-cancel="${cli}">Cancel</button>`;
  } else if (stage === 'signing') {
    body += j.url || j.code ? `<ol class="steps"><li><a class="button primary" href="${esc(j.url || 'https://auth.openai.com/codex/device')}" target="_blank" rel="noopener">Open the ChatGPT sign-in page</a></li>
        <li>Sign in with your ChatGPT account and enter this code:</li></ol>
        <p class="device-code mono">${esc(j.code || '…')}</p>
        <p><b>Waiting for you to finish on the ChatGPT page…</b></p>${bar(null)}
        <p class="small muted">This window moves on by itself when you're done.</p>`
      : `<p><b>Starting the sign-in…</b></p>${bar(null)}`;
    body += `<button class="ghost danger" data-tool-cancel="${cli}">Cancel</button>`;
  } else if (stage === 'ready') {
    body += `<p class="success">✓ Signed in. Agents on ${esc(p.name)} are ready to work.</p>
      <button class="ghost" data-tool-login="${cli}">Sign in again</button>`;
  } else {
    body += `<p class="error">${esc(p.text)}</p><button class="primary" data-tool-login="${cli}">Sign in</button>`;
  }
  if (j.log) body += `<details><summary class="small muted">Details</summary><pre class="tool-log">${esc(j.log)}</pre></details>`;

  const box = $('#tool');
  const typed = $('#tool-code')?.value || '';
  const wasOpen = box.querySelector('details')?.open;
  if (box.dataset.last !== body) {
    box.dataset.last = body; box.innerHTML = body;
    if ($('#tool-code') && typed) $('#tool-code').value = typed;
    if (wasOpen && box.querySelector('details')) box.querySelector('details').open = true;
    const log = box.querySelector('.tool-log'); if (log) log.scrollTop = log.scrollHeight;
  }
}
function showTool(cli) { openTool = cli; $('#tool').dataset.last = ''; renderTool(); if (!$('#tool-dialog').open) $('#tool-dialog').showModal(); }
$('#tool-dialog').addEventListener('close', () => { openTool = null; });
setInterval(() => { if (openTool) refresh(); }, 1000);

// Sending the Claude code: lock the form at once, so it can't be sent twice while Anthropic checks it.
document.addEventListener('submit', async (ev) => {
  if (ev.target.id !== 'code-form') return;
  ev.preventDefault();
  const cli = openTool, code = $('#tool-code').value.trim();
  if (!code || cli in submitting) return;
  submitting[cli] = (state.providers[cli].job?.log || '').length;
  renderTool();
  try { await api(`/api/tools/${cli}/code`, { code }); } catch (e) { delete submitting[cli]; alert(e.message); }
  refresh();
});

// Forms
function formError(form, msg) { const p = form.querySelector('.error'); p.textContent = msg || ''; p.hidden = !msg; }

function openTaskForm() {
  if (!state.roles.length) return openRoleForm();
  const f = $('#task-form');
  f.reset(); formError(f);
  f.elements.role_id.innerHTML = state.roles.map((r) => `<option value="${r.id}">${esc(r.name)} (${r.provider === 'codex' ? 'Codex' : 'Claude Code'})</option>`).join('');
  $('#task-dialog').showModal();
}

function openRoleForm(role) {
  const f = $('#role-form');
  f.reset(); formError(f);
  for (const k of ['id', 'name', 'job', 'provider', 'model', 'access', 'budget']) f.elements[k].value = role ? (role[k] ?? '') : (k === 'provider' ? 'claude' : k === 'access' ? 'safe' : '');
  if (role && !role.budget) f.elements.budget.value = '';
  $('#role-delete').hidden = !role;
  f.querySelector('h3').textContent = role ? 'Edit ' + role.name : 'New role';
  $('#role-dialog').showModal();
}

$('#task-form').addEventListener('submit', async (ev) => {
  const f = ev.target;
  if (ev.submitter?.value !== 'ok') return;
  ev.preventDefault();
  try {
    await api('/api/tasks', { title: f.elements.title.value, details: f.elements.details.value, role_id: +f.elements.role_id.value });
    $('#task-dialog').close(); refresh();
  } catch (e) { formError(f, e.message); }
});

$('#role-form').addEventListener('submit', async (ev) => {
  const f = ev.target, action = ev.submitter?.value;
  if (action === 'cancel') return;
  ev.preventDefault();
  try {
    if (action === 'delete') {
      if (!confirm('Delete this role? Its skills folder stays on disk.')) return;
      await api(`/api/roles/${f.elements.id.value}/delete`, {});
    } else {
      await api('/api/roles', { id: f.elements.id.value ? +f.elements.id.value : null, name: f.elements.name.value, job: f.elements.job.value, provider: f.elements.provider.value, model: f.elements.model.value, access: f.elements.access.value, budget: f.elements.budget.value || 0 });
    }
    $('#role-dialog').close(); refresh();
  } catch (e) { formError(f, e.message); }
});

// Clicks
document.addEventListener('click', async (ev) => {
  const el = ev.target.closest('button');
  if (!el) return;
  const d = el.dataset;
  try {
    if (el.id === 'new-task') openTaskForm();
    else if (el.id === 'new-role') openRoleForm();
    else if (d.role) openRoleForm(state.roles.find((r) => r.id === +d.role));
    else if (d.task) showDetail(+d.task);
    else if (d.tool) showTool(d.tool);
    else if (d.toolInstall || d.toolLogin || d.toolCancel) {
      const cli = d.toolInstall || d.toolLogin || d.toolCancel;
      el.disabled = true; el.textContent = d.toolCancel ? 'Cancelling…' : 'Starting…';
      await api(`/api/tools/${cli}/${d.toolInstall ? 'install' : d.toolLogin ? 'login' : 'cancel'}`, {});
      await refresh();
    }
    else if (d.skill) showSkill(+d.skillRole, d.skill);
    else if (d.approve || d.decline) {
      const id = +(d.approve || d.decline);
      const note = document.querySelector(`[data-note="${id}"]`)?.value || '';
      el.disabled = true;
      await api(`/api/tasks/${id}/answer`, { approve: !!d.approve, note });
      refresh();
    } else if (d.cancel) { if (confirm('Cancel this task?')) { await api(`/api/tasks/${d.cancel}/cancel`, {}); refresh(); } }
    else if (d.retry) { await api(`/api/tasks/${d.retry}/retry`, {}); refresh(); }
  } catch (e) { alert(e.message); el.disabled = false; }
});

refresh();
setInterval(refresh, 2000);
