"""A session of unblock_requests before 0.4.4a1 has no ``private`` argument.
Offline: the class has the signature of those releases."""
import logging
import sys

import pytest
import requests
import unblock_requests

import nuvem_de_som as nds
from nuvem_de_som import transport

PUBLIC = "https://soundcloud.com/u/t"
PRIVATE = "https://soundcloud.com/u/t/s-DummyTok3n"


def answer(body):
    reply = requests.Response()
    reply.status_code, reply._content = 200, body
    return reply


@pytest.fixture
def old(monkeypatch):
    """The old class as the installed one. ``live`` and ``archive`` record what they get."""
    class Session(requests.Session):
        live, archive, up = [], [], True

        def __init__(self, mode=None, *, wayback_fallback=None, env_prefix="UNBLOCK_REQUESTS"):
            super().__init__()
            self.cf_mode, self.wayback_fallback, self.env_prefix = mode, wayback_fallback, env_prefix

        def _fetch(self, method, url, *, params=None, headers=None, timeout=None, allow_redirects=True):
            self.live.append((url, self.headers.get("X-Mine"), self.cookies.get("mine")))
            if not self.up:
                raise requests.ConnectionError("refused")
            return answer(b"live")

        def request(self, method, url, **kwargs):
            try:
                return self._fetch(method, url, **kwargs)
            except Exception:
                if self.wayback_fallback:
                    self.archive.append(url)
                    return answer(b"archived")
                raise

    for name in ("NUVEM_TRANSPORT", "NUVEM_WAYBACK_FALLBACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(unblock_requests, "CloudflareSession", Session)
    transport.warn_no_private.cache_clear()
    return Session


def ours(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_private_link_gets_the_live_page_and_one_warning(old, caplog):
    session = transport.default_session()
    session.headers["X-Mine"] = "yes"
    session.cookies.set("mine", "1")
    for _ in range(2):
        assert nds._get(session, PRIVATE, "page").content == b"live"
    assert old.live == [(PRIVATE, "yes", "1")] * 2 and old.archive == []
    start, link = ours(caplog)  # one for the session, one for the first private link
    assert "has no option masked_names, masked_patterns;" in start
    assert "private" in link and "unblock_requests>=1.3.0a1" in link
    assert "DummyTok3n" not in caplog.text


def test_a_failed_private_link_does_not_reach_the_archive(old):
    old.up = False
    session = transport.default_session()
    with pytest.raises(nds.Unavailable, match="refused"):
        nds._get(session, PRIVATE, "page")
    assert old.archive == []
    assert nds._get(session, PUBLIC, "page").content == b"archived", "a public link still can"
    assert old.archive == [PUBLIC]


@pytest.mark.parametrize("name, value", [("NUVEM_TRANSPORT", "wayback"), ("NUVEM_WAYBACK_FALLBACK", "private")])
def test_the_user_can_still_send_a_private_link_to_the_archive(old, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    old.up = False
    assert nds._get(transport.default_session(), PRIVATE, "page").content == b"archived"


def test_a_subclass_without_the_argument_keeps_the_link_private(monkeypatch, caplog):
    """The release takes the argument, and the class of the caller does not pass it on."""
    transport.warn_no_private.cache_clear()
    asked = []

    class Mine(unblock_requests.CloudflareSession):
        def request(self, method, url, params=None, headers=None, timeout=None, allow_redirects=True):
            return super().request(method, url, params=params, headers=headers, timeout=timeout)

        def _via_wayback(self, url, *args):
            asked.append(url)

    monkeypatch.setattr(requests.Session, "request", lambda *a, **k: answer(b"live"))
    monkeypatch.setattr(unblock_requests.CloudflareSession, "_via_curl", lambda *a, **k: answer(b"live"))
    session = Mine(env_prefix="NUVEM", wayback_fallback=True)
    assert nds._get(session, PRIVATE, "page").content == b"live"

    def fail(*args, **kwargs):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(requests.Session, "request", fail)
    monkeypatch.setattr(unblock_requests.CloudflareSession, "_via_curl", fail)
    with pytest.raises(nds.Unavailable):
        nds._get(session, PRIVATE, "page")
    assert asked == [] and len(ours(caplog)) == 1


def test_a_subclass_that_passes_the_argument_on_uses_it(monkeypatch):
    seen = []

    class Mine(unblock_requests.CloudflareSession):
        def request(self, method, url, **kwargs):
            seen.append(kwargs.get("private"))
            return answer(b"live")

    nds._get(Mine(env_prefix="NUVEM"), PRIVATE, "page")
    assert seen == [True]


def test_a_session_that_cannot_start_is_named_before_the_plain_one(monkeypatch, caplog):
    monkeypatch.delenv("NUVEM_TRANSPORT", raising=False)

    def broken(*args, **kwargs):
        raise OSError("no certificate store")

    monkeypatch.setattr(unblock_requests, "CloudflareSession", broken)
    assert type(transport.default_session()) is requests.Session
    warnings = ours(caplog)
    assert len(warnings) == 1 and "no certificate store" in warnings[0]


def test_a_package_that_is_not_installed_gives_no_warning(monkeypatch, caplog):
    monkeypatch.delenv("NUVEM_TRANSPORT", raising=False)
    monkeypatch.setitem(sys.modules, "unblock_requests", None)
    assert type(transport.default_session()) is requests.Session
    assert ours(caplog) == []


def test_an_option_that_the_release_does_not_have_is_left_out(monkeypatch, caplog):
    monkeypatch.delenv("NUVEM_TRANSPORT", raising=False)

    class Session(requests.Session):
        def __init__(self, *, env_prefix="X"):
            super().__init__()
            self.env_prefix = env_prefix

    monkeypatch.setattr(unblock_requests, "CloudflareSession", Session)
    session = transport.default_session()
    assert type(session) is Session and session.env_prefix == "NUVEM"
    warnings = ours(caplog)
    assert len(warnings) == 1 and "wayback_fallback" in warnings[0]


@pytest.mark.parametrize("known, missing", [
    ((), "masked_names, masked_patterns"),
    (("masked_names",), "masked_patterns"),
], ids=["without-both", "without-patterns"])
def test_a_release_without_the_masks_starts_without_them(monkeypatch, caplog, known, missing):
    monkeypatch.delenv("NUVEM_TRANSPORT", raising=False)
    monkeypatch.delenv("NUVEM_WAYBACK_FALLBACK", raising=False)
    given = {}

    class Before(requests.Session):
        def __init__(self, *, env_prefix="X", wayback_fallback=None):
            super().__init__()

    class WithNames(Before):
        def __init__(self, *, env_prefix="X", wayback_fallback=None, masked_names=()):
            super().__init__()
            given["masked_names"] = masked_names

    cls = WithNames if known else Before
    monkeypatch.setattr(unblock_requests, "CloudflareSession", cls)
    assert type(transport.default_session()) is cls
    assert given == ({"masked_names": ("url",)} if known else {})
    warnings = ours(caplog)
    assert len(warnings) == 1
    assert f"has no option {missing};" in warnings[0] and "unblock_requests>=1.3.0a1" in warnings[0]
