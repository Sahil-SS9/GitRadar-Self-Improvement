/* Ideas: ranked list (drag, arrows, which-matters-more), status, new idea; idea page with six tabs. */
const IDEAS_UI = {filter: 'all', sel: null};
function evCounts(i) { const ev = ideaEvidence(i); const c = r => ev.filter(e => e.rel === r).length; return `${c('exists')} already exist, ${c('build')} to build on, ${c('asking')} asking`; }
function flipRows(sel, mutate) {
  const before = new Map($$(sel).map(el => [el.dataset.id, el.getBoundingClientRect().top]));
  mutate();
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  $$(sel).forEach(el => { const t = before.get(el.dataset.id); if (t == null) return; const dy = t - el.getBoundingClientRect().top; if (!dy) return;
    el.animate([{transform: `translateY(${dy}px)`}, {transform: 'none'}], {duration: 300, easing: 'cubic-bezier(.87,0,.13,1)'}); });
}
function moveIdea(id, to) {
  const order = ideasOrdered().map(i => i.id); const from = order.indexOf(id); if (to < 0 || to >= order.length || from === to) return;
  const before = S.ideaOrder.slice(); const i = idea(id);
  flipRows('.idea-row', () => doAction(`Moved ${i.title} to rank ${to + 1}`, () => { order.splice(from, 1); order.splice(to, 0, id); S.ideaOrder = order; logEvent(`Rank changed from ${from + 1} to ${to + 1}`, id); }, () => { S.ideaOrder = before; }));
}
function setIdeaStatus(id, st) {
  const i = idea(id); const prev = ideaStatus(i);
  if (prev === st) return;
  doAction(`${i.title} is now ${STATUSES.find(s => s.id === st).label.toLowerCase()}`, () => { ideaState(id).status = st; logEvent(`Status changed from ${prev} to ${st}`, id); }, () => { ideaState(id).status = prev; });
}
VIEWS.ideas = {
  crumbs(r) {
    if (!r.parts[0]) return [];
    const i = idea(r.parts[0]); if (!i) return [{label: 'Not found', href: '#/ideas'}];
    return [{label: i.title, href: '#/ideas/' + i.id}];
  },
  render(r) { return r.parts[0] ? ideaPage(r) : ideasList(); },
  after(r) {
    if (!r.parts[0]) bindIdeaDrag(); if (r.parts[0] && (r.parts[1] === 'map')) bindMap();
    /* the old "Ask agent" tab address opens the agent panel on this idea instead (Ask agent is an action, not a tab) */
    if (r.parts[0] && r.parts[1] === 'ask' && idea(r.parts[0]) && !AGENT.open) { AGENT.scope = {kind: 'idea', id: r.parts[0]}; toggleAgent(true); }
  },
};
function ideasList() {
  const all = ideasOrdered(); const counts = s => all.filter(i => ideaStatus(i) === s).length;
  const list = all.filter(i => IDEAS_UI.filter === 'all' || ideaStatus(i) === IDEAS_UI.filter);
  return `<div class="page"><div class="page-head"><div class="titles"><h1>Ideas</h1><p class="sub">Your product ideas, most important first. Drag a row or use the arrows to change the order, and open one to see its brief, evidence and plan.</p></div>
      <div class="actions"><button class="btn" data-act="pairwise">${icon('sort')}Which matters more?</button><button class="btn primary" data-act="new-idea">${icon('plus')}New idea</button></div></div>
    <div class="toolbar"><div class="seg" role="tablist" aria-label="Filter by status"><button role="tab" aria-selected="${IDEAS_UI.filter === 'all'}" data-act="ideas-filter" data-f="all">${labelCount('All', all.length)}</button>${STATUSES.map(s => `<button role="tab" aria-selected="${IDEAS_UI.filter === s.id}" data-act="ideas-filter" data-f="${s.id}">${labelCount(s.label, counts(s.id))}</button>`).join('')}</div></div>
    <div class="list-cols" aria-hidden="false"><span class="c-rank">Rank ${tip('rank')}</span><span class="c-main">Idea</span><span class="c-status">Status ${tip('status')}</span><span class="c-move">Move</span></div>
    <div class="rows" role="list" aria-label="Ideas in rank order">${list.map(i => { const rank = ideaRank(i.id); return `<div class="row idea-row tall" role="listitem" data-id="${i.id}" data-href="#/ideas/${i.id}" draggable="true" ${IDEAS_UI.sel === i.id ? 'aria-selected="true"' : ''}>
      <span class="handle" title="Drag to re-rank" aria-hidden="true">${icon('grip')}</span><span class="rk">${rank}</span>
      <div class="main"><a class="t" href="#/ideas/${i.id}" style="color:var(--ink);display:block">${esc(i.title)}</a><div class="d" data-clamp>${esc((i.pitch || '').replace(/\*\*|`/g, ''))}</div><div class="ev" style="margin-top:2px">${ideaChecked(i) ? 'Checked' : 'Not checked'} \u00b7 ${evCounts(i)}</div></div>
      <select class="input status-sel" data-change="idea-status" data-id="${i.id}" aria-label="Status of ${attr(i.title)}">${STATUSES.map(s => `<option value="${s.id}" ${ideaStatus(i) === s.id ? 'selected' : ''}>${s.label}</option>`).join('')}</select>
      <span class="mv"><button class="btn icon sm" data-act="idea-up" data-id="${i.id}" aria-label="Move ${attr(i.title)} up" ${rank === 1 ? 'disabled' : ''}>${icon('arrowup')}</button><button class="btn icon sm" data-act="idea-down" data-id="${i.id}" aria-label="Move ${attr(i.title)} down" ${rank === all.length ? 'disabled' : ''}>${icon('arrowdown')}</button></span></div>`; }).join('') || `<p class="muted">${EMPTY} No ideas are ${esc(IDEAS_UI.filter)}.</p>`}</div></div>`;
}
ACT['ideas-filter'] = el => { IDEAS_UI.filter = el.dataset.f; render(); };
ACT['idea-up'] = el => moveIdea(el.dataset.id, ideaRank(el.dataset.id) - 2);
ACT['idea-down'] = el => moveIdea(el.dataset.id, ideaRank(el.dataset.id));
CHG['idea-status'] = el => setIdeaStatus(el.dataset.id, el.value);
function bindIdeaDrag() {
  let dragId = null;
  $$('.idea-row').forEach(row => {
    row.addEventListener('dragstart', e => { dragId = row.dataset.id; row.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', dragId); });
    row.addEventListener('dragend', () => { row.classList.remove('dragging'); $$('.idea-row').forEach(r => r.classList.remove('drop-above', 'drop-below')); });
    row.addEventListener('dragover', e => { if (!dragId || dragId === row.dataset.id) return; e.preventDefault(); const r = row.getBoundingClientRect(); const above = e.clientY < r.top + r.height / 2; row.classList.toggle('drop-above', above); row.classList.toggle('drop-below', !above); });
    row.addEventListener('dragleave', () => row.classList.remove('drop-above', 'drop-below'));
    row.addEventListener('drop', e => { e.preventDefault(); if (!dragId) return; const r = row.getBoundingClientRect(); const above = e.clientY < r.top + r.height / 2;
      const order = ideasOrdered().map(i => i.id).filter(x => x !== dragId); let to = order.indexOf(row.dataset.id) + (above ? 0 : 1);
      moveIdea(dragId, to); dragId = null; });
  });
}
PLACE_KEYDOWN.ideas = e => {
  const k = e.key.toLowerCase();
  if (ROUTE.parts[0]) { if (k === 'c') openCheck(ROUTE.parts[0]); return; }
  const list = ideasOrdered(); let i = list.findIndex(x => x.id === IDEAS_UI.sel);
  if (k === 'j' || k === 'arrowdown') { e.preventDefault(); IDEAS_UI.sel = list[Math.min(list.length - 1, i + 1)].id; render(); }
  else if (k === 'k' || k === 'arrowup') { e.preventDefault(); IDEAS_UI.sel = list[Math.max(0, i - 1)].id; render(); }
  else if (k === 'enter' && IDEAS_UI.sel) go('#/ideas/' + IDEAS_UI.sel);
  else if (k === 'n') { e.preventDefault(); openNewIdea(); }
  else if (k === 'r') openPairwise();
};

/* ---------------- one idea ---------------- */
const TABS = [{id: 'brief', label: 'Brief', icon: 'brief'}, {id: 'evidence', label: 'Evidence', icon: 'bookmark'}, {id: 'map', label: 'Map', icon: 'map'},
  {id: 'plan', label: 'Plan', icon: 'plan'}, {id: 'history', label: 'History', icon: 'history'}];
function ideaPage(r) {
  const i = idea(r.parts[0]);
  if (!i) return `<div class="page"><div class="note">${icon('info')}<div class="grow">This idea no longer exists. It may have been removed.</div><a class="btn sm" href="#/ideas">Back to Ideas</a></div></div>`;
  const tab = r.parts[1] || 'brief'; const rank = ideaRank(i.id); const total = allIdeas().length;
  const open = ideaTasks(i).filter(t => !t.done).length;
  const tabId = TABS.some(t => t.id === tab) ? tab : 'brief';
  const body = {brief: ideaBrief, evidence: ideaEvidenceTab, map: ideaMap, plan: ideaPlan, history: ideaHistory}[tabId];
  return `<div class="page">
    <div class="idea-head"><div class="titles"><h1>${esc(i.title)}</h1><p class="sub">${inlineMd(i.pitch || '')}</p>
      <p class="help-line">One idea on one page: its brief, the evidence found for it, a map of that evidence, and your plan.</p>
      <div class="actions" style="margin-top:10px">
        <span class="rankctl">Rank ${tip('rank')} <strong class="tnum">${rank} of ${total}</strong><button class="btn ghost sm" data-act="idea-up" data-id="${i.id}" ${rank === 1 ? 'disabled' : ''}>${icon('arrowup')}Move up</button><button class="btn ghost sm" data-act="idea-down" data-id="${i.id}" ${rank === total ? 'disabled' : ''}>${icon('arrowdown')}Move down</button></span>
        <span class="actions"><label for="idea-status-${i.id}">Status</label>${tip('status')}<select class="input status-sel" id="idea-status-${i.id}" data-change="idea-status" data-id="${i.id}" aria-label="Status">${STATUSES.map(s => `<option value="${s.id}" ${ideaStatus(i) === s.id ? 'selected' : ''}>${s.label}</option>`).join('')}</select></span>
      </div></div>
      <div class="actions"><button class="btn" data-act="check" data-idea="${i.id}">${icon('run')}Run idea check</button><button class="btn" data-act="ask-idea" data-id="${i.id}">${icon('agent')}Ask agent about it</button><button class="btn" data-act="collect-idea" data-id="${i.id}">${icon('folderplus')}Add to collection</button></div></div>
    <nav class="tabs" role="tablist" aria-label="Idea sections" style="margin-top:16px">${TABS.map(t => `<a role="tab" href="#/ideas/${i.id}/${t.id}" aria-selected="${t.id === tabId}">${icon(t.icon)}${t.id === 'evidence' ? labelCount(t.label, ideaEvidence(i).length) : t.id === 'plan' ? labelCount(t.label, open) : t.label}</a>`).join('')}</nav>
    ${body(i)}</div>`;
}
ACT['collect-idea'] = el => openCollectPicker([{kind: 'idea', id: el.dataset.id}]);
ACT['ask-idea'] = el => { AGENT.scope = {kind: 'idea', id: el.dataset.id}; toggleAgent(true); };
function ideaBrief(i) {
  const sec = (h, v) => v ? `<section class="section"><h2 style="margin-bottom:6px">${h}</h2><p class="prose" style="margin:0">${inlineMd(v)}</p></section>` : '';
  const notes = ideaState(i.id).notes || '';
  return `<div style="display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:32px">
    <div>${sec('The problem', i.problem)}${sec('The concept', i.concept)}${sec('Positioning', i.positioning)}${sec('Smallest useful version (MVP)', i.mvp)}${sec('Competition', i.competition)}${sec('Risks', i.risk)}${sec('Go or no-go', i.gonogo ? 'Go ahead only if it can ' + i.gonogo.replace(/^[A-Z]/, c => c.toLowerCase()) : null)}
      ${i.briefHtml ? `<section class="section"><details><summary style="cursor:pointer;font-weight:600">Read the full brief</summary><div class="prose" style="margin-top:12px">${i.briefHtml}</div></details></section>` : ''}
      ${i.mine ? '<p class="muted">You created this idea. Add notes on the right as it takes shape.</p>' : ''}</div>
    <aside><section class="section"><h2 style="margin-bottom:8px">At a glance</h2><dl class="facts"><dt>Status</dt><dd>${STATUSES.find(s => s.id === ideaStatus(i)).label}</dd>
      <dt>Rank</dt><dd>${ideaRank(i.id)} of ${allIdeas().length}</dd><dt>Effort</dt><dd>${esc(i.effortText || i.effort || 'unknown')}</dd><dt>Prepared</dt><dd>${esc(i.prepared || (i.created ? fdate(i.created.slice(0, 10)) : 'unknown'))}</dd>
      <dt>Source</dt><dd>${esc(i.file ? 'ideas/' + i.file : i.mine ? 'Created by you' : 'Idea check')}</dd></dl></section>
      <section class="section"><label class="field">Your notes<textarea class="input" id="idea-notes" data-input="idea-notes" data-id="${i.id}" rows="7" placeholder="What you think, what changed, what to test">${esc(notes)}</textarea><span class="help">Saved as you type. Searchable.</span></label></section></aside></div>`;
}
INP['idea-notes'] = el => { ideaState(el.dataset.id).notes = el.value; save(); };
function evName(e) {
  const r = e.kind === 'repo' ? repo(e.name) : null;
  if (r) return `<a href="${repoHref(e.name)}" data-peek="${attr(e.name)}">${esc(e.name)}</a>`;
  if (e.link) return `<a href="${attr(e.link)}" target="_blank" rel="noopener">${esc(e.name)}</a>`;
  return esc(e.name);
}
/* Evidence banner: says where the items came from, so it never contradicts the list. */
function evidenceBanner(i) {
  const c = evidenceOrigins(i); const parts = [];
  if (c.brief) parts.push(`${plural(c.brief, 'item')} from the idea's own brief`);
  if (c.finds) parts.push(`${c.finds} from today's finds (suggested from the idea's description, not checked yet)`);
  if (c.check) parts.push(`${c.check} from an idea check`);
  if (c.you) parts.push(`${c.you} you added`);
  const from = parts.length ? parts.length === 1 ? parts[0] : parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] : 'nothing yet';
  return `<div class="note" style="margin-bottom:20px">${icon('info')}<div class="grow">${ideaChecked(i) ? 'An idea check has been run on this idea; run it again to refresh what it found. ' : `No idea check ${tip('idea check')} has been run on this idea yet; use Run idea check above. `}The ${plural(ideaEvidence(i).length, 'item')} below: ${esc(from)}.</div></div>`;
}
/* One shape for every evidence row: name (a link if it is a repo), one line, source, stars if a repo.
   A sentence the brief uses for several items is shown once; later items point back to the first. */
function evRows(i, items, seen) {
  return items.map(e => {
    const why = e.why || '';
    const before = why ? seen.get(why) || [] : [];
    const line = before.length ? `Named in the same sentence of the brief as ${before.join(' and ')}, above.` : why || 'No note recorded.';
    if (why) seen.set(why, before.concat(e.name));
    const stars = e.kind === 'repo' ? `<span class="meta">${e.stars != null ? n(e.stars) + ' stars' : 'Stars unknown'}</span>` : '';
    return `<div class="ev-item" data-ev="${attr(e.id)}"><div class="main"><div class="nm">${evName(e)}</div>
      <div class="why" data-clamp>${esc(line)}</div><div class="src">${esc(e.source || '')}${e.stateText ? ' \u00b7 ' + esc(e.stateText) : ''}</div></div>
      ${stars}${e.added ? `<button class="btn ghost sm" data-act="ev-remove" data-idea="${i.id}" data-id="${attr(e.id)}">Remove</button>` : ''}</div>`;
  }).join('');
}
function ideaEvidenceTab(i) {
  const ev = ideaEvidence(i); const seen = new Map();
  const head = D.check && D.check.ideaId === i.id ? `<div style="margin-bottom:20px">${checkSummaryHtml(D.check)}</div>` : evidenceBanner(i);
  return head + RELS.map(rel => { const items = ev.filter(e => e.rel === rel.id); return `<section class="ev-group"><h2>${labelCount(esc(rel.label), items.length)}</h2><p class="q">${esc(rel.q)}</p>
    ${items.length ? evRows(i, items, seen)
    : `<p class="empty-line">${EMPTY} ${rel.id === 'asking' ? 'An idea check searches GitHub issues, discussions and Hacker News for people asking.' : rel.id === 'build' ? 'Use "Add to idea" on any repo to put it here.' : ''}</p>`}</section>`; }).join('');
}
ACT['ev-remove'] = el => { const st = ideaState(el.dataset.idea); const before = (st.added || []).slice(); doAction('Removed from the idea', () => { st.added = before.filter(a => a.id !== el.dataset.id); }, () => { st.added = before; }); };

/* Map: the idea in the middle, one panel per kind of evidence with its name and count, one dot per item.
   Every item in the list beside it is drawn; dense panels drop the dot labels (the list carries the names). */
function ideaMap(i) {
  const ev = ideaEvidence(i); const W = 760, H = 480, cx = W / 2, cy = H / 2, G = 6;
  const quad = {exists: [-1, -1], build: [1, -1], asking: [1, 1], notes: [-1, 1]};
  const nodes = []; const more = []; const MAXROWS = 8;
  RELS.forEach(rel => {
    /* At most eight named dots per group; the rest are counted, and the list beside the map holds every one. */
    const all = ev.filter(e => e.rel === rel.id); const items = all.slice(0, MAXROWS); const [sx, sy] = quad[rel.id]; const k = items.length;
    const cols = 1; const rows = k; const labelled = true;
    if (all.length > MAXROWS) more.push({rel: rel.id, n: all.length - MAXROWS, sx, sy});
    const yNear = cy + sy * 46, yFar = sy < 0 ? 60 : H - 50;
    items.forEach((e, j) => {
      const col = Math.floor(j / MAXROWS), row = j % MAXROWS;
      const t = rows === 1 ? .5 : row / (rows - 1);
      const y = yFar + (yNear - yFar) * t;
      const x = cx + sx * (labelled ? 120 + 70 * (1 - t) : 110 + col * 44);
      nodes.push({e, x, y, rel: rel.id, labelled, avail: sx < 0 ? x - 24 : W - x - 24});
    });
  });
  const cut = (s, room) => { const max = Math.max(6, Math.floor(room / 6.6)); if (s.length > max && s.includes('/')) s = s.split('/').pop(); return s.length > max ? s.slice(0, max - 1) + ELL : s; };
  const title = i.title; const lines = []; title.split(' ').forEach(w => { const l = lines[lines.length - 1]; if (l && (l + ' ' + w).length <= 18) lines[lines.length - 1] = l + ' ' + w; else lines.push(w); });
  const pw = Math.max(...lines.map(l => l.length)) * 8 + 32, ph = lines.length * 18 + 18;
  const panel = (sx, sy) => `<rect class="qpanel" x="${sx < 0 ? 0 : cx + G / 2}" y="${sy < 0 ? 0 : cy + G / 2}" width="${cx - G / 2}" height="${cy - G / 2}" rx="10"/>`;
  return `<div class="map-wrap"><div>
    <svg class="map-svg chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Map of the evidence around ${attr(i.title)}">
      ${RELS.map(rel => panel(...quad[rel.id])).join('')}
      ${RELS.map(rel => { const [sx, sy] = quad[rel.id]; const c = ev.filter(e => e.rel === rel.id).length; return `<text class="qlabel" x="${sx < 0 ? 16 : W - 16}" y="${sy < 0 ? 28 : H - 14}" text-anchor="${sx < 0 ? 'start' : 'end'}">${esc(rel.label)} \u00b7 ${c}</text>${c ? '' : `<text class="qempty" x="${cx + sx * cx / 2}" y="${cy + sy * cy / 2 + 4}" text-anchor="middle">${EMPTY}</text>`}`; }).join('')}
      ${more.map(m => `<text class="qempty" x="${m.sx < 0 ? 16 : W - 16}" y="${m.sy < 0 ? 46 : H - 32}" text-anchor="${m.sx < 0 ? 'start' : 'end'}">and ${m.n} more in the list</text>`).join('')}
      ${nodes.map(nd => `<line class="ray" x1="${cx}" y1="${cy}" x2="${nd.x.toFixed(1)}" y2="${nd.y.toFixed(1)}"/>`).join('')}
      <rect class="centre" x="${cx - pw / 2}" y="${cy - ph / 2}" width="${pw}" height="${ph}" rx="${Math.min(22, ph / 2)}"/>
      ${lines.map((l, k) => `<text class="centre-t" x="${cx}" y="${(cy - (lines.length - 1) * 9 + k * 18 + 5).toFixed(1)}" text-anchor="middle">${esc(l)}</text>`).join('')}
      ${nodes.map(nd => `<g class="node" tabindex="0" role="button" data-ev="${attr(nd.e.id)}" data-name="${attr(nd.e.name)}" aria-label="${attr(REL[nd.rel].label + ': ' + nd.e.name)}"><title>${esc(nd.e.name)}</title><circle cx="${nd.x.toFixed(1)}" cy="${nd.y.toFixed(1)}" r="6" class="${nd.e.kind === 'repo' ? 'dot-repo' : 'dot-other'}"/>
        ${nd.labelled ? `<text x="${(nd.x + (nd.x < cx ? -12 : 12)).toFixed(1)}" y="${(nd.y + 4).toFixed(1)}" text-anchor="${nd.x < cx ? 'end' : 'start'}">${esc(cut(nd.e.name, nd.avail))}</text>` : ''}</g>`).join('')}
    </svg>
    <div class="map-legend"><span><svg viewBox="0 0 12 12" class="lg" aria-hidden="true"><circle cx="6" cy="6" r="5" class="dot-repo"/></svg>Repo</span><span><svg viewBox="0 0 12 12" class="lg" aria-hidden="true"><circle cx="6" cy="6" r="5" class="dot-other"/></svg>Product, post or note</span><span class="muted">Hover a dot or a name to see its pair.</span></div></div>
    <div class="map-list" data-scroll="maplist"><h2 class="ml-head">${labelCount('All items', ev.length)}</h2>${RELS.map(rel => { const items = ev.filter(e => e.rel === rel.id); return `<h3>${labelCount(esc(rel.label), items.length)}</h3>${items.length ? items.map(e => `<div class="row dense" data-ev="${attr(e.id)}" data-act="map-open" data-name="${attr(e.name)}" tabindex="0"><span class="mdot ${e.kind === 'repo' ? 'dot-repo' : 'dot-other'}" aria-hidden="true"></span><div class="main"><div class="t" style="font-size:13px">${esc(e.name)}</div></div></div>`).join('') : `<p class="empty-line small">${EMPTY}</p>`}`; }).join('')}</div></div>`;
}
function bindMap() {
  const hl = (id, on) => $$(`[data-ev="${CSS.escape(id)}"]`).forEach(x => x.classList.toggle(x.tagName === 'g' ? 'hl' : 'sel', on));
  $$('[data-ev]').forEach(el => {
    el.addEventListener('mouseenter', () => hl(el.dataset.ev, true)); el.addEventListener('mouseleave', () => hl(el.dataset.ev, false));
    el.addEventListener('focus', () => hl(el.dataset.ev, true)); el.addEventListener('blur', () => hl(el.dataset.ev, false));
  });
  $$('.map-svg .node').forEach(g => {
    g.addEventListener('click', () => mapOpen(g)); g.addEventListener('keydown', e => { if (e.key === 'Enter') mapOpen(g); });
  });
}
function mapOpen(el) { const nm = el.dataset.name; if (repo(nm)) showPeek(el, nm); else { const row = $(`.map-list [data-ev="${CSS.escape(el.dataset.ev)}"]`); if (row) { row.scrollIntoView({block: 'nearest'}); row.focus(); } } }
ACT['map-open'] = el => mapOpen(el);

function ideaPlan(i) {
  const tasks = ideaTasks(i);
  return `<div style="max-width:820px">${i.gonogo ? `<div class="note" style="margin-bottom:16px">${icon('interests')}<div class="grow"><strong>Go or no-go test.</strong> Go ahead only if it can ${inlineMd(i.gonogo.replace(/^[A-Z]/, c => c.toLowerCase()))}</div></div>` : ''}
    <div class="section-head"><h2>Next steps</h2><span class="muted">${tasks.filter(t => t.done).length} of ${tasks.length} done</span><button class="btn" data-act="send-build" data-id="${i.id}">${icon('send')}Send to build</button></div>
    ${tasks.length ? '' : `<p class="empty-line">${EMPTY} Add the first step below.</p>`}
    <div>${tasks.map(t => `<div class="task-row ${t.done ? 'done' : ''}"><label class="check"><input type="checkbox" data-change="task-done" data-idea="${i.id}" data-id="${t.id}" ${t.done ? 'checked' : ''} aria-label="Done: ${attr(t.text)}"></label>
      <span class="when">${esc(t.when || 'Added by you')}</span><div class="main">${esc(t.text)}</div><button class="btn ghost icon sm" data-act="task-del" data-idea="${i.id}" data-id="${t.id}" aria-label="Delete step: ${attr(t.text)}">${icon('trash')}</button></div>`).join('')}</div>
    <form class="actions" style="margin-top:12px" data-submit="task-add" data-idea="${i.id}"><input class="input" id="task-text" placeholder="Add a step, for example: Spike the capture on Wayland" aria-label="New step" style="flex:1"><button class="btn" type="submit">${icon('plus')}Add step</button></form>
    ${tasks.some(t => t.fromBrief) ? '<p class="muted small">Steps marked with a week come from the milestones in the idea\'s brief.</p>' : ''}</div>`;
}
CHG['task-done'] = el => { const t = ideaTasks(idea(el.dataset.idea)).find(x => x.id === el.dataset.id); const was = t.done; doAction(was ? 'Step reopened' : 'Step done', () => { t.done = !was; logEvent((was ? 'Reopened: ' : 'Done: ') + t.text, el.dataset.idea); }, () => { t.done = was; }); };
ACT['task-del'] = el => { const st = ideaState(el.dataset.idea); const before = st.tasks.slice(); doAction('Step deleted', () => { st.tasks = before.filter(t => t.id !== el.dataset.id); }, () => { st.tasks = before; }); };
SUB['task-add'] = f => { const txt = $('#task-text').value.trim(); if (!txt) return; const id = f.dataset.idea; const tasks = ideaTasks(idea(id)); doAction('Step added', () => { tasks.push({id: uid(), text: txt, done: false}); logEvent('Added step: ' + txt, id); }, () => { const k = tasks.findIndex(t => t.text === txt); if (k >= 0) tasks.splice(k, 1); }); setTimeout(() => { const t = $('#task-text'); if (t) t.focus(); }, 0); };
ACT['send-build'] = el => {
  const i = idea(el.dataset.id); const open = ideaTasks(i).filter(t => !t.done);
  confirmDialog({title: 'Send to build', ok: 'File the build task', body: `<p class="ink2" style="margin-top:0">Your agent will file this task on your Kanban board. Check it first.</p>
    <div class="note" style="display:block"><strong>Build: ${esc(i.title)}</strong><p style="margin:6px 0">${inlineMd(i.mvp || i.pitch || '')}</p><div class="small">Steps: ${open.length ? open.map(t => esc(t.text)).join('; ') : 'none open'}</div></div>`,
    onOk: () => {
      toast('Asking your agent to file the build task' + ELL, null);
      api('POST', '/api/build', {ideaId: i.id, steps: open.map(t => t.text)}).then(res => {
        logEvent('Sent to build: Kanban task ' + res.task, i.id); save(); render();
        toast('Filed on your Kanban board as ' + res.task + '.', null);
      }).catch(e => toast('The build task was not filed: ' + e.message, null));
    }});
};
function ideaHistory(i) {
  const ev = S.log.filter(x => x.ideaId === i.id).map(x => ({when: fdate(x.at.slice(0, 10)) + ', ' + new Date(x.at).toTimeString().slice(0, 5), text: x.text}));
  const base = [];
  if (i.prepared) base.push({when: i.prepared, text: 'Brief prepared: ' + (i.briefStatus || '')});
  if (i.created) base.push({when: fdate(i.created.slice(0, 10)), text: 'You created the idea'});
  const all = ev.concat(base);
  return `<div class="timeline" style="max-width:820px">${all.length ? all.map(x => `<div class="ev-item"><span class="when">${esc(x.when)}</span><div class="main">${esc(x.text)}</div></div>`).join('') : `<p class="empty-line">${EMPTY}</p>`}
    <p class="muted small">Changes you make (rank, status, steps, checks) are added here as you make them.</p></div>`;
}
