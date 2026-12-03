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
  } catch (e) { /* server restarting: try again on the next tick */ }
}

const COLUMNS = [
  ['queued', 'Queued'], ['running', 'Running'], ['needs_you', 'Needs you'], ['done', 'Done'],
];

function roleName(id) { return (state.roles.find((r) => r.id === id) || {}).name || 'No role'; }

function render() {
  $('#version').textContent = 'v' + state.version;
  const provs = Object.values(state.providers);
  $('#providers').innerHTML = provs.map((p) =>
    `<span class="pill ${p.ok ? 'ok' : 'missing'}">${esc(p.name)}: ${esc(p.text)}</span>`).join('');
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
