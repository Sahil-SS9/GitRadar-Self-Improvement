# Practice set

Ten ideas and, for each, the repos that already do it — found by the builder with
GitHub's own best-match search, not taken from any exam. `found_by` and `phrases`
record the queries a person could have typed, so every expected repo can be traced
back to a search.

- `ideas.json` — written by `bench/practice_find.py`.
- `results.json` — the last measurement, written by `bench/practice_run.py`.

Run it against your own settings (the file names a data and index location, so it
is deliberately not in here):

```
python3 bench/practice_run.py --settings ~/.config/gitradar/settings.json
```

`--inject-queries` stands the practice file's own short phrases in for the local
model's, which is how finding can be measured while the model is down. Without it
the run uses whatever the phrase lane does, and says so in each answer.

These ten ideas were chosen by the people who built the idea check, so they show
whether the pipeline finds repos that exist on your own setup; they are a quick
health check, not a score.
