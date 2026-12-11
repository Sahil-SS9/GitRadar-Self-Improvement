# GitRadar

GitRadar finds GitHub repositories worth your time, keeps what you learn about them, and answers one question about any idea you have: *does this already exist, and is anyone asking for it?*

It runs on your own machine from cron, with the Python standard library only. Its outputs are plain files: JSON, Markdown and SQLite. GitRadar Studio, a local web page, puts all of it in one place: today's finds, your marks, your ideas, the library and the settings.

## What It Does

| Part | Script | What it does |
|---|---|---|
| Daily and weekly radar | `scripts/gitradar-discover.py` | Searches GitHub (search API, trending, the plugin catalogue and extra lanes), filters noise, scores and labels each repo, self-tunes its star threshold, and writes a report, a repo list and a JSON result for each run. |
| Weekly wrapper | `scripts/gitradar-weekly.sh` | Runs the weekly re-evaluation of everything in the cache. |
| Idea check index | `scripts/gitradar-index.py` | Keeps a local SQLite index of every repo and note the radar family knows, refreshes it daily, and runs the **idea check**: for one idea, what exists, what is dead, what was not checked and what you already hold. Also records your **marks**. |
| Meaning and phrases | `scripts/gitradar-meaning.py` | Two small local-model adapters: an embedding service that ranks by meaning, and a chat model that turns an idea into the short phrases authors use. |
| Extra idea-check lanes | `scripts/gitradar-registries.py`, `scripts/gitradar-web.py`, `scripts/gitradar-judge.py` | Hacker News, crates.io and npm; a local web search service; a decision model that reorders the top rows by whether each already builds the idea. All off by default. |
| Who is asking | `scripts/gitradar-demand.py` | Recent GitHub issues, discussions and Hacker News posts asking for an idea, with the people counted. |
| Learning from marks | `scripts/gitradar-learn.py` | Bounded, versioned, reversible reordering learned from your own marks. Off until there are enough of them. |
| Library clean-up | `scripts/gitradar-library.py` | Planned, approved, reversible batches over a library of repo pages: headers, tags, merging duplicates. |
| GitRadar Studio | `scripts/gitradar-studio.py` | The local page over all of the above, on 127.0.0.1. Hosted in Hermes Desktop by `studio/desktop/plugin.js`. |
| Proof tools | `scripts/gitradar-replay.py`, `scripts/gitradar-score.py`, `scripts/upstream-monitor.py` | Record and replay a run's outside calls offline; the standalone stack scorer; a weekly check on seeded repos. |

## How It Works

```mermaid
flowchart LR
  subgraph outside["Outside the machine"]
    GH["GitHub<br/>search, trending, API"]
    HN["Hacker News, crates.io, npm"]
    JD["Decision model host<br/>(judge, optional)"]
  end

  subgraph schedule["Scheduled (cron)"]
    D["gitradar-discover.py<br/>daily and weekly radar"]
    R["gitradar-index.py refresh<br/>after each daily run"]
    W["Weekly exam<br/>idea check on known answers"]
  end

  subgraph files["Files on disk"]
    RUN[("Run folders<br/>report, repo list, manifest")]
    DATA[("Data folder<br/>discoveries, cache, thresholds,<br/>marks (outcomes.json)")]
    LIB[("Library<br/>one Markdown page per repo")]
    IDX[("Idea index<br/>SQLite FTS5 + vectors")]
    DEM[("Demand store<br/>SQLite")]
    IDEAS[("Idea briefs<br/>Markdown")]
    ST[("Studio file<br/>your arrangement")]
    SET[("Settings files")]
  end

  subgraph local["Local services"]
    EMB["Embedding model<br/>(Unix socket)"]
    LLM["Chat model<br/>(phrases)"]
    AG["Your agent<br/>(Hermes API)"]
  end

  subgraph studio["GitRadar Studio, 127.0.0.1:8823"]
    SV["gitradar-studio.py<br/>server + JSON API"]
    PG["The page<br/>(browser or Hermes Desktop)"]
  end

  GH --> D --> RUN & DATA
  RUN --> LIB
  RUN & DATA & LIB & IDEAS --> R --> IDX
  IC["Idea check<br/>gitradar-index.py idea-check"]
  IDX --> IC
  GH --> IC
  HN -.-> IC
  JD -.-> IC
  EMB --> IC
  LLM --> IC
  IC --> DEM
  GH --> DEM
  W --> IC

  PG <--> SV
  SV -->|reads live| RUN & DATA & LIB & IDEAS & SET
  SV -->|marks| DATA
  SV -->|runs| IC
  SV -->|merges via gitradar-library.py| LIB
  SV -->|new briefs| IDEAS
  SV -->|checked, backed-up edits| SET
  SV <--> ST
  SV -->|questions, build tasks| AG
```

Dotted lines are lanes that are off by default. Everything inside the machine stays there; what leaves is listed under *What leaves the machine* below.

### A day with GitRadar

1. **Morning run.** Cron starts `gitradar-discover.py`. It searches GitHub inside a capped budget, filters and scores what it finds, and writes the run folder: an HTML report, a repo list and a manifest. A refused search is recorded and the run is marked partial, never silently cut short.
2. **Library and index.** A librarian (your agent, or any process) adds the morning's finds to the library as Markdown pages. Then `gitradar-index.py refresh` brings the idea index up to date, touching only rows that changed and keeping the last good index if a source has gone missing.
3. **You work through the finds** in GitRadar Studio: open a find, read why it was picked, and mark it useful, tried, not for me or already known. Each mark goes through the radar's own outcome recorder, the same file the `mark` command writes.
4. **You check an idea.** The idea check searches the index, GitHub (and any lanes you switched on), ranks by meaning and by how many searches agreed, and answers in under a minute: what exists, what is dead, what was not checked, and who is asking for it. In the Studio, that answer becomes the idea's evidence and map.
5. **Weekly.** The weekly run re-evaluates the cache, and the weekly exam runs the idea check on ideas whose answers are known. Its score is shown in the Studio as the weekly score.
6. **Learning.** Once there are enough of your marks, the learning step can reorder what the idea check shows. It stays off until then, and every learned version can be rolled back.

### Where everything lives

| What | Where it is set | Written by |
|---|---|---|
| Run folders (report, repo list, manifest) | `paths.output_dir` | the radar |
| Discoveries, cache, thresholds, marks (`outcomes.json`) | `paths.data_dir` | the radar, `mark`, the Studio |
| Library pages | `index.library_dir` | your librarian; `gitradar-library.py` for clean-ups and merges |
| Idea index | `index.db_path` | `gitradar-index.py build` / `refresh` |
| Demand store | `demand.db_path` | `gitradar-demand.py`, the idea check |
| Idea briefs | `studio.ideas_dir` | you; "New idea" in the Studio |
| Studio file (order, statuses, steps, notes, collections) | `studio.state_path` | the Studio |
| Settings | `--settings PATH` (and `studio.radar_settings_path`) | you; the Studio's switches, with a backup each time |

### What leaves the machine

- **GitHub** sees the searches and API lookups, with your token.
- **Hacker News, crates.io and npm** see the idea's search terms, only if `registries.enabled` is on. No credential is sent.
- **The judge's host** sees the idea and the top repos' names and descriptions, only if `judge.enabled` is on.
- **A notes model** sees the find summaries sent to it, only if `enrich.*` is set.
- Nothing else. The index, the embedding and phrase models, your marks, your ideas and the Studio stay on the machine, and the Studio only answers on 127.0.0.1.

## Quick Start

```bash
# Clone the repository
git clone https://github.com/Sahil-SS9/GitRadar-Self-Improvement.git
cd GitRadar-Self-Improvement

# Ensure you're authenticated to GitHub
gh auth login
# Or provide a token directly
export GITHUB_TOKEN=<your-token>

# Use a settings file (optional but recommended): copy config/settings.example.json, edit it, then
python3 scripts/gitradar-discover.py --settings config/settings.json

# Run daily discovery (new finds, dedup'd against cache)
python3 scripts/gitradar-discover.py

# Run weekly re-evaluation (full cache scan with pushed_at tracking)
python3 scripts/gitradar-discover.py --mode weekly
# Or use the convenience wrapper
bash scripts/gitradar-weekly.sh

# Check that nothing runs: DRY_RUN=1 prints one line and stops before any request or write
DRY_RUN=1 python3 scripts/gitradar-discover.py

# Build the idea index, then check an idea
python3 scripts/gitradar-index.py build --settings config/settings.json
python3 scripts/gitradar-index.py idea-check "a local memory store for agents" --settings config/settings.json

# Open GitRadar Studio on http://127.0.0.1:8823/
python3 scripts/gitradar-studio.py serve --settings config/settings.json

# View the raw results
cat data/discoveries.json
```

### Scheduled Usage

Set up two cron jobs for best coverage, and refresh the index after the daily run:

```cron
# Daily new-find scan, then the index refresh
30 4 * * * cd /path/to/GitRadar && python3 scripts/gitradar-discover.py --settings config/settings.json && python3 scripts/gitradar-index.py refresh --settings config/settings.json

# Weekly full re-evaluation (Mondays)
0 6 * * 1 cd /path/to/GitRadar && bash scripts/gitradar-weekly.sh --settings config/settings.json
```

GitRadar Studio is a small server you start when you want it (`scripts/gitradar-studio.py serve`), or run under your own service manager.

## The Radar

The radar runs in two modes.

### Daily mode (default, `--mode daily`)

Runs as a lightweight new-find scan:

1. **Collection**: Queries GitHub Search API with 13 query templates (language + topic-specific), deduplicates against cache (14-day TTL). Scrapes GitHub Trending (daily + weekly pages) as a primary source alongside API queries.
2. **Rate Limiting**: Proper 30 req/min throttle via `wait_for_rate_limit()` — no ad-hoc sleeps.
3. **Filtering**: Applies rule-based noise filters (awesome lists, tutorials, dead repos, non-code, spam patterns).
4. **Self-Tuning**: Analyzes recent signal quality and moves the star threshold one step at a time (raised on high noise or very low signal, lowered on good signal or low noise).
5. **Output**: `data/discoveries.json` with full stats + a human-readable summary to stdout.

### Weekly mode (`--mode weekly`)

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
| `phrases.enabled` | `false` | When on, one model call rewrites the idea as a user who knows no project names would need it searched: the kind of project in an author's words (an MCP server, an agent skill, a CLI, a browser extension, a self-hosted app) joined to the idea's concrete subjects, as up to eight queries of three to five words, never a lone word (no brand names, no filler such as tool or app). GitHub searches every one of them instead of being sent the whole description. |
| `phrases.endpoint` | `"http://127.0.0.1:8091/v1/chat/completions"` | The local chat endpoint that makes the phrases, OpenAI-style, at temperature 0. When it cannot answer, the idea check uses its own words and says which it used. |
| `phrases.model` | `"auto"` | The model name sent to that endpoint. `"auto"` lets the local server pick its own. |
| `web.enabled` | `false` | When on, each search phrase is also sent to the local web search server as `site:github.com <phrase>`, and only repository pages become rows. When off, the lane is not used and writes nothing. |
| `web.url` | `"http://127.0.0.1:8088/mcp"` | The MCP server the web lane talks to, over streamable HTTP. |
| `web.token_env` | `"GITRADAR_WEB_TOKEN"` | The name of the environment variable that holds the server's token. Only the name is written here; the token is read at use and never stored. Without it the lane reports unavailable and makes no call. The example is a placeholder: the live settings name whatever variable the operator uses. |
| `web.timeout` | `8` | Seconds allowed for one request to that server. Eight, not fifteen: a hanging web call is the one thing that can push an answer past its minute. |
| `web.max_searches` | `5` | The most phrase searches the web lane may make in one check. |
| `web.limit` | `10` | Results asked of the server per search. |
| `registries.enabled` | `false` | When on, the idea check also asks Hacker News, crates.io and npm with the same terms it sends GitHub, at the same time as the GitHub searches, and keeps the GitHub repositories they link to. Many small projects are posted there before GitHub's search ranks them. No credential is sent; each call names the tool in its User-Agent. When off, nothing is asked and the lane reads `off`. |
| `registries.sources` | `"hackernews, crates"` | Which services the lane asks, comma-separated: `hackernews`, `crates`, `npm`. npm is supported but not on by default: on the test set it reached no answer the other two missed, and it refuses fast clients. An unknown name is refused when the check starts rather than skipped. |
| `registries.max_searches` | `16` | The most terms sent to each service in one check. |
| `registries.timeout` | `6` | Seconds allowed for one request to one service. crates.io is also held to one request a second, its published limit for automated clients; a request whose turn would come after its time is not sent and is reported as stopped. |
| `registries.limit` | `30` | Results asked of each service per term (at most 50). |
| `judge.enabled` | `false` | When on, a decision model is asked, for each of the top rows, whether the repo already builds the idea, and those rows are reordered by its answer. It finds the repo that is the product among the ones that only share its words. The idea's text and each judged repo's name, description and topics are sent to the judge's host, so leave it off for ideas you want to keep private. When off, nothing is sent and the lane reads `off`. |
| `judge.url` | `"https://ollama.com/v1/systemone"` | Where the judge is asked, in the "systemone" request shape (a state, a question, a probability back). Ollama Cloud serves Clef there; any service with the same shape works. |
| `judge.model` | `"clef:27b"` | The decision model's name at that address. |
| `judge.token_env` | `"GITRADAR_JUDGE_TOKEN"` | The name of the environment variable that holds the judge's token. Only the name is written here; the token is read at use, sent only to `judge.url`, and never followed through a redirect. Without it the lane reads `unavailable` and the order is unchanged. |
| `judge.top` | `80` | How many of the top rows are judged. Rows below keep their place. |
| `judge.workers` | `8` | How many batches are asked at the same time. The judge stops starting new batches once its share of the answer's time is used, and says how many rows it judged. |
| `judge.batch` | `5` | How many repos go into one question to the judge. The host answers about three requests a second, so eighty single questions take about twenty-five seconds and sixteen batches of five about six. Batches of five ranked as well as single questions on the test set; batches of ten did slightly worse. |
| `judge.timeout` | `10` | Seconds allowed for one question. |
| `registries.workers` | `4` | How many terms are asked at the same time. Each term asks every named service at once. |
| `ranking.pool` | `300` | How many rows the meaning pass ranks. The pool is the union of the index's candidates and every search's rows, ordered by the searches' votes first; this is the ceiling on what gets embedded. |
| `github.search_workers` | `8` | How many repository searches are asked at the same time. One search costs about four seconds of GitHub's time, so sixteen one after another spend the minute on eight of them; the answers are merged in the order the terms were written, so the votes do not depend on which call came back first. |
| `github.search_token_env` | `"GITRADAR_GITHUB_TOKEN"` | The name of the environment variable that holds the search-only token for repository searches. The token is read at use, sent on search calls and nothing else, and never written or printed. Without it the searches still run, anonymously, at ten calls a minute instead of thirty, and the lane reads `reduced` with the reason rather than `ok`. |
| `github.scoped_searches` | `0` | How many of the first search terms are asked a second time, limited to small, recently pushed repos (`stars:0..N pushed:>DATE`). A plain best-match search puts a two-star repo that is exactly the idea below a hundred popular repos that share its words; asking again within the small-and-recent population brings it to the surface. `0` (the default) leaves it off; `3` is the measured setting. Only GitHub receives these terms. |
| `github.scoped_max_stars` | `200` | The star ceiling for those scoped searches. |
| `github.scoped_months` | `18` | How far back a scoped search looks for the last push, counted back from today. |
| `phrases.timeout` | `20` | Seconds allowed for one phrase call before the idea check falls back to its own words. It stays well inside the 55-second answer budget: a slow model must never be able to spend the whole answer. |
| `demand.db_path` | not set | Where the demand evidence (one SQLite file: what people asked for, its coverage and the day's budget) is written. The demand sources stay off until this is set. |
| `demand.window_days` | `365` | How far back a demand search looks. Fixed: any value other than 365 is refused by name. A row dated before the window is dropped, and the count of rows dropped is reported. |
| `demand.requests.per_phrase` | `2` | The most requests one phrase may spend in one source, counted before each request. Two allows one retry when an answer never arrives. |
| `demand.requests.per_check` | `6` | The most requests one check may spend per source, counted before each request. |
| `demand.requests.per_day` | `40` | The most requests a day may spend across every demand check, held in the evidence file so two checks cannot both spend the last one. `0` means no cap. |
| `demand.requests.hn_per_day` | `40` | The same cap for Hacker News, kept in its own pool so a busy GitHub day cannot use it up. `0` means no cap. |
| `demand.radar_shares_budget` | `false` | Off: the radar writes nothing to the demand file. On: the radar notes each GitHub search it makes there, and a demand check counts them against the same `per_day` cap, so a heavy check day cannot starve the scheduled run. The radar itself is never held back. |
| `studio.ideas_dir` | not set | Folder of idea briefs, one Markdown file per idea, that GitRadar Studio shows on its Ideas page. Not set: the page has no ideas until you create one. |
| `studio.state_path` | not set: `studio-state.json` in `paths.data_dir` | The studio's own private file (mode 600): idea order and status, steps, notes, collections, saved searches, idea-check results and the page's preferences. Marks are never kept here; they go through the outcome recorder like `mark`. |
| `studio.score_path` | not set | Where the weekly score comes from: the folder the weekly exam writes `exam-YYYYMMDD.log` files into (each log's `IDEAS` line is one week), or a JSON file with `found`, `out_of`, `bar` and optional `source` and `history`. Not set: the score shows as unknown. |
| `studio.hide_words` | `[]`: see `config/settings.example.json` | Names the studio keeps out of the reasons it shows, matched whatever their capitals: a sentence that contains one is dropped. For internal names that appear in library pages. |
| `studio.radar_settings_path` | not set | The daily radar's own settings file. Named: the studio shows its interests and sources from it, and its switches change it (only keys the file already holds, checked by the settings loader, with a backup each time; the last 10 are kept). Not set: they show this file's values and cannot be switched. |
| `studio.agent_url` | not set | Address of your own agent's OpenAI-style chat endpoint on this machine (for example a Hermes API server). Ask agent and "Send to build" use it. Only a loopback address is ever used. Not set: the agent panel says it is not set up. |
| `studio.agent_key_env` | not set | Name of the environment variable that holds the agent's key. The key itself is never written in a settings file. |
| `studio.agent_model` | `"hermes-agent"` | The model name sent to the agent endpoint. |
| `studio.agent_timeout` | `150` | Seconds to wait for the agent's answer. |
| `studio.port` | `8823` | The loopback port `gitradar-studio.py serve` listens on when `--port` is not given. |
| `learning.enabled` | `false` | Off: the idea check never reads the learning script and the order is the text ranking, byte for byte. On: if a learned version has been activated the idea check applies it; with none active nothing changes. |
| `learning.record_impressions` | `false` | Off: nothing is recorded. On: each idea check appends what it showed (the idea, the repos and their order) to a private local file, so a later mark can be tested against the list it came from. |
| `learning.min_marks` | `100` | How many real, usable marks learning needs before it will train at all. Below it, training refuses and says how many more are needed. Values under 50 are refused. |
| `demand.sources.github_issues` | `false` | Switches on GitHub issues as a demand source: who opened an issue asking for this, with a dated link. |
| `demand.sources.github_discussions` | `false` | Switches on GitHub discussions as a demand source. Needs a login that may search discussions; if it may not, the source reports `not permitted` and stays off. |
| `demand.sources.hacker_news` | `false` | Switches on Hacker News (stories and comments, through Algolia) as a demand source: one search per phrase, first page of 20, inside the 365-day window. No login is sent to it. |

With `demand.db_path` set and at least one demand source on, `idea-check` ends with a **Who's asking** section (and a `whos_asking` key in `--json`): per source its honest state (ok, partial, refused, failed), the dated, linked posts it holds for the idea's phrases (ten shown, the rest counted), and the distinct people across sources. A name on two sources counts as two people. Inside a radar quiet window the section says it was skipped; a demand failure is shown in the answer and never changes what the idea check found. With everything off the answer is byte for byte what it was.

`scripts/gitradar-demand.py report [--days N] [--json]` answers T1, "does each source earn its place", from what the demand file already holds and your own useful marks (`source` `idea-check`, state `useful`, inside the last 28 days by default). A source's useful finds are marked repos its stored posts name; a find counts for the source only if no other source made it and the idea index says the radar did not already know it (the catalogue alone does not count as the radar knowing). A source is judged only after at least 5 searches and 3 useful marks, and never on its silence: if it refused or failed at least as often as it answered, the verdict is "not answering". Otherwise it either earns its place or is switched off in the plan. The report reads only: it asks nothing, writes nothing and opens the demand file read-only.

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
- **refresh** brings an existing index up to date without re-embedding what did not change: it reads the sources as a build does, compares each row's fingerprint with the one the index stored, and touches only the rows that differ (new, changed, gone). The work happens in a copy beside the index, which replaces it only if everything succeeded, so a failed refresh leaves the last good index exactly as it was and says so. One writer at a time: a `.lock` file beside the index means a second build or refresh is refused (exit 3) rather than racing. A change of embedding model or revision re-embeds every row. Because it runs unattended, it refuses (exit 2, last good index kept) when a source set in the settings no longer exists, or when it would remove more than 5% of the index (and more than 50 repos) in one go, which is far more often a missing source than a real change; if the removal is real, run it once with `--allow-shrink`. The daily wiring: run it once a day after the radar's own daily run, in the same step that reads the radar output — nothing else has to know about it.
- **search** ranks matches with SQLite FTS5. A repo whose name holds the words ranks above one that only mentions them, and notes are returned alongside repos. `-n N` limits the results (10).
- **idea-check** answers for one idea, every item linked: what exists and is live, what is dead (gone, archived, or quiet 90+ days), what was **not checked** (a lookup that failed says nothing about the repo, so it is its own list and out of every count), what we already hold, and the evidence for the gap. A repo that has moved is judged where it is now - archived, quiet or active - with "renamed from X to Y" as detail. The live search is the idea as typed, with no date window, capped at five searches per check; inside the radar's busy windows it is skipped and the answer says so, and `--wait` waits for the window to end instead. Each search's outcome is reported - `ok`, `partial`, `refused` or `failed` with the reason - so an outage can never read as evidence for a gap. A live hit is matched to the index by the recorder's lower-case key, so a repo we hold shows under "already ours" and is looked up once. Every lane that runs says what it did: `- github: empty - 5 searches, 0 rows`, `- phrases: ok (5 phrases from the local model)`, `- meaning: empty`. A lane that answered and added no rows reads `empty`, never `ok`, and the phrase model that cannot answer is a lane of its own reading `unavailable` with its reason, so a fallback to the idea's own words is never silent. The live search takes one call per term - every keyword and every phrase - a hundred rows a call, on GitHub's default fields (names and descriptions) and in GitHub's own relevance order, not a star sort, so a small or new repository is not buried under popular ones that share the words. The pace follows the credential: thirty calls a minute with a search token, ten without, and the searches stop when the window closes instead of running past the minute. Every answer reports where its seconds went: `budget.phases` breaks the time down and its `total` is the whole answer, end to end; `budget.elapsed` is only the search window, the part the search deadline governs. `--json` gives the same answer as JSON.

  **Treat the idea check as a first look, not a verdict.** On a sealed exam of 29 plain-English ideas, each with two or three known existing projects, it showed one of them in its top 20 for 8 of the 29 ideas, every answer inside a minute. An empty or thin answer is not evidence that nothing exists. Marks (`mark`) are how it improves: once enough real marks exist, the learning step (`scripts/gitradar-learn.py`) can reorder what it shows.

Ranking is two orders, weighted, not a rerank of one. Every search's own result list is a vote, and the index's candidates are another; the union, three hundred rows at most (`ranking.pool`), is embedded as each row's name, description and topics - never its star count - and ordered by how close it sits to the idea. The final score is 0.7 of that meaning and 0.3 of the votes: what the idea means leads, what several searches agreed on breaks the near-ties. A plain reciprocal-rank fusion of two full orders cannot reorder them at all - any swap scores the same - so the two are weighted. When the socket is down the order is the votes alone and the ranking lane says `unavailable` with the reason. The cross-encoder that used to rerank the top hundred is gone: it read name and description as one line and cost a socket round trip per batch for a score the meaning pass already gives.
- **mark** records what a repo was worth: `useful`, `not-useful` (recorded as irrelevant) or `tried`, through the radar's outcome recorder, so marks and its other outcomes live in one file. `--note` keeps a line of why. Marking needs no index.
- **marks** lists the marks newest first with the recorder's summary; `--state` filters and `--json` gives the same data machine-readable.

## Who Is Asking

`scripts/gitradar-demand.py` answers the other question: not what exists, but who has recently asked for it. For an idea it searches the demand sources inside a window, and records each answer with a dated link, the person and a count of distinct people. It is off until `demand.db_path` is set and a source is switched on.

```bash
python3 scripts/gitradar-demand.py check --idea "a local memory store for agents" --settings config/settings.example.json
```

- **check** searches every enabled source once per phrase, inside the per-phrase, per-check and per-day budgets, and prints one line per source.
- Every answer is typed: `ok`, `partial` (some rows were unreadable), `refused` (the login may not, or the quota is spent) or `failed` (no answer, or not the answer it claimed to be). A refused or failed source never reads as "nobody is asking": the last good evidence stays, marked stale, with the time it was fetched and the time of the failed attempt.
- What each type means in practice: 401, 403 and 429 (and GraphQL's own quota and permission errors) are `refused`, with the reason `unauthorized`, `permission_denied`, `not_permitted` or `rate_limited`; a 5xx, any other HTTP error, a timeout or a dropped connection is `failed` (`server_error`, `http_error`, `timeout`, `unreachable`); a page GitHub marks `incomplete_results` is `partial`. Any of these exits non-zero. A refused or failed fetch records no fetch time and no rows.
- A source with several phrases gets one honest state: if some phrases answered and some did not it is `partial (some_phrases_failed)` and the failed phrases are named; if the day's budget stopped it before any phrase ran it is `refused (budget_spent)`, never "no matches".
- Every request is reserved against the budget before it is made, and a retry is a request. A check counts only the posts its own phrases found, never another idea's.
- The search window is the one fixed `created:>` date and nothing else: the radar's `pushed:` and `created:` windows are never applied, and any `word:value` typed into the idea is turned into plain words so it cannot overrule the window.
- A discussion search needs a login that may search discussions. When it may not, the source says `not permitted` and stays off; nothing is worked around.
- The evidence keeps one record per text: the same words from two sources are one record with both links, and people are counted once.

One record per repo, keyed by the lower-cased owner/name: description, topics, stars, language, first and last seen, the sources that know it, and its library pages. Duplicate pages fold into one record listing every page. Each idea note is one record, searchable side by side. The index is built from local files only: no network calls and no model calls.

## GitRadar Studio

One local page for working through GitRadar: today's finds, your ideas, the library, interests and the run history.

```bash
python3 scripts/gitradar-studio.py serve --settings config/settings.json      # http://127.0.0.1:8823/
python3 scripts/gitradar-studio.py data --settings config/settings.json       # the page's data as JSON
```

- **Live, not a copy.** Every page load reads the latest daily run, the run folders, the library pages (`index.library_dir`), the idea briefs (`studio.ideas_dir`) and the settings. A value that is not there shows as unknown, never as zero.
- **Marks are real.** Marking a find (keys 1 to 4: useful, tried, not for me, already known) writes through the same outcome recorder as `mark`, with source `studio`. Undo takes the record back; changing a mark takes back the old one.
- **Idea checks are real.** Running a check runs `gitradar-index.py idea-check` in the background with the same settings; its answer becomes the idea's evidence and the latest check. One check runs at a time.
- **Settings are real.** Interests (strong and light) and the radar's optional sources change the daily radar's settings file (`studio.radar_settings_path`); the "people asking" sources and "remember what idea checks showed" change the studio's own settings file. Every change is checked by the settings loader before it is written, a backup is kept, and undo writes the old value back.
- **New ideas are files.** "New idea" writes a short brief into `studio.ideas_dir`; undo moves that file into `.removed/` there, never deletes it, and only an idea made in the studio can be taken back from it.
- **Library merges are the library tool's.** Merging two pages runs `gitradar-library.py plan --transforms merge --keep PAGE.md`, records the owner's yes and applies it with a backup, in the library's quiet hours only; undo runs the tool's own undo. Search looks through every library page, not only the ones the page has loaded.
- **Ask agent and Send to build** go to your own agent (`studio.agent_url`, loopback only) with what you are looking at; Send to build asks it to file one Kanban task and shows the task id it filed.
- **Everything else you arrange** (idea order, status, steps, notes, collections, saved searches) is kept in the studio file (`studio.state_path`, mode 600).
- **Local only.** The server listens on 127.0.0.1, refuses any other host name, and every read of private data and every write needs the token the page was served with, so another web page open in the same browser cannot use it.
- The page carries its own fonts (Geist, SIL Open Font License 1.1) and icons (Tabler Icons, MIT); see `studio/assets/`.
- **In Hermes Desktop.** `studio/desktop/plugin.js` is a small host: a GitRadar row in the sidebar and a page that frames the studio from `http://127.0.0.1:8823` (loopback only; another port can be set in the page's `gitradar-studio.url` local setting). Copy it to `~/.hermes/desktop-plugins/gitradar-studio/plugin.js` and restart Hermes Desktop. When the server is not running the page says how to start it. `studio/desktop/check.sh /path/to/hermes-agent` proves it against a Hermes Desktop source checkout through the desktop's real plugin loader, without changing that checkout.

## Learning From Marks

Off by default and inert. `scripts/gitradar-learn.py` learns a small, bounded nudge to the idea check's order from your own marks, and nothing else.

- **Real marks only.** A label is a mark you made yourself (`source` `idea-check`) as useful or not useful. Nothing is seeded, imported or inferred from pages, plugins, notes or stars, and the script has no import command, no network code and no way to write a mark.
- **What a mark is tested against.** A mark says "useful", not "it came seventh", so each mark is joined to the most recent list that showed that repo before it, within 30 days: the idea checks recorded with `learning.record_impressions` (a private file beside the outcomes, mode 600, 180 days and 5000 lines at most, holding the idea text and the repos in order), or the daily radar lists already saved in the lists folder, where position is the line order in the file. A mark with no list to join is counted as unusable, not guessed.
- **The bar.** `gitradar-learn.py status` shows the numbers and `train` refuses, saying what is short and "Nothing was changed.", until there are at least `learning.min_marks` usable marks (100 by default, never below 50), 25 useful and 25 not useful, 20 in the held-back slice, and no bulk write (10 or more marks within 10 seconds).
- **Train and test apart.** `train` fits eleven weights on the oldest 70% of the marks, each held to +-0.10 (+-0.25 in total on one repo), a feature needing 5 marks behind it, and scores the result on the newest 30% it never saw: wins, losses, ties, the mean gain, a 95% interval and a verdict of better, worse or cannot tell yet. The same marks always give the same weights.
- **Versions.** Each `train` adds a numbered version, never active by itself. `activate vN` and `rollback [vN|none]` only move a pointer; no version is edited, and a version whose hash or bounds do not hold is refused. `versions` lists them and `report [vN]` shows a stored report.
- **The idea check.** With `learning.enabled` off, or on with no active version, output is byte for byte unchanged and the learning script is not even read. With a version active the exists list is reordered and says which version was applied; a damaged version leaves the text order and says why.

## Library Clean-up

`scripts/gitradar-library.py` cleans up a library of repo pages (one Markdown page per repo) in reviewed batches. It makes no network or model call and nothing runs unless you run it.

```bash
python3 scripts/gitradar-library.py plan --wiki DIR --out PLANDIR --transforms headers
python3 scripts/gitradar-library.py approve PLANDIR --by NAME --note "why"
python3 scripts/gitradar-library.py apply PLANDIR --wiki DIR --backups DIR
python3 scripts/gitradar-library.py undo PLAN_ID --wiki DIR --backups DIR --yes
```

- **plan** works on a copy and writes a plan folder (the changed pages, a diff and a summary). It changes nothing else, and a second plan on a cleaned library is empty.
- **approve** records who said yes to exactly that plan; a plan that changes afterwards is refused.
- **apply** writes an approved plan under the library's own lock, keeps a backup, checks the result and makes one local commit. It writes only inside its quiet windows and grows in steps: 20 pages, then up to 200, then the rest.
- **undo** puts a plan's pages back; without `--yes` it only says what it would do.
- `--keep PAGE.md` (merge only) plans one group: the named page survives under its own name, and where the pages disagree its values stand, because a person chose it. The plan records that, so the check after writing knows the choice was made.
- Transforms: `headers` repairs a broken front-matter block; `merge` folds duplicate pages for one repo into a single page, keeps every index row and points every link (wiki links, Markdown links, index list lines) at the kept page. Groups it cannot settle safely, such as names that differ only in capitals, are listed for a person to decide, who settles them with `--keep` or with Merge in GitRadar Studio. Code examples inside fenced blocks are left exactly as written.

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

## v5.2.0 Changelog

- **Query writer**: the phrase model now names the kind of project in an author's words (MCP server, agent skill, CLI, browser extension, self-hosted) and joins it to the idea's concrete subjects, as eight queries of three to five words. Lone words, which only ever returned the popular repos sharing that word, are gone. Eight searches instead of sixteen.
- **Measured on two sealed exams** before release: ideas with a known build in the top 20 rose from 12 to 15 of 34 and from 7 to 10 of 29. The cost: well-known projects are found less often (4 of 10 easy control ideas, from 7), because the queries now describe small projects. Both remain below the 25-of-34 bar; a local collection of small repos is being measured as the next step.

## v5.1.0 Changelog

- **GitRadar Studio**: one local page over the live data - today's finds with real marks, ideas with real idea checks as evidence and a map, the library with full search and reviewed merges, interests and sources that change the real settings (checked, backed up, undoable), new ideas as brief files, Ask agent and Send to build through your own agent, and the weekly score. Dark and light, keyboard-first, loopback only with a per-page token. A Hermes Desktop host adds it to the sidebar.
- **Library merges a person chose**: `gitradar-library.py plan --transforms merge --keep PAGE.md` settles a duplicate group the tool alone leaves for review.
- **Undo for marks**: the outcome recorder can take back one record, so changing or clearing a mark is exact.
- **More idea-check lanes, all off by default**: Hacker News, crates.io and npm (`registries.*`); a decision model that reorders the top rows (`judge.*`); scoped GitHub searches for small, recently pushed repos (`github.scoped_*`).
- **Phrases**: the phrase model is told to leave out brand names and filler words, so its terms read like a repo's own name and description.
- **This README**: what each part does, how the parts connect (diagram), where everything lives and what leaves the machine.

## v5.0.0 Changelog

- **One codebase**: the community script and the production copy are one, with the record-and-replay harness used to prove they behave the same.
- **Wider daily radar**: extra lanes (the plugin catalogue, matched terms, small new repos), a per-run search cap, and an honest partial run instead of a silent stop.
- **Idea check**: short keyword and phrase searches from a local model, run in parallel inside a one-minute limit, ranked by meaning (a local embedding model) and by how many searches agreed. Every lane reports what it did. It is a first look: on a sealed exam of 29 ideas it showed a known existing project in its top 20 for 8.
- **Daily index refresh**: touches only what changed, and keeps the last good index when a source is missing, when the index would shrink sharply, or when vectors of different sizes would be mixed.
- **Who is asking**: recent GitHub issues, discussions and Hacker News posts for an idea, with the people counted.
- **Learning from marks**: your useful / not-useful / tried marks can reorder the idea check once there are enough of them; off until then.
- **Library clean-up**: planned, approved, reversible batches for a library of repo pages (see Library Clean-up).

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
