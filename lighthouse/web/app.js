// Lighthouse web page: first-run setup wizard, then the team, the board, approvals and skills.
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = (n) => '$' + (n || 0).toFixed(2);
const ago = (t) => { const s = Date.now() / 1000 - t; return s < 60 ? 'just now' : s < 3600 ? Math.floor(s / 60) + ' min ago' : s < 86400 ? Math.floor(s / 3600) + ' h ago' : Math.floor(s / 86400) + ' d ago'; };
const AI = { claude: 'Claude Code', codex: 'Codex', auto: 'Auto AI' };
const ACCESS = { autonomous: 'Autonomous', cautious: 'Cautious', strict: 'Supervised', full: 'Autonomous', safe: 'Cautious' };
const ACCESS_STOPS = ['strict', 'cautious', 'autonomous'];
// Model choices. For Codex, low / medium / high is how hard it thinks.
const MODELS = {
  claude: [['auto', 'Auto (picks per task)'], ['', 'Default'], ['opus', 'Opus: most capable'], ['sonnet', 'Sonnet: balanced'], ['haiku', 'Haiku: fastest']],
  codex: [['auto', 'Auto (picks per task)'], ['', 'Default'], ['high', 'Deep thinking'], ['medium', 'Balanced'], ['low', 'Fast']],
  auto: [['auto', 'Auto (picks per task)'], ['best', 'Most capable'], ['balanced', 'Balanced'], ['fast', 'Fastest']],
};
const OTHER_AI = { claude: 'codex', codex: 'claude' };
const modelLabel = (ai, v) => (MODELS[ai].find(([k]) => k === v) || [v, v])[1].split(':')[0].split(' (')[0];
function modelOptions(ai, current) {
  const list = [...MODELS[ai]];
  if (current && !list.some(([k]) => k === current)) list.push([current, current]);
  return list.map(([k, label]) => `<option value="${esc(k)}" ${k === current ? 'selected' : ''}>${esc(label)}</option>`).join('');
}
function fillModelSelects(f, model, backup) {
  const ai = f.elements.provider.value, auto = ai === 'auto';
  f.elements.model.innerHTML = modelOptions(ai, model);
  f.elements.backup_model.innerHTML = auto ? '<option value="auto">Auto</option>' : modelOptions(OTHER_AI[ai], backup);
  f.elements.backup_model.disabled = auto;
  f.querySelector('.other-ai').textContent = auto ? 'the other AI' : AI[OTHER_AI[ai]];
}
const ACCESS_ABOUT = {
  strict: '<b>Supervised.</b> Can only look. You approve every step that changes anything, even small ones.',
  cautious: '<b>Cautious.</b> Gets on with normal work, small commands and quick scripts. Asks before anything destructive or any big change (installing software, changing settings, restarting services).',
  autonomous: '<b>Autonomous.</b> Works on its own. Asks only before something destructive, like deleting data or wiping a disk.',
};
const teamLevel = () => (typeof pending !== 'undefined' && pending.settings.access_default) || state.setup.access_default || 'cautious';
const levelOf = (r) => r.access === 'inherit' ? teamLevel() : ({ full: 'autonomous', safe: 'cautious' }[r.access] || r.access);
// The agent window's slider. "Same as the team" stores "inherit" and follows the team slider.
function setAccess(value) {
  const f = $('#role-form'), inherit = value === 'inherit';
  const v = inherit ? teamLevel() : ACCESS_STOPS.includes(value) ? value : ({ full: 'autonomous', safe: 'cautious' }[value] || 'cautious');
  f.elements.access.value = inherit ? 'inherit' : v;
  $('#access-inherit').checked = inherit;
  $('#team-level').textContent = ACCESS[teamLevel()];
  $('#access-slider').disabled = inherit;
  $('#access-slider').value = ACCESS_STOPS.indexOf(v);
  $('#access-slider').setAttribute('aria-valuetext', ACCESS[v]);
  $('#access-about').innerHTML = ACCESS_ABOUT[v];
}
function drawTeamAccess() {
  if (!$('#team-slider')) return;   // lives in Settings; only drawn while Settings is open
  const v = teamLevel();
  if (document.activeElement !== $('#team-slider')) $('#team-slider').value = ACCESS_STOPS.indexOf(v);
  $('#team-slider').setAttribute('aria-valuetext', ACCESS[v]);
  $('#team-access-label').textContent = ACCESS[v];
  const own = state.roles.filter((r) => r.access !== 'inherit').length;
  $('#team-access-about').textContent = (own ? `Applies to every agent set to follow the team (${own} ha${own === 1 ? 's its' : 've their'} own setting). ` : 'Applies to every agent. ') + ACCESS_ABOUT[v].replace(/<[^>]+>/g, '').split('. ').slice(1).join('. ');
}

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
let openProject = null;                      // the project page that's open
let projUi = { tab: 'plan', form: null };     // which tab and which form is showing on it
let taskUi = { change: null };               // the task being changed
let taskProject = null;                      // "Add a task" to this project
let bootVersion = null;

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
    if (json !== lastJson) {
      lastJson = json; state = JSON.parse(json);
      bootVersion ??= state.version;
      if (state.version !== bootVersion) return location.reload();   // updated while this page was open
      draw();
    }
    if (openDetail) showDetail(openDetail, true);
    if (openProject) showProject(openProject, true);
  } catch (e) { if (!(e instanceof TypeError && /fetch/i.test(e.message))) console.error(e); }
}

function applyLook(id) { document.documentElement.dataset.theme = id; }

function draw() {
  applyLook(!state.setup.done && wiz.look ? wiz.look : ($('#settings-dialog').open && pending.settings.theme) || state.setup.theme);
  const wizardOn = !state.setup.done;
  $('#wizard').hidden = !wizardOn;
  $('#app').hidden = wizardOn;
  if (wizardOn) renderWizard(); else render();
  if ($('#tool-dialog').open) renderTool();
  if ($('#settings-dialog').open) renderSettings();
}

const roleById = (id) => state.roles.find((r) => r.id === id);
const roleName = (id) => (roleById(id) || {}).name || 'Nobody';
const avatarImg = (r, cls = '') => r ? `<img class="avatar ${cls}" src="/avatars/${r.id}?v=${r.avatar_v || 0}" alt="" loading="lazy">` : '';

// A small, safe Markdown renderer for everything agents write: paragraphs, headings, **bold**, *italic*, `code`,
// links (http and https only), bullet and numbered lists (one level of nesting) and tables. Everything is escaped
// first, so nothing an agent writes can become live HTML.
function inline(s) {
  const codes = [];
  let h = esc(s).replace(/`([^`]+)`/g, (_, c) => `\u0000${codes.push(c) - 1}\u0000`);
  h = h.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, t, u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${t}</a>`)
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/__([^_]+)__/g, '<b>$1</b>')
    .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\*)/g, '$1<i>$2</i>').replace(/(^|[^\w])_([^_\s][^_]*?)_(?!\w)/g, '$1<i>$2</i>');
  return h.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[i]}</code>`);
}
function md(text) {
  const lines = String(text || '').replace(/\r/g, '').split('\n');
  const out = [];
  let para = [];
  const flush = () => { if (para.length) out.push(`<p>${para.map(inline).join('<br>')}</p>`); para = []; };
  const cells = (l) => l.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
  const item = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (!l.trim()) { flush(); continue; }
    let m;
    if ((m = l.match(/^(#{1,6})\s+(.*)$/))) { flush(); out.push(`<h${Math.min(6, m[1].length + 3)} class="md-h">${inline(m[2])}</h${Math.min(6, m[1].length + 3)}>`); continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { flush(); out.push('<hr>'); continue; }
    if (/^\s*\|.*\|\s*$/.test(l) && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1] || '')) {
      flush();
      const head = cells(l); i += 2;
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
      i--;
      out.push(`<div class="md-table"><table><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
      continue;
    }
    if ((m = l.match(/^>\s?(.*)$/))) { flush(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); continue; }
    if ((m = l.match(item))) {
      flush();
      const list = (indent) => {
        const ordered = /\d/.test(lines[i].match(item)[2]);
        let html = ordered ? '<ol>' : '<ul>';
        while (i < lines.length) {
          const mm = lines[i].match(item);
          if (!mm) {   // a wrapped line belongs to the item above
            if (lines[i].trim() && /^\s{2,}/.test(lines[i])) { html = html.replace(/<\/li>$/, ` ${inline(lines[i].trim())}</li>`); i++; continue; }
            break;
          }
          const ind = mm[1].length;
          if (ind < indent) break;
          if (ind > indent) { html = html.replace(/<\/li>$/, list(ind) + '</li>'); continue; }
          html += `<li>${inline(mm[3])}</li>`; i++;
        }
        return html + (ordered ? '</ol>' : '</ul>');
      };
      out.push(list(m[1].length)); i--;
      continue;
    }
    para.push(l.trim());
  }
  flush();
  return out.join('');
}

// An agent's reply, formatted. Anything technical (code blocks) goes behind "Technical details".
function plain(text) {
  const parts = String(text || '').split(/```[\w-]*\n?([\s\S]*?)```/g);
  let prose = '', tech = '';
  parts.forEach((p, i) => { if (i % 2) tech += p.trim() + '\n\n'; else prose += p + '\n'; });
  let html = `<div class="result md">${md(prose.trim()) || '<span class="muted">No summary.</span>'}</div>`;
  if (tech.trim()) html += `<details><summary class="small muted">Technical details</summary><pre>${esc(tech.trim())}</pre></details>`;
  return html;
}
const mdBox = (text, cls = 'result') => `<div class="${cls} md">${md(text)}</div>`;

// Usage meters: how much of the subscription's 5-hour session and weekly limit is used.
function when(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000), soon = ts - Date.now() / 1000 < 86400;
  return soon ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : d.toLocaleDateString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}
// A round dial, like a rev counter: a 270° arc that fills clockwise, the % in the middle, the label in the gap.
// A window whose reset time has passed has started again, so its old figure no longer counts.
const hasReset = (w) => !!(w && w.resets && w.resets * 1000 < Date.now());
function meter(label, w) {
  if (!w) return '';
  const pct = hasReset(w) ? 0 : Math.max(0, Math.min(100, w.pct));
  const cls = pct >= 95 ? 'bad' : pct >= 80 ? 'warn' : '';
  const C = 2 * Math.PI * 15, sweep = C * 0.75;
  const angle = 135 + 270 * (pct / 100), rad = (angle * Math.PI) / 180;
  const nx = (18 + 11 * Math.cos(rad)).toFixed(2), ny = (18 + 11 * Math.sin(rad)).toFixed(2);
  return `<span class="gauge ${cls}"><svg viewBox="0 0 36 36" width="34" height="34" aria-hidden="true">
      <circle cx="18" cy="18" r="15" class="g-track" stroke-dasharray="${sweep.toFixed(2)} ${C.toFixed(2)}" transform="rotate(135 18 18)"/>
      <circle cx="18" cy="18" r="15" class="g-fill" stroke-dasharray="${(sweep * pct / 100).toFixed(2)} ${C.toFixed(2)}" transform="rotate(135 18 18)"/>
      <line x1="18" y1="18" x2="${nx}" y2="${ny}" class="g-needle"/><circle cx="18" cy="18" r="1.8" class="g-hub"/>
      <text x="18" y="33.5" class="g-label">${label}</text></svg><span class="g-pct">${Math.round(pct)}%</span></span>`;
}
function meters(k, p) {
  if (!p.ok) return '';
  const u = p.usage;
  if (p.checking_usage) return `<span class="meters muted small">checking usage…</span>`;
  if (!u || (!u.session && !u.week)) return `<button class="meters link small" data-usage-refresh="${k}" title="Runs a tiny request so ${esc(p.name)} reports its limits">Show usage</button>`;
  const line = (name, w) => w && (hasReset(w) ? `${name}: has reset since the last check`
    : `${name}: ${Math.round(w.pct)}% used${w.pct >= 100 ? ' (blocked)' : ''}${w.resets ? ', resets ' + when(w.resets) : ''}`);
  const tip = [line('Session (5 hours)', u.session), line('Week', u.week),
    `Updated ${ago(u.updated)}. Click to check now.`].filter(Boolean).join('\n');
  return `<button class="meters" data-usage-refresh="${k}" title="${esc(tip)}" aria-label="${esc(p.name)} usage. ${esc(tip)}">${meter('5H', u.session)}${meter('WK', u.week)}</button>`;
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
    return `<span class="ai-group"><button class="pill ${p.ok ? 'ok' : 'missing'}" data-tool="${k}">${esc(p.name)}: ${esc(label)}</button>${meters(k, p)}</span>`;
  }).join('');
}

// Which project a task belongs to (follows parent links up to a project).
function projectOf(t) {
  const byId = projectOf.map;
  for (let cur = t, n = 0; cur && n < 30; cur = byId.get(cur.parent_id), n++) if (cur.kind === 'project' && cur !== t) return cur;
  return null;
}
const STATUS = { queued: 'Queued', running: 'Working', review: 'In review', needs_you: 'Needs you', done: 'Done', failed: 'Stopped',
  active: 'In progress', waiting: 'Waiting', held: 'On hold', paused: 'Paused', maintenance: 'Maintenance', closed: 'Closed', cancelled: 'Cancelled' };
const STAGE = { scoping: 'Planning', gathering: 'Planning with the team', merging: 'Writing the plan', approval: 'Plan ready for you',
  starting: 'Starting', running: 'Running', gate: 'Phase done: start the next?', problem: 'A step stopped', wrapup: 'All done: your call',
  maintenance: 'Maintenance', closed: 'Closed', cancelled: 'Cancelled' };
const planSteps = (plan) => (plan?.phases || []).flatMap((ph) => ph.steps || []);
function projectLabel(p) {
  const pl = p.payload || {};
  if (p.status === 'paused') return 'Paused: you took over';
  if (!pl.stage) return STATUS[p.status] || p.status;
  if (pl.stage === 'running' && pl.plan) return `Phase ${Math.min((pl.phase || 0) + 1, pl.plan.phases.length)} of ${pl.plan.phases.length}: ${pl.plan.phases[Math.min(pl.phase || 0, pl.plan.phases.length - 1)].name}`;
  if (['scoping', 'merging'].includes(pl.stage) && p.status === 'needs_you') return 'The Lead has a question';
  return STAGE[pl.stage] || pl.stage;
}
function drawProjects() {
  projectOf.map = new Map(state.tasks.map((t) => [t.id, t]));
  const byId = projectOf.map;
  const live = state.tasks.filter((t) => t.kind === 'project' && !['done', 'failed', 'closed', 'cancelled'].includes(t.status));
  $('#projects-wrap').hidden = !live.length;
  $('#projects').innerHTML = live.map((p) => {
    const steps = planSteps(p.payload?.plan);
    let done, total;
    if (steps.length) { total = steps.length; done = steps.filter((st) => st.skipped || byId.get(st.task)?.status === 'done').length; }
    else { const kids = state.tasks.filter((t) => t !== p && projectOf(t) === p); total = kids.length; done = kids.filter((k) => k.status === 'done').length; }
    const pct = total ? Math.round((done / total) * 100) : 0;
    const flag = p.status === 'needs_you' ? 'ask' : p.status === 'paused' ? 'paused' : '';
    return `<button class="card project ${flag}" data-project="${p.id}"><div class="row between gap8"><b>${esc(p.title)}</b>
        <span class="small ${flag ? 'flag' : 'muted'}">${esc(projectLabel(p))}</span></div>
      <div class="bar"><div style="width:${pct}%"></div></div>${total ? `<span class="small muted">${done} of ${total} steps done</span>` : ''}</button>`;
  }).join('');
}

// Answers to a project's questions, used in "Needs you" and on the project page.
const ASK_BUTTONS = {
  plan: [['approve', 'Approve the plan', 'primary'], ['other', 'Ask for changes', 'ghost'], ['deny', 'Turn it down', 'ghost danger']],
  gate: [['start', 'Start the next phase', 'primary'], ['other', 'Change the plan', 'ghost'], ['pause', 'Pause', 'ghost']],
  problem: [['retry', 'Try the step again', 'primary'], ['skip', 'Skip it', 'ghost'], ['other', 'Tell the Lead', 'ghost']],
  wrapup: [['maintenance', 'Keep in Maintenance', 'primary'], ['close', 'Close the project', 'ghost'], ['other', 'More work needed', 'ghost']],
  lead_failed: [['retry', 'Ask again', 'primary'], ['other', 'Ask again with a note', 'ghost'], ['cancel', 'Cancel the project', 'ghost danger']],
};
function projectAsk(t, where) {
  const ask = t.payload?.ask, buttons = ASK_BUTTONS[ask];
  if (!buttons) return '';
  return `<div class="card ask project-ask" data-ask="${t.id}">
    ${where === 'panel' ? `<div class="small muted">Project · ${esc(t.title)}</div>` : ''}
    <div class="question md">${md(t.question)}</div>
    ${where === 'panel' && ask === 'plan' ? `<button class="link small" data-project="${t.id}">Read the whole plan</button>` : ''}
    <textarea class="note" rows="2" data-note="${where}-${t.id}" placeholder="${ask === 'plan' ? 'What should change? (for Ask for changes)' : 'A note for the Lead (optional)'}" aria-label="Note"></textarea>
    <div class="row gap6 wrap">${buttons.map(([c, label, cls]) => `<button class="${cls} ${c === buttons[0][0] ? 'grow' : ''}" data-pchoice="${c}" data-answer="${t.id}">${label}</button>`).join('')}</div>
  </div>`;
}

const COLUMNS = [['queued', 'Queued'], ['running', 'Working'], ['needs_you', 'Needs you'], ['done', 'Done']];
const KIND = { review: 'Review', hire: 'Hire', project: 'Project' };

function render() {
  $('#version').textContent = 'v' + state.version;
  drawTeamAccess();
  $('#update-dot').hidden = !state.update?.available;
  if (state.setup.rollback && !$('#paused').dataset.rollbackShown) { $('#paused').dataset.rollbackShown = 1; alert(state.setup.rollback); api('/api/settings', { clear_rollback: true }).catch(() => {}); }
  const waitingUpdate = state.update?.status === 'waiting';
  $('#paused').hidden = !waitingUpdate;
  $('#paused').innerHTML = waitingUpdate ? `<p><b>An update is waiting</b> for ${state.update.waiting_for || ''} running task${state.update.waiting_for === 1 ? '' : 's'} to finish. New tasks wait until it's installed. <button class="ghost" data-update-cancel>Cancel update</button></p>` : '';
  if ($('#update-dialog').open && !updating) renderUpdate();
  if (state.update?.status === 'restarting' && !updating) applyUpdateWatch();
  $('#open-update').title = state.update?.available ? `Version ${state.update.latest} is ready` : 'Check for updates';
  $('#providers').innerHTML = providerPills();
  const problems = Object.values(state.providers).filter((p) => !p.ok);
  const none = Object.values(state.providers).every((p) => !p.ok);
  $('#signin').hidden = !none;
  $('#signin').innerHTML = none ? `<p><b>No AI is ready yet.</b> Click Claude Code or Codex above to install it and sign in. Agents only ever use your own sign-in, never API keys.</p>` : '';
  void problems;

  // One compact line per agent; the details show when you hover over it (or reach it with the keyboard).
  $('#roles').innerHTML = state.roles.map((r) => {
    const pct = r.budget > 0 ? Math.min(100, (r.spent / r.budget) * 100) : 0;
    const working = !!r.working_on;
    return `<div class="role-wrap"><button class="role-line" data-role="${r.id}" aria-describedby="role-more-${r.id}">
        ${avatarImg(r)}<span class="role-name">${esc(r.name)}</span>${r.is_lead ? '<span class="lead-badge">LEAD</span>' : r.name.toLowerCase() === r.title.toLowerCase() ? '' : `<span class="job-badge" title="${esc(r.title)}">${esc(r.title.length > 14 ? r.title.slice(0, 13) + '…' : r.title)}</span>`}
        <span class="role-state ${working ? 'on' : ''}"><i aria-hidden="true"></i>${working ? 'Working' : 'Idle'}</span>
      </button>
      <div class="role-more" role="tooltip" id="role-more-${r.id}">
        <b>${esc(r.name)}</b>${r.name.toLowerCase() !== r.title.toLowerCase() ? ` · ${esc(r.title)}` : ''}
        <p>${esc(r.job)}</p>
        ${working ? `<p class="small">Working on task #${r.working_on}</p>` : ''}
        <p class="small muted">${r.provider === 'auto' && r.model === 'auto' ? 'Auto AI and model' : `${AI[r.provider]} ${esc(modelLabel(r.provider, r.model) || 'Default')}`} · ${ACCESS[levelOf(r)]}${r.access === 'inherit' ? '' : ' (own)'} · ${r.skills} skill${r.skills === 1 ? '' : 's'}${r.review ? ' · reviewed' : ''}</p>
        ${r.budget > 0 ? `<div class="bar"><div style="width:${pct}%" class="${pct >= 100 ? 'over' : ''}"></div></div>
        <p class="small muted">Est. spend ${money(r.spent)} of ${money(r.budget)} this month</p>` : ''}
        <p class="small muted">Click to change, see their profile and skills.</p>
      </div></div>`;
  }).join('') || '<p class="muted">No agents yet.</p>';

  drawProjects();
  $('#board').innerHTML = COLUMNS.map(([key, title]) => {
    const match = (t) => t.kind === 'project' && t.payload?.stage ? ['queued', 'running'].includes(t.status) && t.status === key
      : key === 'done' ? ['done', 'failed'].includes(t.status) : key === 'running' ? ['running', 'review'].includes(t.status)
      : key === 'queued' ? ['queued', 'waiting', 'held'].includes(t.status) : t.status === key && t.kind !== 'project';
    const tasks = state.tasks.filter(match).sort((a, b) => key === 'queued' ? a.id - b.id : b.updated - a.updated).slice(0, key === 'done' ? 25 : 100);
    return `<section class="column"><h3>${title} <span class="muted small">${tasks.length}</span></h3>
      ${tasks.map((t) => `<button class="card task ${t.status}" ${t.kind === 'project' && t.payload?.stage ? `data-project="${t.id}"` : `data-task="${t.id}"`}>
        <div class="task-title">${esc(t.title)}</div>
        <div class="row wrap gap6">
          <span class="tag with-pic">${avatarImg(roleById(t.role_id), 'tiny')}${esc(roleName(t.role_id))}</span>
          ${KIND[t.kind] ? `<span class="tag kind">${KIND[t.kind]}</span>` : ''}
          ${projectOf(t) ? `<span class="tag kind" title="Part of this project">${esc(projectOf(t).title.slice(0, 24))}</span>` : ''}
          ${t.status === 'review' ? '<span class="tag kind">In review</span>' : ''}
          ${t.status === 'waiting' ? (t.payload?.waiting_for ? '<span class="tag kind" title="The answer comes back here when they finish">Waiting for teammates</span>' : '<span class="tag kind" title="Starts when the steps before it are done">Waiting</span>') : ''}
          ${t.status === 'held' ? '<span class="tag warn" title="You took over the project">On hold</span>' : ''}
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
    if (t.kind === 'project' && t.payload?.ask) return projectAsk(t, 'panel');
    if (t.payload?.keeper) return `<div class="card ask keeper">
      <div class="small muted">#${t.id} · ${esc(t.title)}</div>
      <div class="question md">${md(t.question)}</div>
      ${t.payload.keeper.sid ? `<div class="row gap6 wrap"><button class="primary grow" data-choice="once" data-answer="${t.id}">Allow once</button>
        <button class="ghost grow" data-choice="always" data-answer="${t.id}">Always allow</button>
        <button class="ghost danger" data-choice="deny" data-answer="${t.id}">Deny</button></div>`
      : `<div class="row gap6 wrap"><button class="ghost" data-open-vault>Open the vault</button><button class="primary grow" data-choice="once" data-answer="${t.id}">It's added, go ahead</button>
        <button class="ghost danger" data-choice="deny" data-answer="${t.id}">Deny</button></div>`}</div>`;
    if (t.payload?.retry_ask) return `<div class="card ask">
      <div class="small muted">#${t.id} · ${esc(roleName(t.role_id))} · ${esc(t.title)}</div>
      <div class="question md">${md(t.question)}</div>
      <div class="row gap6 wrap"><button class="primary grow" data-choice="retry" data-answer="${t.id}">Try again</button>
        <button class="ghost grow" data-choice="stronger" data-answer="${t.id}">More capable model</button>
        <button class="ghost danger" data-choice="stop" data-answer="${t.id}">Stop</button></div></div>`;
    if (t.kind === 'work' && t.payload?.ask_kind === 'question') return `<div class="card ask" data-ask="${t.id}">
      <div class="small muted">#${t.id} · ${esc(roleName(t.role_id))} · ${esc(t.title)}</div>
      <div class="question md">${md(t.question)}</div>
      <textarea class="note" rows="2" data-note="${t.id}" placeholder="Your answer" aria-label="Your answer to task ${t.id}"></textarea>
      <div class="row gap8"><button class="primary grow" data-reply="${t.id}">Send answer</button><button class="ghost" data-decline="${t.id}" title="Tell them to do without it">Skip</button></div>
    </div>`;
    const [yes, no] = t.kind === 'hire' ? ['Hire', "Don't hire"] : t.payload?.merge ? ['Add it', 'Keep aside'] : ['Approve', 'Decline'];
    return `<div class="card ask">
      <div class="small muted">#${t.id} · ${esc(roleName(t.role_id))}${t.kind === 'hire' ? '' : ' · ' + esc(t.title)}</div>
      <div class="question md">${md(t.question)}</div>
      <input class="note" data-note="${t.id}" placeholder="Optional note" aria-label="Note for task ${t.id}">
      <div class="row gap8"><button class="primary grow" data-approve="${t.id}">${yes}</button><button class="ghost grow" data-decline="${t.id}">${no}</button></div>
    </div>`;
  }).join('') + (state.setup.vault_expiring || []).map(([name, days]) => `<div class="card ask keeper"><div class="small muted">Dungeon Keeper</div>
      <div class="question">${days < 0 ? `"${esc(name)}" expired ${-days} day${days === -1 ? '' : 's'} ago.` : `"${esc(name)}" expires ${days === 0 ? 'today' : `in ${days} day${days === 1 ? '' : 's'}`}.`}</div>
      <p class="small">Renew it where it came from, then put the new one in the vault (and update the date).</p><button class="ghost" data-open-vault>Open the vault</button></div>`).join('')
    || '<p class="muted small">Nothing is waiting for you.</p>';
  document.querySelectorAll('[data-note]').forEach((n) => { if (notes[n.dataset.note]) n.value = notes[n.dataset.note]; if (n.dataset.note === focused) n.focus(); });

  drawBriefing();
  $('#skills').innerHTML = state.skills.slice(0, 12).map((s) => `<button class="skill" data-skill-role="${s.role_id}" data-skill="${esc(s.name)}">
      <span class="mono small">${esc(s.name.replace(/\.md$/, ''))}</span><span class="small muted">${esc(s.role)} · ${ago(s.mtime)}${s.about ? ' · ' + esc(s.about) : ''}</span></button>`).join('')
    || '<p class="muted small">Agents write down what they learn here as they finish tasks.</p>';
}

// Daily meeting: the Lead's briefing for you and the team.
function drawBriefing() {
  const s = state.setup, b = s.briefing;
  const when = b ? new Date(b.at * 1000).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' }) : '';
  const first = b ? (b.text.split('\n').find((l) => l.trim().startsWith('-')) || '').replace(/^-\s*/, '') : '';
  $('#briefing').innerHTML = s.meeting_busy ? `<p class="small">${esc(roleName((state.roles.find((r) => r.is_lead) || {}).id))} is holding the meeting…</p>${bar(null)}`
    : b ? `<button class="briefing-open" data-briefing><span class="small muted">${esc(b.by)} · ${esc(when)}</span><span class="small">${esc(first)}</span><span class="small link">Read the briefing</span></button>`
    : `<p class="small muted">${s.meeting_on ? `The Lead briefs everyone each day at ${esc(s.meeting_time)}, when there's news.` : 'Daily meetings are off (Settings › Team).'}</p>`;
  if (s.meeting_error) $('#briefing').innerHTML += `<p class="small error">${esc(s.meeting_error)}</p>`;
}
async function showBriefings() {
  const list = await api('/api/briefings');
  openDetail = null; $('#detail').dataset.last = '';
  $('#detail').innerHTML = `<h3>Daily briefings</h3><p class="small muted">Every agent reads the latest one before its next task.</p>
    ${list.map((b) => `<h4>${esc(new Date(b.at * 1000).toLocaleString([], { weekday: 'long', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }))} · ${esc(b.by)}</h4>${briefingHtml(b.text)}`).join('') || '<p class="muted">No meetings yet.</p>'}
    <div class="row end" style="margin-top:10px"><button class="primary" data-meet-now>Hold a meeting now</button></div>`;
  if (!$('#detail-dialog').open) $('#detail-dialog').showModal();
}
const briefingHtml = (text) => mdBox(text, 'briefing');

// Re-draws a box only when something changed, keeping what you were typing and which sections were open.
function swapHtml(box, html) {
  if (box.dataset.last === html) return;
  const keep = {}; box.querySelectorAll('[data-keep]').forEach((n) => { keep[n.dataset.keep] = n.value; });
  const focus = document.activeElement?.dataset?.keep;
  const open = [...box.querySelectorAll('details')].map((d) => d.open);
  const scroll = box.closest('dialog')?.scrollTop;
  box.dataset.last = html; box.innerHTML = html;
  box.querySelectorAll('[data-keep]').forEach((n) => { if (keep[n.dataset.keep] != null) n.value = keep[n.dataset.keep]; if (n.dataset.keep === focus) n.focus(); });
  box.querySelectorAll('details').forEach((d, i) => { if (open[i]) d.open = true; });
  if (scroll != null) box.closest('dialog').scrollTop = scroll;
}
const keepVal = (k) => document.querySelector(`[data-keep="${k}"]`)?.value ?? '';
const nameOf = (who) => esc(who === 'you' ? 'You' : who);

// Task detail: the plain-English result first, then the conversation; the technical activity stays folded away.
async function showDetail(id, quiet) {
  let t;
  try { t = await api('/api/tasks/' + id); } catch (e) { if (!quiet) alert(e.message); return; }
  openDetail = id; openProject = null;
  const open = ['queued', 'running', 'needs_you', 'review', 'active', 'waiting', 'held'].includes(t.status);
  const proj = t.payload?.project ? state.tasks.find((x) => x.id === t.payload.project) : null;
  const chat = t.payload?.chat || [];
  const canChat = t.kind === 'work' && !t.payload?.keeper && !t.payload?.merge && !t.payload?.retry_ask;
  const changing = taskUi.change === t.id;
  const html = `<h3>${esc(t.title)}</h3>
    <div class="row wrap gap8 small muted"><span class="tag with-pic">${avatarImg(roleById(t.role_id), 'tiny')}${esc(roleName(t.role_id))}</span><span>${STATUS[t.status] || t.status}</span><span>#${t.id}</span>
      ${t.cost ? `<span class="mono">${money(t.cost)}</span>` : ''}${proj ? `<button class="link small" data-project="${proj.id}">Project: ${esc(proj.title)}</button>` : t.parent_id ? `<span>from #${t.parent_id}</span>` : ''}</div>
    ${t.question && t.status === 'needs_you' ? `<h4>Question for you</h4>${mdBox(t.question)}` : ''}
    ${t.status === 'held' ? '<p class="notice-inline small">On hold: you took over this project. It continues when you hand it back.</p>' : ''}
    ${t.status === 'waiting' ? `<p class="notice-inline small">${t.payload?.waiting_for ? `Waiting for teammates (${t.payload.waiting_for.map((i) => '#' + i).join(', ')}). When they finish, ${esc(roleName(t.role_id))} puts their results together and the answer appears here.` : 'Waiting: it starts by itself when the steps before it are done.'}</p>` : ''}
    <h4>${t.status === 'failed' ? 'What happened' : 'Result'}</h4>${t.output ? plain(t.output) : `<p class="muted">${t.status === 'done' ? 'No summary.' : 'Not finished yet.'}</p>`}
    ${changing ? `<div class="form change-form"><h4>Change the task</h4>
        <label>What needs doing? <input data-keep="ct-${t.id}" maxlength="200" value="${esc(t.title)}"></label>
        <label>Details <textarea data-keep="cd-${t.id}" rows="5">${esc(t.details)}</textarea></label>
        <p class="hint">${esc(roleName(t.role_id))} starts again from the top with this.${t.status === 'running' ? ' The current run stops.' : ''}</p>
        <div class="row gap8 end"><button class="ghost" data-change-close>Never mind</button><button class="primary" data-change-save="${t.id}">Save and restart</button></div></div>`
      : t.details ? `<h4>What was asked</h4>${mdBox(t.details)}` : ''}
    ${canChat ? `<h4>Talk to ${esc(roleName(t.role_id))}</h4>
      ${chat.length ? `<div class="chat">${chat.map((m) => `<div class="msg ${m.who === 'you' ? 'me' : ''}"><span class="small muted">${nameOf(m.who)} · ${ago(m.at)}</span>${mdBox(m.text, 'bubble')}</div>`).join('')}</div>` : ''}
      ${t.payload?.chat_waiting ? `<p class="small muted">${esc(roleName(t.role_id))} reads your message when this turn ends.</p>` : ''}
      <div class="row gap6 chat-send"><textarea class="note grow" rows="2" data-keep="chat-${t.id}" placeholder="Ask a question or give new directions" aria-label="Message"></textarea>
        <button class="primary" data-chat-send="${t.id}">Send</button></div>` : ''}
    <details><summary class="small muted">Activity (technical)</summary><div class="log">${t.log.map((l) => `<div class="log-${l.kind}"><span class="muted mono">${new Date(l.ts * 1000).toLocaleTimeString()}</span> <b>${esc(l.kind)}</b> ${esc(l.text)}</div>`).join('')}</div></details>
    <div class="row gap8 end" style="margin-top:10px">
      ${t.kind === 'work' && !changing ? `<button class="ghost" data-change-open="${t.id}">Change and restart</button>` : ''}
      ${open ? `<button class="ghost danger" data-cancel="${t.id}">Cancel task</button>` : ''}
      ${['done', 'failed'].includes(t.status) && t.kind === 'work' ? `<button class="ghost" data-retry="${t.id}">Run again</button>` : ''}
    </div>`;
  swapHtml($('#detail'), html);
  if (!$('#detail-dialog').open) $('#detail-dialog').showModal();
}

// The project page: the plan, who's doing what, and what happened when. Plus taking over.
async function showProject(id, quiet) {
  let v;
  try { v = await api('/api/projects/' + id); } catch (e) { if (!quiet) alert(e.message); return; }
  openProject = id; openDetail = null;
  const p = v.project, stage = v.stage, phases = v.plan?.phases || [];
  const tasks = new Map(v.tasks.map((t) => [t.id, t]));
  const row = state.tasks.find((t) => t.id === id) || { ...p, payload: { stage, ask: v.ask, plan: v.plan, phase: v.phase } };
  const lead = roleById(p.role_id);
  const finished = ['closed', 'cancelled', 'done', 'failed'].includes(p.status);
  const canTake = !finished && !['paused', 'maintenance'].includes(p.status);
  const f = projUi.form;
  const dot = (st) => `<i class="dot-s s-${st.replace(/ /g, '-')}" title="${esc(STATUS[st] || st)}"></i>`;

  const planTab = phases.length ? `${v.plan.summary ? mdBox(v.plan.summary) : ''}
    ${v.hires.length ? `<p class="small">Approving also hires: ${v.hires.map((h) => `<b>${esc(h.title)}</b>${h.why ? ` (${esc(h.why)})` : ''}`).join(', ')}.</p>` : ''}
    <ol class="phases">${phases.map((ph, i) => {
      const states = ph.steps.map((st) => st.state);
      const now = stage === 'running' && i === v.phase, done = states.every((x) => ['done', 'skipped'].includes(x));
      return `<li class="phase ${now ? 'now' : ''} ${done ? 'done' : ''}"><div class="row between gap8"><b>Phase ${i + 1}: ${esc(ph.name)}</b><span class="small muted">${done ? 'Done' : now ? 'Now' : states.some((x) => x !== 'not started') ? 'Started' : 'Not started'}</span></div>
        ${ph.goal ? `<p class="small muted">${esc(ph.goal)}</p>` : ''}
        <ul class="steps">${ph.steps.map((st) => {
          const owner = state.roles.find((r) => r.name === st.owner);
          const t = st.task && tasks.get(st.task);
          return `<li>${dot(st.state)}${t ? `<button class="link" data-task="${t.id}">${esc(st.title)}</button>` : `<span>${esc(st.title)}</span>`}
            <span class="tag with-pic small">${avatarImg(owner, 'tiny')}${esc(st.owner)}</span>
            <span class="small muted">${esc(st.state === 'not started' ? '' : STATUS[st.state] || st.state)}${st.after?.length ? ` · after ${st.after.map((a) => esc(planSteps(v.plan).find((x) => x.id === a)?.title || a)).join(', ')}` : ''}</span>
            ${!t && st.details ? `<details><summary class="small muted">Instructions</summary>${mdBox(st.details)}</details>` : ''}</li>`;
        }).join('')}</ul></li>`;
    }).join('')}</ol>`
    : `<p class="muted">${['scoping', 'gathering', 'merging'].includes(stage) ? `${esc(lead?.name || 'The Lead')} is working on the plan. Nothing starts until you approve it.` : 'No plan for this project.'}</p>`;

  const people = new Map();
  for (const t of v.tasks) { const k = t.role_id ?? 0; if (!people.has(k)) people.set(k, []); people.get(k).push(t); }
  const lanesTab = people.size ? `<div class="lanes">${[...people].map(([rid, list]) => {
    const r = roleById(rid);
    return `<section class="lane"><h5 class="row gap6">${avatarImg(r, 'tiny')}${esc(r?.name || 'Nobody')}${r && r.name !== r.title ? `<span class="small muted">${esc(r.title)}</span>` : ''}</h5>
      ${list.map((t) => `<button class="card task ${t.status}" data-task="${t.id}"><span>${dot(t.status)}${esc(t.title)}</span><span class="small muted">${STATUS[t.status] || t.status}${t.kind === 'planpart' ? ' · plan part' : ''}</span></button>`).join('')}</section>`;
  }).join('')}</div>` : '<p class="muted">Nobody has work on this project yet.</p>';

  const HIDE = new Set(['tool', 'text', 'access', 'model', 'self', 'output']);
  const titleOf = (tid) => tid === p.id ? '' : (tasks.get(tid)?.title || '');
  const timeTab = `<ol class="timeline">${v.timeline.filter((l) => !HIDE.has(l.kind)).slice(-150).reverse().map((l) => `<li class="tl-${l.kind}">
      <span class="small muted mono">${new Date(l.ts * 1000).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' })}</span>
      <span>${titleOf(l.task_id) ? `<button class="link" data-task="${l.task_id}">${esc(titleOf(l.task_id))}</button>: ` : ''}${esc(l.text)}</span></li>`).join('')}</ol>`;

  const pausedBox = p.status === 'paused' ? `<div class="card takeover">
      <b>You've taken over.</b> Nothing in this project runs until you hand it back.${v.paused?.reason ? `<p class="small">Why: ${esc(v.paused.reason)}</p>` : ''}
      ${f === 'directions' ? `<label class="small">New directions for ${esc(lead?.name || 'the Lead')} <textarea class="note" rows="3" data-keep="pdir-${id}" placeholder="What should change? The Lead revises the plan and you approve it again."></textarea></label>
          <div class="row gap6 end"><button class="ghost" data-pform="">Back</button><button class="primary" data-pact="change">Send to the Lead</button></div>`
      : f === 'describe' ? `<label class="small">Project name <input data-keep="ptitle-${id}" value="${esc(p.title)}" maxlength="200"></label>
          <label class="small">Description <textarea rows="5" data-keep="pdetails-${id}">${esc(p.details)}</textarea></label>
          <div class="row gap6 end"><button class="ghost" data-pform="">Back</button><button class="primary" data-pact="describe">Save and re-plan</button></div>`
      : `<div class="row gap6 wrap"><button class="primary" data-pact="resume">Hand it back: carry on</button>
          <button class="ghost" data-pform="directions">Give new directions</button><button class="ghost" data-pform="describe">Change the description</button>
          <button class="ghost danger" data-pact="cancel">Cancel the project</button></div>`}
    </div>` : '';
  const takeBox = canTake && f === 'takeover' ? `<div class="card takeover"><b>Take over this project?</b>
      <p class="small">Everything stops: work that's running is stopped and nothing new starts until you hand it back. Then you can carry on, give new directions, change the description, or cancel.</p>
      <label class="small">Why (optional) <input class="note" data-keep="preason-${id}" placeholder="For example: I want to check the router first"></label>
      <div class="row gap6 end"><button class="ghost" data-pform="">Never mind</button><button class="primary danger-fill" data-pact="takeover">Take over now</button></div></div>` : '';

  const html = `<div class="row between gap8 wrap"><h3>${esc(p.title)}</h3>
      <span class="stage-chip ${p.status}">${esc(projectLabel(row))}</span></div>
    <div class="row wrap gap8 small muted"><span class="tag with-pic">${avatarImg(lead, 'tiny')}${esc(lead?.name || 'Lead')} leads it</span>
      ${v.plan_v ? `<span>Plan v${v.plan_v}</span>` : ''}<span>Started ${ago(p.created)}</span><span>#${p.id}</span></div>
    ${pausedBox}${takeBox}
    ${p.status === 'needs_you' && v.ask ? projectAsk({ ...row, question: p.question, payload: { ...row.payload, ask: v.ask } }, 'page')
      : p.status === 'needs_you' ? `<h4>Question for you</h4>${mdBox(p.question)}<div class="row gap6"><textarea class="note grow" rows="2" data-note="page-${p.id}" placeholder="Your answer"></textarea><button class="primary" data-approve="${p.id}">Send</button></div>` : ''}
    <div class="tabs" role="tablist">${[['plan', 'Plan'], ['lanes', 'Who does what'], ['timeline', 'Timeline'], ['brief', 'The brief']].map(([k, label]) =>
      `<button type="button" role="tab" data-ptab="${k}" aria-selected="${projUi.tab === k}">${label}</button>`).join('')}</div>
    <div class="ptab">${projUi.tab === 'plan' ? planTab : projUi.tab === 'lanes' ? lanesTab : projUi.tab === 'timeline' ? timeTab
      : `${mdBox(p.details || '(no description)')}${p.output && finished ? `<h4>Outcome</h4>${mdBox(p.output)}` : ''}`}</div>
    <div class="row gap8 end wrap" style="margin-top:12px">
      ${canTake && f !== 'takeover' ? `<button class="ghost" data-pform="takeover" title="Stop everything in this project and take the wheel">Take over</button>` : ''}
      ${['maintenance', 'active', 'needs_you'].includes(p.status) && stage && !['scoping', 'gathering', 'merging', 'approval'].includes(stage) ? `<button class="ghost" data-padd="${p.id}">Add a task</button>` : ''}
      ${p.status === 'maintenance' ? `<button class="ghost" data-pact="close">Close the project</button>` : ''}
      ${p.status === 'closed' ? `<button class="ghost" data-pact="maintenance">Reopen in Maintenance</button>` : ''}
      ${!finished && p.status !== 'paused' ? `<button class="ghost danger" data-pact="cancel">Cancel the project</button>` : ''}
    </div>`;
  swapHtml($('#detail'), html);
  if (!$('#detail-dialog').open) $('#detail-dialog').showModal();
}
async function projectAction(act, id) {
  if (act === 'cancel' && !confirm('Cancel this project? Work that is running stops, and nothing else in it will run.')) return;
  const body = act === 'takeover' ? { reason: keepVal(`preason-${id}`) }
    : act === 'change' ? { note: keepVal(`pdir-${id}`) }
    : act === 'describe' ? { title: keepVal(`ptitle-${id}`), details: keepVal(`pdetails-${id}`), note: '' } : {};
  await api(`/api/projects/${id}/${act === 'describe' ? 'change' : act}`, body);
  projUi.form = null; lastJson = ''; await refresh(); showProject(id, true);
}
$('#detail-dialog').addEventListener('close', () => { openDetail = null; openProject = null; projUi = { tab: 'plan', form: null }; taskUi.change = null; $('#detail').dataset.last = ''; });

async function showSkill(roleId, name) {
  const s = await api(`/api/skill?role=${roleId}&name=${encodeURIComponent(name)}`);
  openDetail = null;
  $('#detail').dataset.last = '';
  $('#detail').innerHTML = `<h3>${esc(s.name.replace(/\.md$/, ''))}</h3><p class="small muted">Written by ${esc(s.role)} from experience. It lives in their skills folder; edit or delete the file to change it.</p>${mdBox(s.content)}`;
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
const freshWiz = () => ({ step: 0, team: 'full', nameThemes: null, nameCustoms: null, look: null, error: '' });
let wiz = freshWiz();

// Name themes: pick as many as you like ("Plain job titles" stands alone), plus up to three of your own.
function toggleTheme(list, id) {
  if (id === 'jobs') return ['jobs'];
  const next = list.includes(id) ? list.filter((x) => x !== id) : [...list.filter((x) => x !== 'jobs'), id];
  return next.length ? next : ['jobs'];
}
function nameGrid(themes, picked, customs, attr, prefix) {
  return `<div class="choices">${themes.filter((t) => t.id !== 'custom').map((t) => `<button class="choice" ${attr}="${t.id}" aria-pressed="${picked.includes(t.id)}"><b>${esc(t.label)}</b></button>`).join('')}</div>
    <div class="form" style="margin-top:10px"><span class="small muted">Your own themes (up to ${state.setup.max_custom || 3}), for example "F1 drivers", "Studio Ghibli", "Maltese history":</span>
    <div class="row">${[0, 1, 2].map((i) => `<input id="${prefix}-c${i}" class="note" maxlength="60" placeholder="Your theme ${i + 1}" value="${esc(customs[i] || '')}" aria-label="Your theme ${i + 1}">`).join('')}</div></div>`;
}
const readCustoms = (prefix) => [0, 1, 2].map((i) => $(`#${prefix}-c${i}`)?.value.trim() || '').filter(Boolean);
function themeSummary(themes, customs) {
  const labels = themes.filter((t) => t !== 'jobs' || !customs.length).map((id) => state.setup.themes.find((t) => t.id === id)?.label).filter(Boolean);
  return [...labels, ...customs].join(', ');
}
const WSTEPS = ['Welcome', 'Your AI', 'Agent names', 'Look', 'Team', 'Done'];

function choiceGrid(items, current, attr) {
  return `<div class="choices">${items.map((it) => `<button class="choice" ${attr}="${it.id}" aria-pressed="${it.id === current}">
    <b>${esc(it.label)}</b>${it.about ? `<span class="small muted">${esc(it.about)}</span>` : ''}
    ${it.colors ? `<span class="swatches">${it.colors.map((c) => `<span style="background:${c}"></span>`).join('')}</span>` : ''}</button>`).join('')}</div>`;
}

function renderWizard() {
  const s = state.setup;
  wiz.nameThemes ??= [...s.name_themes]; wiz.nameCustoms ??= [...s.name_customs]; wiz.look ??= s.theme;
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
      <p class="small muted">Pick as many as you like. Each agent gets the name that suits its job best.</p>
      ${nameGrid(s.themes, wiz.nameThemes, wiz.nameCustoms, 'data-name-theme', 'w')}`;
  } else if (step === 3) {
    body = `<h3>Pick a look</h3><p>You can change it any time in Settings.</p>${choiceGrid(LOOKS, wiz.look, 'data-look')}`;
  } else if (step === 4) {
    body = `<h3>Your starting team</h3>${choiceGrid([
      { id: 'full', label: 'Lead + three helpers', about: 'A Lead, a Researcher, a Developer and an Ops agent' },
      { id: 'lead', label: 'Just the Lead', about: 'The Lead hires the right people as your goals need them (you approve each hire)' },
    ], wiz.team, 'data-team')}`;
  } else {
    const ready = Object.values(state.providers).filter((p) => p.ok).map((p) => p.name);
    body = `<h3>All set</h3><ul>
      <li>Account: <b>${esc(s.account || 'not created')}</b></li>
      <li>AI ready: <b>${esc(ready.join(' and ') || 'none yet (set it up from the top bar later)')}</b></li>
      <li>Agent names: <b>${esc(themeSummary(wiz.nameThemes, wiz.nameCustoms))}</b></li>
      <li>Look: <b>${esc(LOOKS.find((l) => l.id === wiz.look)?.label)}</b></li>
      <li>Team: <b>${wiz.team === 'lead' ? 'just the Lead' : 'Lead + three helpers'}</b></li></ul>
      ${!(wiz.nameThemes.length === 1 && wiz.nameThemes[0] === 'jobs' && !wiz.nameCustoms.length) ? '<p class="small muted">Your agents will get their new names over the next few seconds.</p>' : ''}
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
      wiz.nameCustoms = readCustoms('w');
    }
    if (wiz.step === 3) await api('/api/settings', { theme: wiz.look });
    if (dir === 'finish') {
      await api('/api/setup/team', { mode: wiz.team });
      await api('/api/settings', { name_themes: wiz.nameThemes, name_customs: wiz.nameCustoms, rename: 'always', theme: wiz.look, done: true });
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
  else if (u.status === 'waiting') html += `<p><b>Update waiting for ${u.waiting_for || 'running'} task${u.waiting_for === 1 ? '' : 's'} to finish.</b></p>${bar(null)}
      <p class="small muted">No new tasks start until the update is done. It installs by itself when the running work is finished.</p>
      <div class="row gap8"><button class="ghost danger" data-update-now>Update now anyway</button><button class="ghost" data-update-cancel>Cancel update</button></div>`;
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
  let res;
  try { res = await api('/api/update/apply', {}); } catch (e) { updating = null; return renderUpdate(e.message); }
  if (res.status === 'waiting') { updating = null; lastJson = ''; await refresh(); return renderUpdate(); }
  applyUpdateWatch(from);
}

function applyUpdateWatch(from = state.version) {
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
let setNames = null;   // name themes being picked in Settings, not saved yet
// Changes in Settings wait here until Save; Cancel throws them away.
let pending = { settings: {}, models: {} };
const isDirty = () => Object.keys(pending.settings).length > 0 || Object.keys(pending.models).length > 0 || setNames !== null;
function markDirty() { const u = $('#unsaved'); if (u) u.hidden = !isDirty(); }
const pendingRole = (r) => ({ ...r, ...(pending.models[r.id] || {}) });
// The Dungeon Keeper's vault. Changes here save straight away.
let vault = null, vaultEdit = null, vaultKind = null;
const VAULT_TYPES = { password: 'Password', token: 'Token', ssh_key: 'SSH key', totp: 'Two-factor (TOTP)', note: 'Secure note' };
async function loadVault() { vault = await api('/api/vault'); $('#settings').dataset.last = ''; renderSettings(); }
function vaultSection() {
  if (!vault) { loadVault(); return '<p class="muted">Opening the vault…</p>'; }
  const v = vault, ACC = [['', 'No'], ['ask', 'Ask me'], ['always', 'Always']];
  if (v.locked) return `<h4>Vault: the Dungeon Keeper</h4><p>The vault is locked. Type its passphrase to let the Dungeon Keeper hand out secrets again.</p>
    <div class="row gap8"><input id="v-pass" type="password" class="note" placeholder="Vault passphrase" autocomplete="current-password"><button class="primary" data-vault="unlock">Unlock</button></div>`;
  const e = vaultEdit || {};
  const kind = vaultKind ?? e.type ?? 'password';
  const VALUE = { password: 'Password', token: 'Token', ssh_key: 'Private key (the whole thing, with the BEGIN and END lines)', totp: 'Two-factor seed (the code under the QR code, or the otpauth:// link)', note: 'Note' };
  const expiry = (x) => x.days_left == null ? '' : x.days_left < 0 ? `<br><span class="small error">Expired ${-x.days_left} day${x.days_left === -1 ? '' : 's'} ago</span>`
    : x.days_left <= 14 ? `<br><span class="small" style="color:var(--warn)">Expires in ${x.days_left} day${x.days_left === 1 ? '' : 's'}</span>` : `<br><span class="small muted">Expires ${esc(x.expires)}</span>`;
  return `<h4>Vault: the Dungeon Keeper</h4>
    <p class="small muted">The Dungeon Keeper is part of Lighthouse, not an AI. It keeps passwords, tokens, keys and two-factor seeds encrypted on this server. Agents never get a value: they ask the Keeper to run a command for them, and the Keeper fills the value in, checks the command is aimed at the secret's hosts, and blanks the value out of what comes back. Changes here save straight away.</p>
    <details class="small"><summary>How safe is this?</summary><div class="md">
      <p><b>What it protects against:</b> secrets ending up in AI conversations, logs, notes or skills; an agent using a secret you didn't give it; a secret being used against the wrong machine; agents casually printing or encoding a value.</p>
      <p><b>What it can't fully stop:</b> the agents run as the same Linux user as Lighthouse, so an agent that deliberately sets out to break the rules could still read Lighthouse's own files. Lighthouse tells agents never to touch them and watches for changes, but it isn't a wall.</p>
      <ul><li>Give each secret its hosts, and only the access each agent needs.</li><li>Use "Ask me" for anything important, and a passphrase if you'd rather unlock it yourself after restarts.</li><li>Use HTTPS (for example through Nginx Proxy Manager) when you open Lighthouse from other devices, so the secrets you type aren't sent in plain text over your network.</li></ul></div></details>
    <table class="models vault"><thead><tr><th>Secret</th>${state.roles.map((r) => `<th>${esc(r.name)}</th>`).join('')}<th></th></tr></thead><tbody>
    ${v.secrets.map((x) => `<tr><td><b>${esc(x.name)}</b> <span class="tag kind">${esc(VAULT_TYPES[x.type] || x.type)}</span>${x.has_totp ? ' <span class="tag kind">+ two-factor</span>' : ''}
      ${x.username ? `<br><span class="small muted">user: ${esc(x.username)}</span>` : ''}${x.hosts.length ? `<br><span class="small muted">for: ${esc(x.hosts.join(', '))}</span>` : ''}
      ${x.note ? `<br><span class="small muted">${esc(x.note)}</span>` : ''}${expiry(x)}</td>
      ${state.roles.map((r) => `<td><select data-vault-grant="${x.id}" data-role-id="${r.id}" aria-label="${esc(r.name)} access to ${esc(x.name)}">${ACC.map(([k, l]) => `<option value="${k}" ${(x.grants[r.id] || '') === k ? 'selected' : ''}>${l}</option>`).join('')}</select></td>`).join('')}
      <td class="row gap6"><button class="pill" data-vault="show" data-id="${x.id}">Show</button><button class="pill" data-vault="edit" data-id="${x.id}">Edit</button><button class="pill danger" data-vault="delete" data-id="${x.id}">Delete</button></td></tr>`).join('')
      || `<tr><td colspan="${state.roles.length + 2}" class="muted small">No secrets yet. Add one below.</td></tr>`}
    </tbody></table>
    <p class="small muted">"Ask me" means the Keeper asks you each time (allow once, always, or deny). Supervised agents are always asked.</p>
    <h4>${e.id ? 'Edit ' + esc(e.name) : 'Add a secret'}</h4>
    <div class="form">
      <div class="row"><label>Name <input id="v-name" maxlength="60" placeholder="NAS admin" value="${esc(e.name || '')}"></label>
        <label>Kind <select id="v-type" ${e.id ? 'disabled' : ''}>${Object.entries(VAULT_TYPES).map(([k, l]) => `<option value="${k}" ${kind === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
      ${['password', 'ssh_key', 'token'].includes(kind) ? `<label>Username (optional) <input id="v-user" maxlength="200" autocomplete="off" value="${esc(e.username || '')}"></label>` : ''}
      <label>${e.id ? `New ${VALUE[kind].split(' (')[0].toLowerCase()} (leave empty to keep it)` : VALUE[kind]}
        ${kind === 'ssh_key' || kind === 'note' ? '<textarea id="v-value" rows="4" autocomplete="off" spellcheck="false"></textarea>' : '<input id="v-value" type="password" autocomplete="new-password">'}</label>
      ${kind === 'password' ? `<label>Two-factor seed (optional) <input id="v-totp" type="password" autocomplete="off" placeholder="${e.has_totp ? 'Kept. Type a new one to replace it, or a single space to remove it' : 'If this login also asks for a 6-digit code'}"></label>` : ''}
      <div class="row"><label>Hosts it's for (recommended) <input id="v-hosts" placeholder="nas.local, 192.168.1.10" value="${esc((e.hosts || []).join(', '))}"></label>
        <label>Expires (optional) <input id="v-expires" type="date" value="${esc(e.expires || '')}"></label></div>
      <p class="hint">With hosts set, agents can only use it in commands aimed at those machines or sites. Lighthouse reminds you two weeks before a secret expires.</p>
      <label>Note (optional) <input id="v-note" maxlength="500" placeholder="What it's for" value="${esc(e.note || '')}"></label>
      <div class="row end gap8">${e.id ? '<button class="ghost" data-vault="cancel-edit">Cancel</button>' : ''}<button class="primary" data-vault="save">${e.id ? 'Save secret' : 'Add secret'}</button></div>
    </div>
    <h4>Unlocking</h4>
    <p class="small">${v.mode === 'auto' ? 'The vault unlocks by itself when Lighthouse starts, so agents can use secrets while you are away. Anyone with full access to this server could also open it.' : 'The vault needs your passphrase after every restart. Safer, but agents cannot use secrets until you unlock it.'}</p>
    <div class="row gap8 wrap">${v.mode === 'auto'
      ? '<input id="v-newpass" type="password" class="note" style="flex:1" placeholder="New vault passphrase (10+ characters)" autocomplete="new-password"><button class="ghost" data-vault="passphrase">Use a passphrase</button>'
      : '<button class="ghost" data-vault="auto">Switch to unlocking by itself</button><button class="ghost" data-vault="lock">Lock now</button>'}</div>
    <h4>Recent use</h4>
    <div class="small log">${v.log.map((l) => `<div><span class="muted mono">${new Date(l.ts * 1000).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</span> ${esc(l.agent)} · ${esc(l.secret)} · ${esc(l.action)}${l.task_id ? ` · task #${l.task_id}` : ''}</div>`).join('') || '<span class="muted">Nothing yet.</span>'}</div>`;
}
async function vaultAction(el, d) {
  const act = d.vault;
  if (act === 'unlock') await api('/api/vault/unlock', { passphrase: $('#v-pass').value });
  else if (act === 'save') {
    const totp = $('#v-totp')?.value;
    await api('/api/vault/secret', { id: vaultEdit?.id, type: $('#v-type').value, name: $('#v-name').value, username: $('#v-user')?.value || '',
      value: $('#v-value').value, note: $('#v-note').value, hosts: $('#v-hosts').value, expires: $('#v-expires').value,
      totp: totp ? totp : (vaultEdit ? null : '') });
    vaultEdit = null; vaultKind = null;
    document.querySelectorAll('#settings [id^="v-"]').forEach((i) => { i.value = ''; });   // ready for the next one
  } else if (act === 'edit') { vaultEdit = vault.secrets.find((x) => x.id === d.id); vaultKind = null; document.querySelectorAll('#settings [id^="v-"]').forEach((i) => { i.value = ''; }); }
  else if (act === 'cancel-edit') { vaultEdit = null; vaultKind = null; document.querySelectorAll('#settings [id^="v-"]').forEach((i) => { i.value = ''; }); }
  else if (act === 'delete') { if (!confirm('Delete this secret? Agents will no longer be able to use it.')) return; await api('/api/vault/delete', { id: d.id }); }
  else if (act === 'show') {
    const { value } = await api('/api/vault/reveal', { id: d.id });
    el.textContent = 'Shown'; alert(value);   // shown only to you, and logged
  } else if (act === 'passphrase') { await api('/api/vault/passphrase', { passphrase: $('#v-newpass').value }); alert('Done. The vault now needs this passphrase after every restart. Keep it somewhere safe: without it the secrets cannot be recovered.'); }
  else if (act === 'auto') { if (!confirm('Unlock the vault by itself at start? Anyone with full access to this server could then open it.')) return; await api('/api/vault/passphrase', { passphrase: '' }); }
  else if (act === 'lock') await api('/api/vault/lock', {});
  await loadVault(); lastJson = ''; refresh();
}
document.addEventListener('change', async (ev) => {
  if (ev.target.id === 'v-type') { vaultKind = ev.target.value; const keep = ['v-name', 'v-hosts', 'v-note', 'v-expires'].map((i) => $('#' + i)?.value); $('#settings').dataset.last = ''; renderSettings(); ['v-name', 'v-hosts', 'v-note', 'v-expires'].forEach((i, n) => { if ($('#' + i)) $('#' + i).value = keep[n] || ''; }); return; }
  const sel = ev.target.closest('[data-vault-grant]'); if (!sel) return;
  try { await api('/api/vault/grant', { id: sel.dataset.vaultGrant, role_id: +sel.dataset.roleId, how: sel.value }); await loadVault(); } catch (e) { alert(e.message); }
});

// Settings is split into sections, chosen from the list on the left.
let settingsTab = 'team';
const SECTIONS = [['team', 'Team'], ['vault', 'Vault'], ['safety', 'Safety'], ['names', 'Agent names'], ['look', 'Appearance'], ['ai', 'AI and sign-in'], ['account', 'Account'], ['updates', 'Updates']];
function aiSelect(r) {
  return `<select data-m="provider" aria-label="AI for ${esc(r.name)}">${[['auto', 'Auto'], ['claude', 'Claude Code'], ['codex', 'Codex']]
    .map(([k, l]) => `<option value="${k}" ${r.provider === k ? 'selected' : ''}>${l}</option>`).join('')}</select>`;
}
function backupCell(r) {
  if (r.provider === 'auto') return '<span class="small muted">Auto: uses whichever AI is free</span>';
  return `<select data-m="backup_model" aria-label="Backup model on ${AI[OTHER_AI[r.provider]]} for ${esc(r.name)}">${modelOptions(OTHER_AI[r.provider], r.backup_model)}</select><br><span class="small muted">on ${AI[OTHER_AI[r.provider]]}</span>`;
}
function settingsSection(tab) {
  const s = state.setup;
  if (tab === 'team') return `
    <h4>Team access</h4>
    <div class="team-access">
      <div class="row between"><span class="small muted">How much can agents do on their own?</span><b id="team-access-label" class="small"></b></div>
      <input type="range" id="team-slider" min="0" max="2" step="1" value="${ACCESS_STOPS.indexOf(teamLevel())}" aria-label="Access level for the whole team">
      <div class="access-stops" aria-hidden="true"><span>Supervised</span><span>Cautious</span><span>Autonomous</span></div>
      <p class="small muted" id="team-access-about"></p>
    </div>
    <h4>Models</h4>
    <p class="small muted">Leave everything on Auto and Lighthouse chooses: the AI with the most quota left, and a lighter or stronger model depending on how hard each task is. Or pick yourself. The backup is used when the other AI takes over.</p>
    <table class="models"><thead><tr><th>Agent</th><th>AI</th><th>Model</th><th>Backup</th></tr></thead><tbody>
    ${state.roles.map(pendingRole).map((r) => `<tr data-models-row="${r.id}"><td>${esc(r.name)}${r.name !== r.title ? `<br><span class="small muted">${esc(r.title)}</span>` : ''}</td>
      <td>${aiSelect(r)}</td>
      <td><select data-m="model" aria-label="Model for ${esc(r.name)}">${modelOptions(r.provider, r.model)}</select></td>
      <td>${backupCell(r)}</td></tr>`).join('')}
    </tbody></table>
    <div class="row gap8" style="margin-top:8px"><button class="ghost" data-all-auto>Set everyone to Auto</button></div>
    <h4>What the team knows about your setup</h4>
    <p class="small muted">Every agent reads this before each task, so they don't have to ask again. Agents add facts here when you tell them something (like where your Proxmox host is). Add or fix anything yourself. Never put passwords here: those go in the Vault.</p>
    <textarea id="s-notes" rows="6" class="note" style="width:100%" placeholder="- Proxmox host: pve1 at 192.168.1.5 (web UI on 8006)&#10;- NAS: Synology at nas.local&#10;- Home Assistant: 192.168.1.20">${esc(pending.settings.setup_notes ?? s.setup_notes ?? '')}</textarea>
    <h4>Projects</h4>
    <label class="check"><input type="checkbox" id="s-phase-gate" ${(pending.settings.phase_gate ?? s.phase_gate) ? 'checked' : ''}> Ask me before each new phase starts</label>
    <p class="hint">You always approve the plan first. With this off, phases follow each other without asking.</p>
    <label class="check"><input type="checkbox" id="s-auto-merge" ${(pending.settings.auto_merge_projects ?? s.auto_merge_projects) ? 'checked' : ''}> In a plan I approved, add work that passed review without asking</label>
    <p class="hint">Outside projects, Lighthouse always asks before adding reviewed work to the main version.</p>
    <h4>Daily meeting</h4>
    <p class="small muted">Once a day the Lead tells you and the whole team, at a high level, what everyone did, what it means for the others, what's stuck, and the plan. Every agent reads it before its next task. Days with no news are skipped.</p>
    <div class="row gap8 wrap">
      <label class="check"><input type="checkbox" id="s-meet-on" ${(pending.settings.meeting_on ?? s.meeting_on) ? 'checked' : ''}> Hold a daily meeting</label>
      <label class="row gap6 small">at <input type="time" id="s-meet-time" value="${esc(pending.settings.meeting_time ?? s.meeting_time)}" class="note" style="width:auto"></label>
    </div>`;
  if (tab === 'vault') return vaultSection();
  if (tab === 'safety') return `<h4>Safety</h4>
    <div class="form">
      <label>Attempts before asking you <input type="number" id="s-attempts" min="1" max="10" value="${pending.settings.max_attempts ?? s.max_attempts}"></label>
      <p class="hint">If a task fails, the agent tries again up to this many times. Then it asks you: try again, use a more capable model, or stop.</p>
      <label>Longest a task may run (minutes) <input type="number" id="s-minutes" min="5" max="240" value="${pending.settings.task_minutes ?? s.task_minutes}"></label>
      <p class="hint">An agent that runs longer, or keeps repeating the same step, is stopped and counts as a failed attempt.</p>
    </div>
    <h4>Always on</h4>
    <ul class="small">
      <li>Agents leave Lighthouse itself alone (its program, data and service). If one changes Lighthouse's files without your approval, the change is undone.</li>
      <li>Before every update your data is backed up. If a new version won't start, Lighthouse goes back to the one that worked.</li>
      <li>Updates wait for running tasks to finish, and no new tasks start meanwhile.</li>
      <li>Sign-in locks for 15 minutes after 5 wrong passwords from one device.</li>
      <li>An AI whose session or weekly limit is used up gets no new work until it resets.</li>
      <li>You're asked before a project grows past 30 tasks, or after 8 hand-offs in a row.</li>
    </ul>`;
  if (tab === 'names') return `<h4>Agent names</h4><p class="small muted">Now: ${esc(themeSummary(s.name_themes, s.name_customs))}. Pick as many as you like.</p>
    ${nameGrid(s.themes, setNames ?? s.name_themes, pending.settings.name_customs ?? s.name_customs, 'data-set-names', 's')}
    <div class="row gap8 wrap" style="margin-top:8px"><button class="ghost" data-rename>Save and rename everyone now</button><span class="small muted">Saving keeps current names; new agents use the themes.</span></div>`;
  if (tab === 'look') return `<h4>Appearance</h4>${choiceGrid(LOOKS, pending.settings.theme || s.theme, 'data-set-look')}`;
  if (tab === 'ai') return `<h4>AI and sign-in</h4><p class="small muted">Agents only ever use your own sign-in, never API keys.</p>
    ${Object.entries(state.providers).map(([k, p]) => `<div class="tool-row"><div><b>${esc(p.name)}</b><br><span class="small ${p.ok ? 'success' : 'muted'}">${p.ok ? '✓ signed in' : esc(p.text)}</span>
      ${p.usage ? `<br><span class="small muted">${p.usage.session ? `Session ${Math.round(p.usage.session.pct)}% used` : ''}${p.usage.week ? ` · Week ${Math.round(p.usage.week.pct)}% used` : ''}</span>` : ''}</div>
      <div class="row gap6">${p.ok ? `<button class="ghost" data-selftest="${k}" ${p.selftest?.running ? 'disabled' : ''}>${p.selftest?.running ? 'Testing…' : 'Test running commands'}</button>` : ''}
      <button class="${p.ok ? 'ghost' : 'primary'}" data-tool="${k}">${p.ok ? 'Manage' : p.text === 'not installed' ? 'Install' : 'Sign in'}</button></div></div>
      ${p.selftest?.results?.length ? `<div class="selftest">${p.selftest.results.map((r) => `<div class="small"><b class="${r.ok ? 'success' : 'error'}">${r.ok ? '✓' : '✗'} ${r.access === 'readonly' ? 'Look-only (Supervised, planning)' : 'Full access (Cautious, Autonomous)'}: ${r.ok ? 'it ran a command' : 'it could not run a command'}</b>
        ${r.ok ? '' : `<details open><summary class="muted">What happened</summary><pre>${esc([r.error, ...(r.events || []), r.reply ? 'Reply: ' + r.reply : ''].filter(Boolean).join('\n'))}</pre></details>`}</div>`).join('')}</div>` : ''}`).join('')}
    <p class="small muted">The test asks each AI to run one tiny command, the same way agents do, and shows exactly what went wrong if it can't. It uses a sliver of your quota.</p>`;
  if (tab === 'account') return `<h4>Account</h4><p class="small">${s.account ? 'Signed in as <b>' + esc(s.account) + '</b>' : 'No account yet.'}</p>
    <div class="form"><div class="row"><label>${s.account ? 'New password' : 'Username'} <input id="s-a" ${s.account ? 'type="password" autocomplete="new-password"' : 'autocomplete="username"'}></label>
      ${s.account ? '' : '<label>Password <input id="s-b" type="password" autocomplete="new-password"></label>'}
      <button class="ghost" data-save-account style="align-self:flex-end">Save</button></div></div>
    <div class="row gap8" style="margin-top:12px">${s.local ? '' : '<button class="ghost" data-logout>Sign out</button>'}<button class="ghost" data-rerun>Run the setup again</button></div>`;
  const u = state.update || {};
  return `<h4>Updates</h4><p>You have version <b>${esc(state.version)}</b>.${u.available ? ` Version <b>${esc(u.latest)}</b> is ready.` : ''}</p>
    <p class="small muted">Before updating, Lighthouse saves a copy of your data. If agents are working, it waits for them to finish and starts no new tasks until the update is done.</p>
    <button class="primary" data-open-update>Check for updates</button>`;
}
function renderSettings() {
  const html = `<h3>Settings</h3><div class="settings-layout">
    <nav class="settings-nav" aria-label="Settings sections">${SECTIONS.map(([k, l]) => `<button class="${k === settingsTab ? 'on' : ''}" data-settings-tab="${k}" aria-current="${k === settingsTab}">${l}</button>`).join('')}</nav>
    <div class="settings-body">${settingsSection(settingsTab)}</div></div>`;
  const box = $('#settings');
  const keep = {}; box.querySelectorAll('input').forEach((i) => { keep[i.id] = i.value; });
  if (box.dataset.last !== html) {
    box.dataset.last = html; box.innerHTML = html;
    Object.entries(keep).forEach(([id, v]) => { const el = document.getElementById(id); if (el && v) el.value = v; });
  }
  drawTeamAccess();
}

// Forms
function formError(form, msg) { const p = form.querySelector('.error'); p.textContent = msg || ''; p.hidden = !msg; }

// New task: goes to the Lead, who passes it on (or pick an agent yourself).
// New project: the Lead plans it, splits it into tasks and shares them out.
let taskMode = 'task';
function openTaskForm(mode, projectId = null) {
  if (!state.roles.length) return openRoleForm();
  taskMode = mode; taskProject = projectId;
  const f = $('#task-form'), project = mode === 'project';
  f.reset(); formError(f);
  const lead = state.roles.find((r) => r.is_lead);
  $('#task-head').textContent = project ? 'New project' : 'New task';
  $('#task-about').textContent = project
    ? `${lead ? lead.name : 'The Lead'} plans it, splits it into tasks and shares them out across the team, hiring if needed.`
    : `${lead ? lead.name + ' (the Lead)' : 'The Lead'} passes it to the right agent. Or pick one yourself.`;
  $('#task-title-label').textContent = project ? 'Project name' : 'What needs doing?';
  f.elements.title.placeholder = project ? 'Nightly backups for every VM' : 'Check why the nightly backup failed';
  $('#task-role-wrap').hidden = project;
  f.elements.role_id.innerHTML = state.roles.map((r) => `<option value="${r.id}">${esc(r.name)}${r.name !== r.title ? ' (' + esc(r.title) + ')' : ''}${r.is_lead ? ', decides who does it' : ''}</option>`).join('');
  if (lead) f.elements.role_id.value = lead.id;
  $('#task-go').textContent = project ? 'Start project' : 'Start task';
  if (projectId) {
    const pr = state.tasks.find((t) => t.id === projectId);
    $('#task-head').textContent = 'Add a task to the project';
    $('#task-about').textContent = `It becomes part of "${pr ? pr.title : 'the project'}". ${lead ? lead.name : 'The Lead'} passes it on, or pick someone yourself.`;
  }
  $('#task-dialog').showModal();
}

function openRoleForm(role) {
  const f = $('#role-form');
  f.reset(); formError(f);
  for (const k of ['id', 'name', 'title', 'job', 'provider', 'access', 'budget']) f.elements[k].value = role ? (role[k] ?? '') : (k === 'provider' ? 'claude' : k === 'access' ? 'cautious' : '');
  setAccess(role ? role.access : 'inherit');
  if (!role) f.elements.provider.value = 'auto';
  fillModelSelects(f, role ? role.model : 'auto', role ? role.backup_model : 'auto');
  if (role && !role.budget) f.elements.budget.value = '';
  f.elements.review.checked = !!role?.review;
  $('#name-options').hidden = true; $('#name-options').innerHTML = ''; shownNames = []; nameBatch = [];
  f.elements.profile.value = ''; $('#fill-note').hidden = true;
  $('#role-delete').hidden = !role || !!role.is_lead;
  $('#role-head').textContent = role ? `${role.name}${role.name !== role.title ? ' · ' + role.title : ''}` : 'New agent';
  editing = role ? role.id : null;
  $('#role-pic').hidden = !role; $('#pic-tools').hidden = !role;
  if (role) drawPicture(role);
  showTab('settings');
  $('#role-tabs').querySelectorAll('[data-tab=profile],[data-tab=skills]').forEach((t) => { t.hidden = !role; });
  $('#role-dialog').showModal();
}

$('#task-form').addEventListener('submit', async (ev) => {
  const f = ev.target;
  if (ev.submitter?.value !== 'ok') return;
  ev.preventDefault();
  try {
    await api('/api/tasks', { title: f.elements.title.value, details: f.elements.details.value, kind: taskMode, role_id: taskMode === 'project' ? null : +f.elements.role_id.value, project_id: taskProject });
    $('#task-dialog').close(); lastJson = ''; await refresh();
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
      if (!f.elements.name.value.trim() && !(state.setup.name_themes.join() === 'jobs' && !state.setup.name_customs.length)) { btn.textContent = 'Picking a name…'; }
      await api('/api/roles', { id: f.elements.id.value ? +f.elements.id.value : null, name: f.elements.name.value, title: f.elements.title.value, job: f.elements.job.value, provider: f.elements.provider.value, model: f.elements.model.value, backup_model: f.elements.backup_model.value, ...(editing ? {} : { profile: f.elements.profile.value }), access: f.elements.access.value, budget: f.elements.budget.value || 0, review: f.elements.review.checked });
    }
    $('#role-dialog').close(); refresh();
  } catch (e) { formError(f, e.message); } finally { if (btn) { btn.disabled = false; btn.textContent = action === 'delete' ? 'Remove' : 'Save'; } }
});

// Name ideas: ask the AI for a few names from your themes; click one to use it, or type your own.
let shownNames = [];   // every name already suggested, so More ideas never repeats one
let nameBatch = [];    // the five on screen now
async function suggestNames(more) {
  const f = $('#role-form'), b = $('#suggest-name'), box = $('#name-options');
  if (!f.elements.title.value.trim()) { f.elements.title.focus(); return formError(f, 'Type the job title first, so the names can fit it.'); }
  formError(f);
  if (!more) shownNames = [];
  b.disabled = true; b.textContent = 'Thinking…';
  box.hidden = false;
  if (!more) box.innerHTML = '<span class="small muted">Finding names that fit…</span>';
  try {
    const { names } = await api('/api/suggest-name', { title: f.elements.title.value, job: f.elements.job.value, id: f.elements.id.value ? +f.elements.id.value : null, avoid: shownNames });
    shownNames = [...shownNames, ...names];
    nameBatch = names;
    box.innerHTML = `<span class="small muted">Pick one, or type your own above:</span>
      <div class="row wrap gap6">${nameBatch.map((n) => `<button type="button" class="pill name-pick" data-pick-name="${esc(n)}" aria-pressed="${n === f.elements.name.value}">${esc(n)}</button>`).join('')}
      <button type="button" class="pill" data-more-names>More ideas</button></div>`;
  } catch (e) { box.innerHTML = ''; box.hidden = true; formError(f, e.message); }
  finally { b.disabled = false; b.textContent = 'Suggest names'; }
}
$('#suggest-name').addEventListener('click', () => suggestNames(false));

// Fill in for me: a starting point for a new agent from its job title, ready to edit.
$('#fill-agent').addEventListener('click', async (ev) => {
  const f = $('#role-form'), b = ev.currentTarget;
  b.disabled = true; b.textContent = 'Filling in…';
  try {
    const d = await api('/api/agent-draft', { title: f.elements.title.value, job: f.elements.job.value });
    if (!f.elements.title.value.trim()) f.elements.title.value = f.elements.job.value.slice(0, 40);
    f.elements.job.value = d.job;
    // The AI and model are left as they are (Auto for a new agent), so the model is picked per task.
    f.elements.review.checked = !!d.review;
    if (!editing) f.elements.profile.value = d.profile || '';
    if (d.names?.length) {
      if (!f.elements.name.value.trim()) f.elements.name.value = d.names[0];
      shownNames = d.names; nameBatch = d.names;
      $('#name-options').hidden = false;
      $('#name-options').innerHTML = `<span class="small muted">Pick one, or type your own above:</span>
        <div class="row wrap gap6">${nameBatch.map((n) => `<button type="button" class="pill name-pick" data-pick-name="${esc(n)}" aria-pressed="${n === f.elements.name.value}">${esc(n)}</button>`).join('')}
        <button type="button" class="pill" data-more-names>More ideas</button></div>`;
    }
    $('#fill-note').hidden = false;
    $('#fill-note').textContent = 'Filled in. Change anything you like' + (d.profile && !editing ? '; their profile is drafted too and appears in the Profile tab after you save.' : '.');
    formError(f);
  } catch (e) { formError(f, e.message); }
  finally { b.disabled = false; b.textContent = 'Fill in for me'; }
});
$('#name-options').addEventListener('click', (ev) => {
  const el = ev.target.closest('button'); if (!el) return;
  ev.stopPropagation();
  if (el.dataset.pickName) {
    $('#role-form').elements.name.value = el.dataset.pickName;
    $('#name-options').querySelectorAll('[data-pick-name]').forEach((x) => x.setAttribute('aria-pressed', x === el));
  } else if ('moreNames' in el.dataset) suggestNames(true);
});

// Agent picture: found online from the character's name, uploaded by you, or initials.
function drawPicture(r) {
  $('#role-pic').src = `/avatars/${r.id}?v=${r.avatar_v || 0}`;
  $('#pic-source').textContent = r.avatar === 'upload' ? 'Your picture.' : r.avatar === 'link' ? 'Picture from your link.' : r.avatar ? `Picture: ${r.avatar} (Wikipedia).` : 'No picture found, showing initials.';
}
async function pictureAction(action, data, url) {
  await api(`/api/roles/${editing}/picture`, { action, data, url });
  $('#pic-source').textContent = action === 'find' ? 'Looking online…' : 'Saved.';
  setTimeout(async () => { lastJson = ''; await refresh(); const r = roleById(editing); if (r) drawPicture(r); }, action === 'find' ? 4000 : 300);
}
$('#pic-tools').addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-pic]'); if (!b) return;
  if (b.dataset.pic === 'upload') return $('#pic-file').click();
  if (b.dataset.pic === 'link') { $('#pic-link').hidden = !$('#pic-link').hidden; if (!$('#pic-link').hidden) $('#pic-url').focus(); return; }
  if (b.dataset.pic === 'use-link') {
    const url = $('#pic-url').value.trim();
    if (!/^https?:\/\//i.test(url)) return alert('Paste a link that starts with http:// or https://');
    b.disabled = true;
    return pictureAction('url', null, url).then(() => { $('#pic-link').hidden = true; $('#pic-url').value = ''; })
      .catch((e) => alert(e.message)).finally(() => { b.disabled = false; });
  }
  pictureAction(b.dataset.pic).catch((e) => alert(e.message));
});
$('#pic-file').addEventListener('change', (ev) => {
  const file = ev.target.files[0]; if (!file) return;
  if (file.size > 1500000) return alert('That picture is too big (1.5 MB at most).');
  const reader = new FileReader();
  reader.onload = () => pictureAction('upload', reader.result).catch((e) => alert(e.message));
  reader.readAsDataURL(file); ev.target.value = '';
});

// Agent window: Settings / Profile / Skills tabs
let editing = null;   // id of the agent open in the window
function showTab(tab) {
  $('#role-tabs').querySelectorAll('[data-tab]').forEach((t) => t.setAttribute('aria-selected', t.dataset.tab === tab));
  $('#role-dialog').querySelectorAll('[data-pane]').forEach((p) => { p.hidden = p.dataset.pane !== tab; });
  if (tab !== 'settings' && editing) loadAgent(tab);
}
const paneError = (tab, msg) => { const p = $(`[data-pane=${tab}] .error`); p.textContent = msg || ''; p.hidden = !msg; };

async function loadAgent(tab) {
  const r = await api('/api/roles/' + editing);
  if (tab === 'profile') {
    $('#p-profile').value = r.profile || '';
    $('#p-profile').placeholder = r.profile ? '' : 'Being written… click "Write the profile again" if it stays empty.';
    $('#p-extra').value = r.extra || '';
    paneError('profile');
  } else {
    $('#skill-list').innerHTML = r.skill_list.map((k) => `<div class="skill-row"><div class="grow"><b class="mono small">${esc(k.name.replace(/\.md$/, ''))}</b>
        <span class="about small muted">${esc(k.about)} · ${ago(k.mtime)}</span></div>
        <button type="button" class="ghost" data-edit-skill="${esc(k.name)}">Edit</button>
        <button type="button" class="ghost danger" data-del-skill="${esc(k.name)}">Delete</button></div>`).join('')
      || '<p class="muted small">No skills yet. The agent adds them as it learns, or add one below.</p>';
  }
}
function clearSkillForm() { $('#k-old').value = ''; $('#k-name').value = ''; $('#k-content').value = ''; $('#skill-form-title').textContent = 'Add a skill'; paneError('skills'); }

$('#role-form').elements.provider.addEventListener('change', () => {
  const f = $('#role-form'); fillModelSelects(f, 'auto', 'auto');
});
$('#access-slider').addEventListener('input', (ev) => setAccess(ACCESS_STOPS[+ev.target.value]));
$('#access-inherit').addEventListener('change', (ev) => setAccess(ev.target.checked ? 'inherit' : teamLevel()));
document.addEventListener('change', (ev) => {
  if (ev.target.id !== 'team-slider') return;
  pending.settings.access_default = ACCESS_STOPS[+ev.target.value];
  drawTeamAccess(); markDirty();
});
document.addEventListener('change', async (ev) => {
  const row = ev.target.closest('[data-models-row]');
  if (!row || !ev.target.dataset.m) return;
  const id = +row.dataset.modelsRow, field = ev.target.dataset.m;
  const p = (pending.models[id] ??= {});
  p[field] = ev.target.value;
  if (field === 'provider') { p.model = 'auto'; p.backup_model = 'auto'; }
  $('#settings').dataset.last = ''; renderSettings(); markDirty();
});
// Safety numbers and your own name themes are remembered as you type.
document.addEventListener('input', (ev) => {
  const id = ev.target.id;
  if (id === 's-attempts') pending.settings.max_attempts = +ev.target.value;
  else if (id === 's-meet-on') pending.settings.meeting_on = ev.target.checked;
  else if (id === 's-notes') pending.settings.setup_notes = ev.target.value;
  else if (id === 's-phase-gate') pending.settings.phase_gate = ev.target.checked;
  else if (id === 's-auto-merge') pending.settings.auto_merge_projects = ev.target.checked;
  else if (id === 's-meet-time') pending.settings.meeting_time = ev.target.value;
  else if (id === 's-minutes') pending.settings.task_minutes = +ev.target.value;
  else if (/^s-c\d$/.test(id)) pending.settings.name_customs = readCustoms('s');
  else return;
  markDirty();
});
document.addEventListener('input', (ev) => { if (ev.target.id === 'team-slider') $('#team-access-label').textContent = ACCESS[ACCESS_STOPS[+ev.target.value]]; });
$('#role-tabs').addEventListener('click', (ev) => { const t = ev.target.closest('[data-tab]'); if (t) showTab(t.dataset.tab); });
$('#role-dialog').addEventListener('click', async (ev) => {
  const el = ev.target.closest('button'); if (!el) return;
  try {
    if ('closeRole' in el.dataset) $('#role-dialog').close();
    else if (el.id === 'p-save') {
      await api(`/api/roles/${editing}/profile`, { profile: $('#p-profile').value, extra: $('#p-extra').value });
      el.textContent = 'Saved ✓'; setTimeout(() => { el.textContent = 'Save'; }, 1500);
    } else if (el.id === 'p-rewrite') {
      if ($('#p-profile').value.trim() && !confirm('Replace the profile with a newly written one? Your additions stay.')) return;
      el.disabled = true; el.textContent = 'Writing…';
      const r = await api(`/api/roles/${editing}/profile`, { rewrite: true });
      $('#p-profile').value = r.profile;
      el.disabled = false; el.textContent = 'Write the profile again';
    } else if (el.dataset.editSkill) {
      const k = await api(`/api/skill?role=${editing}&name=${encodeURIComponent(el.dataset.editSkill)}`);
      $('#k-old').value = k.name; $('#k-name').value = k.name.replace(/\.md$/, ''); $('#k-content').value = k.content;
      $('#skill-form-title').textContent = 'Edit skill'; $('#k-content').focus();
    } else if (el.dataset.delSkill) {
      if (!confirm('Delete this skill?')) return;
      await api(`/api/roles/${editing}/skill-delete`, { name: el.dataset.delSkill });
      clearSkillForm(); loadAgent('skills'); refresh();
    } else if (el.id === 'k-clear') clearSkillForm();
    else if (el.id === 'k-save') {
      await api(`/api/roles/${editing}/skill`, { name: $('#k-name').value, content: $('#k-content').value, old: $('#k-old').value || null });
      clearSkillForm(); loadAgent('skills'); refresh();
    }
  } catch (e) { paneError(el.closest('[data-pane]')?.dataset.pane || 'settings', e.message); el.disabled = false; }
});

// Clicks
document.addEventListener('click', async (ev) => {
  const el = ev.target.closest('button');
  if (!el) return;
  const d = el.dataset;
  try {
    if (el.id === 'new-task') openTaskForm('task');
    else if (el.id === 'new-project') openTaskForm('project');
    else if (el.id === 'new-role') openRoleForm();
    else if (el.id === 'open-update') { renderUpdate(); $('#update-dialog').showModal(); checkUpdate(); }
    else if ('updateCheck' in d) checkUpdate();
    else if ('updateApply' in d) { el.disabled = true; applyUpdate(); }
    else if (d.settingsTab) { settingsTab = d.settingsTab; if (d.settingsTab === 'vault') vault = null; $('#settings').dataset.last = ''; renderSettings(); }
    else if ('openUpdate' in d) { $('#settings-dialog').close(); $('#open-update').click(); }
    else if ('allAuto' in d) {
      for (const r of state.roles) pending.models[r.id] = { provider: 'auto', model: 'auto', backup_model: 'auto' };
      $('#settings').dataset.last = ''; renderSettings(); markDirty();
    }
    else if ('updateNow' in d) { el.disabled = true; await api('/api/update/apply', { force: true }); applyUpdateWatch(); }
    else if ('updateCancel' in d) { await api('/api/update/cancel', {}); lastJson = ''; await refresh(); renderUpdate(); }
    else if (el.id === 'open-settings') { pending = { settings: {}, models: {} }; setNames = null; $('#settings').dataset.last = ''; renderSettings(); markDirty(); $('#settings-dialog').showModal(); }
    else if (d.role) openRoleForm(roleById(+d.role));
    else if (d.project) { if (openProject !== +d.project) projUi = { tab: 'plan', form: null }; showProject(+d.project); }
    else if (d.task) { taskUi.change = null; showDetail(+d.task); }
    else if (d.ptab) { projUi.tab = d.ptab; showProject(openProject, true); }
    else if ('pform' in d) { projUi.form = d.pform || null; showProject(openProject, true); }
    else if (d.pact) { el.disabled = true; await projectAction(d.pact, openProject); }
    else if (d.padd) openTaskForm('task', +d.padd);
    else if (d.pchoice) {
      const note = el.closest('[data-ask]')?.querySelector('[data-note]')?.value.trim() || '';
      if (d.pchoice === 'other' && !note) { const box = el.closest('[data-ask]').querySelector('[data-note]'); box.focus(); box.placeholder = 'Write what should change first'; return; }
      if (d.pchoice === 'deny' && !confirm('Turn the plan down? The project is cancelled.')) return;
      el.disabled = true;
      await api(`/api/tasks/${d.answer}/answer`, { choice: d.pchoice, approve: !['deny', 'cancel'].includes(d.pchoice), note });
      lastJson = ''; await refresh();
    }
    else if (d.selftest) { el.disabled = true; el.textContent = 'Testing…'; await api(`/api/selftest/${d.selftest}`, {}); lastJson = ''; refresh(); }
    else if (d.reply) {
      const box = document.querySelector(`[data-note="${d.reply}"]`), note = box?.value.trim() || '';
      if (!note) { box.focus(); box.placeholder = 'Type your answer first'; return; }
      el.disabled = true;
      await api(`/api/tasks/${d.reply}/answer`, { choice: 'reply', approve: true, note });
      lastJson = ''; await refresh();
    }
    else if (d.chatSend) {
      const text = keepVal(`chat-${d.chatSend}`).trim();
      if (!text) return;
      el.disabled = true;
      await api(`/api/tasks/${d.chatSend}/chat`, { text });
      document.querySelector(`[data-keep="chat-${d.chatSend}"]`).value = '';
      lastJson = ''; await refresh(); showDetail(+d.chatSend, true);
    }
    else if (d.changeOpen) { taskUi.change = +d.changeOpen; showDetail(+d.changeOpen, true); }
    else if ('changeClose' in d) { const id = taskUi.change; taskUi.change = null; showDetail(id, true); }
    else if (d.changeSave) {
      const id = +d.changeSave;
      el.disabled = true;
      await api(`/api/tasks/${id}/change`, { title: keepVal(`ct-${id}`), details: keepVal(`cd-${id}`) });
      taskUi.change = null; lastJson = ''; await refresh(); showDetail(id, true);
    }
    else if (d.tool) showTool(d.tool);
    else if ('briefing' in d) showBriefings();
    else if ('meetNow' in d) { el.disabled = true; await api('/api/meeting', {}); $('#detail-dialog').close(); lastJson = ''; refresh(); }
    else if (d.usageRefresh) { await api(`/api/usage/${d.usageRefresh}`, {}); lastJson = ''; refresh(); }
    else if (d.toolInstall || d.toolLogin || d.toolCancel) {
      const cli = d.toolInstall || d.toolLogin || d.toolCancel;
      el.disabled = true; el.textContent = d.toolCancel ? 'Cancelling…' : 'Starting…';
      await api(`/api/tools/${cli}/${d.toolInstall ? 'install' : d.toolLogin ? 'login' : 'cancel'}`, {});
      await refresh();
    }
    else if (d.skill) showSkill(+d.skillRole, d.skill);
    else if (d.choice) { el.disabled = true; await api(`/api/tasks/${d.answer}/answer`, { choice: d.choice, approve: !['stop', 'deny'].includes(d.choice) }); refresh(); }
    else if ('openVault' in d) { $('#open-settings').click(); settingsTab = 'vault'; $('#settings').dataset.last = ''; renderSettings(); }
    else if (d.vault) await vaultAction(el, d);
    else if (d.approve || d.decline) {
      const id = +(d.approve || d.decline);
      const note = document.querySelector(`[data-note="${id}"]`)?.value || document.querySelector(`[data-note="page-${id}"]`)?.value || '';
      el.disabled = true;
      await api(`/api/tasks/${id}/answer`, { approve: !!d.approve, note });
      refresh();
    } else if (d.cancel) { if (confirm('Cancel this task?')) { await api(`/api/tasks/${d.cancel}/cancel`, {}); refresh(); } }
    else if (d.retry) { await api(`/api/tasks/${d.retry}/retry`, {}); refresh(); }
    // wizard
    else if (d.wiz) { el.disabled = true; await wizardNext(d.wiz); }
    else if (d.nameTheme) { wiz.nameCustoms = readCustoms('w'); wiz.nameThemes = toggleTheme(wiz.nameThemes, d.nameTheme); $('#wizard').dataset.last = ''; renderWizard(); }
    else if (d.look) { wiz.look = d.look; applyLook(d.look); renderWizard(); }
    else if (d.team) { wiz.team = d.team; renderWizard(); }
    // settings
    else if (d.setLook) { applyLook(d.setLook); pending.settings.theme = d.setLook; $('#settings').dataset.last = ''; renderSettings(); markDirty(); }
    else if (d.setNames) { setNames = toggleTheme(setNames ?? state.setup.name_themes, d.setNames); $('#settings').dataset.last = ''; renderSettings(); markDirty(); }
    else if ('rename' in d) {
      el.disabled = true; el.textContent = 'Renaming…';
      pending.settings.name_customs = readCustoms('s');
      await saveSettings();
      await api('/api/settings', { rename: 'always', name_themes: state.setup.name_themes, name_customs: state.setup.name_customs });
      setTimeout(() => { el.disabled = false; el.textContent = 'Save and rename everyone'; lastJson = ''; refresh(); }, 4000);
    } else if ('saveAccount' in d) {
      const s = state.setup;
      const body = s.account ? { username: s.account, password: $('#s-a').value } : { username: $('#s-a').value.trim(), password: $('#s-b').value };
      await api('/api/setup/account', body);
      alert(s.account ? 'Password changed. Other devices need to sign in again.' : 'Account created.');
      lastJson = ''; refresh();
    } else if ('logout' in d) { await api('/api/logout', {}); location.reload(); }
    else if ('rerun' in d) { await api('/api/settings', { done: false }); $('#settings-dialog').close(); wiz = freshWiz(); lastJson = ''; refresh(); }
  } catch (e) { alert(e.message); el.disabled = false; }
});
async function saveSettings() {
  const body = { ...pending.settings };
  if (setNames !== null) body.name_themes = setNames;
  if (body.name_themes && !body.name_customs) body.name_customs = state.setup.name_customs;
  if (body.name_customs && !body.name_themes) body.name_themes = state.setup.name_themes;
  if (Object.keys(body).length) await api('/api/settings', body);
  for (const [id, m] of Object.entries(pending.models)) await api(`/api/roles/${id}/models`, m);
  pending = { settings: {}, models: {} }; setNames = null;
  lastJson = ''; await refresh(); $('#settings').dataset.last = ''; renderSettings(); markDirty();
}
function discardSettings() {
  pending = { settings: {}, models: {} }; setNames = null;
  applyLook(state.setup.theme); $('#settings').dataset.last = '';
}
$('#settings-save').addEventListener('click', async (ev) => {
  const b = ev.currentTarget;
  try { b.disabled = true; await saveSettings(); b.textContent = 'Saved ✓'; setTimeout(() => { b.textContent = 'Save'; }, 1500); }
  catch (e) { alert(e.message); } finally { b.disabled = false; }
});
$('#settings-save-close').addEventListener('click', async () => {
  try { await saveSettings(); $('#settings-dialog').close(); } catch (e) { alert(e.message); }
});
$('#settings-cancel').addEventListener('click', () => { discardSettings(); $('#settings-dialog').close(); });
// Escape or closing another way: ask before throwing changes away.
$('#settings-dialog').addEventListener('cancel', (ev) => {
  if (isDirty() && !confirm('You have unsaved changes in Settings. Close without saving?')) ev.preventDefault();
});
$('#settings-dialog').addEventListener('close', () => { discardSettings(); });

refresh();
setInterval(refresh, 2000);
