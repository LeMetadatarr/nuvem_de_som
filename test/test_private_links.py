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
SC = "https://soundcloud.com"
PRIVATE = [
    f"https://soundcloud.com/u/t/{TOKEN}",
    f"https://soundcloud.com/u/sets/p/{TOKEN}?si=x",
    f"https://api.soundcloud.com/tracks/1?secret_token={TOKEN}",
    f"https://soundcloud.com/u/t%2F{TOKEN}",
]
PUBLIC = [f"{SC}/u/t"]
PLAYER = "https://w.soundcloud.com/player/?color=1&url="
# (address, whether it is of a private link)
ADDRESSES = [
    (f"{SC}/u/t/{TOKEN}", True),
    (f"{SC}/u/t/{TOKEN}/", True),
    (f"{SC}/u/t/{TOKEN}?si=x#t=1", True),
    (f"{SC}/u/t/{TOKEN}-", True),
    (f"{SC}/u/t/{TOKEN}_x", True),
    (f"{SC}/u/t/S-DummyTok3n", True),
    (f"{SC}//u//t//{TOKEN}", True),
    (f"{SC}/u/t/s%2DDummyTok3n", True),
    (f"{SC}/u/t%2F{TOKEN}", True),
    (f"{SC}/u/t%252F{TOKEN}", True),
    (f"{SC}/u/sets/p/{TOKEN}", True),
    (f"{SC}/u/sets/s-club/{TOKEN}", True),
    (f"soundcloud.com/u/t/{TOKEN}", True),
    (f"//soundcloud.com/u/t/{TOKEN}", True),
    (f"  {SC}/u/t/{TOKEN}  ", True),
    (f"{SC}/u/t?in=other/sets/p/{TOKEN}", True),
    (f"{SC}/u/t?in=other%2Fsets%2Fp%2F{TOKEN}&si=1", True),
    (f"{PLAYER}{SC}/u/t/{TOKEN}", True),
    (f"{PLAYER}https%3A%2F%2Fsoundcloud.com%2Fu%2Ft%2F{TOKEN}", True),
    (f"{PLAYER}https%3A//api.soundcloud.com/tracks/1%3Fsecret_token%3D{TOKEN}", True),
    (f"https://api.soundcloud.com/tracks/1?secret_token={TOKEN}", True),
    (f"https://api.soundcloud.com/tracks/1?Secret_Token={TOKEN}", True),
    (f"{SC}/u/t", False),
    (f"{SC}/s-club/track", False),
    (f"{SC}/u/s-express", False),
    (f"{SC}/u/sets/s-club", False),
    (f"soundcloud.com/u/s-express", False),
    (f"{SC}/u/s-express?in=s-club/sets/s-mix", False),
    (f"{PLAYER}{SC}/s-club/s-express", False),
]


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


@pytest.mark.parametrize("value, used", [("0", False), ("false", False), ("1", True), ("", True), (None, True), ("private", True)])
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


# each address as the value of a parameter, and as the request itself when a session takes it
CASES = [(url, private, True) for url, private in ADDRESSES] + [
    (url, private, False) for url, private in ADDRESSES if url.startswith("https://")]


@pytest.mark.parametrize("url, private, as_param", CASES)
def test_which_address_is_private(archive, caplog, url, private, as_param):
    caplog.set_level(logging.DEBUG)
    kwargs = {"params": {"url": url}} if as_param else {}
    target = "https://api-v2.soundcloud.com/resolve" if as_param else url
    with pytest.raises(nds.Unavailable) as error:
        nds._get(default_session(), target, "address", **kwargs)
    assert bool(archive) is not private
    if private:
        assert "dummytok3n" not in everything(error.value, caplog).lower()


@pytest.mark.parametrize("name, value", [("NUVEM_TRANSPORT", "wayback"), ("NUVEM_WAYBACK_FALLBACK", "private")])
def test_the_user_can_send_a_private_link_to_the_archive(archive, caplog, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(nds.Unavailable):
        list(nds.SoundCloudHTML().get_tracks(PRIVATE[0]))
    assert archive == [PRIVATE[0]]
    ours = [r.getMessage() for r in caplog.records if r.name == "nuvem_de_som"]
    assert len([m for m in ours if "private link can go to the Wayback Machine" in m]) == 1
    assert "DummyTok3n" not in " ".join(ours)


def test_a_session_that_does_not_read_the_variable_stays_private(archive, monkeypatch):
    monkeypatch.setenv("NUVEM_TRANSPORT", "wayback")
    session = CloudflareSession(env_prefix="OTHER", wayback_fallback=True)
    with pytest.raises(nds.Unavailable):
        list(nds.SoundCloudHTML(session=session).get_tracks(PRIVATE[0]))
    assert archive == []


def answered(self, url, proxies=None):
    response = requests.Response()
    response.status_code, response._content = 200, b"<html></html>"
    return response


@pytest.mark.parametrize("url", [
    f"{SC}/u/t/{TOKEN}",
    f"https://api.soundcloud.com/tracks/1?secret_token={TOKEN}",
], ids=["s-part", "secret_token"])
def test_the_log_of_an_archived_answer_hides_the_url_of_an_api_call(archive, caplog, monkeypatch, url):
    monkeypatch.setenv("NUVEM_WAYBACK_FALLBACK", "private")
    monkeypatch.setattr(CloudflareSession, "_via_wayback", answered)
    nds._get(default_session(), "https://api-v2.soundcloud.com/resolve", "address", params={"url": url})
    assert "an archived page answers" in caplog.text and "DummyTok3n" not in caplog.text


def test_the_log_of_an_archived_answer_hides_the_token_of_a_direct_address(archive, caplog, monkeypatch):
    monkeypatch.setenv("NUVEM_WAYBACK_FALLBACK", "private")
    monkeypatch.setattr(CloudflareSession, "_via_wayback", answered)
    nds._get(default_session(), PRIVATE[0], "address")
    assert "DummyTok3n" not in caplog.text


@pytest.mark.parametrize("path, shown", [
    ("u/t/s-8Pjrp", "soundcloud.com/u/t***"),
    ("u/t/S-AyZUd?si=1", "soundcloud.com/u/t***?si=1"),
    # a track that only looks like a token: the masked log line is all that it costs
    ("u/s-express", "soundcloud.com/u***"),
])
def test_a_part_that_can_be_a_token_is_masked_in_the_log_only(archive, caplog, monkeypatch, path, shown):
    monkeypatch.setenv("NUVEM_WAYBACK_FALLBACK", "private")
    asked = []
    monkeypatch.setattr(CloudflareSession, "_via_wayback",
                        lambda self, url, proxies=None: asked.append(url) or answered(self, url))
    nds._get(default_session(), f"{SC}/{path}", "address")
    assert asked == [f"{SC}/{path}"]
    assert shown in caplog.text and path.split("/")[-1].split("?")[0] not in caplog.text
