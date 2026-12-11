/* Interests, Activity and Settings. */
const INTEREST_INFO = Object.fromEntries(D.interests.map(i => [i.word, i]));
function interestFinds(word) {
  const info = INTEREST_INFO[word]; if (info) return info.finds;
  const re = new RegExp('(^|[^a-z0-9])' + word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '([^a-z0-9]|$)');
  return D.finds[D.today].filter(f => re.test((f.full_name + ' ' + f.description + ' ' + f.topics.join(' ')).toLowerCase())).map(f => f.full_name);
}
VIEWS.interests = {
  crumbs(r) { return r.parts[0] ? [{label: r.parts[0], href: location.hash}] : []; },
  render(r) {
    const sel = r.parts[0] || (S.interests[0] || {}).word;
    const group = lvl => S.interests.filter(i => i.level === lvl);
    const row = i => `<div class="row dense" role="option" aria-selected="${i.word === sel}" data-href="#/interests/${encodeURIComponent(i.word)}"><div class="main"><div class="t" style="font-size:13px">${esc(i.word)}</div></div><span class="meta">${interestFinds(i.word).length} of ${D.finds[D.today].length} finds</span></div>`;
    return `<div class="split"><div class="list-col"><div class="list-head"><h1 style="margin-bottom:6px">Interests</h1>
        <p class="help-line">The topics GitRadar looks for each morning. A repo scores ${D.interests.find(i => i.level === 'strong').weight} points for each strong topic it mentions and ${D.interests.find(i => i.level === 'light').weight} for each light one, and the highest scores become today's finds.</p>
        <form class="actions" data-submit="int-add"><input class="input" id="int-new" placeholder="Add a topic, e.g. wayland" aria-label="New topic" style="flex:1"><select class="input" id="int-lvl" aria-label="How much it counts"><option value="strong">Strong</option><option value="light">Light</option></select><button class="btn" type="submit">${icon('plus')}Add topic</button></form></div>
      <div class="list-body" data-scroll="intlist" role="listbox" aria-label="Topics">
        <h3 style="padding:8px 10px 4px">${labelCount('Strong interest', group('strong').length)}</h3>${group('strong').map(row).join('')}
        <h3 style="padding:14px 10px 4px">${labelCount('Light interest', group('light').length)}</h3>${group('light').map(row).join('')}
      </div></div>
      <div class="pane" data-scroll="intpane">${interestPane(sel)}</div></div>`;
  },
};
function interestPane(word) {
  const it = S.interests.find(i => i.word === word);
  if (!it) return `<p class="muted">${word ? `"${esc(word)}" is not one of your interests any more.` : 'Pick a topic on the left.'}</p>`;
  const info = INTEREST_INFO[word]; const finds = interestFinds(word);
  return `<div style="max-width:780px"><div class="page-head" style="margin-bottom:12px"><div class="titles"><h1>${esc(word)}</h1>
      <p class="sub">${info ? `Mentioned by ${n(info.todayListed)} of the ${n(D.todayListed)} repos listed this morning, and by ${finds.length} of your ${D.finds[D.today].length} finds.` : `Added by you. It is counted from the next run; ${finds.length} of today's ${D.finds[D.today].length} finds already mention it.`}</p></div>
      <button class="btn danger" data-act="int-del" data-w="${attr(word)}">${icon('trash')}Remove topic</button></div>
    <div class="actions" style="margin-bottom:20px"><span>How much it counts</span><div class="seg" role="radiogroup" aria-label="How much ${attr(word)} counts">${[['strong', 'Strong'], ['light', 'Light']].map(([l, lab]) => `<button role="radio" aria-checked="${it.level === l}" aria-pressed="${it.level === l}" data-act="int-lvl" data-w="${attr(word)}" data-l="${l}">${lab}</button>`).join('')}</div></div>
    <section class="section"><h2 style="margin-bottom:6px">What it brought in today</h2>
      ${finds.length ? `<div class="rows">${finds.map(nm => findRow(repo(nm))).join('')}</div>` : `<p class="muted">${EMPTY} Today's finds do not mention "${esc(word)}".</p>`}</section></div>`;
}
/* Interests are GitRadar's own settings: each change is written (with a backup) before the page shows it. */
function interestChanges(list) {
  return [{key: 'scoring.relevance_words.high', value: list.filter(i => i.level === 'strong').map(i => i.word)},
    {key: 'scoring.relevance_words.generic', value: list.filter(i => i.level === 'light').map(i => i.word)}];
}
function changeInterests(next, label, after) {
  if (!D.editable.radar) { toast("The daily radar's settings file is not named, so interests can't be changed from here.", null); return; }
  const before = S.interests.map(i => ({...i}));
  putSettings(interestChanges(next), () => {
    S.interests = next;
    UNDO.push({label, revert: () => putSettings(interestChanges(before), () => { S.interests = before; toast('Undone: ' + label.toLowerCase(), null); })});
    toast(label + '. It counts from the next morning run.', () => undoLast());
    if (after) after();
  });
}
SUB['int-add'] = () => {
  const w = $('#int-new').value.trim().toLowerCase(); const lvl = $('#int-lvl').value; if (!w) return;
  if (S.interests.some(i => i.word === w)) { toast(`"${w}" is already an interest`, null); return; }
  changeInterests(S.interests.concat([{word: w, level: lvl}]), `Added interest "${w}"`, () => go('#/interests/' + encodeURIComponent(w)));
};
ACT['int-lvl'] = el => {
  const w = el.dataset.w, l = el.dataset.l; const it = S.interests.find(i => i.word === w); if (!it || it.level === l) return;
  changeInterests(S.interests.map(i => i.word === w ? {word: w, level: l} : i), `"${w}" now counts as ${l}`);
};
ACT['int-del'] = el => { const w = el.dataset.w; changeInterests(S.interests.filter(i => i.word !== w), `Removed interest "${w}"`, () => go('#/interests')); };

/* ---------------- Activity ---------------- */
const ACT_TABS = [{id: 'runs', label: 'Daily runs'}, {id: 'library', label: 'Library refreshes'}, {id: 'scores', label: 'Weekly scores'}, {id: 'marks', label: 'Your marks'}];
function barChart(points, {h = 180, label, unit}) {
  const W = 900, H = h, L = 48, B = 26, T = 10; const max = Math.max(...points.map(p => p.v || 0), 1);
  const step = Math.pow(10, Math.floor(Math.log10(max))); const top = Math.ceil(max / step) * step; const ticks = [0, top / 2, top];
  const bw = (W - L - 10) / points.length;
  return `<svg class="bars chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${attr(label)}">
    ${ticks.map(t => { const y = T + (H - T - B) * (1 - t / top); return `<line class="grid" x1="${L}" x2="${W - 4}" y1="${y}" y2="${y}"/><text x="${L - 6}" y="${y + 4}" text-anchor="end">${n(t)}</text>`; }).join('')}
    ${points.map((p, k) => { const x = L + k * bw + 2; const hh = p.v == null ? 10 : Math.max(1, (H - T - B) * p.v / top); return `<rect class="bar ${p.v == null ? 'miss' : p.dim ? 'dim' : ''}" x="${x.toFixed(1)}" y="${(H - B - hh).toFixed(1)}" width="${Math.max(2, bw - 4).toFixed(1)}" height="${hh.toFixed(1)}"><title>${esc(p.t)}: ${p.v == null ? 'no data' : n(p.v) + ' ' + unit}</title></rect>${k % 5 === 0 || k === points.length - 1 ? `<text x="${(x + bw / 2 - 2).toFixed(1)}" y="${H - 8}" text-anchor="middle">${esc(p.l)}</text>` : ''}`; }).join('')}
    <line class="axis" x1="${L}" x2="${W - 4}" y1="${H - B}" y2="${H - B}"/></svg>`;
}
VIEWS.activity = {
  crumbs() { return []; }, /* the tab row shows the tab; the breadcrumb ends at the place */
  render(r) {
    const tab = r.parts[0] || 'runs';
    return `<div class="page"><div class="page-head"><div class="titles"><h1>Activity</h1><p class="sub">How GitRadar is doing: did this morning's run work, what reached your library, how well the idea check searches, and how close you are to 100 marks.</p></div></div>
      <nav class="tabs" role="tablist" aria-label="Activity">${ACT_TABS.map(t => `<a role="tab" href="#/activity/${t.id}" aria-selected="${t.id === tab}">${t.label}</a>`).join('')}</nav>
      ${({runs: actRuns, library: actLibrary, scores: actScores, marks: actMarks}[tab] || actRuns)()}</div>`;
  },
};
function runResult(x) { return x.state === 'ok' ? `<span class="status-word st-ok">${icon('ok')}${x.status === 'complete' ? 'Complete' : 'Listed'}</span>` : x.state === 'no-list' ? `<span class="status-word st-bad">${icon('bad')}No repo list produced</span>` : x.state === 'partial' ? `<span class="status-word st-warn">${icon('warn')}Partial</span>` : `<span class="status-word muted">${icon('off')}No run recorded</span>`; }
function actRuns() {
  const runs = D.runs; const ok = runs.filter(x => x.state === 'ok');
  return `<p class="ink2" style="margin-top:0">${ok.length} of ${runs.length} mornings since ${fdate(runs[0].date)} produced a repo list.</p>
    <h2 style="margin-bottom:4px">Repos listed each morning</h2>${barChart(runs.map(x => ({v: x.state === 'ok' ? x.listed : null, l: fday(x.date), t: fdate(x.date)})), {label: 'Repos listed each morning', unit: 'repos'})}
    <p class="muted small" style="margin:0 0 16px">${(() => { const miss = runs.filter(x => x.state !== 'ok'); return miss.length ? `A short red bar marks a morning with no repo list (${miss.slice(-4).map(x => fdate(x.date)).join(', ')}).` : 'Every morning in this period produced a repo list.'; })()}</p>
    <table class="table"><thead><tr><th>Date</th><th>Started</th><th>Finished</th><th class="num">Repos listed</th><th class="num">GitHub search results</th><th class="num">From trending</th><th class="num">Searches used</th><th>Result</th></tr></thead><tbody>
    ${runs.slice().reverse().map(x => `<tr><td>${weekday(x.date).slice(0, 3)} ${fdate(x.date)}</td><td class="num">${esc(x.started || 'unknown')}</td><td class="num">${esc(x.finished || x.time || 'unknown')}</td><td class="num">${x.listed != null ? n(x.listed) : 'none'}</td><td class="num">${x.newApi != null ? n(x.newApi) : 'unknown'}</td><td class="num">${x.trending != null ? n(x.trending) : 'unknown'}</td><td class="num">${x.searchUsed != null ? `${x.searchUsed} of ${x.searchCap}` : 'not recorded'}</td><td>${runResult(x)}</td></tr>`).join('')}</tbody></table>`;
}
function actLibrary() {
  const rs = D.refreshes;
  return `<p class="ink2" style="margin-top:0">After each run, new repos that pass the library's rules are added to your library. ${rs.filter(x => x.state === 'ok').reduce((a, x) => a + x.added, 0)} repos were added in ${rs.length} refreshes since ${fdate(rs[0].date)}. Your library now holds ${n(libraryTotal())} repos.</p>
    <h2 style="margin-bottom:4px">Repos added per refresh</h2>${barChart(rs.map(x => ({v: x.state === 'ok' ? x.added : null, l: fday(x.date), t: fdate(x.date)})), {label: 'Repos added per refresh', unit: 'repos', h: 160})}
    <table class="table" style="margin-top:12px"><thead><tr><th>Date</th><th class="num">Repos added</th><th>Notes</th><th>Result</th></tr></thead><tbody>
    ${rs.slice().reverse().map(x => `<tr><td>${fdate(x.date)}</td><td class="num">${x.state === 'ok' ? x.added : 'none'}</td><td class="ink2 small">${esc(x.note || (x.stamp ? 'Index stamped ' + x.stamp : x.title))}</td><td>${x.state === 'ok' ? `<span class="status-word st-ok">${icon('ok')}Done</span>` : `<span class="status-word st-bad">${icon('bad')}Skipped</span>`}</td></tr>`).join('')}</tbody></table>`;
}
function actScores() {
  const s = D.score;
  if (s.latest == null) return `<div style="max-width:760px"><div class="section-head"><h2>Weekly score</h2>${tip('weekly score')}</div><div class="state-box"><p>${EMPTY} No weekly score yet. ${esc(s.source)}</p></div></div>`;
  const hist = (s.history || []).slice(-12);
  return `<div style="max-width:760px"><div class="section-head"><h2>Latest weekly score</h2>${tip('weekly score')}</div><div class="scorebig" style="margin-top:4px">${s.latest} of ${s.outOf}</div>
    <div class="meter" role="img" aria-label="${s.latest} of ${s.outOf}, pass mark ${s.pass_}"><i style="width:${(s.latest / s.outOf * 100).toFixed(1)}%"></i><b style="left:${(s.pass_ / s.outOf * 100).toFixed(1)}%"></b></div>
    <p class="prose" style="margin:8px 0 4px">In a test of ${s.outOf} ideas, the search found a known answer for ${s.latest}; the target is ${s.pass_}.</p>
    <p class="ink2" style="margin:0 0 16px">The marker on the bar is the pass mark ${tip('pass mark')}. ${s.latest >= s.pass_ ? 'GitRadar meets it.' : `GitRadar needs ${s.pass_} of ${s.outOf} and is ${s.pass_ - s.latest} short.`}</p>
    <section class="section"><h2 style="margin-bottom:6px">What it measures</h2><p class="ink2" style="margin:0">Once a week GitRadar runs its idea check ${tip('idea check')} on ${s.outOf} ideas whose answer is already known: a repo that is known to do each idea. A point is scored when the search finds that repo. A low score means an idea check on your own ideas can miss repos that already do them.</p></section>
    <section class="section"><h2 style="margin-bottom:6px">Earlier weeks</h2>${hist.length > 1 ? barChart(hist.map(h => ({v: h.found, l: fdate(h.date), t: `${fdate(h.date)}: ${h.found} of ${h.out_of}`})), {label: 'Weekly scores', unit: 'ideas', h: 150}) : `<p class="ink2" style="margin:0">${hist.length ? 'Only one week is recorded so far.' : 'No earlier weeks are recorded yet.'}</p>`}</section>
    <p class="muted small">Source: ${esc(s.source)}.</p></div>`;
}
function actMarks() {
  const list = Object.values(S.marks).sort((a, b) => b.at.localeCompare(a.at)); const c = list.length;
  const by = Object.fromEntries(MARKS.map(m => [m.id, list.filter(x => x.m === m.id).length]));
  const t = marksTotal();
  return `<div style="max-width:820px"><div class="section-head"><h2>Marks towards learning</h2>${tip('marks')}</div><div class="scorebig" style="margin-top:4px">${t || 0} of ${D.settings.learning.min_marks || 100}</div>
    ${marksMeter()}
    <p class="ink2">After ${D.settings.learning.min_marks || 100} marks GitRadar starts putting first the kind of finds you marked useful. Learning is ${D.settings.learning.enabled ? 'on' : 'off until then'}. Marks are kept in GitRadar's own marks file, so marks made anywhere count here.</p>
    <table class="table" style="max-width:420px"><tbody>${MARKS.map(m => `<tr><td>${icon(m.icon)} ${m.label}</td><td class="num">${by[m.id]}</td></tr>`).join('')}</tbody></table>
    <section class="section" style="margin-top:16px"><h2 style="margin-bottom:6px">${labelCount('Your marks, newest first', c)}</h2>${list.length ? list.slice(0, 30).map(x => `<div class="row dense" data-href="${repoHref(x.name)}"><div class="main"><div class="t" style="font-size:13px">${esc(x.name)}</div></div><span class="mark-word">${MARK[x.m].label}</span><span class="meta">${new Date(x.at).toTimeString().slice(0, 5)}</span><button class="btn ghost sm" data-act="mark-clear" data-name="${attr(x.name)}">Clear</button></div>`).join('') : `<p class="muted">${EMPTY} Open <a href="#/today">Today's finds</a> and press 1 to 4 on each find.</p>`}</section></div>`;
}
ACT['mark-clear'] = el => { const k = repoKey(el.dataset.name); const prev = S.marks[k]; doAction('Mark cleared', () => { delete S.marks[k]; }, () => { S.marks[k] = prev; }); };

/* ---------------- Settings ---------------- */
const SET_TABS = [{id: 'sources', label: 'Sources'}, {id: 'judge', label: 'Models'}, {id: 'schedule', label: 'Schedule'}, {id: 'privacy', label: 'Privacy'}, {id: 'appearance', label: 'Appearance'}];
VIEWS.settings = {
  crumbs() { return []; },
  render(r) {
    const tab = r.parts[0] || 'sources';
    return `<div class="page"><div class="page-head"><div class="titles"><h1>Settings</h1><p class="sub">Where GitRadar looks, which models it uses, when it runs, and what it keeps. Switches change GitRadar's own settings files, with a backup each time.</p></div></div>
      <div class="settings"><nav class="subnav" aria-label="Settings sections">${SET_TABS.map(t => `<a href="#/settings/${t.id}" ${t.id === tab ? 'aria-current="page"' : ''}>${t.label}</a>`).join('')}</nav>
      <div>${({sources: setSources, judge: setJudge, schedule: setSchedule, privacy: setPrivacy, appearance: setAppearance}[tab] || setSources)()}</div></div></div>`;
  },
};
const tog = (on, act, key, label, off) => `<button class="toggle" role="switch" aria-checked="${!!on}" aria-label="${attr(label)}" data-act="${act}" data-k="${attr(key)}" ${off ? 'disabled' : ''}></button>`;
const SOURCE_KEY = {catalogue: 'lanes.catalogue.enabled', match: 'lanes.match.enabled', small_new: 'lanes.small_new.enabled'};
function setSources() {
  const radarNote = D.editable.radar ? '' : `<p class="muted small">The daily radar's settings file is not named here, so these show its state but can't be switched.</p>`;
  return `<h2>Where the daily radar looks</h2><div style="margin-top:8px">${D.settings.sources.map(s => `<div class="set-row"><div class="main"><strong>${esc(s.name)}</strong><span class="muted">${esc(s.detail)}</span></div>${SOURCE_KEY[s.id] ? tog(S.settings.sources[s.id], 'set-src', s.id, s.name, !D.editable.radar) : '<span class="ink2">Always on</span>'}</div>`).join('')}</div>${radarNote}
    <h2 style="margin-top:24px">Where the idea check looks for people asking</h2><div style="margin-top:8px">${D.settings.demandSources.map(s => `<div class="set-row"><div class="main"><strong>${esc(s.name)}</strong><span class="muted">Searched for posts from the last ${D.settings.demandWindow} days</span></div>${tog(S.settings.demand[s.id], 'set-dem', s.id, s.name, !D.editable.own)}</div>`).join('')}
      <div class="set-row"><div class="main"><strong>Web search</strong><span class="muted">${D.web.enabled ? 'On: the idea check also searches the web through the local search service.' : 'Off: products that are not on GitHub are not looked for. It needs a local search service, set in the settings file.'}</span></div><span class="ink2">${D.web.enabled ? 'On' : 'Off'}</span></div></div>`;
}
ACT['set-src'] = el => {
  const k = el.dataset.k; const prev = !!S.settings.sources[k]; const name = D.settings.sources.find(s => s.id === k).name;
  putSettings([{key: SOURCE_KEY[k], value: !prev}], () => {
    S.settings.sources[k] = !prev;
    UNDO.push({label: `${name} ${prev ? 'off' : 'on'}`, revert: () => putSettings([{key: SOURCE_KEY[k], value: prev}], () => { S.settings.sources[k] = prev; })});
    toast(`${name} ${prev ? 'off' : 'on'} from the next morning run`, () => undoLast());
  });
};
ACT['set-dem'] = el => {
  const k = el.dataset.k; const prev = !!S.settings.demand[k]; const name = D.settings.demandSources.find(s => s.id === k).name; const key = 'demand.sources.' + k;
  putSettings([{key, value: !prev}], () => {
    S.settings.demand[k] = !prev;
    UNDO.push({label: `${name} ${prev ? 'off' : 'on'}`, revert: () => putSettings([{key, value: prev}], () => { S.settings.demand[k] = prev; })});
    toast(`${name} ${prev ? 'off' : 'on'} for the next idea check`, () => undoLast());
  });
};
function laneState(lane) {
  const l = D.check && D.check.lanes.find(x => x.lane === lane);
  if (!l) return `<span class="ink2">Not used yet</span>`;
  return l.state === 'ok' ? `<span class="status-word st-ok">${icon('ok')}Worked at the last check</span>` : l.state === 'off' ? `<span class="status-word muted">${icon('off')}Off</span>` : `<span class="status-word st-warn">${icon('warn')}Did not answer at the last check</span>`;
}
function setJudge() {
  const j = D.settings.judge;
  return `<h2>Notes on finds</h2><p class="ink2">Scores come from your interest words (${esc(j.engine || 'keyword scoring')}). ${j.model ? `A model also writes the "why it matters" line for the top finds, for ${esc(j.audience || 'you')}.` : 'No model writes notes on the finds.'}</p>
    <div class="set-row"><div class="main"><strong>Model for notes</strong><span class="muted">${j.model ? esc(j.model) : 'None set'}. Set in the radar's settings file, with its key.</span></div><span class="ink2">${j.model ? 'On' : 'Off'}</span></div>
    <h2 style="margin-top:24px">Models used by the idea check</h2>
    <div class="set-row"><div class="main"><strong>Search by meaning</strong><span class="muted">${esc(D.settings.meaningModel || 'not set')}, on this machine</span></div>${laneState('meaning')}</div>
    <div class="set-row"><div class="main"><strong>Phrase search</strong><span class="muted">Local model${D.settings.phraseModel && D.settings.phraseModel !== 'auto' ? ': ' + esc(D.settings.phraseModel) : ', chosen automatically'}</span></div>${laneState('phrases')}</div>
    <div class="set-row"><div class="main"><strong>Ask agent</strong><span class="muted">${D.agent.ready ? 'Your Hermes agent on this machine.' : esc(D.agent.why)}</span></div><span class="ink2">${D.agent.ready ? 'Ready' : 'Not set up'}</span></div>`;
}
function setSchedule() {
  const started = D.runs.filter(r => r.started); const last = started[started.length - 1];
  return `<h2>Schedule</h2><p class="ink2">These run on their own; their times are set in Hermes's scheduler, not here.</p>
    <div class="set-row"><div class="main"><strong>Daily run</strong><span class="muted">${last ? `The last ${started.length} runs started at about ${esc(last.started)}.` : 'No run has been recorded yet.'}</span></div><span class="ink2">${last ? esc(last.started) : 'unknown'}</span></div>
    <div class="set-row"><div class="main"><strong>Library refresh</strong><span class="muted">The librarian adds each morning's finds to your library after the run.</span></div><span class="ink2">After each run</span></div>
    <div class="set-row"><div class="main"><strong>Weekly self-test</strong><span class="muted">Runs the idea check on a test of ideas with known answers; the result is the weekly score in Activity.</span></div><span class="ink2">Weekly</span></div>
    <div class="set-row"><div class="main"><strong>Idea check budget</strong><span class="muted">Up to ${D.settings.perCheck} requests per check and ${D.settings.perDay} a day for "people asking".</span></div><span class="ink2">${D.settings.perDay} a day</span></div>`;
}
function setPrivacy() {
  const need = D.settings.learning.min_marks || 100;
  return `<h2>Privacy</h2>
    <div class="set-row"><div class="main"><strong>Remember what idea checks showed</strong><span class="muted">Keeps a private record of what each idea check showed, so learning can tell "not marked" from "not seen".</span></div>${tog(S.settings.impressions, 'set-imp', 'imp', 'Remember what idea checks showed', !D.editable.own)}</div>
    <div class="set-row"><div class="main"><strong>Learn from my marks</strong><span class="muted">Starts after ${need} marks. You have ${marksTotal() || 0}.</span></div><span class="ink2">${D.settings.learning.enabled ? 'On' : `Off until ${need}`}</span></div>
    <div class="set-row"><div class="main"><strong>Ask agent sees only what is in scope</strong><span class="muted">The agent gets the repo, idea or collection named at the top of its panel, not your whole list of finds and ideas.</span></div>${tog(S.settings.agentScopeOnly, 'set-scope', 'scope', 'Ask agent sees only what is in scope')}</div>
    <div class="set-row"><div class="main"><strong>Posts kept for "people asking"</strong><span class="muted">Older posts are ignored by the idea check.</span></div><span class="ink2">${D.settings.demandWindow} days</span></div>
    <p class="muted small" style="margin-top:12px">Everything GitRadar keeps stays on this machine. GitHub sees only the searches; a notes model, if set, sees the find summaries sent to it.</p>`;
}
ACT['set-imp'] = () => {
  const p = !!S.settings.impressions; const label = p ? 'Stopped remembering what idea checks showed' : 'Remembering what idea checks showed';
  putSettings([{key: 'learning.record_impressions', value: !p}], () => {
    S.settings.impressions = !p;
    UNDO.push({label, revert: () => putSettings([{key: 'learning.record_impressions', value: p}], () => { S.settings.impressions = p; })});
    toast(label, () => undoLast());
  });
};
ACT['set-scope'] = () => { const p = S.settings.agentScopeOnly; doAction(p ? 'Ask agent may see your finds and ideas' : 'Ask agent sees only what is in scope', () => { S.settings.agentScopeOnly = !p; }, () => { S.settings.agentScopeOnly = p; }); };
function setAppearance() {
  return `<h2>Appearance</h2><div class="set-row"><div class="main"><strong>Theme</strong><span class="muted">Dark matches Hermes Desktop.</span></div>
    <div class="seg" role="radiogroup" aria-label="Theme">${[['dark', 'Dark'], ['light', 'Light'], ['system', 'Match system']].map(([v, l]) => `<button role="radio" aria-checked="${S.settings.theme === v}" aria-pressed="${S.settings.theme === v}" data-act="set-theme" data-v="${v}">${l}</button>`).join('')}</div></div>
    <div class="set-row"><div class="main"><strong>Welcome tour</strong><span class="muted">The short tour of the page you saw first.</span></div><button class="btn" data-act="tour">${icon('info')}Show it again</button></div>
    <div class="set-row"><div class="main"><strong>Reset the page's arrangement</strong><span class="muted">Ranking, statuses, steps, notes, collections and saved searches. Marks, interests and settings stay.</span></div><button class="btn danger" data-act="reset-all">${icon('refresh')}Reset</button></div>`;
}
ACT['set-theme'] = el => setTheme(el.dataset.v);
ACT['reset-all'] = () => confirmDialog({title: "Reset the page's arrangement?", danger: true, ok: 'Reset', body: '<p class="ink2" style="margin-top:0">Your idea ranking, statuses, steps, notes, collections, saved searches and read notifications go back to the start. Your marks, interests, settings, idea briefs and library are GitRadar\'s own and do not change.</p>', onOk: () => { resetAll(); render(); toast('The arrangement is reset', null); }});

