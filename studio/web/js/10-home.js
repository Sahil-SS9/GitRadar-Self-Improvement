/* Home: one glance at today, and one clear next step. */
function findRow(f, opts = {}) {
  const m = markOf(f.full_name);
  return `<div class="row ${opts.tall ? 'tall' : ''}" data-href="#/today?sel=${encodeURIComponent(f.full_name)}" role="link" tabindex="0" aria-label="${attr(f.full_name)}">
    <div class="main"><div class="t" data-peek="${attr(f.full_name)}">${esc(f.full_name)}</div><div class="d" data-clamp>${esc(f.description || '')}</div></div>
    <span class="meta">${f.stars != null ? n(f.stars) + ' stars' : ''}</span>
    ${m ? `<span class="mark-word ${m}">${icon(MARK[m].icon)}${MARK[m].label}</span>` : ''}</div>`;
}
/* The latest idea check, as a card that always has content above the fold (or a designed empty state). */
function latestCheckCard() {
  const c = D.check;
  if (!c) return `<div class="state-box small"><p>${EMPTY} No idea check yet. Run one from the top bar, or from any idea, to see what already exists for it.</p></div>`;
  const ev = c.evidence || []; const cnt = r => ev.filter(e => e.rel === r).length; const inLib = ev.filter(e => e.inLibrary).length;
  const ran = c.lanes.filter(l => l.state === 'ok').length; const partial = ran < c.lanes.length;
  const href = c.ideaId ? '#/ideas/' + c.ideaId + '/evidence' : '#/activity';
  return `<div class="card-row" data-href="${href}" role="link" tabindex="0" aria-label="Latest idea check: ${attr(c.idea)}">
      <div class="main"><div class="t">${esc(c.idea.length > 90 ? c.idea.slice(0, 90) + '...' : c.idea)}</div>
        <div class="d">${fdate(c.date)}. ${ran} of ${c.lanes.length} parts ran.</div>
        <div class="d">${c.found.exists} repos already do it, ${inLib} of them in your library. ${c.asking.people} people asking. ${c.found.dead} gone quiet.</div></div>
      <span class="status-word ${partial ? 'st-warn' : 'st-ok'}">${icon(partial ? 'warn' : 'ok')}${partial ? 'Partial' : 'Complete'}</span></div>`;
}
function ideaAttentionRow(i) {
  const ev = ideaEvidence(i).length; const checked = ideaChecked(i);
  return `<div class="row tall" data-href="#/ideas/${i.id}" role="link" tabindex="0" aria-label="${attr(i.title)}"><span class="rk">${ideaRank(i.id)}</span>
    <div class="main"><div class="t">${esc(i.title)}</div>
      <div class="d">${checked ? 'Checked' : 'Not checked'} \u00b7 ${plural(ev, 'evidence item')} \u00b7 Last touched ${esc(ideaTouched(i))}</div>
      <div class="d" data-clamp>Next: ${esc(ideaNext(i))}</div></div>
    <span class="meta">${esc(STATUSES.find(s => s.id === ideaStatus(i)).label)}</span></div>`;
}
VIEWS.home = {
  render() {
    const finds = D.finds[D.today]; const unmarked = finds.filter(f => !markOf(f.full_name));
    const run = D.runs[D.runs.length - 1]; const ref = D.refreshes[D.refreshes.length - 1];
    const needing = ideasOrdered().filter(i => needsAttention(i).length && ideaStatus(i) !== 'dropped'); const attention = needing.slice(0, 4);
    const first = unmarked[0];
    const cta = first ? {href: '#/today?sel=' + encodeURIComponent(first.full_name), label: 'Mark the first find', why: `${unmarked.length} of ${D.now && D.now !== D.today ? 'the' : "today's"} ${finds.length} finds are not marked yet. First up: ${first.full_name}.`}
      : attention[0] ? {href: '#/ideas/' + attention[0].id, label: 'Open ' + attention[0].title, why: `Every find is marked. ${attention[0].title} needs you next: ${ideaNext(attention[0]).toLowerCase()}.`}
      : {href: '#/ideas', label: 'Open your ideas', why: 'Every find is marked and every idea has had a check.'};
    const s = D.score; const missed = D.check ? D.check.lanes.filter(l => l.state !== 'ok' && l.state !== 'off') : [];
    return `<div class="page">
      <div class="page-head"><div class="titles"><h1>${weekday(D.now || D.today)} ${fdate(D.now || D.today, true)}</h1><p class="sub">${D.now && D.now !== D.today ? `This morning's run has not finished yet, so these are the finds from ${weekday(D.today)}'s run. ` : ''}${esc(cta.why)}</p></div>
        <a class="btn primary" href="${cta.href}">${icon(first ? 'finds' : 'ideas')}${esc(cta.label)}</a></div>
      <div class="home-grid">
        <div>
          <section class="section"><div class="section-head"><h2>${labelCount('Not marked yet', unmarked.length)}</h2>${tip('marks')}<span class="grow"></span><a class="btn ghost sm" href="#/today">See all ${finds.length} finds</a></div>
            ${unmarked.length ? `<div class="rows">${unmarked.slice(0, 5).map(f => findRow(f)).join('')}</div>`
              : `<p class="muted">${EMPTY} All ${finds.length} of today's finds are marked. The next run is tomorrow at ${esc(S.settings.runAt)}.</p>`}</section>
          <section class="section"><div class="section-head"><h2>${labelCount('Ideas needing attention', needing.length)}</h2><span class="grow"></span><a class="btn ghost sm" href="#/ideas">All ideas</a></div>
            ${attention.length ? `<div class="rows">${attention.map(ideaAttentionRow).join('')}</div>`
              : `<p class="muted">${EMPTY} Every idea has had a check and has a step done.</p>`}</section>
        </div>
        <div>
          <section class="section"><div class="section-head"><h2>Latest idea check</h2>${tip('idea check')}<span class="grow"></span><button class="btn ghost sm" data-act="check">${icon('run')}Run another check</button></div>
            ${latestCheckCard()}</section>
          <section class="section"><div class="section-head"><h2>Health</h2><span class="grow"></span><a class="btn ghost sm" href="#/activity">All activity</a></div>
            <div class="health-row">${icon('ok', 'st-ok')}<div class="grow"><div class="lbl">Daily run</div><div class="val">Finished at ${esc(run.finished || run.time)} today. ${n(run.listed)} repos listed, ${finds.length} picked for you.</div></div></div>
            <div class="health-row">${icon('library')}<div class="grow"><div class="lbl">Library</div><div class="val">${ref ? (ref.state === 'skipped' ? `The library refresh was skipped on ${fdate(ref.date)}.` : `${ref.added} repos added this morning.`) : 'No library refresh yet. It runs after the daily radar.'} ${n(libraryTotal())} repos in your library.</div></div></div>
            ${s.latest != null ? `<div class="health-row"><span class="${s.latest >= s.pass_ ? 'st-ok' : 'st-warn'}">${icon(s.latest >= s.pass_ ? 'ok' : 'warn')}</span><div class="grow"><div class="lbl">Weekly score ${tip('weekly score')}</div><div class="val">${s.latest} of ${s.outOf}. In a test of ${s.outOf} ideas, the search found a known answer for ${s.latest}; the target is ${s.pass_}.</div>
              <a class="row-act" href="#/activity/scores">See the weekly score</a></div></div>` : ''}
            ${missed.length ? `<div class="health-row"><span class="st-warn">${icon('warn')}</span><div class="grow"><div class="lbl">Idea check ${tip('idea check')}</div><div class="val">The last check could not run ${missed.length} of its ${D.check.lanes.length} parts: ${esc(missed.map(l => l.name.toLowerCase()).join(' and '))}.</div>
              ${D.check.ideaId ? `<a class="row-act" href="#/ideas/${D.check.ideaId}/evidence">See what it could not check</a>` : ''}</div></div>` : ''}
            <div class="health-row">${icon('useful')}<div class="grow"><div class="lbl">Your marks ${tip('marks')}</div>${marksMeter()}</div></div>
          </section>
          <section class="section"><h2 style="margin-bottom:10px">More to do</h2><div class="quick">
            <button class="btn ghost" data-act="new-idea">${icon('plus')}New idea</button><button class="btn ghost" data-act="pairwise">${icon('sort')}Which idea matters more?</button>
            <a class="btn ghost" href="#/library">${icon('library')}Browse the library</a><a class="btn ghost" href="#/interests">${icon('interests')}Refine interests</a></div></section>
        </div>
      </div></div>`;
  }
};
