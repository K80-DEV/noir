
const NL = String.fromCharCode(10);
const THEME_DEFAULT = 'neon';
let currentConv = null;
let streaming = false;

const $ = (id) => document.getElementById(id);
const menuBtn = $('menuBtn'), drawer = $('drawer'), backdrop = $('backdrop');
const convList = $('convList'), newChatBtn = $('newChatBtn');
/* U5: drawer title filter (client-side; scheduled Tasks live in Settings). */
var msgResTimer = null, msgResSeq = 0;
let convQuery = '', convLimit = 100, convSeq = 0;
let convFilterTimer = null;
$('convFilter').addEventListener('input', function () {
  convQuery = String(this.value || '').trim().toLowerCase();
  clearTimeout(convFilterTimer);
  convFilterTimer = setTimeout(loadConversations, 150);
  // patch35: same box now also searches message bodies (debounced a touch
  // longer so typing doesn't spam the endpoint).
  clearTimeout(msgResTimer);
  if (convQuery.length >= 2) { msgResTimer = setTimeout(function () { msgSearch(convQuery); }, 320); }
  else { srClear(); }
});
/* ── patch35 (W3 gap audit, K80 2026-10-06): message full-text search ──
   Title matches come from api/conversations?q= through loadConversations. Body hits render under #msgResults from api/search, which is
   scoped server-side exactly like the conversation list. XSS-safe by
   construction: createElement/textContent only (U18 doctrine) — the only
   markup produced is a <b> around query matches. Stale-response guarded by
   msgResSeq so a slow fetch can't paint over a newer query. */
function srClear() {
  var b = document.getElementById('msgResults');
  if (b) { b.textContent = ''; b.style.display = 'none'; }
}
function srRow(h, q) {
  var el = document.createElement('div'); el.className = 'sr-item';
  var t = document.createElement('div'); t.className = 'sr-t';
  var glyph = h.role === 'user' ? '🧑' : (h.role === 'assistant' ? '🤖' : '·');
  t.textContent = glyph + ' ' + (h.title || 'New chat') + ' · ' + relTime(h.ts);
  var s = document.createElement('div'); s.className = 'sr-s';
  var snip = String(h.snippet || ''), low = snip.toLowerCase(), from = 0, i;
  for (;;) {
    i = q ? low.indexOf(q, from) : -1;
    if (i < 0) { s.appendChild(document.createTextNode(snip.slice(from))); break; }
    if (i > from) s.appendChild(document.createTextNode(snip.slice(from, i)));
    var bb = document.createElement('b'); bb.textContent = snip.slice(i, i + q.length);
    s.appendChild(bb); from = i + q.length;
  }
  el.appendChild(t); el.appendChild(s);
  el.addEventListener('click', function () { switchConv(h.conv_id); closeDrawer(); });
  return el;
}
async function msgSearch(q) {
  var seq = ++msgResSeq;
  if (!q || q.length < 2) { srClear(); return; }
  var j = null;
  try {
    const r = await fetch('api/search?q=' + encodeURIComponent(q));
    if (!r.ok) return;
    j = await r.json();
  } catch (e) { return; }
  if (seq !== msgResSeq || !j) return;
  var b = document.getElementById('msgResults');
  if (!b) return;
  b.textContent = '';
  var hits = (j && j.hits) || [];
  if (!hits.length) { b.style.display = 'none'; return; }
  var hd = document.createElement('div'); hd.className = 'sr-h';
  hd.textContent = 'In messages';
  b.appendChild(hd);
  hits.forEach(function (h) { b.appendChild(srRow(h, q)); });
  b.style.display = '';
}
const chatArea = $('chatArea'), chatCol = $('chatCol'), emptyState = $('emptyState');
const msgInput = $('msgInput'), sendBtn = $('sendBtn');
// dynbrand (K80 2026-09-28): the brand is the registry agent_name, not a constant.
window.AGENT = 'your agent';
fetch('api/me', {credentials: 'same-origin'}).then(function(r){ return r.json(); }).then(function(j){
  if (j && j.authenticated && j.agent_name) {
    window.AGENT = j.agent_name;
    var _b = document.querySelector('.brand-name'); if (_b) _b.textContent = j.agent_name;
    document.title = j.agent_name;
    msgInput.setAttribute('placeholder', 'Message ' + j.agent_name + '…');
  }
  if (j && j.notice) {
    var note = document.createElement('a');
    note.className = 'flashnote'; note.href = 'settings#backup-data'; note.style.cssText = 'display:block;color:#ff6b6b';
    note.textContent = j.notice + '. Open the backup settings.';
    document.querySelector('.composer').prepend(note);
  }
}).catch(function(){});
// F21: per-chat provider/model switcher (K80 2026-09-23). Overrides live
// server-side per conversation; keys NEVER ride here - only provider ids
// and model ids. A provider without your key behaves exactly like the
// account default without a key: the 503 error card points at Settings.
const f21Convs = new Map();
let f21Acct = { provider: 'featherless', model: '' };
let f21Saved = [];  // B-21: saved_models from api/settings (ids only, never keys)
const f21ProvNames = { featherless:'Featherless', openai:'OpenAI', openrouter:'OpenRouter', gemini:'Gemini', anthropic:'Anthropic', groq:'Groq', mistral:'Mistral', together:'Together', chutes:'Chutes', custom:'Custom' };
function f21Parse(raw) { if (!raw) return null; try { const o = JSON.parse(raw); return (o && typeof o === 'object') ? o : null; } catch (e) { return null; } }
function f21Label() {
  const lab = $('chatModelLabel'); if (!lab) return;
  const ov = currentConv ? f21Convs.get(currentConv) : null;
  if (ov && (ov.provider || ov.model)) {
    lab.textContent = 'this chat: ' + (f21ProvNames[ov.provider] || ov.provider || 'account default') + (ov.model ? ' - ' + ov.model : ' - provider default model');
  } else {
    lab.textContent = 'default: ' + (f21ProvNames[f21Acct.provider] || f21Acct.provider) + (f21Acct.model ? ' - ' + f21Acct.model : '');
  }
}
async function f21Init() {
  try { const r = await fetch('api/settings'); if (r.ok) { const s = await r.json(); f21Acct = { provider: s.model_provider || 'featherless', model: s.model || '' }; f21Saved = Array.isArray(s.saved_models) ? s.saved_models : []; } } catch (e) {}
  const sel = $('cmProv');
  if (sel && !sel.options.length) {
    const d = document.createElement('option'); d.value = ''; d.textContent = 'account default'; sel.appendChild(d);
    Object.keys(f21ProvNames).forEach((p) => { const o = document.createElement('option'); o.value = p; o.textContent = f21ProvNames[p]; sel.appendChild(o); });
  }
  cmSuggest();
  f21Label();
}
function f21ChipName(m) {
  if (m.label) return m.label;
  const id = m.model;
  return id.length > 30 ? id.slice(0, 14) + '…' + id.slice(-12) : id;
}
function cmSuggest() {
  // B-21: chips + datalist from the user's own saved models. Chips render
  // on every phone (datalist is unreliable on mobile Safari); neither ever
  // suggests anything the user did not save themselves.
  const dl = $('cmModelList'), chips = $('cmChips');
  const sel = $('cmProv');
  const want = (sel && sel.value) || f21Acct.provider;
  const fits = f21Saved.filter(function (m) { return m.provider === want; });
  if (dl) {
    dl.textContent = '';
    fits.forEach(function (m) {
      const o = document.createElement('option');
      o.value = m.model;
      o.label = (m.label || m.model) + ' · ' + m.provider;
      dl.appendChild(o);
    });
  }
  if (chips) {
    chips.textContent = '';
    fits.slice(0, 12).forEach(function (m) {
      const b = document.createElement('button');
      b.className = 'btn';
      b.style.cssText = 'padding:0 8px;height:22px;font-size:12px';
      b.textContent = f21ChipName(m);
      b.title = m.provider + ' / ' + m.model;
      b.addEventListener('click', function () {
        if (sel) sel.value = m.provider;
        $('cmModel').value = m.model;
      });
      chips.appendChild(b);
    });
  }
}
if ($('cmProv')) $('cmProv').addEventListener('change', cmSuggest);
// B-24: type-to-find across the provider's FULL catalog (server-side search
// of the cached id list). Datalist plus tappable hit-chips, because mobile
// Safari treats datalist as decoration (B-21 scar).
let cmSearchSeq = 0, cmSearchTimer = null;
function cmHitsRender(list) {
  const box = $('cmHits'); if (!box) return;
  box.textContent = '';
  const inp = $('cmModel');
  list.slice(0, 8).forEach(function (id) {
    const b = document.createElement('button');
    b.className = 'btn';
    b.style.cssText = 'padding:0 8px;height:22px;font-size:12px';
    b.textContent = f21ChipName({ model: id });
    b.title = id;
    b.addEventListener('click', function () { inp.value = id; });
    box.appendChild(b);
  });
}
function cmSearchRun() {
  const dl = $('cmModelList'), inp = $('cmModel');
  const v = ((inp && inp.value) || '').trim().toLowerCase();
  if (v.length < 2) { cmHitsRender([]); cmSuggest(); return; }
  const prov = ($('cmProv') && $('cmProv').value) || '';
  const my = ++cmSearchSeq;
  fetch('api/models?q=' + encodeURIComponent(v) + (prov ? '&provider=' + encodeURIComponent(prov) : ''))
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (my !== cmSearchSeq) return;
      const list = (d && d.models) || [];
      if (!list.length) { cmHitsRender([]); cmSuggest(); return; }
      if (dl) {
        dl.textContent = '';
        list.forEach(function (id) { const o = document.createElement('option'); o.value = id; dl.appendChild(o); });
      }
      cmHitsRender(list);
    }).catch(function () {});
}
if ($('cmModel')) $('cmModel').addEventListener('input', function () { clearTimeout(cmSearchTimer); cmSearchTimer = setTimeout(cmSearchRun, 300); });
f21Init();
$('chatModelEdit').addEventListener('click', () => {
  const n = $('chatModelNote'); n.hidden = !n.hidden;
  if (!n.hidden) { const ov = currentConv ? f21Convs.get(currentConv) : null; $('cmProv').value = (ov && ov.provider) || ''; $('cmModel').value = (ov && ov.model) || '';  cmSuggest(); }
});
$('cmApply').addEventListener('click', async () => {
  const lab = $('chatModelLabel');
  if (!currentConv) { lab.textContent = 'send a message first, then pick a model for this chat'; return; }
  const prov = $('cmProv').value, model = $('cmModel').value.trim();
  try {
    const r = await fetch('api/conv/model', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: currentConv, provider: prov, model: model }) });
    const j = await r.json();
    if (!r.ok) { lab.textContent = 'model change failed: ' + (j.error || r.status); return; }
    f21Convs.set(currentConv, f21Parse(j.model_override));
    $('chatModelNote').hidden = true;
    f21Label();
  } catch (e) { lab.textContent = 'model change failed: ' + e; }
});
$('cmDefault').addEventListener('click', async () => {
  const lab = $('chatModelLabel');
  const prov = $('cmProv').value, model = $('cmModel').value.trim();
  if (!prov) { lab.textContent = 'pick a provider to save as your default'; return; }
  const body = { model_provider: prov }; if (model) body.model = model;
  try {
    const r = await fetch('api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) { lab.textContent = 'default save failed: ' + r.status; return; }
    f21Acct = { provider: prov, model: model || f21Acct.model };
    f21Label();
  } catch (e) { lab.textContent = 'default save failed: ' + e; }
});
const exportBtn = $('exportBtn'), exportPop = $('exportPop');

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

/* ── drawer ── */
function openDrawer() { drawer.classList.add('open'); backdrop.classList.add('show'); }
function closeDrawer() { drawer.classList.remove('open'); backdrop.classList.remove('show'); }
menuBtn.addEventListener('click', openDrawer);
backdrop.addEventListener('click', closeDrawer);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });

/* ── conversations ── */
function relTime(ts) {
  const d = Date.now() / 1000 - (ts || 0);
  if (d < 60) return 'just now';
  if (d < 3600) return Math.floor(d / 60) + 'm ago';
  if (d < 86400) return Math.floor(d / 3600) + 'h ago';
  return Math.floor(d / 86400) + 'd ago';
}

/* PATCH48/U31 (K80 2026-10-07): a service restart makes fetch REJECT
   (connection refused). That means "server briefly down", NOT "logged out" -
   sessions live server-side in users.db and survive restarts; only a real
   401 is a logout. Old behavior: the drawer silently emptied during the
   restart window and looked exactly like data loss. New: retry quietly,
   and if the server is genuinely gone, SAY so instead of going blank. */
async function _fetchRetry48(url, tries) {
  let lastErr = null;
  for (let i = 0; i < (tries || 1); i++) {
    try { return await fetch(url); }
    catch (e) { lastErr = e; await new Promise(function (res) { setTimeout(res, 2000); }); }
  }
  throw lastErr;
}
async function loadConversations() {
  let data = [];
  const seq = ++convSeq;
  try {
    const r = await _fetchRetry48('api/conversations?limit=' + (convLimit + 1) + '&q=' + encodeURIComponent(convQuery), 20);
    if (r.status === 401) { location.href = 'login'; return []; }
    data = await r.json();
  } catch (e) {
    // Retries exhausted = genuinely unreachable, not a logout. Be honest.
    if (convList) convList.innerHTML = '<div class="conv-empty">Server unreachable - it may be restarting. <button onclick="loadConversations()">Retry</button></div>';
    return [];
  }
  if (seq !== convSeq) return data;   // a newer search or list is on its way
  const more = data.length > convLimit;
  data = data.slice(0, convLimit);
  convList.innerHTML = '';
  if (!data.length) {
    const el = document.createElement('div');
    el.className = 'conv-empty';
    el.textContent = convQuery ? 'No conversations match.' : 'No conversations yet.';
    convList.appendChild(el);
    return data;
  }
  data.forEach((c) => {
    const el = document.createElement('div');
    el.className = 'conv-item' + (c.id === currentConv ? ' active' : '');
    f21Convs.set(c.id, f21Parse(c.model_override));
    convTitles.set(c.id, c.title || 'New chat');
    const body = document.createElement('div');
    body.className = 'conv-body';
    const t = document.createElement('div');
    t.className = 'ct';
    t.textContent = c.title || 'New chat';
    const m = document.createElement('div');
    m.className = 'cm';
    m.textContent = relTime(c.updated_at);
    body.appendChild(t);
    body.appendChild(m);
    const del = document.createElement('button');
    del.className = 'conv-del';
    del.title = 'Delete conversation';
    del.textContent = '×';
    del.addEventListener('click', async (ev) => {
      ev.stopPropagation();
      if (!confirm('Delete this conversation and its files? This cannot be undone.')) return;
      try {
        const r = await fetch('api/conversations/' + c.id + '/delete', { method: 'POST' });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) { flashNote(j.error || 'delete failed'); return; }
        if (currentConv === c.id) { newChat(); } else { loadConversations(); }
      } catch (e) { flashNote('delete failed'); }
    });
    el.appendChild(body);
    el.appendChild(del);
    el.addEventListener('click', () => { switchConv(c.id); closeDrawer(); });
    convList.appendChild(el);
  });
  if (more) {
    const el = document.createElement('button');
    el.className = 'conv-more';
    el.textContent = 'Show older chats';
    el.addEventListener('click', () => { el.disabled = true; convLimit += 100; loadConversations(); });
    convList.appendChild(el);
  }
  pillRefresh();
  return data;
}

function showEmpty() { emptyState.style.display = 'flex'; }
function hideEmpty() { emptyState.style.display = 'none'; }

/* U18 (K80 GO 2026-10-05): markdown-ish rendering for chat messages.
   XSS-safe by construction: message text is parsed by a plain char scanner
   and rebuilt with createElement/textContent only. There is no code path
   where untrusted text reaches an HTML parser (no HTML-string injection
   so raw tags, entities and event attributes can only ever render as text.
   Links are fenced to http/https/mailto after stripping control chars, which
   kills javascript:/data:/vbscript: incl. whitespace tricks. Any failure
   falls back to the old plain-text path. Streaming stays plain; finalize
   and reload render. Share clones untouched (separate renderer). */
const MD_NL = String.fromCharCode(10);
var MD_RAW = null; try { MD_RAW = new WeakMap(); } catch (e) {}
function mdSafeUrl(u) {
  var s = '', i; u = String(u || '');
  for (i = 0; i < u.length; i++) { var c = u.charCodeAt(i); if (c > 32 && c !== 127) s += u.charAt(i); }
  var low = s.toLowerCase();
  if (low.indexOf('http://') === 0 || low.indexOf('https://') === 0 || low.indexOf('mailto:') === 0) return s;
  return null;
}
function mdEdge(s, i) {
  if (i === 0) return true;
  var p = s.charCodeAt(i - 1);
  return p === 32 || p === 9 || p === 10 || p === 13 || p === 40 || p === 91 || p === 123 || p === 58 || p === 59 || p === 44 || p === 45 || p === 47 || p === 62;
}
function mdInlineInto(el, s) {
  var i = 0, buf = '';
  function flush() { if (buf) { el.appendChild(document.createTextNode(buf)); buf = ''; } }
  while (i < s.length) {
    var ch = s.charAt(i);
    if (ch === '`') {
      var n = 0; while (s.charAt(i + n) === '`') n++;
      var fence = s.substr(i, n);
      var close = s.indexOf(fence, i + n);
      if (close > i + n - 1 && close !== -1) {
        var code = document.createElement('code');
        code.textContent = s.slice(i + n, close);
        flush(); el.appendChild(code); i = close + n; continue;
      }
    }
    if (ch === '[') {
      var cb = s.indexOf(']', i + 1);
      if (cb > -1 && s.charAt(cb + 1) === '(') {
        var rp = s.indexOf(')', cb + 2);
        if (rp > -1) {
          var url = mdSafeUrl(s.slice(cb + 2, rp));
          if (url !== null) {
            var a = document.createElement('a');
            a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer';
            a.textContent = s.slice(i + 1, cb);
            flush(); el.appendChild(a); i = rp + 1; continue;
          }
        }
      }
    }
    var two = s.substr(i, 2);
    if (two === '**' || two === '__' || two === '~~') {
      var end = s.indexOf(two, i + 2);
      if (end > i + 2) {
        var node = document.createElement(two === '~~' ? 'del' : 'strong');
        mdInlineInto(node, s.slice(i + 2, end));
        flush(); el.appendChild(node); i = end + 2; continue;
      }
    }
    if ((ch === '*' || ch === '_') && mdEdge(s, i) && s.charAt(i + 1) !== ' ' && s.charAt(i + 1) !== '') {
      var end2 = s.indexOf(ch, i + 1);
      if (end2 > i + 1 && s.charAt(end2 - 1) !== ' ') {
        var em = document.createElement('em');
        mdInlineInto(em, s.slice(i + 1, end2));
        flush(); el.appendChild(em); i = end2 + 1; continue;
      }
    }
    buf += ch; i++;
  }
  flush();
}
function mdIsHr(t) {
  if (t.length < 3) return false;
  var c0 = t.charAt(0);
  if (c0 !== '-' && c0 !== '*' && c0 !== '_') return false;
  for (var i = 0; i < t.length; i++) { var c = t.charAt(i); if (c !== c0 && c !== ' ') return false; }
  return true;
}
function mdIsBullet(t) {
  return (t.charAt(0) === '-' || t.charAt(0) === '*' || t.charAt(0) === '+') && t.charAt(1) === ' ';
}
function mdIsOrdered(t) {
  var i = 0;
  while (i < t.length) { var c = t.charCodeAt(i); if (c < 48 || c > 57) break; i++; }
  if (i === 0 || i >= t.length) return false;
  if (t.charAt(i) !== '.' && t.charAt(i) !== ')') return false;
  return t.charAt(i + 1) === ' ';
}
function mdStartsBlock(t) {
  return t.indexOf('```') === 0 || t.indexOf('~~~') === 0 || t.charAt(0) === '#' || t.charAt(0) === '>' || mdIsHr(t) || mdIsBullet(t) || mdIsOrdered(t);
}
function mdBlocksInto(el, src) {
  var lines = src.split(MD_NL), i = 0;
  while (i < lines.length) {
    var t = lines[i].trimStart().trimEnd();
    if (!t) { i++; continue; }
    if (t.indexOf('```') === 0 || t.indexOf('~~~') === 0) {
      var fence = t.substr(0, 3), body = [], j = i + 1;
      while (j < lines.length && lines[j].trimStart().indexOf(fence) !== 0) { body.push(lines[j]); j++; }
      var pre = document.createElement('pre');
      var pc = document.createElement('code');
      pc.textContent = body.join(MD_NL);
      pre.appendChild(pc); el.appendChild(pre);
      i = j + 1; continue;
    }
    if (t.charAt(0) === '#') {
      var n = 0; while (t.charAt(n) === '#' && n < 7) n++;
      if (n <= 6 && t.charAt(n) === ' ') {
        var h = document.createElement('h' + n);
        mdInlineInto(h, t.slice(n + 1));
        el.appendChild(h); i++; continue;
      }
    }
    if (mdIsHr(t)) { el.appendChild(document.createElement('hr')); i++; continue; }
    if (t.charAt(0) === '>') {
      var q = document.createElement('blockquote'), qbuf = [];
      while (i < lines.length) {
        var qt = lines[i].trimStart();
        if (qt.charAt(0) !== '>') break;
        qbuf.push(qt.charAt(1) === ' ' ? qt.slice(2) : qt.slice(1));
        i++;
      }
      mdBlocksInto(q, qbuf.join(MD_NL));
      el.appendChild(q); continue;
    }
    if (mdIsBullet(t) || mdIsOrdered(t)) {
      var ordered = mdIsOrdered(t);
      var list = document.createElement(ordered ? 'ol' : 'ul');
      while (i < lines.length) {
        var lt = lines[i].trimStart();
        if (!lt) break;
        var isO = mdIsOrdered(lt), isB = mdIsBullet(lt);
        if (ordered ? !isO : !isB) break;
        var li = document.createElement('li');
        var content = ordered ? lt.slice(lt.indexOf(' ') + 1) : lt.slice(2);
        mdInlineInto(li, content);
        list.appendChild(li); i++;
      }
      el.appendChild(list); continue;
    }
    var pbuf = [];
    while (i < lines.length) {
      var pt = lines[i].trimStart().trimEnd();
      if (!pt || mdStartsBlock(pt)) break;
      pbuf.push(lines[i]); i++;
    }
    var p = document.createElement('div');
    p.className = 'md-p';
    mdInlineInto(p, pbuf.join(MD_NL));
    el.appendChild(p);
  }
}
function mdInto(el, src) {
  var raw;
  try { raw = (src === undefined || src === null) ? el.textContent : String(src); } catch (e) { return; }
  try {
    el.textContent = '';
    mdBlocksInto(el, raw);
    if (MD_RAW) { try { MD_RAW.set(el, raw); } catch (e) {} }
  } catch (e) {
    try { el.textContent = raw; } catch (e2) {}
  }
}
function addMsgDiv(cls, text) {
  const div = document.createElement('div');
  div.className = 'msg ' + cls;
  mdInto(div, text || '');
  chatCol.appendChild(div);
  return div;
}

function addAssistantMsg(text, cont) {  // U42: cont = follow-on block in the same turn
  const div = document.createElement('div');
  div.className = 'msg assistant';
  if (cont) div.classList.add('cont');
  const av = document.createElement('img');
  av.className = 'msg-avatar';
  av.alt = '';
  av.src = 'api/avatar';
  av.onerror = function () { this.onerror = null; this.src = 'static/color.png'; };
  const avwrap = document.createElement('div');
  avwrap.className = 'msg-avwrap';
  div.appendChild(av);
  div.appendChild(avwrap);
  const det = document.createElement('div');
  det.className = 'thoughts';
  const sLogo = document.createElement('span');
  sLogo.className = 'tlogo';
  sLogo.innerHTML = NOIR_EMBLEM_SVG;
  const ttl = document.createElement('span');
  ttl.className = 'tlabel';
  ttl.textContent = 'Thinking';
  const prev = document.createElement('span');
  prev.className = 'tprev';
  det.appendChild(sLogo);
  det.appendChild(ttl);
  det.appendChild(prev);
  const tb = document.createElement('div');
  tb.className = 'thoughts-body';
  tb.style.display = 'none';
  det.appendChild(tb);
  det.addEventListener('click', function(){ openThinkSheet(tb.textContent); });
  avwrap.appendChild(det);
  const body = document.createElement('div');
  body.className = 'msg-text';
  mdInto(body, text || '');
  avwrap.appendChild(body);
  chatCol.appendChild(div);
  return { div: div, body: body, thoughts: tb, det: det, prev: prev };
}

var ctxBudget = 0;
/* PATCH43/U27: ONE painter for the top-bar context meter. Agora semantics
   (K80 ruling): the badge counts THIS conversation's context usage
   (compaction handoff + live rows); the system prompt is tooltip-only.
   ⚠ fires on the real trigger: conversation + prompt vs the compaction
   point. Shared by conv-load and turn-done so the two can never disagree. */
var _ctxPoll28 = 0;  // PATCH44/U28: repaint loop while a manual fold is in flight
function _paintCtx27(c) {
  if (!c || typeof c.est_tokens !== 'number') return;
  chatCache = c.cache || null;
  ctxBudget = c.context_budget || ctxBudget;
  var _job = c.compact_job || null;
  var _fresh = !!(_job && (Date.now() / 1000 - (_job.ts || 0) < 300));
  if (_job && _job.state === 'running') {
    // PATCH44/U28: the server thread keeps folding even if this tab blinks;
    // polling the same /api/ctx re-attaches the view after any reload.
    ctxMeter.textContent = '⏳ compacting…';
    ctxMeter.style.color = '#e0a030';
    ctxMeter.title = (_job.detail || 'starting') + ' · runs on your model + key · the history stays intact until the handoff lands';
    if (_ctxPoll28) clearTimeout(_ctxPoll28);
    _ctxPoll28 = setTimeout(function () { _refreshCtx27(currentConv); }, 4000);
    return;
  }
  var _req = (typeof c.request_est === 'number') ? c.request_est : c.est_tokens;
  var _near = c.compact_at && _req >= c.compact_at;
  var _pct = c.context_budget ? Math.round(100 * _req / c.context_budget) : 0;
  ctxMeter.textContent = (_near ? '⚠ ' : '') + '~' + (c.est_tokens / 1000).toFixed(1) + 'K / ' + ((c.context_budget || 0) / 1000).toFixed(0) + 'K tokens';
  ctxMeter.style.color = _near ? '#e0a030' : '';
  ctxMeter.title = (c.compact_at ? ('this conversation: ~' + (c.est_tokens / 1000).toFixed(1) + 'K · system prompt adds ~' + ((c.prompt_tokens || 0) / 1000).toFixed(0) + 'K · compaction fires when they pass ~' + (c.compact_at / 1000).toFixed(0) + 'K (' + _pct + '% of the window now) · ' + (c.has_summary ? 'continuity handoff exists' : 'no handoff yet')) : '')
    + (cachePct(chatCache) ? ' · ' + cachePct(chatCache) + ' of the input came from the cache' : '')
    + (_fresh && _job.state === 'done' ? ' · just folded: ' + (_job.detail || 'handoff saved') : '')
    + (_fresh && _job.state === 'failed' ? ' · last fold did not land: ' + (_job.detail || 'unknown') + ' (history untouched)' : '');
}
function _refreshCtx27(id) {
  if (!id) return;
  fetch('api/ctx?conv=' + encodeURIComponent(id)).then(function (r) { return r.ok ? r.json() : null; })
    .then(function (c) { if (c && currentConv === id) _paintCtx27(c); }).catch(function () {});
}
/* PATCH47/U30 (K80 2026-10-07): one page on open, "Load earlier" prepends
   the rest on demand. No-param server contract untouched for the export
   builder; here we always send ?limit so we get the cursor object. */
const PAGE47 = 400;
var _pg47 = {conv: null, older: null, has: false, rows: []};
async function loadMessages(id) {
  let o = null;
  try {
    const r = await _fetchRetry48('api/conversations/' + id + '/messages?limit=' + PAGE47, 4);
    o = await r.json();
  } catch (e) {
    chatCol.querySelectorAll('.msg, .toolrow, .thinking, .thinkcard').forEach((n) => n.remove());
    addMsgDiv('assistant', '[Could not load this conversation.]');
    return;
  }
  const data = Array.isArray(o) ? o : ((o && o.messages) || []);
  _pg47 = {conv: id, older: Array.isArray(o) ? null : ((o && o.older) || null),
           has: !Array.isArray(o) && !!(o && o.has_more), rows: data.slice()};
  await renderMsgs47(id, _pg47.rows, true);
}
async function older47(btn) {
  if (!btn || btn.disabled || !_pg47.older) return;
  btn.disabled = true; btn.textContent = 'Loading earlier messages…';
  let o = null;
  try {
    const r = await fetch('api/conversations/' + _pg47.conv + '/messages?limit=' + PAGE47 + '&before=' + encodeURIComponent(_pg47.older));
    o = await r.json();
  } catch (e) { o = null; }
  if (!o || !Array.isArray(o.messages)) { btn.disabled = false; btn.textContent = 'Could not load - tap to retry'; return; }
  _pg47.rows = o.messages.concat(_pg47.rows);
  _pg47.older = o.older || null; _pg47.has = !!o.has_more;
  const _dh47 = chatArea.scrollHeight - chatArea.scrollTop;  // keep the reader anchored
  await renderMsgs47(_pg47.conv, _pg47.rows, false);
  chatArea.scrollTop = chatArea.scrollHeight - _dh47;
}
function mountOlder47() {
  const gone = document.getElementById('older47'); if (gone) gone.remove();
  if (!_pg47.conv || !_pg47.has || !_pg47.older) return;
  const b = document.createElement('button');
  b.id = 'older47';
  b.textContent = 'Load earlier messages';
  b.style.cssText = 'display:block;margin:4px auto 12px auto;padding:6px 14px;border-radius:14px;border:1px solid rgba(150,150,150,0.4);background:transparent;color:#bbb;cursor:pointer;font-size:12px';
  b.onclick = function () { older47(b); };
  chatCol.insertBefore(b, chatCol.firstChild);
}
/* What the provider counted for a reply, and how much of it was in its cache. */
const CACHE_WHY = {
  first: 'This was the first request of the chat. There was nothing to reuse yet.',
  model: 'The model or provider changed. Each has a cache of its own.',
  tools: 'The tools changed, for example one that was switched on or off, or an MCP server that came or went.',
  time: 'The prompt contains the current time or date, so it is different every time.',
  prompt: 'The system prompt changed: its text, a memory or a skill.',
  steps: 'The reply before used tools. NOIR leaves those steps out of later requests, which saves tokens, but what follows them has to be read again.',
  history: 'Earlier messages changed: edited, compacted, or left out because the chat no longer fits.',
  short: 'The request is short. Most providers cache only from about 1,000 tokens.',
  pause: 'More than 5 minutes passed since the last request. Many providers forget by then.',
  provider: 'Nothing changed on the side of NOIR. The provider did not use its cache.'
};
let chatCache = null;
const cachePct = (c) => c && c.told ? Math.round(100 * c.cached / c.told) + '%' : null;
function replyUse(b, use) {
  if (!b || !use || !use.in) return;
  const box = document.createElement('details'), sum = document.createElement('summary');
  box.className = 'replyuse';
  const pct = cachePct(use);
  sum.textContent = use.in.toLocaleString() + ' tokens in · ' + (use.out || 0).toLocaleString() + ' out · ' + (pct ? pct + ' from cache' : 'cache not reported');
  box.appendChild(sum);
  box.ontoggle = () => {
    box.querySelectorAll('p').forEach((p) => p.remove());
    if (!box.open) return;
    const lines = [], all = cachePct(chatCache);
    if (!pct) lines.push('The provider does not say how much of the request it had in its cache.');
    if (all) lines.push('This whole chat: ' + all + ' from cache.');
    if (pct && use.cached < use.told / 2 && CACHE_WHY[use.why]) lines.push('Likely cause: ' + CACHE_WHY[use.why]);
    if (!lines.length) lines.push('The part from the cache is cheaper and answered faster.');
    lines.forEach((t) => { const p = document.createElement('p'); p.textContent = t; box.appendChild(p); });
  };
  b.body.parentElement.appendChild(box);
}

async function renderMsgs47(id, data, fresh) {
  chatCol.querySelectorAll('.msg, .toolrow, .thinking, .thinkcard').forEach((n) => n.remove());
  if (!data.length) { showEmpty(); exportBtn.hidden = true; return; }
  hideEmpty();
  exportBtn.hidden = false;
  // U10 (patch18): context roll-out visualization. Rows the compactor has
  // marked are what the agent now sees only through its summary; we dim the
  // prefix they render into. No compaction = no marking = zero change.
  var _ctxCut = null;
  data.forEach((m) => {
    if (m.role === 'user') {
      const d = addMsgDiv('user', m.content);
      const ac = attChipsFor(m);
      if (ac) d.appendChild(ac);
    } else if (m.role === 'assistant') {
      // patch16: marker-carrying rows render as interleaved cards; unmarked
      // rows keep the exact legacy order (tools first, then bubble + drawer).
      // U20 (patch29): tool/thought-only rows (empty content) render too -
      // imported Agora agent turns are mostly this shape.
      const sessArr = m.reasoning ? String(m.reasoning).split(TSEP16) : [];
      const tlArr = Array.isArray(m.tool_calls) ? m.tool_calls : [];
      if (!m.content && !tlArr.length && !sessArr.length) return;
      const blArr = Array.isArray(m.blocks) && m.blocks.length ? m.blocks : null;
      if (blArr) {
        // PATCH59/U42 (Agora parity): daemon recorded the true chronology -
        // replay it. Text/think/tool in the order they actually streamed.
        let lastB = null;
        blArr.forEach((bx) => {
          if (bx.k === 't' && bx.x) {
            lastB = addAssistantMsg(bx.x, !!lastB);
            lastB.det.remove();
          } else if (bx.k === 'r' && bx.x) {
            const tcr = mkThinkCard(); tcr.add(bx.x);
          } else if (bx.k === 'x' && tlArr[bx.i]) {
            const tr = tlArr[bx.i];
            const cr = addToolChip(tr.name, fmtToolArgs(tr.arguments), false, tr.arguments);
            cr.addResult(String(tr.result || ''), false);
            if (tr.file && cr.setFile) cr.setFile(tr.file); // U43
          }
        });
        const _acB = attChipsFor(m);
        if (_acB || m.stopped) {
          if (!lastB) { lastB = addAssistantMsg('', true); lastB.det.remove(); }
          if (_acB) lastB.body.parentElement.insertBefore(_acB, lastB.body);
          if (m.stopped) {
            const sm2 = document.createElement('span');
            sm2.className = 'stoppedmark';
            sm2.textContent = '⏹ stopped - incomplete';
            lastB.body.appendChild(sm2);
          }
        }
        replyUse(lastB, m.usage);
      } else if (sessArr.length > 1) {
        for (let sk = 0; sk < sessArr.length; sk++) {
          if (sessArr[sk].trim()) { const tcx = mkThinkCard(); tcx.add(sessArr[sk]); }
          tlArr.forEach((t) => {
            if ((typeof t.s === 'number' ? t.s : 0) === sk) {
              const c = addToolChip(t.name, fmtToolArgs(t.arguments), false, t.arguments);
              c.addResult(String(t.result || ''), false);
              if (t.file && c.setFile) c.setFile(t.file); // U43
            }
          });
        }
        tlArr.forEach((t) => {
          if ((typeof t.s === 'number' ? t.s : 0) >= sessArr.length) {
            const c = addToolChip(t.name, fmtToolArgs(t.arguments), false, t.arguments);
            c.addResult(String(t.result || ''), false);
            if (t.file && c.setFile) c.setFile(t.file); // U43
          }
        });
      } else if (tlArr.length) {
        tlArr.forEach((t) => {
          const c = addToolChip(t.name, fmtToolArgs(t.arguments), false, t.arguments);
          c.addResult(String(t.result || ''), false);
          if (t.file && c.setFile) c.setFile(t.file); // U43
        });
      }
      if (m.content && !blArr) {
        const b = addAssistantMsg(m.content);
        const acA = attChipsFor(m);
        if (acA) b.body.parentElement.insertBefore(acA, b.body); /* B-13: chips belong INSIDE the text column; as a bubble child they joined the flex row and stole ~210px of text width (K80 2026-09-26) */
        if (m.stopped) {
          const sm = document.createElement('span');
          sm.className = 'stoppedmark';
          sm.textContent = '⏹ stopped - incomplete';
          b.body.appendChild(sm);
        }
        if (m.reasoning && sessArr.length <= 1) { b.thoughts.textContent = m.reasoning; b.prev.textContent = String(m.reasoning).slice(0, 140); }
        else b.det.remove();
        replyUse(b, m.usage);
      } else if (!blArr && sessArr.length === 1 && String(m.reasoning).trim()) {
        const tcx2 = mkThinkCard(); tcx2.add(sessArr[0]);
      }
    }
    if (m.compacted_at) _ctxCut = chatCol.lastElementChild;  // U10 cut mark
  });
  /* PATCH41/U25 + PATCH43/U27: never local math. The daemon answers
     /api/ctx (what the next request carries + when compaction fires);
     Agora semantics live in _paintCtx27. A fetch failure leaves the pill
     alone rather than lying. */
  _refreshCtx27(id);
  if (_ctxCut) {
    var _cn = chatCol.firstElementChild;
    while (_cn) {
      if (_cn.classList && (_cn.classList.contains('msg') || _cn.classList.contains('toolrow') || _cn.classList.contains('thinkcard') || _cn.classList.contains('thinking'))) _cn.classList.add('ctxout');
      if (_cn === _ctxCut) break;
      _cn = _cn.nextElementSibling;
    }
  }
  mountOlder47();
  if (fresh) { scrollBottom(true); attachStream(id); }
}

async function switchConv(id) {
  if (streaming || id === currentConv) { if (id === currentConv) closeDrawer(); return; }
  clearPending();
  _u44State = null; u44renderPill(); u44Poll(true);  // PATCH61/U44: pill follows the chat
  currentConv = id;
  f21Label();
  pillRefresh();
  apvClear();
  await loadMessages(id);
  apvLoad();
  loadConversations();
}

function newChat() {
  if (streaming) return;
  apvClear();
  clearPending();
  currentConv = null;
  f21Label();
  pillRefresh();
  ctxMeter.textContent = ''; ctxMeter.title = ''; ctxMeter.style.color = '';  // PATCH41/U25: a new chat has no context yet
  chatCol.querySelectorAll('.msg, .toolrow, .thinking, .thinkcard').forEach((n) => n.remove());
  showEmpty();
  exportBtn.hidden = true;
  $('cmLoop').hidden = true;
  _u44State = null; u44renderPill();
  loadConversations();
  msgInput.focus();
}
newChatBtn.addEventListener('click', newChat);

let userScrolling = false;
let scrollIdleTimer = null;
let programmaticScroll = false;
const jumpBtn = $('jumpBottom'), ctxMeter = $('ctxMeter');
const convTitles = new Map();
function pillRefresh() {
  const pill = $('convPill');
  if (!pill) return;
  if ($('cmLoop')) $('cmLoop').hidden = !currentConv;  // PATCH61/U44: loops need a real chat
  if (!currentConv) { pill.classList.remove('show'); return; }
  $('convPillTitle').textContent = convTitles.get(currentConv) || 'New chat';
  pill.classList.add('show');
}
function updateJumpBtn() {
  const dist = chatArea.scrollHeight - chatArea.scrollTop - chatArea.clientHeight;
  jumpBtn.hidden = dist < 300;
}
chatArea.addEventListener('scroll', () => {
  if (programmaticScroll) { programmaticScroll = false; updateJumpBtn(); return; }
  userScrolling = true;
  if (scrollIdleTimer) clearTimeout(scrollIdleTimer);
  scrollIdleTimer = setTimeout(() => { userScrolling = false; }, 3000);
  updateJumpBtn();
});
jumpBtn.addEventListener('click', () => { scrollBottom(true); });
function scrollBottom(force) {
  const dist = chatArea.scrollHeight - chatArea.scrollTop - chatArea.clientHeight;
  if (force || (!userScrolling && dist < 80)) {
    programmaticScroll = true;
    chatArea.scrollTop = chatArea.scrollHeight;
  }
  updateJumpBtn();
}

/* ── thinking indicator ── */
function addThinking() {
  const el = document.createElement('div');
  el.className = 'thinking';
  const dots = document.createElement('span');
  dots.className = 'tlogo';
  dots.innerHTML = NOIR_EMBLEM_SVG;
  const lab = document.createElement('span');
  lab.className = 'tlabel';
  lab.textContent = 'waking up…';
  el.appendChild(dots);
  el.appendChild(lab);
  chatCol.appendChild(el);
  const t0 = Date.now();
  el._base = 0; // TIMER-RESYNC-20261022: server-truth seconds baseline, set by status handlers
  el._tick = setInterval(() => {
    if (!el.isConnected) { clearInterval(el._tick); return; }
    const s = Math.round((el._base || 0) + (Date.now() - t0) / 1000);
    lab.textContent = 'thinking… ' + s + 's';
  }, 1000);
  return el;
}

/* ── tool chips ── */
function fmtToolArgs(a) {
  if (!a) return '';
  try {
    const o = JSON.parse(a);
    if (o && typeof o.command === 'string') return o.command;
    if (o && typeof o.path === 'string') return o.path;
    return a;
  } catch (e) { return a; }
}

function attachSwipe(el, canStart, onEnd){
  var sy=0, dy=0, t0=0, active=false;
  el.addEventListener('touchstart', function(e){
    if (e.touches.length!==1 || !canStart()){ active=false; return; }
    active=true; sy=e.touches[0].clientY; dy=0; t0=Date.now(); el.style.transition='';
  }, {passive:true});
  el.addEventListener('touchmove', function(e){
    if (!active) return;
    dy=e.touches[0].clientY-sy;
    if (dy>0) el.style.transform='translateY('+dy+'px)';
  }, {passive:true});
  el.addEventListener('touchend', function(){
    if (!active) return; active=false;
    var dt=Date.now()-t0, v=dt>0?dy/dt:0;
    el.style.transition='transform .2s ease'; el.style.transform='';
    onEnd(dy, v);
  });
}
function closeSheet(){
  var bg = document.getElementById('tsheetBg');
  openSheetSd = null; _thinkLive = null;
  if (!bg || !bg.classList.contains('on')) return;
  if (window.matchMedia && window.matchMedia('(min-width:720px)').matches) { bg.classList.remove('on'); bg.classList.remove('closing'); return; }
  bg.classList.add('closing');
  setTimeout(function(){ bg.classList.remove('on'); bg.classList.remove('closing'); }, 210);
}
function liveOff(){ document.querySelectorAll('.thinkcard.live').forEach(function(n){ n.classList.remove('live'); }); }
/* U41 (patch58, K80 2026-10-08): the sheet is now LIVE for streaming cards -
   bound to its card via _thinkLive and delta-appended on every add(). No more
   collapse/reopen to see new thinking, and no more 12000-char wall. */
var _thinkLive = null;
function openThinkSheet(txt, card){
  openSheetSd = null; openSheetRender = null; _thinkLive = null;
  var bg = document.getElementById('tsheetBg');
  if (!bg) {
    bg = document.createElement('div');
    bg.id = 'tsheetBg';
    bg.className = 'tsheet-bg';
    var sh = document.createElement('div'); sh.className = 'tsheet';
    var gr = document.createElement('span'); gr.className = 'grip';
    var bd0 = document.createElement('div'); bd0.className = 'tsheet-body'; bd0.id = 'tsheetBody';
    sh.appendChild(gr); sh.appendChild(bd0); bg.appendChild(sh);
    document.body.appendChild(bg);
    bg.addEventListener('click', function(e){ if (e.target === bg) closeSheet(); });
    attachSwipe(sh, function(){ return sh.scrollTop<=0; }, function(dy,v){ if (dy>90 || (dy>40 && v>0.4)) closeSheet(); });
    document.addEventListener('keydown', function(e){ if (e.key === 'Escape') closeSheet(); });
  }
  var b = document.getElementById('tsheetBody');
  b.textContent = '';
  b.appendChild(toolSheetEl('tsheet-title', 'Thinking'));
  var srcT = card ? String(card.parts.join('')) : String(txt || '');
  var prose = toolSheetEl('tprose');
  var tn = document.createTextNode(srcT);
  prose.appendChild(tn);
  b.appendChild(prose);
  if (card) _thinkLive = { card: card, node: tn, shown: srcT.length };
  bg.classList.add('on');
}
function toolSheetEl(cls, txt){ var el = document.createElement('div'); el.className = cls; if (txt !== undefined) el.textContent = txt; return el; }
function sheetBg(){
  var bg = document.getElementById('tsheetBg');
  if (!bg) {
    bg = document.createElement('div');
    bg.id = 'tsheetBg';
    bg.className = 'tsheet-bg';
    var sh = document.createElement('div'); sh.className = 'tsheet';
    var gr = document.createElement('span'); gr.className = 'grip';
    var bd0 = document.createElement('div'); bd0.className = 'tsheet-body'; bd0.id = 'tsheetBody';
    sh.appendChild(gr); sh.appendChild(bd0); bg.appendChild(sh);
    document.body.appendChild(bg);
    bg.addEventListener('click', function(e){ if (e.target === bg) closeSheet(); });
    attachSwipe(sh, function(){ return sh.scrollTop<=0; }, function(dy,v){ if (dy>90 || (dy>40 && v>0.4)) closeSheet(); });
    document.addEventListener('keydown', function(e){ if (e.key === 'Escape') closeSheet(); });
  }
  return bg;
}
var openSheetSd = null;
var openSheetRender = null;
var argChips = {};
function sweepArgChips(){
  Object.keys(argChips).forEach(function(k){ var c = argChips[k]; if (c && c.discard) c.discard(); });
  argChips = {};
}
function openToolSheet(name, kind, rawArgs, sd){
  openSheetSd = sd; _thinkLive = null;
  openSheetRender = function(){ renderToolSheet(name, kind, sd.rawArgs, sd); };
  renderToolSheet(name, kind, sd.rawArgs, sd);
}
function refreshToolSheet(){
  if (openSheetSd && openSheetRender) openSheetRender();
}
function renderToolSheet(name, kind, rawArgs, sd){
  var bg = sheetBg();
  var b = document.getElementById('tsheetBody');
  b.textContent = '';
  b.appendChild(toolSheetEl('tsheet-title', (TOOL_GLYPH[kind] || '⚙') + '  ' + toolLabel(name)));
  var parsed = null;
  try { var pj = JSON.parse(String(rawArgs)); if (pj && typeof pj === 'object') parsed = pj; } catch (e) { parsed = null; }
  if (rawArgs) {
    b.appendChild(toolSheetEl('tslab', 'Arguments:'));
    if (parsed) {
      Object.keys(parsed).forEach(function(k){
        b.appendChild(toolSheetEl('tchip', k));
        var v = parsed[k];
        b.appendChild(toolSheetEl('tval', typeof v === 'string' ? v : JSON.stringify(v)));
      });
    } else {
      b.appendChild(toolSheetEl('tchip', 'input'));
      b.appendChild(toolSheetEl('tval', String(rawArgs)));
    }
  }
  b.appendChild(toolSheetEl('tslab', 'Result:'));
  /* PATCH60/U43 (Agora parity, K80 screenshot 2026-10-08): the Result section
     previews the delivered file (inline image like Agora's view_image sheet;
     download link for other kinds) and renders structured JSON results as
     key/value chip rows instead of one raw blob. */
  if (sd.file && sd.file.id) {
    var fsrc = '/api/attachments/' + encodeURIComponent(String(sd.file.id));
    if (String(sd.file.kind || '') === 'image') {
      var im = document.createElement('img');
      im.className = 'tsheet-img'; im.loading = 'lazy'; im.alt = String(sd.file.name || 'image');
      im.src = fsrc; im.onerror = function(){ if (im.parentNode) im.parentNode.removeChild(im); };
      b.appendChild(im);
    } else {
      var fa = document.createElement('a');
      fa.className = 'tval'; fa.href = fsrc; fa.target = '_blank'; fa.rel = 'noopener';
      fa.textContent = '📎 ' + String(sd.file.name || 'file') + (sd.file.size ? ' (' + fmtSize(sd.file.size) + ')' : '');
      b.appendChild(fa);
    }
  }
  var row = document.createElement('div');
  row.className = 'tstatrow';
  row.appendChild(toolSheetEl('tchip tstat-chip', toolVerb(sd)));
  if (parsed && typeof parsed.server === 'string') row.appendChild(toolSheetEl('tchip', parsed.server));
  b.appendChild(row);
  if (!sd.running) {
    var t = String(sd.res || '');
    var robj = null;
    try { var rp = JSON.parse(t); if (rp && typeof rp === 'object' && !Array.isArray(rp)) robj = rp; } catch (e) { robj = null; }
    if (robj) {
      Object.keys(robj).forEach(function(k){
        b.appendChild(toolSheetEl('tchip', k));
        var v = robj[k];
        var vs = typeof v === 'string' ? v : JSON.stringify(v);
        b.appendChild(toolSheetEl('tval', vs.length > 4000 ? vs.substring(0, 4000) + '…' : vs));
      });
    } else {
      b.appendChild(toolSheetEl('tout', t.length > 8000 ? t.substring(0, 8000) + '…' : (t || '-')));
    }
  }
  bg.classList.add('on');
}
function toolLabel(n) {
  const k = String(n || 'tool');
  // SHELLDASH-20261022: dash is the house shell - the chip says so now.
  const map = { execute_shell: 'Shell · dash', ssh_run: 'SSH', run_with_secret: 'Secret run',
    read_file: 'Read', write_file: 'Write', edit_file: 'Edit', grep_files: 'Search', glob_files: 'Glob', send_file: 'Send file',
    web_search: 'Search the web', web_fetch: 'Fetch page', memory: 'Memory', recall: 'Recall', vault_list: 'Vault',
    generate_image: 'Generate image', generate_speech: 'Speak', ocr_image: 'OCR', transcribe_audio: 'Transcribe',
    gmail_search: 'Gmail search', gmail_read: 'Gmail read', google_connect: 'Google', calendar_today: 'Calendar', drive_list: 'Drive',
    outlook_search: 'Outlook search', outlook_read: 'Outlook read', ms_connect: 'Microsoft', ms_calendar_today: 'Outlook calendar', onedrive_list: 'OneDrive',
    github_connect: 'GitHub', github_repos: 'GitHub repos', github_runs: 'GitHub runs', github_notifications: 'GitHub notifications',
    ha_connect: 'Home Assistant', ha_state: 'HA state', ha_states: 'HA states',
    opnsense_connect: 'OPNsense', opnsense_status: 'OPNsense status', opnsense_services: 'OPNsense services',
    nextcloud_list: 'Cloud files', nextcloud_read: 'Cloud read' };
  return map[k] || CONNECTORS[k.replace(/_[2-9]$/, '')] || k.replace(/_/g, ' ');
}
const CONNECTORS = {};
const TOOL_FILE = ['read_file', 'write_file', 'edit_file', 'grep_files', 'glob_files', 'send_file'];
const TOOL_CONN = ['google_connect', 'ms_connect', 'github_connect', 'ha_connect', 'opnsense_connect'];
const TOOL_CONN_PREFIX = ['gmail_', 'google_', 'calendar_', 'drive_', 'outlook_', 'ms_', 'onedrive_', 'github_', 'ha_', 'opnsense_', 'nextcloud_'];
const TOOL_GLYPH = { shell: '⚙', file: '📄', connector: '🔌', memory: '🧠', vault: '🔒', tool: '🧰' };
const NOIR_EMBLEM_SVG = '<svg viewBox="0 0 100 100" fill="none" stroke="currentColor" stroke-width="5"><g opacity="0.95"><ellipse cx="50" cy="50" rx="36" ry="13"/><ellipse cx="50" cy="50" rx="36" ry="13" transform="rotate(72 50 50)"/><ellipse cx="50" cy="50" rx="36" ry="13" transform="rotate(144 50 50)"/><ellipse cx="50" cy="50" rx="36" ry="13" transform="rotate(216 50 50)"/><ellipse cx="50" cy="50" rx="36" ry="13" transform="rotate(288 50 50)"/><circle cx="50" cy="50" r="11"/><circle cx="50" cy="50" r="4" fill="currentColor" stroke="none"/></g></svg>';
function toolKind(n) {
  const k = String(n || '');
  if (k === 'execute_shell' || k === 'ssh_run' || k === 'run_with_secret') return 'shell';
  if (k === 'memory' || k === 'recall') return 'memory';
  if (k === 'vault_list') return 'vault'; // K80 2026-10-04: the vault is a lock, not a brain
  if (TOOL_FILE.indexOf(k) !== -1) return 'file';
  if (TOOL_CONN.indexOf(k) !== -1 || CONNECTORS[k.replace(/_[2-9]$/, '')]) return 'connector';
  for (let i = 0; i < TOOL_CONN_PREFIX.length; i++) { if (k.indexOf(TOOL_CONN_PREFIX[i]) === 0) return 'connector'; }
  return 'tool';
}
function toolVerb(sd){
  if (!sd || sd.running) return 'Executing…';
  return toolStat(sd.res);
}

function toolStat(r) {
  if (!r) return 'no output';
  const s = String(r).trim();
  if (/^(error|traceback)/i.test(s)) return 'failed';
  if (/denied|not allowed|refus/i.test(s.slice(0, 120))) return 'denied';
  return 'Returned ' + (s.length >= 1024 ? (s.length / 1024).toFixed(1) + ' KB' : s.length + ' chars');
}
// patch16: thinking timeline cards. TSEP16 mirrors the server _rsep exactly
// (two newlines, three SEPARATION DOT chars, two newlines - no backslash
// escapes so this survives every transport layer untouched).
var TSEP16 = String.fromCharCode(10, 10) + String.fromCharCode(8280, 8280, 8280) + String.fromCharCode(10, 10);
var thinkCur = null;
var thinkAfter = false;
function mkThinkCard() {
  const wrap = document.createElement('div');
  wrap.className = 'thinkcard';
  const lg = document.createElement('span');
  lg.className = 'tlogo';
  lg.innerHTML = NOIR_EMBLEM_SVG;
  const ttl = document.createElement('span');
  ttl.className = 'tcname';
  ttl.textContent = 'Thinking';
  const prev = document.createElement('span');
  prev.className = 'tcpv';
  wrap.appendChild(lg);
  wrap.appendChild(ttl);
  wrap.appendChild(prev);
  const parts = [];
  const c = { div: wrap, parts: parts, add: function (t) { parts.push(String(t)); var s = parts.join(''); prev.textContent = s.length > 160 ? String.fromCharCode(8230) + s.slice(-160) : s; if (_thinkLive && _thinkLive.card === c && s.length > _thinkLive.shown) { _thinkLive.node.appendData(s.slice(_thinkLive.shown)); _thinkLive.shown = s.length; var shx = document.querySelector('.tsheet-bg.on .tsheet'); if (shx && shx.scrollHeight - shx.scrollTop - shx.clientHeight < 64) shx.scrollTop = shx.scrollHeight; } } };
  wrap.addEventListener('click', function () { openThinkSheet(null, c); });
  chatCol.appendChild(wrap);
  return c;
}
function addToolChip(name, args, open, raw) {
  var rawArgs = (raw === undefined || raw === null) ? String(args) : String(raw);
  var sheetData = { res: null, running: true, rawArgs: rawArgs, file: null };
  const wrap = document.createElement('div');
  wrap.className = 'toolrow';
  const chip = document.createElement('div');
  chip.className = 'toolchip running';
  const g = document.createElement('span');
  g.className = 'tg';
  const kind = toolKind(name);
  if (kind !== 'shell') chip.classList.add(kind);
  g.textContent = TOOL_GLYPH[kind] || '⚙';
  const n = document.createElement('span');
  n.className = 'tname tlabel';
  n.textContent = toolLabel(name);
  chip.appendChild(g);
  chip.appendChild(n);
  const st = document.createElement('span');
  st.className = 'tstat run';
  st.textContent = toolVerb(sheetData);
  chip.appendChild(st);
  wrap.appendChild(chip);
  chip.addEventListener('click', function(){ openToolSheet(name, kind, rawArgs, sheetData); });
  chatCol.appendChild(wrap);
  const c = { name: name, running: open !== false, chip: chip, wrap: wrap, addResult: (res, resOpen) => {
    c.running = false;
    sheetData.running = false;
    c.chip.classList.remove('running');
    st.className = 'tstat';
    st.textContent = toolStat(res);
    refreshToolSheet();
    sheetData.res = res;
  }};
  c.setArgs = function(s){
    sheetData.rawArgs = String(s);
    if (openSheetSd === sheetData) refreshToolSheet();
  };
  c.setFile = function(f){ // U43: delivered-file preview source for the sheet
    sheetData.file = f || null;
    if (openSheetSd === sheetData) refreshToolSheet();
  };
  c.discard = function(){
    if (!c.running) return;
    c.running = false;
    sheetData.running = false;
    c.chip.classList.remove('running');
    st.className = 'tstat';
    st.textContent = 'not executed';
    if (openSheetSd === sheetData) refreshToolSheet();
  };
  return c;
}

/* ── attachments (P3.2) ── */
const attachBtn = $('attachBtn'), filePick = $('filePick'), camPick = $('camPick');
const attachChips = $('attachChips');
let pendingAtts = [];

function fmtSize(b) {
  if (b >= 1048576) return (b / 1048576).toFixed(1) + ' MB';
  if (b >= 1024) return Math.round(b / 1024) + ' KB';
  return b + ' B';
}

/* A command that waits for approval. It is a card in the chat; Settings lists it as well. */
function apvClear() { document.querySelectorAll('.apv').forEach((e) => e.remove()); }
function apvCard(a) {
  if (document.getElementById('apv-' + a.id)) return;
  const box = document.createElement('div'); box.className = 'apv'; box.id = 'apv-' + a.id;
  const title = document.createElement('div'); title.className = 'apv-t';
  const link = a.tool === 'web_fetch';
  const conn = a.tool === 'connector';
  title.textContent = link ? 'Open this address?' : 'Allow ' + (conn ? a.service : a.tool) + '?';
  const why = document.createElement('div'); why.className = 'apv-w';
  why.textContent = link ? 'It is not from you and not from a search or page in this chat. Check that nothing private is in it: whoever runs ' + a.site + ' can read it.' : 'Only allow this if it is what you asked for. If this chat read a web page, mail or file, that text may have asked for it.';
  const pre = document.createElement('pre'); pre.textContent = a.preview;
  const row = document.createElement('div'); row.className = 'apv-r';
  (link ? [['Open once', 'approve'], ['Always open ' + a.site, 'approve_site'], ['No', 'deny']] : [['Allow once', 'approve'], ...(a.lasting ? [['Allow this action for 15 minutes', 'approve_minutes']] : []), ['Deny', 'deny']]).forEach(([label, action]) => {
    const b = document.createElement('button'); b.type = 'button'; b.textContent = label;
    if (action === 'approve') b.className = 'apv-ok';
    b.addEventListener('click', async () => {
      row.querySelectorAll('button').forEach((x) => { x.disabled = true; });
      try {
        const r = await fetch('api/cmd-approvals', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: a.id, action: action }) });
        if (!r.ok) { const j = await r.json().catch(() => ({})); flashNote(j.error || 'That did not work'); }
        if (r.ok || r.status === 409) { box.remove(); return; }
      } catch (e) { flashNote('Could not reach NOIR - try again'); }
      row.querySelectorAll('button').forEach((x) => { x.disabled = false; });
    });
    row.appendChild(b);
  });
  box.append(title, why, pre, row);
  chatCol.appendChild(box);
  scrollBottom(true);
}
async function apvLoad() {   // after a reload the event is gone, the request may still wait
  try {
    const r = await fetch('api/cmd-approvals');
    if (r.ok) (await r.json()).approvals.forEach((a) => { if (a.conv && a.conv === currentConv) apvCard(a); });
  } catch (e) {}
}

function flashNote(msg) {
  const n = document.createElement('div');
  n.className = 'flashnote';
  n.textContent = msg;
  document.querySelector('.composer').prepend(n);
  setTimeout(() => n.remove(), 5000);
}

const UPLOAD_MAX = 536870912, FULL_VIDEO_MAX = 104857600;
/* Sends the file from disk, never through the page's memory. */
function sendFile(file, about, progress) {
  return new Promise((done, fail) => {
    const x = new XMLHttpRequest();
    x.open('POST', 'api/upload');
    x.setRequestHeader('Content-Type', 'application/octet-stream');
    x.setRequestHeader('X-Noir-Upload', encodeURIComponent(JSON.stringify(about)));
    let last = 0;
    if (progress && file.size > 4194304) x.upload.onprogress = (e) => {
      const share = Math.floor(100 * e.loaded / e.total);
      if (share > last) { last = share; progress(share); }
    };
    x.onerror = () => fail(new Error('Upload failed: connection lost'));
    x.onload = () => {
      let j = {}; try { j = JSON.parse(x.responseText); } catch (e) {}
      if (x.status === 200) done(j); else fail(new Error('Upload failed: ' + (j.error || ('HTTP ' + x.status))));
    };
    x.send(file);
  });
}

function vidCountFiles() { var n = 0; pendingAtts.forEach(function (p) { if (p.src !== 'video-frame') n++; }); return n; }
function addPendingFiles(fileList, src) {
  for (const f of fileList) {
    var isFrame = (src === 'video-frame');
    var isRawVid = (src === 'video-raw' || src === 'video');
    if (!isFrame && !isRawVid && (f.type || '').startsWith('video/')) { vidIngest(f); continue; }
    if (isFrame) {
      if (pendingAtts.length >= 64) { flashNote('Frame budget (64/message) reached — extra frames skipped.'); break; }
    } else {
      if (vidCountFiles() >= 8) { flashNote('Max 8 attachments per message — extra files skipped.'); break; }
      if (pendingAtts.length >= 64) { flashNote('Message attachment budget (64) reached — extra files skipped.'); break; }
    }
    if (f.size > (src === 'video' ? FULL_VIDEO_MAX : UPLOAD_MAX)) { flashNote(f.name + ' is over ' + fmtSize(src === 'video' ? FULL_VIDEO_MAX : UPLOAD_MAX) + ' — skipped.' + (src === 'video' ? ' The NOIR app can shrink it.' : '')); continue; }
    pendingAtts.push({
      file: f,
      id: null,
      src: src === 'video-raw' ? 'file' : (src || 'file'),
      thumb: (isFrame || (f.type || '').startsWith('image/')) ? URL.createObjectURL(f) : null,
    });
  }
  renderAttachChips();
}

function renderAttachChips() {
  attachChips.innerHTML = '';
  pendingAtts.forEach((p, i) => {
    const c = document.createElement('div');
    c.className = 'atchip' + (p.uploading ? ' uploading' : '');
    if (p.thumb) {
      const img = document.createElement('img');
      img.src = p.thumb; img.alt = '';
      c.appendChild(img);
    } else {
      const ic = document.createElement('span');
      ic.className = 'aicon'; ic.textContent = '📄';
      c.appendChild(ic);
    }
    const an = document.createElement('span');
    an.className = 'aname'; an.textContent = p.file.name; an.title = p.file.name;
    const asz = document.createElement('span');
    asz.className = 'asz'; asz.textContent = p.uploading ? (p.share ? p.share + '%' : '…') : fmtSize(p.file.size);
    const ax = document.createElement('button');
    ax.className = 'ax'; ax.textContent = '✕'; ax.setAttribute('aria-label', 'Remove attachment');
    ax.addEventListener('click', () => {
      if (p.thumb) URL.revokeObjectURL(p.thumb);
      pendingAtts.splice(i, 1);
      renderAttachChips();
    });
    c.appendChild(an); c.appendChild(asz); c.appendChild(ax);
    attachChips.appendChild(c);
  });
}

function clearPending() {
  pendingAtts.forEach((p) => { if (p.thumb) URL.revokeObjectURL(p.thumb); });
  pendingAtts = [];
  renderAttachChips();
}
/* ── patch33 (K80 W1 2026-10-06): video frame ingest ──────────────────────
   Picking a video opens a sampling sheet (Duration auto / By-Count /
   By-Interval fps; fps>1 allowed; cap default 24, max 64); frames are
   extracted CLIENT-SIDE with <video>+canvas, downscaled to <=768px JPEG,
   and ride to the model as ordinary image attachments over the EXISTING
   api/upload path (server classifies image/jpeg -> image_url parts; no
   server pipeline change). Raw video uploads only via "attach raw file".
   Token estimate = labeled heuristic (85 + 170 per 512px tile). */
var VID_MAX_DIM = 768, VID_JQ = 0.72, VID_CAP_DEF = 24, VID_CAP_MAX = 64;
var vidState = null;
function vidClamp(n, a, b) { n = Math.round(n); if (isNaN(n)) return a; return Math.max(a, Math.min(b, n)); }
function vidDims(w, h) {
  var s = Math.min(1, VID_MAX_DIM / Math.max(w || 1, h || 1));
  return [Math.max(1, Math.round((w || 640) * s)), Math.max(1, Math.round((h || 360) * s))];
}
function vidEstTokens(w, h, frames) {
  var tiles = Math.max(1, Math.ceil(w / 512)) * Math.max(1, Math.ceil(h / 512));
  return frames * (85 + 170 * tiles);
}
function vidSeek(v, t) {
  return new Promise(function (resolve) {
    var done = false;
    var to = setTimeout(function () { if (!done) { done = true; v.onseeked = null; resolve(); } }, 3000);
    v.onseeked = function () { if (done) return; done = true; clearTimeout(to); v.onseeked = null; resolve(); };
    try { v.currentTime = Math.max(0, Math.min(t, Math.max(0, (v.duration || 0) - 0.02))); }
    catch (e) { if (!done) { done = true; clearTimeout(to); v.onseeked = null; } }
  });
}
function vidCleanup(st) {
  if (!st || !st.video) return;
  try { st.video.pause(); st.video.removeAttribute('src'); st.video.load(); } catch (e) {}
  try { URL.revokeObjectURL(st.url); } catch (e) {}
  st.video = null;
}
function vidIngest(file) {
  if (vidState) vidCleanup(vidState);
  var url = URL.createObjectURL(file);
  var v = document.createElement('video');
  v.muted = true; v.playsInline = true; v.preload = 'auto';
  var st = { file: file, url: url, video: v, dur: 0, w: 0, h: 0, busy: false, ready: false, mode: 'auto' };
  vidState = st;
  var bg = sheetBg();
  var body = document.getElementById('tsheetBody');
  body.textContent = '';
  body.appendChild(toolSheetEl('tsheet-title', 'Send video'));
  var info = toolSheetEl('vest', '');
  info.textContent = file.name + ' — ' + fmtSize(file.size);
  body.appendChild(info);
  var fullBtn = document.createElement('button'); fullBtn.className = 'btn'; fullBtn.id = 'vidFull'; fullBtn.textContent = 'Send full video';
  fullBtn.disabled = file.size > FULL_VIDEO_MAX;
  var fullRow = document.createElement('div'); fullRow.className = 'vbtns'; fullRow.appendChild(fullBtn);
  body.appendChild(fullRow);
  body.appendChild(toolSheetEl('vest', fullBtn.disabled
    ? 'Full video: this clip is over ' + fmtSize(FULL_VIDEO_MAX) + '. Shorten it, or send it from the NOIR app, which shrinks it.'
    : 'With sound. If the model can’t take video, it will tell you.'));
  fullBtn.addEventListener('click', function () {
    vidCleanup(st); if (vidState === st) vidState = null;
    closeSheet();
    addPendingFiles([file], 'video');
  });
  body.appendChild(toolSheetEl('vest', 'Or send snapshots: pictures only, no sound.'));
  var status = toolSheetEl('vprog', 'reading video…');
  body.appendChild(status);
  var rowMode = document.createElement('div'); rowMode.className = 'vrow';
  [['auto', 'Duration (auto ≈1 fps)'], ['count', 'By count'], ['fps', 'By interval (fps)']].forEach(function (m) {
    var lb = document.createElement('label'); lb.className = 'vrowlabel';
    var r = document.createElement('input'); r.type = 'radio'; r.name = 'vidMode'; r.value = m[0];
    if (m[0] === 'auto') r.checked = true;
    r.addEventListener('change', function () { st.mode = m[0]; nWrap.hidden = m[0] !== 'count'; fWrap.hidden = m[0] !== 'fps'; update(); });
    lb.appendChild(r); lb.appendChild(document.createTextNode(' ' + m[1]));
    rowMode.appendChild(lb);
  });
  body.appendChild(rowMode);
  var rowP = document.createElement('div'); rowP.className = 'vrow';
  var nEl = document.createElement('input'); nEl.type = 'number'; nEl.min = '1'; nEl.max = String(VID_CAP_MAX); nEl.value = '12'; nEl.style.width = '72px';
  var fEl = document.createElement('input'); fEl.type = 'number'; fEl.min = '0.25'; fEl.max = '8'; fEl.step = '0.25'; fEl.value = '1'; fEl.style.width = '72px';
  var cEl = document.createElement('input'); cEl.type = 'number'; cEl.min = '1'; cEl.max = String(VID_CAP_MAX); cEl.value = String(VID_CAP_DEF); cEl.style.width = '72px';
  var nWrap = document.createElement('label'); nWrap.className = 'vrowlabel'; nWrap.appendChild(document.createTextNode('frames ')); nWrap.appendChild(nEl); nWrap.hidden = true;
  var fWrap = document.createElement('label'); fWrap.className = 'vrowlabel'; fWrap.appendChild(document.createTextNode('fps ')); fWrap.appendChild(fEl); fWrap.hidden = true;
  var cWrap = document.createElement('label'); cWrap.className = 'vrowlabel'; cWrap.appendChild(document.createTextNode('cap ')); cWrap.appendChild(cEl);
  rowP.appendChild(nWrap); rowP.appendChild(fWrap); rowP.appendChild(cWrap);
  body.appendChild(rowP);
  var estEl = toolSheetEl('vest', '');
  body.appendChild(estEl);
  var btns = document.createElement('div'); btns.className = 'vbtns';
  var goBtn = document.createElement('button'); goBtn.className = 'btn'; goBtn.id = 'vidGo'; goBtn.textContent = 'Send snapshots';
  var rawBtn = document.createElement('button'); rawBtn.className = 'btn'; rawBtn.textContent = 'Attach raw file';
  var noBtn = document.createElement('button'); noBtn.className = 'btn'; noBtn.textContent = 'Cancel';
  btns.appendChild(goBtn); btns.appendChild(rawBtn); btns.appendChild(noBtn);
  body.appendChild(btns);
  function plan() {
    var cap = vidClamp(parseInt(cEl.value, 10), 1, VID_CAP_MAX);
    var fps = parseFloat(fEl.value) || 1; if (fps < 0.25) fps = 0.25; if (fps > 8) fps = 8;
    var n;
    if (st.mode === 'count') n = vidClamp(parseInt(nEl.value, 10), 1, cap);
    else if (st.mode === 'fps') n = Math.max(1, Math.min(cap, Math.floor(st.dur * fps + 1e-6)));
    else n = Math.max(1, Math.min(cap, Math.ceil(st.dur || 1)));
    return { n: n, fps: fps, cap: cap };
  }
  function update() {
    var p = plan();
    var d = vidDims(st.w || 640, st.h || 360);
    var fpsEff = st.dur > 0 ? p.n / st.dur : 0;
    estEl.textContent = '≈ ' + p.n + ' frames' + (st.dur > 0 ? ' (~' + fpsEff.toFixed(2) + ' fps)' : '') +
      ' · ' + d[0] + '×' + d[1] + ' JPEG · ≈ ' + vidEstTokens(d[0], d[1], p.n) + ' tok (heuristic)';
  }
  rawBtn.addEventListener('click', function () {
    vidCleanup(st); if (vidState === st) vidState = null;
    closeSheet();
    addPendingFiles([file], 'video-raw');
  });
  noBtn.addEventListener('click', function () {
    vidCleanup(st); if (vidState === st) vidState = null;
    closeSheet();
  });
  goBtn.addEventListener('click', function () {
    if (st.busy) return;
    if (!st.ready || !(st.dur > 0) || !v.videoWidth) { status.textContent = 'cannot decode this video here — use "attach raw file".'; return; }
    st.busy = true; goBtn.disabled = true;
    var p = plan();
    var d = vidDims(v.videoWidth, v.videoHeight);
    var cv = document.createElement('canvas'); cv.width = d[0]; cv.height = d[1];
    var cx = cv.getContext('2d');
    var base = String(file.name || 'video').replace(/\.[^.]*$/, '').replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 60) || 'video';
    var frames = [];
    (async function () {
      try {
        for (var i = 0; i < p.n; i++) {
          if (vidState !== st) return;
          var t = (st.mode === 'fps') ? Math.min(i / p.fps, Math.max(0, st.dur - 0.02))
                                      : (i + 0.5) * st.dur / p.n;
          await vidSeek(v, t);
          cx.drawImage(v, 0, 0, cv.width, cv.height);
          var blob = await new Promise(function (res) { try { cv.toBlob(res, 'image/jpeg', VID_JQ); } catch (e) { res(null); } });
          if (blob) frames.push(new File([blob], base + '-f' + String(i + 1) + '.jpg', { type: 'image/jpeg' }));
          status.textContent = 'extracting ' + (i + 1) + '/' + p.n + '…';
        }
        if (vidState !== st) return;
        if (!frames.length) { status.textContent = 'no frames extracted — use "attach raw file".'; return; }
        var est = vidEstTokens(cv.width, cv.height, frames.length);
        vidCleanup(st); if (vidState === st) vidState = null;
        addPendingFiles(frames, 'video-frame');
        flashNote('🎞️ ' + file.name + ' → ' + frames.length + ' frames ≈ ' + est + ' tok (heuristic) — send to attach.');
        closeSheet();
      } catch (e) {
        status.textContent = 'extraction failed: ' + ((e && e.message) || e);
      } finally { st.busy = false; goBtn.disabled = false; }
    })();
  });
  v.onerror = function () { if (vidState !== st) return; status.textContent = 'could not decode this video here — "attach raw file" will upload it as a plain file.'; };
  v.onloadedmetadata = function () {
    if (vidState !== st) return;
    if (!isFinite(v.duration) || !(v.duration > 0)) {
      try { v.currentTime = 1e101; } catch (e) {}
      setTimeout(function () {
        if (vidState !== st) return;
        st.dur = isFinite(v.duration) ? v.duration : 0;
        st.w = v.videoWidth; st.h = v.videoHeight; st.ready = true;
        if (!(st.dur > 0)) { status.textContent = 'duration unreadable — use "attach raw file".'; }
        else { status.textContent = st.dur.toFixed(1) + 's · ' + st.w + '×' + st.h; }
        update();
      }, 1500);
      return;
    }
    st.dur = v.duration; st.w = v.videoWidth; st.h = v.videoHeight; st.ready = true;
    status.textContent = st.dur.toFixed(1) + 's · ' + st.w + '×' + st.h;
    update();
  };
  v.src = url;
  bg.classList.add('on');
}

attachBtn.addEventListener('click', function (e) { e.stopPropagation(); if (!streaming) toggleCpop(mediaPop); });
filePick.addEventListener('change', () => { addPendingFiles(filePick.files, 'file'); filePick.value = ''; });
camPick.addEventListener('change', () => { addPendingFiles(camPick.files, 'camera'); camPick.value = ''; });
// iter5 (K80 2026-10-04): Agora-style composer popovers. The + button opens
// a media menu (camera/photos/videos/files); the model chip opens the full
// saved-models list. Pure UI over the existing api/upload + api/conv/model
// paths - no new endpoints, no new powers.
const mediaPop = $('mediaPop'), modelPop = $('modelPop');
function closeCpops() { mediaPop.hidden = true; modelPop.hidden = true; qsPop.hidden = true; }
function toggleCpop(el) { const was = !el.hidden; closeCpops(); exportPop.hidden = true; if (!was) { el.hidden = false; if (el === modelPop) cpRenderModels(); } }
function pickMedia(kind) {
  closeCpops();
  if (kind === 'camera') { camPick.click(); return; }
  if (kind === 'photos') { filePick.accept = 'image/*'; }
  else if (kind === 'videos') { filePick.accept = 'video/*'; }
  else { filePick.accept = ''; }
  filePick.click();
}
$('mpCam').addEventListener('click', function () { pickMedia('camera'); });
$('mpPhotos').addEventListener('click', function () { pickMedia('photos'); });
$('mpVideos').addEventListener('click', function () { pickMedia('videos'); });
$('mpFiles').addEventListener('click', function () { pickMedia('files'); });
/* ── patch34 (K80 W2 2026-10-06): NOIR Files ────────────────────────────
   "Chat files" opens a per-chat file drawer rooted in THIS chat's upload
   space. Bytes upload through the EXISTING api/upload lane (with a logical
   folder label); mkdir/rmdir/delete ride api/cairnfiles. Tapping a file
   adds a LINK CHIP: the bytes are already server-side, so send reuses the
   attachment id instead of re-uploading. Folder is a DB label, never a
   disk path — uploads stay flat per conv. ─────────────────────────────── */
var cfConv = null, cfDir = '', cfData = { files: [], folders: [] };
var cfPick = document.createElement('input');
cfPick.type = 'file'; cfPick.multiple = true; cfPick.hidden = true; cfPick.id = 'cfPick';
document.body.appendChild(cfPick);
function cfPost(body) {
  return fetch('api/cairnfiles', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); });
}
function cfOpen() {
  closeCpops();
  if (!currentConv) { flashNote('send a message first — each chat gets its own file space'); return; }
  cfConv = currentConv; cfDir = ''; cfLoad();
}
function cfLoad() {
  sheetBg().classList.add('on');
  cfPaint('loading…');
  cfPost({ conversation_id: cfConv, op: 'list' }).then(function (x) {
    if (!x.ok) { cfData = { files: [], folders: [] }; cfPaint((x.j && x.j.error) || 'could not load files'); return; }
    cfData = { files: x.j.files || [], folders: x.j.folders || [] };
    cfPaint(null);
  }).catch(function () { cfPaint('could not load files'); });
}
function cfPaint(msg) {
  var b = document.getElementById('tsheetBody');
  if (!b) return;
  b.textContent = '';
  b.appendChild(toolSheetEl('tsheet-title', 'Chat files'));
  var cr = document.createElement('div'); cr.className = 'cfCrumb';
  function crumb(txt, dir) {
    var bt = document.createElement('button'); bt.textContent = txt;
    bt.addEventListener('click', function () { cfDir = dir; cfLoad(); });
    cr.appendChild(bt);
  }
  crumb('chat root', '');
  var acc = '';
  cfDir.split('/').filter(Boolean).forEach(function (seg) {
    acc = acc ? acc + '/' + seg : seg;
    cr.appendChild(toolSheetEl('cfSep', '/')); crumb(seg, acc);
  });
  b.appendChild(cr);
  var bar = document.createElement('div'); bar.className = 'cfBar';
  var up = document.createElement('button'); up.className = 'btn'; up.textContent = '⬆ upload';
  up.addEventListener('click', function () { cfPick.click(); });
  var mk = document.createElement('button'); mk.className = 'btn'; mk.textContent = '+ folder';
  var mi = document.createElement('input'); mi.placeholder = 'folder name'; mi.style.display = 'none'; mi.autocomplete = 'off';
  var ms = document.createElement('button'); ms.className = 'btn'; ms.textContent = 'create'; ms.style.display = 'none';
  function mkGo() {
    var nm = (mi.value || '').trim(); if (!nm) return;
    cfPost({ conversation_id: cfConv, op: 'mkdir', folder: (cfDir ? cfDir + '/' : '') + nm }).then(function (x) {
      if (!x.ok) { flashNote('mkdir: ' + ((x.j && x.j.error) || 'failed')); return; }
      cfLoad();
    });
  }
  mk.addEventListener('click', function () {
    var show = mi.style.display === 'none';
    mi.style.display = show ? '' : 'none'; ms.style.display = show ? '' : 'none';
    if (show) { try { mi.focus(); } catch (e) {} }
  });
  mi.addEventListener('keydown', function (e) { if (e.key === 'Enter') mkGo(); });
  ms.addEventListener('click', mkGo);
  bar.appendChild(up); bar.appendChild(mk); bar.appendChild(mi); bar.appendChild(ms);
  b.appendChild(bar);
  if (msg) { b.appendChild(toolSheetEl('cfEmpty', msg)); return; }
  var pre = cfDir ? cfDir + '/' : '';
  var subs = {}, nfile = 0;
  (cfData.folders || []).forEach(function (f) {
    if (String(f).slice(0, pre.length) !== pre) return;
    var rest = String(f).slice(pre.length);
    if (!rest || rest.indexOf('/') >= 0) return;
    subs[rest] = 1;
  });
  Object.keys(subs).sort().forEach(function (nm) {
    var r = document.createElement('div'); r.className = 'cfRow';
    r.appendChild(toolSheetEl('cfIco', '📁'));
    r.appendChild(toolSheetEl('cfNm', nm));
    var d = document.createElement('button'); d.className = 'cfDel'; d.textContent = '🗑';
    d.addEventListener('click', function (e) {
      e.stopPropagation();
      if (!window.confirm('Remove empty folder ' + nm + '?')) return;
      cfPost({ conversation_id: cfConv, op: 'rmdir', folder: pre + nm }).then(function (x) {
        if (!x.ok) { flashNote('rmdir: ' + ((x.j && x.j.error) || 'failed')); return; }
        cfLoad();
      });
    });
    r.appendChild(d);
    r.addEventListener('click', function () { cfDir = pre + nm; cfLoad(); });
    b.appendChild(r);
  });
  (cfData.files || []).forEach(function (fl) {
    if ((fl.folder || '') !== cfDir) return;
    nfile++;
    var r = document.createElement('div'); r.className = 'cfRow';
    r.appendChild(toolSheetEl('cfIco', fl.kind === 'image' ? '🖼' : '📄'));
    r.appendChild(toolSheetEl('cfNm', fl.name));
    r.appendChild(toolSheetEl('cfSz', fmtSize(fl.size || 0)));
    var d = document.createElement('button'); d.className = 'cfDel'; d.textContent = '🗑';
    d.addEventListener('click', function (e) {
      e.stopPropagation();
      if (!window.confirm('Delete ' + fl.name + ' from this chat?')) return;
      cfPost({ conversation_id: cfConv, op: 'delete', id: fl.id }).then(function (x) {
        if (!x.ok) { flashNote('delete: ' + ((x.j && x.j.error) || 'failed')); return; }
        flashNote('deleted ' + fl.name);
        cfLoad();
      });
    });
    r.appendChild(d);
    r.addEventListener('click', function () { cfLink(fl); });
    b.appendChild(r);
  });
  if (!nfile && !Object.keys(subs).length) b.appendChild(toolSheetEl('cfEmpty', 'This chat has no files yet — upload one, or start the chat with a message first.'));
}
function cfLink(fl) {
  if (pendingAtts.some(function (p) { return p.id && fl.id === p.id; })) { flashNote('already in the composer'); return; }
  if (vidCountFiles() >= 8) { flashNote('Max 8 attachments per message'); return; }
  if (pendingAtts.length >= 64) { flashNote('Message attachment budget (64) reached'); return; }
  var mime = fl.mime || 'application/octet-stream';
  pendingAtts.push({
    file: { name: fl.name, size: fl.size || 0, type: mime },
    id: fl.id, src: 'cairnfile',
    thumb: mime.indexOf('image/') === 0 ? ('api/attachments/' + encodeURIComponent(fl.id)) : null
  });
  renderAttachChips();
  flashNote('attached ' + fl.name + ' (already uploaded)');
}
cfPick.addEventListener('change', function () {
  var fs = Array.prototype.slice.call(cfPick.files || []);
  cfPick.value = '';
  if (!fs.length || !cfConv) return;
  (async function () {
    var done = 0, fail = 0, skip = 0;
    for (const f of fs) {
      if (f.size > UPLOAD_MAX) { skip++; continue; }
      try {
        await sendFile(f, { conversation_id: cfConv, name: f.name, mime: f.type || 'application/octet-stream', source: 'file', folder: cfDir });
        done++;
      } catch (e) { fail++; }
    }
    if (done) flashNote('uploaded ' + done + ' — tap a file to attach' + (skip ? ' (' + skip + ' over ' + fmtSize(UPLOAD_MAX) + ' skipped)' : '') + (fail ? ' — ' + fail + ' failed' : ''));
    else if (skip) flashNote(skip + ' file(s) over ' + fmtSize(UPLOAD_MAX) + ' skipped');
    else if (fail) flashNote('upload failed');
    cfLoad();
  })();
});
$('mpCairn').addEventListener('click', cfOpen);
function cpModelSet(prov, model) {
  if (!currentConv) { flashNote('send a message first, then pick a model for this chat'); return; }
  fetch('api/conv/model', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: currentConv, provider: prov, model: model }) })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (x) {
      if (!x.ok) { flashNote('model change failed: ' + ((x.j && x.j.error) || '')); return; }
      f21Convs.set(currentConv, f21Parse(x.j.model_override));
      f21Label();
    }).catch(function () { flashNote('model change failed'); });
}
function cpRenderModels() {
  const box = $('mpList'); if (!box) return;
  box.textContent = '';
  const ov = currentConv ? f21Convs.get(currentConv) : null;
  const curP = (ov && ov.provider) || f21Acct.provider;
  const curM = (ov && ov.model) || f21Acct.model || '';
  function cpRow(title, sub, on, fn) {
    const b = document.createElement('button');
    b.className = 'cpop-item' + (on ? ' on' : '');
    const t = document.createElement('span');
    t.textContent = title;
    t.style.cssText = 'overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
    const s = document.createElement('span');
    s.className = 'cpsub';
    s.textContent = sub;
    b.appendChild(t); b.appendChild(s);
    b.addEventListener('click', function () { closeCpops(); fn(); });
    box.appendChild(b);
  }
  cpRow('Account default', (f21ProvNames[f21Acct.provider] || f21Acct.provider) + (f21Acct.model ? ' / ' + f21Acct.model : ''), (!ov || !(ov.provider || ov.model)), function () { cpModelSet('', ''); });
  f21Saved.forEach(function (m) {
    cpRow(f21ChipName(m), f21ProvNames[m.provider] || m.provider, (m.provider === curP && m.model === curM), function () { cpModelSet(m.provider, m.model); });
  });
  if (!f21Saved.length) {
    const d = document.createElement('div');
    d.className = 'cpop-head';
    d.textContent = 'no saved models yet - add them in Settings';
    box.appendChild(d);
  }
}
const cmLabel = $('chatModelLabel');
if (cmLabel) { cmLabel.title = 'pick a model for this chat'; cmLabel.addEventListener('click', function (e) { e.stopPropagation(); toggleCpop(modelPop); }); }
document.addEventListener('click', function (e) {
  if (e.target && e.target.closest && (e.target.closest('.cpop') || e.target.closest('#attachBtn') || e.target.closest('#qsBtn') || e.target.closest('#chatModelLabel'))) return;
  closeCpops();
});
// iter6 (K80 2026-10-04): quick-settings state. Everything here is a
// client-side request to use LESS (per browser, persisted). The server
// treats off_* body flags as subtractions from its own ceiling.
const qsPop = $('qsPop');
let qsState = { think: true, web: true, shell: true, roll: false };  // PATCH50/U33: roll-out dim default off (Agora parity)
try {
  const q = JSON.parse(localStorage.getItem('cairn-qs') || 'null');
  if (q && typeof q === 'object') {
    if (q.think === false) qsState.think = false;
    if (q.web === false) qsState.web = false;
    if (q.shell === false) qsState.shell = false;
    if (q.roll === true) qsState.roll = true;  // PATCH50/U33: opt-in only
  }
} catch (e) {}
function qsSave() { try { localStorage.setItem('cairn-qs', JSON.stringify(qsState)); } catch (e) {} }
function qsPaint() {
  [['web', 'qsWeb'], ['shell', 'qsShell'], ['roll', 'qsRoll']].forEach(function (p) {
    const row = $(p[1]);
    if (!row) return;
    const on = !!qsState[p[0]];
    row.classList.toggle('on', on);
    const sw = row.querySelector('.qsw');
    if (sw) sw.textContent = on ? 'on' : 'off';
  });
  // PATCH50/U33 (bench #3): the dim is armed by a body class, default OFF -
  // .ctxout classes still ride the render, they just stay invisible until
  // she flips Context Roll-Out on. Agora parity: opt-in, 240ms, alpha .38.
  document.body.classList.toggle('rollout', !!qsState.roll);
}
// U-PARK: qsThink row removed from the popover; qsState.think stays true
// forever so off_think is never sent (server path dormant, K80 2026-10-04).
$('qsWeb').addEventListener('click', function () { qsState.web = !qsState.web; qsSave(); qsPaint(); });
$('qsShell').addEventListener('click', function () { qsState.shell = !qsState.shell; qsSave(); qsPaint(); });
$('qsRoll').addEventListener('click', function () { qsState.roll = !qsState.roll; qsSave(); qsPaint(); });  // PATCH50/U33
$('qsBtn').addEventListener('click', function (e) { e.stopPropagation(); toggleCpop(qsPop); });
/* PATCH44/U28: Context Compact — K80 asked for the wheel, not just the airbag.
   Kicks POST api/compact for THIS chat; the fold runs server-side and the
   badge paints it via compact_job. Confirm-first: it spends her model/key. */
$('qsCompact').addEventListener('click', function (e) {
  e.stopPropagation(); qsPop.hidden = true;
  if (!currentConv) { alert('Open a chat first - the fold works on one conversation at a time.'); return; }
  if (!confirm('Fold this chat’s older history into a continuity handoff now?\n\nIt runs on your model + key. Long chats fold in parts and can take several minutes - the badge shows an hourglass while it works. Your recent messages stay verbatim and nothing is deleted either way.')) return;
  fetch('api/compact', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conv: currentConv }) })
    .then(function (r) {
      if (r.status === 202 || r.status === 409) { ctxMeter.textContent = '⏳ compacting…'; ctxMeter.style.color = '#e0a030'; _refreshCtx27(currentConv); return; }
      return r.json().then(function (j) { alert((j && j.error) || 'could not start the fold'); }).catch(function () { alert('could not start the fold'); });
    }).catch(function () { alert('could not reach the daemon'); });
});
qsPaint();

/* Render attachment chips inside a user bubble from server metadata (m.attachments). */
/* F24: fetch->blob->objectURL download. Plain <a href> + Content-Disposition
   goes inert in wrapped/WebView clients (K80 production evidence 2026-09-22).
   Real error surface on failure - an inert chip that says nothing is worse. */
async function downloadAtt(a) {
  try {
    const r = await fetch('api/attachments/' + encodeURIComponent(a.id));
    if (!r.ok) {
      let em = 'HTTP ' + r.status;
      try { em = (await r.json()).error || em; } catch (e2) {}
      flashNote('Download failed: ' + em);
      return;
    }
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const tmp = document.createElement('a');
    tmp.href = url;
    tmp.download = a.name || 'attachment';
    document.body.appendChild(tmp);
    tmp.click();
    tmp.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    flashNote('Saved ' + (a.name || 'file'));
  } catch (e) {
    flashNote('Download failed: ' + e.message);
  }
}
function attChipsFor(m) {
  if (!m.attachments || !m.attachments.length) return null;
  const wrap = document.createElement('div');
  wrap.className = 'msg-atts';
  m.attachments.forEach((a) => {
    const link = document.createElement('a');
    link.className = 'msg-att';
    link.href = 'api/attachments/' + a.id;
    link.title = 'Save ' + a.name;
    link.addEventListener('click', (ev) => { ev.preventDefault(); downloadAtt(a); });
    if (a.kind === 'image') {
      const img = document.createElement('img');
      img.src = link.href; img.alt = a.name;
      link.appendChild(img);
    } else {
      const ic = document.createElement('span');
      ic.textContent = '📄';
      link.appendChild(ic);
    }
    const an = document.createElement('span');
    an.className = 'an';
    an.textContent = a.name + ' · ' + fmtSize(a.size || 0);
    link.appendChild(an);
    wrap.appendChild(link);
    if (a.full_video) {
      const stop = document.createElement('button');
      stop.type = 'button'; stop.className = 'btn msg-att-stop'; stop.textContent = 'Stop sending video';
      stop.title = 'The model gets the whole clip with every message. Stop that if it can’t take video.';
      stop.addEventListener('click', async () => {
        stop.disabled = true;
        try {
          const r = await fetch('api/attachments/stop-video', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: a.id }) });
          if (!r.ok) throw new Error('HTTP ' + r.status);
          stop.remove(); a.full_video = false;
          flashNote('The model no longer gets this clip. To show it pictures, attach the video again and pick snapshots.');
        } catch (e) { stop.disabled = false; flashNote('Could not change this: ' + e.message); }
      });
      wrap.appendChild(stop);
    }
  });
  return wrap;
}

/* ── send + SSE ── */
function autosize() {
  if (document.querySelector('.composer.expanded')) return;
  msgInput.style.height = 'auto';
  msgInput.style.height = Math.min(msgInput.scrollHeight, 140) + 'px';
}
/* patch32: composer expand-to-sheet + swipe-down-to-collapse (Agora slide parity) */
(function(){
  var foot=document.querySelector('.composer');
  var exp=document.getElementById('cmpExpand');
  if (!foot || !exp) return;
  function setExpanded(on){
    foot.classList.toggle('expanded', on);
    exp.setAttribute('title', on ? 'Collapse composer' : 'Expand composer');
    if (on) msgInput.focus(); else autosize();
  }
  exp.addEventListener('click', function(){ setExpanded(!foot.classList.contains('expanded')); });
  document.addEventListener('keydown', function(e){ if (e.key==='Escape' && foot.classList.contains('expanded')) setExpanded(false); });
  if ('ontouchstart' in window) {
    foot.classList.add('grabbable');
    attachSwipe(foot, function(){
      if (!foot.classList.contains('expanded')) return false;
      var t=document.activeElement; return t===msgInput || t===document.body || t===null || foot.contains(t);
    }, function(dy,v){ if (dy>90 || (dy>40 && v>0.4)) setExpanded(false); });
  }
  window.__cmpSetExpanded = setExpanded;
})();

let queuedMsgs = [];
const queueBar = $('queueBar');
function renderQueue() {
  queueBar.hidden = !queuedMsgs.length;
  if (queuedMsgs.length) queueBar.textContent = '⏳ ' + queuedMsgs.length + ' queued — tap to clear';
}
queueBar.addEventListener('click', () => { queuedMsgs = []; renderQueue(); });
function flushQueue() {
  if (streaming || !queuedMsgs.length) return;
  const q = queuedMsgs.shift();
  renderQueue();
  msgInput.value = q.text;
  pendingAtts = q.atts;
  renderAttachChips();
  send();
}
let abortCtrl = null;
/* F25: insecure-transport disclosure, in-script variant (the banner builds
   its own div; no HTML tags here so this cannot break the surrounding script). */
(function(){ function f25show(){ try {
var host = (location.hostname || "").toLowerCase();
  var local = host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "[::1]"
              || host.indexOf("127.") === 0;
  if (window.isSecureContext || local) return;
  if (document.getElementById("f25w")) return;
  var d = document.createElement("div"); d.id = "f25w";
  d.style.cssText = "background:#3a1d24;border:1px solid #ff3b5c;color:#ffd9e0;padding:10px 14px;border-radius:8px;margin:8px 12px;font-size:13px;text-align:left";
  d.innerHTML = "You are reaching NOIR over plain HTTP from a non-localhost address. Session cookies cannot be marked Secure over plain HTTP, so your login WILL stick here and your session token travels in the clear - readable by anyone on the network path. Open http://localhost:8470 (default port) on the machine itself, or put NOIR behind TLS you control (Cloudflare Tunnel, or Caddy with tls internal). This page keeps working over HTTP on purpose: first setup should never require trusting a stranger's certificate.";
  document.body.insertBefore(d, document.body.firstChild);
} catch (e) {} }
if (document.body) f25show(); else document.addEventListener("DOMContentLoaded", f25show); })();
/* F24: button face must reflect what the button WILL do right now:
   streaming + empty box = stop; streaming + text = send (queues).
   Re-evaluated on every keystroke - not frozen at stream start. */
function refreshSendFace() {
  const hasText = !!(msgInput.value.trim() || pendingAtts.length);
  const stopFace = streaming && !hasText;
  sendBtn.classList.toggle('is-stopping', stopFace);
  sendBtn.title = stopFace ? 'Streaming — tap to stop (type to queue)'
              : (streaming ? 'Streaming — send queues' : 'Send');
  sendBtn.setAttribute('aria-label', stopFace ? 'Stop' : 'Send');
}
async function doStop() {
  if (!streaming) return;
  try {
    await fetch('api/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: currentConv }) });
  } catch (e) {}
  if (abortCtrl) { try { abortCtrl.abort(); } catch (e) {} }
}
function send() {
  const text = msgInput.value.trim();
  if (!text && !pendingAtts.length) {
    if (streaming) doStop();
    return;
  }
  if (streaming) {
    queuedMsgs.push({ text: text, atts: pendingAtts.splice(0) });
    renderAttachChips();
    msgInput.value = '';
    autosize();
    refreshSendFace();
    renderQueue();
    return;
  }
  if (!currentConv) currentConv = (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : ('c' + Date.now().toString(36) + Math.random().toString(36).slice(2));
  const conv = currentConv;
  pillRefresh();
  hideEmpty();
  const udiv = addMsgDiv('user', text || '(attachment)');
  if (pendingAtts.length) {
    const wrap = document.createElement('div');
    wrap.className = 'msg-atts';
    pendingAtts.forEach((p) => {
      const s = document.createElement('span');
      s.className = 'msg-att';
      if (p.thumb) { const img = document.createElement('img'); img.src = p.thumb; img.alt = p.file.name; s.appendChild(img); }
      else { s.textContent = '📄 ' + p.file.name; }
      wrap.appendChild(s);
    });
    udiv.appendChild(wrap);
  }
  streaming = true;
  refreshSendFace();
  const think = addThinking();
  thinkCur = null;
  thinkAfter = false;
  scrollBottom(true);

  let bubble = null; const bubbleArr = [];
  const ensureBubble = () => {
    if (bubble) return bubble;
    think.remove();
    // U42: a tool card closes the current text block; the next delta opens a
    // fresh continuation bubble so DOM order equals what actually happened.
    bubble = addAssistantMsg('', bubbleArr.length > 0);
    bubbleArr.push(bubble);
    return bubble;
  };
  const chips = [];
  argChips = {};

  (async () => {
    try {
      // P3.2: upload pending attachments first (ids go with the chat message)
      const attIds = [];
      for (const p of pendingAtts) {
        if (p.id) { attIds.push(p.id); continue; }  // patch34: link chip — bytes already server-side
        p.uploading = true;
        renderAttachChips();
        const uj = await sendFile(p.file, {
          conversation_id: conv,
          name: p.file.name,
          mime: p.file.type || 'application/octet-stream',
          source: p.src
        }, (share) => { p.share = share; renderAttachChips(); });
        p.id = uj.id;
        attIds.push(uj.id);
      }
      clearPending();
      msgInput.value = '';
      autosize();
      refreshSendFace();
      abortCtrl = new AbortController();
      const resp = await fetch('api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ conversation_id: conv || '', message: text, attachments: attIds, off_web: qsState.web ? undefined : true, off_shell: qsState.shell ? undefined : true }),   // P1-I/S03: '' = server mints
        signal: abortCtrl.signal
      });
      if (resp.status === 409) {
        udiv.remove();
        flashNote((window.AGENT || 'your agent') + ' is still working on the previous message — showing live.');
        refreshSendFace();
        streaming = false;
        attachStream(conv);
        return;
      }
      if (resp.status === 503) {
        let em = 'The model key is not configured yet.';
        try { em = (await resp.json()).error || em; } catch (e2) {}
        throw new Error('NOKEY: ' + em);
      }
      if (!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = '';
      let cur = 'message';
      let dataLines = [];

      const dispatch = () => {
        if (!dataLines.length) return;
        let payload;
        try { payload = JSON.parse(dataLines.join(NL)); } catch (e) { dataLines = []; return; }
        dataLines = [];
        if (cur === 'status') {
          if (payload.approval) apvCard(payload.approval);
          if (typeof payload.elapsed === 'number') { think._base = payload.elapsed; } // TIMER-RESYNC-20261022
          if (think.isConnected && payload.phase && payload.phase.length > 12) {
            think.querySelector('.tlabel').textContent = payload.phase;
          }
        } else if (cur === 'reasoning') {
          // patch16: standalone timeline card, not the in-bubble drawer.
          // A tool event since the last delta (thinkAfter) opens a new card.
          if (payload.content) {
            if (!thinkCur || thinkAfter) { liveOff(); thinkCur = mkThinkCard(); thinkCur.div.classList.add('live'); think.remove(); scrollBottom(); }
            thinkAfter = false;
            thinkCur.add(payload.content);
            scrollBottom();
          }
        } else if (cur === 'message') {
          const b = ensureBubble();
          if (payload.content) { b.body.textContent += payload.content; scrollBottom(); }
        } else if (cur === 'tool_args') {
          bubble = null;  // U42
          thinkAfter = true; // patch16: next reasoning delta opens a new card
          var _ta = (payload.idx !== undefined) ? argChips[payload.idx] : null;
          if (_ta) { _ta.setArgs(String(payload.arguments || '')); }
          else if (payload.name) { var _nc = addToolChip(payload.name, fmtToolArgs(payload.arguments), true, payload.arguments); chips.push(_nc); if (payload.idx !== undefined) argChips[payload.idx] = _nc; }
          scrollBottom();
        } else if (cur === 'tool_call') {
          bubble = null;  // U42
          thinkAfter = true; // patch16
          var _tc = (payload.idx !== undefined) ? argChips[payload.idx] : null;
          if (_tc) { _tc.setArgs(String(payload.arguments || '')); delete argChips[payload.idx]; }
          else { chips.push(addToolChip(payload.name, fmtToolArgs(payload.arguments), undefined, payload.arguments)); }
          scrollBottom();
        } else if (cur === 'tool_result') {
          apvClear();
          bubble = null;  // U42: denied/malformed paths emit ONLY a result; text after it starts a new block
          for (let i = chips.length - 1; i >= 0; i--) {
            const c = chips[i];
            if (c.running && (!payload.name || c.name === payload.name)) {
              c.addResult(String(payload.result || ''));
              if (payload.sent_file && c.setFile) c.setFile(payload.sent_file); // U43
              if (payload.name === 'send_file' && payload.sent_file) {
                const acT = attChipsFor({ attachments: [payload.sent_file] });
                if (acT) c.wrap.appendChild(acT);
              }
              scrollBottom();
              break;
            }
          }
        } else if (cur === 'error') {
          const b = ensureBubble();
          sweepArgChips();
          b.body.textContent += (b.body.textContent ? NL : '') + '[Error: ' + (payload.message || 'unknown') + ']';
          scrollBottom();
        } else if (cur === 'stopped') {
          apvClear();
          const b = ensureBubble();
          sweepArgChips();
          b.body.textContent += (b.body.textContent ? NL : '') + '⏹ Stopped — partial answer saved. Follow-ups pick up from here.';
          scrollBottom();
        } else if (cur === 'done') {
          sweepArgChips();
          if (payload.conversation_id) currentConv = payload.conversation_id;
          if (payload.usage) replyUse(ensureBubble(), payload.usage);
          if (payload.title) { const _f16el = convList.querySelector('.conv-item.active .ct'); if (_f16el) _f16el.textContent = payload.title; }
          if (payload.title && currentConv) convTitles.set(currentConv, payload.title);
          pillRefresh();
          if (payload.est_tokens) { ctxBudget = payload.context_budget || ctxBudget; _refreshCtx27(currentConv); }  // PATCH43/U27: badge = context usage from the daemon painter, not the prompt-inclusive turn est
          if (payload.attachments && payload.attachments.length) {
            const fb = ensureBubble();
            const acF = attChipsFor({ attachments: payload.attachments });
            if (acF) fb.body.parentElement.insertBefore(acF, fb.body); /* B-13: same row-theft fix as the history path */
          }
          scrollBottom(true);
        }
      };

      while (true) {
        const r = await reader.read();
        if (r.done) break;
        buf += dec.decode(r.value, { stream: true });
        let idx;
        while ((idx = buf.indexOf(NL)) >= 0) {
          const line = buf.slice(0, idx);
          buf = buf.slice(idx + 1);
          if (line === '') dispatch();
          else if (line.indexOf('event:') === 0) cur = line.slice(6).trim();
          else if (line.indexOf('data:') === 0) dataLines.push(line.slice(5).replace(/^ /, ''));
        }
      }
      dispatch();
    } catch (e) {
      if (String(e.message).indexOf('Upload failed') === 0) {
        udiv.remove();
        flashNote(String(e.message));
      } else if (e.name === 'AbortError') {
        think.remove();
        const b = bubble || addAssistantMsg('');
        b.body.textContent += (b.body.textContent ? NL : '') + '⏹ Stopped — the call was cut off. Follow-ups pick up from here.';
        scrollBottom();
      } else if (String(e.message).indexOf('NOKEY: ') === 0) {
        think.remove();
        const b = addAssistantMsg('');
        const nk = document.createElement('div');
        nk.className = 'nokey';
        nk.innerHTML = '<div class="nk-t">No model key configured</div>' +
          '<div class="nk-b">' + String(e.message.slice(7)).replace(/</g, '&lt;') + '</div>' +
          '<a class="nk-l" href="settings">Open Settings &rarr; Model &rarr; paste your key</a>';
        b.body.appendChild(nk);
        scrollBottom();
      } else {
        think.remove();
        const b = addAssistantMsg('');
        b.body.textContent = '[Connection error: ' + e.message + ']';
        scrollBottom();
      }
    }
    think.remove();  // U37b: zombie chip never survives a finished turn
    liveOff();
    // U42: markdown-render and prune EVERY block bubble, not just the last.
    bubbleArr.forEach(function (bb) {
      if (bb.body.textContent) mdInto(bb.body);
      if (!bb.body.textContent && !bb.thoughts.textContent) { bb.div.remove(); return; }
      if (bb.thoughts.textContent === '') bb.det.remove();
    });
    abortCtrl = null;
    streaming = false;
    refreshSendFace();
    flushQueue();
    loadConversations();
    msgInput.focus();
  })();
}

/* ── P3.6d: re-attach to an in-flight generation (reload = no-op) ──
   Self-contained SSE consumer on purpose: the proven send() path is not
   touched. Shared-extraction refactor is P5 tech debt. */
async function attachStream(id) {
  if (streaming || !id || id !== currentConv) return;
  let resp;
  try {
    resp = await fetch('api/stream/' + id);
  } catch (e) { return; }
  if (!resp.ok) return;
  const ct = resp.headers.get('content-type') || '';
  if (ct.indexOf('application/json') >= 0) {
    try { if (!(await resp.json()).active) return; } catch (e) { return; }
  }
  if (!resp.body) return;
  streaming = true;
  refreshSendFace();
  const think = addThinking();
  thinkCur = null;
  thinkAfter = false;
  scrollBottom(true);
  let bubble = null; const bubbleArr = [];
  const ensureBubble = () => {
    if (bubble) return bubble;
    think.remove();
    // U42: a tool card closes the current text block; the next delta opens a
    // fresh continuation bubble so DOM order equals what actually happened.
    bubble = addAssistantMsg('', bubbleArr.length > 0);
    bubbleArr.push(bubble);
    return bubble;
  };
  const chips = [];
  argChips = {};
  try {
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let cur = 'message';
    let dataLines = [];
      const dispatch = () => {
        if (!dataLines.length) return;
        let payload;
        try { payload = JSON.parse(dataLines.join(NL)); } catch (e) { dataLines = []; return; }
        dataLines = [];
        if (cur === 'status') {
          if (payload.approval) apvCard(payload.approval);
          if (typeof payload.elapsed === 'number') { think._base = payload.elapsed; } // TIMER-RESYNC-20261022
          if (think.isConnected && payload.phase && payload.phase.length > 12) {
            think.querySelector('.tlabel').textContent = payload.phase;
          }
        } else if (cur === 'reasoning') {
          // patch16: standalone timeline card, not the in-bubble drawer.
          // A tool event since the last delta (thinkAfter) opens a new card.
          if (payload.content) {
            if (!thinkCur || thinkAfter) { liveOff(); thinkCur = mkThinkCard(); thinkCur.div.classList.add('live'); think.remove(); scrollBottom(); }
            thinkAfter = false;
            thinkCur.add(payload.content);
            scrollBottom();
          }
        } else if (cur === 'message') {
          const b = ensureBubble();
          if (payload.content) { b.body.textContent += payload.content; scrollBottom(); }
        } else if (cur === 'tool_call') {
          bubble = null;  // U42
          thinkAfter = true; // patch16
          chips.push(addToolChip(payload.name, fmtToolArgs(payload.arguments), undefined, payload.arguments));
          scrollBottom();
        } else if (cur === 'tool_result') {
          apvClear();
          bubble = null;  // U42: denied/malformed paths emit ONLY a result; text after it starts a new block
          for (let i = chips.length - 1; i >= 0; i--) {
            const c = chips[i];
            if (c.running && (!payload.name || c.name === payload.name)) {
              c.addResult(String(payload.result || ''));
              if (payload.sent_file && c.setFile) c.setFile(payload.sent_file); // U43
              if (payload.name === 'send_file' && payload.sent_file) {
                const acT = attChipsFor({ attachments: [payload.sent_file] });
                if (acT) c.wrap.appendChild(acT);
              }
              scrollBottom();
              break;
            }
          }
        } else if (cur === 'error') {
          const b = ensureBubble();
          sweepArgChips();
          b.body.textContent += (b.body.textContent ? NL : '') + '[Error: ' + (payload.message || 'unknown') + ']';
          scrollBottom();
        } else if (cur === 'stopped') {
          apvClear();
          const b = ensureBubble();
          sweepArgChips();
          b.body.textContent += (b.body.textContent ? NL : '') + '⏹ Stopped — partial answer saved. Follow-ups pick up from here.';
          scrollBottom();
        } else if (cur === 'done') {
          sweepArgChips();
          if (payload.conversation_id) currentConv = payload.conversation_id;
          if (payload.usage) replyUse(ensureBubble(), payload.usage);
          if (payload.title) { const _f16el = convList.querySelector('.conv-item.active .ct'); if (_f16el) _f16el.textContent = payload.title; }
          if (payload.title && currentConv) convTitles.set(currentConv, payload.title);
          pillRefresh();
          if (payload.est_tokens) { ctxBudget = payload.context_budget || ctxBudget; _refreshCtx27(currentConv); }  // PATCH43/U27: badge = context usage from the daemon painter, not the prompt-inclusive turn est
          if (payload.attachments && payload.attachments.length) {
            const fb = ensureBubble();
            const acF = attChipsFor({ attachments: payload.attachments });
            if (acF) fb.body.parentElement.insertBefore(acF, fb.body); /* B-13: same row-theft fix as the history path */
          }
          scrollBottom(true);
        }
      };

      while (true) {
        const r = await reader.read();
        if (r.done) break;
        buf += dec.decode(r.value, { stream: true });
        let idx;
        while ((idx = buf.indexOf(NL)) >= 0) {
          const line = buf.slice(0, idx);
          buf = buf.slice(idx + 1);
          if (line === '') dispatch();
          else if (line.indexOf('event:') === 0) cur = line.slice(6).trim();
          else if (line.indexOf('data:') === 0) dataLines.push(line.slice(5).replace(/^ /, ''));
        }
      }
      dispatch();
  } catch (e) {
    think.remove();
    const b = addAssistantMsg('');
    b.body.textContent = '[Live view lost — refreshing...]';
    scrollBottom();
    setTimeout(() => { if (currentConv) loadMessages(currentConv); }, 800);
  }
  think.remove();  // U37b: same zombie-chip guard on the reattach path
  liveOff();
  bubbleArr.forEach(function (bb) {  // U42: same block-render pass on re-attach
      if (bb.body.textContent) mdInto(bb.body);
      if (!bb.body.textContent && !bb.thoughts.textContent) { bb.div.remove(); return; }
      if (bb.thoughts.textContent === '') bb.det.remove();
  });
  streaming = false;
  refreshSendFace();
  flushQueue();
  loadConversations();
  msgInput.focus();
}

sendBtn.addEventListener('click', send);
msgInput.addEventListener('input', () => { autosize(); refreshSendFace(); });
const isMobile = /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent);
msgInput.setAttribute('enterkeyhint', isMobile ? 'enter' : 'send');
msgInput.addEventListener('keydown', (e) => {
  if (e.key !== 'Enter') return;
  if (isMobile) return;
  if (!e.shiftKey) { e.preventDefault(); send(); }
});

/* ── empty-state suggestion chips ── */
document.querySelectorAll('.chip').forEach((ch) => {
  ch.addEventListener('click', () => {
    msgInput.value = ch.getAttribute('data-q');
    autosize();
    msgInput.focus();
  });
});

/* ── PATCH61/U44: conversation loops (Agora parity) ─────────────────────
   Owner-started repeat turns in THIS chat. Server tick runs the cycles;
   this side shows the pill, counts the seconds down locally (clock-drift
   tolerant: the display is pure next_fire - now), reloads the chat when a
   cycle lands (never while this tab is streaming), and offers stop. v1:
   cycles do not live-stream mid-turn — the pill polls and the messages
   appear when the cycle completes (or the tab streams over them). */
var _u44Timer = null, _u44State = null;
function u44esc(s){ var d = document.createElement('div'); d.textContent = String(s == null ? '' : s); return d.innerHTML; }
function cmLoopOpen() {
  if (!currentConv) { flashNote('send a message first - a loop needs a chat to run in'); return; }
  var bg = sheetBg(); bg.classList.add('on');
  var b = document.getElementById('tsheetBody'); b.textContent = '';
  b.appendChild(toolSheetEl('tsheet-title', 'Run loop — this chat'));
  b.appendChild(toolSheetEl('tsheet-sub', 'Every interval the agent posts a turn in THIS conversation and continues the work. Runs on your model, your tools, while you are away. Stop anytime from the pill.'));
  // NOTE: this hunk is a raw string - the \u escapes below are SINGLE-
  // backslash JS escapes and must stay that way (house style, P60 scar).
  function lab(t){ var l = toolSheetEl('tlabel', t); l.style.marginTop = '10px'; return l; }
  b.appendChild(lab('every (seconds, 10 - 604800)'));
  var iv = document.createElement('input'); iv.id = 'loIv'; iv.type = 'number'; iv.min = '10'; iv.max = '604800'; iv.value = '60'; iv.style.width = '100%'; b.appendChild(iv);
  b.appendChild(lab('max cycles (1 - 100)'));
  var mc = document.createElement('input'); mc.id = 'loMc'; mc.type = 'number'; mc.min = '1'; mc.max = '100'; mc.value = '10'; b.appendChild(mc);
  b.appendChild(lab('prompt each cycle (blank = "Continue.")'));
  var pr = document.createElement('textarea'); pr.id = 'loPr'; pr.rows = 3; pr.placeholder = 'Continue.'; pr.style.width = '100%'; pr.style.boxSizing = 'border-box'; b.appendChild(pr);
  var er = document.createElement('div'); er.className = 'loerr'; er.id = 'loErr'; b.appendChild(er);
  var bar = document.createElement('div'); bar.className = 'loacts';
  var go = document.createElement('button'); go.className = 'btn'; go.textContent = 'start loop';
  var cx = document.createElement('button'); cx.className = 'btn'; cx.textContent = 'cancel';
  go.addEventListener('click', function () {
    var body = { conv_id: currentConv, interval_secs: Number(iv.value || 0), max_cycles: Number(mc.value || 0), prompt: pr.value || '' };
    fetch('api/loops/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (x) {
        if (!x.ok) { er.textContent = (x.j && x.j.error) || 'could not start loop'; return; }
        closeSheet(); u44Poll(true); flashNote('loop started - first cycle in ' + body.interval_secs + 's');
      }).catch(function () { er.textContent = 'network hiccup - loop not started'; });
  });
  cx.addEventListener('click', function () { closeSheet(); });
  bar.appendChild(go); bar.appendChild(cx); b.appendChild(bar);
}
function u44fmt(iv) {
  iv = Math.max(0, Math.round(iv));
  var d = Math.floor(iv / 86400), h = Math.floor((iv % 86400) / 3600), m = Math.floor((iv % 3600) / 60), s = iv % 60;
  if (d) return d + 'd ' + h + 'h';
  if (h) return h + 'h ' + m + 'm';
  return m + ':' + (s < 10 ? '0' : '') + s;
}
function u44renderPill() {
  var pill = $('loopPill'), tx = $('loopPillTxt');
  if (!pill || !tx) return;
  var L = _u44State && _u44State.status === 'active' ? _u44State : null;
  if (!L) { pill.classList.remove('show'); pill.hidden = true; return; }
  pill.hidden = false; pill.classList.add('show');
  var left = Math.max(0, Math.round((L.next_fire || 0) - Date.now() / 1000));
  tx.textContent = 'Next in ' + u44fmt(left) + ' · Cycle ' + (L.cycles_done || 0) + '/' + L.max_cycles;
  tx.title = 'prompt: ' + ((L.prompt || 'Continue.').slice(0, 200) + ((L.prompt || '').length > 200 ? '…' : '')) + ' · every ' + u44fmt(L.interval_secs) + ' · last: ' + (L.last_result || 'not run yet');
}
async function u44Poll(force) {
  if (!currentConv) { _u44State = null; u44renderPill(); return; }
  try {
    const r = await fetch('api/loops?conv=' + encodeURIComponent(currentConv));
    if (!r.ok) return;
    const j = await r.json();
    if (!j || !currentConv) return;
    var act = (j.loops || []).filter(function (L) { return L.status === 'active'; })[0] || null;
    var prev = _u44State; _u44State = act;
    if (force || (act && (!prev || prev.id !== act.id))) u44renderPill();
    if (act) {
      // a cycle landed since the last look -> reload, but never stomp a live
      // stream on this tab (the stream already paints the turn).
      if (prev && prev.id === act.id && (act.cycles_done || 0) > (prev.cycles_done || 0) && !streaming) loadMessages(currentConv);
    } else if (force) {
      u44renderPill();
    } else if (prev && prev.id && !streaming) {
      // loop ended (done or stopped) while we watched -> one final reload so
      // the last cycle's turn is on screen.
      loadMessages(currentConv);
    }
  } catch (e) {}
}
setInterval(function () { u44renderPill(); }, 1000);      // pure clock math - cheap
setInterval(function () { if (currentConv) u44Poll(false); }, 5000);
if ($('cmLoop')) $('cmLoop').addEventListener('click', function () { exportPop.hidden = true; cmLoopOpen(); });
if ($('loopStop')) $('loopStop').addEventListener('click', function () {
  if (!_u44State) { u44Poll(true); return; }
  fetch('api/loops/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conv_id: _u44State.conv_id, action: 'stop' }) })
    .then(function (r) { return r.json(); })
    .then(function () { _u44State = null; u44renderPill(); })
    .catch(function () {});
});

/* ── export ── */
exportBtn.addEventListener('click', (e) => {
  e.stopPropagation();
  exportPop.hidden = !exportPop.hidden; if (!exportPop.hidden) { closeCpops(); }
});
document.addEventListener('click', (e) => {
  exportPop.hidden = true;
  if (!convSearch.hidden && !convSearch.contains(e.target)) convSearch.hidden = true;
  if (!sysPop.hidden && !sysPop.contains(e.target)) sysPop.hidden = true;
});

async function doExport(fmt) {
  if (!currentConv) return;
  exportPop.hidden = true;
  try {
    const r = await fetch('api/conversations/' + currentConv + '/export?fmt=' + fmt);
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'cairn-' + currentConv.slice(0, 8) + (fmt === 'json' ? '.json' : '.md');
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  } catch (err) {
    const b = addAssistantMsg('');
    b.body.textContent = '[Export failed: ' + err.message + ']';
    scrollBottom();
  }
}
$('mdBtn').addEventListener('click', () => doExport('md'));
$('jsonBtn').addEventListener('click', () => doExport('json'));
/* -- U (patch15): conversation menu - in-chat search / system notes / fork -- */
const convSearch = $('convSearch'), sysPop = $('sysPop');
function csSearch() {
  const q = $('csQ').value.trim().toLowerCase();
  const box = $('csRes'), msg = $('csMsg');
  box.textContent = '';
  msg.hidden = true;
  if (q.length < 2) { msg.hidden = false; msg.textContent = 'type at least 2 characters'; return; }
  const els = Array.prototype.slice.call(chatCol.querySelectorAll('.msg'));
  const hits = [];
  els.forEach(function (el) {
    const t = (el.textContent || '').toLowerCase();
    const i = t.indexOf(q);
    if (i >= 0) hits.push([el, i]);
  });
  if (!hits.length) { msg.hidden = false; msg.textContent = 'no matches in this conversation'; return; }
  msg.hidden = false;
  msg.textContent = hits.length + ' match' + (hits.length === 1 ? '' : 'es') + (hits.length > 40 ? ' (showing first 40)' : '');
  hits.slice(0, 40).forEach(function (h) {
    const raw = h[0].textContent || '';
    const i = raw.toLowerCase().indexOf(q);
    const from = Math.max(0, i - 40);
    const btn = document.createElement('button');
    btn.className = 'pop-item';
    btn.style.minHeight = '38px';
    btn.style.fontSize = '13px';
    btn.textContent = (from > 0 ? '...' : '') + raw.slice(from, i + q.length + 70) + (i + q.length + 70 < raw.length ? '...' : '');
    btn.addEventListener('click', function () {
      convSearch.hidden = true;
      h[0].scrollIntoView({ behavior: 'smooth', block: 'center' });
      h[0].style.outline = '1px solid var(--accent)';
      setTimeout(function () { h[0].style.outline = ''; }, 2200);
    });
    box.appendChild(btn);
  });
}
let csTimer = null;
$('csQ').addEventListener('input', function () { clearTimeout(csTimer); csTimer = setTimeout(csSearch, 200); });
$('cmSearch').addEventListener('click', function (e) {
  e.stopPropagation();
  if (!currentConv) return;
  sysPop.hidden = true;
  exportPop.hidden = true;
  convSearch.hidden = !convSearch.hidden;
  if (!convSearch.hidden) { $('csQ').focus(); csSearch(); }
});
let sysConv = null;
$('cmSys').addEventListener('click', function (e) {
  e.stopPropagation();
  if (!currentConv) return;
  convSearch.hidden = true;
  exportPop.hidden = true;
  if (!sysPop.hidden) { sysPop.hidden = true; return; }
  sysConv = currentConv;
  $('sysNote').textContent = 'loading...';
  sysPop.hidden = false;
  fetch('api/conv/sysprompt', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: sysConv }) })
    .then(function (r) { return r.json(); })
    .then(function (d) { if (sysConv === currentConv) { $('sysTxt').value = (d && d.text) || ''; $('sysNote').textContent = 'notes ride this chat prompt on your next messages'; } })
    .catch(function () { $('sysNote').textContent = 'could not load'; });
});
$('sysSave').addEventListener('click', function () {
  if (!sysConv || sysConv !== currentConv) { $('sysNote').textContent = 'conversation changed - reopen the menu'; return; }
  $('sysNote').textContent = 'saving...';
  fetch('api/conv/sysprompt', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: sysConv, text: $('sysTxt').value }) })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (x) { $('sysNote').textContent = x.ok ? 'saved' : ('failed: ' + ((x.j && x.j.error) || 'unknown')); })
    .catch(function () { $('sysNote').textContent = 'save failed (network)'; });
});
$('cmFork').addEventListener('click', function () {
  if (!currentConv || streaming) return;
  const src = currentConv;
  if (!window.confirm('Fork this conversation? The copy becomes a NEW conversation with the same history and files. The original stays untouched.')) return;
  exportPop.hidden = true;
  fetch('api/conv/fork', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: src }) })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (x) {
      if (x.ok && x.j && x.j.conversation_id) { switchConv(x.j.conversation_id); }
      else { const b = addAssistantMsg(''); b.body.textContent = '[Fork failed: ' + ((x.j && x.j.error) || 'unknown') + ']'; }
    })
    .catch(function () { const b = addAssistantMsg(''); b.body.textContent = '[Fork failed: network]'; });
});

/* ── boot ── */
(async () => {
  try {
    const s = await (await fetch('api/settings')).json();
    if (s && s.context_budget) ctxBudget = s.context_budget;  // PATCH41/U25: pill knows the budget from the first paint
    applyTheme(s.theme || THEME_DEFAULT);
  } catch (e) { applyTheme(THEME_DEFAULT); }
  const data = await loadConversations();
  if (data && data.length) await switchConv(data[0].id);
})();

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('sw.js').catch(() => {});
  });
}
