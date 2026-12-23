"""``limit`` and pages that repeat, through the combined client. Offline."""
import logging
import sys
import types

import pytest

import nuvem_de_som as nds
from test_odd_replies import PROFILE, SETS, TRACK, USER, Session, api, page


@pytest.fixture(autouse=True)
def client_id(monkeypatch):
    monkeypatch.setattr(nds, "_CLIENT_ID", "a" * 32)


class Site:
    """A user with three tracks, followers and a set; search gives three."""

    def __init__(self):
        self.params = []

    def get(self, url, params=None, **kwargs):
        self.params.append(params or {})
        if url.endswith("/resolve"):
            body = ({"kind": "playlist", "tracks": [TRACK] * 3} if "/sets/" in params["url"]
                    else USER)
        else:
            body = page(*[USER if "follow" in url else TRACK] * 3)
        return Session(body).get(url)


@pytest.fixture(autouse=True)
def no_ytdlp(monkeypatch):
    """A yt-dlp that has nothing, so that only the API backend answers."""
    class YoutubeDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, *args, **kwargs):
            return {"entries": []}

    monkeypatch.setitem(sys.modules, "yt_dlp", types.SimpleNamespace(YoutubeDL=YoutubeDL))


@pytest.mark.parametrize("limit, count", [(None, 3), ("2", 2), (2.0, 2), (2, 2)])
@pytest.mark.parametrize("url", [PROFILE, SETS], ids=["user", "set"])
def test_get_tracks_takes_the_limit(url, limit, count):
    assert len(list(nds.SoundCloud(session=Site()).get_tracks(url, limit=limit))) == count


@pytest.mark.parametrize("limit, count", [(None, 3), ("2", 2)])
def test_followers_take_the_limit(limit, count):
    found = nds.SoundCloudAPI(session=Site()).get_followers(PROFILE, limit=limit)
    assert len(list(found)) == count


@pytest.mark.parametrize("limit, sent", [(None, None), ("2", 2)])
def test_search_takes_the_limit(limit, sent):
    site = Site()
    assert list(nds.SoundCloud(session=site).search_tracks("x", limit=limit))
    assert site.params[-1]["limit"] == sent


@pytest.mark.parametrize("limit", ["x", "", [2], {}, object()],
                         ids=["text", "empty", "list", "dict", "object"])
@pytest.mark.parametrize("call", [
    lambda sc, limit: sc.get_tracks(PROFILE, limit=limit),
    lambda sc, limit: sc.get_tracks(SETS, limit=limit),
    lambda sc, limit: sc.search_tracks("x", limit=limit),
    lambda sc, limit: sc.search_people("x", limit=limit),
    lambda sc, limit: sc.search_sets("x", limit=limit),
], ids=["user", "set", "tracks", "people", "sets"])
def test_another_limit_is_a_type_error(monkeypatch, call, limit):
    def forbidden(*args, **kwargs):
        raise AssertionError("the next backend was tried")

    for name in ("get_tracks", "search_tracks", "search_people", "search_sets"):
        monkeypatch.setattr(nds.SoundCloudYTDLP, name, forbidden)
    with pytest.raises(TypeError):
        list(call(nds.SoundCloud(session=Site()), limit))


@pytest.mark.parametrize("limit, term", [(None, "scsearchall:x"), ("2", "scsearch2:x")])
def test_ytdlp_search_takes_the_limit(monkeypatch, limit, term):
    seen = []
    monkeypatch.setattr(sys.modules["yt_dlp"].YoutubeDL, "extract_info",
                        lambda self, url, **kwargs: seen.append(url) or {"entries": []})
    list(nds.SoundCloudYTDLP().search_tracks("x", limit=limit))
    assert seen == [term]


@pytest.mark.parametrize("limit, count", [(None, 3), ("2", 2)])
def test_the_page_backend_takes_the_limit(limit, count):
    html = "".join(f'<h2><a href="/b/{n}">{n}</a></h2>' for n in range(3))
    html += "".join(f'<article itemprop="track"><h2 itemprop="name"><a href="/b/{n}">{n}</a></h2></article>'
                    for n in range(3))
    sc = nds.SoundCloudHTML(session=Session(html))
    assert len(list(sc.get_tracks(PROFILE, limit=limit))) == count
    assert list(sc.search_tracks("x", limit=limit))



def test_pages_that_repeat_after_good_items_end_with_them(caplog):
    session = Session(USER, page(TRACK) | {"next_href": "https://api-v2.soundcloud.com/next"})
    found = list(nds.SoundCloud(session=session).get_tracks(PROFILE, limit=50))
    assert [r.work.title for r in found] == ["T", "T"]
    assert len([r for r in caplog.records
                if r.levelno == logging.WARNING and "repeat" in r.getMessage()]) == 1


def test_pages_that_repeat_with_nothing_read_raise():
    with pytest.raises(nds.UnreadableReply):
        list(api(USER, page() | {"next_href": "https://api-v2.soundcloud.com/next"}).get_followers(PROFILE))
