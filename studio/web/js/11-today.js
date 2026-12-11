/* Today's finds: list + reading pane; one click or one key to mark; bulk mark; filters; add to idea. */
const TODAY_UI = {sel: null, checked: new Set(), filter: 'all', kind: '', lang: '', day: null, shown: 10, lastQsel: null};
function setMark(name, m, opts = {}) {
  const k = repoKey(name); const prev = S.marks[k];
  const clear = prev && prev.m === m && !opts.force;
  const label = clear ? `Cleared the mark on ${name}` : `Marked ${name} ${MARK[m].label.toLowerCase()}`;
  doAction(label, () => { if (clear) delete S.marks[k]; else S.marks[k] = {m, at: new Date().toISOString(), name}; },
    () => { if (prev) S.marks[k] = prev; else delete S.marks[k]; });
}
function bulkMark(names, m) {
  const prev = names.map(nm => [repoKey(nm), S.marks[repoKey(nm)]]);
  doAction(`Marked ${plural(names.length, 'find')} ${MARK[m].label.toLowerCase()}`, () => { names.forEach(nm => { S.marks[repoKey(nm)] = {m, at: new Date().toISOString(), name: nm}; }); TODAY_UI.checked.clear(); },
    () => { prev.forEach(([k, v]) => { if (v) S.marks[k] = v; else delete S.marks[k]; }); });
}
function todayList() {
  const day = TODAY_UI.day || D.today; const all = D.finds[day] || [];
  return all.map((f, i) => ({...f, pos: i + 1})).filter(f => {
    const m = markOf(f.full_name);
    if (TODAY_UI.filter === 'unmarked' && m) return false;
    if (TODAY_UI.filter === 'marked' && !m) return false;
    if (TODAY_UI.kind && f.classification !== TODAY_UI.kind) return false;
    if (TODAY_UI.lang && (f.language || 'unknown') !== TODAY_UI.lang) return false;
    return true;
  });
}
function advanceAfterMark(name) {
  const list = todayList(); const i = list.findIndex(f => f.full_name === name);
  const next = list.slice(i + 1).find(f => !markOf(f.full_name)) || list.find(f => !markOf(f.full_name));
  if (next) TODAY_UI.sel = next.full_name;
}
const TODAY_PAGE = 10;
VIEWS.today = {
  crumbs(r) { const day = r.q.get('day'); return day && day !== D.today ? [{label: fdate(day), href: '#/today?day=' + day}] : []; },
  render(r) {
    const day = r.q.get('day') || D.today; if (TODAY_UI.day !== day) { TODAY_UI.day = day; TODAY_UI.checked.clear(); TODAY_UI.sel = null; TODAY_UI.shown = TODAY_PAGE; }
    const qsel = r.q.get('sel'); if (qsel && qsel !== TODAY_UI.lastQsel) { TODAY_UI.sel = qsel; } TODAY_UI.lastQsel = qsel;
    const all = D.finds[day] || []; const list = todayList();
    if (!TODAY_UI.sel || !all.some(f => f.full_name === TODAY_UI.sel)) TODAY_UI.sel = (all.find(f => !markOf(f.full_name)) || all[0] || {}).full_name;
    const selIdx = list.findIndex(f => f.full_name === TODAY_UI.sel);
    if (!TODAY_UI.shown) TODAY_UI.shown = TODAY_PAGE;
    if (selIdx >= TODAY_UI.shown) TODAY_UI.shown = Math.ceil((selIdx + 1) / TODAY_PAGE) * TODAY_PAGE;
    const shown = list.slice(0, TODAY_UI.shown);
    const marked = all.filter(f => markOf(f.full_name)).length;
    const kinds = [...new Set(all.map(f => f.classification).filter(Boolean))];
    const langs = [...new Set(all.map(f => f.language || 'unknown'))].sort();
    const run = D.runs.find(x => x.date === day) || {};
    const checked = [...TODAY_UI.checked];
    return `<div class="split today">
      <div class="list-col">
        <div class="list-head">
          <div class="actions" style="margin-bottom:4px"><h1 style="flex:1">${day === D.today ? "Today's finds" : 'Finds for ' + fdate(day)}</h1>
            <select class="input" data-change="today-day" aria-label="Which day">${Object.keys(D.finds).sort().reverse().map(d => `<option value="${d}" ${d === day ? 'selected' : ''}>${d === D.today ? 'Today, ' + fday(d) : weekday(d).slice(0, 3) + ' ' + fday(d)}</option>`).join('')}</select></div>
          <p class="help-line">Repos GitRadar picked for you${day === D.today ? ' this morning' : ''}. Give each one a mark ${tip('marks')} so it learns what you like.</p>
          <p class="muted small" style="margin:0 0 10px">${all.length} picked from ${n(run.listed)} repos listed at ${esc(run.finished || run.time || 'an unknown time')}. ${marked} of ${all.length} marked.</p>
          <div class="actions">
            <div class="seg" role="tablist" aria-label="Show">${[['all', 'All', all.length], ['unmarked', 'Not marked', all.length - marked], ['marked', 'Marked', marked]].map(([id, l, c]) => `<button role="tab" aria-selected="${TODAY_UI.filter === id}" data-act="today-filter" data-f="${id}">${labelCount(l, c)}</button>`).join('')}</div>
            </div><div class="actions" style="margin-top:8px"><select class="input" data-change="today-kind" aria-label="Filter by kind" style="flex:1"><option value="">Any kind</option>${kinds.map(k => `<option value="${attr(k)}" ${TODAY_UI.kind === k ? 'selected' : ''}>${esc(classWord(k))}</option>`).join('')}</select>
            <select class="input" data-change="today-lang" aria-label="Filter by language" style="flex:1"><option value="">Any language</option>${langs.map(k => `<option ${TODAY_UI.lang === k ? 'selected' : ''}>${esc(k)}</option>`).join('')}</select>
          </div>
        </div>
        ${checked.length ? `<div class="bulkbar" role="toolbar" aria-label="Selected finds"><span class="n">${checked.length} ticked</span>
          ${MARKS.map(m => `<button class="btn sm" data-act="today-bulk" data-m="${m.id}">${icon(m.icon)}${m.label}</button>`).join('')}
          <button class="btn sm" data-act="today-compare" ${checked.length < 2 || checked.length > 4 ? 'disabled title="Tick 2 to 4 finds to compare"' : ''}>${icon('compare')}Compare</button>
          <button class="btn sm" data-act="today-collect-sel">${icon('folderplus')}Add to collection</button>
          <button class="btn ghost sm" data-act="today-clear">Clear</button></div>`
          : `<div class="bulkbar"><span class="muted small" style="flex:1">Tick boxes to act on several finds at once: give them the same mark, compare them or add them to a collection.</span><button class="btn ghost sm" data-act="today-select-unmarked">Tick all not marked</button></div>`}
        <div class="list-body" data-scroll="todaylist" role="listbox" aria-label="Finds">
          ${shown.length ? shown.map(f => { const m = markOf(f.full_name); return `<div class="row tall" role="option" aria-selected="${f.full_name === TODAY_UI.sel}" data-act="today-sel" data-name="${attr(f.full_name)}" id="find-${f.pos}">
            <label class="check" title="Tick"><input type="checkbox" data-change="today-check" data-name="${attr(f.full_name)}" ${TODAY_UI.checked.has(f.full_name) ? 'checked' : ''} aria-label="Select ${attr(f.full_name)}"></label>
            <span class="rk">${f.pos}</span>
            <div class="main"><div class="t" data-peek="${attr(f.full_name)}">${esc(f.full_name)}</div><div class="d" data-clamp>${esc(f.description || '')}</div></div>
            <div style="display:flex;flex-direction:column;align-items:flex-end;gap:2px"><span class="meta">${f.stars != null ? n(f.stars) + ' stars' : ''}</span>${m ? `<span class="mark-word ${m}">${icon(MARK[m].icon)}${MARK[m].label}</span>` : ''}</div></div>`; }).join('')
            : `<p class="muted" style="padding:12px">${EMPTY} ${TODAY_UI.filter === 'unmarked' ? 'Every find here has a mark.' : TODAY_UI.filter === 'marked' ? 'Press 1 to 4 on a find to mark it.' : 'No finds match these filters.'} <button class="btn sm" data-act="today-reset">Show all</button></p>`}
          ${list.length ? `<div class="list-more"><span class="muted small">Showing ${shown.length} of ${list.length}</span>${list.length > shown.length ? `<button class="btn sm" data-act="today-more">Load ${Math.min(TODAY_PAGE, list.length - shown.length)} more</button>` : ''}</div>` : ''}
        </div>
      </div>
      <div class="pane" data-scroll="todaypane">${findPane(TODAY_UI.sel)}</div></div>`;
  },
};
function findPane(name) {
  const f = repo(name); if (!f) return '<p class="muted">Pick a find on the left.</p>';
  const m = markOf(name); const day = TODAY_UI.day || D.today;
  const pos = (D.finds[day] || []).findIndex(x => x.full_name === name) + 1;
  const text = repoText(f);
  const hits = interestHits(text); const ideas = ideaMatches(text); const slug = mainSlug(f);
  const inIdeas = allIdeas().filter(i => ideaEvidence(i).some(e => repoKey(e.name) === repoKey(name)));
  return `<div class="pane-head"><div class="muted small">Find ${pos} of ${(D.finds[day] || []).length}${day === D.today ? ' today' : ', ' + fdate(day)}</div>
    <h1 style="margin:2px 0 6px">${esc(f.full_name)}</h1>
    <p class="prose" style="margin:0">${esc(f.description || 'No description.')}</p></div>
  <div style="max-width:780px">
    <div class="markhead"><h2>Your mark</h2>${tip('marks')}<span class="muted small">One mark per repo. Pick another to change it, or the same one again to clear it.</span></div>
    <div class="markbar" role="group" aria-label="Mark this find">${MARKS.map(x => `<button class="markbtn" data-act="mark" data-m="${x.id}" data-name="${attr(name)}" aria-pressed="${m === x.id}" aria-keyshortcuts="${x.key}" title="Key ${x.key}"><kbd class="key" aria-hidden="true">${x.key}</kbd>${icon(x.icon)}<span>${x.label}</span>${m === x.id ? `<span class="chosen">${icon('check')}<span class="sr-only">chosen</span></span>` : ''}</button>`).join('')}</div>
    <p class="muted small" style="margin:-8px 0 16px">Keys 1 to 4 mark the selected find. ${m ? `Marked ${esc(MARK[m].label.toLowerCase())}.` : 'Not marked yet.'}</p>
    <div class="actions" style="margin-bottom:20px">
      <button class="btn" data-act="add-idea" data-name="${attr(name)}">${icon('ideas')}Add to idea</button>
      <button class="btn" data-act="collect-repo" data-name="${attr(name)}">${icon('folderplus')}Add to collection</button>
      <button class="btn" data-act="ask-repo" data-name="${attr(name)}">${icon('agent')}Ask agent</button>
      ${slug ? `<a class="btn ghost" href="#/library/page/${encodeURIComponent(slug)}">${icon('library')}Open library page</a>`
        : libQueued(name) ? `<button class="btn ghost" data-act="lib-queue" data-name="${attr(name)}" aria-pressed="true">${icon('check')}Queued for your library</button>`
        : `<button class="btn ghost" data-act="lib-queue" data-name="${attr(name)}">${icon('plus')}Add to library</button>`}
      <a class="btn ghost" href="${attr(f.url || 'https://github.com/' + name)}" target="_blank" rel="noopener">${icon('external')}Open on GitHub</a></div>
    <section class="section"><h2 style="margin-bottom:6px">Why GitRadar picked it</h2>
      ${f.why ? `<p class="prose" style="margin:0 0 6px">${esc(f.why)}</p>` : ''}
      <p class="ink2" style="margin:0">${hits.length ? `It matches ${hits.length === 1 ? 'your interest' : hits.length + ' of your interests'}: ${hits.map(i => `<a href="#/interests/${encodeURIComponent(i.word)}">${esc(i.word)}</a>`).join(', ')}.` : 'It matches none of your interest words directly.'}</p>
      <p class="ink2" style="margin:6px 0 0">Kind ${tip('kind')}: ${esc(classWord(f.classification))}.</p>
      ${ideas.length ? `<p class="ink2" style="margin:6px 0 0">Shares words with your idea <a href="#/ideas/${ideas[0].i.id}">${esc(ideas[0].i.title)}</a>: "${esc(ideas[0].both.slice(0, 4).join('", "'))}".</p>` : ''}
      ${inIdeas.length ? `<p class="ink2" style="margin:6px 0 0">Already added to: ${inIdeas.map(i => `<a href="#/ideas/${i.id}/evidence">${esc(i.title)}</a>`).join(', ')}.</p>` : ''}</section>
    <section class="section"><h2 style="margin-bottom:8px">Facts</h2><dl class="facts">
      <dt>Stars</dt><dd>${n(f.stars)}</dd><dt>Forks</dt><dd>${n(f.forks)}</dd><dt>Language</dt><dd>${esc(f.language || 'unknown')}</dd>
      <dt>Created</dt><dd>${fdate(f.created)}</dd><dt>Last push</dt><dd>${fdate(f.pushed)}</dd><dt>Open issues</dt><dd>${n(f.issues)}</dd><dt>Licence</dt><dd>${esc(f.license || 'unknown')}</dd></dl>
      ${f.forks == null ? '<p class="muted small" style="margin:8px 0 0">Unknown values were not in that day\'s list. Today\'s finds come with full GitHub details.</p>' : ''}</section>
    ${(f.topics || []).length ? `<section class="section"><h2 style="margin-bottom:8px">Topics</h2><div class="actions">${f.topics.map(t => `<span class="chip">${esc(t)}</span>`).join('')}</div></section>` : ''}
  </div>`;
}
ACT['today-sel'] = el => { TODAY_UI.sel = el.dataset.name; AGENT.scope = null; render(); };
ACT.mark = el => { const nm = el.dataset.name; const was = markOf(nm); setMark(nm, el.dataset.m); if (ROUTE.place === 'today' && !was) { advanceAfterMark(nm); render(); } };
ACT['today-filter'] = el => { TODAY_UI.filter = el.dataset.f; TODAY_UI.shown = TODAY_PAGE; render(); };
ACT['today-more'] = () => { TODAY_UI.shown += TODAY_PAGE; render(); };
ACT['lib-queue'] = el => { const k = repoKey(el.dataset.name); const was = !!S.libQueue[k]; doAction(was ? 'Removed from the library queue' : 'Queued for your library. It gets a page at the next refresh (preview: nothing is written)', () => { if (was) delete S.libQueue[k]; else S.libQueue[k] = true; }, () => { if (was) S.libQueue[k] = true; else delete S.libQueue[k]; }); };
ACT['today-reset'] = () => { TODAY_UI.filter = 'all'; TODAY_UI.kind = ''; TODAY_UI.lang = ''; render(); };
CHG['today-kind'] = el => { TODAY_UI.kind = el.value; render(); };
CHG['today-lang'] = el => { TODAY_UI.lang = el.value; render(); };
CHG['today-day'] = el => go(el.value === D.today ? '#/today' : '#/today?day=' + el.value);
CHG['today-check'] = el => { const nm = el.dataset.name; if (el.checked) TODAY_UI.checked.add(nm); else TODAY_UI.checked.delete(nm); render(); };
ACT['today-bulk'] = el => bulkMark([...TODAY_UI.checked], el.dataset.m);
ACT['today-compare'] = () => openCompare([...TODAY_UI.checked]);
ACT['today-collect-sel'] = () => openCollectPicker([...TODAY_UI.checked].map(x => ({kind: 'repo', id: x})));
ACT['today-clear'] = () => { TODAY_UI.checked.clear(); render(); };
ACT['today-select-unmarked'] = () => { todayList().filter(f => !markOf(f.full_name)).forEach(f => TODAY_UI.checked.add(f.full_name)); render(); };
ACT['add-idea'] = el => openIdeaPicker([el.dataset.name]);
ACT['collect-repo'] = el => openCollectPicker([{kind: 'repo', id: el.dataset.name}]);
ACT['ask-repo'] = el => { AGENT.scope = {kind: 'repo', id: el.dataset.name}; toggleAgent(true); };
PLACE_KEYDOWN.today = e => {
  const list = todayList(); const i = list.findIndex(f => f.full_name === TODAY_UI.sel);
  const k = e.key.toLowerCase();
  if (k === 'j' || k === 'arrowdown') { e.preventDefault(); const nx = list[Math.min(list.length - 1, i + 1)]; if (nx) { TODAY_UI.sel = nx.full_name; render(); const r = $('#find-' + nx.pos); if (r) r.scrollIntoView({block: 'nearest'}); } }
  else if (k === 'k' || k === 'arrowup') { e.preventDefault(); const nx = list[Math.max(0, i - 1)]; if (nx) { TODAY_UI.sel = nx.full_name; render(); const r = $('#find-' + nx.pos); if (r) r.scrollIntoView({block: 'nearest'}); } }
  else if (['1', '2', '3', '4'].includes(k) && TODAY_UI.sel) { e.preventDefault(); const m = MARKS[+k - 1].id; const was = markOf(TODAY_UI.sel); setMark(TODAY_UI.sel, m, {force: true}); if (!was) { advanceAfterMark(TODAY_UI.sel); render(); } }
  else if (k === 'x' && TODAY_UI.sel) { if (TODAY_UI.checked.has(TODAY_UI.sel)) TODAY_UI.checked.delete(TODAY_UI.sel); else TODAY_UI.checked.add(TODAY_UI.sel); render(); }
  else if (k === 'c') { openCompare([...TODAY_UI.checked]); }
  else if (k === 'a' && TODAY_UI.sel) { openIdeaPicker([TODAY_UI.sel]); }
  else if (k === ' ' && TODAY_UI.sel) { e.preventDefault(); const r = $('.today [aria-selected=true] .t'); if (r) { if (!$('#peek').hidden) hidePeek(); else showPeek(r, TODAY_UI.sel); } }
};
