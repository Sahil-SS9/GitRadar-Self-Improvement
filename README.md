# GitRadar

**Find the GitHub projects worth your time, and check whether your idea already exists before you build it.**

[![Tests](https://github.com/Sahil-SS9/GitRadar-Self-Improvement/actions/workflows/tests.yml/badge.svg)](https://github.com/Sahil-SS9/GitRadar-Self-Improvement/actions/workflows/tests.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-standard%20library%20only-brightgreen)
![Licence: MIT](https://img.shields.io/badge/licence-MIT-lightgrey)

GitRadar is a personal research radar for developers. Every day it searches GitHub for new and active repositories that match your stack, filters out the noise, scores what is left and hands you a short list. When you have an idea of your own, it answers two questions in under a minute: **does this already exist**, and **is anyone asking for it?**

It runs on your own machine, from cron, using only the Python standard library. Everything it keeps is a plain file you can read: JSON, Markdown and SQLite. **GitRadar Studio**, a local web page, puts it all in one place, and it can sit inside [Hermes Desktop](https://github.com/NousResearch/hermes-agent) as a sidebar page.

## Watch the 60-second demo

[![GitRadar in 60 seconds: the daily radar, a live idea check and GitRadar Studio inside Hermes Desktop](docs/demo-poster.jpg)](https://github.com/Sahil-SS9/GitRadar-Self-Improvement/releases/download/v5.2.2/gitradar-demo-720p.mp4)

Click the picture to play it (720p, 15 MB). A 1080p copy is attached to the [v5.2.2 release](https://github.com/Sahil-SS9/GitRadar-Self-Improvement/releases/tag/v5.2.2). Everything in it is the real app running on real data.

## At a glance

| You want to... | GitRadar gives you | Run |
|---|---|---|
| Keep up with what is new in your corner of GitHub | A **daily radar**: search, trending and extra lanes, noise filters, a score and a reason per repo, and a star threshold that tunes itself | `scripts/gitradar-discover.py` |
| Know if your idea has been built | An **idea check**: what exists, what is dead, what you already know about, in under a minute | `scripts/gitradar-index.py idea-check` |
| Know if anyone wants it | **Who is asking**: recent GitHub issues, discussions and Hacker News posts, with the people counted | `scripts/gitradar-demand.py` |
| Work through it all in one place | **GitRadar Studio**: finds, marks, ideas, library and settings on one local page | `scripts/gitradar-studio.py serve` |
| Keep a tidy library of repo notes | **Library clean-up**: planned, approved and reversible batches | `scripts/gitradar-library.py` |
| Get better results over time | **Learning from your marks**: a small, reversible reordering, switched on only once you have marked enough finds | `scripts/gitradar-learn.py` |

## How it works

1. **The radar runs every morning.** It searches GitHub inside a capped budget, filters and scores what it finds, and writes a dated report, a repo list and a JSON result. A search GitHub refuses is recorded and the run is marked partial, never silently cut short.
2. **The idea index refreshes after each run.** Everything the radar and your notes know goes into one local SQLite index, searchable by words and, with a local embedding model, by meaning.
3. **You check an idea.** A local chat model turns your plain-English idea into short GitHub queries in the words authors use for their own projects. GitRadar runs them alongside the index, ranks the results by meaning and by how many searches agreed, and reports every step it took, including any that could not run.
4. **You mark what you find**, in the Studio or from the command line. Marks feed the weekly score and, once there are enough of them, the learning step.

```text
GitHub ──► daily radar ──► reports + data ──► library + idea index ──► idea check ──► Studio
                                                     ▲                     ▲
                                        your notes and ideas        local models (optional)
```

The full picture, with every file and service:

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

Dotted lines are optional lanes that are off by default. Where each file lives, and exactly what leaves your machine, are in [docs/architecture.md](docs/architecture.md).

## Quick start

You need **Python 3.11 or newer** (the tests run on 3.11 and 3.14) and a GitHub login: the GitHub CLI (`gh auth login`) or a `GITHUB_TOKEN`. Nothing else is installed.

```bash
git clone https://github.com/Sahil-SS9/GitRadar-Self-Improvement.git
cd GitRadar-Self-Improvement

# 1. Settings: copy config/settings.example.json and edit the paths and interests
cp config/settings.example.json config/settings.json

# 2. Check the setup without making a single request: DRY_RUN=1 prints one line and stops
DRY_RUN=1 python3 scripts/gitradar-discover.py --settings config/settings.json

# 3. Your first radar run (daily mode), then the weekly re-evaluation
python3 scripts/gitradar-discover.py --settings config/settings.json
bash scripts/gitradar-weekly.sh --settings config/settings.json

# 4. Build the idea index and check an idea
python3 scripts/gitradar-index.py build --settings config/settings.json
python3 scripts/gitradar-index.py idea-check "a menu bar app that counts down to my next meeting" --settings config/settings.json

# 5. Open GitRadar Studio at http://127.0.0.1:8823/
python3 scripts/gitradar-studio.py serve --settings config/settings.json
```

A mistake in the settings file stops the run before any request or write, with every problem listed. Every setting is described in [docs/settings.md](docs/settings.md).

### Make the idea check smarter (optional)

Both are local and off by default; switch them on in your settings file.

- **Search by meaning** (`meaning.enabled`): point `meaning.socket` at a local embedding service. The small JSON-lines protocol it speaks is described at the top of `scripts/gitradar-meaning.py`.
- **The query writer** (`phrases.enabled`): point `phrases.endpoint` at any OpenAI-compatible chat endpoint, such as a local llama.cpp or vLLM server.

### Run it every day

```cron
# Daily radar, then the idea index refresh
30 4 * * * cd /path/to/GitRadar && python3 scripts/gitradar-discover.py --settings config/settings.json && python3 scripts/gitradar-index.py refresh --settings config/settings.json
# Weekly re-evaluation (Mondays)
0 6 * * 1 cd /path/to/GitRadar && bash scripts/gitradar-weekly.sh --settings config/settings.json
```

A ready-made example is in `config/crontab.example`. Run the Studio when you want it, or under your own service manager.

### In Hermes Desktop

Install the GitRadar Studio add-on with `hermes plugins install gitradar-studio` and restart Hermes Desktop. A **GitRadar** row appears in the sidebar and opens the Studio, which must be running on `127.0.0.1:8823`. Until the add-on is in the plugin catalog, copy `studio/hermes-plugin/desktop/plugin.js` to `~/.hermes/desktop-plugins/gitradar-studio/plugin.js` instead. See [docs/studio.md](docs/studio.md).
## Your data stays on your machine

GitHub sees the searches, with your token. Hacker News, crates.io, npm, a decision model or a notes model see only what you send them, and only if you switch those lanes on. The index, the models, your marks, your ideas and the Studio stay local, and the Studio only answers on 127.0.0.1 with a per-page token.

## Documentation

| Read | For |
|---|---|
| [docs/architecture.md](docs/architecture.md) | How the parts connect, a day with GitRadar, where every file lives, what leaves the machine |
| [docs/radar.md](docs/radar.md) | Daily and weekly modes, query templates, self-tuning rules, output files and their format |
| [docs/idea-check.md](docs/idea-check.md) | The idea index, the idea check, the query writer, who is asking, learning from marks |
| [docs/studio.md](docs/studio.md) | GitRadar Studio and the Hermes Desktop add-on |
| [docs/library.md](docs/library.md) | Library clean-up: plan, approve, apply, undo |
| [docs/settings.md](docs/settings.md) | Every setting, its default and what it does |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each release |

## Repository layout

```text
scripts/    the radar, idea index and check, demand, learning, library, Studio server, replay tools
studio/     the Studio page (web/), its fonts and icons (assets/), the Hermes Desktop add-on (hermes-plugin/)
config/     settings.example.json, stack.json, crontab.example, the thresholds schema
docs/       the guides linked above
bench/      a small practice set for measuring the idea check against your own settings
tests/      the test suite (standard library unittest)
```

## Tests

```bash
python3 -m unittest discover -s tests
```

The suite runs on Python 3.11 and 3.14 on every push. Outside calls in tests are recorded and replayed offline, so the suite needs no network and no login.

## Contributing

Fork the repository, create a branch, and open a pull request. Please keep GitRadar standard-library only, keep runs deterministic, and add a test with any change in behaviour.

## Licence

MIT. Fonts: Geist (SIL Open Font License 1.1). Icons: Tabler Icons (MIT). See `studio/assets/`.

## Related

- [Hermes Agent](https://github.com/NousResearch/hermes-agent): the open-source agent framework GitRadar grew up alongside.
