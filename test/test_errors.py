"""The library raises its own errors, with no client_id; a track of a set keeps
its own artist page; a restricted stream is not given as a full one."""
import copy
import json
import pickle
import traceback

import pytest
import requests

import nuvem_de_som as nds

KEY = "dummyclientid0000000000000000000"
RESOLVE = "https://api-v2.soundcloud.com/resolve"


@pytest.fixture(autouse=True)
def client_id(monkeypatch):
    monkeypatch.setattr(nds, "_CLIENT_ID", KEY)
    monkeypatch.setattr(nds, "_fetch_client_id", lambda session=None, timeout=None: KEY)


class Session:
    """Answers each GET with ``reply(url)``: (status, body) or an exception."""

    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def get(self, url, params=None, **kw):
        self.calls.append(url)
        out = self.reply(url)
        full = requests.Request("GET", url, params=params).prepare().url
        if isinstance(out, type):
            raise out(f"Max retries exceeded with url: {full}")
        status, body = out
        resp = requests.Response()
        resp.status_code, resp.url = status, full
        resp.headers["Retry-After"] = "7"
        resp._content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return resp


def api(reply):
    return nds.SoundCloudAPI(session=Session(reply))


def printed(exc):
    """The text of the error and of each error that a traceback shows with it."""
    seen = []
    while exc:
        seen.append("".join(traceback.format_exception_only(exc)))
        exc = exc.__cause__ or exc.__context__
    return "".join(seen)


@pytest.mark.parametrize("status, kind", [
    (404, "NotFound"), (401, "AccessDenied"), (403, "AccessDenied"),
    (429, "Unavailable"), (503, "Unavailable"), (400, "UnreadableReply"),
])
def test_an_error_status_raises_the_library_error_without_the_key(status, kind):
    with pytest.raises(Exception) as exc:
        api(lambda url: (status, {})).resolve_track("https://soundcloud.com/a/b")
    assert type(exc.value).__name__ == kind
    assert str(exc.value) == (
        f"SoundCloud /resolve https://soundcloud.com/a/b: HTTP {status}")
    assert KEY not in printed(exc.value)
    assert "client_id" not in printed(exc.value)


def test_unavailable_has_status_and_retry_after():
    with pytest.raises(nds.Unavailable) as exc:
        api(lambda url: (429, {})).resolve_user("https://soundcloud.com/a")
    assert (exc.value.status, exc.value.retry_after) == (429, 7.0)


@pytest.mark.parametrize("failure", [requests.ConnectionError, requests.Timeout,
                                     RuntimeError])
def test_no_answer_keeps_the_key_out_of_the_cause(failure):
    with pytest.raises(Exception) as exc:
        api(lambda url: failure).resolve_user("https://soundcloud.com/a")
    assert type(exc.value).__name__ == "Unavailable"
    assert type(exc.value.__cause__) is failure
    assert "Max retries exceeded" in str(exc.value.__cause__)
    assert KEY not in printed(exc.value)
    assert "client_id=" not in printed(exc.value)


def test_a_private_link_token_stays_out_of_the_error():
    with pytest.raises(Exception) as exc:
        api(lambda url: (404, {})).resolve_track(
            "https://soundcloud.com/a/b/s-Dummy123?si=dummy")
    assert "Dummy123" not in printed(exc.value)
    assert "si=dummy" not in printed(exc.value)


def test_a_reply_that_is_not_json_is_unreadable():
    with pytest.raises(Exception) as exc:
        api(lambda url: (200, b"<html>")).resolve_track("https://soundcloud.com/a/b")
    assert type(exc.value).__name__ == "UnreadableReply"


def test_the_download_error_has_no_signed_query(monkeypatch, tmp_path):
    sc = nds.SoundCloudAPI(session=Session(lambda url: (404, {})))
    monkeypatch.setattr(sc, "resolve_stream", lambda *a, **kw:
                        nds.StreamURL("https://cdn.example/x.mp3?Signature=dummysignature"))
    cdn = Session(lambda url: requests.ConnectionError)
    monkeypatch.setattr(nds.requests, "get", cdn.get)
    with pytest.raises(Exception) as exc:
        sc.download_track("https://soundcloud.com/a/b", output_dir=str(tmp_path))
    assert type(exc.value).__name__ == "Unavailable"
    assert "dummysignature" not in printed(exc.value)


def test_each_track_of_a_set_has_its_own_artist_page():
    def track(n, name):
        return {"kind": "track", "id": n, "title": f"t{n}", "permalink_url":
                f"https://soundcloud.com/{name}/t{n}",
                "user": {"username": name, "id": n,
                         "permalink_url": f"https://soundcloud.com/{name}"}}

    playlist = {"kind": "playlist", "id": 9, "title": "set",
                "permalink_url": "https://soundcloud.com/owner/sets/s",
                "user": {"username": "owner", "id": 3,
                         "permalink_url": "https://soundcloud.com/owner"},
                "tracks": [track(1, "ana"), track(2, "rui")]}
    search = {"collection": [playlist]}

    def reply(url):
        return 200, search if "search" in url else playlist

    want = [("ana", "https://soundcloud.com/ana"),
            ("rui", "https://soundcloud.com/rui")]

    def got(releases):
        return [(r.work.credits[0].entity.name, r.work.extra["artist_url"])
                for r in releases]

    assert got(api(reply).get_tracks("https://soundcloud.com/owner/sets/s")) == want
    found = next(iter(api(reply).search_sets("set")))
    assert [a.work.extra["artist_url"] for a in found.work.tracklist] == [
        url for _, url in want]


def stream_track(protocols=("progressive",), snipped=False, **fields):
    return {"kind": "track", "id": 1, "title": "t", "user": {"username": "u"},
            "media": {"transcodings": [
                {"url": f"https://api-v2.soundcloud.com/media/{p}",
                 "snipped": snipped, "format": {"protocol": p}}
                for p in protocols]}, **fields}


def stream_api(track):
    def reply(url):
        if url == RESOLVE:
            return 200, track
        return 200, {"url": "https://cdn.example/" + url.rsplit("/", 1)[1]}
    return api(reply)


@pytest.mark.parametrize("track, reason", [
    (stream_track(snipped=True), "preview"),
    (stream_track(policy="SNIP"), "preview"),
    (stream_track(access="preview"), "preview"),
    (stream_track(policy="BLOCK"), "blocked"),
    (stream_track(("ctr-encrypted-hls", "cbc-encrypted-hls")), "encrypted"),
])
def test_a_restricted_stream_is_given_with_its_name(track, reason, caplog):
    url = stream_api(track).resolve_stream("https://soundcloud.com/a/b")
    assert url.startswith("https://cdn.example/")
    assert url.restriction == reason
    assert f"only a restricted stream ({reason})" in caplog.text
    sc = stream_api(track)
    with pytest.raises(Exception) as exc:
        sc.resolve_stream("https://soundcloud.com/a/b", allow_restricted=False)
    assert type(exc.value).__name__ == "StreamRestricted"
    assert exc.value.reason == reason
    assert sc.session.calls == [RESOLVE]
    release = sc.resolve_track("https://soundcloud.com/a/b")
    assert release.work.extra["restriction"] == reason


def test_a_full_stream_comes_before_an_encrypted_one(caplog):
    sc = stream_api(stream_track(("ctr-encrypted-hls", "hls")))
    url = sc.resolve_stream("https://soundcloud.com/a/b")
    assert (url, url.restriction) == ("https://cdn.example/hls", "")
    assert "restricted" not in caplog.text
    assert "restriction" not in sc.resolve_track("https://soundcloud.com/a/b").work.extra


class Audio:
    status_code, headers = 200, {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, chunk_size):
        return [b"abc"]


def test_a_preview_is_saved_with_its_name(monkeypatch, tmp_path, caplog):
    sc = stream_api(stream_track(snipped=True))
    monkeypatch.setattr(nds.requests, "get", lambda url, **kw: Audio())
    path = sc.download_track("https://soundcloud.com/a/b", output_dir=str(tmp_path))
    assert (path.read_bytes(), path.restriction) == (b"abc", "preview")
    assert "only a restricted stream (preview)" in caplog.text
    with pytest.raises(Exception) as exc:
        sc.download_track("https://soundcloud.com/a/b", output_dir=str(tmp_path),
                          allow_restricted=False)
    assert type(exc.value).__name__ == "StreamRestricted"


def test_a_track_with_no_stream_is_not_found():
    with pytest.raises(Exception) as exc:
        stream_api(stream_track(())).resolve_stream("https://soundcloud.com/a/b")
    assert type(exc.value).__name__ == "NotFound"


def test_the_orchestrator_asks_the_next_backend_after_not_found():
    sc = nds.SoundCloud(session=Session(lambda url: (404, {})))
    sc._chain[1:] = [type("Other", (), {"resolve_track": lambda self, url: "R"})()]
    assert sc.resolve_track("https://soundcloud.com/a/b") == "R"
    sc._chain[1:] = []
    with pytest.raises(Exception) as exc:
        sc.resolve_track("https://soundcloud.com/a/b")
    assert type(exc.value).__name__ == "NotFound"


def test_nds_download_prints_the_error(monkeypatch):
    from click.testing import CliRunner

    from nuvem_de_som.cli import cli

    def download_track(self, url, output_dir=".", verbose=False):
        raise nds.NotFound("stream of u: the track has no stream")

    monkeypatch.setattr(nds.SoundCloudAPI, "download_track", download_track)
    result = CliRunner().invoke(cli, ["--backend", "api", "download", "u"], obj={})
    assert result.exit_code == 1
    assert "Download failed: stream of u: the track has no stream" in result.output


def ytdlp(monkeypatch, result):
    """A fake yt-dlp whose extract_info returns or raises *result*."""
    class YoutubeDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, url, download):
            if isinstance(result, Exception):
                raise result
            return result

    monkeypatch.setattr(nds, "_ydl_import",
                        lambda: type("yt_dlp", (), {"YoutubeDL": YoutubeDL}))
    return nds.SoundCloudYTDLP()


@pytest.mark.parametrize("text, kind", [
    ("HTTP Error 404: Not Found", "NotFound"),
    ("HTTP Error 503: Service Unavailable", "Unavailable"),
    ("Unable to extract data", "Unavailable"),
])
def test_a_ytdlp_failure_raises_the_library_error(monkeypatch, text, kind):
    failure = Exception(f"{text} ({RESOLVE}?client_id={KEY})")
    sc = ytdlp(monkeypatch, failure)
    with pytest.raises(Exception) as exc:
        sc.resolve_stream("https://soundcloud.com/a/b")
    assert type(exc.value).__name__ == kind
    assert KEY not in printed(exc.value)


def test_ytdlp_gives_a_preview_with_its_name(monkeypatch, caplog):
    sc = ytdlp(monkeypatch, {"formats": [
        {"format_id": "http_mp3_128_preview", "protocol": "https",
         "url": "https://cdn.example/preview"}]})
    url = sc.resolve_stream("https://soundcloud.com/a/b")
    assert (url, url.restriction) == ("https://cdn.example/preview", "preview")
    assert "only a restricted stream (preview)" in caplog.text
    with pytest.raises(Exception) as exc:
        sc.resolve_stream("https://soundcloud.com/a/b", allow_restricted=False)
    assert type(exc.value).__name__ == "StreamRestricted"


GONE, OK = "https://soundcloud.com/gone", "https://soundcloud.com/ok"


class ByProfile:
    """Answers with the status of each profile address; followers can fail."""

    def __init__(self, followers=200):
        self.followers = followers

    def get(self, url, params=None, **kw):
        resp = requests.Response()
        profile = (params or {}).get("url")
        if url == RESOLVE:
            resp.status_code = 404 if profile == GONE else 200
            body = {"kind": "user", "id": 1, "username": "ok", "permalink_url": profile}
        else:
            resp.status_code = self.followers if url.endswith("/followers") else 200
            body = {"collection": []}
        resp._content = json.dumps(body).encode()
        return resp


def test_the_flat_crawl_skips_a_missing_seed():
    sc = nds.SoundCloud(session=ByProfile())
    sc._chain[1:] = []
    assert [e.extra["artist_url"] for e in sc.crawl([GONE, OK])] == [OK]


def test_the_flat_crawl_reports_an_unreadable_page_at_the_end(monkeypatch):
    sc = nds.SoundCloudHTML(session=ByProfile())
    blank = "https://soundcloud.com/blank"

    def soup(url):
        name = "" if url == blank else '<meta property="og:title" content="ok">'
        return nds.BeautifulSoup(name, "html.parser")

    monkeypatch.setattr(sc, "_get_soup", soup)
    found = []
    with pytest.raises(nds.Unavailable, match="blank"):
        for entity in sc.crawl([blank, OK]):
            found.append(entity.extra["artist_url"])
    assert found == [OK]


def test_a_missing_followers_endpoint_is_a_failure_of_the_crawl():
    seen = set()
    with pytest.raises(nds.Unavailable, match="followers"):
        list(api_of(ByProfile(followers=404)).crawl([OK], seen=seen))
    assert seen == set()


def api_of(session):
    return nds.SoundCloudAPI(session=session)


def test_a_private_token_stays_out_of_the_log(monkeypatch, caplog, tmp_path):
    private = "https://soundcloud.com/a/sets/x/s-Dummy123"
    playlist = {"kind": "playlist", "tracks": [{"id": 1}]}
    session = Session(lambda url: (200, [] if url.endswith("/tracks") else playlist))
    assert list(api_of(session).get_tracks(private)) == []
    assert "have no data" in caplog.text

    sc = nds.SoundCloud(session=session)

    def fail(url, **kw):
        raise nds.UnreadableReply("only an HLS stream")

    monkeypatch.setattr(sc._api, "download_track", fail)
    monkeypatch.setattr(sc._ytdlp, "download_track", lambda url, **kw: None)
    with caplog.at_level("DEBUG", logger="nuvem_de_som"):
        sc.download_track(private, output_dir=str(tmp_path))
    assert "API download failed" in caplog.text
    assert "Dummy123" not in caplog.text


@pytest.mark.parametrize("bad", [None, []])
def test_a_transcoding_reply_of_another_shape_goes_to_the_next(bad):
    track = stream_track(("progressive", "hls"))

    def reply(url):
        if url == RESOLVE:
            return 200, track
        return 200, bad if url.endswith("progressive") else {"url": "https://cdn.example/ok"}

    assert api(reply).resolve_stream("https://soundcloud.com/a/b") == "https://cdn.example/ok"


def test_a_saved_path_keeps_its_restriction_when_copied(tmp_path):
    saved = nds.DownloadedTrack(tmp_path / "x.mp3")
    saved.restriction = "preview"
    for other in (copy.copy(saved), copy.deepcopy(saved),
                  pickle.loads(pickle.dumps(saved))):
        assert (other, other.restriction) == (saved, "preview")


PRIVATE = "https://soundcloud.com/a/demo/s-Dummy123"


class Saved:
    status_code, headers = 200, {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, chunk_size):
        return [b"abc"]


def save(monkeypatch, tmp_path, url, resource):
    sc = api_of(Session(lambda u: resource))
    monkeypatch.setattr(sc, "resolve_stream",
                        lambda *a, **kw: nds.StreamURL("https://cdn.example/x"))
    monkeypatch.setattr(nds.requests, "get", lambda u, **kw: Saved())
    return sc.download_track(url, output_dir=str(tmp_path))


@pytest.mark.parametrize("resource", [(200, {"id": 7}), (200, {}), (404, {})])
def test_the_file_of_a_private_track_has_no_token(monkeypatch, tmp_path, caplog, resource):
    other = PRIVATE.replace("/a/", "/b/")
    with caplog.at_level("DEBUG", logger="nuvem_de_som"):
        path = save(monkeypatch, tmp_path, PRIVATE, resource)
    assert path.name.startswith("demo") and path.suffix == ".mp3"
    assert "Dummy123" not in path.name + caplog.text
    if resource != (200, {"id": 7}):  # one id is one track
        assert save(monkeypatch, tmp_path, other, resource).name != path.name


def test_a_private_track_is_named_by_its_id(monkeypatch, tmp_path):
    assert save(monkeypatch, tmp_path, PRIVATE, (200, {"id": 7})).name == "demo-7.mp3"


def test_a_ytdlp_search_error_has_no_token(monkeypatch):
    sc = ytdlp(monkeypatch, Exception("HTTP Error 503"))
    with pytest.raises(nds.Unavailable) as exc:
        list(sc.search_tracks(PRIVATE + "?si=dummy"))
    assert "Dummy123" not in printed(exc.value)


@pytest.mark.parametrize("body", [None, [], "text"])
@pytest.mark.parametrize("call", [
    lambda sc: sc.resolve_track("https://soundcloud.com/a/b"),
    lambda sc: list(sc.search_tracks("q")),
    lambda sc: list(sc.get_followers("https://soundcloud.com/a")),
])
def test_a_reply_of_another_shape_is_unreadable(call, body):
    with pytest.raises(nds.UnreadableReply):
        call(api(lambda url: (200, body)))


@pytest.mark.parametrize("body", [{}, {"collection": None}, {"collection": "x"}])
@pytest.mark.parametrize("name", ["search_tracks", "search_people", "search_sets"])
def test_a_search_reply_without_a_list_is_unreadable(name, body):
    with pytest.raises(nds.UnreadableReply):
        list(getattr(api(lambda url: (200, body)), name)("q"))


@pytest.mark.parametrize("name", ["search_tracks", "search_people", "search_sets"])
def test_an_empty_search_stays_empty(name):
    assert list(getattr(api(lambda url: (200, {"collection": []})), name)("q")) == []


def test_a_later_page_without_a_list_fails_after_the_earlier_items():
    def reply(url):
        if url == RESOLVE:
            return 200, {"kind": "user", "id": 1}
        if url.endswith("/page2"):
            return 200, {}
        return 200, {"collection": [{"username": "u", "permalink_url": "https://soundcloud.com/u"}],
                     "next_href": "https://api-v2.soundcloud.com/page2"}

    pages = api(reply).get_followers("https://soundcloud.com/a")
    assert next(pages).extra["artist_url"] == "https://soundcloud.com/u"
    with pytest.raises(nds.UnreadableReply):
        next(pages)


def test_the_orchestrator_asks_the_next_backend_for_a_search_without_a_list():
    sc = nds.SoundCloud(session=Session(lambda url: (200, {})))
    sc._chain[1:] = [type("Other", (), {"search_tracks": lambda self, q, limit=10: iter(["R"])})()]
    assert list(sc.search_tracks("q")) == ["R"]


@pytest.mark.parametrize("body", [{}, {"collection": None}])
def test_reposts_without_a_list_are_empty_with_a_warning(caplog, body):
    def reply(url):
        return 200, {"kind": "user", "id": 1} if url == RESOLVE else body

    assert list(api(reply).get_reposts("https://soundcloud.com/a")) == []
    assert "reposts" in caplog.text


def test_reposts_of_a_value_that_is_not_a_list_are_unreadable():
    def reply(url):
        return 200, {"kind": "user", "id": 1} if url == RESOLVE else {"collection": "x"}

    with pytest.raises(nds.UnreadableReply):
        list(api(reply).get_reposts("https://soundcloud.com/a"))


def test_a_later_page_of_reposts_without_a_list_is_unreadable():
    def reply(url):
        if url == RESOLVE:
            return 200, {"kind": "user", "id": 1}
        if url.endswith("/page2"):
            return 200, {}
        return 200, {"collection": [{"track": {"title": "t", "permalink_url": "https://soundcloud.com/a/t"}}],
                     "next_href": "https://api-v2.soundcloud.com/page2"}

    items = api(reply).get_reposts("https://soundcloud.com/a")
    assert next(items).uri == "https://soundcloud.com/a/t"
    with pytest.raises(nds.UnreadableReply):
        next(items)
