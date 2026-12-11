# Library clean-up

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
