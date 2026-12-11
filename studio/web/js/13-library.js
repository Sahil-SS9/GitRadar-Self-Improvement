/* Library: browse, filter, sort; repo page with status and tags; merge duplicates; add to collection. */
const LIB_UI = {q: '', kind: '', status: '', lang: '', tag: '', sort: 'updated', checked: new Set(), shown: 60};
function libList(dupsOnly) {
  let list = livePages();
  if (dupsOnly) { const s = new Set(dupPairs().flat()); list = list.filter(p => s.has(p.slug)); }
  const q = LIB_UI.q.toLowerCase();
  list = list.filter(p => (!q || (p.title + ' ' + p.desc + ' ' + p.why + ' ' + pageTags(p).join(' ')).toLowerCase().includes(q))
    && (!LIB_UI.kind || p.classification === LIB_UI.kind) && (!LIB_UI.status || pageStatus(p) === LIB_UI.status)
    && (!LIB_UI.lang || (p.language || 'unknown') === LIB_UI.lang) && (!LIB_UI.tag || pageTags(p).includes(LIB_UI.tag)));
  const by = {updated: (a, b) => (b.updated || '').localeCompare(a.updated || ''), stars: (a, b) => (b.stars || -1) - (a.stars || -1), name: (a, b) => a.title.localeCompare(b.title)}[LIB_UI.sort];
  return list.sort(by);
}
VIEWS.library = {
  crumbs(r) {
    if (r.parts[0] === 'page') { const p = PAGES.get(r.parts[1]); return [{label: p ? p.title : 'Not found', href: location.hash}]; }
    if (r.parts[0] === 'repo') return [{label: r.parts.slice(1).join('/'), href: location.hash}];
    if (r.q.get('dups')) return [{label: 'Possible duplicates', href: '#/library?dups=1'}];
    return [];
  },
  render(r) {
    if (r.parts[0] === 'page') return libPage(PAGES.get(r.parts[1]));
    if (r.parts[0] === 'repo') return repoPage(r.parts.slice(1).join('/'));
    return libBrowse(!!r.q.get('dups'));
  },
};
function libBrowse(dups) {
  const live = livePages(); const list = libList(dups); const shown = list.slice(0, LIB_UI.shown);
  const kinds = [...new Set(live.map(p => p.classification).filter(Boolean))].sort();
  const langs = [...new Set(live.map(p => p.language || 'unknown'))].sort();
  const tagc = {}; live.forEach(p => pageTags(p).forEach(t => { if (t !== 'gitradar') tagc[t] = (tagc[t] || 0) + 1; }));
  const tags = Object.entries(tagc).sort((a, b) => b[1] - a[1]).slice(0, 40).map(x => x[0]).sort();
  const checked = [...LIB_UI.checked]; const pairs = dupPairs();
  return `<div class="page wide" style="max-width:1320px"><div class="page-head"><div class="titles"><h1>Library</h1>
      <p class="sub">${n(libraryTotal())} repos in your library: what each one is, why it matters, its status and its tags. The ${n(live.length)} updated most recently are listed here, and the filters cover those; Search looks through every page.</p></div>
      <button class="btn ${dups ? 'primary' : ''}" data-act="lib-dups" aria-pressed="${dups}">${icon('merge')}${labelCount('Possible duplicates', pairs.length)}</button></div>
    ${dups ? dupView(pairs) : `<div class="toolbar">
      <input class="input" id="lib-q" data-input="lib-q" value="${attr(LIB_UI.q)}" placeholder="Filter by name, words or tag" aria-label="Filter the library" style="width:240px">
      <select class="input" data-change="lib-f" data-k="kind" aria-label="Kind"><option value="">Any kind</option>${kinds.map(k => `<option value="${attr(k)}" ${LIB_UI.kind === k ? 'selected' : ''}>${esc(classWord(k))}</option>`).join('')}</select>
      <select class="input" data-change="lib-f" data-k="status" aria-label="Status"><option value="">Any status</option>${LIB_STATUSES.map(k => `<option value="${k}" ${LIB_UI.status === k ? 'selected' : ''}>${LIB_STATUS_WORD[k]}</option>`).join('')}</select>
      <select class="input" data-change="lib-f" data-k="lang" aria-label="Language"><option value="">Any language</option>${langs.map(k => `<option ${LIB_UI.lang === k ? 'selected' : ''}>${esc(k)}</option>`).join('')}</select>
      <select class="input" data-change="lib-f" data-k="tag" aria-label="Tag"><option value="">Any tag</option>${tags.map(k => `<option ${LIB_UI.tag === k ? 'selected' : ''}>${esc(k)}</option>`).join('')}</select>
      <span class="grow"></span><label class="actions muted">Sort <select class="input" data-change="lib-f" data-k="sort" aria-label="Sort by"><option value="updated" ${LIB_UI.sort === 'updated' ? 'selected' : ''}>Recently updated</option><option value="stars" ${LIB_UI.sort === 'stars' ? 'selected' : ''}>Most stars</option><option value="name" ${LIB_UI.sort === 'name' ? 'selected' : ''}>Name</option></select></label></div>
    <p class="muted small" style="margin:0 0 8px">${plural(list.length, 'repo')} match${list.length === 1 ? 'es' : ''}${list.length > shown.length ? `. Showing ${shown.length} of ${n(list.length)}` : ''}.</p>
    ${list.length ? `<table class="table"><thead><tr><th style="width:36px"><span class="sr-only">Select</span></th><th>Repo</th><th>Kind ${tip('kind')}</th><th>Status ${tip('library status')}</th><th class="num">Stars</th><th class="num">Updated</th></tr></thead><tbody>
      ${shown.map(p => `<tr class="clickable" data-href="#/library/page/${encodeURIComponent(p.slug)}"><td><label class="check"><input type="checkbox" data-change="lib-check" data-slug="${attr(p.slug)}" ${LIB_UI.checked.has(p.slug) ? 'checked' : ''} aria-label="Select ${attr(p.title)}"></label></td>
        <td><a class="t" href="#/library/page/${encodeURIComponent(p.slug)}" data-peek="${attr(p.title)}" style="color:var(--ink)">${esc(p.title)}</a><div class="d" data-clamp>${esc(p.desc)}</div></td><td class="ink2">${esc(classWord(p.classification))}</td><td class="ink2">${esc(LIB_STATUS_WORD[pageStatus(p)] || pageStatus(p))}</td><td class="num">${n(p.stars)}</td><td class="num ink2">${fdate(p.updated)}</td></tr>`).join('')}</tbody></table>
      ${list.length > shown.length ? `<p><button class="btn" data-act="lib-more">Show ${Math.min(60, list.length - shown.length)} more</button></p>` : ''}`
      : `<div class="state-box"><p>${EMPTY} No repos match these filters.</p><button class="btn" data-act="lib-reset">Clear filters</button></div>`}
    ${checked.length ? `<div class="bulkbar" style="position:sticky;bottom:0;border-radius:var(--r2);border:1px solid var(--line-2);margin-top:12px" role="toolbar" aria-label="Selected pages"><span class="n">${checked.length} selected</span>
      <button class="btn sm" data-act="lib-compare" ${checked.length < 2 || checked.length > 4 ? 'disabled' : ''}>${icon('compare')}Compare</button>
      <button class="btn sm" data-act="lib-merge-sel" ${checked.length !== 2 ? 'disabled' : ''}>${icon('merge')}Merge</button>
      <button class="btn sm" data-act="lib-collect">${icon('folderplus')}Add to collection</button><button class="btn ghost sm" data-act="lib-clear">Clear</button></div>` : ''}`}</div>`;
}
function dupView(pairs) {
  if (!pairs.length) return `<div class="state-box"><p>${EMPTY} GitRadar flags a repo when two library pages point at the same GitHub address.</p><a class="btn" href="#/library">Back to the library</a></div>`;
  return `<p class="ink2" style="margin-top:0">Each repo below has two library pages that point at the same GitHub address. Merging keeps one page and records the other as merged into it. Nothing is deleted.</p>
    ${pairs.map(pair => { const [a, b] = pair.map(s => PAGES.get(s)); return `<section class="section"><div class="section-head"><h2>${esc(a.title)}</h2><button class="btn primary" data-act="lib-merge" data-a="${attr(a.slug)}" data-b="${attr(b.slug)}">${icon('merge')}Merge these pages</button></div>
      <table class="table"><thead><tr><th>Page file</th><th>Updated</th><th>Status</th><th>Tags</th><th class="num">Lines</th></tr></thead><tbody>${[a, b].map(p => `<tr class="clickable" data-href="#/library/page/${encodeURIComponent(p.slug)}"><td><a href="#/library/page/${encodeURIComponent(p.slug)}">${esc(p.file)}</a></td><td>${fdate(p.updated)}</td><td>${esc(LIB_STATUS_WORD[pageStatus(p)])}</td><td class="ink2">${esc(pageTags(p).join(', '))}</td><td class="num">${p.lines}</td></tr>`).join('')}</tbody></table></section>`; }).join('')}`;
}
INP['lib-q'] = el => { LIB_UI.q = el.value; LIB_UI.shown = 60; render(); };
CHG['lib-f'] = el => { LIB_UI[el.dataset.k] = el.value; LIB_UI.shown = 60; render(); };
CHG['lib-check'] = el => { if (el.checked) LIB_UI.checked.add(el.dataset.slug); else LIB_UI.checked.delete(el.dataset.slug); render(); };
ACT['lib-more'] = () => { LIB_UI.shown += 60; render(); };
ACT['lib-reset'] = () => { Object.assign(LIB_UI, {q: '', kind: '', status: '', lang: '', tag: ''}); render(); };
ACT['lib-dups'] = () => go(ROUTE.q.get('dups') ? '#/library' : '#/library?dups=1');
ACT['lib-clear'] = () => { LIB_UI.checked.clear(); render(); };
ACT['lib-compare'] = () => openCompare([...LIB_UI.checked].map(s => PAGES.get(s).title));
ACT['lib-collect'] = () => openCollectPicker([...LIB_UI.checked].map(s => ({kind: 'repo', id: PAGES.get(s).title})));
ACT['lib-merge-sel'] = () => { const [a, b] = [...LIB_UI.checked]; openMerge(a, b); };
ACT['lib-merge'] = el => openMerge(el.dataset.a, el.dataset.b);
function openMerge(sa, sb) {
  const a = PAGES.get(sa), b = PAGES.get(sb);
  const same = (a.url || '').toLowerCase() === (b.url || '').toLowerCase() && a.url;
  const opt = (p, chk) => `<label class="merge-opt"><input type="radio" name="keep" value="${attr(p.slug)}" ${chk ? 'checked' : ''}><div><div><strong>Keep ${esc(p.file)}</strong></div>
    <div class="small ink2">Updated ${fdate(p.updated)}. ${p.lines} lines. Status: ${esc(LIB_STATUS_WORD[pageStatus(p)])}.</div><div class="small muted">Tags: ${esc(pageTags(p).join(', ') || 'none')}</div></div></label>`;
  const keepFirst = (a.updated || '') >= (b.updated || '');
  confirmDialog({title: 'Merge two library pages', ok: 'Merge pages', body: `<p class="ink2" style="margin-top:0">${same ? 'Both pages point at ' + esc(a.url) + '.' : '<strong>These pages point at different addresses.</strong> Merge only if they describe the same repo.'} Choose the page to keep. It keeps its name and status; anything written by hand on the other page is added to it, links are pointed at it, and the other page is removed with a backup. The library is only changed in its quiet hours (06:45 to 09:30 and 10:00 to 13:30 UTC). You can undo.</p>
    <div class="merge-grid">${opt(a, keepFirst)}${opt(b, !keepFirst)}</div>`,
  onOk: () => {}});
  ACT['confirm-ok'] = () => {
    const keep = $('input[name=keep]:checked').value; const drop = keep === sa ? sb : sa; closeModal();
    const kp = PAGES.get(keep), dp = PAGES.get(drop);
    toast(`Merging ${dp.file} into ${kp.file}${ELL}`, null);
    /* The library tool plans, records your yes and applies the merge with a backup; undo restores both pages. */
    api('POST', '/api/library/merge', {keep}).then(res => {
      pageState(drop).merged = keep; LIB_UI.checked.clear(); D.duplicates = D.duplicates.filter(pair => !pair.includes(drop));
      logEvent(`Merged ${dp.file} into ${kp.file}`); save();
      UNDO.push({label: `Merged ${dp.file} into ${kp.file}`, revert: () => api('POST', '/api/library/unmerge', {plan: res.plan}).then(() => {
        delete pageState(drop).merged; D.duplicates.push([keep, drop]); save(); render(); toast('Both pages are back', null);
      }).catch(e => toast('Could not undo the merge: ' + e.message, null))});
      toast(`Merged ${dp.file} into ${kp.file}`, () => undoLast());
      if (ROUTE.parts[1] === drop) go('#/library/page/' + encodeURIComponent(keep)); else render();
    }).catch(e => toast('Not merged: ' + e.message, null));
  };
}
function libPage(p) {
  if (!p) return `<div class="page"><div class="note">${icon('info')}<div class="grow">This library page could not be found.</div><a class="btn sm" href="#/library">Back to the library</a></div></div>`;
  const merged = pageMerged(p);
  if (merged) return `<div class="page"><div class="note">${icon('merge')}<div class="grow">This page was merged into <a href="#/library/page/${encodeURIComponent(merged)}">${esc(PAGES.get(merged).file)}</a>.</div></div></div>`;
  const r = repo(p.title.includes('/') ? p.title : p.slug) || {full_name: p.title};
  const twin = dupPairs().find(pair => pair.includes(p.slug));
  return repoDetail(r, p, twin ? PAGES.get(twin.find(s => s !== p.slug)) : null);
}
function repoPage(name) {
  const r = repo(name);
  if (!r) return `<div class="page"><div class="note">${icon('info')}<div class="grow">GitRadar has no record of ${esc(name)}.</div><a class="btn sm" href="#/library">Back to the library</a></div></div>`;
  return repoDetail(r, null, null);
}
function repoDetail(r, p, twin) {
  const name = r.full_name; const m = markOf(name);
  const cols = inCollections('repo', name); const ideas = allIdeas().filter(i => ideaEvidence(i).some(e => repoKey(e.name) === repoKey(name)));
  const tags = p ? pageTags(p) : [];
  const merged = p ? ((S.lib[p.slug] || {}).mergedFrom || []).concat(p.merged_from || []) : [];
  return `<div class="page"><div class="page-head"><div class="titles"><h1>${esc(name)}</h1><p class="sub">${esc(r.description || (p && p.desc) || 'No description.')}</p></div>
      <div class="actions"><button class="btn" data-act="ask-repo" data-name="${attr(name)}">${icon('agent')}Ask agent</button><a class="btn ghost" href="${attr(r.url || 'https://github.com/' + name)}" target="_blank" rel="noopener">${icon('external')}Open on GitHub</a></div></div>
    ${twin ? `<div class="note warn" style="margin-bottom:16px">${icon('warn')}<div class="grow"><strong>Possible duplicate.</strong> <a href="#/library/page/${encodeURIComponent(twin.slug)}">${esc(twin.file)}</a> points at the same GitHub address.</div><button class="btn sm" data-act="lib-merge" data-a="${attr(p.slug)}" data-b="${attr(twin.slug)}">${icon('merge')}Merge pages</button></div>` : ''}
    ${!p ? `<div class="note" style="margin-bottom:16px">${icon('info')}<div class="grow">This repo is not in your library yet. Each morning's finds get a library page from the librarian; this one came from ${r.findDays.length ? 'the daily finds of ' + r.findDays.map(fday).join(', ') : 'an idea check'}.</div></div>` : ''}
    <div style="display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:32px">
      <div>
        <section class="section"><h2 style="margin-bottom:6px">Why it matters</h2><p class="prose" style="margin:0">${esc((p && p.why) || pickedBecause(r))}</p></section>
        <section class="section"><div class="markhead"><h2>Your mark</h2>${tip('marks')}<span class="muted small">One mark per repo. Pick another to change it, or the same one again to clear it.</span></div><div class="markbar" style="margin:0" role="group" aria-label="Mark this repo">${MARKS.map(x => `<button class="markbtn" data-act="mark" data-m="${x.id}" data-name="${attr(name)}" aria-pressed="${m === x.id}">${icon(x.icon)}<span>${x.label}</span>${m === x.id ? `<span class="chosen">${icon('check')}<span class="sr-only">chosen</span></span>` : ''}</button>`).join('')}</div></section>
        <section class="section"><h2 style="margin-bottom:8px">Use it</h2><div class="actions">
          <button class="btn" data-act="add-idea" data-name="${attr(name)}">${icon('ideas')}Add to idea</button><button class="btn" data-act="collect-repo" data-name="${attr(name)}">${icon('folderplus')}Add to collection</button>
          <button class="btn" data-act="compare-with" data-name="${attr(name)}">${icon('compare')}Compare with...</button></div>
          ${ideas.length ? `<p class="ink2" style="margin:10px 0 0">In your ideas: ${ideas.map(i => `<a href="#/ideas/${i.id}/evidence">${esc(i.title)}</a>`).join(', ')}.</p>` : ''}
          ${cols.length ? `<p class="ink2" style="margin:6px 0 0">In your collections: ${cols.map(c => `<a href="#/collections/${c.id}">${esc(c.name)}</a>`).join(', ')}.</p>` : ''}</section>
        ${(r.topics || []).length ? `<section class="section"><h2 style="margin-bottom:8px">GitHub topics</h2><div class="actions">${r.topics.map(t => `<span class="chip">${esc(t)}</span>`).join('')}</div></section>` : ''}
      </div>
      <aside>
        ${p ? `<section class="section"><div class="field"><span class="actions" style="gap:4px"><label for="lib-status-sel">Status</label>${tip('library status')}</span><select class="input" id="lib-status-sel" data-change="lib-status" data-slug="${attr(p.slug)}">${LIB_STATUSES.map(s => `<option value="${s}" ${pageStatus(p) === s ? 'selected' : ''}>${LIB_STATUS_WORD[s]}</option>`).join('')}</select></div></section>
        <section class="section"><h2 style="margin-bottom:8px">Tags</h2><div class="actions" style="margin-bottom:8px">${tags.map(t => `<span class="chip">${esc(t)}<button data-act="tag-del" data-slug="${attr(p.slug)}" data-tag="${attr(t)}" aria-label="Remove tag ${attr(t)}">${icon('x')}</button></span>`).join('') || `<span class="muted">${EMPTY}</span>`}</div>
          <form class="actions" data-submit="tag-add" data-slug="${attr(p.slug)}"><input class="input" id="tag-new" placeholder="Add a tag" aria-label="Add a tag" style="flex:1"><button class="btn sm" type="submit">${icon('plus')}Add</button></form></section>` : ''}
        <section class="section"><h2 style="margin-bottom:8px">Facts</h2><dl class="facts"><dt>Stars</dt><dd>${n(r.stars)}</dd><dt>Language</dt><dd>${esc(r.language || 'unknown')}</dd><dt>Kind ${tip('kind')}</dt><dd>${esc(classWord(r.classification))}</dd>
          ${r.created ? `<dt>Created</dt><dd>${fdate(r.created)}</dd>` : ''}${r.pushed ? `<dt>Last push</dt><dd>${fdate(r.pushed)}</dd>` : ''}
          ${p ? `<dt>Page added</dt><dd>${fdate(p.created)}</dd><dt>Page updated</dt><dd>${fdate(p.updated)}</dd><dt>File</dt><dd style="word-break:break-all">${esc(p.file)}</dd>` : ''}
          ${merged.length ? `<dt>Merged from</dt><dd>${esc(merged.join(', '))}</dd>` : ''}${r.findDays.length ? `<dt>In finds on</dt><dd>${r.findDays.map(fday).join(', ')}</dd>` : ''}</dl></section>
      </aside></div></div>`;
}
CHG['lib-status'] = el => { const p = PAGES.get(el.dataset.slug); const prev = pageStatus(p); const v = el.value; doAction(`Status set to ${LIB_STATUS_WORD[v].toLowerCase()}`, () => { pageState(p.slug).status = v; }, () => { pageState(p.slug).status = prev; }); };
ACT['tag-del'] = el => { const p = PAGES.get(el.dataset.slug); const prev = pageTags(p).slice(); doAction(`Removed tag ${el.dataset.tag}`, () => { pageState(p.slug).tags = prev.filter(t => t !== el.dataset.tag); }, () => { pageState(p.slug).tags = prev; }); };
SUB['tag-add'] = f => { const p = PAGES.get(f.dataset.slug); const t = $('#tag-new').value.trim().toLowerCase().replace(/\s+/g, '-'); if (!t) return; const prev = pageTags(p).slice(); if (prev.includes(t)) { toast('That tag is already there', null); return; } doAction(`Added tag ${t}`, () => { pageState(p.slug).tags = prev.concat(t); }, () => { pageState(p.slug).tags = prev; }); setTimeout(() => { const i = $('#tag-new'); if (i) i.focus(); }, 0); };
ACT['compare-with'] = el => {
  const base = el.dataset.name; const r = repo(base);
  const cands = libraryMatches(base, base + ' ' + (r.description || '')).map(x => x.p.title).concat(D.finds[D.today].slice(0, 12).map(f => f.full_name)).filter(x => repoKey(x) !== repoKey(base));
  const uniq = [...new Set(cands)].slice(0, 14);
  openModal(`<div class="dialog-head"><h2>Compare ${esc(base)} with...</h2><button class="btn ghost icon" data-act="close" aria-label="Close">${icon('x')}</button></div>
    <div class="dialog-body"><p class="muted" style="margin-top:0">Pick up to three. Similar library pages are listed first, then today's top finds.</p><div class="picker-list">${uniq.map(x => `<label><input type="checkbox" name="cw" value="${attr(x)}"> ${esc(x)}</label>`).join('')}</div></div>
    <div class="dialog-foot"><button class="btn" data-act="close">Cancel</button><button class="btn primary" data-act="cw-go">Compare</button></div>`, {label: 'Compare with', center: true});
  ACT['cw-go'] = () => { const pick = $$('input[name=cw]:checked').map(i => i.value).slice(0, 3); closeModal(true); openCompare([base].concat(pick)); };
};
PLACE_KEYDOWN.library = e => {
  if (ROUTE.parts[0]) return;
  const rows = $$('tr.clickable'); if (!rows.length) return; let i = rows.findIndex(r => r.classList.contains('sel'));
  const k = e.key.toLowerCase();
  const setSel = j => { rows.forEach(r => r.classList.remove('sel')); rows[j].classList.add('sel'); rows[j].scrollIntoView({block: 'nearest'}); };
  if (k === 'j') setSel(Math.min(rows.length - 1, i + 1)); else if (k === 'k') setSel(Math.max(0, i - 1));
  else if (k === 'enter' && i >= 0) go(rows[i].dataset.href);
  else if (k === 'x' && i >= 0) { const cb = rows[i].querySelector('input'); cb.checked = !cb.checked; cb.dispatchEvent(new Event('change', {bubbles: true})); }
};
