"""The faults that reviews of the clients found, one test each. Offline."""
import copy
import logging
import pickle

import pytest
import requests

import nuvem_de_som as nds
from test_odd_replies import PROFILE, TRACK, USER, Session as Json, page

ALBUM_URL = PROFILE + "/t"


@pytest.fixture(autouse=True)
def client_id(monkeypatch):
    monkeypatch.setattr(nds, "_CLIENT_ID", "a" * 32)


class Session:
    def __init__(self, result):
        self.result = result

    def get(self, url, **kwargs):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Bare:  # a reply object of a caller, with no headers
    def __init__(self, status, content=b"{}"):
        self.status_code, self.content = status, content
        self.text = content.decode()

    def json(self):
        import json
        return json.loads(self.content)


def reply(status, kind=None, body=b""):
    response = requests.Response()
    response.status_code = status
    response.url = "https://api-v2.soundcloud.com/x?client_id=Dummy123"
    response._content = body
    if kind:
        response.headers["Content-Type"] = kind
    return response


def raised(result, call=lambda sc: list(sc.search_tracks("x")), backend=nds.SoundCloudAPI):
    with pytest.raises(Exception) as error:
        call(backend(session=Session(result)))
    return error.value


@pytest.mark.parametrize("status, kind", [(404, nds.NotFound), (401, nds.AccessDenied),
                                          (503, nds.Unavailable)])
@pytest.mark.parametrize("error", [requests.HTTPError, requests.TooManyRedirects])
def test_an_error_with_a_reply_keeps_it(error, status, kind):
    out = raised(error("hook", response=reply(status)))
    assert isinstance(out, kind) and isinstance(out, error)
    assert out.status == out.response.status_code == status
    assert "Dummy123" not in out.response.url + str(out)
    for other in (copy.copy(out), copy.deepcopy(out), pickle.loads(pickle.dumps(out))):
        assert isinstance(other, kind) and isinstance(other, error) and other.status == status


class CurlError(OSError):  # the shape of the errors of curl_cffi
    def __init__(self, message, code=0, response=None):
        super().__init__(message)
        self.code, self.response = code, response


@pytest.mark.parametrize("status", [0, 200, 302])
def test_a_reply_below_400_is_no_answer(status):
    out = raised(CurlError("cut", response=reply(status)))
    assert isinstance(out, nds.Unavailable) and isinstance(out, CurlError)
    assert out.status is None


@pytest.mark.parametrize("name", ["InvalidURL", "InvalidSchema", "MissingSchema", "InvalidHeader"])
def test_a_fault_of_the_caller_of_curl_is_raised_on(name):
    error = type(name, (CurlError, ValueError), {})
    out = raised(error("bad /s-Dummy123\n"), lambda sc: list(sc.get_tracks("x")), nds.SoundCloudHTML)
    assert type(out) is error and "Dummy123" not in str(out)


@pytest.mark.parametrize("status, kind", [(404, nds.NotFound), (503, nds.Unavailable)])
def test_a_reply_without_headers(status, kind):
    assert isinstance(raised(Bare(status)), kind)


def test_a_404_page_from_the_api_is_no_answer_of_the_service():
    out = raised(reply(404, "text/html"), lambda sc: sc.resolve_track(ALBUM_URL))
    assert isinstance(out, nds.Unavailable) and out.status == 404 and isinstance(out, requests.HTTPError)
    out = raised(reply(404, "application/json", b"{}"), lambda sc: sc.resolve_track(ALBUM_URL))
    assert isinstance(out, nds.NotFound)
    out = raised(reply(404, "text/html"), lambda sc: sc.resolve_track(ALBUM_URL), nds.SoundCloudHTML)
    assert isinstance(out, nds.NotFound)


def test_a_reply_nested_too_deep_is_also_a_recursion_error():
    out = raised(reply(200, body=b"[" * 5_000_000))
    assert isinstance(out, nds.UnreadableReply) and isinstance(out, RecursionError)


@pytest.mark.parametrize("item, kind", [({"kind": "track", "user": 7}, AttributeError),
                                        (7, AttributeError)])
def test_items_that_cannot_be_read_are_unreadable(item, kind):
    out = raised(reply(200, body=__import__("json").dumps(page(item)).encode()))
    assert isinstance(out, nds.UnreadableReply)


@pytest.mark.parametrize("call, reply_, kind", [
    (lambda sc: list(sc.get_tracks(PROFILE)), {"kind": "user"}, None),
    (lambda sc: list(sc.get_tracks(PROFILE)), {"kind": "playlist", "user": 7}, AttributeError),
    (lambda sc: sc.resolve_track(ALBUM_URL), TRACK | {"media": {"transcodings": 7}}, TypeError),
])
def test_a_reply_that_cannot_be_read_is_also_what_was_raised(call, reply_, kind):
    with pytest.raises(nds.UnreadableReply) as error:
        call(nds.SoundCloudAPI(session=Json(reply_)))
    if kind is not None and kind is not AttributeError:  # AttributeError cannot be joined
        assert isinstance(error.value, kind)


class Pages:
    """A user, then the given pages; the last one goes on for ever."""

    def __init__(self, *pages):
        self.pages, self.sent = list(pages), 0

    def get(self, url, **kwargs):
        self.sent += 1
        if self.sent > 20:
            raise ConnectionError("too many requests")
        if self.sent == 1:
            return Json(USER).get(url)
        items = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
        return Json(page(*items) | {"next_href": f"https://api-v2.soundcloud.com/n{self.sent}"}).get(url)


def test_two_bad_pages_after_items_end_the_list(caplog):
    session = Pages([USER], [None])
    found = list(nds.SoundCloudAPI(session=session).get_followers(PROFILE, limit=50))
    assert len(found) == 1 and session.sent == 4
    assert any(r.levelno == logging.WARNING and "ends here" in r.getMessage() for r in caplog.records)


def test_bad_pages_that_are_not_in_a_row_do_not_end_the_list():
    session = Pages([USER], [None], [USER], [None], [USER])
    assert len(list(nds.SoundCloudAPI(session=session).get_followers(PROFILE, limit=4))) == 4


class BadAddress(Json):
    """Refuses an address that requests cannot read, as a real session does."""

    def get(self, url, **kwargs):
        if not url.startswith("https://api-v2.soundcloud.com/") and "soundcloud.com/b" not in url:
            requests.Request("GET", url).prepare()
            raise requests.exceptions.InvalidSchema(f"no adapter for {url}")
        return super().get(url, **kwargs)


BAD_ADDRESSES = ["http://", "https://exa mple:x/", "httpx://a"]


@pytest.mark.parametrize("address", BAD_ADDRESSES)
def test_a_bad_next_page_address_of_a_reply_is_unavailable(address):
    sc = nds.SoundCloudAPI(session=BadAddress(USER, page(TRACK) | {"next_href": address}))
    found = sc.get_tracks(PROFILE, limit=50)
    assert next(found).work.title == "T"
    with pytest.raises(nds.Unavailable) as error:
        next(found)
    assert isinstance(error.value, requests.RequestException)


def transcoded(*addresses):
    return TRACK | {"media": {"transcodings": [
        {"url": address, "quality": "sq", "format": {"protocol": "progressive"}} for address in addresses]}}


@pytest.mark.parametrize("address", BAD_ADDRESSES)
def test_a_bad_transcoding_address_does_not_stop_the_next_one(address):
    good = "https://api-v2.soundcloud.com/media/2"
    sc = nds.SoundCloudAPI(session=BadAddress(transcoded(address, good), {"url": "https://cdn.example/1"}))
    assert sc.resolve_stream(ALBUM_URL) == "https://cdn.example/1"
    sc = nds.SoundCloudAPI(session=BadAddress(transcoded(address)))
    with pytest.raises(nds.Unavailable):
        sc.resolve_stream(ALBUM_URL)


@pytest.mark.parametrize("address", BAD_ADDRESSES)
def test_a_bad_download_address_of_a_reply_is_unavailable(monkeypatch, tmp_path, address):
    monkeypatch.setattr(nds.SoundCloudAPI, "resolve_stream", lambda self, *a, **k: nds.StreamURL(address))
    sc = nds.SoundCloudAPI(session=BadAddress(TRACK))
    with pytest.raises(nds.Unavailable):
        sc.download_track(ALBUM_URL, str(tmp_path))


def test_download_of_a_404_page_is_still_a_runtime_error(tmp_path):
    sc = nds.SoundCloudAPI(session=Session(reply(404, "text/html")))
    with pytest.raises(RuntimeError) as error:
        sc.download_track(ALBUM_URL, str(tmp_path))
    out = pickle.loads(pickle.dumps(error.value))
    assert isinstance(out, nds.Unavailable) and isinstance(out, requests.HTTPError) and out.status == 404


@pytest.mark.parametrize("status", [200, 302])
def test_an_error_below_400_keeps_its_response(status):
    out = raised(requests.TooManyRedirects("loop", response=reply(status)))
    assert out.status is None and out.response.status_code == status
    assert "Dummy123" not in out.response.url


@pytest.mark.parametrize("call", ["transcoding", "next page"])
def test_an_address_that_cannot_be_split_is_unreadable(call):
    bad = "https://[x/"
    if call == "transcoding":
        good = "https://api-v2.soundcloud.com/media/2"
        sc = nds.SoundCloudAPI(session=BadAddress(transcoded(bad, good), {"url": "https://cdn.example/1"}))
        assert sc.resolve_stream(ALBUM_URL) == "https://cdn.example/1"
        sc = nds.SoundCloudAPI(session=BadAddress(transcoded(bad)))
        with pytest.raises(nds.UnreadableReply):
            sc.resolve_stream(ALBUM_URL)
    else:
        sc = nds.SoundCloudAPI(session=BadAddress(USER, page(TRACK) | {"next_href": bad}))
        with pytest.raises(nds.UnreadableReply):
            list(sc.get_tracks(PROFILE, limit=50))
