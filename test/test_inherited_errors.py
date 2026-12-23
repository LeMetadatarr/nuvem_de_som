"""Each error is also what a caller caught for the same failure in 0.8.3a1."""
import copy
import io
import pickle
from email.utils import formatdate
import sys
import types

import pytest
import requests

import nuvem_de_som as nds

PROFILE = "https://soundcloud.com/b"
TRACK = PROFILE + "/t"


@pytest.fixture(autouse=True)
def client_id(monkeypatch):
    monkeypatch.setattr(nds, "_CLIENT_ID", "a" * 32)


class Session:
    """Each request gets *reply*: a status, a body and headers, or an error."""

    def __init__(self, reply=200, body="{}", headers=None):
        self.reply, self.body, self.headers, self.limits = reply, body, headers or {}, []

    def get(self, url, **kwargs):
        self.limits.append(kwargs.get("timeout"))
        if isinstance(self.reply, Exception):
            raise self.reply
        response = requests.Response()
        response.status_code = self.reply
        response.headers.update(self.headers)
        response.url = url + "?client_id=Dummy123"
        response._content = self.body.encode()
        return response


def raised(call) -> Exception:
    with pytest.raises(nds.SoundCloudError) as error:
        result = call()
        if not isinstance(result, str):
            list(result) if hasattr(result, "__next__") else result
    return error.value


@pytest.mark.parametrize("status", [404, 410, 401, 403, 429, 500, 503, 400])
@pytest.mark.parametrize("make", [
    lambda s: nds.SoundCloudAPI(session=s).search_tracks("x"),
    lambda s: nds.SoundCloudAPI(session=s).get_tracks(PROFILE),
    lambda s: nds.SoundCloudHTML(session=s).get_tracks(PROFILE),
], ids=["search", "get_tracks", "html"])
def test_a_status_is_an_http_error_with_its_response(status, make):
    error = raised(lambda: make(Session(status)))
    assert isinstance(error, requests.HTTPError)
    assert error.response.status_code == status
    assert "Dummy123" not in error.response.url


@pytest.mark.parametrize("cause, also", [
    (requests.ConnectionError("no"), requests.ConnectionError),
    (requests.Timeout("no"), requests.Timeout),
    (requests.ConnectTimeout("no"), requests.ConnectTimeout),
    (RuntimeError("challenge served"), RuntimeError),
    (requests.exceptions.SSLError("no"), requests.exceptions.SSLError),
    (requests.exceptions.ProxyError("no"), requests.exceptions.ProxyError),
    (requests.exceptions.ChunkedEncodingError("no"), requests.exceptions.ChunkedEncodingError),
    (requests.exceptions.ContentDecodingError("no"), requests.exceptions.ContentDecodingError),
    (requests.TooManyRedirects("no"), requests.TooManyRedirects),
])
def test_no_answer_is_also_the_error_of_the_transport(cause, also):
    error = raised(lambda: nds.SoundCloudAPI(session=Session(cause)).search_tracks("x"))
    assert isinstance(error, nds.Unavailable) and isinstance(error, also)
    assert type(error).__name__ == "Unavailable" and error.status is None
    for other in (copy.copy(error), pickle.loads(pickle.dumps(error))):
        assert isinstance(other, also) and isinstance(other, nds.Unavailable)


@pytest.mark.parametrize("kind", [requests.exceptions.MissingSchema, requests.exceptions.InvalidURL])
def test_a_malformed_url_is_not_unavailable(kind):
    with pytest.raises(kind) as error:
        list(nds.SoundCloudHTML(session=Session(kind("bad /s-Dummy123"))).get_tracks("x"))
    assert not isinstance(error.value, nds.SoundCloudError) and "Dummy123" not in str(error.value)


@pytest.mark.parametrize("status", [404, 401, 408, 400, 503])
def test_each_error_has_its_status(status):
    error = raised(lambda: nds.SoundCloudAPI(session=Session(status)).search_tracks("x"))
    assert error.status == status
    assert isinstance(error, nds.Unavailable) == (status in (408, 503))


def test_retry_after_can_be_a_date():
    import time
    headers = {"Retry-After": formatdate(time.time() + 90, usegmt=True)}
    error = raised(lambda: nds.SoundCloudAPI(session=Session(503, headers=headers)).search_tracks("x"))
    assert 80 <= error.retry_after <= 90


def test_a_body_that_is_not_json_is_a_json_decode_error():
    error = raised(lambda: nds.SoundCloudAPI(session=Session(body="<html>")).search_tracks("x"))
    assert isinstance(error, nds.UnreadableReply)
    assert isinstance(error, (requests.exceptions.JSONDecodeError))
    assert isinstance(error, ValueError)


@pytest.mark.parametrize("session, also", [
    (Session(404), requests.HTTPError),
    (Session(body="<html>no scripts</html>"), RuntimeError),
    (Session(RuntimeError("challenge served")), RuntimeError),
    (Session(requests.ConnectionError("no")), requests.ConnectionError),
], ids=["404", "not in the scripts", "challenge", "no answer"])
def test_the_client_id_page(monkeypatch, session, also):
    monkeypatch.setattr(nds, "_CLIENT_ID", None)
    assert isinstance(raised(lambda: nds.SoundCloudAPI(session=session).search_tracks("x")), also)


def resource(*transcodings):
    return {"kind": "track", "id": 1, "title": "T", "media": {"transcodings": list(transcodings)}}


def api_with(monkeypatch, *replies):
    queue = list(replies)

    def call(self, endpoint, **params):
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, int):
            raise nds._status_error(reply, {}, "SoundCloud")
        return reply

    monkeypatch.setattr(nds.SoundCloudAPI, "_call", call)
    return nds.SoundCloudAPI(session=Session())


ONE = {"url": "https://api-v2.soundcloud.com/m", "format": {"protocol": "progressive"}}


@pytest.mark.parametrize("replies", [[resource()], [404], [resource(ONE), 404], [resource(ONE), {}]],
                         ids=["no stream", "missing", "transcodings 404", "no address"])
def test_a_download_without_a_stream_is_a_runtime_error(monkeypatch, tmp_path, replies):
    error = raised(lambda: api_with(monkeypatch, *replies).download_track(TRACK, str(tmp_path)))
    assert isinstance(error, RuntimeError)


@pytest.mark.parametrize("body, headers, also", [
    ("#EXTM3U\n", {}, RuntimeError),
    ("abc", {"Content-Length": "9"}, RuntimeError),
    ("abc", {"Content-Length": "9"}, requests.ConnectionError),
], ids=["HLS", "cut, was RuntimeError", "cut, was a request error"])
def test_a_download_that_fails(monkeypatch, tmp_path, body, headers, also):
    api = api_with(monkeypatch, resource(ONE), {"url": "https://cdn.example/1"}, resource(ONE))

    def get(url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.headers.update(headers)
        response.raw = io.BytesIO(body.encode())
        return response

    monkeypatch.setattr(requests, "get", get)
    assert isinstance(raised(lambda: api.download_track(TRACK, str(tmp_path))), also)


def test_an_unread_crawl_is_a_runtime_error():
    api = nds.SoundCloudAPI(session=Session(500))
    assert isinstance(raised(lambda: api.crawl([PROFILE])), RuntimeError)


class DownloadError(Exception):
    def __init__(self, msg, exc_info=None):
        super().__init__(msg)
        self.exc_info = exc_info


DownloadError.__module__ = "yt_dlp.utils"


@pytest.mark.parametrize("message, kind", [
    ("HTTP Error 404: Not Found", nds.NotFound), ("HTTP Error 403: no", nds.AccessDenied),
    ("HTTP Error 500: no", nds.Unavailable), ("unable to extract", nds.Unavailable),
])
def test_an_error_of_ytdlp_stays_one(monkeypatch, message, kind):
    class YoutubeDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, *args, **kwargs):
            raise DownloadError(message)

    monkeypatch.setitem(sys.modules, "yt_dlp", types.SimpleNamespace(YoutubeDL=YoutubeDL))
    monkeypatch.setitem(sys.modules, "yt_dlp.utils",
                        types.SimpleNamespace(DownloadError=DownloadError))
    error = raised(lambda: nds.SoundCloudYTDLP().resolve_track(TRACK))
    assert isinstance(error, kind) and isinstance(error, DownloadError)
    assert type(error).__name__ == kind.__name__
    for other in (copy.copy(error), pickle.loads(pickle.dumps(error))):
        assert isinstance(other, kind) and str(other) == str(error)


@pytest.mark.parametrize("status", [404, 429, 400])
def test_a_copy_keeps_the_class_and_the_reply(status):
    error = raised(lambda: nds.SoundCloudAPI(session=Session(status)).search_tracks("x"))
    other = pickle.loads(pickle.dumps(error))
    assert type(other) is type(error) and other.response.status_code == status


@pytest.mark.parametrize("timeout, expected", [(None, 10), (3, 3)])
def test_the_time_limit(timeout, expected):
    session = Session(body='{"collection": []}')
    list(nds.SoundCloudAPI(session=session, timeout=timeout).search_tracks("x"))
    list(nds.SoundCloudHTML(session=session, timeout=timeout).search_tracks("x"))
    list(nds.SoundCloud(session=session, timeout=timeout)._chain[0].search_tracks("x"))
    assert session.limits == [expected] * 3


@pytest.mark.parametrize("timeout, expected", [(None, 60), (3, 3)])
def test_the_time_limit_of_a_download(monkeypatch, tmp_path, timeout, expected):
    api = api_with(monkeypatch, resource(ONE), {"url": "https://cdn.example/1"}, resource(ONE))
    api.timeout = timeout
    seen = []

    def get(url, **kwargs):
        seen.append(kwargs["timeout"])
        raise requests.ConnectionError("no")

    monkeypatch.setattr(requests, "get", get)
    raised(lambda: api.download_track(TRACK, str(tmp_path)))
    assert seen == [expected]


@pytest.mark.parametrize("error", [
    nds.NotFound("m"), nds.AccessDenied("m"), nds.UnreadableReply("m"),
    nds.Unavailable("m", 503, 2.0), nds.StreamRestricted("m", "preview"),
], ids=lambda e: type(e).__name__)
def test_each_class_can_be_copied(error):
    for other in (copy.copy(error), copy.deepcopy(error), pickle.loads(pickle.dumps(error))):
        assert type(other) is type(error) and str(other) == "m"
        assert other.__dict__ == error.__dict__


class CurlTimeout(OSError):  # the shape of an error of curl_cffi
    def __init__(self, message, code=0):
        super().__init__(message)
        self.code = code


@pytest.mark.parametrize("cause", [CurlTimeout("no", 28), TimeoutError(110, "no"),
                                   ConnectionResetError(104, "no")],
                         ids=["curl", "timeout", "reset"])
def test_an_error_of_another_family_can_be_copied(cause):
    error = raised(lambda: nds.SoundCloudAPI(session=Session(cause)).search_tracks("x"))
    for one in (error, copy.copy(error), copy.deepcopy(error), pickle.loads(pickle.dumps(error))):
        assert isinstance(one, nds.Unavailable) and isinstance(one, type(cause))
        assert (one.errno, getattr(one, "code", None)) == (cause.errno, getattr(cause, "code", None))


def test_a_method_without_timeout_still_works(monkeypatch):
    monkeypatch.setattr(nds, "_CLIENT_ID", None)
    monkeypatch.setattr(nds, "_fetch_client_id", lambda session=None: "a" * 32)

    class Own(nds.SoundCloudAPI):
        def __init__(self, session=None):  # no timeout, no super().__init__
            self.session = session

    class Chain(nds.SoundCloud):
        pass

    monkeypatch.setattr(nds, "SoundCloudAPI", Own)
    session = Session(body='{"collection": []}')
    assert list(Chain(session=session)._chain[0].search_tracks("x")) == []
    assert session.limits == [10]


@pytest.mark.parametrize("status", [0, 200])
def test_an_error_with_a_reply_below_400_is_no_answer(status):
    class CurlError(requests.RequestException):  # as curl_cffi raises it
        pass

    reply = requests.Response()
    reply.status_code = status
    error = raised(lambda: nds.SoundCloudAPI(session=Session(CurlError("cut", response=reply)))
                   .search_tracks("x"))
    assert isinstance(error, nds.Unavailable)
    assert (error.status, error.response.status_code) == (None, status)


@pytest.mark.parametrize("value", ["²", "①"])
def test_a_retry_after_that_is_no_decimal(value):
    assert nds._wait(value) is None
