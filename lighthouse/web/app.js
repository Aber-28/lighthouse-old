// Lighthouse web page: first-run setup wizard, then the team, the board, approvals and skills.
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = (n) => '$' + (n || 0).toFixed(2);
const ago = (t) => { const s = Date.now() / 1000 - t; return s < 60 ? 'just now' : s < 3600 ? Math.floor(s / 60) + ' min ago' : s < 86400 ? Math.floor(s / 3600) + ' h ago' : Math.floor(s / 86400) + ' d ago'; };
const AI = { claude: 'Claude Code', codex: 'Codex' };

const LOOKS = [
  { id: 'harbour', label: 'Harbour', about: 'Calm, light and clear', colors: ['#F7F5EF', '#0F6B63', '#E39A2D', '#1C1B18'] },
  { id: 'nightwatch', label: 'Night Watch', about: 'Deep navy with the lamp\'s amber', colors: ['#0D1522', '#142033', '#F2A93B', '#E6EBF2'] },
  { id: 'comic', label: 'Comic', about: 'Ink outlines, halftone and bold type', colors: ['#FFF6DE', '#D7261E', '#FFD23F', '#111111'] },
  { id: 'terminal', label: 'Terminal', about: 'Green phosphor on black', colors: ['#050805', '#0A110A', '#39FF88', '#B8FFC8'] },
  { id: 'synthwave', label: 'Synthwave', about: 'Neon pink and cyan on violet', colors: ['#170B2E', '#221040', '#FF4FD8', '#3EF2FF'] },
  { id: 'paper', label: 'Paper', about: 'Warm, editorial, serif headings', colors: ['#F3EEE3', '#FBF8F1', '#8C2F39', '#2A241C'] },
];

let state = { roles: [], tasks: [], skills: [], providers: {}, setup: { done: true, themes: [] } };
let lastJson = '';
let openDetail = null;

async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Lighthouse': '1' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  if (r.status === 403 && path === '/api/state') { location.reload(); return {}; }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Something went wrong (' + r.status + ')');
  return data;
}

async function refresh() {
  try {
    const json = JSON.stringify(await api('/api/state'));
    if (json !== lastJson) { lastJson = json; state = JSON.parse(json); draw(); }
    if (openDetail) showDetail(openDetail, true);
  } catch (e) { if (!(e instanceof TypeError && /fetch/i.test(e.message))) console.error(e); }
}

function applyLook(id) { document.documentElement.dataset.theme = id; }

function draw() {
  applyLook(!state.setup.done && wiz.look ? wiz.look : state.setup.theme);
  const wizardOn = !state.setup.done;
  $('#wizard').hidden = !wizardOn;
  $('#app').hidden = wizardOn;
  if (wizardOn) renderWizard(); else render();
  if ($('#tool-dialog').open) renderTool();
  if ($('#settings-dialog').open) renderSettings();
}

const roleById = (id) => state.roles.find((r) => r.id === id);
const roleName = (id) => (roleById(id) || {}).name || 'Nobody';

// Turns an agent's reply into plain text: anything technical (code blocks) goes behind "Technical details".
function plain(text) {
  const parts = String(text || '').split(/```[\w-]*\n?([\s\S]*?)```/g);
  let html = '', tech = '';
  parts.forEach((p, i) => { if (i % 2) tech += p.trim() + '\n\n'; else html += esc(p); });
  html = `<div class="result">${html.trim() || '<span class="muted">No summary.</span>'}</div>`;
  if (tech.trim()) html += `<details><summary class="small muted">Technical details</summary><pre>${esc(tech.trim())}</pre></details>`;
  return html;
}

function providerPills() {
  return Object.entries(state.providers).map(([k, p]) => {
    const t = toolStage(k, p);
    if (p.limited_until && p.ok) {
      const at = new Date(p.limited_until * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      return `<button class="pill limit" data-tool="${k}" title="Other agents use the other AI until then">${esc(p.name)}: limit reached, back ~${at}</button>`;
    }
    const label = { missing: 'not installed · Install', installing: 'installing' + (p.job?.progress != null ? ` ${Math.round(p.job.progress)}%` : '…'),
      installed: 'installed, not signed in · Sign in', signing: 'signing in…', ready: 'signed in', unknown: p.text }[t];
    return `<button class="pill ${p.ok ? 'ok' : 'missing'}" data-tool="${k}">${esc(p.name)}: ${esc(label)}</button>`;
  }).join('');
}

const COLUMNS = [['queued', 'Queued'], ['running', 'Working'], ['needs_you', 'Needs you'], ['done', 'Done']];
const KIND = { review: 'Review', hire: 'Hire' };

function render() {
  $('#version').textContent = 'v' + state.version;
  $('#update-dot').hidden = !state.update?.available;
  $('#open-update').title = state.update?.available ? `Version ${state.update.latest} is ready` : 'Check for updates';
  $('#providers').innerHTML = providerPills();
  const problems = Object.values(state.providers).filter((p) => !p.ok);
  const none = Object.values(state.providers).every((p) => !p.ok);
  $('#signin').hidden = !none;
  $('#signin').innerHTML = none ? `<p><b>No AI is ready yet.</b> Click Claude Code or Codex above to install it and sign in. Agents only ever use your own sign-in, never API keys.</p>` : '';
  void problems;

  $('#roles').innerHTML = state.roles.map((r) => {
    const pct = r.budget > 0 ? Math.min(100, (r.spent / r.budget) * 100) : 0;
    const status = r.working_on ? `Working on #${r.working_on}` : 'Idle';
    const named = r.name.toLowerCase() !== r.title.toLowerCase();
    return `<button class="card role" data-role="${r.id}">
      <div class="row between"><span class="role-name">${esc(r.name)} ${r.is_lead ? '<span class="lead-badge">LEAD</span>' : ''}</span><span class="muted small">${status}</span></div>
      ${named ? `<div class="role-title">${esc(r.title)}</div>` : ''}
      <div class="muted small">${esc(r.job)}</div>
      ${r.budget > 0 ? `<div class="bar"><div style="width:${pct}%" class="${pct >= 100 ? 'over' : ''}"></div></div>
      <div class="row between small muted"><span>Est. spend / budget</span><span class="mono">${money(r.spent)} / ${money(r.budget)}</span></div>` : ''}
      <div class="small muted">${AI[r.provider]}${r.model ? ' · ' + esc(r.model) : ''} · ${r.access === 'full' ? 'full access' : 'safe'} · ${r.skills} skill${r.skills === 1 ? '' : 's'}${r.review ? ' · reviewed' : ''}</div>
    </button>`;
  }).join('') || '<p class="muted">No agents yet.</p>';

  $('#board').innerHTML = COLUMNS.map(([key, title]) => {
    const match = (t) => key === 'done' ? ['done', 'failed'].includes(t.status) : key === 'running' ? ['running', 'review'].includes(t.status) : t.status === key;
    const tasks = state.tasks.filter(match).sort((a, b) => key === 'queued' ? a.id - b.id : b.updated - a.updated).slice(0, key === 'done' ? 25 : 100);
    return `<section class="column"><h3>${title} <span class="muted small">${tasks.length}</span></h3>
      ${tasks.map((t) => `<button class="card task ${t.status}" data-task="${t.id}">
        <div class="task-title">${esc(t.title)}</div>
        <div class="row wrap gap6">
          <span class="tag">${esc(roleName(t.role_id))}</span>
          ${KIND[t.kind] ? `<span class="tag kind">${KIND[t.kind]}</span>` : ''}
          ${t.status === 'review' ? '<span class="tag kind">In review</span>' : ''}
          ${t.status === 'failed' ? '<span class="tag bad">Stopped</span>' : ''}
          ${t.cost ? `<span class="mono small muted">${money(t.cost)}</span>` : ''}
          <span class="small muted">#${t.id}</span>
        </div></button>`).join('') || '<p class="muted small empty">Nothing here</p>'}
    </section>`;
  }).join('');

  const notes = {}; document.querySelectorAll('[data-note]').forEach((n) => { notes[n.dataset.note] = n.value; });
  const focused = document.activeElement?.dataset?.note;
  const waiting = state.tasks.filter((t) => t.status === 'needs_you');
  $('#approvals').innerHTML = waiting.map((t) => {
    const [yes, no] = t.kind === 'hire' ? ['Hire', "Don't hire"] : t.payload?.merge ? ['Add it', 'Keep aside'] : ['Approve', 'Decline'];
    return `<div class="card ask">
      <div class="small muted">#${t.id} · ${esc(roleName(t.role_id))}${t.kind === 'hire' ? '' : ' · ' + esc(t.title)}</div>
      <div class="question">${esc(t.question)}</div>
      <input class="note" data-note="${t.id}" placeholder="Optional note" aria-label="Note for task ${t.id}">
      <div class="row gap8"><button class="primary grow" data-approve="${t.id}">${yes}</button><button class="ghost grow" data-decline="${t.id}">${no}</button></div>
    </div>`;
  }).join('') || '<p class="muted small">Nothing is waiting for you.</p>';
  document.querySelectorAll('[data-note]').forEach((n) => { if (notes[n.dataset.note]) n.value = notes[n.dataset.note]; if (n.dataset.note === focused) n.focus(); });

  $('#skills').innerHTML = state.skills.slice(0, 12).map((s) => `<button class="skill" data-skill-role="${s.role_id}" data-skill="${esc(s.name)}">
      <span class="mono small">${esc(s.name.replace(/\.md$/, ''))}</span><span class="small muted">${esc(s.role)} · ${ago(s.mtime)}${s.about ? ' · ' + esc(s.about) : ''}</span></button>`).join('')
    || '<p class="muted small">Agents write down what they learn here as they finish tasks.</p>';
}

// Task detail: the plain-English result first; the technical activity stays folded away.
async function showDetail(id, quiet) {
  let t;
  try { t = await api('/api/tasks/' + id); } catch (e) { if (!quiet) alert(e.message); return; }
  openDetail = id;
  const status = { queued: 'Queued', running: 'Working', review: 'In review', needs_you: 'Needs you', done: 'Done', failed: 'Stopped' }[t.status] || t.status;
  const html = `<h3>${esc(t.title)}</h3>
    <div class="row wrap gap8 small muted"><span class="tag">${esc(roleName(t.role_id))}</span><span>${status}</span><span>#${t.id}</span>
      ${t.cost ? `<span class="mono">${money(t.cost)}</span>` : ''}${t.parent_id ? `<span>from #${t.parent_id}</span>` : ''}</div>
    ${t.question && t.status === 'needs_you' ? `<h4>Question for you</h4><div class="result">${esc(t.question)}</div>` : ''}
    <h4>${t.status === 'failed' ? 'What happened' : 'Result'}</h4>${t.output ? plain(t.output) : `<p class="muted">${t.status === 'done' ? 'No summary.' : 'Not finished yet.'}</p>`}
    ${t.details ? `<h4>What was asked</h4><div class="result">${esc(t.details)}</div>` : ''}
    <details><summary class="small muted">Activity (technical)</summary><div class="log">${t.log.map((l) => `<div class="log-${l.kind}"><span class="muted mono">${new Date(l.ts * 1000).toLocaleTimeString()}</span> <b>${esc(l.kind)}</b> ${esc(l.text)}</div>`).join('')}</div></details>
    <div class="row gap8 end" style="margin-top:10px">
      ${['queued', 'running', 'needs_you', 'review'].includes(t.status) ? `<button class="ghost danger" data-cancel="${t.id}">Cancel task</button>` : ''}
      ${['done', 'failed'].includes(t.status) && t.kind === 'work' ? `<button class="ghost" data-retry="${t.id}">Run again</button>` : ''}
    </div>`;
  const box = $('#detail');
  if (box.dataset.last !== html) {
    const open = [...box.querySelectorAll('details')].map((d) => d.open);
    box.dataset.last = html; box.innerHTML = html;
    box.querySelectorAll('details').forEach((d, i) => { if (open[i]) d.open = true; });
  }
  if (!$('#detail-dialog').open) $('#detail-dialog').showModal();
}
$('#detail-dialog').addEventListener('close', () => { openDetail = null; $('#detail').dataset.last = ''; });

async function showSkill(roleId, name) {
  const s = await api(`/api/skill?role=${roleId}&name=${encodeURIComponent(name)}`);
  openDetail = null;
  $('#detail').dataset.last = '';
  $('#detail').innerHTML = `<h3>${esc(s.name.replace(/\.md$/, ''))}</h3><p class="small muted">Written by ${esc(s.role)} from experience. It lives in their skills folder; edit or delete the file to change it.</p><pre>${esc(s.content)}</pre>`;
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


// Setup wizard (first run): account → AI → agent names → look → team → done.
let wiz = { step: 0, team: 'full', nameTheme: null, nameCustom: '', look: null, error: '' };
const WSTEPS = ['Welcome', 'Your AI', 'Agent names', 'Look', 'Team', 'Done'];

function choiceGrid(items, current, attr) {
  return `<div class="choices">${items.map((it) => `<button class="choice" ${attr}="${it.id}" aria-pressed="${it.id === current}">
    <b>${esc(it.label)}</b>${it.about ? `<span class="small muted">${esc(it.about)}</span>` : ''}
    ${it.colors ? `<span class="swatches">${it.colors.map((c) => `<span style="background:${c}"></span>`).join('')}</span>` : ''}</button>`).join('')}</div>`;
}

function renderWizard() {
  const s = state.setup;
  wiz.nameTheme ??= s.name_theme; wiz.look ??= s.theme; if (!wiz.nameCustom) wiz.nameCustom = s.name_custom || '';
  const step = wiz.step;
  let body = '';
  if (step === 0) {
    body = `<h3>Welcome</h3><p>Lighthouse runs a small team of AI agents for you. A few quick steps and you're ready.</p>
      ${s.account ? `<p class="success">✓ Your account: ${esc(s.account)}</p>` : `<p>First, create the account you'll use to sign in from your other devices.</p>
      <div class="form"><label>Username <input id="w-user" autocomplete="username" maxlength="40"></label>
      <label>Password <input id="w-pass" type="password" autocomplete="new-password"></label>
      <label>Password again <input id="w-pass2" type="password" autocomplete="new-password"></label></div>`}`;
  } else if (step === 1) {
    const rows = Object.entries(state.providers).map(([k, p]) => `<div class="tool-row"><div><b>${esc(p.name)}</b><br><span class="small ${p.ok ? 'success' : 'muted'}">${p.ok ? '✓ signed in' : esc(p.text)}</span></div>
      <button class="${p.ok ? 'ghost' : 'primary'}" data-tool="${k}">${p.ok ? 'Manage' : p.text === 'not installed' ? 'Install' : 'Sign in'}</button></div>`).join('');
    body = `<h3>Connect your AI</h3><p>Agents run on Claude Code and/or Codex, using your own subscription sign-in (never API keys). You need at least one.</p>${rows}`;
  } else if (step === 2) {
    body = `<h3>How should agents be named?</h3><p>Every agent gets a name that fits its job, picked from a theme you like.</p>
      ${choiceGrid(s.themes, wiz.nameTheme, 'data-name-theme')}
      ${wiz.nameTheme === 'custom' ? `<div class="form" style="margin-top:8px"><label>Your theme <input id="w-custom" maxlength="80" placeholder="e.g. Pixar films, F1 drivers, Studio Ghibli" value="${esc(wiz.nameCustom)}"></label></div>` : ''}`;
  } else if (step === 3) {
    body = `<h3>Pick a look</h3><p>You can change it any time in Settings.</p>${choiceGrid(LOOKS, wiz.look, 'data-look')}`;
  } else if (step === 4) {
    body = `<h3>Your starting team</h3>${choiceGrid([
      { id: 'full', label: 'Lead + three helpers', about: 'A Lead, a Researcher, a Developer and an Ops agent' },
      { id: 'lead', label: 'Just the Lead', about: 'The Lead hires the right people as your goals need them (you approve each hire)' },
    ], wiz.team, 'data-team')}`;
  } else {
    const ready = Object.values(state.providers).filter((p) => p.ok).map((p) => p.name);
    const theme = s.themes.find((t) => t.id === wiz.nameTheme);
    body = `<h3>All set</h3><ul>
      <li>Account: <b>${esc(s.account || 'not created')}</b></li>
      <li>AI ready: <b>${esc(ready.join(' and ') || 'none yet (set it up from the top bar later)')}</b></li>
      <li>Agent names: <b>${esc(wiz.nameTheme === 'custom' ? wiz.nameCustom : theme?.label)}</b></li>
      <li>Look: <b>${esc(LOOKS.find((l) => l.id === wiz.look)?.label)}</b></li>
      <li>Team: <b>${wiz.team === 'lead' ? 'just the Lead' : 'Lead + three helpers'}</b></li></ul>
      ${wiz.nameTheme !== 'jobs' ? '<p class="small muted">Your agents will get their new names over the next few seconds.</p>' : ''}
      <p class="small muted">Lighthouse already starts by itself with the computer, and you can change everything later in Settings.</p>`;
  }
  const html = `<div class="wizard"><div class="wizard-head"><img src="/favicon.svg" alt="" width="40" height="40" class="mark"><h1>Set up Lighthouse</h1></div>
    <ol class="stepper">${WSTEPS.map((n, i) => `<li class="${i < step ? 'done' : i === step ? 'now' : ''}">${n}</li>`).join('')}</ol>
    ${body}
    <p class="error" ${wiz.error ? '' : 'hidden'}>${esc(wiz.error)}</p>
    <div class="nav"><button class="ghost" data-wiz="back" ${step === 0 ? 'hidden' : ''}>Back</button><span class="spacer"></span>
      ${step === 1 && !Object.values(state.providers).some((p) => p.ok) ? '<button class="ghost" data-wiz="next">Skip for now</button>' : ''}
      <button class="primary" data-wiz="${step === WSTEPS.length - 1 ? 'finish' : 'next'}">${step === WSTEPS.length - 1 ? 'Open Lighthouse' : 'Continue'}</button></div></div>`;
  const box = $('#wizard');
  const keep = {}; box.querySelectorAll('input').forEach((i) => { keep[i.id] = i.value; });
  if (box.dataset.last !== html) {
    box.dataset.last = html; box.innerHTML = html;
    Object.entries(keep).forEach(([id, v]) => { const el = document.getElementById(id); if (el && v) el.value = v; });
  }
}

async function wizardNext(dir) {
  wiz.error = '';
  if (dir === 'back') { wiz.step = Math.max(0, wiz.step - 1); return renderWizard(); }
  try {
    if (wiz.step === 0 && !state.setup.account) {
      const u = $('#w-user').value.trim(), p = $('#w-pass').value, p2 = $('#w-pass2').value;
      if (p !== p2) throw new Error('The two passwords are different.');
      await api('/api/setup/account', { username: u, password: p });
    }
    if (wiz.step === 2) {
      if (wiz.nameTheme === 'custom') { wiz.nameCustom = $('#w-custom')?.value.trim() || ''; if (!wiz.nameCustom) throw new Error('Type a theme, or pick one of the others.'); }
    }
    if (wiz.step === 3) await api('/api/settings', { theme: wiz.look });
    if (dir === 'finish') {
      await api('/api/setup/team', { mode: wiz.team });
      await api('/api/settings', { name_theme: wiz.nameTheme, name_custom: wiz.nameCustom, rename: true, theme: wiz.look, done: true });
    } else wiz.step += 1;
  } catch (e) { wiz.error = e.message; }
  $('#wizard').dataset.last = '';
  lastJson = ''; await refresh(); renderWizard();
}

// Updates: check GitHub, download, restart, then reload this page.
let updating = null;   // null | 'checking' | 'downloading' | 'restarting'
function renderUpdate(err) {
  const u = state.update || {};
  let html = '<h3>Updates</h3>';
  if (updating === 'checking') html += `<p>Checking GitHub for a newer version…</p>${bar(null)}`;
  else if (updating === 'downloading') html += `<p><b>Downloading version ${esc(u.latest)}…</b></p>${bar(null)}`;
  else if (updating === 'restarting') html += `<p><b>Restarting Lighthouse…</b></p>${bar(null)}<p class="small muted">The page reloads by itself in a few seconds.</p>`;
  else if (u.error) html += `<p class="error">${esc(u.error)}</p><button class="primary" data-update-check>Try again</button>`;
  else if (u.available) {
    const busy = state.roles.filter((r) => r.working_on).length;
    html += `<p>Version <b>${esc(u.latest)}</b> is ready (you have ${esc(u.current)}).</p>
      ${u.changes?.length ? `<p class="small muted">What's new:</p><ul>${u.changes.map((c) => `<li>${esc(c)}</li>`).join('')}</ul>` : ''}
      ${busy ? `<p class="small">${busy} agent${busy > 1 ? 's are' : ' is'} working right now. Their tasks start again after the update.</p>` : ''}
      <button class="primary" data-update-apply>Update now</button>`;
  } else html += `<p class="success">✓ You're on the latest version (${esc(u.current || state.version)}).</p>
      <p class="small muted">Checked ${u.checked ? ago(u.checked) : 'just now'}.</p><button class="ghost" data-update-check>Check again</button>`;
  if (err) html += `<p class="error">${esc(err)}</p>`;
  $('#update').innerHTML = html;
  $('#update-close').hidden = updating === 'downloading' || updating === 'restarting';
}

async function checkUpdate() {
  updating = 'checking'; renderUpdate();
  try { state.update = await api('/api/update/check', {}); } catch (e) { updating = null; return renderUpdate(e.message); }
  updating = null; renderUpdate(); render();
}

async function applyUpdate() {
  const from = state.version;
  updating = 'downloading'; renderUpdate();
  try { await api('/api/update/apply', {}); } catch (e) { updating = null; return renderUpdate(e.message); }
  updating = 'restarting'; renderUpdate();
  const started = Date.now();
  const poll = async () => {
    try {
      const r = await fetch('/api/state', { cache: 'no-store' });
      if (r.ok) { const st = await r.json(); if (st.version !== from || Date.now() - started > 8000) return location.reload(); }
    } catch (e) { /* down while restarting */ }
    if (Date.now() - started < 120000) setTimeout(poll, 1500); else { updating = null; renderUpdate('Lighthouse did not come back. Check it on the server with: lighthouse status'); }
  };
  setTimeout(poll, 2500);
}

// Settings
function renderSettings() {
  const s = state.setup;
  const html = `<h3>Settings</h3>
    <h4>Look</h4>${choiceGrid(LOOKS, s.theme, 'data-set-look')}
    <h4>Agent names</h4>${choiceGrid(s.themes, s.name_theme, 'data-set-names')}
    ${s.name_theme === 'custom' ? `<div class="form" style="margin-top:6px"><label>Your theme <input id="s-custom" maxlength="80" value="${esc(s.name_custom)}"></label></div>` : ''}
    <div class="row gap8" style="margin-top:8px"><button class="ghost" data-rename>Rename all agents now</button><span class="small muted">New agents always use the theme.</span></div>
    <h4>Account</h4><p class="small">${s.account ? 'Signed in as <b>' + esc(s.account) + '</b>' : 'No account yet.'}</p>
    <div class="form"><div class="row"><label>${s.account ? 'New password' : 'Username'} <input id="s-a" ${s.account ? 'type="password" autocomplete="new-password"' : 'autocomplete="username"'}></label>
      ${s.account ? '' : '<label>Password <input id="s-b" type="password" autocomplete="new-password"></label>'}
      <button class="ghost" data-save-account style="align-self:flex-end">Save</button></div></div>
    <div class="row gap8" style="margin-top:12px">${s.local ? '' : '<button class="ghost" data-logout>Sign out</button>'}<button class="ghost" data-rerun>Run the setup again</button></div>`;
  const box = $('#settings');
  const keep = {}; box.querySelectorAll('input').forEach((i) => { keep[i.id] = i.value; });
  if (box.dataset.last !== html) {
    box.dataset.last = html; box.innerHTML = html;
    Object.entries(keep).forEach(([id, v]) => { const el = document.getElementById(id); if (el && v) el.value = v; });
  }
}

// Forms
function formError(form, msg) { const p = form.querySelector('.error'); p.textContent = msg || ''; p.hidden = !msg; }

function openTaskForm() {
  if (!state.roles.length) return openRoleForm();
  const f = $('#task-form');
  f.reset(); formError(f);
  f.elements.role_id.innerHTML = state.roles.map((r) => `<option value="${r.id}">${esc(r.name)}${r.name !== r.title ? ' (' + esc(r.title) + ')' : ''}</option>`).join('');
  const lead = state.roles.find((r) => r.is_lead);
  if (lead) f.elements.role_id.value = lead.id;
  $('#task-dialog').showModal();
}

function openRoleForm(role) {
  const f = $('#role-form');
  f.reset(); formError(f);
  for (const k of ['id', 'name', 'title', 'job', 'provider', 'model', 'access', 'budget']) f.elements[k].value = role ? (role[k] ?? '') : (k === 'provider' ? 'claude' : k === 'access' ? 'safe' : '');
  if (role && !role.budget) f.elements.budget.value = '';
  f.elements.review.checked = !!role?.review;
  $('#role-delete').hidden = !role || !!role.is_lead;
  f.querySelector('h3').textContent = role ? `${role.name}` : 'New agent';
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
  const btn = ev.submitter; if (btn) { btn.disabled = true; }
  try {
    if (action === 'delete') {
      if (!confirm('Remove this agent? Their skills folder stays on disk.')) return;
      await api(`/api/roles/${f.elements.id.value}/delete`, {});
    } else {
      if (!f.elements.name.value.trim() && state.setup.name_theme !== 'jobs') { btn.textContent = 'Picking a name…'; }
      await api('/api/roles', { id: f.elements.id.value ? +f.elements.id.value : null, name: f.elements.name.value, title: f.elements.title.value, job: f.elements.job.value, provider: f.elements.provider.value, model: f.elements.model.value, access: f.elements.access.value, budget: f.elements.budget.value || 0, review: f.elements.review.checked });
    }
    $('#role-dialog').close(); refresh();
  } catch (e) { formError(f, e.message); } finally { if (btn) { btn.disabled = false; btn.textContent = action === 'delete' ? 'Remove' : 'Save'; } }
});

$('#suggest-name').addEventListener('click', async (ev) => {
  const f = $('#role-form'), b = ev.currentTarget;
  if (!f.elements.title.value.trim()) return formError(f, 'Type the job title first.');
  b.disabled = true; b.textContent = 'Thinking…';
  try { f.elements.name.value = (await api('/api/suggest-name', { title: f.elements.title.value, job: f.elements.job.value, id: f.elements.id.value ? +f.elements.id.value : null })).name; formError(f); }
  catch (e) { formError(f, e.message); } finally { b.disabled = false; b.textContent = 'Suggest'; }
});

// Clicks
document.addEventListener('click', async (ev) => {
  const el = ev.target.closest('button');
  if (!el) return;
  const d = el.dataset;
  try {
    if (el.id === 'new-task') openTaskForm();
    else if (el.id === 'new-role') openRoleForm();
    else if (el.id === 'open-update') { renderUpdate(); $('#update-dialog').showModal(); checkUpdate(); }
    else if ('updateCheck' in d) checkUpdate();
    else if ('updateApply' in d) { el.disabled = true; applyUpdate(); }
    else if (el.id === 'open-settings') { $('#settings').dataset.last = ''; renderSettings(); $('#settings-dialog').showModal(); }
    else if (d.role) openRoleForm(roleById(+d.role));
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
    // wizard
    else if (d.wiz) { el.disabled = true; await wizardNext(d.wiz); }
    else if (d.nameTheme) { wiz.nameTheme = d.nameTheme; renderWizard(); }
    else if (d.look) { wiz.look = d.look; applyLook(d.look); renderWizard(); }
    else if (d.team) { wiz.team = d.team; renderWizard(); }
    // settings
    else if (d.setLook) { applyLook(d.setLook); await api('/api/settings', { theme: d.setLook }); await refresh(); }
    else if (d.setNames) { await api('/api/settings', { name_theme: d.setNames, name_custom: state.setup.name_custom }); await refresh(); }
    else if ('rename' in d) {
      const custom = $('#s-custom')?.value.trim();
      el.disabled = true; el.textContent = 'Renaming…';
      await api('/api/settings', { name_theme: state.setup.name_theme, name_custom: custom ?? state.setup.name_custom, rename: true });
      setTimeout(() => { el.disabled = false; el.textContent = 'Rename all agents now'; }, 4000);
    } else if ('saveAccount' in d) {
      const s = state.setup;
      const body = s.account ? { username: s.account, password: $('#s-a').value } : { username: $('#s-a').value.trim(), password: $('#s-b').value };
      await api('/api/setup/account', body);
      alert(s.account ? 'Password changed. Other devices need to sign in again.' : 'Account created.');
      lastJson = ''; refresh();
    } else if ('logout' in d) { await api('/api/logout', {}); location.reload(); }
    else if ('rerun' in d) { await api('/api/settings', { done: false }); $('#settings-dialog').close(); wiz = { step: 0, team: 'full', nameTheme: null, nameCustom: '', look: null, error: '' }; lastJson = ''; refresh(); }
  } catch (e) { alert(e.message); el.disabled = false; }
});
$('#settings-dialog').addEventListener('close', () => { $('#settings').dataset.last = ''; });

refresh();
setInterval(refresh, 2000);
