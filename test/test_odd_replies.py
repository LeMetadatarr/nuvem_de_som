"""A reply with an odd value gives results or a SoundCloudError. Offline."""
import copy
import glob
import json
import random
import sys
import types
from pathlib import Path

import pytest
import requests
import yaml

import nuvem_de_som as nds

USER = {"kind": "user", "id": 1, "username": "B", "permalink_url": "https://soundcloud.com/b",
        "avatar_url": "https://i.example/a.jpg", "country_code": "PT", "followers_count": 3}
TRACK = {"kind": "track", "id": 2, "title": "T", "permalink_url": "https://soundcloud.com/b/t",
         "permalink": "t", "duration": 1000, "user": USER, "genre": "Rock", "tag_list": "a b",
         "license": "cc-by", "display_date": "2020-01-02T00:00:00Z", "artwork_url": "https://i.example/t.jpg",
         "policy": "ALLOW", "access": "playable",
         "media": {"transcodings": [{"url": "https://api-v2.soundcloud.com/media/1", "quality": "sq",
                                     "snipped": False,
                                     "format": {"protocol": "progressive", "mime_type": "audio/mpeg"}}]}}
SET = {"kind": "playlist", "id": 3, "title": "S", "permalink_url": "https://soundcloud.com/b/sets/s",
       "user": USER, "tracks": [TRACK, {"id": 5}], "display_date": "2020-01-02T00:00:00Z"}
ALBUM_TRACK = "https://soundcloud.com/b/t"


@pytest.fixture(autouse=True)
def client_id(monkeypatch):
    monkeypatch.setattr(nds, "_CLIENT_ID", "a" * 32)


class Session:
    """Gives the replies in turn, then the last one again."""

    def __init__(self, *replies):
        self.replies = list(replies)

    def get(self, url, **kwargs):
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        response = requests.Response()
        response.status_code = 200
        response._content = reply.encode() if isinstance(reply, str) else json.dumps(reply).encode()
        return response


def api(*replies):
    return nds.SoundCloudAPI(session=Session(*replies))


def page(*items):
    return {"collection": list(items)}


# --- the eight cases of the issue ------------------------------------------

@pytest.mark.parametrize("odd", [None, "x", ["x"], TRACK | {"title": 7}])
def test_one_odd_item_is_left_out(caplog, odd):
    found = list(api(page(TRACK, odd)).search_tracks("x"))
    assert [r.work.title for r in found] == ["T"]
    assert "left out" in caplog.text


@pytest.mark.parametrize("change", [{"duration": "x"}, {"created_at": "yesterday!!", "display_date": None},
                                    {"display_date": "2020-13-45T00:00:00Z"}, {"display_date": 5}])
def test_an_unknown_date_or_duration_is_none(change):
    [found] = api(page(TRACK | change)).search_tracks("x")
    assert found.work.title == "T"
    assert (found.work.runtime is None) == ("duration" in change)
    assert found.release_date == (None if "duration" not in change else "2020-01-02")


@pytest.mark.parametrize("call, replies", [
    (lambda sc: sc.search_tracks("x"), [page(None, "x")]),
    (lambda sc: sc.get_tracks("https://soundcloud.com/b"), [{"kind": "user"}]),
    (lambda sc: sc.get_tracks("https://soundcloud.com/b/sets/s"),
     [{"kind": "playlist", "tracks": [{"id": 5}]}, [{"title": "y"}]]),
    (lambda sc: sc.get_tracks("https://soundcloud.com/b/sets/s"), [{"kind": "playlist", "id": 3}]),
    (lambda sc: sc.get_tracks("https://soundcloud.com/b"), [{"id": 3}]),
], ids=["all items odd", "user without id", "batch item without id", "set without tracks", "no kind"])
def test_what_cannot_be_read_is_unreadable(call, replies):
    with pytest.raises(nds.UnreadableReply):
        list(call(api(*replies)))


def test_a_set_with_no_tracks_stays_empty():
    assert list(api(SET | {"tracks": []}).get_tracks("https://soundcloud.com/b/sets/s")) == []


def test_a_null_format_is_no_raw_error():
    track = TRACK | {"media": {"transcodings": [{"url": "https://api-v2.soundcloud.com/m", "format": None}]}}
    url = api(track, {"url": "https://cdn.example/1"}).resolve_stream(ALBUM_TRACK)
    assert url == "https://cdn.example/1"


def test_an_odd_single_item_is_unreadable_with_its_cause_and_no_token():
    with pytest.raises(nds.UnreadableReply) as error:
        api(TRACK | {"title": ["s-Dummy123?secret_token=s-Dummy123"]}).resolve_track(
            ALBUM_TRACK + "/s-Dummy123")
    assert isinstance(error.value.__cause__, ValueError)
    assert "Dummy123" not in str(error.value) + str(error.value.__cause__)


def test_a_wrong_argument_stays_a_value_error():
    with pytest.raises(ValueError):
        api(TRACK).resolve_stream(ALBUM_TRACK, prefer="x")


# --- one value of a reply replaced at a time --------------------------------

ODD = [None, "x", 7, ["x"]]


def paths(value, at=()):
    items = (value.items() if isinstance(value, dict)
             else enumerate(value) if isinstance(value, list) else ())
    for key, child in items:
        yield at + (key,)
        yield from paths(child, at + (key,))


def mutations(reply, count, seed):
    """*count* copies of *reply*, each with one value replaced."""
    every = [(path, odd) for path in paths(reply) for odd in ODD]
    for path, odd in [((), odd) for odd in ODD] + random.Random(seed).sample(every, min(count, len(every))):
        if not path:
            yield path, odd, odd
            continue
        changed = copy.deepcopy(reply)
        target = changed
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = odd
        yield path, odd, changed


def survives(call, replies, position, count=250, seed=20261223):
    """Mutate the reply at *position*; *call* gives results or a SoundCloudError."""
    broken = []
    for path, odd, changed in mutations(replies[position], count, seed):
        mutated = [*replies[:position], changed, *replies[position + 1:]]
        try:
            result = call(api(*mutated))
            if not isinstance(result, str):
                list(result) if hasattr(result, "__next__") else result
        except nds.SoundCloudError:
            pass
        except Exception as exc:
            broken.append((path, odd, type(exc).__name__, str(exc)[:80]))
    assert not broken, broken[:8]


PROFILE, SETS = "https://soundcloud.com/b", "https://soundcloud.com/b/sets/s"
CALLS = {
    "search tracks": (lambda sc: list(sc.search_tracks("x")), [page(TRACK, TRACK)], 0),
    "search people": (lambda sc: list(sc.search_people("x")), [page(USER, USER)], 0),
    "search sets": (lambda sc: list(sc.search_sets("x")), [page(SET, SET)], 0),
    "tracks of a user": (lambda sc: list(sc.get_tracks(PROFILE, limit=3)), [USER, page(TRACK)], 0),
    "tracks of a user, page": (lambda sc: list(sc.get_tracks(PROFILE, limit=3)),
                               [USER, page(TRACK) | {"next_href": None}], 1),
    "tracks of a set": (lambda sc: list(sc.get_tracks(SETS)), [SET, [TRACK | {"id": 5}]], 0),
    "tracks of a set, batch": (lambda sc: list(sc.get_tracks(SETS)), [SET, [TRACK | {"id": 5}]], 1),
    "stream": (lambda sc: sc.resolve_stream(ALBUM_TRACK), [TRACK, {"url": "https://cdn.example/1"}], 0),
    "stream, address": (lambda sc: sc.resolve_stream(ALBUM_TRACK),
                        [TRACK, {"url": "https://cdn.example/1"}], 1),
    "user": (lambda sc: sc.resolve_user(PROFILE), [USER], 0),
    "track": (lambda sc: sc.resolve_track(ALBUM_TRACK), [TRACK], 0),
    "followers": (lambda sc: list(sc.get_followers(PROFILE, limit=3)), [USER, page(USER, USER)], 1),
    "following": (lambda sc: list(sc.get_following(PROFILE, limit=3)), [USER, page(USER)], 1),
    "reposts": (lambda sc: list(sc.get_reposts(PROFILE, limit=3)), [USER, page({"track": TRACK})], 1),
    "reposts, profile": (lambda sc: list(sc.get_reposts(PROFILE)), [USER, page({"track": TRACK})], 0),
    "crawl": (lambda sc: list(sc.crawl([PROFILE], max_artists=1)), [USER, USER, page(USER), USER, page(USER)], 2),
}


@pytest.mark.parametrize("name", CALLS)
def test_one_odd_value_of_a_reply(name):
    survives(*CALLS[name])


def cassettes():
    """The JSON bodies that SoundCloud sent, from the recorded tests."""
    found = {}
    for path in glob.glob(str(Path(__file__).parent / "cassettes/test_api_vcr/*.yaml")):
        for number, one in enumerate(yaml.safe_load(Path(path).read_text(encoding="utf-8"))["interactions"]):
            try:
                found[f"{Path(path).stem}-{number}"] = json.loads(one["response"]["body"]["string"])
            except (ValueError, TypeError):
                continue
    return found


SAVED = cassettes()
PARSERS = [
    lambda sc: list(sc.search_tracks("x")), lambda sc: list(sc.search_people("x")),
    lambda sc: list(sc.search_sets("x")), lambda sc: list(sc.get_tracks(PROFILE, limit=3)),
    lambda sc: sc.resolve_stream(ALBUM_TRACK), lambda sc: sc.resolve_user(PROFILE),
    lambda sc: sc.resolve_track(ALBUM_TRACK),
]


@pytest.mark.parametrize("name", sorted(SAVED))
def test_one_odd_value_of_a_saved_reply(name):
    assert SAVED, "no saved reply was read"
    for call in PARSERS:
        survives(call, [SAVED[name]], 0, count=40)


# --- the HTML and yt-dlp backends ------------------------------------------

def ytdlp(monkeypatch, info):
    class YoutubeDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, *args, **kwargs):
            return info

    monkeypatch.setitem(sys.modules, "yt_dlp", types.SimpleNamespace(YoutubeDL=YoutubeDL))
    return nds.SoundCloudYTDLP()


ENTRY = {"id": "2", "title": "T", "url": PROFILE + "/t", "uploader": "B", "duration": 3,
         "thumbnail": "https://i.example/t.jpg"}
INFO = {"entries": [ENTRY, ENTRY], "uploader": "B", "title": "T", "webpage_url": ALBUM_TRACK,
        "formats": [{"url": "https://cdn.example/1", "protocol": "https", "format_id": "http"}]}


@pytest.mark.parametrize("call", [
    lambda sc: list(sc.search_tracks("x")), lambda sc: list(sc.get_tracks(PROFILE)),
    lambda sc: sc.resolve_stream(ALBUM_TRACK), lambda sc: sc.resolve_user(PROFILE),
    lambda sc: sc.resolve_track(ALBUM_TRACK),
])
def test_one_odd_value_of_ytdlp(monkeypatch, call):
    for path, odd, changed in mutations(INFO, 200, 20261223):
        try:
            call(ytdlp(monkeypatch, changed))
        except nds.SoundCloudError:
            pass
        except Exception as exc:
            pytest.fail(f"{path} {odd!r}: {type(exc).__name__}: {exc}")


def test_ytdlp_leaves_out_an_odd_entry(monkeypatch):
    found = list(ytdlp(monkeypatch, {"entries": [None, ENTRY]}).search_tracks("x"))
    assert [r.work.title for r in found] == ["T"]


@pytest.mark.parametrize("data", [None, "x", 7, ["x"], {"name": 7}, {"author": "x"}, {"name": ["x"]}])
@pytest.mark.parametrize("call", [
    lambda sc: sc.resolve_user(PROFILE), lambda sc: sc.resolve_track(ALBUM_TRACK),
    lambda sc: sc.get_track_meta(ALBUM_TRACK),
])
def test_odd_data_on_a_page(call, data):
    html = f'<script type="application/ld+json">{json.dumps(data)}</script>'
    try:
        call(nds.SoundCloudHTML(session=Session(html)))
    except nds.SoundCloudError:
        pass
