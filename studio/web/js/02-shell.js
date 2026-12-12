/* Shell: router, sidebar, top bar, render loop, event delegation, keyboard. */
const PLACES = [
  {id: 'home', label: 'Home', icon: 'home', job: 'One glance at today: what is not marked yet, which ideas need you, and how GitRadar is doing.'},
  {id: 'today', label: "Today's finds", icon: 'finds', job: 'The repos GitRadar picked for you this morning. Give each one a mark: Useful, Tried, Not for me or Already known.'},
  {id: 'ideas', label: 'Ideas', icon: 'ideas', job: 'Your product ideas, most important first. Open one to see its brief, its evidence, a plan and its history.'},
  {id: 'library', label: 'Library', icon: 'library', job: 'The repos in your library: what each one is, why it matters, its status and its tags.'},
  {id: 'search', label: 'Search', icon: 'search', job: 'Find anything: repos, ideas and notes. Save searches you repeat.'},
  {id: 'collections', label: 'Collections', icon: 'collections', job: 'Your own groupings of repos and ideas, for anything you want to keep together.'},
  {id: 'interests', label: 'Interests', icon: 'interests', job: 'The topics GitRadar watches for you, how much each one counts, and what each brought in.'},
  {id: 'activity', label: 'Activity', icon: 'activity', job: 'How GitRadar is doing: daily runs, library refreshes, the weekly score and your marks.'},
  {id: 'settings', label: 'Settings', icon: 'settings', job: 'Where GitRadar looks, which model writes its notes, when it runs, and what it keeps.'},
];
const PLACE = Object.fromEntries(PLACES.map(p => [p.id, p]));
const VIEWS = {};
let ROUTE = {place: 'home', parts: [], q: new URLSearchParams()};
const NAV_STACK = [];

function parseRoute() {
  const h = decodeURI(location.hash.replace(/^#\/?/, ''));
  const [path, query] = h.split('?');
  const parts = path.split('/').filter(Boolean);
  const place = PLACE[parts[0]] ? parts[0] : 'home';
  return {place, parts: parts.slice(1).map(decodeURIComponent), q: new URLSearchParams(query || '')};
}
function go(hash) { if (location.hash === hash) { render(); return; } location.hash = hash; }
let navBack = false;
function goBack() {
  if (NAV_STACK.length > 1) { NAV_STACK.pop(); navBack = true; history.back(); return; }
  const c = crumbs(); const parent = c.length > 1 ? c[c.length - 2].href : '#/home';
  go(parent);
}
function placeCount(id) {
  if (id === 'today') return D.finds[D.today].filter(f => !markOf(f.full_name)).length;
  if (id === 'ideas') return allIdeas().length;
  if (id === 'library') return libraryTotal();
  if (id === 'collections') return S.collections.length;
  if (id === 'interests') return S.interests.length;
  return null;
}
function renderSide() {
  $('#side').innerHTML = `
    <div class="brand"><span class="mark">${icon('interests')}</span>GitRadar</div>
    <nav class="nav" aria-label="Places">
      ${PLACES.map((p, i) => `${i === 1 || i === 6 ? '<div class="sep" role="separator"></div>' : ''}<a href="#/${p.id}" ${ROUTE.place === p.id ? 'aria-current="page"' : ''} data-place="${p.id}">${icon(p.icon)}<span>${p.label}</span>${placeCount(p.id) ? `<span class="count">${n(placeCount(p.id))}</span>` : ''}</a>`).join('')}
    </nav>
    <div class="side-foot">
      <button data-act="shortcuts">${icon('keyboard')}Keyboard shortcuts<kbd>?</kbd></button>
      <button data-act="tour">${icon('info')}Welcome tour</button>
    </div>`;
}
function crumbs() {
  const v = VIEWS[ROUTE.place];
  const base = [{label: PLACE[ROUTE.place].label, href: '#/' + ROUTE.place}];
  return v && v.crumbs ? base.concat(v.crumbs(ROUTE) || []) : base;
}
function renderTop() {
  const c = crumbs(); const unread = unreadCount();
  $('#app').classList.toggle('agent-open', !!AGENT.open); /* the top bar gives its room to the breadcrumb while the panel is open */
  $('#topbar').innerHTML = `
    <div class="histbtns">
      <button class="btn ghost icon" data-act="back" aria-label="Back" title="Back (Alt+Left)">${icon('back')}</button>
      <button class="btn ghost icon" data-act="forward" aria-label="Forward" title="Forward (Alt+Right)">${icon('forward')}</button>
    </div>
    <nav class="crumbs" aria-label="Breadcrumb">${c.map((x, i) => i === c.length - 1 ? `<span class="cur" aria-current="page">${esc(x.label)}</span>` : `<a href="${x.href}">${esc(x.label)}</a>${icon('right')}`).join('')}</nav>
    <form class="gsearch" role="search" data-submit="gsearch">${icon('search')}
      <input id="gsearch" type="search" placeholder="Search repos, ideas, notes" aria-label="Search everything" autocomplete="off">
      <span class="hint"><kbd>Ctrl K</kbd></span>
    </form>
    <button class="btn" data-act="check" aria-label="Run idea check" title="Run idea check (Ctrl I)">${icon('run')}<span class="lbl">Run idea check</span></button>
    <span class="bellwrap"><button class="btn ghost icon" data-act="notifs" aria-label="Notifications${unread ? ', ' + unread + ' unread' : ''}" title="Notifications">${icon('bell')}</button>${unread ? `<span class="badge-n" aria-hidden="true">${unread}</span>` : ''}</span>
    <button class="btn ${AGENT.open ? '' : 'ghost'}" data-act="agent" aria-pressed="${AGENT.open}">${icon('agent')}Ask agent</button>`;
}

let lastPlaceKey = '';
function render() {
  ROUTE = parseRoute();
  document.documentElement.dataset.theme = S.settings.theme === 'system' ? (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark') : S.settings.theme;
  const keep = {}; $$('[data-scroll]').forEach(el => { keep[el.dataset.scroll] = el.scrollTop; });
  const content = $('#content'); const contentTop = content.scrollTop;
  const active = document.activeElement; const activeId = active && active.id; const selStart = active && active.selectionStart;
  renderSide(); renderTop();
  const v = VIEWS[ROUTE.place];
  let html;
  try { html = v.render(ROUTE); } catch (e) { console.warn(e); html = errorView(e); }
  content.innerHTML = html;
  const placeKey = location.hash.split('?')[0];
  if (placeKey === lastPlaceKey) { content.scrollTop = contentTop; $$('[data-scroll]').forEach(el => { if (keep[el.dataset.scroll] != null) el.scrollTop = keep[el.dataset.scroll]; }); }
  else { content.scrollTop = 0; }
  lastPlaceKey = placeKey;
  if (v.after) v.after(ROUTE);
  hideTip(); clampAll(content);
  if (activeId && document.getElementById(activeId) && activeId !== 'gsearch') {
    const el = document.getElementById(activeId); el.focus();
    if (selStart != null && el.setSelectionRange) try { el.setSelectionRange(selStart, selStart); } catch (e) {}
  }
  document.title = crumbs().map(c => c.label).reverse().join(' . ') + ' . GitRadar';
  renderAgent();
}
function errorView(e) {
  return `<div class="page"><div class="note bad">${icon('bad')}<div class="grow"><strong>This page could not be shown.</strong><div>${esc(e && e.message)}</div></div><a class="btn sm" href="#/home">Go to Home</a></div></div>`;
}

/* ---- delegated events ---- */
const ACT = {}, CHG = {}, INP = {}, SUB = {};
document.addEventListener('click', e => {
  const a = e.target.closest('[data-act]');
  const ctl = e.target.closest('input,select,textarea,label,a,button');
  if (a && ctl && ctl !== a && a.contains(ctl)) return; /* an inner control wins over its row */
  if (a && !a.disabled) { e.preventDefault(); ACT[a.dataset.act] ? ACT[a.dataset.act](a, e) : console.warn('no action', a.dataset.act); return; }
  const h = e.target.closest('[data-href]');
  if (h && !e.target.closest('a,button,input,select,label,textarea')) { go(h.dataset.href); }
});
document.addEventListener('change', e => { const a = e.target.closest('[data-change]'); if (a && CHG[a.dataset.change]) CHG[a.dataset.change](a, e); });
document.addEventListener('input', e => { const a = e.target.closest('[data-input]'); if (a && INP[a.dataset.input]) INP[a.dataset.input](a, e); });
document.addEventListener('submit', e => { const f = e.target.closest('[data-submit]'); if (f) { e.preventDefault(); SUB[f.dataset.submit] && SUB[f.dataset.submit](f, e); } });
/* Inside Hermes Desktop the studio sits in a sandboxed frame that may not open windows, so a link
   meant for a new tab asks the page around it to open it (the desktop half opens web links only). */
if (window.parent !== window) {
  document.addEventListener('click', e => {
    const a = e.target.closest('a[target="_blank"]');
    if (!a || !/^https?:/.test(a.href)) return;
    e.preventDefault();
    window.parent.postMessage({type: 'gitradar-studio:open', url: a.href}, '*');
  }, true);
}

ACT.back = () => goBack();
ACT.forward = () => history.forward();
SUB.gsearch = f => { const q = f.querySelector('input').value.trim(); go('#/search' + (q ? '?q=' + encodeURIComponent(q) : '')); };

/* ---- keyboard: one table drives both handlers and the shortcuts sheet ---- */
const BINDINGS = [
  {scope: 'Everywhere', keys: ['Ctrl', 'K'], label: 'Open the command palette'},
  {scope: 'Everywhere', keys: ['/'], label: 'Search everything'},
  {scope: 'Everywhere', keys: ['Ctrl', 'J'], label: 'Open or close Ask agent'},
  {scope: 'Everywhere', keys: ['Ctrl', 'I'], label: 'Run an idea check'},
  {scope: 'Everywhere', keys: ['?'], label: 'Show keyboard shortcuts'},
  {scope: 'Everywhere', keys: ['U'], label: 'Undo the last change'},
  {scope: 'Everywhere', keys: ['Esc'], label: 'Close the top layer'},
  {scope: 'Everywhere', keys: ['Alt', 'Left'], label: 'Back'},
  {scope: 'Everywhere', keys: ['G', 'then a letter'], label: 'Go to: H home, T finds, I ideas, L library, S search, C collections, N interests, A activity'},
  {scope: "Today's finds", keys: ['J', 'K'], label: 'Next or previous find'},
  {scope: "Today's finds", keys: ['1', '2', '3', '4'], label: 'Mark useful, tried, not for me, already known'},
  {scope: "Today's finds", keys: ['X'], label: 'Select for bulk marking or compare'},
  {scope: "Today's finds", keys: ['C'], label: 'Compare the selected finds'},
  {scope: "Today's finds", keys: ['A'], label: 'Add the find to an idea'},
  {scope: "Today's finds", keys: ['Space'], label: 'Preview the find'},
  {scope: 'Ideas', keys: ['J', 'K'], label: 'Move through the list'},
  {scope: 'Ideas', keys: ['Enter'], label: 'Open the idea'},
  {scope: 'Ideas', keys: ['N'], label: 'New idea'},
  {scope: 'Ideas', keys: ['R'], label: 'Which matters more? (compare two ideas)'},
  {scope: 'Library', keys: ['J', 'K'], label: 'Move through the list'},
  {scope: 'Library', keys: ['X'], label: 'Select a page'},
  {scope: 'Library', keys: ['Enter'], label: 'Open the page'},
];
const PLACE_KEYS = {h: 'home', t: 'today', i: 'ideas', l: 'library', s: 'search', c: 'collections', n: 'interests', a: 'activity', e: 'settings'};
let gPending = 0;
const PLACE_KEYDOWN = {};
document.addEventListener('keydown', e => {
  const t = e.target; const inField = t && (t.matches('input,textarea,select') || t.isContentEditable);
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); return; }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'j') { e.preventDefault(); toggleAgent(); return; }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'i') { e.preventDefault(); openCheck(); return; }
  if (e.key === 'Escape') { if (closeTopLayer()) { e.preventDefault(); return; } if (inField) { t.blur(); return; } }
  if (e.altKey && e.key === 'ArrowLeft') { e.preventDefault(); goBack(); return; }
  if (e.altKey && e.key === 'ArrowRight') { e.preventDefault(); history.forward(); return; }
  if (inField || e.ctrlKey || e.metaKey || e.altKey) return;
  if (LAYER.modal) { if (LAYER.modal.onKey) LAYER.modal.onKey(e); return; }
  const k = e.key;
  if (gPending && Date.now() - gPending < 1200) { gPending = 0; const p = PLACE_KEYS[k.toLowerCase()]; if (p) { e.preventDefault(); go('#/' + p); } return; }
  if (k === 'g') { gPending = Date.now(); return; }
  if (k === '?') { e.preventDefault(); openShortcuts(); return; }
  if (k === '/') { e.preventDefault(); $('#gsearch').focus(); return; }
  if (k === 'u') { e.preventDefault(); undoLast(); return; }
  const h = PLACE_KEYDOWN[ROUTE.place]; if (h) h(e);
});

window.addEventListener('hashchange', () => {
  if (!navBack) NAV_STACK.push(location.hash); navBack = false; closeModal(true); hidePeek(); closePopover(); render();
  const c = $('#content'); if (c && !LAYER.modal) c.focus({preventScroll: true});
});


/* ---- (i) term explanations: hover or focus shows, click pins; Esc or a click elsewhere closes ---- */
let tipFor = null, tipPinned = false;
function showTip(btn) {
  const t = $('#tip'); t.textContent = termText(btn.dataset.tip); t.hidden = false; tipFor = btn;
  btn.setAttribute('aria-describedby', 'tip');
  const r = btn.getBoundingClientRect(); const w = t.offsetWidth, h = t.offsetHeight;
  let top = r.bottom + 6; if (top + h > innerHeight - 8) top = Math.max(8, r.top - h - 6);
  t.style.top = top + 'px'; t.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width / 2 - 24)) + 'px';
}
function hideTip() {
  const t = $('#tip'); if (!t || t.hidden) return;
  t.hidden = true; if (tipFor) { tipFor.removeAttribute('aria-describedby'); tipFor.setAttribute('aria-expanded', 'false'); } tipFor = null; tipPinned = false;
}
ACT.tip = el => { if (tipFor === el && tipPinned) { hideTip(); return; } showTip(el); tipPinned = true; el.setAttribute('aria-expanded', 'true'); };
document.addEventListener('mouseover', e => { const b = e.target.closest('.tip'); if (b && !tipPinned && tipFor !== b) showTip(b); else if (!b && tipFor && !tipPinned) hideTip(); });
document.addEventListener('focusin', e => { const b = e.target.closest('.tip'); if (b) showTip(b); else if (tipFor && !tipPinned) hideTip(); });
document.addEventListener('mousedown', e => { if (tipFor && !e.target.closest('.tip') && !e.target.closest('#tip')) hideTip(); }, true);
document.addEventListener('scroll', () => { if (tipFor) hideTip(); }, true);
