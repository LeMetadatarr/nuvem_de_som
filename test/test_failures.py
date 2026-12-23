"""A failed request raises, a failed profile is tried again, a cut or HLS download leaves no file."""
import json
import logging
from unittest.mock import patch

import pytest
import requests

import nuvem_de_som as nds
from nuvem_de_som import dataset

PROFILE = "https://soundcloud.com/a"


class Session:
    """Answers each URL with ``reply(url, params)``: a status and a body."""

    def __init__(self, reply):
        self.reply = reply

    def get(self, url, params=None, **kwargs):
        status, body = self.reply(url, params or {})
        response = requests.Response()
        response.status_code, response.url = status, url
        response._content = json.dumps(body).encode()
        return response


def answering(status, body=None):
    return Session(lambda url, params: (status, body or {}))


def user(url):
    return {"kind": "user", "id": 1, "username": "A", "permalink_url": url}


def good(url, params):
    if url.endswith("/resolve"):
        return 200, user(params["url"])
    return 200, {"collection": []}


@pytest.fixture(autouse=True)
def client_id(monkeypatch):
    monkeypatch.setattr(nds, "_CLIENT_ID", "x")


CALLS = [
    lambda sc: list(sc.search_tracks("q")),
    lambda sc: list(sc.get_tracks(PROFILE)),
    lambda sc: sc.resolve_user(PROFILE),
    lambda sc: sc.resolve_track(PROFILE),
    lambda sc: sc.resolve_stream(PROFILE),
    lambda sc: list(sc.get_followers(PROFILE)),
    lambda sc: list(sc.get_following(PROFILE)),
    lambda sc: list(sc.get_reposts(PROFILE)),
    lambda sc: list(sc.crawl([PROFILE])),
]


@pytest.mark.parametrize("call", CALLS)
def test_a_server_error_raises(call):
    with pytest.raises((requests.HTTPError, RuntimeError)):
        call(nds.SoundCloudAPI(session=answering(500)))


@pytest.mark.parametrize("call, empty", [
    (lambda sc: sc.resolve_user(PROFILE), None),
    (lambda sc: sc.resolve_track(PROFILE), None),
    (lambda sc: sc.resolve_stream(PROFILE), None),
    (lambda sc: list(sc.get_followers(PROFILE)), []),
    (lambda sc: list(sc.get_reposts(PROFILE)), []),
])
def test_a_missing_item_stays_empty(call, empty):
    assert call(nds.SoundCloudAPI(session=answering(404))) == empty


def test_an_empty_answer_stays_empty():
    assert list(nds.SoundCloudAPI(session=answering(200, {"collection": []}))
                .search_tracks("q")) == []


@pytest.mark.parametrize("method", ["search_tracks", "resolve_user"])
def test_the_orchestrator_raises_when_no_backend_answers(method):
    sc = nds.SoundCloud(session=answering(500))
    with patch.object(nds, "_ydl_import", side_effect=ImportError("no yt-dlp")):
        with pytest.raises(requests.HTTPError):
            result = getattr(sc, method)(PROFILE)
            list(result or [])


def test_the_orchestrator_keeps_an_empty_answer():
    sc = nds.SoundCloud(session=answering(200, {"collection": []}))
    with patch.object(nds.SoundCloudYTDLP, "search_tracks", side_effect=OSError), \
            patch.object(nds.SoundCloudHTML, "search_tracks", side_effect=OSError):
        assert list(sc.search_tracks("q")) == []


def export(out, reply, seeds, delay=0):
    api = nds.SoundCloudAPI(session=Session(reply))
    with patch.object(dataset, "SoundCloudAPI", return_value=api):
        return dataset.export_jsonl(out, seeds=seeds, delay=delay)


@pytest.mark.parametrize("broken", ["/resolve", "/followers", "/followings"])
def test_a_failed_profile_is_tried_in_the_next_run(tmp_path, broken):
    out = tmp_path / "out.jsonl"

    def failing(url, params):
        return (500, {}) if url.endswith(broken) else good(url, params)

    with pytest.raises(RuntimeError, match=PROFILE):
        export(out, failing, [PROFILE])
    assert PROFILE not in (tmp_path / "out.jsonl.seen").read_text()
    assert export(out, good, [PROFILE]) == 1
    assert export(out, good, [PROFILE]) == 0
    assert len(out.read_text().splitlines()) == 1


@pytest.mark.xfail(strict=True, reason="the crawl frontier is not saved: a failed "
                                       "follower of a seen profile is not found again")
def test_a_failed_follower_is_tried_in_the_next_run(tmp_path):
    out = tmp_path / "out.jsonl"
    follower = "https://soundcloud.com/b"

    def graph(broken):
        def reply(url, params):
            if params.get("url") == follower and broken:
                return 500, {}
            if url.endswith("/followers"):
                return 200, {"collection": [user(follower)]}
            return good(url, params)
        return reply

    with pytest.raises(RuntimeError):
        export(out, graph(True), [PROFILE])
    assert export(out, graph(False), [PROFILE]) == 1


def test_the_seen_record_survives_a_stop(tmp_path):
    with patch("time.sleep", side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            export(tmp_path / "out.jsonl", good, [PROFILE], delay=1)
    assert (tmp_path / "out.jsonl.seen").read_text() == PROFILE + "\n"


class Stream:
    def __init__(self, chunks, headers=None):
        self.chunks, self.headers = chunks, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


def download(tmp_path, stream):
    api = nds.SoundCloudAPI(session=answering(200, {"title": "t"}))
    with patch.object(api, "resolve_stream", return_value="https://cdn.example/x"), \
            patch.object(nds.requests, "get", return_value=stream):
        return api.download_track(PROFILE, output_dir=str(tmp_path))


@pytest.mark.parametrize("stream, error", [
    (Stream([b"#EXTM3U\n#EXTINF:1,\nx.mp3\n"]), RuntimeError),
    (Stream([b"ab", requests.ConnectionError("dropped")]), requests.ConnectionError),
    (Stream([b"ab"], {"Content-Length": "4"}), RuntimeError),
])
def test_a_bad_download_leaves_no_file(tmp_path, stream, error):
    with pytest.raises(error):
        download(tmp_path, stream)
    assert list(tmp_path.iterdir()) == []


def test_a_whole_download_has_its_final_name(tmp_path):
    path = download(tmp_path, Stream([b"ab", b"cd"], {"Content-Length": "4"}))
    assert [p.name for p in tmp_path.iterdir()] == ["t.mp3"] == [path.name]
    assert path.read_bytes() == b"abcd"


def test_a_set_gets_the_tracks_that_it_names_by_id(caplog):
    def reply(url, params):
        if url.endswith("/tracks"):
            return 200, [{"id": 2, "title": "two"}]
        return 200, {"kind": "playlist", "tracks": [{"id": 1, "title": "one"}, {"id": 2}, {"id": 3}]}

    with caplog.at_level(logging.WARNING):
        tracks = list(nds.SoundCloudAPI(session=Session(reply)).get_tracks(PROFILE))
    assert [t.work.title for t in tracks] == ["one", "two"]
    assert "1 of 3 tracks" in caplog.text
