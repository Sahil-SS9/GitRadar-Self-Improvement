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
SUB['int-add'] = () => {
  const w = $('#int-new').value.trim().toLowerCase(); const lvl = $('#int-lvl').value; if (!w) return;
  if (S.interests.some(i => i.word === w)) { toast(`"${w}" is already an interest`, null); return; }
  doAction(`Added interest "${w}"`, () => { S.interests.push({word: w, level: lvl}); }, () => { S.interests = S.interests.filter(i => i.word !== w); });
  go('#/interests/' + encodeURIComponent(w));
};
ACT['int-lvl'] = el => { const it = S.interests.find(i => i.word === el.dataset.w); const prev = it.level; if (prev === el.dataset.l) return; doAction(`"${it.word}" now counts as ${el.dataset.l}`, () => { it.level = el.dataset.l; }, () => { it.level = prev; }); };
ACT['int-del'] = el => { const before = S.interests.slice(); const w = el.dataset.w; doAction(`Removed interest "${w}"`, () => { S.interests = before.filter(i => i.word !== w); }, () => { S.interests = before; }); go('#/interests'); };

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
    <p class="muted small" style="margin:0 0 16px">A short red bar marks a morning with no repo list (30 November).</p>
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
  return `<div style="max-width:760px"><div class="section-head"><h2>Latest weekly score</h2>${tip('weekly score')}</div><div class="scorebig" style="margin-top:4px">${s.latest} of ${s.outOf}</div>
    <div class="meter" role="img" aria-label="${s.latest} of ${s.outOf}, pass mark ${s.pass_}"><i style="width:${(s.latest / s.outOf * 100).toFixed(1)}%"></i><b style="left:${(s.pass_ / s.outOf * 100).toFixed(1)}%"></b></div>
    <p class="prose" style="margin:8px 0 4px">In a test of ${s.outOf} ideas, the search found a known answer for ${s.latest}; the target is ${s.pass_}.</p>
    <p class="ink2" style="margin:0 0 16px">The marker on the bar is the pass mark ${tip('pass mark')}. GitRadar needs ${s.pass_} of ${s.outOf} and is ${s.pass_ - s.latest} short.</p>
    <section class="section"><h2 style="margin-bottom:6px">What it measures</h2><p class="ink2" style="margin:0">Once a week GitRadar runs its idea check ${tip('idea check')} on ${s.outOf} ideas whose answer is already known: a repo that is known to do each idea. A point is scored when the search finds that repo. A low score means an idea check on your own ideas can miss repos that already do them.</p></section>
    <section class="section"><h2 style="margin-bottom:6px">Earlier weeks</h2><p class="ink2" style="margin:0">Recent weeks scored 7 or 8 of ${s.outOf}. Week-by-week dates and scores are not in this preview's data, so no trend line is drawn.</p></section>
    <p class="muted small">Source: ${esc(s.source)}.</p></div>`;
}
function actMarks() {
  const list = Object.values(S.marks).sort((a, b) => b.at.localeCompare(a.at)); const c = list.length;
  const by = Object.fromEntries(MARKS.map(m => [m.id, list.filter(x => x.m === m.id).length]));
  const t = marksTotal();
  return `<div style="max-width:820px"><div class="section-head"><h2>Marks towards learning</h2>${tip('marks')}</div><div class="scorebig" style="margin-top:4px">${t != null ? `${t} of 100` : 'Not known in this preview'}</div>
    ${marksMeter()}
    <p class="ink2">After 100 marks GitRadar starts putting first the kind of finds you marked useful. Learning is ${D.settings.learning.enabled ? 'on' : 'off until then'}. ${D.realMarks && D.realMarks.note ? esc(D.realMarks.note) : ''} The table and list below count the marks made in this preview.</p>
    <table class="table" style="max-width:420px"><tbody>${MARKS.map(m => `<tr><td>${icon(m.icon)} ${m.label}</td><td class="num">${by[m.id]}</td></tr>`).join('')}</tbody></table>
    <section class="section" style="margin-top:16px"><h2 style="margin-bottom:6px">${labelCount('Marks made in this preview', c)}</h2>${list.length ? list.slice(0, 30).map(x => `<div class="row dense" data-href="${repoHref(x.name)}"><div class="main"><div class="t" style="font-size:13px">${esc(x.name)}</div></div><span class="mark-word">${MARK[x.m].label}</span><span class="meta">${new Date(x.at).toTimeString().slice(0, 5)}</span><button class="btn ghost sm" data-act="mark-clear" data-name="${attr(x.name)}">Clear</button></div>`).join('') : `<p class="muted">${EMPTY} Open <a href="#/today">Today's finds</a> and press 1 to 4 on each find.</p>`}</section></div>`;
}
ACT['mark-clear'] = el => { const k = repoKey(el.dataset.name); const prev = S.marks[k]; doAction('Mark cleared', () => { delete S.marks[k]; }, () => { S.marks[k] = prev; }); };

/* ---------------- Settings ---------------- */
const SET_TABS = [{id: 'sources', label: 'Sources'}, {id: 'judge', label: 'Judge model'}, {id: 'schedule', label: 'Schedule'}, {id: 'privacy', label: 'Privacy'}, {id: 'appearance', label: 'Appearance'}].concat(LIVE ? [] : [{id: 'prototype', label: 'Preview tools'}]);
VIEWS.settings = {
  crumbs() { return []; },
  render(r) {
    const tab = r.parts[0] || 'sources';
    return `<div class="page"><div class="page-head"><div class="titles"><h1>Settings</h1><p class="sub">Where GitRadar looks, which model writes its notes, when it runs, and what it keeps.</p></div></div>
      <div class="settings"><nav class="subnav" aria-label="Settings sections">${SET_TABS.map(t => `<a href="#/settings/${t.id}" ${t.id === tab ? 'aria-current="page"' : ''}>${t.label}</a>`).join('')}</nav>
      <div>${({sources: setSources, judge: setJudge, schedule: setSchedule, privacy: setPrivacy, appearance: setAppearance, prototype: setPrototype}[tab] || setSources)()}</div></div></div>`;
  },
};
const tog = (on, act, key, label) => `<button class="toggle" role="switch" aria-checked="${!!on}" aria-label="${attr(label)}" data-act="${act}" data-k="${attr(key)}"></button>`;
function setSources() {
  return `<h2>Where the daily radar looks</h2><div style="margin-top:8px">${D.settings.sources.map(s => `<div class="set-row"><div class="main"><strong>${esc(s.name)}</strong><span class="muted">${esc(s.detail)}</span></div>${tog(S.settings.sources[s.id], 'set-src', s.id, s.name)}</div>`).join('')}</div>
    <h2 style="margin-top:24px">Where the idea check looks for people asking</h2><div style="margin-top:8px">${D.settings.demandSources.map(s => `<div class="set-row"><div class="main"><strong>${esc(s.name)}</strong><span class="muted">Searched for posts from the last ${D.settings.demandWindow} days</span></div>${tog(S.settings.demand[s.id], 'set-dem', s.id, s.name)}</div>`).join('')}
      <div class="set-row"><div class="main"><strong>Web search</strong><span class="muted">Off. Web search needs a search provider, and this GitRadar has none set up, so products that are not on GitHub are not looked for.</span></div>${tog(false, 'set-web', 'web', 'Web search')}</div></div>`;
}
ACT['set-src'] = el => { const k = el.dataset.k; const prev = S.settings.sources[k]; doAction(`${D.settings.sources.find(s => s.id === k).name} ${prev ? 'off' : 'on'}`, () => { S.settings.sources[k] = !prev; }, () => { S.settings.sources[k] = prev; }); };
ACT['set-dem'] = el => { const k = el.dataset.k; const prev = S.settings.demand[k]; doAction(`${D.settings.demandSources.find(s => s.id === k).name} ${prev ? 'off' : 'on'}`, () => { S.settings.demand[k] = !prev; }, () => { S.settings.demand[k] = prev; }); };
ACT['set-web'] = () => toast('Web search has no provider set up in this GitRadar, so it stays off.', null);
function setJudge() {
  const j = D.settings.judge;
  return `<h2>Judge model <span class="muted" style="font-weight:400">optional</span></h2><p class="ink2">Scores come from your interest words (${esc(j.engine)}). A model can also write the "why it matters" line for the top finds, written for ${esc(j.audience)}.</p>
    <div class="set-row"><div class="main"><strong>Write notes with a model</strong><span class="muted">${esc(j.model)}, through OpenRouter</span></div>${tog(S.settings.judge, 'set-judge', 'judge', 'Write notes with a model')}</div>
    <h2 style="margin-top:24px">Models used by the idea check</h2>
    <div class="set-row"><div class="main"><strong>Search by meaning</strong><span class="muted">${esc(D.settings.meaningModel)}, on this machine</span></div><span class="status-word st-ok">${icon('ok')}Worked at the last check</span></div>
    <div class="set-row"><div class="main"><strong>Phrase search</strong><span class="muted">Local model, chosen automatically</span></div><span class="status-word st-warn">${icon('warn')}Did not answer at the last check</span></div>`;
}
ACT['set-judge'] = () => { const prev = S.settings.judge; doAction(prev ? 'Model notes off' : 'Model notes on', () => { S.settings.judge = !prev; }, () => { S.settings.judge = prev; }); };
function setSchedule() {
  return `<h2>Schedule</h2>
    <div class="set-row"><div class="main"><strong>Daily run</strong><span class="muted">The last ${D.runs.filter(r => r.started).length} runs started at ${esc(D.runs[D.runs.length - 1].started)} and took about four minutes.</span></div><input class="input" type="time" value="${attr(S.settings.runAt)}" data-change="set-time" aria-label="Daily run time"></div>
    <div class="set-row"><div class="main"><strong>Library refresh</strong><span class="muted">Runs after the daily run. The last index stamps were at 05:35.</span></div><span class="ink2">After each run</span></div>
    <div class="set-row"><div class="main"><strong>Weekly self-test</strong><span class="muted">Runs the idea check on a test of ${D.score.outOf} ideas with known answers; the result is the weekly score in Activity.</span></div><span class="ink2">Weekly</span></div>
    <div class="set-row"><div class="main"><strong>Idea check budget</strong><span class="muted">Up to ${D.settings.perCheck} requests per check and ${D.settings.perDay} a day for "people asking".</span></div><span class="ink2">${D.settings.perDay} a day</span></div>`;
}
CHG['set-time'] = el => { const prev = S.settings.runAt; const v = el.value; doAction('Daily run moved to ' + v, () => { S.settings.runAt = v; }, () => { S.settings.runAt = prev; }); };
function setPrivacy() {
  return `<h2>Privacy</h2>
    <div class="set-row"><div class="main"><strong>Remember what you were shown</strong><span class="muted">Keeps a record of which finds you saw, so learning can tell "not marked" from "not seen".</span></div>${tog(S.settings.impressions, 'set-imp', 'imp', 'Remember what you were shown')}</div>
    <div class="set-row"><div class="main"><strong>Learn from my marks</strong><span class="muted">Starts after ${D.settings.learning.min_marks} marks. ${marksTotal() != null ? `You have ${marksTotal()}.` : `Your real count is not known in this preview${marksCount() ? `; you have made ${marksCount()} here` : ''}.`}</span></div><span class="ink2">${D.settings.learning.enabled ? 'On' : 'Off until 100 marks'}</span></div>
    <div class="set-row"><div class="main"><strong>Ask agent sees only what is in scope</strong><span class="muted">The agent gets the repo, idea or selection named at the top of its panel, not your whole library.</span></div>${tog(S.settings.agentScopeOnly, 'set-scope', 'scope', 'Ask agent sees only what is in scope')}</div>
    <div class="set-row"><div class="main"><strong>Posts kept for "people asking"</strong><span class="muted">Older posts are ignored by the idea check.</span></div><span class="ink2">${D.settings.demandWindow} days</span></div>
    <p class="muted small" style="margin-top:12px">Everything GitRadar keeps stays on this machine. GitHub and OpenRouter see only the searches and the find summaries sent to them.</p>`;
}
ACT['set-imp'] = () => { const p = S.settings.impressions; doAction(p ? 'Stopped remembering what you were shown' : 'Remembering what you were shown', () => { S.settings.impressions = !p; }, () => { S.settings.impressions = p; }); };
ACT['set-scope'] = () => { const p = S.settings.agentScopeOnly; doAction(p ? 'Ask agent may see your whole library' : 'Ask agent sees only what is in scope', () => { S.settings.agentScopeOnly = !p; }, () => { S.settings.agentScopeOnly = p; }); };
function setAppearance() {
  return `<h2>Appearance</h2><div class="set-row"><div class="main"><strong>Theme</strong><span class="muted">Dark matches Hermes Desktop.</span></div>
    <div class="seg" role="radiogroup" aria-label="Theme">${[['dark', 'Dark'], ['light', 'Light'], ['system', 'Match system']].map(([v, l]) => `<button role="radio" aria-checked="${S.settings.theme === v}" aria-pressed="${S.settings.theme === v}" data-act="set-theme" data-v="${v}">${l}</button>`).join('')}</div></div>`;
}
ACT['set-theme'] = el => setTheme(el.dataset.v);
function setPrototype() {
  const states = [['loading', 'Loading'], ['empty', 'Empty'], ['error', 'Error'], ['partial', 'Partial']];
  return `<h2>Preview tools</h2><p class="ink2">These exist only in this preview, to show states that today's real data does not produce on every page.</p>
    <table class="table"><thead><tr><th>Place</th>${states.map(s => `<th>${s[1]}</th>`).join('')}</tr></thead><tbody>${PLACES.filter(p => p.id !== 'settings').map(p => `<tr><td>${p.label}</td>${states.map(s => `<td><a href="#/${p.id}?state=${s[0]}">Show</a></td>`).join('')}</tr>`).join('')}</tbody></table>
    <div class="actions" style="margin-top:16px"><button class="btn" data-act="tour">${icon('info')}Show the welcome tour</button><button class="btn danger" data-act="reset-all">${icon('refresh')}Reset everything I changed</button></div>`;
}
ACT['reset-all'] = () => confirmDialog({title: 'Reset everything you changed?', danger: true, ok: 'Reset', body: '<p class="ink2" style="margin-top:0">Your marks, rankings, statuses, steps, collections, saved searches, interest changes and settings in this preview go back to the start. GitRadar\'s own data is not touched. This cannot be undone.</p>', onOk: () => { resetAll(); UNDO.length = 0; toast('Preview reset', null); go('#/home'); render(); }});

/* ---------------- designed states (shown via ?state=) ---------------- */
function stateView(st) {
  const p = PLACE[ROUTE.place];
  const back = `<a class="btn sm" href="#/${p.id}">Show the real ${esc(p.label)}</a>`;
  if (st === 'loading') return `<div class="page" aria-busy="true"><h1>${esc(p.label)}</h1><p class="sub">Loading ${esc(p.label.toLowerCase())}${ELL}</p><div style="margin-top:16px">${Array.from({length: 9}, (_, k) => `<div class="skel-row"><div class="skel" style="width:28px"></div><div style="flex:1"><div class="skel" style="width:${40 + (k * 13) % 35}%;margin-bottom:8px"></div><div class="skel" style="width:${55 + (k * 7) % 30}%;height:10px"></div></div><div class="skel" style="width:60px"></div></div>`).join('')}</div><p class="muted small">State preview. ${back}</p></div>`;
  const empty = {home: 'Every find is marked and every idea has a step done.', today: "GitRadar found nothing new today. It ran at 04:31. Earlier days are in the day picker.", ideas: 'Press N or use New idea to add your first idea.', library: 'Repos appear in your library after the first morning run.', search: 'Try fewer words, or run an idea check on it.', collections: 'Use "Add to collection" on any repo or idea.', interests: 'Add a topic and GitRadar starts looking for it from the next run.', activity: 'The first run starts tomorrow at 04:31.'};
  const errors = {today: "GitHub did not answer this morning, so there is no new list. The last good list, from 9 December, is still here.", library: 'The library index could not be read. Search still works on today\'s finds.', ideas: 'Your idea briefs could not be read from disk. Nothing has been lost; try again.', activity: 'The run history could not be read. Today\'s finds are unaffected.'};
  if (st === 'empty') return `<div class="page"><h1>${esc(p.label)}</h1><div class="state-box"><p><strong>${EMPTY}</strong> ${esc(empty[p.id] || '')}</p></div><p class="muted small">State preview. ${back}</p></div>`;
  if (st === 'error') return `<div class="page"><h1>${esc(p.label)}</h1><div class="note bad" style="margin-top:16px">${icon('bad')}<div class="grow"><strong>Could not load ${esc(p.label.toLowerCase())}.</strong><div>${esc(errors[p.id] || 'The data for this page could not be read.')}</div></div><button class="btn sm" data-act="state-retry">Try again</button></div><p class="muted small">State preview. ${back}</p></div>`;
  if (st === 'partial') return `<div class="page"><h1>${esc(p.label)}</h1><div class="note warn" style="margin:16px 0">${icon('warn')}<div class="grow"><strong>Some of this is missing.</strong> ${p.id === 'activity' ? 'The radar produced no repo list on 30 November, so that morning has no finds and the library was not refreshed.' : 'At the last idea check, ordering by closeness and phrase search did not run, so results are not ordered by closeness and posts using other words may be missing. Web search is off.'}</div><a class="btn sm" href="${p.id === 'activity' ? '#/activity/runs' : '#/ideas/bookmarks/evidence'}">See the real case</a></div><p class="muted small">State preview. ${back}</p></div>`;
  return '';
}
ACT['state-retry'] = () => go('#/' + ROUTE.place);
