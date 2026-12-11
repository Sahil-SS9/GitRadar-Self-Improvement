/* Layers: modal (one at a time), popover, peek, toasts, palette, shortcuts, tour, notifications, confirm,
   compare, pickers, new idea, which-matters-more. Each layer: one dismissal (Esc), focus returns to its opener. */
const LAYER = {modal: null, popover: null, opener: null, popOpener: null};

function openModal(html, opts = {}) {
  closeModal(true);
  LAYER.opener = document.activeElement;
  const root = $('#layer-root');
  root.innerHTML = `<div class="scrim ${opts.center ? 'center' : ''}" data-scrim="1"><div class="${opts.cls || 'dialog'}" role="dialog" aria-modal="true" aria-label="${attr(opts.label || '')}">${html}</div></div>`;
  const scrim = root.firstElementChild;
  scrim.addEventListener('mousedown', e => { if (e.target === scrim) closeModal(); });
  LAYER.modal = {el: scrim.firstElementChild, onClose: opts.onClose, onKey: opts.onKey, name: opts.name};
  const f = scrim.querySelector('[autofocus]') || scrim.querySelector('input,textarea,select,button.primary,button');
  if (f) { f.focus(); setTimeout(() => { if (document.activeElement !== f && scrim.contains(f)) f.focus(); }, 0); }
  return scrim.firstElementChild;
}
function closeModal(silent) {
  if (!LAYER.modal) return false;
  const m = LAYER.modal; LAYER.modal = null; $('#layer-root').innerHTML = '';
  if (m.onClose) m.onClose();
  if (!silent && LAYER.opener && document.contains(LAYER.opener)) LAYER.opener.focus();
  return true;
}
function closeTopLayer() {
  if (tipFor) { const b = tipFor; hideTip(); if (document.contains(b)) b.focus(); return true; }
  if (LAYER.modal) { closeModal(); return true; }
  if (LAYER.popover) { closePopover(); return true; }
  if (!$('#peek').hidden) { hidePeek(); return true; }
  if (AGENT.open && document.activeElement && $('#agent').contains(document.activeElement)) { toggleAgent(false); return true; }
  return false;
}
ACT.close = () => closeModal();

/* ---- popover anchored to its trigger ---- */
function openPopover(trigger, html, label) {
  closePopover(); LAYER.popOpener = trigger;
  const el = document.createElement('div'); el.className = 'popover'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', label);
  el.innerHTML = html; document.body.appendChild(el);
  const r = trigger.getBoundingClientRect(); const w = el.offsetWidth;
  el.style.top = (r.bottom + 6) + 'px'; el.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.right - w)) + 'px';
  LAYER.popover = el;
  setTimeout(() => document.addEventListener('mousedown', popOutside, true), 0);
  const f = el.querySelector('button,a'); if (f) f.focus();
}
function popOutside(e) { if (LAYER.popover && !LAYER.popover.contains(e.target) && !(LAYER.popOpener && LAYER.popOpener.contains(e.target))) closePopover(); }
function closePopover() {
  if (!LAYER.popover) return; LAYER.popover.remove(); LAYER.popover = null;
  document.removeEventListener('mousedown', popOutside, true);
  if (LAYER.popOpener && document.contains(LAYER.popOpener)) LAYER.popOpener.focus();
}

/* ---- toasts with undo (5 s), chrome only ---- */
function toast(text, undo) {
  const box = $('#toasts'); const el = document.createElement('div'); el.className = 'toast'; el.setAttribute('role', 'status');
  el.innerHTML = `<span>${esc(text)}</span>${undo ? '<button class="btn sm" type="button">Undo</button>' : ''}<button class="btn ghost icon sm" type="button" aria-label="Dismiss">${icon('x')}</button>`;
  const kill = () => el.remove();
  if (undo) el.querySelector('.btn:not(.ghost)').addEventListener('click', () => { kill(); undo(); });
  el.querySelector('.btn.ghost').addEventListener('click', kill);
  box.appendChild(el); while (box.children.length > 3) box.firstChild.remove();
  setTimeout(kill, 5000);
}

/* ---- repo hover preview ---- */
let peekTimer = null, peekFor = null;
function peekHtml(name) {
  const r = repo(name); if (!r) return '';
  const m = markOf(r.full_name);
  return `<h3>${esc(r.full_name)}</h3><div class="d">${esc(r.description || 'No description.')}</div>
    <dl class="facts small"><dt>Stars</dt><dd>${n(r.stars)}</dd><dt>Language</dt><dd>${esc(r.language || 'unknown')}</dd>
    <dt>Kind</dt><dd>${esc(classWord(r.classification))}</dd><dt>Your mark</dt><dd>${m ? esc(MARK[m].label) : 'Not marked'}</dd>
    <dt>In your library</dt><dd>${mainSlug(r) ? 'Yes' : 'Not yet'}</dd></dl>
    <p class="small ink2" style="margin:8px 0 0">Why it was picked: ${esc(pickedBecause(r))}</p>`;
}
function showPeek(anchor, name) {
  const p = $('#peek'); p.innerHTML = peekHtml(name); p.hidden = false; peekFor = anchor;
  const r = anchor.getBoundingClientRect(); const h = p.offsetHeight, w = p.offsetWidth;
  let top = r.bottom + 6; if (top + h > innerHeight - 8) top = Math.max(8, r.top - h - 6);
  p.style.top = top + 'px'; p.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.left)) + 'px';
}
function hidePeek() { const p = $('#peek'); if (p) p.hidden = true; peekFor = null; clearTimeout(peekTimer); }
document.addEventListener('mouseover', e => {
  const a = e.target.closest('[data-peek]');
  if (!a) { if (peekFor && !e.target.closest('#peek')) { clearTimeout(peekTimer); peekTimer = setTimeout(hidePeek, 150); } return; }
  if (a === peekFor) { clearTimeout(peekTimer); return; }
  clearTimeout(peekTimer); peekTimer = setTimeout(() => showPeek(a, a.dataset.peek), 400);
});

/* ---- confirm dialog ---- */
function confirmDialog({title, body, ok, danger, onOk}) {
  openModal(`<div class="dialog-head"><h2>${esc(title)}</h2></div><div class="dialog-body">${body}</div>
    <div class="dialog-foot"><button class="btn" data-act="close">Cancel</button><button class="btn ${danger ? 'danger solid' : 'primary'}" data-act="confirm-ok">${esc(ok)}</button></div>`, {label: title, center: true, name: 'confirm'});
  ACT['confirm-ok'] = () => { closeModal(); onOk(); };
}

/* ---- keyboard shortcuts sheet: generated from BINDINGS ---- */
function openShortcuts() {
  const scopes = [...new Set(BINDINGS.map(b => b.scope))];
  openModal(`<div class="dialog-head"><h2>Keyboard shortcuts</h2><button class="btn ghost icon" data-act="close" aria-label="Close">${icon('x')}</button></div>
    <div class="dialog-body"><div class="kbd-grid">${scopes.map(s => `<h3>${esc(s)}</h3>${BINDINGS.filter(b => b.scope === s).map(b => `<div class="krow"><span>${esc(b.label)}</span><span class="keys">${b.keys.map(k => k.startsWith('then') ? `<span class="muted small">${esc(k)}</span>` : `<kbd>${esc(k)}</kbd>`).join('')}</span></div>`).join('')}`).join('')}</div>
    <p class="muted small">Single-letter keys are switched off while you are typing in a box.</p></div>`, {cls: 'dialog wide', label: 'Keyboard shortcuts', name: 'shortcuts'});
}
ACT.shortcuts = () => openShortcuts();

/* ---- welcome tour: one sentence per place, skippable ---- */
function openTour(step = 0) {
  const loop = [
    ['finds', "Every morning GitRadar finds repos on GitHub that match your interests: these are today's finds."],
    ['useful', 'You mark each find: Useful, Tried, Not for me or Already known. One click or one key.'],
    ['interests', 'After 100 marks GitRadar learns what you like and puts those finds first.'],
    ['ideas', 'You keep your own product ideas in Ideas, in your order of importance.'],
    ['run', 'An idea check searches for repos that already do your idea, parts to build it from and people asking for it.'],
    ['activity', `The weekly score says how well that search works: in a test of ${D.score.outOf} ideas with known answers, it found ${D.score.latest}; the target is ${D.score.pass_}.`],
  ];
  const steps = [
    {title: 'How GitRadar works', body: `<p class="ink2" style="margin-top:0">Six steps, in the order they happen.</p>
      <ol class="loop">${loop.map(([ic, t]) => `<li>${icon(ic)}<span>${esc(t)}</span></li>`).join('')}</ol>`},
    {title: 'Where things are', body: `<p class="ink2" style="margin-top:0">Each place in the sidebar does one job.</p>
      <div class="tour-list">${PLACES.map(p => `<span class="nm">${icon(p.icon)}${p.label}</span><span class="ink2">${esc(p.job)}</span>`).join('')}</div>`},
    {title: 'At the top of every page', body: `<div class="tour-list">
      <span class="nm">${icon('search')}Search box</span><span class="ink2">Type anything and press Enter to search repos, ideas and notes.</span>
      <span class="nm">${icon('command')}Ctrl K</span><span class="ink2">Opens the command palette: go anywhere or do anything by typing its name.</span>
      <span class="nm">${icon('run')}Run idea check</span><span class="ink2">Describe an idea and GitRadar looks for repos that already do it.</span>
      <span class="nm">${icon('bell')}Notifications</span><span class="ink2">Runs, refreshes, finished checks and the weekly score.</span>
      <span class="nm">${icon('agent')}Ask agent</span><span class="ink2">Opens your Hermes agent on the right. It knows what you are looking at.</span>
      <span class="nm">${icon('info')}The (i) buttons</span><span class="ink2">Explain a word where you meet it: idea check, marks, weekly score, rank and so on.</span>
      <span class="nm">${icon('keyboard')}Shortcuts</span><span class="ink2">Press ? at any time to see every keyboard shortcut.</span></div>`},
  ];
  const s = steps[step];
  openModal(`<div class="dialog-head"><h2>${esc(s.title)}</h2><span class="muted small">Step ${step + 1} of ${steps.length}</span></div>
    <div class="dialog-body">${s.body}</div>
    <div class="dialog-foot"><button class="btn ghost" data-act="tour-skip">Skip tour</button><span class="grow"></span>
      ${step > 0 ? '<button class="btn" data-act="tour-prev">Previous</button>' : ''}
      ${step < steps.length - 1 ? '<button class="btn primary" data-act="tour-next" autofocus>Next</button>' : '<button class="btn primary" data-act="tour-done" autofocus>Start with Today\'s finds</button>'}</div>`,
  {cls: 'dialog mid', label: 'Welcome tour', center: true, name: 'tour', onClose: () => { S.tourDone = true; save(); }});
  ACT['tour-next'] = () => openTour(step + 1); ACT['tour-prev'] = () => openTour(step - 1);
}
ACT.tour = () => openTour(0);
ACT['tour-skip'] = () => { S.tourDone = true; save(); closeModal(); };
ACT['tour-done'] = () => { S.tourDone = true; save(); closeModal(true); go('#/today'); };

/* ---- notifications ---- */
ACT.notifs = el => {
  if (LAYER.popover) { closePopover(); return; }
  const list = notifications();
  openPopover(el, `<div class="dialog-head"><h2>Notifications</h2><button class="btn ghost sm" data-act="notifs-read">Mark all read</button></div>
    <div class="dialog-body">${list.map(x => `<div class="notif ${S.notifRead[x.id] ? '' : 'unread'}" data-act="notif-open" data-id="${x.id}" data-to="${x.href}" role="button" tabindex="0">
      ${icon(x.icon)}<div class="main"><div class="t">${esc(x.t)}</div><div class="ink2 small">${esc(x.d)}</div><div class="when">${esc(x.when)}</div></div></div>`).join('')}</div>`, 'Notifications');
};
ACT['notif-open'] = el => { S.notifRead[el.dataset.id] = true; save(); closePopover(); go(el.dataset.to); render(); };
ACT['notifs-read'] = () => { notifications().forEach(x => { S.notifRead[x.id] = true; }); save(); closePopover(); render(); };

/* ---- command palette ---- */
function paletteItems(q) {
  const items = [];
  PLACES.forEach(p => items.push({grp: 'Go to', label: p.label, icon: p.icon, run: () => go('#/' + p.id), keys: ['G', Object.keys(PLACE_KEYS).find(k => PLACE_KEYS[k] === p.id).toUpperCase()]}));
  [['Run an idea check', 'run', openCheck, ['Ctrl', 'I']], ['New idea', 'plus', openNewIdea, ['N']], ['Ask agent', 'agent', () => toggleAgent(true), ['Ctrl', 'J']],
    ['Which idea matters more?', 'sort', () => openPairwise(), ['R']], ['Keyboard shortcuts', 'keyboard', openShortcuts, ['?']], ['Welcome tour', 'info', () => openTour(0), []],
    ['Switch to light theme', 'sun', () => setTheme('light'), []], ['Switch to dark theme', 'moon', () => setTheme('dark'), []],
    ['Review possible duplicates', 'merge', () => go('#/library?dups=1'), []], ["See last week's score", 'activity', () => go('#/activity/scores'), []]]
    .forEach(([label, ic, run, keys]) => items.push({grp: 'Actions', label, icon: ic, run, keys}));
  ideasOrdered().forEach(i => items.push({grp: 'Ideas', label: i.title, d: i.pitch, icon: 'ideas', run: () => go('#/ideas/' + i.id)}));
  const ql = q.toLowerCase();
  if (ql.length > 1) {
    let k = 0;
    for (const r of REPOS.values()) {
      if ((r.full_name + ' ' + (r.description || '')).toLowerCase().includes(ql)) { items.push({grp: 'Repos', label: r.full_name, d: r.description, icon: 'library', run: () => go(repoHref(r.full_name))}); if (++k >= 8) break; }
    }
    items.push({grp: 'Search', label: `Search everything for "${q}"`, icon: 'search', run: () => go('#/search?q=' + encodeURIComponent(q))});
  }
  return ql ? items.filter(i => i.grp === 'Search' || i.grp === 'Repos' || (i.label + ' ' + (i.d || '')).toLowerCase().includes(ql)) : items.filter(i => i.grp !== 'Ideas' || ideasOrdered().indexOf(idea(i.label)) < 5);
}
function openPalette() {
  if (LAYER.modal && LAYER.modal.name === 'palette') { closeModal(); return; }
  let q = '', sel = 0, items = paletteItems('');
  const el = openModal(`<div class="pin">${icon('search')}<input id="pal-in" placeholder="Type a place, an action, an idea or a repo" aria-label="Type a place, action, idea or repo" autocomplete="off" autofocus></div><div class="plist" role="listbox" id="pal-list"></div>
    <div class="pfoot"><span><kbd>Enter</kbd> to run</span><span><kbd>Esc</kbd> to close</span></div>`, {cls: 'palette', label: 'Command palette', name: 'palette'});
  const list = $('#pal-list', el), input = $('#pal-in', el);
  const draw = () => {
    let grp = ''; list.innerHTML = items.map((it, i) => `${it.grp !== grp ? `<div class="grp">${esc(grp = it.grp)}</div>` : ''}<div class="pitem" role="option" id="pal-${i}" aria-selected="${i === sel}" data-i="${i}">${icon(it.icon)}<span>${esc(it.label)}</span><span class="d">${esc(it.d || '')}</span>${(it.keys || []).map(k => `<kbd>${esc(k)}</kbd>`).join('')}</div>`).join('') || '<div class="grp">Nothing yet for that. Press Enter to search everything.</div>';
    const s = $('#pal-' + sel, list); if (s) s.scrollIntoView({block: 'nearest'});
  };
  draw();
  input.addEventListener('input', () => { q = input.value; items = paletteItems(q); sel = 0; draw(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(items.length - 1, sel + 1); draw(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(0, sel - 1); draw(); }
    if (e.key === 'Enter') { e.preventDefault(); const it = items[sel]; closeModal(true); if (it) it.run(); else if (q) go('#/search?q=' + encodeURIComponent(q)); }
  });
  list.addEventListener('click', e => { const p = e.target.closest('.pitem'); if (!p) return; const it = items[+p.dataset.i]; closeModal(true); it.run(); });
  list.addEventListener('mousemove', e => { const p = e.target.closest('.pitem'); if (p && +p.dataset.i !== sel) { sel = +p.dataset.i; $$('.pitem', list).forEach(x => x.setAttribute('aria-selected', x === p)); } });
}
ACT.palette = () => openPalette();
function setTheme(t) { S.settings.theme = t; save(); render(); }

/* ---- compare 2 to 4 repos ---- */
function openCompare(names) {
  names = [...new Set(names)].slice(0, 4);
  if (names.length < 2) { toast('Pick two to four repos to compare', null); return; }
  const rs = names.map(repo);
  const rows = [
    ['What it is', r => r.description || 'No description'], ['Kind', r => classWord(r.classification)], ['Stars', r => n(r.stars)],
    ['Forks', r => n(r.forks)], ['Language', r => r.language || 'unknown'], ['Created', r => fdate(r.created)], ['Last push', r => fdate(r.pushed)],
    ['Open issues', r => n(r.issues)], ['Licence', r => r.license || 'unknown'], ['Why it was picked', r => pickedBecause(r)],
    ['Your mark', r => markOf(r.full_name) ? MARK[markOf(r.full_name)].label : 'Not marked'], ['In your library', r => mainSlug(r) ? 'Yes' : 'No']];
  const known = rs.filter(r => r.stars != null).sort((a, b) => b.stars - a.stars);
  const newest = rs.filter(r => r.created).sort((a, b) => b.created.localeCompare(a.created));
  const summary = [known.length ? `${known[0].full_name} has the most stars (${n(known[0].stars)}).` : '', newest.length > 1 ? `${newest[0].full_name} is the newest (created ${fdate(newest[0].created)}).` : '',
    rs.some(r => r.stars == null) ? 'Some figures are unknown because those repos came from a daily list, not the GitHub API.' : ''].filter(Boolean).join(' ');
  const html = diffOnly => `<div class="dialog-head"><h2>Compare ${rs.length} repos</h2>
      <label class="actions small"><input type="checkbox" id="cmp-diff" ${diffOnly ? 'checked' : ''}> Show differences only</label>
      <button class="btn ghost icon" data-act="close" aria-label="Close">${icon('x')}</button></div>
    <div class="dialog-body"><p class="ink2" style="margin-top:0">${esc(summary)}</p>
      <table class="compare"><thead><tr><th></th>${rs.map(r => `<td><a href="${repoHref(r.full_name)}" data-act="cmp-open" data-to="${repoHref(r.full_name)}">${esc(r.full_name)}</a></td>`).join('')}</tr></thead><tbody>
      ${rows.map(([label, f]) => { const vals = rs.map(f); const same = vals.every(v => v === vals[0]); if (diffOnly && same) return ''; return `<tr class="${same ? 'same' : ''}"><th>${label}${same ? '<div class="small muted">Same for all</div>' : ''}</th>${vals.map(v => `<td>${esc(v)}</td>`).join('')}</tr>`; }).join('')}
      </tbody></table></div>
    <div class="dialog-foot"><button class="btn" data-act="cmp-ask">${icon('agent')}Ask agent about these</button><button class="btn" data-act="cmp-collect">${icon('folderplus')}Add all to a collection</button><button class="btn primary" data-act="close">Done</button></div>`;
  const el = openModal(html(false), {cls: 'dialog wide', label: 'Compare repos', name: 'compare'});
  el.addEventListener('change', e => { if (e.target.id === 'cmp-diff') { el.innerHTML = html(e.target.checked); } });
  ACT['cmp-open'] = a => { closeModal(true); go(a.dataset.to); };
  ACT['cmp-ask'] = () => { closeModal(true); AGENT.scope = {kind: 'repos', ids: names}; toggleAgent(true); };
  ACT['cmp-collect'] = () => { closeModal(true); openCollectPicker(names.map(x => ({kind: 'repo', id: x}))); };
}

/* ---- add to collection ---- */
function openCollectPicker(items) {
  const label = items.length === 1 ? (items[0].kind === 'idea' ? idea(items[0].id).title : items[0].id) : `${items.length} items`;
  const draw = () => `<div class="dialog-head"><h2>Add ${esc(label)} to a collection</h2><button class="btn ghost icon" data-act="close" aria-label="Close">${icon('x')}</button></div>
    <div class="dialog-body"><div class="picker-list">${S.collections.length ? S.collections.map(c => `<label><input type="checkbox" name="col" value="${c.id}" ${items.every(it => c.items.some(x => x.kind === it.kind && x.id === it.id)) ? 'checked' : ''}> ${esc(c.name)} <span class="muted small">${plural(c.items.length, 'item')}</span></label>`).join('') : `<p class="muted">${EMPTY} Name your first collection below.</p>`}</div>
      <form class="actions" style="margin-top:12px" data-submit="col-new"><input class="input" id="col-name" placeholder="New collection name" aria-label="New collection name" style="flex:1"><button class="btn" type="submit">${icon('plus')}Create</button></form></div>
    <div class="dialog-foot"><button class="btn" data-act="close">Cancel</button><button class="btn primary" data-act="col-save">Save</button></div>`;
  const el = openModal(draw(), {label: 'Add to collection', center: true, name: 'collect'});
  SUB['col-new'] = f => {
    const name = $('#col-name').value.trim(); if (!name) return;
    const c = {id: uid(), name, items: [], created: new Date().toISOString()}; S.collections.push(c); save();
    el.innerHTML = draw(); const box = el.querySelector(`input[value="${c.id}"]`); if (box) box.checked = true;
  };
  ACT['col-save'] = () => {
    const before = JSON.stringify(S.collections);
    const chosen = $$('input[name=col]', el).map(i => [i.value, i.checked]);
    let added = 0;
    chosen.forEach(([id, on]) => { const c = collection(id); items.forEach(it => { const has = c.items.some(x => x.kind === it.kind && x.id === it.id); if (on && !has) { c.items.push(it); added++; } if (!on && has) c.items = c.items.filter(x => !(x.kind === it.kind && x.id === it.id)); }); });
    closeModal();
    const names = chosen.filter(c => c[1]).map(c => collection(c[0]).name);
    doAction(names.length ? `Saved to ${names.join(', ')}` : 'Removed from collections', () => {}, () => { S.collections = JSON.parse(before); });
  };
}

/* ---- add to idea ---- */
function openIdeaPicker(names) {
  const ideas = ideasOrdered();
  openModal(`<div class="dialog-head"><h2>Add ${names.length === 1 ? esc(names[0]) : names.length + ' repos'} to an idea</h2><button class="btn ghost icon" data-act="close" aria-label="Close">${icon('x')}</button></div>
    <div class="dialog-body"><div class="picker-list">${ideas.map((i, k) => `<label><input type="radio" name="idea" value="${i.id}" ${k === 0 ? 'checked' : ''}> ${esc(i.title)} <span class="muted small">Rank ${k + 1}</span></label>`).join('')}</div>
      <label class="field" style="margin-top:12px">How does it relate?<select class="input" id="rel-pick">${RELS.map(r => `<option value="${r.id}" ${r.id === 'build' ? 'selected' : ''}>${esc(r.label)}: ${esc(r.q)}</option>`).join('')}</select></label></div>
    <div class="dialog-foot"><button class="btn" data-act="close">Cancel</button><button class="btn primary" data-act="idea-add">Add to idea</button></div>`, {label: 'Add to idea', center: true, name: 'ideapick'});
  ACT['idea-add'] = () => {
    const id = $('input[name=idea]:checked').value, rel = $('#rel-pick').value; const i = idea(id);
    closeModal();
    const st = ideaState(id); const before = (st.added || []).slice();
    doAction(`Added to ${i.title} as ${REL[rel].label.toLowerCase()}`, () => {
      st.added = (st.added || []).concat(names.filter(nm => !(st.added || []).some(a => a.name === nm)).map(nm => { const r = repo(nm); return {id: 'add-' + uid(), rel, name: r.full_name, kind: 'repo', stars: r.stars, why: r.description || '', source: 'Added by you from ' + (r.findDays.length ? "Today's finds" : 'the library') + ', ' + fdate(D.today), link: r.url}; }));
      names.forEach(nm => logEvent(`Added ${nm} (${REL[rel].label.toLowerCase()})`, id));
    }, () => { st.added = before; });
  };
}

/* ---- new idea ---- */
function openNewIdea(prefill = '') {
  openModal(`<div class="dialog-head"><h2>New idea</h2><button class="btn ghost icon" data-act="close" aria-label="Close">${icon('x')}</button></div>
    <form class="dialog-body" data-submit="idea-new" id="idea-form" style="display:flex;flex-direction:column;gap:12px">
      <label class="field">Name<input class="input" id="ni-title" required autofocus placeholder="For example: Hermes Notebook"></label>
      <label class="field">The idea in one sentence<textarea class="input" id="ni-pitch" rows="2" placeholder="What it does and for whom">${esc(prefill)}</textarea></label>
      <label class="field">The problem it solves <span class="help">Optional</span><textarea class="input" id="ni-problem" rows="2"></textarea></label>
    </form>
    <div class="dialog-foot"><span class="muted small grow">New ideas go to the bottom of your ranking.</span><button class="btn" data-act="close">Cancel</button><button class="btn primary" data-act="idea-create">Create idea</button></div>`, {label: 'New idea', center: true, name: 'newidea'});
}
SUB['idea-new'] = () => ACT['idea-create']();
ACT['idea-create'] = () => {
  const title = $('#ni-title').value.trim(); if (!title) { $('#ni-title').focus(); toast('Give the idea a name first', null); return; }
  const pitch = $('#ni-pitch').value.trim(), problem = $('#ni-problem').value.trim();
  closeModal(true);
  /* A new idea is a new brief file in your ideas folder; undo moves it aside, never deletes it. */
  api('POST', '/api/idea', {title, pitch, problem}).then(rec => {
    D.ideas.push(rec); S.ideaOrder.push(rec.id); logEvent('Created the idea', rec.id); save();
    UNDO.push({label: `Created idea ${title}`, revert: () => api('POST', '/api/idea/remove', {id: rec.id}).then(() => {
      D.ideas = D.ideas.filter(x => x.id !== rec.id); S.ideaOrder = S.ideaOrder.filter(x => x !== rec.id); save(); render();
      if (ROUTE.place === 'ideas' && ROUTE.parts[0] === rec.id) go('#/ideas');
    }).catch(e => toast('Could not take it back: ' + e.message, null))});
    toast(`Created idea ${title}. Its brief is ${rec.file}.`, () => undoLast());
    go('#/ideas/' + rec.id + '/brief');
  }).catch(e => toast('The idea was not created: ' + e.message, null));
};
ACT['new-idea'] = () => openNewIdea();

/* ---- which matters more? (pairwise, adjacent pairs from the top) ---- */
function openPairwise(start = 0, done = 0) {
  const list = ideasOrdered().filter(i => ideaStatus(i) !== 'dropped');
  if (list.length < 2) { toast('You need two ideas to compare', null); return; }
  const total = list.length - 1;
  if (start >= total) { closeModal(); toast('Ranking reviewed: ' + plural(done, 'comparison'), null); return; }
  const a = list[start], b = list[start + 1];
  const card = (i, side) => `<div style="flex:1;min-width:0;border:1px solid var(--line-2);border-radius:var(--r2);padding:16px;display:flex;flex-direction:column;gap:8px">
      <div class="muted small">Rank ${ideaRank(i.id)}</div><h2>${esc(i.title)}</h2><p class="ink2" style="margin:0">${inlineMd(i.pitch || '')}</p>
      ${i.effortText ? `<div class="small"><span class="muted">Effort:</span> ${esc(i.effortText)}</div>` : ''}
      ${i.gonogo ? `<div class="small"><span class="muted">Go or no-go test:</span> ${inlineMd(i.gonogo)}</div>` : ''}
      <span style="flex:1"></span><button class="btn ${side === 'a' ? '' : ''}" data-act="pair-pick" data-side="${side}">${icon(side === 'a' ? 'back' : 'forward')}${esc(i.short || i.title)} matters more</button></div>`;
  openModal(`<div class="dialog-head"><h2>Which matters more?</h2><span class="muted small">Comparison ${start + 1} of ${total}</span><button class="btn ghost icon" data-act="close" aria-label="Close">${icon('x')}</button></div>
    <div class="dialog-body"><p class="ink2" style="margin-top:0">Pick the idea that matters more to you right now. The lower one moves up if you pick it. Use the Left and Right arrow keys, or Down for about the same.</p>
      <div style="display:flex;gap:16px">${card(a, 'a')}${card(b, 'b')}</div></div>
    <div class="dialog-foot"><button class="btn ghost" data-act="close">Stop</button><span class="grow"></span><button class="btn" data-act="pair-pick" data-side="same">About the same</button></div>`,
  {cls: 'dialog mid', label: 'Which matters more', center: true, name: 'pairwise', onKey: e => {
    if (e.key === 'ArrowLeft') ACT['pair-pick']({dataset: {side: 'a'}}); if (e.key === 'ArrowRight') ACT['pair-pick']({dataset: {side: 'b'}}); if (e.key === 'ArrowDown') ACT['pair-pick']({dataset: {side: 'same'}});
  }});
  ACT['pair-pick'] = el => {
    const side = el.dataset.side;
    if (side === 'b') {
      const before = S.ideaOrder.slice();
      const ia = S.ideaOrder.indexOf(a.id), ib = S.ideaOrder.indexOf(b.id); S.ideaOrder[ia] = b.id; S.ideaOrder[ib] = a.id;
      logEvent(`Moved above ${a.title} (which matters more)`, b.id); logEvent(`Moved below ${b.title} (which matters more)`, a.id);
      save(); UNDO.push({label: `Moved ${b.title} above ${a.title}`, revert: () => { S.ideaOrder = before; }}); render();
    }
    openPairwise(start + 1, done + 1);
  };
}
ACT.pairwise = () => openPairwise();
