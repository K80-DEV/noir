
const THEME_DEFAULT = 'neon';

function applyTheme(t) {
  t = t || THEME_DEFAULT;
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem('cairn-theme', t); } catch (e) {}
  const meta = document.getElementById('themeColor');
  if (meta) {
    const bg = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
    if (bg) meta.content = bg;
  }
}

/* Only the media fields that the chosen settings use. */
function mediaRows() {
  const v = (id) => document.getElementById(id).value, show = (id, on) => { document.getElementById(id).closest('.row').hidden = !on; };
  const pic = v('imagegen_mode'), cf = v('imagegen_kind') === 'cloudflare', say = v('audiogen_mode');
  show('imagegen_kind', pic === 'custom'); show('imagegen_model', pic !== 'off'); show('imagegen_size', pic !== 'off');
  show('imagegen_base', pic === 'custom' && !cf); show('imagegen_cf_account', pic === 'custom' && cf);
  show('audiogen_model', say !== 'off'); show('audiogen_voice', say !== 'off'); show('audiogen_base', say === 'custom');
  show('media_key', pic === 'custom' || say === 'custom'); show('mediagen_max_mb', pic !== 'off' || say !== 'off');
}
['imagegen_mode', 'imagegen_kind', 'audiogen_mode'].forEach((id) => document.getElementById(id).addEventListener('change', mediaRows));

function onThemeChange() {
  const theme = document.getElementById('theme').value;
  applyTheme(theme);
  fetch('api/settings', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ theme: theme }) });
}

async function loadSettings() {
  try {
    const r = await fetch('api/settings');
    const s = await r.json();
    document.getElementById('model').value = s.model || '';
    document.getElementById('model_provider').value = s.model_provider || 'featherless';
    document.getElementById('model_custom').value = s.model_custom || '';
    document.getElementById('context_budget').value = s.context_budget || 262144;
    limitsLoad(s);
    updateBudgetWarn(s);
    document.getElementById('modelKeyStatus').textContent = s.model_key_set ? 'API key: set (write-only)' : 'API key: none — needed for hosted providers; Ollama / Custom run without one';
    document.getElementById('v1TokenStatus').textContent = s.v1_token_set ? (s.v1_token_weak ? 'v1 token: set (only ' + s.v1_token_len + ' chars - rotate it)' : 'v1 token: set') : 'v1 token: none — /v1 accepts the owner session only';
    onModelProviderChange();
    document.getElementById('custom_instructions').value = s.custom_instructions || '';
    plLoad();
    document.getElementById('embed_model').value = s.embed_model || '';
    document.getElementById('embed_provider').value = s.embed_provider || '';
    document.getElementById('embed_base').value = s.embed_base || '';
    embedKeys = s.embed_keys || [];
    embedShow(false);
    document.getElementById('conv_search').value = (s.conv_search === 'semantic') ? 'semantic' : 'keyword';
    document.getElementById('conv_sim_min').value = s.conv_sim_min || '0.50';
    document.getElementById('simVal').textContent = s.conv_sim_min || '0.50';
    embedStatus();
    var _mc22 = document.getElementById('mcpServers');
    if (_mc22) _mc22.value = s.mcp_servers || '';
    document.getElementById('temperature').value = s.temperature || '';
    document.getElementById('max_tokens').value = s.max_tokens || '';
    document.getElementById('top_p').value = s.top_p || '';
    document.getElementById('keep_going').checked = s.keep_going !== false;
    document.getElementById('model_params').value = s.model_params || '';
    const th = document.getElementById('theme');
    th.value = s.theme || THEME_DEFAULT;
    document.getElementById('title_gen').checked = s.title_gen !== 'off';
    document.getElementById('title_prompt').value = s.title_prompt || '';
    const mg = s.mediagen || {};
    document.getElementById('imagegen_mode').value = mg.image_mode || 'off';
    document.getElementById('imagegen_kind').value = mg.image_kind || 'openai';
    document.getElementById('imagegen_model').value = mg.image_model || '';
    document.getElementById('imagegen_size').value = mg.image_size || '1024x1024';
    document.getElementById('imagegen_base').value = mg.image_base || '';
    document.getElementById('imagegen_cf_account').value = mg.image_cf_account || '';
    document.getElementById('audiogen_mode').value = mg.audio_mode || 'off';
    document.getElementById('audiogen_model').value = mg.audio_model || '';
    document.getElementById('audiogen_voice').value = mg.audio_voice || 'alloy';
    document.getElementById('audiogen_base').value = mg.audio_base || '';
    document.getElementById('mediaKeyStatus').textContent = mg.media_key_set ? 'Media key: set (write-only)' : 'Media key: none';
    document.getElementById('mediagen_max_mb').value = mg.media_max_mb || '25';
    document.getElementById('mediagen_max_mb').disabled = !mg.media_max_owner;
    mediaRows();
    document.getElementById('mediaCapStatus').textContent = mg.media_max_owner ? '' : 'set by the owner';
    applyTheme(th.value);
    document.getElementById('search_provider').value = s.search_provider || 'duckduckgo_lite';
    document.getElementById('search_n').value = s.search_n || 10;
    document.getElementById('search_custom').value = s.search_custom || '';
    fillCustomForm(s.search_custom || '');
    document.getElementById('searchKeyStatus').textContent = s.search_key_set ? 'API key: set (write-only)' : 'API key: none';
    onSearchProviderChange();
    updateVersionLine(s);
    initLogsPanel(s);
    cxLoad();
    renderShortcuts(s);  // B-21
  } catch (e) {
    setStatus('saveStatus', 'warn', 'Could not load settings.');
  }
}

// --- Connectors ------------------------------------------------------------
// The list, the catalogue by category and one form for all of them. Secrets only go to the server.
const CX_KINDS = [['r', 'Read'], ['w', 'Create and change'], ['s', 'Send to others'], ['d', 'Delete, stop or restart'], ['x', 'Access rights and secrets']];
const CX_MODES = [['allow', 'Allow'], ['ask', 'Ask me'], ['off', 'Off']];
const CX_AREAS = [['', 'As above'], ['ask', 'Ask about everything'], ['read', 'Only reading'], ['off', 'Off']];
let cxData = null, cxCat = null, cxFlow = null;
function cxEl(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function cxRow(label, field) { const r = cxEl('div', 'row'), l = cxEl('label', '', label); field.id = field.id || 'cx' + Math.random().toString(36).slice(2); l.htmlFor = field.id; r.append(l, field); return r; }
function cxSelect(options, value, change) {
  const s = cxEl('select');
  options.forEach(([v, t]) => { const o = cxEl('option', '', t); o.value = v; s.appendChild(o); });
  s.value = value; s.addEventListener('change', () => change(s.value)); return s;
}
function cxBtn(text, cls, run) { const b = cxEl('button', 'btn ' + (cls || ''), text); b.type = 'button'; b.addEventListener('click', run); return b; }
async function cxPost(body) {
  try {
    const r = await fetch('api/connections', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (r.ok && j.connections) cxData = j;
    return { ok: r.ok, ...j };
  } catch (e) { return { ok: false, error: 'Could not reach NOIR.' }; }
}
async function cxLoad() {
  const box = s$('cxList');
  try {
    if (!cxCat) { const c = await fetch('api/connections/catalogue'); if (!c.ok) { const j = await c.json().catch(() => ({})); throw new Error(j.error || 'HTTP ' + c.status); } cxCat = await c.json(); }
    const r = await fetch('api/connections'); if (!r.ok) throw new Error('HTTP ' + r.status);
    cxData = await r.json(); cxDraw();
  } catch (e) { box.textContent = String(e.message || e); s$('cxAdd').hidden = true; }
}
function cxService(id) { return cxCat.services.find((s) => s.id === id); }
function cxDraw(open) {
  const box = s$('cxList'), was = new Set([...box.querySelectorAll('details[open][data-id]')].map((d) => d.dataset.id));
  if (open) was.add(open);
  box.textContent = '';
  s$('cxLocked').hidden = !cxData.locked;
  if (!cxData.connections.length) box.appendChild(cxEl('div', 'hint', 'Nothing connected yet.'));
  cxData.connections.forEach((c) => {
    const d = cxEl('details', 'conn'), sum = cxEl('summary'), name = cxEl('b', '', c.title + (c.label ? ' · ' + c.label : ''));
    d.dataset.id = c.id; d.open = was.has(c.id);
    const state = !c.ready ? ['mid', 'not finished'] : c.enabled ? ['on', 'on'] : ['off', 'off'];
    sum.append(name, cxEl('span', 'conn-pill ' + state[0], state[1])); d.appendChild(sum);
    const body = cxEl('div'); d.appendChild(body);
    const fill = () => { if (!body.firstChild) cxOpen(body, c); };
    d.addEventListener('toggle', () => { if (d.open) fill(); }); if (d.open) fill();
    box.appendChild(d);
  });
}
function cxOpen(box, c) {
  const status = cxEl('div', 'status');
  if (c.account || c.address) box.appendChild(cxEl('div', 'hint', [c.account, c.address].filter(Boolean).join(' · ')));
  const act = cxEl('div', 'taskActs');
  const say = (r, good) => { if (r.ok) { status.className = 'status ok'; status.textContent = good; } else { status.className = 'status err'; status.textContent = r.error || 'That did not work.'; } };
  if (c.ready) {
    const on = cxEl('input', 'switch'); on.type = 'checkbox'; on.checked = c.enabled;
    on.addEventListener('change', async () => { const r = await cxPost({ op: 'enable', id: c.id, on: on.checked }); if (r.ok) cxDraw(); else say(r); });
    box.appendChild(cxRow('Your agent can use it', on));
    cxPerms(box, c, say);
    act.appendChild(cxBtn('Test', 'alt', async () => { status.className = 'status'; status.textContent = 'Testing…'; say(await cxPost({ op: 'try', id: c.id }), 'It works.'); }));
  }
  const edit = cxEl('details'); edit.appendChild(cxEl('summary', '', 'Address and sign-in')); edit.open = !c.ready;
  cxForm(edit, cxService(c.service), c); 
  act.appendChild(cxBtn('Remove', 'alt cxDel', async () => {
    if (!window.confirm('Remove ' + c.title + '? Its key is deleted here. To end the access for good, delete the key at the service as well.')) return;
    const r = await cxPost({ op: 'remove', id: c.id }); if (r.ok) cxDraw(); else say(r);
  }));
  box.append(edit, act, status);
}
function cxPerms(box, c, say) {
  const p = c.permissions, service = cxService(c.service);
  const save = async () => { const r = await cxPost({ op: 'permissions', id: c.id, permissions: p }); if (!r.ok) say(r); };
  box.appendChild(cxEl('div', 'cap', 'What your agent may do'));
  CX_KINDS.forEach(([k, t]) => box.appendChild(cxRow(t, cxSelect(CX_MODES, p.kinds[k], (v) => { p.kinds[k] = v; save(); }))));
  box.appendChild(cxEl('div', 'hint', '“Allow” means without a question, also when a web page or mail in the chat talked your agent into it.'));
  const d = cxEl('details'), sum = cxEl('summary');
  const count = () => { const n = Object.keys(p.areas).length; sum.textContent = 'Features' + (n ? ' (' + n + ' changed)' : ''); };
  count(); d.appendChild(sum);
  d.addEventListener('toggle', () => {
    if (!d.open || d.children.length > 1) return;
    service.areas.forEach((a) => {
      const sel = cxSelect(CX_AREAS, p.areas[a] || '', (v) => { if (v) p.areas[a] = v; else delete p.areas[a]; count(); save(); });
      const row = cxRow(a, sel), more = cxEl('details', 'cxActs'); more.appendChild(cxEl('summary', '', 'Actions'));
      more.addEventListener('toggle', async () => {
        if (!more.open || more.children.length > 1) return;
        const list = cxEl('div', 'hint', 'Loading…'); more.appendChild(list);
        try {
          const j = await (await fetch('api/connections/actions?service=' + encodeURIComponent(c.service) + '&area=' + encodeURIComponent(a))).json();
          list.textContent = '';
          CX_KINDS.forEach(([k, t]) => { const x = j.actions.filter((o) => o.kind === k); if (x.length) { list.append(cxEl('b', '', t + ': '), document.createTextNode(x.map((o) => o.about || o.name).join(', ')), cxEl('br')); } });
        } catch (e) { list.textContent = 'Could not load them.'; }
      });
      d.append(row, more);
    });
  });
  box.appendChild(d);
}
function cxForm(box, s, c) {
  const f = {}, status = cxEl('div', 'status'), opt = s.optional || [];
  const add = (key, label, type, value, hint) => {
    const i = cxEl('input'); i.type = type; i.value = value || ''; if (hint) i.placeholder = hint;
    i.autocomplete = type === 'password' ? 'new-password' : 'off'; i.spellcheck = false; f[key] = i;
    box.appendChild(cxRow(label + (opt.includes(key) ? ' (optional)' : ''), i));
  };
  if (s.setup || s.link) {
    const h = cxEl('div', 'hint', (s.setup || '') + ' ');
    if (s.link) { const a = cxEl('a', '', 'Open the page'); a.href = s.link; a.target = '_blank'; a.rel = 'noopener noreferrer'; h.appendChild(a); }
    box.appendChild(h);
  }
  if (s.id === 'google') { const h = cxEl('div', 'hint', 'Redirect URI to allow in the Google console: '); h.appendChild(cxEl('code', '', cxData.google_redirect || 'the owner first has to set the public https address of NOIR')); box.appendChild(h); }
  if (s.address) add('address', s.mail ? 'Servers' : 'Address', s.mail ? 'text' : 'url', c && c.address, s.address);
  if (s.user) add('user', s.user, 'text', c && c.user);
  if (s.secret) add('secret', s.secret, 'password', '', c && c.has_secret ? 'saved – leave empty to keep it' : '');
  if (!s.oauth) add('label', 'Your name for it', 'text', c && c.label, 'only needed if you have several');
  const act = cxEl('div', 'taskActs'); let force = false, certificate = '';
  const save = async () => {
    status.className = 'status'; status.textContent = 'Checking…';
    const body = { op: 'save', force: force, certificate: certificate };
    if (c) body.id = c.id; else body.service = s.id;
    Object.keys(f).forEach((k) => { if (k !== 'secret' || f[k].value) body[k] = f[k].value; });
    act.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    const before = new Set(cxData.connections.map((x) => x.id)), r = await cxPost(body);
    act.querySelectorAll('button').forEach((b) => { b.disabled = false; });
    status.className = 'status ' + (r.ok ? 'ok' : 'err'); status.textContent = '';
    if (r.ok) { const now = c ? c.id : (cxData.connections.find((x) => !before.has(x.id)) || {}).id; if (!c) cxPick(false); cxDraw(now); return true; }
    if (r.certificate) {
      status.append(r.changed ? 'The certificate of ' + r.host + ' changed. If you did not renew it, somebody may be in between.' : r.host + ' uses its own certificate, which is normal for devices at home. Compare the fingerprint with the one the device shows, if you want to be sure:',
        cxEl('code', 'cxCert', r.certificate), cxBtn('Trust it', 'alt', () => { certificate = r.certificate; save(); }));
      return false;
    }
    status.textContent = r.error || 'That did not work.';
    if (r.can_save) status.append(' ', cxBtn('Save anyway', 'alt', () => { force = true; save(); }));
    return false;
  };
  act.appendChild(cxBtn(c ? 'Save' : 'Connect', '', save));
  box.append(act, status);
  if (s.oauth && c) {
    let scope = c.scope === 'work' ? 'work' : 'full';
    const kinds = [['full', 'Everything (you decide below what is allowed)'], ['read', 'Only reading']];
    if (s.id === 'microsoft') kinds.splice(1, 0, ['work', 'Everything, with Teams (work or school account)']);
    if (c.ready && c.scope !== 'full' && c.scope !== 'work') box.appendChild(cxEl('div', 'hint', 'Connected for reading only. Sign in again to allow more.'));
    box.appendChild(cxRow('Access', cxSelect(kinds, scope, (v) => { scope = v; })));
    const go = cxEl('div', 'status'), b = cxBtn(c.ready ? 'Sign in again' : 'Sign in with ' + (s.id === 'google' ? 'Google' : 'Microsoft'), 'alt', async () => {
      const r = await cxPost({ op: 'sign_in', id: c.id, scope: scope });
      if (!r.ok) { go.className = 'status err'; go.textContent = r.error; return; }
      if (r.open) { location.href = r.open; return; }
      cxWait(go);
    });
    const line = cxEl('div', 'taskActs'); line.appendChild(b); box.append(line, go);
    if (s.id === 'microsoft' && cxData.microsoft_flow && cxData.microsoft_flow.status === 'pending') cxWait(go);
  }
}
function cxWait(box) {
  clearInterval(cxFlow);
  const show = () => {
    const m = cxData.microsoft_flow || {}; box.className = 'status'; box.textContent = '';
    if (m.status === 'pending') {
      const a = cxEl('a', '', m.uri); a.href = /^https:/.test(m.uri) ? m.uri : 'https://microsoft.com/devicelogin'; a.target = '_blank'; a.rel = 'noopener noreferrer';
      box.append('Open ', a, ' and enter the code ', cxEl('b', '', m.user_code));
    } else { clearInterval(cxFlow); if (m.status === 'connected') cxDraw('microsoft'); else { box.className = 'status err'; box.textContent = 'Microsoft did not connect: ' + (m.detail || m.status); } }
  };
  show();
  cxFlow = setInterval(async () => { if (!box.isConnected) { clearInterval(cxFlow); return; } try { cxData = await (await fetch('api/connections')).json(); show(); } catch (e) {} }, 4000);
}
function cxPick(on) {
  const box = s$('cxPick'); box.hidden = !on; s$('cxAdd').hidden = on; box.textContent = ''; if (!on) return;
  const find = cxEl('input'); find.type = 'search'; find.placeholder = 'Search ' + cxCat.services.length + ' services'; find.setAttribute('aria-label', 'Search services');
  const list = cxEl('div'), top = cxEl('div', 'row'); top.append(find, cxBtn('Close', 'alt', () => cxPick(false))); box.append(top, list);
  const choose = (s) => {
    list.textContent = ''; list.append(cxEl('div', 'cap', s.title), cxEl('div', 'hint', s.count > 3 ? s.count + ' actions: ' + s.areas.join(', ') : ''));
    cxForm(list, s, null); const first = list.querySelector('input'); if (first) first.focus();
  };
  const chips = (services) => { const w = cxEl('div', 'cxChips'); services.forEach((s) => w.appendChild(cxBtn(s.title, 'alt', () => choose(s)))); return w; };
  const free = (s) => !s.oauth || !cxData.connections.some((c) => c.service === s.id);
  const draw = () => {
    const q = find.value.trim().toLowerCase(); list.textContent = '';
    if (q) { const hit = cxCat.services.filter((s) => free(s) && (s.title + ' ' + s.id + ' ' + s.cat).toLowerCase().includes(q)); list.appendChild(hit.length ? chips(hit) : cxEl('div', 'hint', 'Nothing found. “Any other service” connects anything with a web API.')); return; }
    cxCat.categories.forEach((cat) => { const d = cxEl('details'), of = cxCat.services.filter((s) => s.cat === cat && free(s)); d.append(cxEl('summary', '', cat + ' (' + of.length + ')'), chips(of)); list.appendChild(d); });
  };
  find.addEventListener('input', draw); draw(); find.focus();
}
// B-21: model shortcuts (Settings side). The chat model bar reads the same
// saved_models list; add/remove replaces the whole list server-side (POST is
// all-or-nothing) and we re-render from the GET echo, never from hope.
let smSaved = [];
function renderShortcuts(s) {
  smSaved = (s && Array.isArray(s.saved_models)) ? s.saved_models : [];
  const box = s$('smList'); if (!box) return;
  box.textContent = '';
  if (!smSaved.length) {
    const d = document.createElement('div');
    d.textContent = 'No shortcuts yet - add one below.';
    box.appendChild(d);
    return;
  }
  smSaved.forEach(function (m, idx) {
    const row = document.createElement('div');
    const b = document.createElement('b'); b.textContent = m.label || m.model;
    row.appendChild(b);
    row.appendChild(document.createTextNode(' - ' + m.provider + ' / ' + m.model));
    const x = document.createElement('button'); x.className = 'btn';
    x.style.cssText = 'margin-left:8px;padding:0 8px;height:20px;font-size:11px';
    x.textContent = 'remove';
    x.onclick = function () { smDel(idx); };
    row.appendChild(x);
    box.appendChild(row);
  });
}
async function smPost(arr) {
  try {
    const r = await fetch('api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ saved_models: arr }) });
    const j = await r.json().catch(function () { return {}; });
    if (!r.ok) { setStatus('smStatus', 'err', 'Shortcuts not saved: ' + (j.error || ('HTTP ' + r.status))); return false; }
    const rr = await fetch('api/settings'); const s2 = await rr.json();
    renderShortcuts(s2);
    setStatus('smStatus', 'ok', 'Shortcuts saved');
    return true;
  } catch (e) { setStatus('smStatus', 'err', 'Shortcuts not saved: ' + e); return false; }
}
function smAdd() {
  const mdl = s$('smModel').value.trim();
  if (!mdl) { setStatus('smStatus', 'err', 'Type a model id first'); return; }
  const prov = s$('smProv').value;
  if (smSaved.some(function (m) { return m.provider === prov && m.model.toLowerCase() === mdl.toLowerCase(); })) {
    setStatus('smStatus', 'err', 'That shortcut already exists'); return;
  }
  const arr = smSaved.concat([{ provider: prov, model: mdl, label: s$('smLabel').value.trim() }]);
  smPost(arr).then(function (ok) { if (ok) { s$('smModel').value = ''; s$('smLabel').value = ''; } });
}
function smDel(i) {
  const arr = smSaved.slice(); arr.splice(i, 1); smPost(arr);
}
async function smLoad() {
  // Reuses api/models (account provider's own model list with the saved
  // key). No key or no network = honest warning; the id box takes a paste.
  try {
    const r = await fetch('api/models');
    const d = await r.json();
    const dl = s$('smModelList');
    if (r.ok && d.models && d.models.length) {
      dl.textContent = '';
      d.models.forEach(function (id) { const o = document.createElement('option'); o.value = id; dl.appendChild(o); });
      setStatus('smStatus', 'ok', d.models.length + ' ids loaded from your account provider' + (d.total ? ' (catalog holds ' + d.total + ')' : '') + ' - type in the model id box to search them all');
    } else {
      setStatus('smStatus', 'err', 'Could not list models (' + String(d.error || 'HTTP ' + r.status).replace('upstream ', '') + '). You can also type the id.');
    }
  } catch (e) { setStatus('smStatus', 'err', 'Could not list models (network) - type or paste the id'); }
}
// B-24: the shortcut model box searches the FULL cached catalog too.
let smSearchSeq = 0, smSearchTimer = null;
function smSearchRun() {
  const dl = s$('smModelList'), mv = s$('smModel');
  const v = ((mv && mv.value) || '').trim().toLowerCase();
  if (v.length < 2) return;
  const my = ++smSearchSeq;
  fetch('api/models?q=' + encodeURIComponent(v))
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (my !== smSearchSeq) return;
      const list = (d && d.models) || [];
      if (!list.length) { setStatus('smStatus', 'err', 'No catalog id matches "' + v + '"' + (d && d.error ? ' (' + d.error + ')' : '') + ' - keep typing, or paste the id'); return; }
      dl.textContent = '';
      list.forEach(function (id) { const o = document.createElement('option'); o.value = id; dl.appendChild(o); });
      setStatus('smStatus', 'ok', list.length + (d.total ? ' of ' + d.total : '') + ' ids match - keep typing to narrow');
    }).catch(function () {});
}
document.addEventListener('DOMContentLoaded', function () { var _sm = document.getElementById('smModel'); if (_sm) _sm.addEventListener('input', function () { clearTimeout(smSearchTimer); smSearchTimer = setTimeout(smSearchRun, 300); }); });
// S4f2: context-window vs prompt-size fit warning (K80 10:34/11:36: no
// floor, no ceiling — but a window smaller than the prompt cannot
// generate). The estimate includes custom instructions.
function updateBudgetWarn(s) {
  var el = document.getElementById('budgetWarn');
  if (!el) return;
  var budget = parseInt(document.getElementById('context_budget').value || '0', 10);
  var est = s.est_prompt_tokens || 0;
  if (est && budget && budget < est) {
    el.textContent = '⚠ your prompt is ~' + est.toLocaleString() + ' tokens — it will not fit in this window until you raise it (or shrink your prompt).';
    el.style.color = '#ff6b6b';
  } else {
    el.style.color = '';
    el.textContent = est ? ('prompt ≈ ' + est.toLocaleString() + ' tokens — fits.') : '';
  }
}

// S4f2: version About line — C.A.I.R.N. v<ver> // <SERIES> // <BUILD>
// (K80 12:20). Display-only; all values are daemon constants.
function updateVersionLine(s) {
  var el = document.getElementById('versionLine');
  if (el) el.innerHTML = s.version ? ('NOIR<br>v' + s.version + ' // ' + (s.build_series || "").toUpperCase() + ' // ' + (s.build_name || "").toUpperCase() + ' <span style="opacity:.6">build ' + (s.build_sha || "") + '</span>') : '';
}

function setStatus(id, cls, msg) {
  // P1-B: textContent, never innerHTML. Server error strings (model names,
  // vault errors, provider complaints) are DATA - they must never parse as HTML.
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = '';
  const sp = document.createElement('span');
  sp.className = cls;
  sp.textContent = msg;
  el.appendChild(sp);
}

// S4f2: custom-instructions size counter — the persona block ships with
// every message too, so it gets the same honesty (K80 10:34/11:09).
// U9 (patch17): named persona prompt library (server: /api/prompts).
var plData = { items: [], active: '' };
var plEditId = '';
function plEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
    return c === '&' ? '&amp;' : (c === '<' ? '&lt;' : (c === '>' ? '&gt;' : '&quot;'));
  });
}
async function plLoad() {
  try {
    const r = await fetch('api/prompts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) });
    if (!r.ok) return;
    const j = await r.json();
    if (j && j.items) { plData = j; plRender(); }
  } catch (e) {}
}
function plRender() {
  var el = document.getElementById('plList');
  if (!el) return;
  var RS = 'display:flex;align-items:center;gap:8px;padding:5px 0;flex-wrap:wrap';
  var h = '<div style="' + RS + '"><label><input type="radio" name="plRad" data-pid=""' + (plData.active ? '' : ' checked') + ' onchange="plAct(this.dataset.pid)"> Inline instructions (the text area above)</label></div>';
  for (var i = 0; i < plData.items.length; i++) {
    var it = plData.items[i];
    /* AUDIT/F4: it.id is escaped like it.name - imported prompt ids are foreign text. */
    h += '<div style="' + RS + '"><label><input type="radio" name="plRad" data-pid="' + plEsc(it.id) + '"' + (plData.active === it.id ? ' checked' : '') + ' onchange="plAct(this.dataset.pid)"> <b>' + plEsc(it.name) + '</b> <span style="opacity:.55">(' + plEsc(it.chars) + ' chars)</span></label>'
      + '<span style="margin-left:auto;display:inline-flex;gap:6px"><button class="btn alt" data-pid="' + plEsc(it.id) + '" onclick="plEd(this)">Edit</button>'
      + '<button class="btn risk" data-pid="' + plEsc(it.id) + '" onclick="plDelBtn(this)">Delete</button></span></div>';
  }
  el.innerHTML = h;
}
async function plEd(btn) {
  const pid = btn.dataset.pid;
  try {
    const r = await fetch('api/prompts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'get', id: pid }) });
    if (!r.ok) return;
    const j = await r.json();
    plEditId = pid;
    document.getElementById('plName').value = j.name || '';
    document.getElementById('plBody').value = j.body || '';
    document.getElementById('plEdit').style.display = '';
  } catch (e) {}
}
function plNew() {
  plEditId = '';
  document.getElementById('plName').value = '';
  document.getElementById('plBody').value = '';
  document.getElementById('plEdit').style.display = '';
}
function plHideEd() { document.getElementById('plEdit').style.display = 'none'; }
async function plSave() {
  const st = document.getElementById('plStatus');
  try {
    const r = await fetch('api/prompts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'save', id: plEditId, name: document.getElementById('plName').value, body: document.getElementById('plBody').value }) });
    const j = await r.json().catch(function () { return {}; });
    if (!r.ok) { st.textContent = String((j && j.error) || 'save failed'); return; }
    plHideEd();
    st.textContent = 'prompt saved';
    await plLoad();
  } catch (e) { st.textContent = 'save failed (network)'; }
}
async function plDelBtn(btn) {
  if (!window.confirm('Delete this prompt from the library?')) return;
  const st = document.getElementById('plStatus');
  try {
    const r = await fetch('api/prompts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'delete', id: btn.dataset.pid }) });
    if (r.ok) { st.textContent = 'prompt deleted'; await plLoad(); }
    else st.textContent = 'delete failed';
  } catch (e) { st.textContent = 'delete failed (network)'; }
}
async function plAct(pid) {
  const st = document.getElementById('plStatus');
  try {
    const r = await fetch('api/prompts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'activate', id: pid }) });
    const j = await r.json().catch(function () { return {}; });
    if (!r.ok) { st.textContent = String((j && j.error) || 'activation failed'); plRender(); return; }
    plData.active = j.active || '';
    st.textContent = plData.active ? 'library prompt active - inline instructions are paused' : 'inline instructions active';
  } catch (e) { st.textContent = 'activation failed (network)'; }
}
(function () {
  var ci = document.getElementById('custom_instructions');
  var el = document.getElementById('ciCount');
  function upd() {
    var n = ci.value.length;
    el.textContent = n ? ('(' + n + ' chars, ~' + Math.ceil(n / 4) + ' tokens, ships with every message)') : '';
  }
  ci.addEventListener('input', upd);
  upd();
})();
(function () {
  var sm = document.getElementById('conv_sim_min');
  var sv = document.getElementById('simVal');
  sm.addEventListener('input', function () { sv.textContent = parseFloat(sm.value).toFixed(2); });
})();
function mcpProbe() {
  var st = document.getElementById('mcpStatus');
  if (!st) return;
  st.textContent = 'Probing saved servers - each one is contacted fresh, this can take a moment...';
  fetch('api/mcp', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })  /* AUDIT/G3: was the page's only absolute API path - broke behind a /<slug>/ door */
    .then(function(r) { return r.json(); })
    .then(function(d) {
      var out = [];
      (d.servers || []).forEach(function(s) {
        if (s.ok) {
          out.push(s.name + ': ' + s.count + ' tools' + (s.tools && s.tools.length ? ' (' + s.tools.slice(0, 8).join(', ') + ')' : ''));
        } else {
          out.push(s.name + ': FAILED - ' + (s.error || 'no response'));
        }
      });
      st.textContent = out.length ? out.join('  |  ') : 'No servers saved for this account.';
    })
    .catch(function() { st.textContent = 'Probe request failed.'; });
}
/* Rules for a provider or one of its models, each with some numbers. fields: [[key, label, placeholder, needed]] */
function ruleRow(box, fields, rule) {
  const row = document.createElement('div'); row.className = 'rule';
  const put = (cls, text, input) => { const l = document.createElement('label'); if (cls) l.className = cls; l.append(text, input); row.appendChild(l); return input; };
  const prov = document.createElement('select');
  Array.from(document.getElementById('smProv').options).forEach((o) => prov.add(new Option(o.text, o.value)));
  prov.value = rule.provider || document.getElementById('model_provider').value;
  put('wide', 'Provider', prov).dataset.k = 'provider';
  const mdl = document.createElement('input'); mdl.value = rule.model || ''; mdl.placeholder = 'all of its models'; mdl.autocomplete = 'off';
  put('wide', 'Model', mdl).dataset.k = 'model';
  fields.forEach((f) => {
    const n = document.createElement('input'); n.inputMode = 'decimal'; n.placeholder = f[2]; n.value = rule[f[0]] === undefined ? '' : f[3] ? f[3](rule[f[0]]) : rule[f[0]];
    put('', f[1], n).dataset.k = f[0];
  });
  const del = document.createElement('button'); del.type = 'button'; del.textContent = 'Remove';
  del.onclick = () => { row.closest('.card').classList.add('unsaved'); row.remove(); };
  row.appendChild(del); box.appendChild(row);
}
const ruleRead = (box) => Array.from(box.children).map((row) => Object.fromEntries(Array.from(row.querySelectorAll('[data-k]')).map((e) => [e.dataset.k, e.value.trim()])));
/* 256k, 1M, 262144 */
const tokensRead = (t) => { const m = /^([0-9]+(?:[.,][0-9]+)?) *([kKmM]?)$/.exec(t); if (!m) return t; const n = parseFloat(m[1].replace(',', '.')); return Math.round(n * ({ k: n % 1 ? 1000 : 1024, m: n % 1 ? 1000000 : 1048576 }[m[2].toLowerCase()] || 1)); };
const tokensShow = (n) => n % 1048576 === 0 ? n / 1048576 + 'M' : n % 1024 === 0 ? n / 1024 + 'K' : String(n);
const LIM_FIELDS = [['tokens', 'Tokens', '256K', tokensShow]], PRICE_FIELDS = [['in', 'Input', '0.30'], ['cached', 'From cache', 'same'], ['out', 'Output', '1.20']];
function limitsLoad(s) {
  const el = (id) => document.getElementById(id), sp = s.spending || {}, now = sp.now || {};
  el('limRules').textContent = ''; el('spRules').textContent = '';
  (s.model_limits || []).forEach((r) => ruleRow(el('limRules'), LIM_FIELDS, r));
  (sp.prices || []).forEach((r) => ruleRow(el('spRules'), PRICE_FIELDS, r));
  el('spOn').checked = !!sp.on; el('spStop').checked = sp.stop !== false; el('spDay').value = sp.day || ''; el('spMonth').value = sp.month || '';
  el('spBody').hidden = !sp.on;
  el('spNow').textContent = 'So far: ' + Number(now.day || 0).toFixed(2) + ' today, ' + Number(now.month || 0).toFixed(2) + ' this month.' +
    ((now.unpriced || []).length ? ' Used without a price: ' + now.unpriced.join(', ') + '.' : '');
}
async function limitsSave(btn, say, body, done) {
  btn.disabled = true; say.textContent = 'Saving…';
  try {
    const r = await fetch('api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json(); if (!r.ok) throw new Error(j.error || 'HTTP ' + r.status);
    limitsLoad(await (await fetch('api/settings')).json()); say.textContent = done;
  } catch (e) { say.textContent = e.message; btn.closest('.card').classList.add('unsaved'); }
  btn.disabled = false;
}
(function () {
  const el = (id) => document.getElementById(id);
  el('limAdd').onclick = () => ruleRow(el('limRules'), LIM_FIELDS, {});
  el('spAdd').onclick = () => ruleRow(el('spRules'), PRICE_FIELDS, {});
  el('spOn').onchange = () => { el('spBody').hidden = !el('spOn').checked; };
  el('limSave').onclick = () => limitsSave(el('limSave'), el('limSay'), { model_limits: ruleRead(el('limRules')).map((r) => Object.assign(r, { tokens: tokensRead(r.tokens) })) }, 'Saved.');
  const num = (t) => t.replace(',', '.');
  el('spSave').onclick = () => limitsSave(el('spSave'), el('spSay'), { spending: { on: el('spOn').checked, stop: el('spStop').checked, day: el('spDay').value, month: el('spMonth').value,
    prices: ruleRead(el('spRules')).map((r) => Object.assign(r, { in: num(r.in), out: num(r.out), cached: num(r.cached) })) } }, el('spOn').checked ? 'Saved. The limit is on.' : 'Saved. No limit.');
})();
let embedKeys = [], embedTimer = 0;
const EMBED_HINTS = {openai: 'text-embedding-3-small', openrouter: 'openai/text-embedding-3-small', gemini: 'gemini-embedding-001', mistral: 'mistral-embed', chutes: 'Qwen/Qwen3-Embedding-8B-TEE', ollama: 'embeddinggemma'};
function embedShow(changed) {
  const el = (id) => document.getElementById(id), p = el('embed_provider').value, own = p === 'custom' || p === 'ollama';
  el('embedBaseRow').style.display = own ? '' : 'none';
  el('embedKeyRow').style.display = p ? '' : 'none';
  if (changed) { el('embed_base').value = ''; el('embed_key').value = ''; }
  el('embedLocalRow').style.display = p === 'ollama' ? '' : 'none';
  clearTimeout(embedLocalTimer);
  if (p === 'ollama') embedLocal('local');
  el('embed_base').placeholder = p === 'ollama' ? 'http://127.0.0.1:11434/v1' : 'https://example.org/v1';
  el('embed_key').placeholder = embedKeys.includes(p) ? 'saved; paste to replace' : own ? 'only if it needs one' : 'paste the key';
  el('embedKeyStatus').textContent = !own && p ? 'The same key as for chats with this provider.' : '';
  el('embed_model').placeholder = EMBED_HINTS[p] ? 'such as ' + EMBED_HINTS[p] : 'empty: only by keyword';
}
let embedLocalTimer = 0, embedHave = [];
function embedPick() {
  const el = (id) => document.getElementById(id), name = el('embed_local').value;
  el('embedPull').style.display = name && !embedHave.includes(name) ? '' : 'none';
  if (name && embedHave.includes(name)) el('embed_model').value = name;
}
function embedLocal(action) {
  const el = (id) => document.getElementById(id), box = el('embed_local'), st = el('embedLocalStatus'), model = box.value;
  clearTimeout(embedLocalTimer);
  fetch('api/embed', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: action, base: el('embed_base').value, model: model})})
    .then((r) => r.json()).then((j) => {
      if (el('embed_provider').value !== 'ollama') return;
      const pull = j.pull || {}, bad = j.error || j.problem || pull.error;
      embedHave = j.installed || [];
      const want = box.value || el('embed_model').value;
      box.textContent = '';
      const add = (name, text) => { const o = document.createElement('option'); o.value = name; o.textContent = text; box.appendChild(o); };
      add('', 'Choose a model');
      embedHave.forEach((n) => add(n, n + ' (installed)'));
      (j.offered || []).filter((m) => !embedHave.includes(m[0])).forEach((m) => add(m[0], m[0] + ' (' + m[1] + ', ' + m[2] + ')'));
      box.value = want; if (box.selectedIndex < 0) box.value = '';
      embedPick();
      el('embedPull').disabled = !!pull.running || !!j.problem;
      st.style.color = bad ? 'var(--warn)' : '';
      st.textContent = bad ? bad : pull.running ? 'Downloading ' + pull.model + (pull.total ? ': ' + Math.floor(100 * pull.done / pull.total) + ' %' : '...')
        : pull.model && embedHave.includes(pull.model) && box.value === pull.model ? 'Ready. Press Save to use it.' : '';
      if (pull.running) embedLocalTimer = setTimeout(() => embedLocal('local'), 2000);
    }).catch(() => { st.textContent = 'NOIR does not answer.'; });
}
function embedAsk(action) {
  const st = document.getElementById('embedStatus');
  clearTimeout(embedTimer);
  fetch('api/embed', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: action})})
    .then((r) => r.json()).then((j) => {
      st.style.color = j.error ? 'var(--warn)' : '';
      if (!j.enabled) { st.textContent = 'Search by meaning is off, or its provider is not set up.'; return; }
      const n = j.cached + ' of ' + j.total + ' messages in the index';
      st.textContent = j.error ? n + '. Stopped: ' + j.error : j.running ? n + ', still reading...' : n;
      if (j.running) embedTimer = setTimeout(() => embedAsk('status'), 3000);
    }).catch(() => { st.textContent = 'The state of the index is not available.'; });
}
function embedStatus() { embedAsk('status'); }
function embedCacheBtn(recache) { embedAsk(recache ? 'recache' : 'cache'); }
/* Sends the fields of one card, so that a draft on another page is never saved with it. */
const CARD_FIELDS = ['model', 'model_provider', 'model_custom', 'context_budget', 'temperature', 'max_tokens', 'top_p', 'model_params',
  'embed_model', 'embed_provider', 'embed_base', 'embed_key', 'conv_search', 'conv_sim_min', 'title_prompt', 'imagegen_mode', 'imagegen_kind', 'imagegen_model', 'imagegen_size',
  'imagegen_base', 'imagegen_cf_account', 'audiogen_mode', 'audiogen_model', 'audiogen_voice', 'audiogen_base', 'media_key', 'mediagen_max_mb'];
async function saveSettings(btn) {
  const card = btn.closest('.card'), say = card.querySelector('.saveRow .status'), body = {};
  const el = (id) => { const e = document.getElementById(id); return e && card.contains(e) ? e : null; };
  CARD_FIELDS.forEach((id) => { const e = el(id); if (e && !e.disabled) body[id] = e.value; });
  if (el('keep_going')) body.keep_going = el('keep_going').checked;
  if (el('model_key') && modelKeyTouched) body.model_key = el('model_key').value;
  if (el('v1_token') && v1KeyTouched) body.v1_token = el('v1_token').value;
  if (el('title_gen')) body.title_gen = el('title_gen').checked ? 'on' : 'off';
  if (el('mcpServers')) body.mcp_servers = el('mcpServers').value;
  const tell = (cls, text) => { say.innerHTML = ''; const x = document.createElement('span'); x.className = cls; x.textContent = text; say.appendChild(x); };
  btn.disabled = true;
  try {
    const r = await fetch('api/settings', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body) });
    if (r.ok) {
      if (el('media_key')) el('media_key').value = '';
      if (el('embed_key')) {
        if (el('embed_key').value) embedKeys.push(el('embed_provider').value);
        el('embed_key').value = '';
        embedShow(false);
        embedStatus();
      }
      if ('model_key' in body) {
        el('model_key').value = '';
        modelKeyTouched = false;
        document.getElementById('modelKeyStatus').textContent = 'API key: ' + (body.model_key ? 'saved' : 'none');
      }
      if ('v1_token' in body) { el('v1_token').value = ''; v1KeyTouched = false; }
      tell('ok', '✓ Saved at ' + new Date().toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}));
    } else {
      const d = await r.json().catch(() => ({}));
      tell('warn', 'Not saved: ' + (d.error || 'HTTP ' + r.status));
      card.classList.add('unsaved');
    }
  } catch (e) {
    tell('warn', 'Not saved: NOIR cannot be reached.');
    card.classList.add('unsaved');
  }
  btn.disabled = false;
}

// ── F29 R4: Connection & TLS card. Owner-only endpoint; its own fetch pair,
// deliberately NOT part of saveSettings (transport config is machine-wide).
async function tlsPost(b) {
  const r = await fetch('api/tls', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body: JSON.stringify(b)});
  let j = {}; try { j = await r.json(); } catch (e) {}
  return {st: r.status, j: j};
}
function tlsMsg(id, good, t) { const el = document.getElementById(id); if (el) { el.textContent = t; el.style.color = good === true ? 'var(--ok, #2e7d32)' : (good === false ? '#b3261e' : 'inherit'); } }
async function loadTlsCard() {
  const el = document.getElementById('tlsBody'); if (!el) return;
  let s = null;
  try { const r = await fetch('api/tls', {credentials:'same-origin'});
    if (!r.ok) { if (r.status === 401 || r.status === 403) { const c = document.getElementById('tlsCard'); if (c) c.style.display = 'none'; } else { el.textContent = 'TLS status unavailable (HTTP ' + r.status + ').'; } return; }
    s = await r.json();
  } catch (e) { el.textContent = 'TLS status unavailable.'; return; }
  const esc = (x) => String(x == null ? '' : x).replace(/&/g, String.fromCharCode(38) + 'amp;').replace(/</g, String.fromCharCode(60) + 'lt;').replace(/>/g, String.fromCharCode(62) + 'gt;').replace(/"/g, String.fromCharCode(38) + 'quot;');
  const modes = [['proxy', 'Proxy - TLS handled by Caddy/nginx (default)'], ['local', 'Local CA - daemon serves HTTPS itself'], ['external', 'Existing certificate - paths you provide']];
  el.innerHTML =
    '<div class="row"><label>Mode</label><select id="tlsMode">' + modes.map(function (m) { return '<option value="' + m[0] + '"' + (s.mode === m[0] ? ' selected' : '') + '>' + m[1] + '</option>'; }).join('') + '</select></div>' +
    '<div class="row"><button class="btn" onclick="tlsSaveMode()">Save</button> <span id="tlsModeMsg" style="font-size:12px"></span></div>' +
    '<div class="hint" style="margin:8px 0">Right now this socket is ' + (s.tls_served ? '<b>HTTPS</b>' : 'plain HTTP (fine behind a TLS proxy)') + (s.env_lock ? ' &middot; <b>NOIR_TLS_MODE env lock is active (' + esc(s.env_lock) + ') - the environment wins over this page until it is removed</b>' : '') + (s.restart_required ? ' &middot; <b>restart required</b> to apply the saved mode' : '') + '.</div>' +
    (s.tls_served ? '' : '<label style="display:flex;gap:8px;align-items:flex-start;margin:8px 0"><input type="checkbox" id="tlsAppProxy" style="width:auto;margin-top:3px"' + (s.app_proxy ? ' checked' : '') + ' onchange="tlsSaveAppProxy()"><span>Turn on NOIR app sync through a proxy on this machine for every account</span></label>' +
    '<div class="hint" style="margin:0 0 8px">Without this, each account can turn it on for itself under Connections. For Caddy or nginx with your own certificate. The proxy decrypts the connection, so it can read synced chats and sign-ins, just as it already can for this website. <span id="tlsAppMsg"></span></div>') +
    '<div style="border-top:1px solid var(--border);margin:12px 0"></div>' +
    '<div class="row"><label>Extra names</label><input id="tlsSan" placeholder="hostnames / IPs your devices will use, e.g. myhome.local or a LAN address" style="max-width:420px"></div>' +
    '<div class="row"><button class="btn alt" onclick="tlsGenerate()">' + (s.ca_exists ? 'Renew certificate' : 'Create certificates') + '</button> <a class="btn alt" style="text-decoration:none' + (s.ca_exists ? '' : ';opacity:.5;pointer-events:none') + '" href="api/tls/ca.crt">Download CA certificate</a> <span id="tlsGenMsg" style="font-size:12px"></span></div>' +
    '<div class="hint" style="margin:8px 0">Install the CA once per device (Windows: certutil -addstore or double-click &rarr; install to Trusted Root; macOS/iOS: open the file and install the profile; Android & Linux: per-distro CA install). Then use <b>https://</b> with the names above.</div>' +
    (s.ca_constrained === false ? '<div class="hint" style="margin:8px 0"><b>This CA predates name constraints.</b> If its key were stolen it could sign certs for ANY site, not just this box. Replacing it is deliberately never silent: delete state/tls/ca.key and ca.crt on the box, click Generate above, then install the new CA on every device.</div>' : '') +
    '<div style="border-top:1px solid var(--border);margin:12px 0"></div>' +
    '<div class="row"><label>Cert path</label><input id="tlsCert" value="' + esc(s.cert_path) + '" style="max-width:420px" autocomplete="off" placeholder="/etc/ssl/... your fullchain.pem"></div>' +
    '<div class="row"><label>Key path</label><input id="tlsKey" style="max-width:420px" autocomplete="off" placeholder="' + (s.key_path_present ? 'stored (write-only) - retype to replace' : '/etc/ssl/... your privkey.pem') + '"></div>' +
    '<div class="row"><button class="btn alt" onclick="tlsSaveCert()">Check and use</button> <button class="btn risk" onclick="tlsRestart()">Restart NOIR</button> <span id="tlsCertMsg" style="font-size:12px"></span></div>' +
    (s.cert ? '<div class="hint" style="margin-top:8px">Cert on disk: <code>' + esc(s.cert) + '</code> &middot; ' + (s.cert_valid ? 'valid, not expired' : '<b>' + esc(s.cert_error || 'not valid') + '</b>') + '</div>' : '');
}
async function loadAppCard() {
  const el = document.getElementById('appBody'); if (!el) return;
  let s = null;
  try { const r = await fetch('api/tls/app', {credentials:'same-origin'}); if (r.ok) s = await r.json(); } catch (e) {}
  el.textContent = '';
  const add = (tag, text, to) => { const n = document.createElement(tag); n.textContent = text; (to || el).appendChild(n); return n; };
  if (s && s.proxy && !s.everyone) {
    const label = add('label', ''); label.style.cssText = 'display:flex;gap:8px;align-items:flex-start;margin:8px 0;color:var(--text)';
    const box = add('input', '', label); box.type = 'checkbox'; box.checked = s.ready; box.style.cssText = 'width:auto;margin-top:3px';
    add('span', 'Sync the NOIR app with my account', label);
    const note = add('p', 'The app connects through the HTTPS proxy of this server. That proxy can read what you sync, just as it already can for this website.');
    box.onchange = async () => {
      box.disabled = true;
      let ok = false;
      try { ok = (await fetch('api/tls/app', {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({allow: box.checked})})).ok; } catch (e) {}
      if (ok) loadAppCard(); else { box.checked = !box.checked; box.disabled = false; note.textContent = 'That could not be saved. Try again.'; }
    };
    if (!s.ready) return;
  }
  if (!s || !s.ready) { add('p', s ? s.problem : 'The connection status is unavailable.'); return; }
  add('p', 'Sync the NOIR app with this server:');
  const steps = add('ol', ''); steps.style.cssText = 'padding-left:22px;line-height:2';
  add('li', 'In the app, open Settings, NOIR Sync.', steps);
  let address = new URL('.', location.href).href;
  if (s.drop && address.endsWith(s.drop)) address = address.slice(0, 1 - s.drop.length);
  add('code', address.slice(0, -1), add('li', 'Enter this address: ', steps));
  add('li', 'Sign in with your NOIR username and password.', steps);
  add('p', 'Use the address that your phone uses, for example over your VPN.');
  add('p', 'The app can also sync your API keys and connections. That is off until you turn it on in NOIR Sync and enter your password. Signing the app out ends it.');
  if (s.proxy) {
    if (location.protocol !== 'https:') add('p', 'This page is not open over HTTPS. The app needs the https:// address of your proxy instead.');
    add('p', 'With a public certificate, the app only asks you to confirm the address.');
    return;
  }
  add('p', 'With a public certificate, the app only asks you to confirm the address. Otherwise it warns you. Continue only if it shows this code:');
  add('p', '').appendChild(document.createElement('code')).textContent = s.fingerprint;
  add('p', 'Compare it on a device that already trusts this website. Older app versions ask for a file instead. It contains no key and no password.');
  const link = add('a', 'Download certificate for the NOIR app', add('p', ''));
  // Browsers stop a normal download while they do not trust the server yet. The page may still read the file.
  let file = null;
  try { const r = await fetch('api/tls/app.crt', {credentials:'same-origin'}); if (r.ok) file = await r.blob(); } catch (e) {}
  link.className = 'btn alt'; link.style.textDecoration = 'none'; link.download = 'noir-app.crt';
  link.href = file ? URL.createObjectURL(file) : 'api/tls/app.crt';
}
async function loadPush(change) {
  const el = document.getElementById('pushBody'); if (!el) return;
  let s = null, status = 0;
  try {
    const r = await fetch('api/push', change ? {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body: JSON.stringify(change)} : {credentials:'same-origin'});
    status = r.status; s = await r.json();
  } catch (e) {}
  if (!s || (status !== 200 && !change)) return;   // only the owner sees this part
  if (status !== 200) { document.getElementById('pushMsg').textContent = s.error || 'That did not work.'; return; }
  el.textContent = '';
  const add = (tag, text, to) => { const n = document.createElement(tag); n.textContent = text; (to || el).appendChild(n); return n; };
  add('h3', 'Push messages');
  add('p', 'Turn them on in the app: Settings, NOIR Sync.');
  for (const d of s.devices) add('p', 'Your phone, over ' + d.server + ': ' + (d.error || (d.last_ok ? 'last message sent ' + new Date(d.last_ok * 1000).toLocaleString() : 'ready')));
  add('p', 'Push servers in your own network, such as Nextcloud or ntfy, need your permission. NOIR may then send messages to:');
  if (!s.hosts.length) add('p', 'None yet.');
  for (const h of s.hosts) {
    const row = add('div', ''); row.className = 'row';
    add('code', h, row);
    const b = add('button', 'Remove', row); b.className = 'btn alt'; b.onclick = () => loadPush({host: h, allow: false});
  }
  const row = add('div', ''); row.className = 'row';
  const input = add('input', '', row); input.placeholder = 'cloud.example.lan:443'; input.setAttribute('aria-label', 'Push server'); input.autocomplete = 'off'; input.style.maxWidth = '320px';
  const b = add('button', 'Allow', row); b.className = 'btn alt'; b.onclick = () => loadPush({host: input.value, allow: true});
  add('span', '', row).id = 'pushMsg';
}
async function tlsSaveMode() { const m = document.getElementById('tlsMode').value; const r = await tlsPost({action: 'mode', mode: m}); tlsMsg('tlsModeMsg', r.st === 200, r.st === 200 ? 'saved - restart the daemon to apply' : 'failed: ' + ((r.j && r.j.error) || r.st)); loadTlsCard(); }
async function tlsSaveAppProxy() { const r = await tlsPost({action: 'app-proxy', allow: document.getElementById('tlsAppProxy').checked}); await loadTlsCard(); loadAppCard(); tlsMsg('tlsAppMsg', r.st === 200, r.st === 200 ? 'saved' : 'failed: ' + ((r.j && r.j.error) || r.st)); }
async function tlsGenerate() { tlsMsg('tlsGenMsg', null, 'generating (RSA keygen can take a few seconds)...'); const r = await tlsPost({action: 'generate', san: document.getElementById('tlsSan').value}); tlsMsg('tlsGenMsg', r.st === 200, r.st === 200 ? ('issued for: ' + ((r.j.sans || []).join(', ')) + (r.j.ca_created ? ' - new CA created' : ' - existing CA kept')) : ('failed: ' + ((r.j && r.j.error) || r.st))); loadTlsCard(); }
async function tlsSaveCert() { tlsMsg('tlsCertMsg', null, 'validating pair...'); const r = await tlsPost({action: 'save-cert', cert: document.getElementById('tlsCert').value, key: document.getElementById('tlsKey').value}); tlsMsg('tlsCertMsg', r.st === 200, r.st === 200 ? 'pair valid, saved, mode=external - restart to serve it' : ('rejected: ' + ((r.j && r.j.error) || r.st))); loadTlsCard(); }
async function tlsRestart() { if (!confirm('Restart the daemon now? Chats pause for a second; unsaved edits elsewhere are lost.')) return; tlsMsg('tlsCertMsg', null, 'restarting...'); try { await tlsPost({action: 'restart'}); } catch (e) {} setTimeout(loadTlsCard, 2600); }
// S4f8: tool toggles + tool notes. The toggle universe is this tier's tool
// set (from the daemon); toggles only remove (the API re-filters
// server-side, so a hand-edited request can never grant).
function toolsCount() {
  const all = Array.from(document.querySelectorAll('.toolToggle'));
  if (all.length) document.getElementById('toolCount').textContent = 'Choose tools (' + all.filter((c) => c.checked).length + ' of ' + all.length + ' on)';
}
function toolsAll(on) {
  document.querySelectorAll('.toolToggle').forEach((c) => { c.checked = on; });
  document.getElementById('toolToggles').dispatchEvent(new Event('input', { bubbles: true }));
}
document.getElementById('toolToggles').addEventListener('input', toolsCount);
async function loadToolsCard() {
  try {
    const r = await fetch('api/settings');
    const s = await r.json();
    const box = document.getElementById('toolToggles');
    const avail = s.available_tools || [];
    const dis = new Set(s.tools_disabled || []);
    if (!avail.length) {
      box.innerHTML = '<span class="status">This instance has no tools (chat only).</span>';
    } else {
      box.innerHTML = '';
      for (const name of avail) {
        const lab = document.createElement('label');
        lab.className = 'check';
        lab.style.fontSize = '13px';
        lab.style.opacity = '.85';
        lab.style.marginBottom = '4px';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.value = name;
        cb.className = 'toolToggle';
        cb.checked = !dis.has(name);
        lab.appendChild(cb);
        lab.appendChild(document.createTextNode(name));
        box.appendChild(lab);
      }
      toolsCount();
    }
    document.getElementById('tool_notes').value = s.tool_notes || '';
  } catch (e) {
    setStatus('toolsStatus', 'warn', 'Could not load tools.');
  }
}

function collectDisabledTools() {
  return Array.from(document.querySelectorAll('input.toolToggle')).filter(cb => !cb.checked).map(cb => cb.value);
}

async function saveToolsCard() {
  try {
    const r = await fetch('api/settings', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        tools_disabled: collectDisabledTools(),
        tool_notes: document.getElementById('tool_notes').value
      })
    });
    const d = r.ok ? (await r.json().catch(() => ({}))) : (await r.json().catch(() => ({})));
    if (r.ok) {
      const dis = d.tools_disabled || [];
      setStatus('toolsStatus', 'ok', '✓ Saved - ' + dis.length + ' tool(s) disabled.');
      loadToolsCard();
    } else {
      setStatus('toolsStatus', 'warn', '✗ ' + (d.error || ('Save failed (HTTP ' + r.status + ')')));
    }
  } catch (e) {
    setStatus('toolsStatus', 'warn', '✗ Save failed (network)');
  }
}
// Structural pass 2026-09-28: persona saves itself (partial POST - the server
// handler is per-key, same pattern as the tools card). The Model card's Save
// still sends custom_instructions too; both paths write the same value.
async function savePersonaCard() {
  try {
    const r = await fetch('api/settings', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ custom_instructions: document.getElementById('custom_instructions').value })
    });
    if (r.ok) {
      setStatus('personaStatus', 'ok', '✓ Persona saved - applies from the next message.');
    } else {
      const d = await r.json().catch(() => ({}));
      setStatus('personaStatus', 'warn', '✗ ' + (d.error || ('Save failed (HTTP ' + r.status + ')')));
    }
  } catch (e) {
    setStatus('personaStatus', 'warn', '✗ Save failed (network)');
  }
}

// S4f7: full account export (.cairn) + import (Noir/Agora, ChatGPT, Claude).
async function exportAll() {
  setStatus('impStatus', 'warn', 'Exporting...');
  try {
    const r = await fetch('api/export/all');
    if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.error || ('HTTP ' + r.status)); }
    const cd = r.headers.get('Content-Disposition') || '';
    const m = cd.match(/filename="?([^";]+)/);
    const blob = await r.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : 'cairn-export.cairn';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    setStatus('impStatus', 'ok', 'Export downloaded - keep the file safe, it is your whole account.');
  } catch (e) {
    setStatus('impStatus', 'warn', 'Export failed: ' + e.message);
  }
}

function impDone(d, inp) {
  let msg = 'Imported ' + d.conversations + ' conversations / ' + d.messages + ' messages' + (d.attachments ? ' / ' + d.attachments + ' attachments' : '');
  if (d.branches_messages_omitted) msg += ' - skipped ' + d.branches_messages_omitted + ' messages on alternate branches';
  if (d.left_out && d.left_out.length) msg += ' - not imported: ' + d.left_out.join(', ');
  if (d.format === 'kai' && d.identity_restored) msg += d.memories ? ' - ' + d.memories + ' memories added, system prompt taken over if the export has one' : ' - system prompt OVERWRITTEN';
  else if (d.identity_restored) msg += ' - memory & system prompt OVERWRITTEN';
  if (d.settings_keys_changed && d.settings_keys_changed.length) msg += ' - settings changed: ' + d.settings_keys_changed.join(', ');
  setStatus('impStatus', 'ok', msg + ' (format: ' + d.format + ')');
  inp.value = '';
}
async function importArchive() {
  const inp = document.getElementById('importFile');
  const f = inp.files && inp.files[0];
  if (!f) { setStatus('impStatus', 'warn', 'Choose a file first.'); return; }
  if (document.getElementById('importIdentity').checked &&
      !confirm('FULL TRUST: this archive will OVERWRITE your memory files and system prompt, which steer every future reply. Only do this with an archive you trust. Continue?')) return;
  if (document.getElementById('importSecrets').checked &&
      !confirm('API keys and passwords from this file will be saved in the vault. Keys that you already have stay. Only do this with a file that you trust. Continue?')) return;
  if (f.size > 48 * 1024 * 1024) {
    // PATCH28: past 48 MB base64 would inflate the file by a third AND double
    // the memory on both ends - stream the raw bytes instead and let the
    // server open the ZIP from disk. Restore flags ride the headers here.
    setStatus('impStatus', 'warn', 'Importing ' + f.name + ' (' + (f.size / 1048576).toFixed(0) + ' MB) - streaming raw; big archives can take several minutes, keep this tab open...');
    try {
      const r = await fetch('api/import', {
        method: 'POST',
        headers: {'X-Noir-Raw': '1', 'X-Noir-Restore': document.getElementById('importRestore').checked ? '1' : '0', 'X-Noir-Restore-Identity': document.getElementById('importIdentity').checked ? '1' : '0', 'X-Noir-Import-Secrets': document.getElementById('importSecrets').checked ? '1' : '0'},
        body: f
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
      impDone(d, inp);
    } catch (e) {
      setStatus('impStatus', 'warn', 'Import failed: ' + e.message);
    }
    return;
  }
  setStatus('impStatus', 'warn', 'Importing ' + f.name + '...');
  const reader = new FileReader();
  reader.onload = async () => {
    const b64 = String(reader.result).split(',')[1] || '';
    try {
      const r = await fetch('api/import', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: f.name, data: b64, restore: document.getElementById('importRestore').checked, restore_identity: document.getElementById('importIdentity').checked, import_secrets: document.getElementById('importSecrets').checked})
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
      impDone(d, inp);
    } catch (e) {
      setStatus('impStatus', 'warn', 'Import failed: ' + e.message);
    }
  };
  reader.onerror = () => setStatus('impStatus', 'warn', 'Could not read the file.');
  reader.readAsDataURL(f);
}

let modelKeyTouched = false;
let v1KeyTouched = false;

function onModelProviderChange() {
  const prov = document.getElementById('model_provider').value;
  document.getElementById('modelCustomRow').style.display = (prov === 'custom' || prov === 'ollama') ? '' : 'none';
  document.getElementById('ollamaHint').style.display = (prov === 'ollama') ? '' : 'none';
  document.getElementById('model_key').value = '';
  modelKeyTouched = false;
}

function clearModelKey() {
  document.getElementById('model_key').value = '';
  modelKeyTouched = true;
  saveSettings(document.getElementById('modelSaveBtn'));
}

let MODELS = [], MODELS_TOTAL = 0, mSearchSeq = 0, mSearchTimer = null;
function modelSearchInput() {
  // B-24: type-to-find over the FULL provider catalog (server searches the
  // cached id list). Instant local hits first; when the catalog is bigger
  // than the loaded page, the server answer replaces them ~250ms later.
  const inp = document.getElementById('model');
  const drop = document.getElementById('modelDrop');
  if (!inp || !drop) return;
  const q = (inp.value || '').trim().toLowerCase();
  clearTimeout(mSearchTimer);
  if (!q && !MODELS.length) { drop.style.display = 'none'; return; }
  const seq = ++mSearchSeq;
  modelDropShow(MODELS.filter(m => m.toLowerCase().indexOf(q) !== -1).slice(0, 60), q, false);
  if (q.length >= 2 && MODELS_TOTAL > MODELS.length) {
    mSearchTimer = setTimeout(function () {
      fetch('api/models?q=' + encodeURIComponent(q))
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (seq !== mSearchSeq) return;
          modelDropShow((d && d.models) || [], q, true);
        }).catch(function () {});
    }, 250);
  }
}
function modelDropShow(hits, q, fromServer) {
  // textContent only: model ids are provider DATA and must never parse as markup.
  const inp = document.getElementById('model');
  const drop = document.getElementById('modelDrop');
  drop.textContent = '';
  if (!hits.length) {
    const d = document.createElement('div'); d.className = 'md-empty';
    d.textContent = (!fromServer && MODELS_TOTAL > MODELS.length && q.length >= 2)
      ? 'searching the full catalog (' + MODELS_TOTAL + ' ids)...'
      : 'no model matches - paste the id anyway; free text is fine';
    drop.appendChild(d);
  } else {
    hits.forEach(m => {
      const d = document.createElement('div');
      d.textContent = m;
      d.onclick = () => { inp.value = m; drop.style.display = 'none'; };
      drop.appendChild(d);
    });
    if (fromServer) {
      const d = document.createElement('div'); d.className = 'md-empty';
      d.textContent = 'top ' + hits.length + ' of ' + MODELS_TOTAL + ' catalog ids - keep typing to narrow';
      drop.appendChild(d);
    }
  }
  drop.style.display = 'block';
}
document.addEventListener('click', (ev) => {
  const drop = document.getElementById('modelDrop');
  if (!drop || drop.style.display === 'none') return;
  const t = ev.target;
  if (t && (t.id === 'model' || (drop.contains && drop.contains(t)))) return;
  drop.style.display = 'none';
});
async function loadModels() {
  try {
    const r = await fetch('api/models');
    const d = await r.json();
    if (r.ok && d.models && d.models.length) {
      MODELS = d.models;
      MODELS_TOTAL = d.total || d.models.length;
      setStatus('modelLoadStatus', 'ok', MODELS_TOTAL + ' models in your provider catalog - type in the Model box to search them all');
    } else {
      MODELS = [];
      setStatus('modelLoadStatus', 'warn', 'Could not list models (' + String(d.error || 'HTTP ' + r.status).replace('upstream ', '') + '). You can also type the model id.');
    }
  } catch (e) {
    MODELS = [];
    setStatus('modelLoadStatus', 'warn', 'Could not list models (network) - paste the model id by hand');
  }
}

function fmtUptime(s) {
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  if (h) return h + 'h ' + m + 'm ' + sec + 's';
  if (m) return m + 'm ' + sec + 's';
  return sec + 's';
}

async function loadUsage() {
  const box = document.getElementById('usageList');
  let d = null;
  try { const r = await fetch('api/usage?days=' + document.getElementById('usageDays').value); if (r.ok) d = await r.json(); } catch (e) { /* said below */ }
  box.textContent = '';
  const line = (cls, text, to) => { const e = document.createElement('div'); e.className = cls; e.textContent = text; (to || box).appendChild(e); return e; };
  if (!d) { line('status', 'Could not load the usage.'); return; }
  if (!d.models.length) { line('hint', 'Nothing counted in this period yet.'); return; }
  const n = (x) => Number(x).toLocaleString();
  const share = (m) => m.told ? Math.round(100 * m.cached / m.told) + '% from cache' : 'cache not reported';
  const all = { input: 0, output: 0, told: 0, cached: 0, requests: 0 };
  if (d.models.some((m) => m.cost !== null)) all.cost = 0;
  d.models.forEach((m) => Object.keys(all).forEach((k) => { all[k] += m[k]; }));
  const show = (name, m) => {
    const row = line('useRow', '');
    line('useName', name, row);
    line('useShare', share(m), row);
    if (m.told) { const bar = line('useBar', '', row); line('', '', bar).style.width = (100 * m.cached / m.told) + '%'; }
    line('hint', n(m.input) + ' tokens in · ' + n(m.output) + ' out · ' + n(m.requests) + (m.requests === 1 ? ' request' : ' requests') + (typeof m.cost === 'number' ? ' · cost ' + m.cost.toFixed(2) : ''), row);
  };
  if (d.models.length > 1) show('All models', all);
  d.models.forEach((m) => show(m.model + (m.provider ? ' (' + m.provider + ')' : ''), m));
}
document.getElementById('usageDays').onchange = loadUsage;
loadUsage();
async function loadStatus() {
  // P1-B: DOM build with textContent. Also: anonymous health is now just
  // {"status":"ok"} - the fields below only exist for signed-in users.
  const box = document.getElementById('status');
  try {
    const r = await fetch('health');
    const h = await r.json();
    box.textContent = '';
    function kv(k, v, cls) {
      const d = document.createElement('div'); d.className = 'kv';
      const ks = document.createElement('span'); ks.className = 'k'; ks.textContent = k;
      const vs = document.createElement('span'); vs.className = cls || 'v mono'; vs.textContent = v;
      d.appendChild(ks); d.appendChild(vs); box.appendChild(d);
    }
    if (!h.version) { kv('Status', h.status || 'ok'); return; }
    kv('Model', h.model || '—');
    kv('Identity', (h.identity_chars || 0) + ' chars');
    kv('Model key (' + (h.model_provider || 'featherless') + ')',
       h.key_configured ? '✓ configured' : '✗ MISSING', h.key_configured ? 'v ok' : 'v warn');
    kv('Uptime', fmtUptime(h.uptime_s || 0));
    kv('PID', String(h.pid != null ? h.pid : '—'));
  } catch (e) {
    box.innerHTML = '<div class="status warn">✗ Health check failed.</div>';
  }
}

async function loadVault() {
  const div = document.getElementById('vaultList');
  try {
    const r = await fetch('api/vault');
    if (r.status === 401) { div.innerHTML = '<div class="status">Sign in to use the vault.</div>'; return; }
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    div.innerHTML = '';
    if (!d.key || !d.crypto) {
      const w = document.createElement('div');
      w.className = 'warn';
      w.textContent = 'The key of the vault is not on this server right now, so nothing new can be saved. Saved entries are safe.';
      div.appendChild(w);
    }
    const es = d.entries || [];
    if (!es.length) {
      const s = document.createElement('div');
      s.className = 'status';
      s.textContent = 'Vault is empty.';
      div.appendChild(s);
      return;
    }
    es.forEach(e => {
      const el = document.createElement('div');
      el.className = 'memory-file';
      const when = new Date(e.updated * 1000).toLocaleString();
      // P1-B: entry names are user data - textContent, never markup.
      el.textContent = '';
      const nm = document.createElement('span'); nm.className = 'mono'; nm.textContent = e.name;
      const sz = document.createElement('span'); sz.className = 'sz'; sz.textContent = e.type + ' · ' + e.bytes + ' B · ' + when;
      el.appendChild(nm); el.appendChild(sz);
      const del = document.createElement('span');
      del.className = 'del';
      del.textContent = '✕';
      del.title = 'Delete this entry (gone for good)';
      del.onclick = () => deleteVaultEntry(e.name);
      el.appendChild(del);
      div.appendChild(el);
    });
  } catch (err) {
    div.innerHTML = '<div class="status">Vault unavailable.</div>';
  }
}
async function saveVaultEntry() {
  const name = document.getElementById('vaultName').value.trim();
  const type = document.getElementById('vaultType').value;
  const valueEl = document.getElementById('vaultValue');
  const value = valueEl.value;
  const st = document.getElementById('vaultStatus');
  if (!name) { st.textContent = '✗ Name the entry first (lowercase letters/digits/-/_).'; return; }
  if (!value) { st.textContent = '✗ Nothing to seal - paste the value.'; return; }
  try {
    const r = await fetch('api/vault', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name, type: type, value: value }) });
    const d = await r.json();
    if (!r.ok) { st.textContent = (r.status === 503 ? '✗ Not saved: ' : '✗ ') + (d.error || ('not saved (HTTP ' + r.status + ')')); return; }
    valueEl.value = '';
    st.textContent = 'Sealed ' + d.name + ' (' + d.bytes + ' bytes, encrypted). It can never be read back - seal again under the same name to rotate.';
    loadVault();
  } catch (e) {
    st.textContent = '✗ seal failed (network)';
  }
}
async function deleteVaultEntry(name) {
  if (!confirm('Delete vault entry "' + name + '"? The value is gone for good.')) return;
  const st = document.getElementById('vaultStatus');
  try {
    const r = await fetch('api/vault/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name }) });
    const d = await r.json();
    st.textContent = r.ok ? ('Deleted ' + name + '.') : ('✗ ' + (d.error || 'delete failed'));
    loadVault();
  } catch (e) {
    st.textContent = '✗ delete failed (network)';
  }
}

async function loadMemory() {
  const div = document.getElementById('memoryList');
  try {
    const r = await fetch('api/memory');
    if (r.status === 403) {
      div.innerHTML = '<div class="status">Memory files are private to the daemon owner.</div>';
      const ed = document.getElementById('memoryEdit');
      if (ed) ed.style.display = 'none';
      return;
    }
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const files = await r.json();
    div.innerHTML = '';
    if (!files || files.length === 0) {
      div.innerHTML = '<div class="status">No memory files loaded.</div>';
      return;
    }
    files.forEach(f => {
      const el = document.createElement('div');
      el.className = 'memory-file';
      // P1-B: file names are data - textContent, never markup.
      // The size badge is a real element too - markup never rides in textContent.
      el.textContent = '';
      const nm = document.createElement('span'); nm.className = 'mono'; nm.textContent = f.name;
      const sz = document.createElement('span'); sz.className = 'sz'; sz.textContent = f.size + ' B';
      if (f.size > 32768) { const bg = document.createElement('span'); bg.className = 'warn'; bg.title = 'Over 32KB - ships in the system prompt on every request'; bg.textContent = 'large'; sz.appendChild(bg); }
      el.appendChild(nm); el.appendChild(sz);
      const del = document.createElement('span');
      del.className = 'memdel';
      del.textContent = '✕';
      del.title = 'Delete this memory file';
      del.onclick = (ev) => { ev.stopPropagation(); deleteMemoryFile(f.name); };
      el.appendChild(del);
      el.onclick = async () => {
        const prev = el.nextElementSibling;
        if (prev && prev.tagName === 'PRE') { prev.remove(); return; }
        const loading = document.createElement('pre');
        loading.textContent = 'Loading…';
        el.after(loading);
        try {
          const rr = await fetch('api/memory/' + encodeURIComponent(f.name));
          const data = await rr.json();
          loading.textContent = (data.content || '').substring(0, 5000);
        } catch (e) {
          loading.textContent = 'Failed to load file.';
        }
      };
      div.appendChild(el);
    });
  } catch (e) {
    div.innerHTML = '<div class="status warn">✗ Could not load memory list.</div>';
  }
}

async function deleteMemoryFile(name) {
  if (!confirm('Delete memory file ' + name + '?')) return;
  const st = document.getElementById('memStatus');
  try {
    const r = await fetch('api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name, delete: true }) });
    const d = await r.json();
    if (!r.ok) { st.textContent = '✗ ' + (d.error || ('delete failed (HTTP ' + r.status + ')')); return; }
    st.textContent = 'Deleted ' + name + '.';
    loadMemory();
  } catch (e) {
    st.textContent = '✗ delete failed (network)';
  }
}

let _skillsState = { files: [], selected: [] };
async function loadSkills() {
  const div = document.getElementById('skillsList');
  if (!div) return;
  try {
    const r = await fetch('api/skills');
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    _skillsState = { files: d.files || [], selected: d.selected || [] };
    div.innerHTML = '';
    if (!_skillsState.files.length) {
      div.innerHTML = '<div class="status">No skills yet. Write one below — or import one another agent uses.</div>';
      return;
    }
    _skillsState.files.forEach(f => {
      const el = document.createElement('div');
      el.className = 'memory-file';
      el.textContent = '';
      const cb = document.createElement('input'); cb.type = 'checkbox'; cb.checked = _skillsState.selected.indexOf(f.name) >= 0;
      cb.title = 'Include this skill in the system prompt';
      cb.onchange = () => applySkillSelect();
      const nm = document.createElement('span'); nm.className = 'mono'; nm.textContent = f.name;
      const sz = document.createElement('span'); sz.className = 'sz'; sz.textContent = f.size + ' B';
      const ed = document.createElement('span'); ed.className = 'sz'; ed.textContent = 'edit'; ed.style.cursor = 'pointer';
      ed.title = 'Load this skill into the editor';
      ed.onclick = (ev) => { ev.stopPropagation(); editSkill(f.name); };
      const del = document.createElement('span'); del.className = 'memdel'; del.textContent = '✕';
      del.title = 'Delete this skill';
      del.onclick = (ev) => { ev.stopPropagation(); deleteSkill(f.name); };
      el.appendChild(cb); el.appendChild(nm); el.appendChild(ed); el.appendChild(sz); el.appendChild(del);
      div.appendChild(el);
    });
  } catch (e) {
    div.innerHTML = '<div class="status warn">✗ Could not load skills.</div>';
  }
}
async function applySkillSelect() {
  const boxes = Array.from(document.querySelectorAll('#skillsList input[type=checkbox]'));
  const rows = Array.from(document.querySelectorAll('#skillsList .memory-file'));
  const want = [];
  rows.forEach((row, i) => { const nm = row.querySelector('.mono'); if (boxes[i] && boxes[i].checked && nm) want.push(nm.textContent); });
  const st = document.getElementById('skillStatus');
  try {
    const r = await fetch('api/skills', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'select', selected: want }) });
    const d = await r.json();
    if (!r.ok) { st.textContent = '✗ ' + (d.error || ('select failed (HTTP ' + r.status + ')')); return; }
    _skillsState.selected = d.selected || want;
    st.textContent = want.length ? ('Active skills: ' + _skillsState.selected.join(', ')) : 'No skills selected — the model sees none.';
  } catch (e) {
    st.textContent = '✗ select failed (network)';
  }
}
async function editSkill(name) {
  const st = document.getElementById('skillStatus');
  try {
    const r = await fetch('api/skills/' + encodeURIComponent(name));
    if (!r.ok) { st.textContent = '✗ could not load ' + name; return; }
    const d = await r.json();
    document.getElementById('skillName').value = d.name;
    document.getElementById('skillContent').value = d.content || '';
    st.textContent = 'Editing ' + d.name + ' — save replaces it.';
  } catch (e) {
    st.textContent = '✗ load failed (network)';
  }
}
async function saveSkillFile() {
  const st = document.getElementById('skillStatus');
  const name = document.getElementById('skillName').value.trim();
  const content = document.getElementById('skillContent').value;
  if (!name) { st.textContent = '✗ give the skill a file name ending in .md'; return; }
  try {
    const r = await fetch('api/skills', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name, content: content }) });
    const d = await r.json();
    if (!r.ok) { st.textContent = '✗ ' + (d.error || ('save failed (HTTP ' + r.status + ')')); return; }
    st.textContent = 'Saved ' + d.name + ' (' + d.size + ' B)' + (d.warning ? ' — ' + d.warning : '');
    loadSkills();
  } catch (e) {
    st.textContent = '✗ save failed (network)';
  }
}
async function deleteSkill(name) {
  if (!confirm('Delete skill ' + name + '?')) return;
  const st = document.getElementById('skillStatus');
  try {
    const r = await fetch('api/skills', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'delete', name: name }) });
    const d = await r.json();
    if (!r.ok) { st.textContent = '✗ ' + (d.error || ('delete failed (HTTP ' + r.status + ')')); return; }
    st.textContent = 'Deleted ' + name + '.';
    loadSkills();
  } catch (e) {
    st.textContent = '✗ delete failed (network)';
  }
}
function pickSkillFile(inp) {
  const f = inp.files && inp.files[0];
  if (!f) return;
  const st = document.getElementById('skillStatus');
  const rd = new FileReader();
  rd.onload = () => {
    const nm = (f.name || 'skill.md').replace(/[^A-Za-z0-9._-]/g, '_').replace(/^[.]+/, '');
    document.getElementById('skillName').value = /[.](md|txt)$/.test(nm) ? nm : nm + '.md';
    document.getElementById('skillContent').value = String(rd.result || '');
    st.textContent = 'Loaded ' + f.name + ' into the editor — review and Save skill.';
  };
  rd.onerror = () => { st.textContent = '✗ could not read that file'; };
  rd.readAsText(f);
  inp.value = '';
}
async function saveMemoryFile() {
  const name = document.getElementById('memName').value.trim();
  const content = document.getElementById('memContent').value;
  const st = document.getElementById('memStatus');
  if (!name || !name.endsWith('.md')) { st.textContent = '✗ Name the file first (must end in .md).'; return; }
  try {
    const r = await fetch('api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name, content: content }) });
    const d = await r.json();
    if (!r.ok) { st.textContent = '✗ ' + (d.error || ('save failed (HTTP ' + r.status + ')')); return; }
    st.textContent = d.warning || ('Saved ' + d.name + ' (' + d.size + ' bytes) - live in the agent prompt now.');
    document.getElementById('memContent').value = '';
    loadMemory();
  } catch (e) {
    st.textContent = '✗ save failed (network)';
  }
}

function pickMemoryFile(inp) {
  const f = inp.files[0];
  if (!f) return;
  const st = document.getElementById('memStatus');
  if (f.size > 262144) { st.textContent = '✗ File is ' + f.size + ' bytes - the per-file ceiling is 256KB.'; return; }
  const rd = new FileReader();
  rd.onload = () => {
    document.getElementById('memContent').value = String(rd.result);
    let n = f.name;
    if (n.toLowerCase().endsWith('.txt')) n = n.slice(0, -4) + '.md';
    else if (!n.toLowerCase().endsWith('.md')) n = n + '.md';
    document.getElementById('memName').value = n;
    st.textContent = 'Loaded ' + f.name + ' into the box - check the name, then Save file.';
  };
  rd.readAsText(f);
  inp.value = '';
}

async function doLogout() {
  try { await fetch('api/logout', { method: 'POST' }); } catch (e) {}
  location.href = 'login';
}

async function doLogoutAll() {
  try { await fetch('api/logout-all', { method: 'POST' }); } catch (e) {}
  location.href = 'login';
}


/* ── B16 sections menu ──
   One page per topic, whatever role a card needs. This is only the view; the
   server gates every route. Cards keep their own display gating: a page only
   lists cards that this account can see. */
const s$ = (id) => document.getElementById(id);
const SEC_PAGES = [
  ["AI model", ["Model", "Context limits", "Spending limits", "Long chats", "Advanced"], "Your agent", "Which model answers, and how much it may read, write and cost."],
  ["Persona & memory", ["Your persona", "Your Memory Files", "Your Skills", "Conversation memory", "System prompt", "House rules (Tier 0)"], "Your agent", "Who your agent is and what it knows about you."],
  ["Tools", ["Tools", "Web Search", "Media generation"], "Your agent", "What your agent may use for its answers."],
  ["Scheduled tasks", ["Scheduled Tasks"], "Your agent", "Work that happens by itself, at the times you choose."],
  ["Connections", ["NOIR app", "Connectors", "MCP Servers"], "Your agent", "Your phone, and the services your agent can work with."],
  ["Passwords & approvals", ["Credential Approvals", "Signing in", "Links", "Credential Vault", "Vaultwarden"], "Your account", "How you sign in, and what needs your OK."],
  ["Appearance", ["Appearance", "Agent face"], "Your account", "Colours, chat names and the face of your agent."],
  ["Usage", ["Usage"], "Your account", "How much your models have read and written."],
  ["Backup & data", ["After a merge", "Export / Import", "Automatic backups", "Copy in Nextcloud", "Backup to this device", "Restore"], "This server", "Keep a copy, move your data or get it back."],
  ["People", ["Pending Access", "Invites"], "This server", "Who may use this server."],
  ["Two servers", ["High availability"], "This server", "A second server that takes over when this one fails."],
  ["System", ["System", "Updates", "Connection & TLS", "Session", "Instance Logs"], "This server", "The state of this server, updates and logs."]
];
let secRole = 'user', secPageNow = SEC_PAGES[0][0];
const secSlug = (name) => name.toLowerCase().replace(/[^a-z0-9]+/g, '-');
function secOpen() { s$('secDrawer').classList.add('open'); s$('secBackdrop').classList.add('show'); renderSecNav(); }
function secClose() { s$('secDrawer').classList.remove('open'); s$('secBackdrop').classList.remove('show'); }
/* page name -> cards this account can use. A card missing above lands in "More". */
function secCards() {
  const pages = new Map(SEC_PAGES.map((g) => [g[0], []]));
  const roles = { user: ['personal'], admin: ['personal', 'admin'], owner: ['personal', 'admin', 'owner'] }[secRole] || ['personal'];
  document.querySelectorAll('.card[data-sec]').forEach((c) => {
    if (roles.indexOf(c.dataset.sec) < 0) return;
    for (let e = c; e && e !== document.body; e = e.parentElement) if (e.style.display === 'none') return;
    const title = c.querySelector('h2') ? c.querySelector('h2').textContent.trim() : '';
    const g = SEC_PAGES.find((x) => x[1].indexOf(title) >= 0);
    const name = g ? g[0] : 'More';
    if (!pages.has(name)) pages.set(name, []);
    pages.get(name).push(c);
  });
  return pages;
}
function renderSecNav() {
  const nav = s$('secNav'), pages = secCards(), find = s$('secFind').value.trim().toLowerCase();
  if (!(pages.get(secPageNow) || []).length) secPageNow = SEC_PAGES[0][0];
  nav.textContent = '';
  let found = 0, group = '';
  const shown = SEC_PAGES.find((g) => g[0] === secPageNow);
  s$('secTitle').textContent = find ? 'Search' : secPageNow;
  s$('secAbout').textContent = find ? '' : (shown && shown[3]) || '';
  document.querySelectorAll('.card.sec-on').forEach((c) => c.classList.remove('sec-on'));
  pages.forEach((cards, name) => {
    if (!cards.length) return;
    const page = SEC_PAGES.find((g) => g[0] === name);
    if (page && page[2] !== group && !find) {
      group = page[2];
      const h = document.createElement('div'); h.className = 'secgroup'; h.textContent = group;
      nav.appendChild(h);
    }
    const a = document.createElement('a');
    a.href = '#' + secSlug(name);
    a.textContent = name;
    if (!find && name === secPageNow) { a.className = 'active'; a.setAttribute('aria-current', 'page'); }
    a.onclick = (ev) => { ev.preventDefault(); s$('secFind').value = ''; secSetPage(name); };
    nav.appendChild(a);
    cards.forEach((c) => {
      const at = page ? String(1 + page[1].indexOf(c.querySelector('h2').textContent.trim())) : '';
      if (c.style.order !== at) c.style.order = at;
      const on = find ? c.textContent.toLowerCase().indexOf(find) >= 0 : name === secPageNow;
      if (on) { c.classList.add('sec-on'); found++; }
    });
  });
  if (find) {
    const e = document.createElement('div'); e.className = 'sec-empty';
    e.textContent = found ? found + (found === 1 ? ' section' : ' sections') + ' found' : 'Nothing found';
    nav.prepend(e);
  }
}
function secSetPage(name) {
  secPageNow = name;
  history.replaceState(null, '', location.pathname + location.search + '#' + secSlug(name));
  renderSecNav();
  secClose();
  window.scrollTo(0, 0);
}
/* Cards with a Save button say when something in them is not saved yet. */
const secSaves = (c) => Array.from(c.querySelectorAll('button')).filter((b) => /^save( |$)/i.test(b.textContent.trim()));
document.addEventListener('input', (ev) => {
  const c = ev.target.closest ? ev.target.closest('.card[data-sec]') : null;
  if (c && ev.target.type !== 'file' && secSaves(c).length) c.classList.add('unsaved');
});
document.addEventListener('click', (ev) => {
  const b = ev.target.closest ? ev.target.closest('button') : null, c = b && b.closest('.card[data-sec]');
  if (c && secSaves(c).indexOf(b) >= 0) c.classList.remove('unsaved');
});
window.addEventListener('beforeunload', (ev) => { if (document.querySelector('.card.unsaved')) ev.preventDefault(); });
async function initSections() {
  s$('secBtn').addEventListener('click', secOpen);
  s$('secClose').addEventListener('click', secClose);
  s$('secBackdrop').addEventListener('click', secClose);
  s$('secFind').addEventListener('input', renderSecNav);
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape') secClose(); });
  const open = () => { const g = SEC_PAGES.find((x) => '#' + secSlug(x[0]) === location.hash.replace(/^#tools-connections$/, '#tools')); if (g) secPageNow = g[0]; renderSecNav(); };
  window.addEventListener('hashchange', open);
  try { const m = await (await fetch('api/me', { credentials: 'same-origin' })).json(); if (m && m.authenticated) secRole = m.role || 'user'; } catch (e) {}
  open();
  // Some cards appear only after their own request has been answered.
  new MutationObserver(renderSecNav).observe(document.querySelector('.wrap'), { attributes: true, attributeFilter: ['style'], subtree: true });
}

async function loadSession() {
  try {
    const r = await fetch('api/me');
    const m = await r.json();
    if (m.authenticated) {
      document.getElementById('whoami').textContent = m.username + (m.role === 'admin' || m.role === 'owner' ? ' (' + m.role + ')' : '');
      // v1 door token is owner-only server-side (403 on save) - hide the row so nobody trips the trap.
      if (m.role !== 'owner') {
        const vr = document.getElementById('v1Row'), vh = document.getElementById('v1Hint');
        if (vr) vr.style.display = 'none';
        if (vh) vh.style.display = 'none';
        document.getElementById('v1Save').style.display = 'none';
      }
    }
  } catch (e) {}
}

async function loadApprovals() {
  try {
    const r = await fetch('api/approvals');
    if (r.status === 403) {
      const card = document.getElementById('approvalList');
      if (card && card.parentElement) card.parentElement.style.display = 'none';
      return;
    }
    if (!r.ok) return;
    const list = await r.json();
    const div = document.getElementById('approvalList');
    div.innerHTML = '';
    if (!list.length) {
      div.innerHTML = '<div class="status">No pending access requests.</div>';
      return;
    }
    list.forEach(p => {
      const el = document.createElement('div');
      el.className = 'memory-file';
      el.style.cursor = 'default';
      const nm = document.createElement('span');
      nm.className = 'mono';
      nm.textContent = p.username + '  ->  agent: ' + (p.agent_name || '?') + ' (' + p.slug + ')';
      const sz = document.createElement('span');
      sz.className = 'sz';
      sz.textContent = new Date((p.created_at || 0) * 1000).toLocaleDateString();
      el.appendChild(nm);
      if (p.invite_kind || p.family) {
        const bg = document.createElement('span');
        bg.className = 'sz';
        bg.textContent = ' [invited: ' + (p.invite_kind || 'family') + (p.invite_note ? ' - ' + p.invite_note : '') + ']';
        el.appendChild(bg);
      }
      el.appendChild(sz);
      const bar = document.createElement('div');
      bar.style.cssText = 'display:flex;gap:8px;margin:8px 0 12px';
      bar.innerHTML = '<button class="btn" style="margin-top:0">Approve as user</button>' +
        '<button class="btn alt" style="margin-top:0">Approve as admin</button>' +
        '<button class="btn risk" style="margin-top:0">Reject</button>';
      const btns = bar.querySelectorAll('button');
      btns[0].onclick = () => decideApproval(p.id, 'approve', 'user');
      btns[1].onclick = () => decideApproval(p.id, 'approve', 'admin');
      btns[2].onclick = () => decideApproval(p.id, 'reject', null);
      div.appendChild(el);
      div.appendChild(bar);
    });
  } catch (e) {}
}

async function loadInvites() {
  try {
    const r = await fetch('api/invites');
    if (r.status === 403 || r.status === 401) return;
    const card = document.getElementById('f27Card');
    if (!card) return;
    card.style.display = '';
    if (!r.ok) return;
    const list = await r.json();
    const st = document.getElementById('f27Status');
    const box = document.getElementById('f27List');
    box.textContent = '';
    if (!list.length) { box.innerHTML = '<div class="hint">No invites yet.</div>'; return; }
    async function act(body, label) {
      try {
        const rr = await fetch('api/invites', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        let j = null; try { j = await rr.json(); } catch (e) {}
        if (rr.ok) { st.textContent = label || ''; loadInvites(); return; }
        st.textContent = 'invite action failed: ' + ((j && j.error) || ('HTTP ' + rr.status));
      } catch (e) { st.textContent = 'invite action failed: ' + e; }
    }
    list.forEach(function (v) {
      const row = document.createElement('div'); row.className = 'memory-file'; row.style.cursor = 'default';
      const code = document.createElement('span'); code.className = 'mono'; code.textContent = v.code;
      const meta = document.createElement('span'); meta.className = 'sz inv-meta';
      const when = v.expires_at ? new Date(v.expires_at * 1000).toLocaleString() : 'no expiry';
      meta.textContent = v.kind + ' · ' + v.role + ' · ' + v.uses + ' of ' + v.max_uses + ' used · ' + v.status + ' · expires ' + when + (v.note ? ' · for: ' + v.note : '');
      row.appendChild(code); row.appendChild(meta);
      const bar = document.createElement('div');
      bar.style.cssText = 'display:flex;gap:8px;margin:6px 0 10px';
      const bCopy = document.createElement('button'); bCopy.className = 'btn alt'; bCopy.textContent = 'Copy code';
      bCopy.onclick = function () { try { navigator.clipboard.writeText(v.code); st.textContent = 'code copied'; } catch (e) { st.textContent = v.code; } };
      const bRev = document.createElement('button'); bRev.className = 'btn alt'; bRev.textContent = 'Revoke';
      bRev.onclick = function () { act({ action: 'revoke', id: v.id }, 'invite revoked'); };
      const bDel = document.createElement('button'); bDel.className = 'btn risk'; bDel.textContent = 'Delete';
      bDel.onclick = function () { act({ action: 'delete', id: v.id }, 'invite deleted'); };
      bar.appendChild(bCopy); bar.appendChild(bRev); bar.appendChild(bDel);
      box.appendChild(row); box.appendChild(bar);
    });
  } catch (e) {}
}
document.getElementById('f27Create').addEventListener('click', function () {
  const st = document.getElementById('f27Status');
  st.textContent = 'creating...';
  fetch('api/invites', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'create', kind: document.getElementById('f27Kind').value, role: document.getElementById('f27Role').value, days: parseInt(document.getElementById('f27Days').value || '7', 10), note: document.getElementById('f27Note').value }) })
    .then(async function (r) {
      let j = null; try { j = await r.json(); } catch (e) {}
      if (r.ok && j) { st.textContent = 'code: ' + j.code; loadInvites(); }
      else { st.textContent = 'create failed: ' + ((j && j.error) || ('HTTP ' + r.status)); }
    });
});
async function decideApproval(id, decision, role) {
  try {
    const body = { decision: decision };
    if (role) body.role = role;
    const r = await fetch('api/approvals/' + id, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (r.ok) { loadApprovals(); return; }
    // P1-F/N1: a failed approval used to be silent. The account is still
    // pending; the owner has to see WHY nothing happened. textContent only.
    let msg = 'HTTP ' + r.status;
    try { const j = await r.json(); if (j && j.error) msg = j.error; } catch (e2) {}
    const box = document.getElementById('approvalList');
    if (box) {
      const w = document.createElement('div');
      w.className = 'status';
      w.textContent = '✗ Approval failed: ' + msg;
      box.prepend(w);
    }
  } catch (e) {}
}

let searchKeyTouched = false;

function onSearchProviderChange() {
  const p = document.getElementById('search_provider').value;
  document.getElementById('searchKeyRow').style.display = (p === 'duckduckgo_lite') ? 'none' : '';
  document.getElementById('searchCustomBox').style.display = (p === 'custom' || p === 'custom_json') ? '' : 'none';
  document.getElementById('customFormBox').style.display = (p === 'custom') ? '' : 'none';
  document.getElementById('customJsonBox').style.display = (p === 'custom_json') ? '' : 'none';
  searchKeyTouched = false;
  document.getElementById('search_key').value = '';
}

function clearSearchKey() {
  document.getElementById('search_key').value = '';
  searchKeyTouched = true;
}

function fillCustomForm(raw) {
  if (!raw) {
    return;
  }
  try {
    const c = JSON.parse(raw);
    document.getElementById('custom_url').value = c.url || '';
    document.getElementById('custom_method').value = c.method || 'GET';
    document.getElementById('custom_results_path').value = c.results_path || '';
    document.getElementById('custom_headers').value = c.headers ? JSON.stringify(c.headers, null, 2) : '';
    document.getElementById('custom_body').value = c.body ? JSON.stringify(c.body, null, 2) : '';
  } catch (e) {
    // custom_json door owns the raw text; nothing to fill
  }
}

let _logsPrev = 'off';
function logsLevelHint() {
  const lv = document.getElementById('logs_level').value;
  setStatus('logsStatus', 'warn', lv === 'off' && _logsPrev !== 'off'
    ? 'Applying OFF will DELETE every recorded event. Download first if you want them.'
    : '');
}
async function logsReload() {
  try { initLogsPanel(await (await fetch('api/settings')).json()); } catch (e) {}
}
function initLogsPanel(s) {
  const lg = (s && s.logs) || {level: 'off', retention: '24h', rows: 0, bytes: 0};
  _logsPrev = lg.level;
  document.getElementById('logs_level').value = lg.level;
  document.getElementById('logs_retention').value = lg.retention || '24h';
  const sz = lg.bytes >= 1024 ? (lg.bytes / 1024).toFixed(1) + ' KB' : lg.bytes + ' B';
  document.getElementById('logsStats').textContent = lg.rows + ' events / ' + sz +
    (lg.level === 'off' ? ' (logs are off)' : '');
  fetch('api/logs/catalog').then(r => r.json()).then(c => {
    document.getElementById('logsCatalog').textContent = (c.promise || '') + '\n\nNEVER recorded: ' + (c.never || []).join(', ') + '\n\n' +
      (c.catalog || []).map(e => e.code.padEnd(20) + '[' + e.tier + '/' + e.severity + ']' + (e.recorded_now ? ' •recording' : ' ·quiet') + '  ' + e.meaning + '\n' + ' '.repeat(21) + 'fields: ' + e.fields).join('\n');
  }).catch(() => {});
  if (lg.level !== 'off') {
    fetch('api/logs?limit=200').then(r => r.json()).then(d => {
      document.getElementById('logsTail').textContent = (d.events || []).map(e =>
        e.iso.slice(11) + '  ' + e.level.toUpperCase().padEnd(7) + e.code.padEnd(20) + JSON.stringify(e.meta)).join('\n') || '(no events yet)';
    }).catch(() => {});
  } else {
    document.getElementById('logsTail').textContent = 'Logs are off.';
  }
}
async function saveLogs() {
  const lv = document.getElementById('logs_level').value;
  if (lv === 'off' && _logsPrev !== 'off' &&
      !confirm('Turning logging OFF deletes every recorded event and cannot be undone.\n\n(Use Download first if you want to keep them.)\n\nContinue and purge?')) {
    document.getElementById('logs_level').value = _logsPrev;
    return;
  }
  const r = await fetch('api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ logs_level: lv, logs_retention: document.getElementById('logs_retention').value }) });
  setStatus('logsStatus', r.ok ? 'ok' : 'warn', r.ok ? 'saved' : 'save failed');
  if (r.ok) logsReload();
}
async function purgeLogs() {
  if (!confirm('Purge all recorded events now? This cannot be undone.')) return;
  try {
    const d = await (await fetch('api/logs/purge', { method: 'POST' })).json();
    setStatus('logsStatus', 'ok', 'purged ' + (d.purged || 0) + ' events');
    logsReload();
  } catch (e) { setStatus('logsStatus', 'warn', 'purge failed'); }
}
function downloadLogs() { window.location = 'api/logs/download'; }
async function saveSearchSettings() {
  const p = document.getElementById('search_provider').value;
  const body = { search_provider: p, search_n: document.getElementById('search_n').value };
  if (p !== 'duckduckgo_lite' && searchKeyTouched) {
    body.search_key = document.getElementById('search_key').value;
  }
  if (p === 'custom') {
    let headers = {};
    let post = {};
    try {
      headers = JSON.parse(document.getElementById('custom_headers').value || '{}');
    } catch (e) {
      setStatus('searchSaveStatus', 'warn', 'Headers must be valid JSON');
      return;
    }
    try {
      post = JSON.parse(document.getElementById('custom_body').value || '{}');
    } catch (e) {
      setStatus('searchSaveStatus', 'warn', 'Body must be valid JSON');
      return;
    }
    body.search_custom = JSON.stringify({
      name: 'Custom',
      url: document.getElementById('custom_url').value,
      method: (document.getElementById('custom_method').value || 'GET').toUpperCase(),
      results_path: document.getElementById('custom_results_path').value,
      headers: headers,
      body: post
    });
  } else if (p === 'custom_json') {
    body.search_custom = document.getElementById('search_custom').value;
  }
  const r = await fetch('api/settings', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)
  });
  if (r.ok) {
    setStatus('searchSaveStatus', 'ok', 'Search saved');
  } else {
    setStatus('searchSaveStatus', 'warn', 'Save failed (HTTP ' + r.status + ')');
  }
}

// S4f3: system prompt editor (server grants per instance ownership)
function spTs(t) {
  return t.slice(0, 4) + '-' + t.slice(4, 6) + '-' + t.slice(6, 8) + ' ' + t.slice(8, 10) + ':' + t.slice(10, 12) + ':' + t.slice(12, 14);
}
async function loadSysPrompt() {
  const card = document.getElementById('syspromptCard');
  try {
    const r = await fetch('api/system_prompt');
    if (r.status === 403) { if (card) card.style.display = 'none'; return; }
    if (!r.ok) return;
    const d = await r.json();
    card.style.display = '';
    document.getElementById('spText').value = d.text;
    document.getElementById('spScope').textContent =
      (d.scope === 'copy')
        ? ('You are editing YOUR OWN Tier-1 copy (user: ' + (d.scope_user || '') + '). The global base stays untouched. Reset restores your first-saved snapshot.')
        : 'This text applies to everyone who does not have their own.';
    updSpCount();
    const pct = d.context_budget ? (100 * d.effective_est_tokens / d.context_budget) : 0;
    document.getElementById('spEffective').textContent =
      'Effective prompt (system + memory + persona): ~' + d.effective_est_tokens + ' of ' + d.context_budget + ' tokens (' + pct.toFixed(1) + '%)';
    const sel = document.getElementById('spVersion');
    sel.innerHTML = '';
    if (d.pristine && d.pristine.exists) {
      const o = document.createElement('option');
      o.value = 'pristine';
      o.textContent = 'PRISTINE (original seed) - ' + d.pristine.chars + ' chars';
      sel.appendChild(o);
    }
    (d.history || []).forEach(h => {
      const o = document.createElement('option');
      o.value = h.sha8;
      o.textContent = spTs(h.ts) + ' · ' + h.sha8 + ' · ' + h.chars + ' chars · ' + h.note;
      sel.appendChild(o);
    });
    if (!sel.options.length) {
      const o = document.createElement('option');
      o.value = '';
      o.textContent = 'no versions yet';
      sel.appendChild(o);
    }
  } catch (e) {}
}
function updSpCount() {
  const n = document.getElementById('spText').value.length;
  document.getElementById('spCount').textContent =
    n + ' chars · ~' + Math.ceil(n / 4) + ' tokens' + (n > 100000 ? ' - that is a LOT of context; the model reads all of it, every message' : '');
}
document.getElementById('spText').addEventListener('input', updSpCount);
async function saveSysPrompt() {
  try {
    const r = await fetch('api/system_prompt', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ action: 'save', text: document.getElementById('spText').value })
    });
    const d = r.ok ? await r.json() : (await r.json().catch(() => ({})));
    setStatus('spStatus', r.ok ? 'ok' : 'warn',
      r.ok ? ('Saved - ' + d.chars + ' chars; the agent is running the new prompt now') : (d.error || ('save failed (HTTP ' + r.status + ')')));
    if (r.ok) loadSysPrompt();
  } catch (e) { setStatus('spStatus', 'warn', 'save failed (network)'); }
}
async function resetSysPrompt() {
  const v = document.getElementById('spVersion').value;
  if (!v) return;
  try {
    const r = await fetch('api/system_prompt', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ action: 'reset', version: v })
    });
    const d = r.ok ? await r.json() : (await r.json().catch(() => ({})));
    setStatus('spStatus', r.ok ? 'ok' : 'warn',
      r.ok ? ('Restored ' + d.restored + ' - the version you replaced is kept in history') : (d.error || ('reset failed (HTTP ' + r.status + ')')));
    if (r.ok) loadSysPrompt();
  } catch (e) { setStatus('spStatus', 'warn', 'reset failed (network)'); }
}
// F26: Tier 0 (owner-only; the route 403s everyone else and the card stays hidden)
// F29/R2 (Q3): scope selector - 'global' = instance constitution (binds all but
// the owner), 'personal' = the owner's own tier0 (binds only the owner).
window._t0Scope = 'global';
window._t0Personal = false;
window._t0GlobalText = '';
function _t0scopeVal() { const s = document.getElementById('t0Scope'); return (s && s.value === 'personal') ? 'personal' : 'global'; }
async function loadTier0(scope) {
  const card = document.getElementById('tier0Card');
  if (scope) window._t0Scope = scope;
  try {
    const r = await fetch('api/tier0?scope=' + window._t0Scope);
    if (!r.ok) { card.style.display = 'none'; return; }
    const d = await r.json();
    card.style.display = '';
    window._t0Personal = !!d.personal_exists;
    if (window._t0Scope === 'global') window._t0GlobalText = d.text || '';
    document.getElementById('t0Text').value = d.text || '';
    const sel = document.getElementById('t0Scope'); if (sel) sel.value = window._t0Scope;
    document.getElementById('t0CreatePersonal').style.display =
      (window._t0Scope === 'personal' && !window._t0Personal && window._t0GlobalText) ? '' : 'none';
    document.getElementById('t0ScopeHint').textContent = (window._t0Scope === 'personal')
      ? 'Your personal Tier 0. It binds ONLY your sessions and replaces the instance constitution for you - other principals never see it, and it is never shown to other users. Prose here is behavioral, not structural: what the agent MAY do is enforced by code. Keep it lore-free - it still rides to every provider you configure.'
      : 'The instance constitution: prepended by the daemon to EVERY prompt, for EVERY principal except you (write your Personal tab if you want your own floor), before any other layer - no prompt layer can exclude it. Only you can edit it, but it is NOT private from the instance: it rides verbatim inside the prompt of every other principal, and they can get their agent to recite it. Keep secrets out. Prose here is behavioral, not structural: what the agent MAY do is enforced by code. Keep it lore-free - it is projected to every provider on the list.';
    updT0Count();
  } catch (e) {}
}
function createPersonalTier0() {
  // F29/R2: seed the personal file from the instance copy (snapshot, like tier1 pristine semantics).
  document.getElementById('t0Scope').value = 'personal';
  loadTier0('personal').then(() => {
    document.getElementById('t0Text').value = window._t0GlobalText;
    updT0Count();
    setStatus('t0Status', 'warn', 'instance copy loaded into the Personal editor - Save to make it real');
  });
}
function updT0Count() {
  const n = document.getElementById('t0Text').value.length;
  const who = _t0scopeVal() === 'personal' ? 'ONLY your prompts' : 'EVERY prompt, for EVERY principal';
  document.getElementById('t0Count').textContent = n
    ? (n + ' chars - this text rides ' + who + ', to EVERY provider')
    : 'unwelded - nothing is prepended';
}
document.getElementById('t0Text').addEventListener('input', updT0Count);
async function saveTier0() {
  const sc = _t0scopeVal();
  try {
    const r = await fetch('api/tier0', { method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ action: 'save', scope: sc, text: document.getElementById('t0Text').value }) });
    const d = r.ok ? await r.json() : (await r.json().catch(() => ({})));
    setStatus('t0Status', r.ok ? 'ok' : 'warn', r.ok ? ('Saved (' + sc + ') - ' + d.chars + ' chars; ' + (sc === 'personal' ? 'only your next messages carry it' : "every principal's next message carries it")) : (d.error || ('save failed (HTTP ' + r.status + ')')));
    if (r.ok) loadTier0();
  } catch (e) { setStatus('t0Status', 'warn', 'save failed (network)'); }
}
async function resetTier0() {
  try {
    const r = await fetch('api/tier0', { method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ action: 'reset', scope: _t0scopeVal() }) });
    const d = r.ok ? await r.json() : (await r.json().catch(() => ({})));
    setStatus('t0Status', r.ok ? 'ok' : 'warn', r.ok ? 'Restored pristine' : (d.error || ('reset failed (HTTP ' + r.status + ')')));
    if (r.ok) loadTier0();
  } catch (e) { setStatus('t0Status', 'warn', 'reset failed (network)'); }
}
// S4f3 (K80 13:19): active users + role change (logout of all devices)
async function loadUserRoles() {
  const box = document.getElementById('userRoleBox');
  try {
    const r = await fetch('api/users');
    if (r.status === 403) { box.style.display = 'none'; return; }
    if (!r.ok) return;
    const list = await r.json();
    box.style.display = '';
    const div = document.getElementById('userRoleList');
    div.innerHTML = '';
    list.forEach(p => {
      const el = document.createElement('div');
      el.className = 'row';
      const nm = document.createElement('label');
      nm.style.flex = '1 1 auto';
      nm.textContent = p.username + (p.agent_name ? '  (' + p.agent_name + ')' : '');
      el.appendChild(nm);
      if (p.role === 'owner') {
        const s = document.createElement('span');
        s.className = 'sz';
        s.textContent = 'owner'; s.style.fontSize = '13px';
        el.appendChild(s);
      } else {
        const sel = document.createElement('select');
        ['user', 'admin'].forEach(rl => {
          const o = document.createElement('option');
          o.value = rl;
          o.textContent = rl;
          o.selected = (p.role === rl);
          sel.appendChild(o);
        });
        sel.onchange = () => changeUserRole(p.id, p.username, sel.value);
        el.appendChild(sel);
      }
      // C02 (K80 law 2026-09-25): staff moderation. This list is already
      // 403-fenced to active staff server-side, and every action below is
      // re-checked server-side; the buttons are cosmetic affordances only.
      if (p.status === 'suspended') {
        const tag = document.createElement('span');
        tag.className = 'sz';
        tag.textContent = ' SUSPENDED';
        el.appendChild(tag);
      }
      const kb = document.createElement('button');
      kb.className = 'btn alt';
      kb.textContent = 'Stop shares';
      kb.title = 'Kill switch: disable every share this user owns, kick guests, stop in-flight runs. Only the sharer can re-enable.';
      kb.onclick = () => killShares(p.username);
      el.appendChild(kb);
      if (p.role !== 'owner') {
        const bb = document.createElement('button');
        bb.className = 'btn risk';
        if (p.status === 'suspended') {
          bb.textContent = 'Restore account';
          bb.onclick = () => restoreUser(p.id, p.username);
        } else {
          bb.textContent = 'Suspend';
          bb.title = 'Suspend the account, kill all sessions, disable all their shares. Owner-only restore.';
          bb.onclick = () => breakUser(p.id, p.username);
        }
        el.appendChild(bb);
        if (p.second_step) {
          const sb = document.createElement('button');
          sb.className = 'btn alt';
          sb.textContent = 'Remove second step';
          sb.onclick = () => secondStepReset(p.id, p.username);
          el.appendChild(sb);
        }
      }
      div.appendChild(el);
    });
  } catch (e) {}
}
async function changeUserRole(id, name, role) {
  try {
    const r = await fetch('api/users/' + id + '/role', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ role: role })
    });
    const d = r.ok ? await r.json() : (await r.json().catch(() => ({})));
    setStatus('userRoleStatus', r.ok ? 'ok' : 'warn',
      r.ok ? (name + ': ' + d.previous_role + ' -> ' + d.role + ' - logged out of ALL devices') : (d.error || ('role change failed (HTTP ' + r.status + ')')));
    if (r.ok) loadUserRoles();
  } catch (e) { setStatus('userRoleStatus', 'warn', 'role change failed (network)'); }
}
async function killShares(name) {
  if (!confirm('Disable ALL shares of "' + name + '"? Their guests are cut off immediately and in-flight generations stop. Only ' + name + ' can re-enable them later.')) return;
  try {
    const r = await fetch('api/shares', { method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ action: 'disable_all', username: name }) });
    const d = await r.json().catch(() => ({}));
    setStatus('userRoleStatus', 'warn', r.ok
      ? (name + ': ' + (d.disabled || 0) + ' share(s) disabled, ' + (d.cancelled_runs || 0) + ' in-flight run(s) cancelled')
      : (d.error || ('kill switch failed (HTTP ' + r.status + ')')));
  } catch (e) { setStatus('userRoleStatus', 'warn', 'kill switch failed (network)'); }
}
async function secondStepReset(id, name) {
  if (!confirm('Remove the second step and all passkeys of "' + name + '"? They are signed out everywhere and sign in with their password alone. Do this only if you are sure that it is really them who asked.')) return;
  try {
    const r = await fetch('api/users/' + id + '/second-step-reset', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}' });
    const d = await r.json().catch(() => ({}));
    setStatus('userRoleStatus', r.ok ? 'ok' : 'warn', r.ok ? (name + ': the password works alone now') : (d.error || 'that did not work'));
    if (r.ok) loadUserRoles();
  } catch (e) { setStatus('userRoleStatus', 'warn', 'that did not work (network)'); }
}
async function breakUser(id, name) {
  if (!confirm('BREAK the account "' + name + '"? They are suspended, logged out of every device, and every share of theirs is disabled. Only the owner can restore them.')) return;
  try {
    const r = await fetch('api/users/' + id + '/break', { method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ action: 'break' }) });
    const d = await r.json().catch(() => ({}));
    setStatus('userRoleStatus', 'warn', r.ok
      ? (name + ': account broken (' + (d.shares_disabled || 0) + ' share(s) halted)')
      : (d.error || ('break failed (HTTP ' + r.status + ')')));
    if (r.ok) loadUserRoles();
  } catch (e) { setStatus('userRoleStatus', 'warn', 'break failed (network)'); }
}
async function restoreUser(id, name) {
  if (!confirm('Restore the suspended account "' + name + '"?')) return;
  try {
    const r = await fetch('api/users/' + id + '/break', { method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ action: 'restore' }) });
    const d = await r.json().catch(() => ({}));
    setStatus('userRoleStatus', 'warn', r.ok ? (name + ': restored - they can sign in again')
      : (d.error || ('restore failed (HTTP ' + r.status + ')')));
    if (r.ok) loadUserRoles();
  } catch (e) { setStatus('userRoleStatus', 'warn', 'restore failed (network)'); }
}

// S4f9 -> U13: compaction settings - individual level (K80 2026-10-05:
// each agent steers its own handoff, on its own model + key). The server
// re-checks account status on every save; the hidden card is cosmetic.
async function loadCompactionCard() {
  try {
    const me = await (await fetch('api/me')).json();
    if (!me.authenticated) return;
    document.getElementById('compactionCard').style.display = '';
    const s = await (await fetch('api/settings')).json();
    document.getElementById('compaction_prompt').value = s.compaction_prompt || '';
    document.getElementById('compaction_threshold').value = s.compaction_threshold || '';
    updCpCount();
  } catch (e) {}
}

function updCpCount() {
  const n = document.getElementById('compaction_prompt').value.length;
  document.getElementById('cpCount').textContent = n
    ? ('(' + n + ' chars - ships only with the compaction call, not every message)')
    : 'The built-in prompt is used.';
}

async function saveCompactionCard() {
  try {
    const r = await fetch('api/settings', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        compaction_prompt: document.getElementById('compaction_prompt').value,
        compaction_threshold: document.getElementById('compaction_threshold').value
      })
    });
    const d = r.ok ? {} : (await r.json().catch(() => ({})));
    setStatus('compactionStatus', r.ok ? 'ok' : 'warn',
      r.ok ? '✓ Saved' : ('✗ ' + (d.error || ('Save failed (HTTP ' + r.status + ')'))));
  } catch (e) { setStatus('compactionStatus', 'warn', '✗ Save failed (network)'); }
}

async function resetCompactionCard() {
  try {
    const r = await fetch('api/settings', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ compaction_prompt: '', compaction_threshold: '' })
    });
    const d = r.ok ? {} : (await r.json().catch(() => ({})));
    if (r.ok) {
      document.getElementById('compaction_prompt').value = '';
      document.getElementById('compaction_threshold').value = '';
      updCpCount();
    }
    setStatus('compactionStatus', r.ok ? 'ok' : 'warn',
      r.ok ? '✓ The built-in prompt is used again' : ('✗ ' + (d.error || ('reset failed (HTTP ' + r.status + ')'))));
  } catch (e) { setStatus('compactionStatus', 'warn', '✗ Reset failed (network)'); }
}

async function loadAvatarCard() {
  try {
    const s = await (await fetch('api/settings')).json();
    document.getElementById('avatarState').textContent = s.has_avatar ? '' : '';
  } catch (e) { document.getElementById('avatarState').textContent = ''; }
}
function avatarStatus(msg, ok) {
  const el = document.getElementById('avatarStatus');
  el.textContent = msg;
  el.className = 'status ' + (ok ? 'ok' : 'warn');
}
function bustAvatarPreview() {
  document.getElementById('avatarPreview').src = 'api/avatar?b=' + Date.now();
}
async function saveAvatarCard() {
  const f = document.getElementById('avatarFile').files[0];
  if (!f) { avatarStatus('Pick an image first', false); return; }
  if (f.size > 10 * 1048576) { avatarStatus('10 MB max', false); return; }
  let dataUrl = null;
  try {
    dataUrl = await new Promise((res, rej) => {
      const r = new FileReader();
      r.onload = () => res(r.result);
      r.onerror = () => rej(r.error);
      r.readAsDataURL(f);
    });
  } catch (e) { dataUrl = null; }
  if (!dataUrl || typeof dataUrl !== 'string' || dataUrl.indexOf(',') < 0) { avatarStatus('Could not read that file', false); return; }
  try {
    const r = await fetch('api/avatar', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ image: dataUrl.split(',')[1] }) });
    const d = await r.json();
    if (r.ok && d.ok) {
      bustAvatarPreview();
      document.getElementById('avatarState').textContent = '';
      avatarStatus('Face saved (' + (d.ext || 'image') + ', ' + d.bytes + ' bytes)', true);
    } else {
      avatarStatus(d.error || ('save failed (HTTP ' + r.status + ')'), false);
    }
  } catch (e) { avatarStatus('Save failed (network)', false); }
}
async function resetAvatarCard() {
  try {
    const r = await fetch('api/avatar/reset', { method: 'POST' });
    const d = await r.json();
    if (r.ok && d.ok) {
      bustAvatarPreview();
      document.getElementById('avatarState').textContent = '';
      avatarStatus('The default picture is back', true);
    } else {
      avatarStatus(d.error || ('reset failed (HTTP ' + r.status + ')'), false);
    }
  } catch (e) { avatarStatus('Reset failed (network)', false); }
}
// Tasks: one list for the website and the app. A model is {provider, model}; an empty provider is the account's own.
const taskState = { providers: [], defaults: [], edit: null, search: 0 };
const tEl = id => document.getElementById(id);
function taskModelRow(ref, onRemove) {
  const row = document.createElement('div'); row.className = 'taskModelRow'; row.style.cssText = 'display:flex;gap:6px;margin-top:4px;flex-wrap:wrap';
  const prov = document.createElement('select'); prov.setAttribute('aria-label', 'Provider');
  [{ id: '', name: 'My provider' }].concat(taskState.providers).forEach(p => { const o = document.createElement('option'); o.value = p.id; o.textContent = p.name; prov.appendChild(o); });
  prov.value = (ref && ref.provider) || '';
  const name = document.createElement('input'); name.type = 'text'; name.maxLength = 200; name.setAttribute('list', 'taskModelList');
  name.placeholder = 'model name'; name.setAttribute('aria-label', 'Model'); name.value = (ref && ref.model) || '';
  let timer = null;
  name.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(async () => {
    const v = name.value.trim().toLowerCase(); if (v.length < 2) return;
    const my = ++taskState.search;
    try {
      const d = await (await fetch('api/models?q=' + encodeURIComponent(v) + (prov.value ? '&provider=' + encodeURIComponent(prov.value) : ''))).json();
      if (my !== taskState.search) return;
      const dl = tEl('taskModelList'); dl.textContent = '';
      (d.models || []).forEach(id => { const o = document.createElement('option'); o.value = id; dl.appendChild(o); });
    } catch (e) {}
  }, 300); });
  row.append(prov, name);
  if (onRemove) {
    const x = document.createElement('button'); x.type = 'button'; x.textContent = 'Remove'; x.onclick = () => onRemove(row); row.appendChild(x);
  }
  return row;
}
function taskRefs(box) {
  return Array.from(box.querySelectorAll('.taskModelRow')).map(r => ({ provider: r.children[0].value, model: r.children[1].value.trim() })).filter(m => m.model);
}
function taskModelRows(box, refs) {
  box.textContent = '';
  const add = document.createElement('button'); add.type = 'button'; add.textContent = 'Add a backup'; add.style.marginTop = '4px';
  const put = ref => { box.insertBefore(taskModelRow(ref, row => { row.remove(); add.hidden = false; }), add); add.hidden = box.querySelectorAll('.taskModelRow').length >= 8; };
  add.onclick = () => put(null);
  box.appendChild(add); (refs || []).forEach(put);
}
const taskHourSteps = [1, 2, 3, 4, 6, 8, 12];   // a day divides evenly by these
const taskDayName = (d, style) => new Date(2023, 0, 1 + d).toLocaleDateString([], { weekday: style || 'short' });   // 1 January 2023 was a Sunday
const taskMonthName = m => new Date(2023, m - 1, 1).toLocaleDateString([], { month: 'long' });
const taskClock = (h, m) => new Date(2023, 0, 1, h, m).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const taskPad = n => String(n).padStart(2, '0');
// A cron as choices of the form. What they cannot express stays a cron.
function taskChoices(cron) {
  const raw = { when: 'cron', cron: cron }, f = cron.trim().split(/ +/);
  if (f.length !== 5) return raw;
  const num = (v, lo, hi) => /^[0-9]{1,2}$/.test(v) && +v >= lo && +v <= hi, [mi, ho, dom, mon, dow] = f, days = dom === '*' && mon === '*';
  if (!num(mi, 0, 59)) return raw;
  const step = ho === '*' ? 1 : ho.startsWith('*/') ? +ho.slice(2) : 0;
  if (step) return days && dow === '*' && taskHourSteps.includes(step) ? { when: 'hourly', hours: step, minute: +mi } : raw;
  if (!num(ho, 0, 23)) return raw;
  const at = { cron: cron, hour: +ho, minute: +mi };
  if (days && dow === '*') return Object.assign(at, { when: 'daily' });
  if (days) return dow.split(',').every(d => num(d, 0, 7)) ? Object.assign(at, { when: 'weekly', days: dow.split(',').map(d => +d % 7) }) : raw;
  if (dow !== '*' || !num(dom, 1, 31)) return raw;
  if (mon === '*') return Object.assign(at, { when: 'monthly', day: +dom });
  return num(mon, 1, 12) ? Object.assign(at, { when: 'yearly', day: +dom, month: +mon }) : raw;
}
function taskWords(cron, runAt) {
  if (runAt) return 'Once, ' + new Date(runAt * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  if (!cron) return 'Only when you start it';
  const c = taskChoices(cron), at = c.when === 'cron' || c.when === 'hourly' ? '' : ' at ' + taskClock(c.hour, c.minute);
  if (c.when === 'cron') return c.cron;
  if (c.when === 'hourly') return (c.hours === 1 ? 'Every hour' : 'Every ' + c.hours + ' hours') + (c.minute ? ', ' + c.minute + ' minutes past' : '');
  if (c.when === 'monthly') return 'Monthly on day ' + c.day + at;
  if (c.when === 'yearly') return 'Every year on ' + taskMonthName(c.month) + ' ' + c.day + at;
  const d = c.when === 'daily' ? [] : [...new Set(c.days)].sort((a, b) => (a || 7) - (b || 7));
  if (!d.length || d.length === 7) return 'Every day' + at;
  const row = d.length > 2 && (d[d.length - 1] || 7) - d[0] === d.length - 1;
  return 'Every ' + (row ? taskDayName(d[0]) + '–' + taskDayName(d[d.length - 1]) : d.map(x => taskDayName(x)).join(', ')) + at;
}
function taskCronNow() {
  const when = tEl('taskWhen').value, [h, m] = (tEl('taskTime').value || '09:00').split(':').map(Number), day = +tEl('taskDay').value || 1;
  if (when === 'cron') return tEl('taskCron').value.trim();
  if (when === 'hourly') return (+tEl('taskMinute').value || 0) + (tEl('taskHours').value === '1' ? ' * * * *' : ' */' + tEl('taskHours').value + ' * * *');
  if (when === 'daily') return m + ' ' + h + ' * * *';
  if (when === 'weekly') { const d = Array.from(tEl('taskDays').querySelectorAll('input:checked')).map(x => x.value); return d.length ? m + ' ' + h + ' * * ' + d.sort().join(',') : ''; }
  if (when === 'monthly') return m + ' ' + h + ' ' + day + ' * *';
  return when === 'yearly' ? m + ' ' + h + ' ' + day + ' ' + tEl('taskMonth').value + ' *' : '';
}
function taskFormShow() {
  const when = tEl('taskWhen').value;
  tEl('taskForm').querySelectorAll('[data-when]').forEach(x => { x.hidden = !x.dataset.when.split(' ').includes(when); });
  const cron = taskCronNow();
  tEl('taskWords').textContent = when === 'manual' || when === 'once' || when === 'cron' ? '' : cron ? taskWords(cron) : 'Choose at least one day.';
  tEl('taskWaitRow').hidden = tEl('taskRunsOn').value !== 'server_phone';
  tEl('taskBackups').hidden = !tEl('taskOwnBackups').checked;
}
taskHourSteps.forEach(h => tEl('taskHours').appendChild(new Option(h === 1 ? 'every hour' : 'every ' + h + ' hours', h)));
for (let m = 1; m < 13; m++) tEl('taskMonth').appendChild(new Option(taskMonthName(m), m));
[1, 2, 3, 4, 5, 6, 0].forEach(d => {
  const l = document.createElement('label'), c = document.createElement('input'), n = document.createElement('span');
  c.type = 'checkbox'; c.value = d; c.setAttribute('aria-label', taskDayName(d, 'long')); n.textContent = taskDayName(d); l.append(c, n); tEl('taskDays').appendChild(l);
});
// Shows the form for a task, for a new one ({}), or closes it (null).
function taskForm(t) {
  taskState.edit = t && t.id ? t : null;
  tEl('taskForm').hidden = !t; tEl('tasksList').hidden = tEl('taskNewBtn').hidden = !!t; tEl('taskFormStatus').textContent = '';
  if (!t) { tEl('taskForm').closest('.card[data-sec]').classList.remove('unsaved'); return; }
  const old = taskState.edit;
  tEl('taskFormTitle').textContent = old ? 'Edit “' + t.name + '”' : 'New task';
  tEl('taskAddBtn').textContent = old ? 'Save task' : 'Add task';
  tEl('taskName').value = t.name || ''; tEl('taskPrompt').value = t.prompt || '';
  const c = t.run_at ? { when: 'once' } : t.cron ? taskChoices(t.cron) : { when: old ? 'manual' : 'daily' };
  tEl('taskWhen').value = c.when; tEl('taskCron').value = t.cron || ''; tEl('taskHours').value = c.hours || 1;
  tEl('taskMinute').value = c.when === 'hourly' ? c.minute : 0; tEl('taskDay').value = c.day || new Date().getDate(); tEl('taskMonth').value = c.month || new Date().getMonth() + 1;
  tEl('taskTime').value = c.hour === undefined ? '09:00' : taskPad(c.hour) + ':' + taskPad(c.minute);
  tEl('taskDays').querySelectorAll('input').forEach(x => { x.checked = (c.days || [1, 2, 3, 4, 5]).includes(+x.value); });
  const at = t.run_at ? new Date(t.run_at * 1000) : null;
  tEl('taskOnce').value = at ? new Date(at - at.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : '';
  tEl('taskRunsOn').value = t.runs_on || 'server'; tEl('taskWait').value = t.wait_minutes || 15;
  const ha = t.ha || {}; tEl('taskHaRow').hidden = !taskState.haOn; tEl('taskHa').value = ha.run || 'one';
  tEl('taskHaNow').checked = !!ha.now; tEl('taskHaMissed').checked = ha.missed !== 'skip';
  tEl('taskModel').textContent = ''; tEl('taskModel').appendChild(taskModelRow(t.model));
  tEl('taskOwnBackups').checked = !!t.backups; taskModelRows(tEl('taskBackups'), t.backups);
  taskFormShow(); tEl('taskForm').scrollIntoView({ block: 'nearest' }); tEl('taskName').focus();
}
function taskAgo(ts) {
  const s = ts - Date.now() / 1000, a = Math.abs(s), u = a < 3600 ? ['minute', 60] : a < 86400 ? ['hour', 3600] : ['day', 86400];
  const time = new Date(ts * 1000);
  return new Intl.RelativeTimeFormat([], { numeric: 'auto' }).format(Math.round(s / u[1]), u[0]) + ', ' +
    (a < 6 * 86400 ? time.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : time.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }));
}
async function taskPost(path, body, st, done) {
  try {
    let r, d;
    for (let i = 0; i < 2; i++) {
      r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      d = await r.json().catch(() => ({}));
      if (r.status !== 409 || !d.confirm || body[d.confirm] || !confirm(d.error + '\n\nAllow this for all of your tasks?')) break;
      body = Object.assign({}, body, { [d.confirm]: true });
    }
    st.textContent = r.ok ? done : ('✗ ' + (d.error || 'failed'));
    return r.ok;
  } catch (e) { st.textContent = '✗ failed (network)'; return false; }
}
async function loadTasks() {
  const div = tEl('tasksList');
  if (!div) return;
  try {
    const r = await fetch('api/tasks');
    if (r.status === 401) { div.innerHTML = '<div class="status">Sign in to manage tasks.</div>'; return; }
    if (r.status === 403) { div.innerHTML = '<div class="status">Scheduled tasks are admin/owner only.</div>'; return; }
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const dd = await r.json();
    const ts = dd.tasks || [];
    const first = !taskState.providers.length;
    taskState.providers = dd.providers || []; taskState.haOn = !!dd.ha;
    if (first) taskModelRows(tEl('taskDefaults'), dd.backups);
    const zn = tEl('tzNow');
    if (zn && dd.tz_display) zn.textContent = 'Schedules match your zone: ' + dd.tz_display + ' · your local time now: ' + (dd.now_local || '');
    const tzIn = tEl('tzName');
    if (tzIn && document.activeElement !== tzIn) tzIn.value = dd.tz || '';
    div.innerHTML = '';
    const make = (tag, cls, text) => { const x = document.createElement(tag); x.className = cls; if (text) x.textContent = text; return x; };
    if (!ts.length) { div.appendChild(make('div', 'hint', 'No tasks yet.')); return; }
    const st = tEl('taskStatus');
    ts.forEach(t => {
      const phone = t.runs_on === 'phone', planned = !!(t.cron || t.run_at);
      const card = make('div', 'taskCard' + (planned && !t.enabled ? ' off' : '')), top = make('div', 'taskTop'), info = make('div', '');
      info.append(make('b', '', t.name), make('div', 'taskWhen', taskWords(t.cron, t.run_at) + (planned && !t.enabled ? ' · off' : '')));
      top.appendChild(info);
      if (planned && !phone) {
        const sw = make('input', 'switch'); sw.type = 'checkbox'; sw.checked = !!t.enabled; sw.setAttribute('role', 'switch'); sw.setAttribute('aria-label', 'Run “' + t.name + '” on its schedule');
        sw.onchange = async () => { await taskPost('api/tasks', { id: t.id, name: t.name, cron: t.cron, run_at: t.run_at, prompt: t.prompt, enabled: sw.checked ? 1 : 0, base: t.updated_at }, st, sw.checked ? 'Switched on.' : 'Switched off.'); loadTasks(); };
        top.appendChild(sw);
      }
      card.append(top, make('div', 'taskText', t.prompt));
      const facts = [phone ? 'On ' + (t.device || 'a phone') + ', change it in the app' : t.runs_on === 'server_phone' ? 'Server, then phone' : 'Server'];
      if (t.running) facts.push('Running now…'); else if (t.next_run) facts.push('Next run ' + taskAgo(t.next_run));
      if (t.last_ts) facts.push('Last run ' + taskAgo(t.last_ts) + (t.last_model ? ' with ' + t.last_model : ''));
      card.appendChild(make('div', 'hint', facts.join(' · ')));
      if (t.last_ts && t.last_result) card.appendChild(make('div', 'taskText', '“' + t.last_result + '”'));
      const acts = make('div', 'taskActs'), mk = (label, cls, fn) => { const x = make('button', cls, label); x.onclick = fn; acts.appendChild(x); };
      if (!phone) {
        if (!t.running) mk('Run now', '', async () => { await taskPost('api/tasks/run', { id: t.id }, st, 'Started. Its answer appears in the chat “Task: ' + t.name + '”.'); loadTasks(); });
        if (!t.running && taskState.haOn) mk('Test as if a server had failed', '', async () => { await taskPost('api/tasks/run', { id: t.id, ha_test: true }, st, 'Started. Its answer appears in the chat “Task: ' + t.name + '”.'); loadTasks(); });
        mk('Edit', '', () => { st.textContent = ''; taskForm(t); });
      }
      mk(phone ? 'Remove from list' : 'Delete', 'del', async () => {
        if (!confirm(phone ? 'Remove "' + t.name + '" from this list? It stays on the phone, and comes back here when that phone syncs.' : 'Delete task "' + t.name + '"? Its conversation stays.')) return;
        await taskPost('api/tasks/delete', { id: t.id }, st, 'Deleted.');
        if (taskState.edit && taskState.edit.id === t.id) taskForm(null);
        loadTasks();
      });
      card.appendChild(acts); div.appendChild(card);
    });
  } catch (e) { div.innerHTML = '<div class="status">Tasks: could not load.</div>'; }
}
tEl('taskForm').addEventListener('input', taskFormShow);
tEl('taskNewBtn').onclick = () => { tEl('taskStatus').textContent = ''; taskForm({}); };
tEl('taskCancelBtn').onclick = () => taskForm(null);
tEl('taskAddBtn').onclick = async () => {
  const st = tEl('taskFormStatus'), t = taskState.edit, when = tEl('taskWhen').value, once = when === 'once', manual = when === 'manual';
  const at = once && tEl('taskOnce').value ? new Date(tEl('taskOnce').value).getTime() / 1000 : null, cron = once || manual ? '' : taskCronNow();
  const planned = t && (t.cron || t.run_at) && !(once && at !== t.run_at);
  const body = { name: tEl('taskName').value.trim(), cron: cron, run_at: at, prompt: tEl('taskPrompt').value.trim(), manual: manual,
                 enabled: planned ? t.enabled : 1, runs_on: tEl('taskRunsOn').value,
                 model: taskRefs(tEl('taskModel'))[0] || null, backups: tEl('taskOwnBackups').checked ? taskRefs(tEl('taskBackups')) : null };
  if (taskState.haOn) body.ha = { run: tEl('taskHa').value, now: tEl('taskHaNow').checked, missed: tEl('taskHaMissed').checked ? 'once' : 'skip' };
  if (body.runs_on === 'server_phone') body.wait_minutes = parseInt(tEl('taskWait').value, 10) || 15;
  if (!body.name || !body.prompt) { st.textContent = 'Give it a name, and say what it should do.'; return; }
  if (!manual && !(once ? at : cron)) { st.textContent = when === 'weekly' ? 'Choose at least one day.' : 'Say when it should run.'; return; }
  if (once && at < Date.now() / 1000 - 60 && !(t && t.run_at === at)) { st.textContent = 'That time is in the past.'; return; }
  if (t) { body.id = t.id; body.base = t.updated_at; }
  if (await taskPost('api/tasks', body, st, '')) { taskForm(null); tEl('taskStatus').textContent = t ? 'Saved.' : 'Added.'; }
  loadTasks();
};
tEl('taskDefaultsBtn').onclick = () => taskPost('api/tasks/defaults', { backups: taskRefs(tEl('taskDefaults')) }, tEl('taskDefaultsStatus'), 'Saved.');
document.getElementById('tzSaveBtn').onclick = async () => {
  const st = document.getElementById('tzStatus');
  const v = document.getElementById('tzName').value.trim();
  try {
    const r = await fetch('api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ timezone: v }) });
    const d = await r.json().catch(() => ({}));
    if (r.ok) { st.textContent = '✓'; loadTasks(); }
    else { st.textContent = '✗ ' + (d.error || 'failed'); }
  } catch (e) { st.textContent = '✗ network'; }
};
loadTasks();
loadSettings(); loadMemory(); loadSkills(); loadSession(); loadApprovals(); loadSysPrompt(); loadTier0(); loadUserRoles(); loadToolsCard(); loadTlsCard(); loadAppCard(); loadPush(); loadCompactionCard(); loadAvatarCard(); loadVault(); loadInvites(); loadStatus(); setInterval(loadStatus, 30000); loadModels(); initSections();
