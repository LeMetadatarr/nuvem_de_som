"""Huge numbers, endless pages and wrong arguments. Offline."""
import json
import logging
import sys
import types

import pytest

import nuvem_de_som as nds
from test_odd_replies import PROFILE, TRACK, USER, Session, api, page, ytdlp

HUGE = 10 ** 400


@pytest.fixture(autouse=True)
def client_id(monkeypatch):
    monkeypatch.setattr(nds, "_CLIENT_ID", "a" * 32)


@pytest.mark.parametrize("duration", [HUGE, float("inf"), float("-inf"), float("nan")])
def test_a_duration_that_is_no_number_of_seconds_is_none(duration):
    found = list(api(page(TRACK | {"duration": duration}, TRACK)).search_tracks("x"))
    assert [r.work.runtime for r in found] == [None, 1.0]
    found = list(api(USER, page(TRACK | {"duration": duration}, TRACK)).get_tracks(PROFILE))
    assert [r.work.runtime for r in found] == [None, 1.0]


@pytest.mark.parametrize("change", [{"duration": HUGE}, {"duration": float("inf")}, {"id": float("inf")}])
def test_ytdlp_takes_a_huge_number(monkeypatch, change):
    entry = {"id": "2", "title": "T", "url": PROFILE + "/t", "duration": 3}
    found = list(ytdlp(monkeypatch, {"entries": [entry | change, entry]}).search_tracks("x"))
    assert len(found) == 2
    assert ytdlp(monkeypatch, entry | change).resolve_track(PROFILE + "/t").work.title == "T"


def test_the_page_takes_a_duration_of_400_digits():
    item = ('<article itemprop="track"><h2 itemprop="name"><a href="/b/{0}">{0}</a></h2>'
            '<meta itemprop="duration" content="PT{1}S"></article>')
    html = item.format("one", "9" * 400) + item.format("two", "3")
    found = list(nds.SoundCloudHTML(session=Session(html)).get_tracks(PROFILE))
    assert [(r.work.title, r.work.runtime) for r in found] == [("one", None), ("two", 3.0)]


def test_a_reply_nested_too_deep_is_unreadable():
    with pytest.raises(nds.UnreadableReply):
        list(api("[" * 100_000).search_tracks("x"))


class Pages:
    """A user, then pages of *item* with the next address from *address*."""

    def __init__(self, item, address=lambda n: f"https://api-v2.soundcloud.com/next?offset={n}"):
        self.item, self.address, self.sent = item, address, 0

    def get(self, url, **kwargs):
        self.sent += 1
        if self.sent > 20:  # a walk without an end fails, it does not hang
            raise ConnectionError("too many requests")
        body = USER if self.sent == 1 else page(self.item) | {"next_href": self.address(self.sent)}
        return Session(body).get(url)


@pytest.mark.parametrize("method", ["get_followers", "get_following", "get_reposts", "get_tracks"])
def test_pages_with_nothing_readable_end(method):
    session = Pages(None)
    with pytest.raises(nds.UnreadableReply):
        list(getattr(nds.SoundCloudAPI(session=session), method)(PROFILE, limit=3))
    assert session.sent == 3  # the profile and two pages


def test_a_mixed_list_goes_on(caplog):
    class Mixed(Pages):
        def get(self, url, **kwargs):
            self.sent += 1
            body = USER if self.sent == 1 else page(USER, None, None) | {"next_href": self.address(self.sent)}
            return Session(body).get(url)

    session = Mixed(None)
    assert len(list(nds.SoundCloudAPI(session=session).get_followers(PROFILE, limit=5))) == 5
    assert session.sent == 6
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 4 and "2 items" in warnings[0].getMessage()


def test_a_next_address_that_is_no_address_is_not_quoted():
    session = Pages(USER, lambda n: "s-Dummy123")
    with pytest.raises(nds.UnreadableReply) as error:
        list(nds.SoundCloudAPI(session=session).get_followers(PROFILE, limit=50))
    assert "Dummy123" not in str(error.value) + str(error.value.__cause__)


def test_a_number_is_a_query():
    assert [r.work.title for r in api(page(TRACK)).search_tracks(1999)] == ["T"]


def test_the_name_of_an_item_is_text_or_a_number(caplog):
    list(api(page(TRACK, {"id": {"secret_token": "s-Dummy123"}, "title": 7})).search_tracks("x"))
    assert "left out" in caplog.text and "Dummy123" not in caplog.text


def test_the_traceback_is_logged_without_the_token(caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(nds.UnreadableReply):
        api(TRACK | {"title": ["s-Dummy123"]}).resolve_track(PROFILE + "/t/s-Dummy123")
    assert "File " in caplog.text and "Dummy123" not in caplog.text
