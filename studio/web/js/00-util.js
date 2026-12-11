/* Utilities: escaping, formatting, icons, DOM helpers. Plain DOM, no framework: a Hermes Desktop disk plugin
   must build interactive panels as real DOM inside a host container (see NOTES.md), so the prototype does too. */
const D = window.GR_DATA, ICONS = window.GR_ICONS;
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const attr = esc;
const n = v => v == null ? 'unknown' : Number(v).toLocaleString('en-GB');
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const MONTHS_L = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
function fdate(iso, long) {
  if (!iso) return 'unknown';
  const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(iso); if (!m) return iso;
  return `${+m[3]} ${long ? MONTHS_L[+m[2] - 1] : MONTHS[+m[2] - 1]} ${m[1]}`;
}
function fday(iso) { const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(iso); return m ? `${+m[3]} ${MONTHS[+m[2] - 1]}` : iso; }
function weekday(iso) { return ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'][new Date(iso + 'T12:00:00Z').getUTCDay()]; }
function icon(name, cls = '') { return `<svg class="i ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`; }
function inlineMd(s) { return esc(s).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/`(.+?)`/g, '<code>$1</code>'); }
function plural(k, one, many) { return `${n(k)} ${k === 1 ? one : (many || one + 's')}`; }
function uid() { return Math.random().toString(36).slice(2, 9); }
function nowStamp() { const d = new Date(); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`; }
function announce(t) { const a = $('#announcer'); a.textContent = ''; setTimeout(() => { a.textContent = t; }, 30); }
const STOP = new Set('a an the and or for with to of in on by from into your you it its is are be that this as at via not no can more than so their they one two any all each over own using use based app apps tool tools open source new like get just plus about'.split(' '));
function words(s) { return new Set(String(s || '').toLowerCase().match(/[a-z][a-z0-9-]{2,}/g)?.filter(w => !STOP.has(w)) || []); }
const CLASS_WORDS = {'PLUGIN/SKILL': 'Plugin or skill', 'EXTRACT': 'Worth reading', 'ADOPT': 'Adopt', 'FORK/PRODUCT': 'Product idea', 'INSPIRATION': 'Inspiration', 'NOISE': 'Noise'};
const classWord = c => CLASS_WORDS[c] || (c ? c : 'Not classified');
/* One count format everywhere: "Label · 4". */
const ELL = '\u2026';
function labelCount(label, k) { return `${label} <span class="cnt">\u00b7 ${n(k)}</span>`; }
const EMPTY = 'Nothing yet.';

/* Reasons and descriptions shown to the owner never carry private or internal names. A sentence that names one is
   dropped; when nothing is left the reason counts as internal and views fall back to the interest matches. */
const PRIVATE_RE = (window.GR_DATA && (window.GR_DATA.hideWords || []).length)
  ? new RegExp('\\b(' + window.GR_DATA.hideWords.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')(?![\\w])')
  : /(?!)/;
function publicText(s) {
  if (!s) return s;
  const text = String(s).replace(/\*\*Why [A-Z][A-Za-z]* cares:\*\*\s*/g, '');
  if (!PRIVATE_RE.test(text)) return text;
  return text.split(/(?<=[.!?])\s+/).filter(p => !PRIVATE_RE.test(p)).join(' ').trim();
}

/* Clamp one-line text at a word boundary with an ellipsis (never mid-word). Elements carry data-clamp; the full
   text stays in data-full and in the title, and the reading pane always shows it in full. */
function clampEl(el) {
  if (el.dataset.full == null) el.dataset.full = el.textContent;
  const full = el.dataset.full; el.textContent = full;
  if (!el.clientWidth || el.scrollWidth <= el.clientWidth + 1) { el.removeAttribute('title'); return; }
  const w = full.split(/\s+/).filter(Boolean); let lo = 0, hi = w.length - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; el.textContent = w.slice(0, mid).join(' ') + ELL; if (el.scrollWidth <= el.clientWidth + 1) lo = mid; else hi = mid - 1; }
  el.textContent = (lo ? w.slice(0, lo).join(' ').replace(/[,;:(\-]+$/, '') : '') + ELL;
  el.title = full;
}
function clampAll(root = document) { $$('[data-clamp]', root).forEach(clampEl); }
let clampTimer = null;
window.addEventListener('resize', () => { clearTimeout(clampTimer); clampTimer = setTimeout(() => clampAll(), 120); });

/* Terms the owner meets, each with a plain (i) explanation. */
function termText(key) {
  const s = D.score;
  return {
    'idea check': 'An idea check takes one idea and searches your library, GitHub and discussion sites for repos that already do it, parts to build it from, and people asking for it. It takes about half a minute and lists what it could not check.',
    marks: 'A mark is your verdict on a find: Useful, Tried, Not for me or Already known. One mark per repo, and you can change it. After 100 marks GitRadar starts learning what you like.',
    'weekly score': `Once a week GitRadar runs its idea check on a test of ${s.outOf} ideas whose answers are already known. In the latest test the search found a known answer for ${s.latest}; the target is ${s.pass_}.`,
    'pass mark': `The weekly score GitRadar should reach: ${s.pass_} of ${s.outOf}. Below it, the idea check misses too much to rely on.`,
    kind: "GitRadar's guess at what a repo is to you: Plugin or skill, Worth reading, Product idea and so on. It comes from GitRadar's scoring, not from you.",
    rank: 'Your order for ideas, 1 first. Drag rows in Ideas or use the arrows to change it.',
    status: 'Where an idea stands: Exploring, Building, Parked or Dropped. Only you change it.',
    'library status': 'What you have done with a repo in your library: Evaluated, Watching, Installed, Ideas taken, Forked or Archived. Only you change it.',
  }[key] || '';
}
const TERM_Q = {'idea check': 'What is an idea check?', marks: 'What are marks?', 'weekly score': 'What is the weekly score?', 'pass mark': 'What is the pass mark?',
  kind: 'What is kind?', rank: 'What is rank?', status: 'What is status?', 'library status': 'What is status?'};
function tip(key) { return `<button type="button" class="tip" data-act="tip" data-tip="${attr(key)}" aria-label="${attr(TERM_Q[key] || 'What is this?')}" aria-expanded="false">${icon('info')}</button>`; }
