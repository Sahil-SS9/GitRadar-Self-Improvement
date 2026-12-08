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
MAX_RERANK_TEXTS = 100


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

    def _call(self, op, text):
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(self.timeout)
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

    def encode(self, text):
        return self._call("encode", text)

    def encode_query(self, text):
        return self._call("encode_query", text)

    def describe(self):
        return {"model": self.model, "revision": self.revision, "dim": self.dim}


# The service drops a request over 256 KB - it closes the socket, and the caller
# sees a broken pipe rather than an answer. Both limits are the caller's problem:
# a description is trimmed to the length that changes a score, and batches are
# cut by bytes as well as by count.
MAX_RERANK_BYTES = 200_000
MAX_TEXT_CHARS = 512


class Reranker:
    """The same service's cross-encoder: a query and up to MAX texts, one batch at a time."""

    MAX_TEXTS = MAX_RERANK_TEXTS

    def __init__(self, path, timeout=DEFAULT_TIMEOUT, max_texts=MAX_TEXTS):
        self.path = path
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self.max_texts = int(max_texts or MAX_TEXTS)

    @staticmethod
    def _body(query, texts):
        return (json.dumps({"op": "rerank", "query": query, "texts": texts}) + "\n").encode()

    def _pack(self, query, texts):
        """Batches the service will take: at most max_texts, at most MAX_RERANK_BYTES."""
        base = len(self._body(query, []))
        batch, size = [], base
        for text in texts:
            text = text[:MAX_TEXT_CHARS]
            cost = len(self._body(query, [text])) - base
            if batch and (len(batch) >= self.max_texts or size + cost > MAX_RERANK_BYTES):
                yield batch
                batch, size = [], base
            batch.append(text)
            size += cost
        if batch:
            yield batch

    def _call(self, query, texts):
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(self.timeout)
            client.connect(self.path)
        except OSError as error:
            raise MeaningUnavailable(f"{self.path}: {error}") from error
        try:
            client.sendall(self._body(query, texts))
            buffer = b""
            while b"\n" not in buffer:
                chunk = client.recv(1 << 20)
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
        scores = answer.get("scores")
        if not answer.get("ok") or not isinstance(scores, list) or len(scores) != len(texts):
            raise MeaningUnavailable(str(answer.get("error") or "rerank refused"))
        return [float(score) for score in scores]

    def rerank(self, query, texts):
        """Scores for every text, in order, in batches the service will accept."""
        scores = []
        for batch in self._pack(query, texts):
            scores.extend(self._call(query, batch))
        return scores


class Phrases:
    """GitHub search terms from the local chat model: wide keywords and angled phrases."""

    SYSTEM = ("You turn a product idea into GitHub search terms. GitHub matches every word of a "
              "query and does not stem, so short terms win. Answer with one JSON object and nothing "
              "else: {\"keywords\": [...], \"phrases\": [...]}. keywords: at most ten, each 1 to 3 "
              "lowercase words - the concrete nouns, formats, protocols and short forms a repository "
              "author puts in a name or one-line description, plus \"x to y\" or \"x converter\" "
              "forms where they fit. phrases: at most six, each 2 to 4 lowercase words, covering what "
              "it does, who it is for, and other words for the same thing. No marketing.")

    def __init__(self, endpoint, model="", timeout=CHAT_TIMEOUT, opener=None):
        self.endpoint = endpoint
        self.model = model
        self.timeout = float(timeout or CHAT_TIMEOUT)
        self.opener = opener
        self.error = ""          # why the last ask had no answer, for the lane to report

    def ask(self, idea):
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
            with opener(request, timeout=self.timeout) as answer:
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


PHRASE_CAP = 6
KEYWORD_CAP = 10
MAX_ANSWER_TOKENS = 300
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
    return {"keywords": _terms(document.get("keywords"), 1, 3, KEYWORD_CAP, taken),
            "phrases": _terms(document.get("phrases"), 2, 4, PHRASE_CAP, taken)}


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
