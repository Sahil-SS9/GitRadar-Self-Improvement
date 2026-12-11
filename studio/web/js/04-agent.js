/* Ask agent: a right-hand panel that pushes the page. It sends your question, with what you are looking at
   (the scope), to your own Hermes agent on this machine, and shows its answer with the page's own actions
   for that scope underneath. */
const AGENT = {open: false, pinned: null, scope: null};
function routeScope() {
  const r = ROUTE;
  if (r.place === 'today') { const sel = TODAY_UI.sel; if (sel) return {kind: 'repo', id: sel}; }
  if (r.place === 'library' && r.parts[0] === 'page') { const p = PAGES.get(r.parts[1]); if (p) return {kind: 'repo', id: repo(p.title.includes('/') ? p.title : p.slug).full_name}; }
  if (r.place === 'library' && r.parts[0] === 'repo') return {kind: 'repo', id: r.parts.slice(1).join('/')};
  if (r.place === 'ideas' && r.parts[0]) return {kind: 'idea', id: r.parts[0]};
  if (r.place === 'collections' && r.parts[0] && collection(r.parts[0])) return {kind: 'collection', id: r.parts[0]};
  return {kind: 'all'};
}
function agentScope() { return AGENT.scope || routeScope(); }
function scopeLabel(s) {
  if (s.kind === 'repo') return s.id;
  if (s.kind === 'repos') return s.ids.length + ' repos: ' + s.ids.join(', ');
  if (s.kind === 'idea') return idea(s.id) ? idea(s.id).title : 'Idea';
  if (s.kind === 'collection') return 'Collection: ' + (collection(s.id) || {}).name;
  return 'Everything in GitRadar';
}
function toggleAgent(force) {
  AGENT.open = force == null ? !AGENT.open : force;
  if (!AGENT.open) AGENT.scope = null;
  renderTop(); renderAgent();
  // Focus at once (the panel is already rendered), so an Esc pressed straight after opening closes it.
  if (AGENT.open) { const t = $('#agent-q'); if (t) t.focus(); }
  else { const b = $('[data-act=agent]'); if (b) b.focus(); }
}
ACT.agent = () => toggleAgent();
ACT['agent-close'] = () => toggleAgent(false);
ACT['agent-unscope'] = () => { AGENT.scope = {kind: 'all'}; renderAgent(); };
ACT['agent-clear'] = () => { S.agent = []; save(); renderAgent(); };
function suggestions(s) {
  if (s.kind === 'repo') return ['Why does this matter?', 'Is there something like it in my library?', 'Which of my ideas could use it?'];
  if (s.kind === 'repos') return ['Compare these for me', 'Which one should I try first?'];
  if (s.kind === 'idea') return ['What is the strongest reason not to build this?', 'What should I do next?', 'What already exists?'];
  if (s.kind === 'collection') return ['What do these have in common?'];
  return ['What needs my attention today?', 'Which interests brought in the most finds today?'];
}
function renderAgent() {
  const el = $('#agent');
  el.hidden = !AGENT.open;
  if (!AGENT.open) return;
  const s = agentScope();
  const log = S.agent.slice(-30);
  el.innerHTML = `<div class="agent-head">${icon('agent')}<h2>Ask agent</h2>${log.length ? `<button class="btn ghost sm" data-act="agent-clear">Clear</button>` : ''}<button class="btn ghost icon" data-act="agent-close" aria-label="Close Ask agent">${icon('x')}</button></div>
    <div class="agent-scope"><span class="muted small">Asking about</span><span class="chip">${esc(scopeLabel(s))}${s.kind !== 'all' ? `<button data-act="agent-unscope" aria-label="Ask about everything instead">${icon('x')}</button>` : ''}</span></div>
    <div class="agent-log" id="agent-log" data-scroll="agentlog">${log.length ? log.map(m => m.role === 'user' ? `<div class="msg-user">${esc(m.text)}</div>` :
      `<div class="msg-agent" ${m.pending ? 'aria-busy="true"' : ''}><div class="who">${icon('agent')}Hermes agent</div>${m.html}${m.acts && m.acts.length ? `<div class="acts">${m.acts.map((a, k) => `<button class="btn sm" data-act="agent-do" data-do="${a.do}" data-arg="${attr(a.arg || '')}">${esc(a.label)}</button>`).join('')}</div>` : ''}</div>`).join('')
      : `<p class="muted" style="margin:0">${D.agent && D.agent.ready ? `Ask your Hermes agent anything about ${esc(scopeLabel(s))}. It sees what you are looking at${S.settings.agentScopeOnly ? ' and nothing else' : ''}.` : esc((D.agent && D.agent.why) || 'Ask agent is not set up.')}</p>`}</div>
    <div class="agent-sugg">${suggestions(s).map(q => `<button data-act="agent-ask" data-q="${attr(q)}">${esc(q)}</button>`).join('')}</div>
    <form class="agent-input" data-submit="agent-send"><textarea class="input" id="agent-q" placeholder="Ask a question" aria-label="Ask a question"></textarea><button class="btn primary icon" type="submit" aria-label="Send">${icon('send')}</button></form>`;
  const lg = $('#agent-log'); lg.scrollTop = lg.scrollHeight;
  $('#agent-q').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); SUB['agent-send']($('#agent .agent-input')); } });
}
ACT['agent-ask'] = el => askAgent(el.dataset.q);
SUB['agent-send'] = f => { const t = $('#agent-q').value.trim(); if (t) askAgent(t); };
function askAgent(q) {
  const s = agentScope();
  if (!(D.agent && D.agent.ready)) { toast((D.agent && D.agent.why) || 'Ask agent is not set up.', null); return; }
  const scopeKey = s.kind + ':' + (s.id || (s.ids || []).join(','));
  S.agent.push({role: 'user', text: q, scopeKey});
  const pending = {role: 'agent', html: `<p class="muted">Thinking${ELL}</p>`, acts: [], scopeKey, pending: true};
  S.agent.push(pending); renderAgent();
  api('POST', '/api/agent', {question: q, scope: scopeLabel(s), context: agentContext(s)}).then(res => {
    pending.html = res.html; pending.acts = agentActs(s); delete pending.pending;
  }).catch(e => {
    pending.html = `<p class="st-bad">${esc('No answer: ' + e.message)}</p>`; delete pending.pending;
  }).then(() => { save(); renderAgent(); });
}
/* What the agent is shown: the scope's own data, nothing more unless you allow it in Settings. */
function agentContext(s) {
  const pick = r => r && {name: r.full_name, description: r.description, stars: r.stars, language: r.language,
    topics: r.topics, kind: r.classification, why: r.why, mark: markOf(r.full_name), inLibrary: !!mainSlug(r)};
  const ideaFacts = i => i && {title: i.title, direction: i.direction, pitch: i.pitch, problem: i.problem, mvp: i.mvp,
    competition: i.competition, risk: i.risk, gonogo: i.gonogo, status: ideaStatus(i), rank: ideaRank(i.id),
    steps: ideaTasks(i).map(t => ({text: t.text, done: t.done})), evidence: ideaEvidence(i).slice(0, 40).map(e => ({rel: e.rel, name: e.name, why: e.why}))};
  const base = {today: D.today};
  if (s.kind === 'repo') return Object.assign(base, {repo: pick(repo(s.id) || {full_name: s.id})});
  if (s.kind === 'repos') return Object.assign(base, {repos: s.ids.map(x => pick(repo(x) || {full_name: x}))});
  if (s.kind === 'idea') return Object.assign(base, {idea: ideaFacts(idea(s.id))});
  if (s.kind === 'collection') { const c = collection(s.id); return Object.assign(base, {collection: c && {name: c.name, items: c.items.map(it => it.kind === 'repo' ? pick(repo(it.id) || {full_name: it.id}) : {idea: (idea(it.id) || {}).title})}}); }
  const finds = (D.finds[D.today] || []);
  const wide = {finds: finds.map(f => ({name: f.full_name, description: f.description, mark: markOf(f.full_name)})),
    ideas: ideasOrdered().map(i => ({title: i.title, status: ideaStatus(i), checked: ideaChecked(i)})),
    interests: S.interests, score: D.score, latestCheck: D.check && {idea: D.check.idea, found: D.check.found}};
  return Object.assign(base, S.settings.agentScopeOnly ? {summary: {findsToday: finds.length, unmarked: finds.filter(f => !markOf(f.full_name)).length, ideas: allIdeas().length}} : wide);
}
/* The page's own actions for the scope: they run here, on your data, not through the agent. */
function agentActs(s) {
  if (s.kind === 'repo') return [{label: 'Mark useful', do: 'mark', arg: s.id}, {label: 'Add to an idea', do: 'idea', arg: s.id}, {label: 'Add to a collection', do: 'collect', arg: s.id}];
  if (s.kind === 'repos') return [{label: 'Open the comparison', do: 'compare', arg: s.ids.join('|')}];
  if (s.kind === 'idea') return [{label: 'Open the plan', do: 'open', arg: '#/ideas/' + s.id + '/plan'}, {label: 'Run an idea check', do: 'check', arg: s.id}, {label: 'Park this idea', do: 'park', arg: s.id}];
  if (s.kind === 'collection') return [{label: 'Open the collection', do: 'open', arg: '#/collections/' + s.id}];
  return [{label: "Review today's finds", do: 'open', arg: '#/today'}, {label: 'Open your ideas', do: 'open', arg: '#/ideas'}];
}
function ideaMatches(text) {
  const w = words(text); const out = [];
  allIdeas().forEach(i => { const iw = words([i.title, i.direction, i.pitch, i.concept].join(' ')); const both = [...w].filter(x => iw.has(x) && !['hermes', 'agent', 'agents'].includes(x)); if (both.length >= 2) out.push({i, both}); });
  return out.sort((a, b) => b.both.length - a.both.length);
}
function libraryMatches(name, text) {
  const w = words(text); const out = [];
  livePages().forEach(p => { if (repoKey(p.title) === repoKey(name)) return; const pw = words(p.title + ' ' + p.desc); const both = [...w].filter(x => pw.has(x)); if (both.length >= 3) out.push({p, both}); });
  return out.sort((a, b) => b.both.length - a.both.length).slice(0, 3);
}
function interestHits(text) { const t = ' ' + String(text).toLowerCase() + ' '; return S.interests.filter(i => new RegExp('(^|[^a-z0-9])' + i.word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '([^a-z0-9]|$)').test(t)); }
/* Why a repo was picked, in public words: the recorded reason if it is not internal, else the interest matches. */
function repoText(r) { return r.full_name + ' ' + (r.description || '') + ' ' + (r.topics || []).join(' '); }
function pickedBecause(r) {
  if (r.why) return r.why;
  const hits = interestHits(repoText(r));
  return hits.length ? `It matches ${hits.length === 1 ? 'your interest' : 'your interests'} ${hits.slice(0, 5).map(i => i.word).join(', ')}.` : 'No reason is recorded for it.';
}
ACT['agent-do'] = el => {
  const d = el.dataset.do, arg = el.dataset.arg;
  if (d === 'mark') setMark(arg, 'useful');
  if (d === 'idea') openIdeaPicker([arg]);
  if (d === 'collect') openCollectPicker([{kind: 'repo', id: arg}]);
  if (d === 'compare') openCompare(arg.split('|'));
  if (d === 'open') go(arg);
  if (d === 'check') openCheck(arg);
  if (d === 'park') setIdeaStatus(arg, 'parked');
};
