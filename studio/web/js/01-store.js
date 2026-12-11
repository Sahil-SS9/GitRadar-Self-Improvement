/* The one store. Live data from GR_DATA; the owner's actions live in S and are saved by the server. */
const MARKS = [
  {id: 'useful', label: 'Useful', key: '1', icon: 'useful'},
  {id: 'tried', label: 'Tried', key: '2', icon: 'tried'},
  {id: 'notforme', label: 'Not for me', key: '3', icon: 'notforme'},
  {id: 'known', label: 'Already known', key: '4', icon: 'known'},
];
const MARK = Object.fromEntries(MARKS.map(m => [m.id, m]));
const STATUSES = [
  {id: 'exploring', label: 'Exploring'}, {id: 'building', label: 'Building'},
  {id: 'parked', label: 'Parked'}, {id: 'dropped', label: 'Dropped'}];
const LIB_STATUSES = ['evaluated', 'monitoring', 'installed', 'extracted', 'forked', 'archived'];
const LIB_STATUS_WORD = {evaluated: 'Evaluated', monitoring: 'Watching', installed: 'Installed', extracted: 'Ideas taken', forked: 'Forked', archived: 'Archived'};
const RELS = [
  {id: 'exists', label: 'Already exists', q: 'Is someone already doing this?'},
  {id: 'build', label: 'Could build on', q: 'What could it be built from?'},
  {id: 'asking', label: 'People asking', q: 'Is anyone asking for it?'},
  {id: 'notes', label: 'Notes', q: 'Everything else worth knowing'},
];
const REL = Object.fromEntries(RELS.map(r => [r.id, r]));

function freshState() {
  return {
    marks: {}, ideaOrder: D.ideas.map(i => i.id), ideas: {}, lib: {}, collections: [], saved: [],
    interests: D.interests.map(i => ({word: i.word, level: i.level})),
    settings: {sources: Object.fromEntries(D.settings.sources.map(s => [s.id, s.on])),
      demand: Object.fromEntries(D.settings.demandSources.map(s => [s.id, s.on])), judge: true, runAt: '04:31',
      impressions: !!D.settings.learning.record_impressions, theme: 'dark', agentScopeOnly: true},
    notifRead: {}, tourDone: false, agent: [], checks: [], log: []
  };
}
/* The page is served by gitradar-studio.py. The owner's arrangement lives in the studio file on
   the server, marks live in GitRadar's marks file, interests and sources in GitRadar's settings:
   nothing is kept only in this browser. */
function api(method, path, body) {
  return fetch(path, {method, headers: {'Content-Type': 'application/json', 'X-GitRadar-Studio': window.GR_API.token},
    body: body === undefined ? undefined : JSON.stringify(body)})
    .then(r => r.json().catch(() => ({})).then(j => { if (!r.ok) throw new Error(j.error || ('HTTP ' + r.status)); return j; }));
}
let S = Object.assign(freshState(), (window.GR_STATE && window.GR_STATE.studio) || {});
/* What GitRadar itself holds always wins over anything remembered in the studio file. */
S.marks = Object.assign({}, D.marks || {});
S.interests = D.interests.map(i => ({word: i.word, level: i.level}));
S.settings.sources = Object.fromEntries(D.settings.sources.map(s => [s.id, s.on]));
S.settings.demand = Object.fromEntries(D.settings.demandSources.map(s => [s.id, s.on]));
S.settings.impressions = !!D.settings.learning.record_impressions;
delete S.newIdeas; delete S.libQueue;
S.agent = (S.agent || []).filter(m => !m.pending);
let saveTimer = null;
let SYNCED_MARKS = JSON.parse(JSON.stringify(S.marks));
let SAVE_FAILED = false;
function syncMarks() {
  /* Send every mark that differs from what the server last confirmed: a new mark, a change,
     a clear or an undo all reduce to "this repo now has mark X, and had Y". */
  const keys = new Set([...Object.keys(S.marks), ...Object.keys(SYNCED_MARKS)]);
  keys.forEach(k => {
    const now = S.marks[k] ? S.marks[k].m : null, was = SYNCED_MARKS[k] ? SYNCED_MARKS[k].m : null;
    if (now === was) return;
    const name = (S.marks[k] || SYNCED_MARKS[k]).name || k;
    if (now) SYNCED_MARKS[k] = S.marks[k]; else delete SYNCED_MARKS[k];
    api('POST', '/api/mark', {name, mark: now, undo: was}).then(res => {
      if (res.marks) D.realMarks = res.marks;
      render();
    }).catch(e => {
      if (was) SYNCED_MARKS[k] = {m: was, name}; else delete SYNCED_MARKS[k];
      if (was) S.marks[k] = {m: was, name, at: new Date().toISOString()}; else delete S.marks[k];
      toast('Could not save the mark on ' + name + ': ' + e.message, null); render();
    });
  });
}
function arrangement() {
  const keep = Object.assign({}, S);
  ['marks', 'interests'].forEach(k => delete keep[k]);
  keep.settings = {theme: S.settings.theme, agentScopeOnly: S.settings.agentScopeOnly};
  return keep;
}
function saveNow() {
  return api('PUT', '/api/state', arrangement()).then(() => { if (SAVE_FAILED) { SAVE_FAILED = false; toast('Saved again', null); } })
    .catch(e => { SAVE_FAILED = true; toast('Could not save your changes: ' + e.message, null); });
}
function save() { clearTimeout(saveTimer); syncMarks(); saveTimer = setTimeout(saveNow, 300); }
/* A change to GitRadar's own settings: written (with a backup) before the page shows it as done. */
function putSettings(changes, done, undo) {
  return api('PUT', '/api/settings', {changes}).then(() => { if (done) done(); render(); })
    .catch(e => { if (undo) undo(); toast('Not saved: ' + e.message, null); render(); });
}
function resetAll() { const keep = {marks: S.marks, interests: S.interests, settings: S.settings}; S = Object.assign(freshState(), keep); S.tourDone = true; save(); }

/* ---- one word per concept, no private names: tidy the shown text once, at load ---- */
(function tidyData() {
  const src = s => String(s || '').replace(/Today's radar/g, "Today's finds").replace(/earlier radar finds/g, 'earlier finds').replace(/earlier radar lists/g, 'earlier daily lists');
  Object.values(D.finds).forEach(list => list.forEach(f => { f.why = publicText(f.why); f.description = publicText(f.description); }));
  D.library.forEach(p => { p.why = publicText(p.why); p.desc = publicText(p.desc); });
  D.ideas.forEach(i => (i.evidence || []).forEach(e => { e.source = src(e.source); e.why = publicText(e.why); }));
})();
/* Where an idea's evidence came from, in words, so the banner never contradicts the list. */
function evidenceOrigins(i) {
  const ev = ideaEvidence(i); const c = {brief: 0, finds: 0, check: 0, you: 0};
  ev.forEach(e => { const s = e.source || ''; if (e.added) c.you++; else if (/^Idea check/.test(s)) c.check++; else if (/^Today's finds/.test(s)) c.finds++; else c.brief++; });
  return c;
}

/* ---- marks: the owner's real count comes from GitRadar's own marks file, read at build time (read-only) ---- */
function realMarks() { return D.realMarks && D.realMarks.count != null ? D.realMarks.count : null; }
function marksTotal() { return realMarks(); }
function marksMeter() {
  const t = marksTotal() || 0; const need = D.settings.learning.min_marks || 100;
  return `<div class="meter" role="img" aria-label="${t} of ${need} marks"><i style="width:${Math.min(100, 100 * t / need)}%"></i></div><div class="small ink2">${t} of ${need} marks. GitRadar starts learning what you like at ${need}.</div>`;
}

/* ---- undo ---- */
const UNDO = [];
function doAction(label, apply, revert, opts = {}) {
  apply(); save(); UNDO.push({label, revert});
  toast(label, opts.noUndo ? null : () => { revert(); save(); render(); toast('Undone: ' + label.toLowerCase(), null); });
  render();
}
function undoLast() { const u = UNDO.pop(); if (!u) { toast('Nothing to undo', null); return; } u.revert(); save(); render(); toast('Undone: ' + u.label.toLowerCase(), null); }
function logEvent(text, ideaId) { S.log.unshift({at: new Date().toISOString(), text, ideaId}); if (S.log.length > 200) S.log.pop(); }

/* ---- repos: one record per GitHub repo, joined from finds and library pages ---- */
const REPOS = new Map();
function repoKey(name) { return String(name || '').toLowerCase(); }
function addLibraryPage(p) {
  /* A library page: registered once, from the loaded set at start or from a full-library search later. */
  if (PAGES && PAGES.has(p.slug)) return;
  if (PAGES) { PAGES.set(p.slug, p); D.library.push(p); }
  const name = p.title.includes('/') ? p.title : p.slug;
  const k = repoKey(name);
  const r = REPOS.get(k) || {full_name: name, libSlugs: [], findDays: []};
  if (!r.libSlugs.includes(p.slug)) r.libSlugs.push(p.slug);
  if (!r.description && p.desc) r.description = p.desc;
  if (r.stars == null && p.stars != null) r.stars = p.stars;
  r.language = r.language || p.language; r.classification = r.classification || p.classification;
  r.why = r.why || p.why; r.url = r.url || p.url;
  REPOS.set(k, r);
}
var PAGES = null;
(function indexRepos() {
  for (const [day, list] of Object.entries(D.finds)) {
    list.forEach((f, i) => {
      const k = repoKey(f.full_name);
      const r = REPOS.get(k) || {full_name: f.full_name, libSlugs: [], findDays: []};
      if (!r.findDays.includes(day)) r.findDays.push(day);
      for (const key of ['description', 'stars', 'forks', 'language', 'topics', 'created', 'pushed', 'issues', 'license', 'classification', 'score', 'why']) {
        if (r[key] == null && f[key] != null) r[key] = f[key];
      }
      r.url = r.url || f.html_url;
      REPOS.set(k, r);
    });
  }
  D.library.forEach(addLibraryPage);
})();
PAGES = new Map(D.library.map(p => [p.slug, p]));
function repo(name) { return REPOS.get(repoKey(name)); }
function pageState(slug) { return S.lib[slug] || (S.lib[slug] = {}); }
function pageTags(p) { return (S.lib[p.slug] && S.lib[p.slug].tags) || p.tags; }
function pageStatus(p) { return (S.lib[p.slug] && S.lib[p.slug].status) || p.status || 'evaluated'; }
function pageMerged(p) { return S.lib[p.slug] && S.lib[p.slug].merged; }
function livePages() { return D.library.filter(p => !pageMerged(p)); }
function dupPairs() { return D.duplicates.filter(pair => pair.every(s => PAGES.has(s) && !pageMerged(PAGES.get(s)))); }
function libraryTotal() { return D.libraryTotal - D.library.filter(pageMerged).length; }
function mainSlug(r) { return (r.libSlugs || []).find(s => !pageMerged(PAGES.get(s))) || null; }
function repoHref(name) {
  const r = repo(name); if (!r) return '#/library';
  const s = mainSlug(r);
  return s ? '#/library/page/' + encodeURIComponent(s) : '#/library/repo/' + r.full_name.split('/').map(encodeURIComponent).join('/');
}
function markOf(name) { const m = S.marks[repoKey(name)]; return m ? m.m : null; }
function marksCount() { return Object.keys(S.marks).length; }

/* ---- ideas ---- */
function ideaState(id) { return S.ideas[id] || (S.ideas[id] = {}); }
function allIdeas() { return D.ideas; }
function idea(id) { return allIdeas().find(i => i.id === id); }
function ideasOrdered() {
  const all = allIdeas(); const order = S.ideaOrder.filter(id => all.some(i => i.id === id));
  all.forEach(i => { if (!order.includes(i.id)) order.push(i.id); });
  S.ideaOrder = order; return order.map(id => all.find(i => i.id === id));
}
function ideaRank(id) { return ideasOrdered().findIndex(i => i.id === id) + 1; }
function ideaStatus(i) { return (S.ideas[i.id] && S.ideas[i.id].status) || i.status || 'exploring'; }
function ideaEvidence(i) {
  const st = S.ideas[i.id] || {};
  return (i.evidence || []).concat((st.added || []).map(a => ({...a, added: true})));
}
function ideaTasks(i) {
  const st = ideaState(i.id);
  if (!st.tasks) st.tasks = (i.milestones || []).map((m, k) => ({id: i.id + '-m' + k, text: m.what, when: m.when, done: false, fromBrief: true}));
  return st.tasks;
}
function ideaChecked(i) { return i.checked || S.checks.some(c => c.ideaId === i.id); }
function needsAttention(i) {
  const reasons = [];
  if (!ideaChecked(i)) reasons.push('No idea check yet');
  if (ideaStatus(i) === 'exploring' && !ideaTasks(i).some(t => t.done)) reasons.push('No plan steps done');
  return reasons;
}
/* When the idea last changed: your own latest change, else the date its brief was prepared. */
function ideaTouched(i) {
  const mine = S.log.find(x => x.ideaId === i.id);
  if (mine) return fdate(mine.at.slice(0, 10)) + ' at ' + new Date(mine.at).toTimeString().slice(0, 5);
  return i.prepared || (i.created ? fdate(i.created.slice(0, 10)) : 'unknown');
}
function ideaNext(i) {
  const t = ideaTasks(i).find(x => !x.done);
  if (t) return t.text;
  return ideaChecked(i) ? 'Add the first plan step' : 'Run an idea check';
}

/* ---- collections ---- */
function collection(id) { return S.collections.find(c => c.id === id); }
function inCollections(kind, id) { return S.collections.filter(c => c.items.some(it => it.kind === kind && it.id === id)); }

/* ---- notifications: built from real events in the data ---- */
function notifications() {
  const run = D.runs[D.runs.length - 1];
  const ref = D.refreshes[D.refreshes.length - 1];
  const list = [];
  if (run && run.state !== 'missing') list.push({id: 'run-' + run.date, icon: run.state === 'ok' ? 'ok' : 'warn', t: run.state === 'ok' ? `Today's run finished at ${run.finished || run.time}` : `Today's run ${run.state === 'partial' ? 'finished part-way' : 'left no list'}`, d: `${n(run.listed || 0)} repos listed, ${(D.finds[D.today] || []).length} picked for you.`, href: '#/today', when: fdate(run.date)});
  if (ref) list.push({id: 'ref-' + ref.date, icon: 'library', t: ref.state === 'skipped' ? `Library refresh skipped on ${fdate(ref.date)}` : `Library refreshed: ${ref.added} repos added`, d: ref.state === 'skipped' ? (ref.note || 'GitRadar produced no repo list that day.') : (ref.stamp ? `Index stamped ${ref.stamp}.` : 'From the morning run.'), href: '#/activity/library', when: fdate(ref.date)});
  if (D.check) list.push({id: 'check-' + D.check.date + '-' + D.check.idea.length, icon: D.check.lanes.every(l => l.state === 'ok') ? 'ok' : 'warn', t: `Idea check finished, ${D.check.lanes.filter(l => l.state === 'ok').length} of ${D.check.lanes.length} parts ran`, d: `${D.check.idea.slice(0, 60)}: ${D.check.found.exists} repos already exist, ${D.check.asking.people} people asking.`, href: D.check.ideaId ? '#/ideas/' + D.check.ideaId + '/evidence' : '#/activity', when: fdate(D.check.date)});
  if (D.score && D.score.latest != null) list.push({id: 'score-' + D.score.latest + '-' + D.score.outOf, icon: 'activity', t: `Weekly score: ${D.score.latest} of ${D.score.outOf}`, d: `In a test of ${D.score.outOf} ideas the search found a known answer for ${D.score.latest}; the target is ${D.score.pass_}.`, href: '#/activity/scores', when: 'This week'});
  if (dupPairs().length) list.push({id: 'dups-' + dupPairs().length, icon: 'merge', t: `${dupPairs().length} repos have two library pages`, d: 'Same repo, names differ only in capitals.', href: '#/library?dups=1', when: fdate(D.today)});
  return list;
}
function unreadCount() { return notifications().filter(x => !S.notifRead[x.id]).length; }
