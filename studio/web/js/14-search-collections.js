/* Search: everything (repos, ideas, notes) with filters and saved searches. */
const SEARCH_UI = {kind: '', lang: '', where: '', full: null, asked: null};
function hl(text, q) {
  const t = esc(text || ''); if (!q) return t;
  const re = new RegExp('(' + q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').split(/\s+/).filter(Boolean).join('|') + ')', 'ig');
  return t.replace(re, '<strong style="color:var(--ink)">$1</strong>');
}
function searchAll(q) {
  const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
  const hit = s => { const l = String(s || '').toLowerCase(); return terms.every(t => l.includes(t)); };
  const repos = [];
  for (const r of REPOS.values()) {
    const slug = mainSlug(r); if (r.libSlugs.length && !slug && !r.findDays.length) continue;
    const tags = slug ? pageTags(PAGES.get(slug)) : [];
    if (!hit([r.full_name, r.description, r.why, (r.topics || []).join(' '), tags.join(' ')].join(' '))) continue;
    if (SEARCH_UI.kind && r.classification !== SEARCH_UI.kind) continue;
    if (SEARCH_UI.lang && (r.language || 'unknown') !== SEARCH_UI.lang) continue;
    if (SEARCH_UI.where === 'library' && !slug) continue;
    if (SEARCH_UI.where === 'finds' && !r.findDays.length) continue;
    if (SEARCH_UI.where === 'marked' && !markOf(r.full_name)) continue;
    repos.push(r);
  }
  repos.sort((a, b) => (repoKey(a.full_name).includes(terms[0]) ? 0 : 1) - (repoKey(b.full_name).includes(terms[0]) ? 0 : 1) || (b.stars || 0) - (a.stars || 0));
  const ideas = allIdeas().filter(i => hit([i.title, i.pitch, i.problem, i.concept, i.mvp, i.competition, i.direction, ideaState(i.id).notes].join(' ')));
  const notes = [];
  allIdeas().forEach(i => {
    ideaEvidence(i).filter(e => e.kind === 'note' && hit(e.name + ' ' + e.why)).forEach(e => notes.push({title: e.name, text: e.why, where: i.title + ', evidence', href: '#/ideas/' + i.id + '/evidence'}));
    const nt = ideaState(i.id).notes; if (nt && hit(nt)) notes.push({title: 'Your notes on ' + i.title, text: nt, where: i.title + ', brief', href: '#/ideas/' + i.id + '/brief'});
    (ideaState(i.id).tasks || []).filter(t => hit(t.text)).forEach(t => notes.push({title: 'Plan step', text: t.text, where: i.title + ', plan', href: '#/ideas/' + i.id + '/plan'}));
  });
  return {repos, ideas, notes};
}
VIEWS.search = {
  render(r) {
    const q = (r.q.get('q') || '').trim(); const type = r.q.get('type') || 'all';
    if (q && SEARCH_UI.asked !== q) {
      /* The page holds the most recent library pages; the server searches every one. */
      SEARCH_UI.asked = q;
      api('GET', '/api/library?q=' + encodeURIComponent(q)).then(res => {
        res.pages.forEach(addLibraryPage); SEARCH_UI.full = q;
        if (ROUTE.place === 'search') render();
      }).catch(e => { SEARCH_UI.asked = null; toast('Could not search the whole library: ' + e.message, null); });
    }
    const res = q ? searchAll(q) : {repos: [], ideas: [], notes: []};
    const total = res.repos.length + res.ideas.length + res.notes.length;
    const qs = t => '#/search?q=' + encodeURIComponent(q) + (t !== 'all' ? '&type=' + t : '');
    const show = t => type === 'all' || type === t;
    const kinds = [...new Set([...REPOS.values()].map(x => x.classification).filter(Boolean))].sort();
    const langs = [...new Set(res.repos.map(x => x.language || 'unknown'))].sort();
    const saved = S.saved;
    return `<div class="page wide" style="max-width:1320px"><div style="display:grid;grid-template-columns:220px minmax(0,1fr);gap:32px">
      <aside><h2 style="margin-bottom:8px">Saved searches</h2>
        ${saved.length ? `<div class="rows">${saved.map(s => `<div class="row dense" data-href="#/search?q=${encodeURIComponent(s.q)}"><div class="main"><div class="t" style="font-size:13px">${esc(s.name)}</div></div><button class="btn ghost icon sm" data-act="saved-del" data-id="${s.id}" aria-label="Delete saved search ${attr(s.name)}">${icon('x')}</button></div>`).join('')}</div>` : `<p class="muted" style="margin-top:0">${EMPTY} Search for something, then press Save this search.</p>`}
        <h2 style="margin:20px 0 8px">Try</h2><div class="actions">${['memory', 'mcp server', 'voice', 'bookmark', 'screen'].map(w => `<a class="chip" href="#/search?q=${encodeURIComponent(w)}">${esc(w)}</a>`).join('')}</div></aside>
      <div>
        <form class="actions" data-submit="search-page" style="margin-bottom:12px"><input class="input" id="search-q" value="${attr(q)}" placeholder="Search repos, ideas and notes" aria-label="Search" style="flex:1;height:40px;font-size:15px" ${q ? '' : 'autofocus'}><button class="btn primary" type="submit" style="height:40px">${icon('search')}Search</button>
          ${q ? `<button class="btn" type="button" data-act="saved-add" style="height:40px">${icon('save')}Save this search</button>` : ''}</form>
        ${q ? `<nav class="tabs" role="tablist" aria-label="Result types">${[['all', 'Everything', total], ['repos', 'Repos', res.repos.length], ['ideas', 'Ideas', res.ideas.length], ['notes', 'Notes', res.notes.length]].map(([t, l, c]) => `<a role="tab" href="${qs(t)}" aria-selected="${type === t}">${labelCount(l, c)}</a>`).join('')}</nav>
          <div class="toolbar"><select class="input" data-change="search-f" data-k="where" aria-label="Where"><option value="">Anywhere</option><option value="library" ${SEARCH_UI.where === 'library' ? 'selected' : ''}>In the library</option><option value="finds" ${SEARCH_UI.where === 'finds' ? 'selected' : ''}>In daily finds</option><option value="marked" ${SEARCH_UI.where === 'marked' ? 'selected' : ''}>Marked by you</option></select>
            <select class="input" data-change="search-f" data-k="kind" aria-label="Kind"><option value="">Any kind</option>${kinds.map(k => `<option value="${attr(k)}" ${SEARCH_UI.kind === k ? 'selected' : ''}>${esc(classWord(k))}</option>`).join('')}</select>
            <select class="input" data-change="search-f" data-k="lang" aria-label="Language"><option value="">Any language</option>${langs.map(k => `<option ${SEARCH_UI.lang === k ? 'selected' : ''}>${esc(k)}</option>`).join('')}</select>
            <span class="muted small">Repo filters apply to repos only. ${SEARCH_UI.full === q ? `Searched all ${n(D.libraryTotal)} library pages.` : `Searching all ${n(D.libraryTotal)} library pages${ELL}`}</span></div>
          ${total ? '' : `<div class="state-box"><p>Nothing yet for "${esc(q)}". Try fewer words, or <button class="btn sm" data-act="check-from-search">run an idea check on it</button></p></div>`}
          ${show('ideas') && res.ideas.length ? `<section class="section"><h2 style="margin-bottom:6px">${labelCount('Ideas', res.ideas.length)}</h2>${res.ideas.map(i => `<div class="row" data-href="#/ideas/${i.id}"><span class="rk">${ideaRank(i.id)}</span><div class="main"><div class="t">${hl(i.title, q)}</div><div class="d">${hl(i.pitch, q)}</div></div><span class="meta">${STATUSES.find(s => s.id === ideaStatus(i)).label}</span></div>`).join('')}</section>` : ''}
          ${show('repos') && res.repos.length ? `<section class="section"><h2 style="margin-bottom:6px">${labelCount('Repos', res.repos.length)}</h2>${res.repos.slice(0, type === 'repos' ? 200 : 25).map(x => `<div class="row" data-href="${repoHref(x.full_name)}"><div class="main"><div class="t" data-peek="${attr(x.full_name)}">${hl(x.full_name, q)}</div><div class="d">${hl(x.description, q)}</div></div><span class="meta">${mainSlug(x) ? 'In your library' : 'Finds ' + fday(x.findDays[0])}</span>${markOf(x.full_name) ? `<span class="mark-word">${MARK[markOf(x.full_name)].label}</span>` : ''}</div>`).join('')}
            ${type === 'all' && res.repos.length > 25 ? `<p><a href="${qs('repos')}">See all ${res.repos.length} repos</a></p>` : ''}</section>` : ''}
          ${show('notes') && res.notes.length ? `<section class="section"><h2 style="margin-bottom:6px">${labelCount('Notes', res.notes.length)}</h2>${res.notes.map(x => `<div class="row" data-href="${x.href}"><div class="main"><div class="t">${hl(x.title, q)}</div><div class="d">${hl(x.text, q)}</div></div><span class="meta">${esc(x.where)}</span></div>`).join('')}</section>` : ''}`
        : `<div class="state-box"><h1 style="margin-bottom:6px">Search everything</h1><p class="ink2">Repos from your library and daily finds, your ideas and their briefs, and notes (evidence notes, your own notes and plan steps).</p></div>`}
      </div></div></div>`;
  },
  crumbs(r) { const q = r.q.get('q'); return q ? [{label: `"${q}"`, href: location.hash}] : []; },
};
SUB['search-page'] = () => { const q = $('#search-q').value.trim(); go('#/search' + (q ? '?q=' + encodeURIComponent(q) : '')); };
CHG['search-f'] = el => { SEARCH_UI[el.dataset.k] = el.value; render(); };
ACT['check-from-search'] = () => { openCheck(); setTimeout(() => { const t = $('#ck-text'); if (t) t.value = ROUTE.q.get('q') || ''; }, 0); };
ACT['saved-add'] = () => {
  const q = ROUTE.q.get('q') || '';
  openModal(`<div class="dialog-head"><h2>Save this search</h2></div><form class="dialog-body" data-submit="saved-ok"><label class="field">Name<input class="input" id="saved-name" value="${attr(q)}" autofocus></label><p class="muted small">Searches for "${esc(q)}". It will appear under Saved searches.</p></form>
    <div class="dialog-foot"><button class="btn" data-act="close">Cancel</button><button class="btn primary" data-act="saved-ok">Save search</button></div>`, {label: 'Save this search', center: true});
};
SUB['saved-ok'] = () => ACT['saved-ok']();
ACT['saved-ok'] = () => { const q = ROUTE.q.get('q') || ''; const name = $('#saved-name').value.trim() || q; closeModal(); const id = uid(); doAction(`Saved search "${name}"`, () => { S.saved.push({id, name, q}); }, () => { S.saved = S.saved.filter(s => s.id !== id); }); };
ACT['saved-del'] = el => { const before = S.saved.slice(); const s = S.saved.find(x => x.id === el.dataset.id); doAction(`Deleted saved search "${s.name}"`, () => { S.saved = before.filter(x => x.id !== s.id); }, () => { S.saved = before; }); };

/* Collections: your own groupings of repos and ideas. */
VIEWS.collections = {
  crumbs(r) { if (!r.parts[0]) return []; const c = collection(r.parts[0]); return [{label: c ? c.name : 'Not found', href: location.hash}]; },
  render(r) { return r.parts[0] ? collectionPage(collection(r.parts[0])) : collectionsList(); },
};
function collectionsList() {
  return `<div class="page"><div class="page-head"><div class="titles"><h1>Collections</h1><p class="sub">Group repos and ideas any way you like: a shortlist, a reading list, parts for one build.</p></div><button class="btn primary" data-act="col-create">${icon('plus')}New collection</button></div>
    ${S.collections.length ? `<div class="rows">${S.collections.map(c => { const r = c.items.filter(x => x.kind === 'repo').length; return `<div class="row" data-href="#/collections/${c.id}"><span>${icon('collections')}</span><div class="main"><div class="t">${esc(c.name)}</div><div class="d">${plural(r, 'repo')}, ${plural(c.items.length - r, 'idea')}</div></div><span class="meta">Made ${fdate(c.created.slice(0, 10))}</span></div>`; }).join('')}</div>`
      : `<div class="state-box"><p>${EMPTY} Make one here, or use "Add to collection" on any repo or idea.</p></div>`}</div>`;
}
ACT['col-create'] = () => {
  openModal(`<div class="dialog-head"><h2>New collection</h2></div><form class="dialog-body" data-submit="col-create-ok"><label class="field">Name<input class="input" id="col-create-name" placeholder="For example: Parts for Lens" autofocus></label></form>
    <div class="dialog-foot"><button class="btn" data-act="close">Cancel</button><button class="btn primary" data-act="col-create-ok">Create collection</button></div>`, {label: 'New collection', center: true});
};
SUB['col-create-ok'] = () => ACT['col-create-ok']();
ACT['col-create-ok'] = () => { const name = $('#col-create-name').value.trim(); if (!name) return; closeModal(); const c = {id: uid(), name, items: [], created: new Date().toISOString()}; doAction(`Created collection ${name}`, () => { S.collections.push(c); }, () => { S.collections = S.collections.filter(x => x.id !== c.id); }); go('#/collections/' + c.id); };
function collectionPage(c) {
  if (!c) return `<div class="page"><div class="note">${icon('info')}<div class="grow">This collection no longer exists.</div><a class="btn sm" href="#/collections">All collections</a></div></div>`;
  const repos = c.items.filter(x => x.kind === 'repo').map(x => repo(x.id)).filter(Boolean); const ideas = c.items.filter(x => x.kind === 'idea').map(x => idea(x.id)).filter(Boolean);
  return `<div class="page"><div class="page-head"><div class="titles"><h1>${esc(c.name)}</h1><p class="sub">${plural(repos.length, 'repo')} and ${plural(ideas.length, 'idea')}.</p></div>
    <div class="actions"><button class="btn" data-act="col-compare" data-id="${c.id}" ${repos.length < 2 ? 'disabled' : ''}>${icon('compare')}Compare repos</button><button class="btn" data-act="col-ask" data-id="${c.id}">${icon('agent')}Ask agent</button><button class="btn" data-act="col-rename" data-id="${c.id}">${icon('edit')}Rename</button><button class="btn danger" data-act="col-delete" data-id="${c.id}">${icon('trash')}Delete</button></div></div>
    ${c.items.length ? '' : `<p class="muted">${EMPTY} Use "Add to collection" on any repo or idea to put it here.</p>`}
    ${ideas.length ? `<section class="section"><h2 style="margin-bottom:6px">Ideas</h2>${ideas.map(i => `<div class="row" data-href="#/ideas/${i.id}"><span class="rk">${ideaRank(i.id)}</span><div class="main"><div class="t">${esc(i.title)}</div><div class="d">${inlineMd(i.pitch)}</div></div><button class="btn ghost sm" data-act="col-remove" data-id="${c.id}" data-kind="idea" data-item="${attr(i.id)}">Remove</button></div>`).join('')}</section>` : ''}
    ${repos.length ? `<section class="section"><h2 style="margin-bottom:6px">Repos</h2>${repos.map(r => `<div class="row" data-href="${repoHref(r.full_name)}"><div class="main"><div class="t" data-peek="${attr(r.full_name)}">${esc(r.full_name)}</div><div class="d">${esc(r.description || '')}</div></div><span class="meta">${n(r.stars)} stars</span><button class="btn ghost sm" data-act="col-remove" data-id="${c.id}" data-kind="repo" data-item="${attr(r.full_name)}">Remove</button></div>`).join('')}</section>` : ''}</div>`;
}
ACT['col-remove'] = el => { const c = collection(el.dataset.id); const before = c.items.slice(); doAction('Removed from ' + c.name, () => { c.items = before.filter(x => !(x.kind === el.dataset.kind && x.id === el.dataset.item)); }, () => { c.items = before; }); };
ACT['col-compare'] = el => openCompare(collection(el.dataset.id).items.filter(x => x.kind === 'repo').map(x => x.id).slice(0, 4));
ACT['col-ask'] = el => { AGENT.scope = {kind: 'collection', id: el.dataset.id}; toggleAgent(true); };
ACT['col-rename'] = el => { const c = collection(el.dataset.id); openModal(`<div class="dialog-head"><h2>Rename collection</h2></div><form class="dialog-body" data-submit="col-rename-ok"><label class="field">Name<input class="input" id="col-rn" value="${attr(c.name)}" autofocus></label></form><div class="dialog-foot"><button class="btn" data-act="close">Cancel</button><button class="btn primary" data-act="col-rename-ok">Rename</button></div>`, {label: 'Rename collection', center: true});
  ACT['col-rename-ok'] = SUB['col-rename-ok'] = () => { const v = $('#col-rn').value.trim(); if (!v) return; const old = c.name; closeModal(); doAction('Renamed to ' + v, () => { c.name = v; }, () => { c.name = old; }); }; };
ACT['col-delete'] = el => { const c = collection(el.dataset.id); confirmDialog({title: `Delete ${c.name}?`, danger: true, ok: 'Delete collection', body: `<p class="ink2" style="margin-top:0">The collection and its list of ${plural(c.items.length, 'item')} go. The repos and ideas themselves stay where they are. You can undo straight after.</p>`,
  onOk: () => { const before = S.collections.slice(); doAction(`Deleted collection ${c.name}`, () => { S.collections = before.filter(x => x.id !== c.id); }, () => { S.collections = before; }); go('#/collections'); }}); };
