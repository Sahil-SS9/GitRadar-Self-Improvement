"""Trending metadata: an unknown measurement is not a measured zero.

The scrape yields names only. A row whose star count was never fetched must
say so, so that the dead-repo filter defers it instead of deleting it, and a
lookup that fails or runs out of budget must leave an explicit status.
"""
from __future__ import annotations

from unittest import mock

import radar_support as T
from radar_support import pytest


@pytest.fixture()
def radar():
    return T.load_radar("trending_metadata")


def test_scrape_records_unknown_instead_of_zero_stars(radar):
    html = '<h2 class="h3 lh-condensed"><a href="/acme/alpha">acme/alpha</a></h2>'
    with mock.patch.object(radar.urllib.request, "urlopen") as urlopen:
        urlopen.return_value.__enter__.return_value.read.return_value = html.encode()
        rows = radar.scrape_trending("https://github.com/trending", "daily")

    assert [r["full_name"] for r in rows] == ["acme/alpha"]
    assert rows[0]["stars"] is None, "scrape must not claim zero stars"
    assert rows[0]["metadata_status"] == "unknown"
    assert radar.metadata_is_known(rows[0]) is False


def test_unknown_metadata_is_not_a_dead_repo(radar):
    unknown = {"full_name": "a/b", "stars": None, "forks": None,
               "language": "", "topics": [], "metadata_status": "unknown",
               "description": "", "created_at": "", "pushed_at": "",
               "open_issues": None, "license": "", "html_url": "", "source": "trending"}
    assert radar.classify_noise(unknown, radar.DEFAULT_THRESHOLDS)[0] is False


def test_failed_enrichment_marks_unavailable_not_zero(radar):
    """A failed lookup must be reported, not turned into a zero-star repo."""
    scraped = [{"full_name": "acme/broken", "stars": None, "description": "",
                "source": "trending-daily", "metadata_status": "unknown"}]

    with mock.patch.object(radar, "github_repo_metadata", return_value=None):
        out = radar.enrich_trending_metadata(scraped)

    assert out[0]["metadata_status"] == "unavailable"
    assert out[0]["stars"] is None
    assert radar.classify_noise(out[0], radar.DEFAULT_THRESHOLDS)[0] is False


def test_enrichment_is_bounded_and_defers_the_rest(radar):
    """Only the budgeted rows are looked up; the rest are explicitly deferred."""
    scraped = [{"full_name": f"acme/r{i}", "stars": None, "description": "",
                "source": "trending-daily", "metadata_status": "unknown"} for i in range(5)]
    calls = []

    def fake_fetch(full_name, timeout=10):
        calls.append(full_name)
        return {"stargazers_count": 100, "forks_count": 1, "language": "Go",
                "topics": [], "description": "d", "created_at": "", "pushed_at": "",
                "open_issues_count": 0, "license": None}

    with mock.patch.object(radar, "github_repo_metadata", side_effect=fake_fetch):
        out = radar.enrich_trending_metadata(scraped, limit=2)

    assert len(calls) == 2, f"budget exceeded: {calls}"
    assert [r["metadata_status"] for r in out[:2]] == ["complete", "complete"]
    assert [r["metadata_status"] for r in out[2:]] == ["deferred"] * 3
    # Deferred rows are not silently dropped by filtering either.
    for row in out[2:]:
        assert radar.classify_noise(row, radar.DEFAULT_THRESHOLDS)[0] is False


def test_unknown_stars_render_as_unknown(radar):
    row = {"full_name": "acme/unknown", "description": "", "stars": None, "forks": None,
           "language": "", "topics": [], "created_at": "", "pushed_at": "",
           "open_issues": None, "license": "", "html_url": "", "source": "trending",
           "metadata_status": "unavailable"}
    assert radar.display_stars(row) == "unknown"
    assert radar.display_stars({"stars": 0}) == 0


def test_trending_only_record_is_preserved_not_discarded(radar):
    """FIXED (Phase 1C): a Trending row is no longer dropped as a dead repo.

    Previously a Trending row was rebuilt with `stars: 0`, which made
    `dead_repo` fire and discard it — so the source described as primary
    contributed nothing. With metadata absence recorded explicitly, the row
    is deferred instead of deleted.
    """
    skeleton = {
        "full_name": "owner/repo",
        "description": "",
        "stars": None,
        "forks": None,
        "language": "",
        "topics": [],
        "created_at": "",
        "pushed_at": "",
        "open_issues": None,
        "license": "",
        "html_url": "https://github.com/owner/repo",
        "source": "trending",
        "metadata_status": "unknown",
    }
    assert radar.metadata_is_known(skeleton) is False
    is_noise, reason = radar.classify_noise(skeleton, radar.DEFAULT_THRESHOLDS)
    assert is_noise is False, f"unknown-metadata row was filtered as {reason}"

    # A genuinely zero-star repo with KNOWN metadata is still a dead repo:
    # the exemption is for missing data, not for real emptiness.
    known_zero = dict(skeleton, stars=0, metadata_status="complete")
    assert radar.classify_noise(known_zero, radar.DEFAULT_THRESHOLDS) == (True, "dead_repo")


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
