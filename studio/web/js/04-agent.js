/* Ask agent: a right-hand panel that pushes the page. It knows what you are looking at (the scope) and its
   answers carry action buttons. In this preview every answer is prepared from the real data and labelled
   "Sample reply"; nothing is sent anywhere. */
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
      `<div class="msg-agent"><div class="who">${icon('agent')}Hermes agent <span class="sample-tag">Sample reply</span></div>${m.html}${m.acts && m.acts.length ? `<div class="acts">${m.acts.map((a, k) => `<button class="btn sm" data-act="agent-do" data-do="${a.do}" data-arg="${attr(a.arg || '')}">${esc(a.label)}</button>`).join('')}</div>` : ''}</div>`).join('')
      : `<p class="muted" style="margin:0">Ask your Hermes agent anything about ${esc(scopeLabel(s))}. It sees what you are looking at. Answers here are prepared samples; in the plugin they come from your agent.</p>`}</div>
    <div class="agent-sugg">${suggestions(s).map(q => `<button data-act="agent-ask" data-q="${attr(q)}">${esc(q)}</button>`).join('')}</div>
    <form class="agent-input" data-submit="agent-send"><textarea class="input" id="agent-q" placeholder="Ask a question" aria-label="Ask a question"></textarea><button class="btn primary icon" type="submit" aria-label="Send">${icon('send')}</button></form>`;
  const lg = $('#agent-log'); lg.scrollTop = lg.scrollHeight;
  $('#agent-q').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); SUB['agent-send']($('#agent .agent-input')); } });
}
ACT['agent-ask'] = el => askAgent(el.dataset.q);
SUB['agent-send'] = f => { const t = $('#agent-q').value.trim(); if (t) askAgent(t); };
function askAgent(q) {
  const s = agentScope();
  const scopeKey = s.kind + ':' + (s.id || (s.ids || []).join(','));
  S.agent.push({role: 'user', text: q, scopeKey});
  const r = agentReply(q, s);
  S.agent.push({role: 'agent', html: r.html, acts: r.acts, scopeKey}); save(); renderAgent();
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
function agentReply(q, s) {
  const ql = q.toLowerCase();
  if (s.kind === 'repo') {
    const r = repo(s.id) || {full_name: s.id};
    const text = r.full_name + ' ' + (r.description || '') + ' ' + (r.topics || []).join(' ');
    if (ql.includes('library') || ql.includes('like it')) {
      const m = libraryMatches(r.full_name, text);
      return {html: m.length ? `<p>These library pages share the most words with ${esc(r.full_name)}:</p><ul>${m.map(x => `<li><a href="#/library/page/${encodeURIComponent(x.p.slug)}">${esc(x.p.title)}</a>: shares "${esc(x.both.slice(0, 4).join('", "'))}"</li>`).join('')}</ul><p class="muted small">Matched on shared words in this preview's ${n(livePages().length)} loaded pages, not all ${n(libraryTotal())}.</p>`
        : `<p>I found nothing in the ${n(livePages().length)} loaded library pages that shares three or more words with ${esc(r.full_name)}.</p>`,
      acts: m.length ? [{label: 'Compare with ' + m[0].p.title, do: 'compare', arg: r.full_name + '|' + m[0].p.title}] : [{label: 'Add to library collection', do: 'collect', arg: r.full_name}]};
    }
    if (ql.includes('idea')) {
      const m = ideaMatches(text);
      return {html: m.length ? `<p>${esc(r.full_name)} shares words with ${m.length === 1 ? 'one of your ideas' : m.length + ' of your ideas'}:</p><ul>${m.slice(0, 3).map(x => `<li><a href="#/ideas/${x.i.id}">${esc(x.i.title)}</a>: "${esc(x.both.slice(0, 4).join('", "'))}"</li>`).join('')}</ul>`
        : `<p>None of your ${allIdeas().length} ideas shares two or more words with ${esc(r.full_name)}. You can still add it to one by hand.</p>`,
      acts: [{label: 'Add to an idea', do: 'idea', arg: r.full_name}]};
    }
    const hits = interestHits(text); const m = markOf(r.full_name); const ideas = ideaMatches(text);
    return {html: `<p><strong>${esc(r.full_name)}</strong>: ${esc(r.description || 'no description on file')}.</p>
      <p>GitRadar picked it because ${r.why ? `of this reason: "${esc(r.why)}"` : hits.length ? `it matches ${hits.length === 1 ? 'your interest' : 'your interests'} ${hits.slice(0, 5).map(i => '"' + esc(i.word) + '"').join(', ')}.` : 'it scored high on your interest words.'}${r.why && hits.length ? ` It matches ${hits.length === 1 ? 'your interest' : 'your interests'} ${hits.slice(0, 5).map(i => '"' + esc(i.word) + '"').join(', ')}.` : ''}</p>
      <p>${r.stars != null ? `${n(r.stars)} stars` : 'Stars unknown'}${r.pushed ? `, last pushed ${fdate(r.pushed)}` : ''}${r.created ? `, created ${fdate(r.created)}` : ''}.${ideas.length ? ` It shares words with your idea ${esc(ideas[0].i.title)}.` : ''}${m ? ` You marked it ${MARK[m].label.toLowerCase()}.` : ''}</p>`,
    acts: [{label: 'Mark useful', do: 'mark', arg: r.full_name}, {label: 'Add to an idea', do: 'idea', arg: r.full_name}, {label: 'Add to a collection', do: 'collect', arg: r.full_name}]};
  }
  if (s.kind === 'repos') {
    const rs = s.ids.map(repo).filter(Boolean);
    const known = rs.filter(r => r.stars != null).sort((a, b) => b.stars - a.stars);
    return {html: `<p>${rs.map(r => `<strong>${esc(r.full_name)}</strong> (${r.stars != null ? n(r.stars) + ' stars' : 'stars unknown'}, ${esc(classWord(r.classification).toLowerCase())})`).join('; ')}.</p>
      <p>${known.length ? `If you want the most proven one first, try ${esc(known[0].full_name)}.` : ''} The side-by-side view shows every difference.</p>`,
    acts: [{label: 'Open the comparison', do: 'compare', arg: s.ids.join('|')}]};
  }
  if (s.kind === 'idea') {
    const i = idea(s.id); const ev = ideaEvidence(i);
    if (ql.includes('next')) {
      const t = ideaTasks(i).find(x => !x.done);
      return {html: `<p>${t ? `Your next open step for ${esc(i.title)} is: "${esc(t.text)}"${t.when ? ` (${esc(t.when)} in the brief)` : ''}.` : `There are no open steps in the plan for ${esc(i.title)}.`}</p>${i.gonogo ? `<p>The brief's go or no-go test is: ${inlineMd(i.gonogo)}</p>` : ''}${!ideaChecked(i) ? '<p>No idea check has been run on it yet.</p>' : ''}`,
        acts: [{label: 'Open the plan', do: 'open', arg: '#/ideas/' + i.id + '/plan'}].concat(!ideaChecked(i) ? [{label: 'Run an idea check', do: 'check', arg: i.id}] : [])};
    }
    if (ql.includes('exist')) {
      const ex = ev.filter(e => e.rel === 'exists');
      return {html: ex.length ? `<p>${ex.length} ${ex.length === 1 ? 'thing already does' : 'things already do'} something close to ${esc(i.title)}:</p><ul>${ex.slice(0, 6).map(e => `<li><strong>${esc(e.name)}</strong>: ${esc((e.why || '').slice(0, 140))}</li>`).join('')}</ul>` : `<p>Nothing is recorded as already existing for ${esc(i.title)}.</p>`,
        acts: [{label: 'Open the evidence', do: 'open', arg: '#/ideas/' + i.id + '/evidence'}]};
    }
    return {html: `<p>From the brief for ${esc(i.title)}: ${inlineMd(i.competition || i.risk || 'the brief does not name a competitor.')}</p>${i.gonogo ? `<p>It should only go ahead if it can ${inlineMd(i.gonogo.replace(/^[A-Z]/, c => c.toLowerCase()))}</p>` : ''}`,
      acts: [{label: 'Park this idea', do: 'park', arg: i.id}, {label: 'Run an idea check', do: 'check', arg: i.id}]};
  }
  if (s.kind === 'collection') {
    const c = collection(s.id); const rs = c.items.filter(x => x.kind === 'repo').map(x => repo(x.id)).filter(Boolean);
    const langs = {}; rs.forEach(r => { if (r.language) langs[r.language] = (langs[r.language] || 0) + 1; });
    const top = Object.entries(langs).sort((a, b) => b[1] - a[1])[0];
    return {html: `<p>${esc(c.name)} holds ${plural(c.items.length, 'item')}.${top ? ` Most are written in ${esc(top[0])} (${top[1]} of ${rs.length}).` : ''}</p>`, acts: rs.length >= 2 ? [{label: 'Compare them', do: 'compare', arg: rs.slice(0, 4).map(r => r.full_name).join('|')}] : []};
  }
  if (ql.includes('interest')) {
    const top = D.interests.slice().sort((a, b) => b.finds.length - a.finds.length).slice(0, 4);
    return {html: `<p>Of today's ${D.finds[D.today].length} finds, these interests matched the most: ${top.map(i => `"${esc(i.word)}" \u00b7 ${i.finds.length}`).join(', ')}.</p>`, acts: [{label: 'Open Interests', do: 'open', arg: '#/interests'}]};
  }
  if (ql.includes('attention') || ql.includes('today')) {
    const unmarked = D.finds[D.today].filter(f => !markOf(f.full_name)).length;
    return {html: `<p>${unmarked} of today's ${D.finds[D.today].length} finds are not marked yet. ${allIdeas().filter(i => !ideaChecked(i)).length} ideas have never had an idea check. The weekly score is ${D.score.latest} of ${D.score.outOf}, below the pass mark of ${D.score.pass_}. ${dupPairs().length ? dupPairs().length + ' repos have two library pages each.' : ''}</p>`,
      acts: [{label: "Review today's finds", do: 'open', arg: '#/today'}, {label: 'Review duplicates', do: 'open', arg: '#/library?dups=1'}]};
  }
  return {html: `<p>In the plugin, your Hermes agent answers this using ${esc(scopeLabel(s))}. This preview only has prepared answers for the suggested questions above.</p>`, acts: []};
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
