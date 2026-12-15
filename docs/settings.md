# Settings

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
| `index.catalog_path` | not set | The plugin catalogue JSON file that the index reads. Optional enrichment, not a required source: `hermes update` deletes the plugin-catalog cache on purpose, so a refresh with the cache absent still runs and its one line says `catalogue skipped, cache absent`. |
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
