# Changelog

## v5.2.3

- **GitRadar Studio as a Hermes Desktop add-on** (`studio/hermes-plugin/`, catalog name `gitradar-studio`): a plugin manifest and README beside the desktop half, which moves from `studio/desktop/` to `studio/hermes-plugin/desktop/`. It passes `hermes plugins validate`.
- **Inside the Desktop SDK surface only:** the page now shows the studio in the SDK's `SandboxedFrame` (opaque origin, scripts and forms only) instead of a raw iframe, keeps its one setting in `ctx.storage` (`studioUrl`) instead of the renderer's localStorage, and opens links through `ctx.os.openExternal`.
- **Server:** the `/api/` answers, and only those, are opened to a sandboxed page (`Origin: null`), with a pre-flight for the token header. The page, which carries the token, is never opened, and every private read and every change still needs the token.
- **Studio page:** inside a frame, a link meant for a new tab asks the page around it to open it, since a sandbox cannot open windows.
- **Tests:** the studio is driven inside a real sandboxed frame in headless Chrome (a mark reaches the server, a link is handed up), the server's opening is pinned to `/api/` and `Origin: null`, and the add-on's own test covers the frame posture and the link checks.

## v5.2.2

- **Fix: GitRadar Studio's Home page on a new install.** Before the library had been refreshed even once, Home stopped with "This page could not be shown". It now says there has been no library refresh yet, and a skipped refresh is named as skipped instead of "0 repos added".
- **Page tests in a real browser** (`tests/test_studio_page.py`): every Studio page is opened in headless Chrome, with and without a library refresh, and must draw without that error. Chrome is driven over its DevTools pipe, so the tests need nothing outside the standard library; with no Chrome on the machine they are skipped and say why.
- **Demo film**: a 60-second demo is linked from the README and attached to the release.

## v5.2.1

- **Documentation**: the README is now a short front page (what GitRadar is, how it works with an architecture diagram, and a quick start); the detailed guides live in [docs/](docs/architecture.md) and the release notes in this file. The idea-check practice set moved from `build/` to `bench/`.
- **Doc checks**: every relative link in the README, the guides and this file must resolve, and the README must keep its pitch, diagram, quick start and links to every guide.

## v5.2.0

- **Query writer**: the phrase model now names the kind of project in an author's words (MCP server, agent skill, CLI, browser extension, self-hosted) and joins it to the idea's concrete subjects, as eight queries of three to five words. Lone words, which only ever returned the popular repos sharing that word, are gone. Eight searches instead of sixteen.
- **Measured on two sealed exams** before release: ideas with a known build in the top 20 rose from 12 to 15 of 34 and from 7 to 10 of 29. The cost: well-known projects are found less often (4 of 10 easy control ideas, from 7), because the queries now describe small projects.

## v5.1.0

- **GitRadar Studio**: one local page over the live data - today's finds with real marks, ideas with real idea checks as evidence and a map, the library with full search and reviewed merges, interests and sources that change the real settings (checked, backed up, undoable), new ideas as brief files, Ask agent and Send to build through your own agent, and the weekly score. Dark and light, keyboard-first, loopback only with a per-page token. A Hermes Desktop host adds it to the sidebar.
- **Library merges a person chose**: `gitradar-library.py plan --transforms merge --keep PAGE.md` settles a duplicate group the tool alone leaves for review.
- **Undo for marks**: the outcome recorder can take back one record, so changing or clearing a mark is exact.
- **More idea-check lanes, all off by default**: Hacker News, crates.io and npm (`registries.*`); a decision model that reorders the top rows (`judge.*`); scoped GitHub searches for small, recently pushed repos (`github.scoped_*`).
- **Phrases**: the phrase model is told to leave out brand names and filler words, so its terms read like a repo's own name and description.
- **This README**: what each part does, how the parts connect (diagram), where everything lives and what leaves the machine.

## v5.0.0

- **One codebase**: the community script and the production copy are one, with the record-and-replay harness used to prove they behave the same.
- **Wider daily radar**: extra lanes (the plugin catalogue, matched terms, small new repos), a per-run search cap, and an honest partial run instead of a silent stop.
- **Idea check**: short keyword and phrase searches from a local model, run in parallel inside a one-minute limit, ranked by meaning (a local embedding model) and by how many searches agreed. Every lane reports what it did. It is a first look: on a sealed exam of 29 ideas it showed a known existing project in its top 20 for 8.
- **Daily index refresh**: touches only what changed, and keeps the last good index when a source is missing, when the index would shrink sharply, or when vectors of different sizes would be mixed.
- **Who is asking**: recent GitHub issues, discussions and Hacker News posts for an idea, with the people counted.
- **Learning from marks**: your useful / not-useful / tried marks can reorder the idea check once there are enough of them; off until then.
- **Library clean-up**: planned, approved, reversible batches for a library of repo pages (see [docs/library.md](docs/library.md)).

## v4.1

- **Dual-mode**: `--mode daily` (default) + `--mode weekly` (full re-evaluation)
- **pushed_at tracking**: Cache stores first_seen, last_pushed, last_checked per repo
- **Weekly re-evaluation**: Compares current pushed_at against cached version — detects repos with fresh activity
- **Trending as primary source**: Scrapes both daily AND weekly trending pages
- **4 new query templates**: react-native, flutter, voice-assistant, sports-prediction
- **Rate limiting**: Proper GitHub Search API 30 req/min throttle with timestamp tracking
- **Lowered default threshold**: star_threshold = 75 (was 100) based on 93%+ signal rates
- **Cache stats**: Output shows cache totals even when 0 new repos found
- **Better output**: Mode-aware human-readable summary to stdout

## Changes since the community edition

This release joins the community script and the one used in production into a single codebase. Here is what you would notice.

- **A refused search no longer stops the run.** Until stopping returns in a later release, a refused search (a rate limit, say) does not end the run: every remaining query is still tried, the refusal is recorded, and the run is marked partial.
- **Settings file.** `--settings PATH` reads one JSON file; a mistake in it stops the run before any request or write (see [docs/settings.md](docs/settings.md)).
- **`DRY_RUN=1`** is honoured by the script and the weekly wrapper: one line, then stop.
- **Reports.** Each run writes an HTML report and a repos list into `output/<date>/`, a per-mode copy of the result, and a fuller manifest and commit pointer. `data/discoveries.json` is now a compatibility copy, written only by a complete run, and the reader follows the pointer to the per-mode file.
- **What a run prints** is still the plain report. `output.stdout_format: "chat"` prints the short post instead, and `output.attach_tag` sets a chat tool's attachment tag for its last line.
- **Fewer very small topic repos.** Every search now asks for at least three quarters of the star threshold. At the default of 75, topic searches ask for 56 stars where they asked for 5 to 20, and language searches ask for 56 where they asked for 75.
- **Self-tuning rules changed** (see [docs/radar.md](docs/radar.md)): good signal alone, or low noise alone, now lowers the threshold; very low signal raises it by one step, not two; the log says RAISE, LOWER, HOLD or AT LIMIT; the history keeps 30 entries.
- **Trending lookups are capped** by `trending.enrich_limit` (default 5; they were unlimited). A repo not looked up is shown with unknown stars and is never treated as dead.
- **Scoring.** The built-in keyword scorer used to crash; it works now, and `scoring.engine` chooses between it and the stack scorer. Its words, weights, bands and reasons are settings.
- **Failed searches are labelled** by kind (no token, forbidden, rate limited, timeout, error), and a run that had any failure is never used to tune the threshold.
- **Cache.** A save says whether it committed, and `data/cache-stats.json` keeps an advisory summary. The plain report's "Cached active" line became "Tracked in cache".
- **Optional model-written "why" line** on the top picks: off unless `enrich.base_url`, `enrich.model` and `enrich.api_key_env` are all set.
- **Weekly wrapper** stops on errors, honours `DRY_RUN`, and passes extra arguments on. The cron example named a script that does not exist; it now names the right one.
- **Idea check index** (new): `scripts/gitradar-index.py` builds a local full-text index over library pages, kept lists, radar state, the plugin catalogue and idea notes, and searches repos and notes side by side. See [docs/idea-check.md](docs/idea-check.md).
