"""A ``limit`` that is an odd number gives what it gave before. Offline.

``BEFORE`` was measured with this file on the parent of the change that added
it: the number of items, or ``TypeError``.
"""
import sys
import types

import pytest

import nuvem_de_som as nds

USER = {"kind": "user", "id": 1, "username": "B", "permalink_url": "https://soundcloud.com/b"}
TRACK = {"kind": "track", "id": 2, "title": "T", "permalink_url": "https://soundcloud.com/b/t",
         "duration": 1000, "user": USER}
PROFILE, SETS = "https://soundcloud.com/b", "https://soundcloud.com/b/sets/s"
HTML = "".join(f'<h2><a href="/b/{n}">{n}</a></h2>' for n in range(4)) + "".join(
    f'<article itemprop="track"><h2 itemprop="name"><a href="/b/{n}">{n}</a></h2></article>'
    for n in range(4))


class Reply:
    status_code, headers, url = 200, {}, "https://soundcloud.com/"

    def __init__(self, body):
        self.body = body
        self.content = self.text = HTML

    def json(self):
        return self.body


class Site:
    """Four of each thing: pages of the API, and one HTML page."""

    def get(self, url, params=None, **kwargs):
        if url.endswith("/resolve"):
            return Reply({"kind": "playlist", "tracks": [TRACK] * 4}
                         if "/sets/" in params["url"] else USER)
        item = (USER if "follow" in url or url.endswith("/users")
                else {"track": TRACK} if "reposts" in url else TRACK)
        return Reply({"collection": [item] * 4})


class YoutubeDL:
    """A yt-dlp with no results."""

    def __init__(self, opts):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def extract_info(self, *args, **kwargs):
        return {"entries": []}


API = lambda: nds.SoundCloudAPI(session=Site())
PAGE = lambda: nds.SoundCloudHTML(session=Site())
ALL = lambda: nds.SoundCloud(session=Site())
CALLS = {
    **{f"api {name}": (API, name, "x") for name in ("search_tracks", "search_people", "search_sets")},
    **{f"api {name}": (API, name, PROFILE)
       for name in ("get_tracks", "get_followers", "get_following", "get_reposts")},
    "api get_tracks of a set": (API, "get_tracks", SETS),
    **{f"html {name}": (PAGE, name, "x") for name in ("search_tracks", "search_people", "search_sets")},
    "html get_tracks": (PAGE, "get_tracks", PROFILE),
    "yt-dlp search_tracks": (nds.SoundCloudYTDLP, "search_tracks", "x"),
    "yt-dlp get_tracks": (nds.SoundCloudYTDLP, "get_tracks", PROFILE),
    **{f"all {name}": (ALL, name, "x") for name in ("search_tracks", "search_people", "search_sets")},
    "all get_tracks": (ALL, "get_tracks", PROFILE),
    "all get_tracks of a set": (ALL, "get_tracks", SETS),
}
VALUES = [0, -1, -2.5, 2.5, float("nan"), float("-inf")]


def outcome(call, limit):
    make, method, argument = CALLS[call]
    try:
        return len(list(getattr(make(), method)(argument, limit=limit)))
    except TypeError:
        return "TypeError"


def set_up(set_attribute, set_module):
    set_attribute(nds, "_CLIENT_ID", "a" * 32)
    set_module("yt_dlp", types.SimpleNamespace(YoutubeDL=YoutubeDL))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    set_up(monkeypatch.setattr, lambda name, module: monkeypatch.setitem(sys.modules, name, module))


BEFORE = {
    "api search_tracks": [4, 4, 4, 4, 4, 4],
    "api search_people": [4, 4, 4, 4, 4, 4],
    "api search_sets": [4, 4, 4, 4, 4, 4],
    "api get_tracks": [0, 0, 0, 3, 0, 0],
    "api get_followers": [0, 0, 0, 3, 0, 0],
    "api get_following": [0, 0, 0, 3, 0, 0],
    "api get_reposts": [0, 0, 0, 3, 0, 0],
    "api get_tracks of a set": [0, 3, "TypeError", "TypeError", "TypeError", "TypeError"],
    "html search_tracks": [0, 0, 0, 3, 8, 0],
    "html search_people": [0, 0, 0, 3, 8, 0],
    "html search_sets": [0, 0, 0, 3, 8, 0],
    "html get_tracks": [0, 0, 0, 3, 4, 0],
    "yt-dlp search_tracks": [0, 0, 0, 0, 0, 0],
    "yt-dlp get_tracks": [0, 0, 0, 0, 0, 0],
    "all search_tracks": [4, 4, 4, 4, 4, 4],
    "all search_people": [4, 4, 4, 4, 4, 4],
    "all search_sets": [4, 4, 4, 4, 4, 4],
    "all get_tracks": [0, 0, 0, 3, 4, 0],
    "all get_tracks of a set": [0, 3, "TypeError", 3, 4, "TypeError"],
}


@pytest.mark.parametrize("call", CALLS)
def test_an_odd_number_gives_what_it_gave(call):
    assert [outcome(call, limit) for limit in VALUES] == BEFORE[call]


@pytest.mark.parametrize("call", CALLS)
def test_infinity_is_no_limit(call):
    assert outcome(call, float("inf")) == outcome(call, None) != "TypeError"


@pytest.mark.parametrize("call", CALLS)
def test_a_number_as_text_is_that_number(call):
    for text in ("-1", "2.5", "nan", "inf"):
        assert outcome(call, text) == outcome(call, float(text)), text


if __name__ == "__main__":
    set_up(setattr, sys.modules.__setitem__)
    for name in CALLS:
        print(f'    "{name}": {[outcome(name, limit) for limit in VALUES]},'.replace("'", '"'))
