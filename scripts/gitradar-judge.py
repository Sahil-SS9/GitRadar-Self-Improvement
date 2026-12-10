#!/usr/bin/env python3
"""The judge: a decision model asks, for each top row, "does this repo already build the idea?"

Ranking by meaning puts repos that sound like the idea first; a decision model can tell a repo that
already is the product from one that only shares its words. It is asked over the "systemone" request
shape (a state, named questions, a probability back for each), which Ollama Cloud's Clef and
CommandCode's Jev both serve. Rows go in small batches - one state listing a few repos, one question per
repo - because the host answers about three requests a second whatever the concurrency: eighty single
questions take twenty-five seconds, sixteen batches of five take about six, and on the sealed exam the
batches of five ranked exactly as well as single questions (batches of ten lost one idea).

Off by default. When on, the idea's text and each judged repo's name, description and topics leave the
machine for the judge's host; the README says so. The token is read from the environment variable the
settings name, sent only to the judge's own address, and never followed through a redirect.
"""

import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

QUESTION = ("Does repository #{k} already build the idea described? "
            "(The same product, not just a related tool or a building block.)")
USER_AGENT = "gitradar-idea-check/1"
NEUTRAL = 0.5        # a row the judge could not answer keeps a middle score, neither lifted nor buried
RETRY_AFTER = 1.0    # one retry when the host says "too many requests", if the time allows


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the bearer token to another host; refuse it instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


def _default_opener():
    return urllib.request.build_opener(_NoRedirect()).open


def _topics(row):
    topics = row.get("topics") or []
    if isinstance(topics, str):
        topics = [part.strip() for part in topics.replace(",", " ").split() if part.strip()]
    return topics


def state_for(idea, rows):
    """The idea, then each repo numbered from 1 with its description and topics."""
    lines = [f"Idea: {idea}", ""]
    for number, row in enumerate(rows, 1):
        topics = _topics(row)
        lines.append(f"#{number} {row['full_name']}: {row.get('description') or '(none)'}"
                     + (f" [topics: {', '.join(topics)}]" if topics else ""))
    return "\n".join(lines)


class Judge:
    def __init__(self, url, model, token="", timeout=10, workers=8, batch=5, opener=None, sleeper=None):
        self.url = url
        self.model = model
        self.token = token
        self.timeout = float(timeout or 10)
        self.workers = max(1, int(workers or 1))
        self.batch = max(1, int(batch or 1))
        self.opener = opener or _default_opener()
        self.sleeper = sleeper or time.sleep

    def ask(self, idea, rows, timeout):
        """{full_name: probability} for one batch of rows, or raises."""
        body = json.dumps({"model": self.model, "state": state_for(idea, rows),
                           "questions": {f"r{k}": {"type": "noul", "instructions": QUESTION.format(k=k)}
                                         for k in range(1, len(rows) + 1)}})
        request = urllib.request.Request(self.url, data=body.encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "User-Agent": USER_AGENT,
                                                  "Authorization": f"Bearer {self.token}"})
        with self.opener(request, timeout=timeout) as answer:
            payload = json.loads(answer.read().decode("utf-8", "replace"))
        scores = {}
        for k, row in enumerate(rows, 1):
            value = float(payload["answers"][f"r{k}"]["noul"])
            if not 0.0 <= value <= 1.0:
                raise ValueError("the judge answered outside 0 to 1")
            scores[row["full_name"]] = value
        return scores

    def judge(self, idea, rows, seconds, stopwatch=None):
        """({full_name: probability}, outcome) for the rows, inside ``seconds`` of wall time.

        A batch whose turn comes after the time is not sent; its rows count as stopped.
        """
        if not self.token:
            return {}, {"state": "unavailable", "detail": "no token in the environment",
                        "judged": 0, "asked": 0}
        stopwatch = stopwatch or time.monotonic
        opened = stopwatch()
        batches = [rows[start:start + self.batch] for start in range(0, len(rows), self.batch)]

        def left():
            return seconds - (stopwatch() - opened)

        def one(batch):
            for attempt in (1, 2):
                if left() <= 0.5:
                    return batch, None, "stopped"
                try:
                    return batch, self.ask(idea, batch, min(self.timeout, left())), "ok"
                except urllib.error.HTTPError as error:
                    if error.code == 429 and attempt == 1 and left() > RETRY_AFTER + 1.0:
                        self.sleeper(RETRY_AFTER)
                        continue
                    return batch, None, f"HTTP {error.code}"
                except Exception as error:                 # noqa: BLE001 - counted and named
                    return batch, None, type(error).__name__
            return batch, None, "stopped"

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            answers = list(pool.map(one, batches))
        results, reasons = {}, {}
        for batch, scores, state in answers:
            if scores is not None:
                results.update(scores)
            else:
                reasons[state] = reasons.get(state, 0) + len(batch)
        asked = len(rows) - reasons.get("stopped", 0)
        if not results:
            state = "failed" if asked else "stopped"
        elif len(results) < len(rows):
            state = "partial"
        else:
            state = "ok"
        detail = f"{len(results)} of {len(rows)} top rows judged"
        if reasons:
            detail += " (" + ", ".join(f"{count} {why}" for why, count in sorted(reasons.items())) + ")"
        return results, {"state": state, "detail": detail, "judged": len(results), "asked": asked}


def reorder(rows, scores):
    """Rows by the judge's probability, highest first; unanswered rows sit at the neutral middle.

    Ties keep the order the rows arrived in, so the meaning ranking still decides between equals.
    """
    place = {row["full_name"]: index for index, row in enumerate(rows)}
    return sorted(rows, key=lambda row: (-scores.get(row["full_name"], NEUTRAL), place[row["full_name"]]))
