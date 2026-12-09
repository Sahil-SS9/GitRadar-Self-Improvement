# GitRadar

Automated GitHub repository discovery with self-tuning thresholds, quality scoring, and classification. Dual-mode: daily lightweight finder + weekly full re-evaluation.

## Overview

GitRadar is a two-pipeline system that discovers trending GitHub repositories, filters out noise, scores them for relevance, and classifies them into actionable labels. Designed for developers using any AI agent framework who want to monitor GitHub for:

- New tools and libraries in their stack
- Emerging trends in specific topics (MCP, agent frameworks, etc.)
- High-quality repos worth extracting concepts from
- Potential product ideas or internal tool inspiration

v4.1 adds dual-mode operation, pushed_at tracking for weekly re-evaluation, trending as a primary source, proper rate limiting, and expanded query templates.

## Features

- **Dual-Mode Pipeline**: Daily mode (dedup'd new-find scan) + Weekly mode (full cache re-evaluation)
- **pushed_at Tracking**: Cache stores last-pushed timestamps — weekly mode flags repos with new activity
- **Trending as Primary Source**: Scrapes GitHub Trending (daily + weekly pages) as a primary discovery channel
- **Smart Discovery**: Queries GitHub Search API + trending scrape with 13 query templates
- **Self-Tuning Thresholds**: Automatically adjusts star requirements based on signal quality
- **Noise Filtering**: Removes tutorial repos, awesome lists, dead repos, non-code, and spam-starred repos
- **Relevance Scoring**: Scores each repo (0-100) based on stars, recency, language/framework match, description quality, license, and topic bonus
- **Classification**: Labels each repo as ADOPT, EXTRACT, FORK/PRODUCT, PLUGIN/SKILL, INSPIRATION, or NOISE
- **Rate Limiting**: Proper GitHub Search API 30 req/min throttle — no silent failures
- **Deduplication**: Avoids processing the same repo multiple times
- **Quality Metrics**: Tracks signal-to-noise ratio over time
- **Agent Agnostic**: Outputs JSON compatible with any AI agent system

## How It Works

GitRadar runs in two modes:

### Daily Mode (default, `--mode daily`)

Runs as a lightweight new-find scan:

1. **Collection**: Queries GitHub Search API with 13 query templates (language + topic-specific), deduplicates against cache (14-day TTL). Scrapes GitHub Trending (daily + weekly pages) as a primary source alongside API queries.
2. **Rate Limiting**: Proper 30 req/min throttle via `wait_for_rate_limit()` — no ad-hoc sleeps.
3. **Filtering**: Applies rule-based noise filters (awesome lists, tutorials, dead repos, non-code, spam patterns).
4. **Self-Tuning**: Analyzes recent signal quality and moves the star threshold one step at a time (raised on high noise or very low signal, lowered on good signal or low noise).
5. **Output**: `data/discoveries.json` with full stats + a human-readable summary to stdout.

### Weekly Mode (`--mode weekly`)

Runs as a full cache re-evaluation:

1. **Re-scan**: Fetches repos FROM SCRATCH with fewer pages (5 vs 10) to stay within rate limits.
2. **pushed_at Comparison**: Compares each repo's current `pushed_at` against the cached `last_pushed` timestamp.
3. **Activity Detection**: Flags repos with newer pushes since the last scan — output shows `X repos re-evaluated, Y with new activity`.
4. **Cache Refresh**: Updates `last_pushed` and `last_checked` timestamps in the cache.
5. **Output**: Same format as daily but with re-evaluation stats.

### Example output

```
CONFIG: mode=weekly, star_threshold=75, queries=13
CACHE: 2112 preserved, 0 new entries
WEEKLY: re-evaluated 2112 cached, 14 with new activity, 0 new finds
FILTER: 1972 kept, 140 filtered
TUNING:
  HOLD: noise 6.6%, signal 93.4% — thresholds unchanged

GitRadar · 19/06/2026 (WEEKLY)
1972 repos re-evaluated · 14 with new activity · 0 new finds
Star threshold: 75 (self-tuned)
Top picks:
  [NEW ACTIVITY] owner/repo — ★ 142, score 81.5
  ...
```

## Quick Start

```bash
# Clone the repository
git clone https://github.com/Sahil-SS9/GitRadar-Self-Improvement.git
cd GitRadar-Self-Improvement

# Ensure you're authenticated to GitHub
gh auth login
# Or provide a token directly
export GITHUB_TOKEN=<your-token>

# Run daily discovery (new finds, dedup'd against cache)
python3 scripts/gitradar-discover.py

# Run weekly re-evaluation (full cache scan with pushed_at tracking)
python3 scripts/gitradar-discover.py --mode weekly

# Or use the convenience wrapper
bash scripts/gitradar-weekly.sh

# Use a settings file (optional): copy config/settings.example.json, edit it, then
python3 scripts/gitradar-discover.py --settings config/settings.json

# Check that nothing runs: DRY_RUN=1 prints one line and stops before any request or write
DRY_RUN=1 python3 scripts/gitradar-discover.py

# View results
cat data/discoveries.json
```

### Scheduled Usage

Set up two cron jobs for best coverage:

```cron
# Daily new-find scan
30 4 * * * cd /path/to/GitRadar && python3 scripts/gitradar-discover.py

# Weekly full re-evaluation (Mondays)
0 6 * * 1 cd /path/to/GitRadar && bash scripts/gitradar-weekly.sh
```

## Configuration

### Stack Preferences (`config/stack.json`)

Define your technology stack for scoring in `config/stack.json` — the scoring system uses built-in relevance keywords by default. Customise per your stack:

- Language weights (Python=30, TypeScript=30, etc.)
- Framework weights (React Native=35, Expo=30, etc.)
- Ecosystem keywords (MCP, agent-framework, etc.)
- License preferences
- Noise description keywords

The default config ships with a generic profile tuned for agent/tooling developers.

### Query Templates (in `scripts/gitradar-discover.py`)

13 query templates covering:

- **Primary**: `stars:>{threshold}`
- **Languages**: Python, TypeScript, Go, Rust
- **Topics**: MCP, agent-framework, developer-tools, hermes-plugin
- **Stack-specific**: React Native, Flutter, voice-assistant, sports-prediction

Customise by editing `QUERY_TEMPLATES` in the script. Topic queries use a low star floor (5-20) by design to catch emerging repos.

### Tuning Parameters (auto-managed in `data/thresholds.json`)

- Star threshold (auto-adjusted based on signal quality)
- Noise/signal thresholds for tuning decisions
- Consecutive run requirements for adjustments

Default threshold: 75 (self-tunes between 25-500).

## Settings

Everything you may want to change lives in one JSON file, passed with `--settings PATH` (the weekly wrapper passes it on too). Start from `config/settings.example.json`, which lists every setting. Leave a setting out and it keeps the default below.

The file is checked before the run does anything. An unknown key (the message suggests the nearest real one), a value of the wrong kind, a file that cannot be read, or settings that only work together (the three `enrich.*` ones, or `scoring.bands.high` below `scoring.bands.extract`) stop the run with a message listing every problem and exit code 2, before any request is made or any file is written. A relative path in the file is taken from the file's own folder.

| Setting | Default | What it does |
|---|---|---|
| `http.user_agent` | `"GitRadar/1.0"` | The User-Agent sent on every request to GitHub. |
| `paths.data_dir` | not set (uses `data/` beside `scripts/`) | Folder for the cache, thresholds, metrics and the discoveries files. A relative path is taken from the settings file's own folder. |
| `paths.output_dir` | not set (uses `output/` beside `scripts/`) | Folder for each day's reports and run records, one sub-folder per day. A relative path is taken from the settings file's own folder. |
| `output.file_prefix` | `"gitradar"` | How the dated file names start. Letters, digits, dot, dash and underscore only, so a name cannot leave its folder. |
| `output.stdout_format` | `"text"` | What a run prints: `text` is the plain report; `chat` is the short post for a chat tool. |
| `output.attach_tag` | `""` | Text placed right before the report path on the post's last line, for chat tools that attach a file when the line carries their tag. Up to 32 characters, no spaces. |
| `trending.enrich_limit` | `5` | How many Trending repos get a metadata lookup in one run; `0` turns the lookups off. The rest are shown with unknown stars and are never treated as dead. |
| `enrich.base_url` | not set | The https address of a chat-completions API, for the optional one-line "why" on the top picks. With `enrich.model` and `enrich.api_key_env` it switches that step on; set only some of the three and the run refuses to start. |
| `enrich.model` | not set | The model to ask for the one-line "why". |
| `enrich.api_key_env` | not set | The name of the environment variable that holds the API key. The key itself is never read from the file, and is never printed. |
| `enrich.audience` | `"a software developer"` | Who the model is told the picks are for. |
| `scoring.engine` | `"stack"` | `stack` ranks with `config/stack.json` and falls back to the keyword rules if that cannot load; `keywords` always uses the keyword rules. |
| `scoring.relevance_words.high` | a short generic list: see `config/settings.example.json` | Words that raise a repo's relevance a lot. Distinct, lowercase words. |
| `scoring.relevance_words.generic` | a short generic list: see `config/settings.example.json` | Words that raise a repo's relevance a little. Distinct, lowercase words. |
| `scoring.weights.high` | `20` | Relevance points for each high-signal word a repo has (relevance is capped at 100). |
| `scoring.weights.generic` | `5` | Relevance points for each generic word a repo has. |
| `scoring.weights.signal_floor` | `20` | The relevance a repo needs before it counts as on-mission. |
| `scoring.bands.high` | `70` | The score at or above which a repo can be classed ADOPT, PLUGIN/SKILL or FORK/PRODUCT. Not lower than `scoring.bands.extract`. |
| `scoring.bands.extract` | `60` | The score at or above which an on-mission repo is classed EXTRACT. |
| `scoring.bands.relevance_floor` | `10` | Relevance below which a repo loses any class and is filed as INSPIRATION. |
| `scoring.class_words.tooling` | a short generic list: see `config/settings.example.json` | Words that make a repo PLUGIN/SKILL. Distinct, lowercase words. |
| `scoring.class_words.product` | a short generic list: see `config/settings.example.json` | Words that make a repo FORK/PRODUCT. Distinct, lowercase words. |
| `scoring.class_words.tool` | a short generic list: see `config/settings.example.json` | Words that make a repo ADOPT. Distinct, lowercase words. |
| `scoring.reasons.tooling` | `"Useful tooling or extension point worth trialling."` | The reason text shown for a PLUGIN/SKILL repo. |
| `scoring.reasons.product` | `"Could become a standalone product or fork."` | The reason text shown for a FORK/PRODUCT repo. |
| `scoring.reasons.tool` | `"High-score repo: evaluate for adoption before installing."` | The reason text shown for an ADOPT repo. |
| `lanes.catalogue.enabled` | `false` | Switches on the catalogue source: a published JSON list of repos, each named once. The first run with it on records every entry as known without listing it; later runs list only entries new since the previous run. It never adds the whole catalogue to the daily list. |
| `lanes.catalogue.url` | `"https://hermes-agent.nousresearch.com/docs/api/plugin-catalog.json"` | The https address the catalogue is downloaded from when `lanes.catalogue.file` is not set. The download is bounded by `lanes.catalogue.max_bytes` and `lanes.catalogue.timeout`, and the last good copy is kept for a failed one. |
| `lanes.catalogue.file` | not set | A local copy of the catalogue to read instead of downloading it. Read only; it is never written. |
| `lanes.catalogue.max_bytes` | `8000000` | The largest catalogue download accepted, in bytes. A larger answer is refused and the last good copy is used. |
| `lanes.catalogue.timeout` | `20` | How long, in seconds, a catalogue download may take. |
| `lanes.match.enabled` | `false` | Switches on matching plugin and skill repos by name, description and topics, not only by one topic tag. |
| `lanes.match.terms` | an empty list: see `config/settings.example.json` | Words a repo's name or description may carry for the matching lane. Distinct, lowercase words; empty means the lane matches nothing. |
| `lanes.match.star_floor` | `5` | The lowest star count the matching lane searches for. Lower than the star threshold, so small ecosystem repos are not missed. |
| `lanes.small_new.enabled` | `false` | Switches on the small new repo lane: recently created repos on your topics, below the normal star floor. |
| `lanes.small_new.topics` | an empty list: see `config/settings.example.json` | GitHub topics the small new repo lane searches. Distinct, lowercase words; empty means it searches nothing. |
| `lanes.small_new.star_floor` | `5` | The lowest star count the small new repo lane searches for. |
| `lanes.small_new.max_searches` | `2` | The most searches one run may spend on the small new repo lane. |
| `lanes.small_new.created_days` | `30` | How recently a repo must have been created to count as new. |
| `search.cap_per_run` | `0` | The most searches one run may make. `0` means no cap. At the cap the run stops searching, finishes with what it has, and says so in its stats, its run record and its post. |
| `search.topic_star_floors` | `false` | When off, every search minimum rises with the tuned star threshold. When on, a topic search keeps the lower minimum its own rule names, so small ecosystem repos are not hidden as the threshold tightens. |
| `search.cache_token` | `false` | When on, the GitHub login is looked up once per run instead of before every search. When off, each search starts its own lookup, as it does today. |
| `runs.honest_partial` | `false` | When on, a run with any refused search says `partial run` with the counts in its post and exits non-zero, so a scheduler reports it. A complete run exits 0 with no warning. |
| `runs.stop_after_refusal` | `true` | When on, the first refused search stops further searching and the run finishes with what it has. |
| `index.db_path` | not set | Where the idea-check index (one SQLite file) is written. The index stays off until this is set. |
| `index.library_dir` | not set | Folder of library pages, one markdown file per repo, that the index reads. |
| `index.radar_lists_dir` | not set | Folder of the radar's dated kept-list folders that the index reads. |
| `index.radar_state_dir` | not set | Folder of the radar's state files (its cache and discoveries results) that the index reads. |
| `index.catalog_path` | not set | The plugin catalogue JSON file that the index reads. |
| `index.note_paths` | no paths by default: see `config/settings.example.json` for the shape | Files, folders or glob patterns of idea notes that the index reads. Relative paths and `~` resolve from the settings file's folder, like every other path setting. |
| `meaning.enabled` | `false` | When on, the index build stores a meaning vector per repo and the idea check searches by meaning as well as by words. When off, the index holds no vectors and the idea check behaves exactly as before. |
| `meaning.socket` | not set: see `config/settings.example.json` | The Unix socket of the local embedding service that makes the vectors. Relative paths resolve from the settings file's folder. |
| `meaning.model` | not set | The embedding model's name, recorded in the index with every vector. A query from a different model or revision is refused rather than mixed; the index then needs a rebuild. |
| `meaning.revision` | not set | The embedding model's revision, recorded and compared with the query in the same way as the name. |
| `meaning.timeout` | `5` | Seconds allowed for one embedding call before the answer says meaning search is unavailable. |
| `phrases.enabled` | `false` | When on, the idea is first turned into up to ten short keywords and six phrases in one model call: the keywords cast wide (one to three words), the phrases cast at an angle (two to four), and GitHub searches every one of them instead of being sent the whole description. |
| `phrases.endpoint` | `"http://127.0.0.1:8091/v1/chat/completions"` | The local chat endpoint that makes the phrases, OpenAI-style, at temperature 0. When it cannot answer, the idea check uses its own words and says which it used. |
| `phrases.model` | `"auto"` | The model name sent to that endpoint. `"auto"` lets the local server pick its own. |
| `web.enabled` | `false` | When on, each search phrase is also sent to the local web search server as `site:github.com <phrase>`, and only repository pages become rows. When off, the lane is not used and writes nothing. |
| `web.url` | `"http://127.0.0.1:8088/mcp"` | The MCP server the web lane talks to, over streamable HTTP. |
| `web.token_env` | `"GITRADAR_WEB_TOKEN"` | The name of the environment variable that holds the server's token. Only the name is written here; the token is read at use and never stored. Without it the lane reports unavailable and makes no call. The example is a placeholder: the live settings name whatever variable the operator uses. |
| `web.timeout` | `8` | Seconds allowed for one request to that server. Eight, not fifteen: a hanging web call is the one thing that can push an answer past its minute. |
| `web.max_searches` | `5` | The most phrase searches the web lane may make in one check. |
| `web.limit` | `10` | Results asked of the server per search. |
| `ranking.pool` | `300` | How many rows the meaning pass ranks. The pool is the union of the index's candidates and every search's rows, ordered by the searches' votes first; this is the ceiling on what gets embedded. |
| `github.search_workers` | `8` | How many repository searches are asked at the same time. One search costs about four seconds of GitHub's time, so sixteen one after another spend the minute on eight of them; the answers are merged in the order the terms were written, so the votes do not depend on which call came back first. |
| `github.search_token_env` | `"GITRADAR_GITHUB_TOKEN"` | The name of the environment variable that holds the search-only token for repository searches. The token is read at use, sent on search calls and nothing else, and never written or printed. Without it the searches still run, anonymously, at ten calls a minute instead of thirty, and the lane reads `reduced` with the reason rather than `ok`. |
| `phrases.timeout` | `20` | Seconds allowed for one phrase call before the idea check falls back to its own words. It stays well inside the 55-second answer budget: a slow model must never be able to spend the whole answer. |

Words that describe your own projects belong in this file, not in the script: the defaults for the scoring words are short and generic.

## Output Format

### Files a run writes

Each run writes into two folders. `data/` keeps what carries over between runs. `output/<date>/` holds that day's reports and run records. In the names below, `<prefix>` is `gitradar` unless `output.file_prefix` changes it, and `<mode>` is `daily` or `weekly`.

| File | What it is |
|---|---|
| `data/cache.json`, `data/cache-stats.json` | Repos already seen (14-day TTL), and an advisory summary of them |
| `data/thresholds.json`, `data/metrics.json` | The tuned star threshold with its history, and one row per run |
| `data/discoveries-<mode>.json` | The run's full result, for example `discoveries-daily.json`. This is the file the commit pointer binds |
| `data/discoveries.json` | The same bytes, kept for older readers. Written only by a complete run |
| `output/<date>/<prefix>-<date>-<HHMM>.html` | The HTML report. Text from GitHub is escaped |
| `output/<date>/<prefix>-repos-<mode>.txt` | The plain-text repos list. `<prefix>-repos.txt` holds the same text from the first complete run of the day |
| `output/<date>/<prefix>-manifest-<mode>.json` | What the run produced and how it went |
| `output/<date>/<prefix>-commit-<mode>.json` | The commit pointer. Written last, and it binds the exact bytes of the files above |
| `output/<date>/<prefix>-attempt-<mode>.json` | Written instead of the four above when a run was partial. The last committed run is left untouched |

Anything that must be sure of its input should read through the commit pointer. `read_committed_discoveries()` in the script returns a run only if the pointer, the manifest and the result agree byte for byte, and returns nothing otherwise.

### Discoveries JSON (`data/discoveries-<mode>.json`)

```json
{
  "collected_at": "2026-06-19T14:06:08Z",
  "mode": "weekly",
  "stats": {
    "total_collected": 2112,
    "after_filter": 1972,
    "after_dedup": 1972,
    "scored": 1972,
    "noise": 140,
    "noise_rate_pct": 6.6,
    "signal_rate_pct": 93.4,
    "active_threshold": 75,
    "tuning_actions": ["HOLD: noise 6.6%, signal 93.4% — thresholds unchanged"],
    "collection_queries": 13,
    "acquisition_outcome": "ok",
    "partial": false,
    "cache_committed": true
  },
  "filter_reasons": {
    "awesome_list": 3,
    "non_code": 18,
    "name_noise": 1,
    "spam_name": 12,
    "dead_repo": 106
  },
  "tuning": {
    "actions": ["..."],
    "thresholds": {
      "star_threshold": 75,
      "noise_keywords": ["..."],
      "language_filters": ["HTML", "CSS", "Markdown"]
    }
  },
  "extra_stats": {
    "re_evaluated": 2112,
    "with_new_activity": 14,
    "new_finds": 0
  },
  "repos": [...]
}
```

Note: `stats` always present. `extra_stats` shape depends on mode:
- **Daily**: `{total, new_api, new_trending, refreshed}`
- **Weekly**: `{re_evaluated, with_new_activity, new_finds, total_in_scope}`

### Per-repo entry

```json
{
  "full_name": "owner/repo-name",
  "description": "Repo description",
  "stars": 420,
  "forks": 0,
  "language": "Python",
  "topics": ["topic1", "topic2"],
  "created_at": "2026-05-14T21:29:20Z",
  "pushed_at": "2026-05-14T21:29:26Z",
  "open_issues": 0,
  "license": "MIT",
  "html_url": "https://github.com/owner/repo-name",
  "source": "api",
  "score": 68.3,
  "classification": "EXTRACT",
  "why": "On-mission repo: worth extracting concepts or patterns."
}
```

## Integration with AI Agent Systems

GitRadar works with any AI agent framework that can consume JSON and execute cron jobs:

### Hermes Agent / Other Frameworks

1. Copy `scripts/gitradar-discover.py` to your scripts directory
2. Configure a cron job running daily (`--mode daily`) + weekly (`--mode weekly`)
3. Consume `data/discoveries.json` — use the `classification` and `score` fields to prioritise

The `mode` field in the output tells you whether it was a daily or weekly run, so downstream processors can interpret `extra_stats` accordingly.

## Self-Tuning Explained

GitRadar learns from its own performance to keep the signal clean. After each run it looks at the recent runs and moves the star threshold by one step (25). The rules are checked in this order, and the first one that applies wins:

1. **Noise at least 40% for 3 runs in a row** → raise the threshold by 25.
2. **Signal below 10% for 5 runs in a row** → raise the threshold by 25.
3. **Signal at least 60% for 3 runs in a row** → lower the threshold by 25.
4. **Noise below 20% for 3 runs in a row** → lower the threshold by 25.
5. **Otherwise** → hold.

The threshold stays between 25 and 500. When a rule wants to move it past either end, the log says `AT LIMIT` and the threshold is unchanged; it never reports a move that did not happen.

A run whose GitHub search failed (no token, an expired token, a refused or rate-limited request, a timeout) is not counted as an observation: it is logged as `SKIP` and the threshold is left alone, and earlier failed runs are ignored when deciding.

The threshold also sets how strict the searches are: each query asks for at least three quarters of the threshold in stars, and never less than the minimum written into its own template.

All tuning decisions are logged in the discovery output and saved to `thresholds.json` for inspection (the last 30 are kept).

Default threshold: 75. Range: 25-500.

## Idea Check Index

`scripts/gitradar-index.py` keeps a local search index over everything the radar family knows: library pages, kept lists, radar state, the plugin catalogue and idea notes. It is off until `index.db_path` is set in the settings file.

```bash
python3 scripts/gitradar-index.py build --settings config/settings.example.json
python3 scripts/gitradar-index.py refresh --settings config/settings.example.json
python3 scripts/gitradar-index.py search "session replay" --settings config/settings.example.json
python3 scripts/gitradar-index.py idea-check "a local memory store for agents" --settings config/settings.example.json
python3 scripts/gitradar-index.py mark acme/tool useful --note "the proxy we wanted" --settings config/settings.example.json
python3 scripts/gitradar-index.py marks --settings config/settings.example.json
```

- **build** rebuilds the whole index from the configured sources. The same inputs always give the same file, and the new file replaces the old one atomically. A source that is missing or unreadable is reported as a warning and skipped; the build still finishes.
- **refresh** brings an existing index up to date without re-embedding what did not change: it reads the sources as a build does, compares each row's fingerprint with the one the index stored, and touches only the rows that differ (new, changed, gone). The work happens in a copy beside the index, which replaces it only if everything succeeded, so a failed refresh leaves the last good index exactly as it was and says so. One writer at a time: a `.lock` file beside the index means a second build or refresh is refused (exit 3) rather than racing. A change of embedding model or revision re-embeds every row. The daily wiring: run it once a day after the radar's own daily run, in the same step that reads the radar output — nothing else has to know about it.
- **search** ranks matches with SQLite FTS5. A repo whose name holds the words ranks above one that only mentions them, and notes are returned alongside repos. `-n N` limits the results (10).
- **idea-check** answers for one idea, every item linked: what exists and is live, what is dead (gone, archived, or quiet 90+ days), what was **not checked** (a lookup that failed says nothing about the repo, so it is its own list and out of every count), what we already hold, and the evidence for the gap. A repo that has moved is judged where it is now - archived, quiet or active - with "renamed from X to Y" as detail. The live search is the idea as typed, with no date window, capped at five searches per check; inside the radar's busy windows it is skipped and the answer says so, and `--wait` waits for the window to end instead. Each search's outcome is reported - `ok`, `partial`, `refused` or `failed` with the reason - so an outage can never read as evidence for a gap. A live hit is matched to the index by the recorder's lower-case key, so a repo we hold shows under "already ours" and is looked up once. Every lane that runs says what it did: `- github: empty - 5 searches, 0 rows`, `- phrases: ok (5 phrases from the local model)`, `- meaning: empty`. A lane that answered and added no rows reads `empty`, never `ok`, and the phrase model that cannot answer is a lane of its own reading `unavailable` with its reason, so a fallback to the idea's own words is never silent. The live search takes one call per term - every keyword and every phrase - a hundred rows a call, on GitHub's default fields (names and descriptions) and in GitHub's own relevance order, not a star sort, so a small or new repository is not buried under popular ones that share the words. The pace follows the credential: thirty calls a minute with a search token, ten without, and the searches stop when the window closes instead of running past the minute. Every answer reports where its seconds went (`budget.phases`). `--json` gives the same answer as JSON.

Ranking is two orders, weighted, not a rerank of one. Every search's own result list is a vote, and the index's candidates are another; the union, three hundred rows at most (`ranking.pool`), is embedded as each row's name, description and topics - never its star count - and ordered by how close it sits to the idea. The final score is 0.7 of that meaning and 0.3 of the votes: what the idea means leads, what several searches agreed on breaks the near-ties. A plain reciprocal-rank fusion of two full orders cannot reorder them at all - any swap scores the same - so the two are weighted. When the socket is down the order is the votes alone and the ranking lane says `unavailable` with the reason. The cross-encoder that used to rerank the top hundred is gone: it read name and description as one line and cost a socket round trip per batch for a score the meaning pass already gives.
- **mark** records what a repo was worth: `useful`, `not-useful` (recorded as irrelevant) or `tried`, through the radar's outcome recorder, so marks and its other outcomes live in one file. `--note` keeps a line of why. Marking needs no index.
- **marks** lists the marks newest first with the recorder's summary; `--state` filters and `--json` gives the same data machine-readable.

One record per repo, keyed by the lower-cased owner/name: description, topics, stars, language, first and last seen, the sources that know it, and its library pages. Duplicate pages fold into one record listing every page. Each idea note is one record, searchable side by side. The index is built from local files only: no network calls and no model calls.

## Requirements

- Python 3.11 or newer. The tests run on 3.11 and 3.14; older versions have not been tried
- GitHub CLI (`gh`) authenticated with `repo` scope, or a `GITHUB_TOKEN`/`GH_TOKEN` environment variable
- Internet access to GitHub API + github.com (for trending scrape)

No Python packages required — uses only standard library.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Changes since the community edition

This release joins the community script and the one used in production into a single codebase. Here is what you would notice.

- **A refused search no longer stops the run.** Until stopping returns in a later release, a refused search (a rate limit, say) does not end the run: every remaining query is still tried, the refusal is recorded, and the run is marked partial.
- **Settings file.** `--settings PATH` reads one JSON file; a mistake in it stops the run before any request or write (see Settings).
- **`DRY_RUN=1`** is honoured by the script and the weekly wrapper: one line, then stop.
- **Reports.** Each run writes an HTML report and a repos list into `output/<date>/`, a per-mode copy of the result, and a fuller manifest and commit pointer. `data/discoveries.json` is now a compatibility copy, written only by a complete run, and the reader follows the pointer to the per-mode file.
- **What a run prints** is still the plain report. `output.stdout_format: "chat"` prints the short post instead, and `output.attach_tag` sets a chat tool's attachment tag for its last line.
- **Fewer very small topic repos.** Every search now asks for at least three quarters of the star threshold. At the default of 75, topic searches ask for 56 stars where they asked for 5 to 20, and language searches ask for 56 where they asked for 75.
- **Self-tuning rules changed** (see Self-Tuning Explained): good signal alone, or low noise alone, now lowers the threshold; very low signal raises it by one step, not two; the log says RAISE, LOWER, HOLD or AT LIMIT; the history keeps 30 entries.
- **Trending lookups are capped** by `trending.enrich_limit` (default 5; they were unlimited). A repo not looked up is shown with unknown stars and is never treated as dead.
- **Scoring.** The built-in keyword scorer used to crash; it works now, and `scoring.engine` chooses between it and the stack scorer. Its words, weights, bands and reasons are settings.
- **Failed searches are labelled** by kind (no token, forbidden, rate limited, timeout, error), and a run that had any failure is never used to tune the threshold.
- **Cache.** A save says whether it committed, and `data/cache-stats.json` keeps an advisory summary. The plain report's "Cached active" line became "Tracked in cache".
- **Optional model-written "why" line** on the top picks: off unless `enrich.base_url`, `enrich.model` and `enrich.api_key_env` are all set.
- **Weekly wrapper** stops on errors, honours `DRY_RUN`, and passes extra arguments on. The cron example named a script that does not exist; it now names the right one.
- **Idea check index** (new): `scripts/gitradar-index.py` builds a local full-text index over library pages, kept lists, radar state, the plugin catalogue and idea notes, and searches repos and notes side by side. See Idea Check Index.

## v4.1 Changelog

- **Dual-mode**: `--mode daily` (default) + `--mode weekly` (full re-evaluation)
- **pushed_at tracking**: Cache stores first_seen, last_pushed, last_checked per repo
- **Weekly re-evaluation**: Compares current pushed_at against cached version — detects repos with fresh activity
- **Trending as primary source**: Scrapes both daily AND weekly trending pages
- **4 new query templates**: react-native, flutter, voice-assistant, sports-prediction
- **Rate limiting**: Proper GitHub Search API 30 req/min throttle with timestamp tracking
- **Lowered default threshold**: star_threshold = 75 (was 100) based on 93%+ signal rates
- **Cache stats**: Output shows cache totals even when 0 new repos found
- **Better output**: Mode-aware human-readable summary to stdout

## License

MIT License — feel free to fork, modify, and deploy.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Commit your changes
4. Push to the branch
5. Open a pull request

Please ensure any changes maintain the deterministic nature of the discovery script and keep it self-contained (stdlib only).

## Related Projects

- [Hermes Agent](https://github.com/NousResearch/hermes-agent) — The AI agent framework that originally used GitRadar
