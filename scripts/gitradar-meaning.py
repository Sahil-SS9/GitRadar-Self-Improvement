#!/usr/bin/env python3
"""The two small model adapters the idea check may use, and the fusion rule.

Embedder   the local embedding service, over a Unix socket, one JSON line per
           connection: {"op": "encode", "text": ...} for a repo's text and
           {"op": "encode_query", "text": ...} for the idea. The reply is
           {"ok": true, "vector": [...]}, or {"ok": false, ...}.

Phrases    the local chat model, OpenAI-style, temperature 0: the idea in,
           a handful of short GitHub search phrases out. When it cannot answer,
           the caller uses its own words instead and says so.

Nothing here knows which model is behind either service; that arrives in the
settings, is recorded with the vectors, and is compared before any search mixes
old vectors with a new query. Swap a model by changing the settings, not this
file.
"""

import json
import socket
import struct

DEFAULT_TIMEOUT = 5.0
CHAT_TIMEOUT = 30.0
FUSION_K = 60


class MeaningUnavailable(Exception):
    """The embedding service is not there, or would not answer."""


class MeaningStale(Exception):
    """The index's vectors came from another model or dimension."""


class Embedder:
    def __init__(self, path, model="", revision="", timeout=DEFAULT_TIMEOUT):
        self.path = path
        self.model = model
        self.revision = revision
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self.dim = 0

    def _call(self, op, text, timeout=None):
        # The call may be given less than its own setting: the answer has a minute,
        # and a socket that hangs for five seconds three hundred times is not one.
        wait = self.timeout if timeout is None else min(self.timeout, float(timeout))
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(wait)
            client.connect(self.path)
        except OSError as error:
            raise MeaningUnavailable(f"{self.path}: {error}") from error
        try:
            client.sendall((json.dumps({"op": op, "text": text}) + "\n").encode("utf-8"))
            buffer = b""
            while b"\n" not in buffer:
                chunk = client.recv(65536)
                if not chunk:
                    break
                buffer += chunk
        except OSError as error:
            raise MeaningUnavailable(f"{self.path}: {error}") from error
        finally:
            client.close()
        line = buffer.split(b"\n", 1)[0]
        if not line:
            raise MeaningUnavailable("the service closed without an answer")
        try:
            answer = json.loads(line.decode("utf-8", "replace"))
        except ValueError as error:
            raise MeaningUnavailable("the answer was not JSON") from error
        if not answer.get("ok") or not isinstance(answer.get("vector"), list):
            raise MeaningUnavailable(str(answer.get("detail") or answer.get("error") or "refused"))
        vector = [float(value) for value in answer["vector"]]
        if self.dim and len(vector) != self.dim:
            raise MeaningStale(f"dimension changed from {self.dim} to {len(vector)}")
        self.dim = len(vector)
        return vector

    def encode(self, text, timeout=None):
        return self._call("encode", text, timeout=timeout)

    def encode_query(self, text, timeout=None):
        return self._call("encode_query", text, timeout=timeout)

    def describe(self):
        return {"model": self.model, "revision": self.revision, "dim": self.dim}


class Phrases:
    """GitHub search queries from the local chat model: the kind of project plus its subjects."""

    # The query writer: what KIND of project the idea is, in the words authors use, joined to its
    # concrete subjects. GitHub matches every word, so a lone word only returns the popular repos
    # that share it; three to five words of kind plus subject reach the small ones.
    SYSTEM = ("You write GitHub repository search queries for someone who has a software idea but "
              "knows no project names. GitHub matches every word of a query against a repo's name, "
              "description and topics, and does not stem, so a query must use the exact words a "
              "repo author would write. First decide what KIND of project it is, in the words "
              "authors use (for example: mcp server, agent skill, claude code plugin, cli, browser "
              "extension, chrome extension, menu bar app, gnome extension, home assistant "
              "integration, self-hosted, desktop app, vscode extension, github action, python "
              "library). Then pick the 2-4 most concrete SUBJECT nouns of the idea (things, file "
              "formats, devices, data). Answer with one JSON object only: {\"kind\": [up to 2 "
              "kinds], \"subjects\": [up to 4 subject nouns or two-word nouns], \"queries\": [8 "
              "queries]}. Every query is 3 to 5 lowercase words: a kind plus one or two subjects, "
              "or two or three subjects that only this idea would share. Never a single word. No "
              "brand names, no filler such as tool, app, simple, my, automatically.")

    def __init__(self, endpoint, model="", timeout=CHAT_TIMEOUT, opener=None):
        self.endpoint = endpoint
        self.model = model
        self.timeout = float(timeout or CHAT_TIMEOUT)
        self.opener = opener
        self.error = ""          # why the last ask had no answer, for the lane to report

    def ask(self, idea, timeout=None):
        """The model's keywords and phrases, or nothing - never a guess dressed as its answer."""
        import urllib.request

        self.error = ""
        # Thinking on is the difference between 6 s and 23 s for the same answer,
        # and 23 s is longer than the phrase lane may take. The cap keeps a runaway
        # answer from eating the clock as well.
        body = json.dumps({"model": self.model or "auto", "temperature": 0,
                           "max_tokens": MAX_ANSWER_TOKENS,
                           "chat_template_kwargs": {"enable_thinking": False},
                           "messages": [{"role": "system", "content": self.SYSTEM},
                                        {"role": "user", "content": idea}]}).encode("utf-8")
        request = urllib.request.Request(self.endpoint, data=body,
                                         headers={"Content-Type": "application/json"})
        opener = self.opener or urllib.request.urlopen
        try:
            wait = self.timeout if timeout is None else min(self.timeout, float(timeout))
            with opener(request, timeout=wait) as answer:
                payload = json.loads(answer.read().decode("utf-8", "replace"))
        except Exception as error:                       # 503, refused, timeout
            self.error = str(error) or error.__class__.__name__
            return EMPTY_TERMS
        try:
            text = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            self.error = "the answer had no message"
            return EMPTY_TERMS
        terms = clean_terms(text)
        if not (terms["keywords"] or terms["phrases"]):
            self.error = "the answer held no usable terms"
        return terms


PHRASE_CAP = 4
KEYWORD_CAP = 8
QUERY_CAP = 8
MAX_ANSWER_TOKENS = 400
EMPTY_TERMS = {"keywords": (), "phrases": ()}


def _term_words(value):
    return [word for word in "".join(
        char if char.isalnum() or char.isspace() else " " for char in str(value).lower()).split()
        if word]


def _terms(items, low, high, cap, taken):
    """The usable terms from one list: right length, no repeat, at most ``cap``."""
    out = []
    for item in items if isinstance(items, list) else []:
        words = _term_words(item)
        if not low <= len(words) <= high:
            continue
        term = " ".join(words)
        if term not in taken:
            taken.add(term)
            out.append(term)
        if len(out) == cap:
            break
    return out


def clean_terms(text):
    """The model's reply as (keywords, phrases), each term once across both lists."""
    text = str(text or "")
    start, end = text.find("{"), text.rfind("}")
    document = None
    if 0 <= start < end:
        try:
            document = json.loads(text[start:end + 1])
        except ValueError:
            document = None
    if not isinstance(document, dict):
        # An older shape, or a model that ignored the object: a bare array is phrases.
        document = {}
        start, end = text.find("["), text.rfind("]")
        if 0 <= start < end:
            try:
                loaded = json.loads(text[start:end + 1])
            except ValueError:
                loaded = None
            if isinstance(loaded, list):
                document = {"phrases": loaded}
        if not document:
            document = {"phrases": text.replace("\\n", ",").split(",")}
    taken = set()
    if isinstance(document.get("queries"), list):
        # The query writer's shape: whole queries of kind plus subject, never a lone word.
        return {"keywords": [], "phrases": _terms(document["queries"], 2, 5, QUERY_CAP, taken)}
    return {"keywords": _terms(document.get("keywords"), 1, 3, KEYWORD_CAP, taken),
            "phrases": _terms(document.get("phrases"), 2, 5, PHRASE_CAP, taken)}


def pack_vector(vector):
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack_vector(blob):
    if not blob:
        return []
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def cosine(left, right):
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = sum(a * a for a in left) ** 0.5
    right_norm = sum(b * b for b in right) ** 0.5
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


def fuse(rank_lists, limit, k=FUSION_K):
    """Reciprocal-rank fusion: found by both halves beats found by one.

    Each list is an ordered sequence of keys. A key's score is the sum of
    1 / (k + position) over the lists it appears in, so agreement between the
    word search and the meaning search lifts a row above either alone.
    """
    scores, order = {}, {}
    for rank_list in rank_lists:
        for position, key in enumerate(rank_list, start=1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + position)
            order.setdefault(key, position)
    return sorted(scores, key=lambda key: (-scores[key], order[key], key))[:limit]
