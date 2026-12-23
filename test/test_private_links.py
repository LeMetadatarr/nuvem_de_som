"""The token of a private link stays away from the web archive and the logs.
Offline: the live request and the archive are stand-ins."""
import logging
import traceback

import pytest
import requests
from unblock_requests import CloudflareSession

import nuvem_de_som as nds
from nuvem_de_som.transport import default_session

TOKEN = "s-DummyTok3n"
CLIENT_ID = "d" * 32
PRIVATE = [
    f"https://soundcloud.com/u/t/{TOKEN}",
    f"https://soundcloud.com/u/sets/p/{TOKEN}?si=x",
    f"https://api.soundcloud.com/tracks/1?secret_token={TOKEN}",
    f"https://soundcloud.com/u/t%2F{TOKEN}",
]
PUBLIC = ["https://soundcloud.com/u/t", "https://soundcloud.com/s-club/track",
          "https://soundcloud.com/u/s-express", "https://soundcloud.com/u/sets/s-club"]


@pytest.fixture
def archive(monkeypatch):
    """A live request that fails, and an archive that records what it gets."""
    monkeypatch.delenv("NUVEM_TRANSPORT", raising=False)
    monkeypatch.delenv("NUVEM_WAYBACK_FALLBACK", raising=False)
    monkeypatch.setattr(nds, "_CLIENT_ID", CLIENT_ID)
    asked = []

    def fail(self, method, url, **kwargs):
        raise requests.ConnectionError(f"refused {url} {kwargs.get('params')}")

    def archived(self, url, proxies=None):
        asked.append(url)
        return None

    monkeypatch.setattr(requests.Session, "request", fail)
    monkeypatch.setattr(CloudflareSession, "_via_curl", fail)
    monkeypatch.setattr(CloudflareSession, "_via_wayback", archived)
    return asked


def everything(error, caplog):
    """Each text that the error and the log give."""
    seen = [caplog.text, str(error), repr(error), repr(error.args), "".join(traceback.format_exception(error))]
    for part in (error.request, error.response):
        seen += [getattr(part, "url", ""), str(getattr(part, "headers", ""))]
    return " ".join(str(text) for text in seen)


@pytest.mark.parametrize("url", PRIVATE)
@pytest.mark.parametrize("call", [
    lambda url: nds.SoundCloudAPI().resolve_track(url),
    lambda url: list(nds.SoundCloudAPI().get_tracks(url)),
    lambda url: list(nds.SoundCloudHTML().get_tracks(url)),
], ids=["resolve", "api-tracks", "page"])
def test_a_private_link_never_reaches_the_archive(archive, caplog, call, url):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(nds.Unavailable) as error:
        call(url)
    assert archive == []
    assert "DummyTok3n" not in everything(error.value, caplog)


def test_an_address_of_a_reply_with_a_token(archive, caplog):
    address = f"https://api-v2.soundcloud.com/media/x/stream?secret_token={TOKEN}"
    with pytest.raises(nds.Unavailable) as error:
        nds.SoundCloudAPI()._call(address, from_reply=True)
    assert archive == [] and "DummyTok3n" not in everything(error.value, caplog)


@pytest.mark.parametrize("url", PUBLIC)
def test_a_public_link_keeps_the_archive(archive, url):
    with pytest.raises(nds.Unavailable):
        list(nds.SoundCloudHTML().get_tracks(url))
    assert archive == [url]


def test_the_log_of_an_archived_page_hides_the_client_id(archive, caplog, monkeypatch):
    def page(self, url, proxies=None):
        response = requests.Response()
        response.status_code, response._content = 200, b'{"kind": "track", "id": 1, "title": "T"}'
        return response

    monkeypatch.setattr(CloudflareSession, "_via_wayback", page)
    nds.SoundCloudAPI().resolve_track(PUBLIC[0])
    assert "archived page" in caplog.text and CLIENT_ID not in caplog.text


@pytest.mark.parametrize("value, used", [("0", False), ("false", False), ("1", True), ("", True), (None, True)])
def test_the_variable_turns_the_archive_off(archive, monkeypatch, value, used):
    if value is not None:
        monkeypatch.setenv("NUVEM_WAYBACK_FALLBACK", value)
    with pytest.raises(requests.ConnectionError):
        default_session().get(PUBLIC[0])
    assert bool(archive) is used


def test_a_redirect_to_a_private_link_is_masked(monkeypatch, caplog):
    reply = requests.Response()
    reply.status_code, reply.url = 302, "https://soundcloud.com/x"
    reply.headers["Location"] = PRIVATE[0]

    class Session:
        def get(self, url, **kwargs):
            raise requests.TooManyRedirects("loop", response=reply)

    monkeypatch.setattr(nds, "_CLIENT_ID", CLIENT_ID)
    with pytest.raises(nds.Unavailable) as error:
        list(nds.SoundCloudHTML(session=Session()).get_tracks(PUBLIC[0]))
    assert "DummyTok3n" not in everything(error.value, caplog)
