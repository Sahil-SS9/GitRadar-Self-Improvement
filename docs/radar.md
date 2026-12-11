# The radar

How the daily and weekly radar finds, filters, scores and self-tunes, and what each run writes.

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
