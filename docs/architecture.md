# Architecture

How the parts connect, where everything lives and what leaves the machine.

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
