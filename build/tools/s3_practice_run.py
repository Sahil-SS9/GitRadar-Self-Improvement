#!/usr/bin/env python3
"""Ask the idea check each practice idea, and say where the answers land.

Two numbers per idea, and they are different questions:

  pool     - how many of the idea's listed repos the run found at all, anywhere in
             the ranked pool (up to 300 rows; the rows are listed in ranked order,
             so the top twenty of that list is what a reader would see).
  top 20   - how many of them are in the first twenty rows.

The lookups are stubbed active, so the run measures finding alone - no network
call per row, and the same code path the product uses. Wall time per idea is
still reported, from the run itself, because a finding that cannot be delivered
in a minute is not a finding.

  python3 build/tools/s3_practice_run.py --settings <settings.json> [--limit 300]
"""

import argparse
import io
import json
import os
import sys
import time
import importlib.util
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
IDEAS = os.path.join(HERE, "..", "s3", "practice", "ideas.json")
OUT = os.path.join(HERE, "..", "s3", "practice", "results.json")
INDEX = os.path.join(ROOT, "scripts", "gitradar-index.py")


def load_index(settings):
    spec = importlib.util.spec_from_file_location("practice_index", INDEX)
    module = importlib.util.module_from_spec(spec)
    sys.argv = [INDEX, "--settings", settings]
    spec.loader.exec_module(module)
    return module


def measure(order, wanted, top=20):
    """(found anywhere in the pool, found in the first `top`, rank by name)."""
    order = [name.lower() for name in order]
    wanted = [name.lower() for name in wanted]
    pool = [name for name in wanted if name in order]
    return (pool, [name for name in pool if order.index(name) < top],
            {name: order.index(name) + 1 for name in pool})


class Injected:
    """Phrases from the practice file, standing in for the model at measurement time."""

    def __init__(self, phrases):
        self.phrases = list(phrases)
        self.error = ""

    def ask(self, idea):
        return {"keywords": [], "phrases": self.phrases}


def one_idea(module, settings, idea, limit, phrases=None):
    active = lambda name, at, token=None: {"state": "active", "detail": ""}   # noqa: E731
    out = io.StringIO()
    started = time.monotonic()
    with ExitStack() as stack:
        if not os.environ.get("PRACTICE_REAL_LOOKUPS"):
            stack.enter_context(mock.patch.object(module, "label_one", active))
        else:
            stack.enter_context(mock.patch.object(module, "label_one", module.label_one))
        if phrases:
            stack.enter_context(mock.patch.object(module, "open_phrases",
                                                  return_value=Injected(phrases)))
        stack.enter_context(redirect_stdout(out))
        stack.enter_context(redirect_stderr(io.StringIO()))
        code = module.main([INDEX, "idea-check", idea, "--json", "-n", str(limit),
                            "--settings", settings])
    took = round(time.monotonic() - started, 1)
    if code != 0:
        return {"error": f"exit {code}"}, took
    return json.loads(out.getvalue()), took


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--settings", required=True)
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--only", default="")
    parser.add_argument("--inject-queries", action="store_true",
                        help="stand the practice file's own queries in for the model's phrases")
    options = parser.parse_args()

    with open(IDEAS, encoding="utf-8") as handle:
        ideas = json.load(handle)["ideas"]
    module = load_index(options.settings)
    results = []
    for entry in ideas:
        if options.only and options.only not in entry["id"]:
            continue
        phrases = None
        if options.inject_queries:
            # The shortest phrase that names the thing - what a good model gives,
            # and what GitHub's AND semantics can actually match.
            phrases = entry.get("phrases") or ([entry["phrase"]] if entry.get("phrase") else None)
        answer, took = one_idea(module, options.settings, entry["idea"], options.limit, phrases)
        if "error" in answer:
            print(f"{entry['id']}: {answer['error']} after {took}s")
            results.append({"id": entry["id"], "error": answer["error"]})
            continue
        order = [row["full_name"].lower() for bucket in ("exists", "dead", "unchecked")
                 for row in answer["parts"][bucket]]
        wanted = [item["repo"].lower() for item in entry["answers"]]
        pool, top, ranks = measure(order, wanted)
        lanes = {lane["lane"]: lane["state"] for lane in answer["lanes"]}
        live = answer.get("live", {})
        results.append({"id": entry["id"], "answers": wanted, "pool": pool, "top20": top,
                        "ranks": ranks,
                        "pool_rows": len(order), "seconds": took,
                        "budget": answer["budget"].get("elapsed"),
                        "phases": answer["budget"].get("phases"),
                        "searches": next((lane["searches"] for lane in answer["lanes"]
                                          if lane["lane"] == "github"), None), "planned": len(live.get("phrases") or []),
                        "cut_short": answer["budget"].get("searches_cut_short"),
                        "unchecked": answer["budget"].get("rows_left_unchecked"),
                        "lanes": lanes})
        time.sleep(float(os.environ.get("PRACTICE_GAP", "8")))
        print(f"{entry['id']:20} pool {len(pool)}/{len(wanted)}  top20 {len(top)}/{len(wanted)}"
              f"  rows {len(order)}  {took}s  searches {results[-1]['searches']}/{len(live.get('phrases') or [])}"
              f"  {answer['budget'].get('phases')}  {lanes}", flush=True)
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump({"settings": options.settings, "limit": options.limit,
                   "ideas": results}, handle, indent=2)
    pool_total = sum(len(item.get("pool", [])) for item in results)
    top_total = sum(len(item.get("top20", [])) for item in results)
    answers_total = sum(len(item.get("answers", [])) for item in results)
    ideas_with_top = sum(1 for item in results if item.get("top20"))
    print(f"\npool {pool_total}/{answers_total} answers, top20 {top_total}/{answers_total},"
          f" ideas with a top-20 answer {ideas_with_top}/{len(results)}")
    print(f"wrote {os.path.normpath(OUT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
