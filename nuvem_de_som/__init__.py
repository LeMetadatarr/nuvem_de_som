"""nuvem_de_som — SoundCloud search, stream, and download client.

Three independent concrete backends, one orchestrator:

- ``SoundCloudAPI``    — SoundCloud internal API v2.  Full metadata in one call.
                         Requires only ``requests``.  Recommended.
- ``SoundCloudHTML``   — HTML page scraper.  No API key, ~20 results per page.
                         No extra deps.
- ``SoundCloudYTDLP``  — yt-dlp backed.  Best stream resolution; slower search.
                         Requires ``pip install nuvem_de_som[yt-dlp]``.
                         Download methods (``download_track``, ``download_tracks``,
                         ``download_playlist``) are only available on this backend
                         and on the ``SoundCloud`` orchestrator.
- ``SoundCloud``       — Orchestrator.  Tries API → yt-dlp → HTML, falls back
                         transparently on errors.  Download methods delegate to
                         the yt-dlp backend.  Use concrete classes directly when
                         you need a specific backend.

Quick start::

    from nuvem_de_som import SoundCloud, SoundCloudAPI, SoundCloudHTML, SoundCloudYTDLP

    sc = SoundCloud()        # orchestrator: API → yt-dlp → HTML
    sc = SoundCloudAPI()     # API only (recommended)
    sc = SoundCloudHTML()    # HTML scraper only
    sc = SoundCloudYTDLP()   # yt-dlp only

    for t in sc.search_tracks("nuclear chill", limit=5):
        # t is a mediavocab.Release; t.work is a mediavocab.Work
        print(t.work.title, t.work.credits[0].entity.name if t.work.credits else "")

    # SoundCloudAPI.download_* uses only requests (no yt-dlp).
    # SoundCloudYTDLP.download_* uses yt-dlp (pip install nuvem_de_som[yt-dlp]).
    # SoundCloud orchestrator tries API first, falls back to yt-dlp.
    sc = SoundCloudAPI()
    sc.download_track("https://soundcloud.com/user/track", output_dir="~/Music")
    sc.download_playlist("https://soundcloud.com/user", output_dir="~/Music")

A failed call raises a :class:`SoundCloudError` (see :mod:`nuvem_de_som.errors`).

All track methods return ``mediavocab.Release`` objects::

    release.uri          # SoundCloud permalink
    release.image        # artwork URL
    release.work.title   # track title
    release.work.runtime # duration in seconds (float or None)
    release.work.credits[0].entity.name  # artist display name
    release.work.external_ids["soundcloud_track_id"]
    release.work.external_ids["soundcloud_user_id"]

People/user methods return ``mediavocab.Entity`` objects::

    entity.name          # display name
    entity.extra["artist_url"]
    entity.extra["image"]
    entity.external_ids["soundcloud_user_id"]
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import math
import numbers
import re
import sys
import threading
import time
import traceback
import urllib.parse
from abc import ABC, abstractmethod
from datetime import date
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterator

import requests
from bs4 import BeautifulSoup

from nuvem_de_som.errors import (
    AccessDenied, NotFound, SoundCloudError, StreamRestricted, Unavailable,
    UnreadableReply, _CutDownload, _HTTPUnavailable,
    _HTTPUnreadable, _NoStream, _NotJSON, _RuntimeUnavailable, _RuntimeUnreadable,
    _with_base,
)
from nuvem_de_som.transport import default_session, takes_private, warn_no_private, without_archive

from mediavocab import (
    Appearance,
    Entity, EntityRef, EntityKind,
    Credit, CreditSection, RelationRole,
    Release, Work, MediaType, StreamMode,
)
from mediavocab.taxonomy import genre as _genre_tax

log = logging.getLogger(__name__)

_PREFER_VALUES = frozenset(("progressive", "hls"))

# SoundCloud `license` field → SPDX identifier.
# `all-rights-reserved` has no SPDX equivalent; we leave it as the raw string
# so consumers can still distinguish it from "unknown".
_SC_LICENSE_TO_SPDX = {
    "no-rights-reserved": "CC0-1.0",
    "cc-by": "CC-BY-4.0",
    "cc-by-nc": "CC-BY-NC-4.0",
    "cc-by-nd": "CC-BY-ND-4.0",
    "cc-by-sa": "CC-BY-SA-4.0",
    "cc-by-nc-nd": "CC-BY-NC-ND-4.0",
    "cc-by-nc-sa": "CC-BY-NC-SA-4.0",
}


def _map_license(value: str | None) -> str:
    """Map a SoundCloud `license` value to an SPDX id (or pass through)."""
    if not value:
        return ""
    return _SC_LICENSE_TO_SPDX.get(value, value)


def _build_genres(genre: str | None, tag_list: str | None) -> list[str]:
    """Return content_genres from SC `genre` + free-form `tag_list`.

    Recognised tokens are mapped to ``mediavocab.taxonomy.genre.GENRE_*``
    constants; unrecognised tokens are preserved as free strings.
    SoundCloud `tag_list` separates tags by spaces but supports
    quoted multi-word tags (``"drum and bass"``).
    """
    out: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        if not raw:
            return
        token = raw.strip().strip('"').lower()
        if not token:
            return
        # Try to resolve to a canonical GENRE_* constant.
        candidates = [
            token,
            token.replace(" ", "_").replace("-", "_"),
            token.replace("&", "and").replace(" ", "_"),
        ]
        mapped: str | None = None
        for c in candidates:
            attr = "GENRE_" + c.upper()
            value = getattr(_genre_tax, attr, None)
            if isinstance(value, str):
                mapped = value
                break
        final = mapped or token
        if final not in seen:
            seen.add(final)
            out.append(final)

    if genre:
        _add(genre)
    if tag_list:
        # SC tag_list: space-separated, quoted multi-word tags.
        tokens = re.findall(r'"([^"]+)"|(\S+)', tag_list)
        for q, w in tokens:
            _add(q or w)
    return out


def _parse_transcodings(transcodings: list[dict]) -> tuple[str, str]:
    """Return ``(codec, bitrate)`` derived from SC transcoding entries.

    SoundCloud encodes ``mime_type`` (e.g. ``audio/mpeg``, ``audio/ogg``)
    and ``quality`` (``sq`` ≈ 128 kbps, ``hq`` ≈ 256 kbps). We pick the
    highest-quality progressive entry available.
    """
    if not transcodings:
        return "", ""
    # Prefer progressive protocol so codec/bitrate describe the directly
    # playable stream rather than an HLS variant.
    progressive = [
        t for t in transcodings
        if ((t.get("format") or {}).get("protocol") or "").lower() == "progressive"
    ]
    pool = progressive or transcodings
    # Within the pool, prefer hq, then sq, then anything.
    rank = {"hq": 0, "sq": 1}
    ordered = sorted(pool,
                     key=lambda t: rank.get((t.get("quality") or "").lower(), 9))
    best = ordered[0]
    fmt = best.get("format") or {}
    codec = fmt.get("mime_type") or ""
    quality = (best.get("quality") or "").lower()
    bitrate = {"hq": "256", "sq": "128"}.get(quality, "")
    return codec, bitrate

# ---------------------------------------------------------------------------
# client_id management — pure requests, no yt-dlp
# ---------------------------------------------------------------------------

_CLIENT_ID: str | None = None
_CLIENT_ID_LOCK = threading.Lock()

_CLIENT_ID_PATTERNS = [
    r'"client_id"\s*:\s*"([0-9a-zA-Z]{32})"',
    r"client_id\s*:\s*\"([0-9a-zA-Z]{32})\"",
    r"client_id=([0-9a-zA-Z]{32})",
]

_SC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"
    )
}


# what a message or a cause must not hold: a URL query, the client_id, and the
# token in the address of a private track
_SECRETS = re.compile(r"\?[^\s'\"<>)]*|client_id[=:][^\s&'\"<>)]*|secret_token(?:=|%(?:25)*3d)[^\s&'\"<>)]*"
                      r"|(?:/|%(?:25)*2f)s(?:-|%(?:25)*2d)[\w%-]+", re.IGNORECASE)

def _clean(text: object) -> str:
    return _SECRETS.sub("", str(text))


def _cause(exc: Exception) -> Exception:
    """*exc* again, without secrets in its text: a traceback prints the cause."""
    kind = type(exc)
    if isinstance(exc, ValueError) and callable(getattr(exc, "errors", None)):
        # a pydantic error quotes the input, cut where the mask cannot see a token
        return ValueError("; ".join(
            f"{'.'.join(map(str, error['loc']))}: {error['type']}" for error in exc.errors()))
    if kind.__module__ not in ("builtins", "requests.exceptions") or issubclass(kind, ValueError):
        kind = next((base for base in (requests.RequestException, ValueError, RuntimeError)
                     if isinstance(exc, base)), OSError)
    return kind(_clean(exc))


def _reply_of(resp) -> requests.Response:
    """The status and headers of *resp*, without the secrets of its address."""
    clean = requests.Response()
    clean.status_code = resp.status_code
    clean.headers.update(getattr(resp, "headers", None) or {})
    if "Location" in clean.headers:  # a redirect can name a private link
        clean.headers["Location"] = _clean(clean.headers["Location"])
    clean.url = _clean(getattr(resp, "url", None) or "")
    clean._content = b""
    return clean


def _wait(value) -> float | None:
    """A Retry-After header, as seconds or as a date, in seconds from now."""
    value = str(value or "")
    if value.isdecimal():
        return float(value)
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _status_error(status: int, headers, what: str, response=None) -> SoundCloudError:
    message = f"{what}: HTTP {status}"
    if status in (404, 410):
        return NotFound(message, response)
    block_page = "html" in str(headers.get("Content-Type") or "").lower()
    if status in (401, 403) and not block_page:
        return AccessDenied(message, response)
    if status in (401, 403, 408, 429) or status >= 500:
        return _HTTPUnavailable(message, status, _wait(headers.get("Retry-After")), response)
    return _HTTPUnreadable(message, response)


# names that requests and curl_cffi give a wrong URL or header
_CALLER_FAULTS = frozenset(("MissingSchema", "InvalidSchema", "InvalidURL", "InvalidHeader"))


def _has_token(address: str) -> bool:
    """Whether a part ``s-...`` comes after the user and the track or set."""
    path = re.sub(r"^[a-z][a-z0-9+.-]*:(?=/)", "", address.strip(), flags=re.IGNORECASE)
    parts = [part for part in path.split("/") if part]
    if parts and "." in parts[0]:
        del parts[0]  # the host: a permalink has no dot
    first = 3 if parts[1:2] == ["sets"] else 2
    return any(len(part) > 2 and part[:2].lower() == "s-" for part in parts[first:])


def _is_private(url: str, params: dict | None) -> bool:
    """Whether the address, or an address inside its query, is of a private link."""
    for value in (url, *(params or {}).values()):
        text = str(value)
        while (plain := urllib.parse.unquote(text)) != text:
            text = plain
        if "secret_token=" in text.lower() or any(map(_has_token, re.split(r"[?#&=;]", text))):
            return True
    return False


def _has_archive(session) -> bool:
    """Whether *session* is one of unblock_requests, which can ask the Wayback Machine."""
    try:
        from unblock_requests import CloudflareSession  # noqa: PLC0415
    except ImportError:
        return False
    return isinstance(session, CloudflareSession)


def _user_chose_archive(session) -> bool:
    """Whether the user asked for the archive for private links too."""
    if os.environ.get("NUVEM_WAYBACK_FALLBACK", "").strip().lower() == "private":
        return True
    mode = session.cf_mode or os.environ.get(f"{session.env_prefix}_TRANSPORT", "")
    return mode.lower() == "wayback"


def _get(session, url: str, what: str, *, from_reply: bool = False, **kwargs):
    """``session.get(url)``, with every failure as a :class:`SoundCloudError`.
    A wrong *url* is a fault of the caller, unless a reply gave it."""
    if _is_private(url, kwargs.get("params")) and _has_archive(session):
        if _user_chose_archive(session):
            log.warning("%s: the address of a private link can go to the Wayback Machine, "
                        "as you chose", _clean(what))
        elif takes_private(session):
            kwargs["private"] = True  # never to the web archive, and masked in texts
        else:
            warn_no_private()
            session = without_archive(session)
    try:
        resp = session.get(url, **kwargs)
    except Exception as exc:  # requests, curl_cffi, a challenge
        cause, raised = _cause(exc), type(exc)
        kept = {name: getattr(exc, name) for name in ("errno", "code")
                if getattr(exc, name, None) is not None}
        answer = getattr(exc, "response", None)
    else:
        if resp.status_code < 400:
            return resp
        raise _status_error(resp.status_code, getattr(resp, "headers", None) or {}, what,
                            _reply_of(resp))
    # raised outside the except block: no __context__ with the URL
    if not from_reply and any(kind.__name__ in _CALLER_FAULTS for kind in raised.__mro__):
        raise raised(_clean(cause))  # a wrong argument, not an outage
    # a transport may raise for a status; one below 400 on an error is no answer
    status = getattr(answer, "status_code", None)
    if isinstance(status, int) and status >= 400:
        error = _status_error(status, getattr(answer, "headers", None) or {}, what,
                              _reply_of(answer))
    else:
        error = Unavailable(f"{what}: no answer ({cause})",
                            response=_reply_of(answer) if isinstance(status, int) else None)
        error.status = None
    error = _with_base(error, raised)
    for name, value in kept.items():
        setattr(error, name, value)
    raise error from cause


# what the parsing of a reply with an unknown layout can raise
_BAD_REPLY = (AttributeError, IndexError, KeyError, OverflowError, RecursionError,
              TypeError, ValueError)


class _WrongArgument(TypeError):
    """The caller's mistake: no bad reply, and no reason to try another backend."""


class _OddLimit(TypeError):
    """A number that cannot cut a list. The next backend may take it."""


def _limit(value):
    """``limit`` as a number; ``None`` is no limit, and so is infinity. A text
    is read as its number. A number stays itself: each backend does with it
    what it did before."""
    number = value
    if isinstance(value, str):
        for kind in (int, float):
            try:
                number = kind(value)
                break
            except ValueError:
                pass
    if number is None or number == float("inf"):
        return None
    if isinstance(number, float) and number.is_integer():
        return int(number)
    if isinstance(number, (numbers.Real, Decimal)):
        return number
    raise _WrongArgument(f"limit must be a number or None, not {type(value).__name__}")


def _head(items: list, limit) -> list:
    try:
        return items[:limit]
    except TypeError:
        raise _OddLimit(f"a list cannot be cut at {limit!r}") from None


def _debug(what: str, exc: Exception) -> None:
    """The traceback of *exc*, without its values: a value can hold a token."""
    log.debug("%s: %s\n%s", what, _clean(type(exc).__name__),
              "".join(traceback.format_tb(exc.__traceback__)))


@contextlib.contextmanager
def _reading(what: str):
    """Around the parsing of a reply: another type of error becomes
    :class:`UnreadableReply`."""
    try:
        yield
    except (SoundCloudError, _WrongArgument, _OddLimit, requests.RequestException):
        raise
    except _BAD_REPLY as exc:
        if any(kind.__name__ in _CALLER_FAULTS for kind in type(exc).__mro__):
            raise
        _debug(what, exc)
        raise _unreadable(f"{what}: the reply cannot be read", exc) from _cause(exc)


def _unreadable(message: str, exc: Exception) -> UnreadableReply:
    """An :class:`UnreadableReply` that is also the builtin error of the parser,
    where Python can join the two."""
    error = UnreadableReply(message)
    return _with_base(error, type(exc)) if type(exc).__module__ == "builtins" else error


def _name(entry, number: int) -> str:
    if isinstance(entry, dict):
        inner = entry.get("track") if isinstance(entry.get("track"), dict) else entry
        for key in ("permalink_url", "url", "id", "title"):
            value = inner.get(key)
            if value and isinstance(value, (str, int)) and not isinstance(value, bool):
                return _clean(str(value).split("?")[0])[:100]
    return f"#{number + 1}"


class _Items:
    """The items of a list. One that cannot be read is left out with a warning;
    :meth:`end` raises when none could be read."""

    def __init__(self, what: str):
        self.what, self.read, self.error, self.left_out = what, 0, None, []

    def bad(self, entry, number: int, exc: Exception) -> None:
        self.error = _cause(exc)
        self.left_out.append(f"{_name(entry, number)} ({type(exc).__name__})")
        _debug(self.what, exc)

    def report(self) -> int:
        """One warning for the items left out since the last one; their count."""
        count = len(self.left_out)
        if count:
            log.warning("%s: %d items cannot be read and are left out: %s",
                        self.what, count, ", ".join(self.left_out[:5]))
            self.left_out = []
        return count

    def each(self, entries, convert):
        """``convert`` of each entry; ``None`` is an entry to pass over."""
        for number, entry in enumerate(entries):
            try:
                item = convert(entry)
            except _BAD_REPLY as exc:
                self.bad(entry, number, exc)
                continue
            if item is not None:
                self.read += 1
                yield item

    def end(self) -> None:
        self.report()
        if self.error is not None and not self.read:
            raise _unreadable(f"{self.what}: no item can be read", self.error) from self.error


def _seconds(value) -> int | float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:  # a whole number too large for a float
        return None


def _release_date(value) -> str | None:
    """The date of an ISO 8601 text, or None."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def _transcodings(raw: dict) -> list:
    """The transcodings of the raw track *raw* that can be read."""
    found = (raw.get("media") or {}).get("transcodings") or []
    if not isinstance(found, list) or (found and not any(isinstance(t, dict) for t in found)):
        raise TypeError("the transcodings cannot be read")
    return [t for t in found if isinstance(t, dict)]


def _kind(resource: dict, url: str) -> str:
    kind = resource.get("kind")
    if not kind or not isinstance(kind, str):
        raise UnreadableReply(_clean(f"no kind in the reply for {url.split('?')[0]}"))
    return kind


def _fetch_client_id(session=None, timeout: float | None = None) -> str:
    """Extract SoundCloud API client_id from their bundled JS files."""
    s = session if session is not None else requests
    what = "client_id of soundcloud.com"
    try:
        resp = _get(s, "https://soundcloud.com/", what, timeout=timeout or 10,
                    headers=_SC_HEADERS)
    except NotFound as exc:  # not the item that the caller asked for
        raise _HTTPUnavailable(str(exc), 404, response=exc.response) from None
    script_urls = re.findall(r'<script[^>]+src="(https://[^"]+\.js[^"]*)"', resp.text)
    failure = None
    for src in reversed(script_urls):  # last bundles contain app config
        try:
            js = s.get(src, timeout=timeout or 10).text
        except Exception as exc:
            failure = _cause(exc)
            log.debug("Failed to fetch a JS bundle: %s", failure)
            continue
        for pat in _CLIENT_ID_PATTERNS:
            m = re.search(pat, js)
            if m:
                return m.group(1)
    if failure:
        raise _RuntimeUnavailable(f"{what}: a script did not load") from failure
    raise _RuntimeUnreadable(f"{what}: not found in its scripts")


def _crawl_error(errors: list) -> Unavailable:
    name, exc = errors[0]
    error = _RuntimeUnavailable(_clean(
        f"crawl could not read {len(errors)} seeds or profiles, "
        f"first {name.split('?')[0]}: {exc}"), getattr(exc, "status", None))
    error.__cause__ = exc
    return error


def _get_client_id(session=None, timeout: float | None = None) -> str:
    global _CLIENT_ID
    with _CLIENT_ID_LOCK:
        if not _CLIENT_ID:
            # a timeout is passed on only when set: a patch may not take one
            limit = {} if timeout is None else {"timeout": timeout}
            _CLIENT_ID = _fetch_client_id(session=session, **limit)
        return _CLIENT_ID


def _invalidate_client_id() -> None:
    global _CLIENT_ID
    with _CLIENT_ID_LOCK:
        _CLIENT_ID = None


def _ydl_import():
    try:
        import yt_dlp  # noqa: PLC0415
        return yt_dlp
    except ImportError as e:
        raise ImportError(
            "yt-dlp is required for downloads; "
            "install with: pip install nuvem_de_som[yt-dlp]"
        ) from e


def _ydl_call(what: str, call):
    """The result of a yt-dlp *call*, with every failure as a :class:`SoundCloudError`."""
    try:
        return call()
    except Exception as exc:  # yt-dlp has no status on its errors
        status = re.search(r"HTTP Error (\d{3})", str(exc))
        status = int(status[1]) if status else None
        cause = _cause(exc)
        library = type(exc) if type(exc).__module__.startswith("yt_dlp") else None
    error = (_status_error(status, {}, what) if status
             else Unavailable(f"{what}: yt-dlp failed"))
    error.status = status
    if library:  # a caller may catch the error of yt-dlp
        error = _with_base(error, library)
        error.exc_info = None
    raise error from cause


def restriction(raw: dict) -> str:
    """Why the raw track *raw* has no full, plain stream: ``"preview"``,
    ``"blocked"``, ``"encrypted"``, or ``""`` when it has one."""
    transcodings = _transcodings(raw)
    if raw.get("policy") == "BLOCK" or raw.get("access") == "blocked":
        return "blocked"
    if (raw.get("access") not in (None, "playable") or raw.get("policy") == "SNIP"
            or raw.get("monetization_model") == "SUB_HIGH_TIER"
            or any(t.get("snipped") for t in transcodings)):
        return "preview"
    if transcodings and all(_encrypted(t) for t in transcodings):
        return "encrypted"
    return ""


class StreamURL(str):
    """A stream address. ``restriction`` is ``""`` for a full, plain stream,
    else ``"preview"``, ``"blocked"`` or ``"encrypted"``."""

    restriction = ""


class DownloadedTrack(type(Path())):
    """The path of a saved track, with the ``restriction`` of its stream."""

    restriction = ""

    def __reduce__(self):  # Path keeps only its parts in a pickle or a copy
        return type(self), (str(self),), {"restriction": self.restriction}


def _restricted(result, reason: str, what: str):
    """*result* with its restriction, and a warning when it has one."""
    result.restriction = reason
    if reason:
        log.warning("%s: SoundCloud gives only a restricted stream (%s)", what, reason)
    return result


def _encrypted(transcoding: dict) -> bool:
    return "encrypted" in str((transcoding.get("format") or {}).get("protocol") or "")


def _empty_track(url: str = "") -> dict:
    """Return an empty track dict with the canonical key set."""
    return {"title": "", "url": url, "artist": "", "artist_url": "", "image": "",
            "duration": None}


_AUDIO_CHANNELS_STEREO = "stereo"


def _track_dict_to_release(d: dict) -> Release:
    """Convert an internal track dict to a mediavocab Release.

    The dict may include the optional enrichment keys:
    ``permalink`` (slug → ``Work.aka``), ``content_genres`` (list[str]),
    ``license`` (mapped SPDX), ``release_date`` (ISO 8601), ``codec``,
    ``bitrate``, ``audio_channels``, and ``country`` on the uploader.
    Unknown keys are ignored.
    """
    external_ids: dict[str, str] = {}
    if d.get("track_id") is not None:
        external_ids["soundcloud_track_id"] = str(d["track_id"])
    if d.get("user_id") is not None:
        external_ids["soundcloud_user_id"] = str(d["user_id"])

    credits: list[Credit] = []
    if d.get("artist"):
        artist_ref = EntityRef(
            name=d["artist"],
            kind=EntityKind.PERSON,
            external_ids=({"soundcloud_user_id": str(d["user_id"])}
                          if d.get("user_id") is not None else {}),
        )
        credits.append(Credit(
            entity=artist_ref,
            role="Performer",
            relation_role=RelationRole.PERFORMER,
            section=CreditSection.PRINCIPAL,
        ))

    work = Work(
        title=d.get("title") or "",
        media_type=MediaType.MUSIC,
        runtime=(float(d["duration"])
                 if _seconds(d.get("duration")) is not None else None),
        credits=credits,
        content_genres=list(d.get("content_genres") or []),
        country=d.get("country") or "",
        aka=[d["permalink"]] if d.get("permalink") else [],
        external_ids=external_ids,
        extra={key: d[key] for key in ("artist_url", "restriction") if d.get(key)},
    )
    return Release(
        work=work,
        uri=d.get("url") or "",
        image=d.get("image") or "",
        stream_mode=StreamMode.ON_DEMAND,
        codec=d.get("codec") or "",
        bitrate=d.get("bitrate") or "",
        audio_channels=d.get("audio_channels") or "",
        license=d.get("license") or "",
        release_date=d.get("release_date") or None,
        external_ids=external_ids,
    )


def _sc_user_to_dict(u: dict, artist_url: str | None = None) -> dict:
    """Normalize a raw SoundCloud API user object to our internal user dict.

    Centralises field extraction so every call site (search_people,
    resolve_user, get_followers, get_following, …) produces a consistent
    representation with the same optional fields present.
    """
    url = artist_url or u.get("permalink_url") or ""
    if not isinstance(url, str):
        raise TypeError("the address of the user is not text")
    return {
        "artist":           u.get("username") or "",
        "artist_url":       url,
        "image":            u.get("avatar_url") or "",
        "user_id":          u.get("id"),
        "country":          u.get("country_code") or "",
        "permalink":        u.get("permalink") or "",
        "verified":         bool(u.get("verified")),
        "followers_count":  u.get("followers_count"),
        "followings_count": u.get("followings_count"),
        "track_count":      u.get("track_count"),
    }


def _user_dict_to_entity(d: dict) -> Entity:
    """Convert an internal user/artist dict to a mediavocab Entity.

    Optional keys: ``country`` (ISO 3166 alpha-2 from SoundCloud
    ``country_code``), ``permalink`` (URL slug), ``verified``,
    ``followers_count``, ``followings_count``, ``track_count``.
    All optional keys are surfaced via ``extra``.
    """
    external_ids: dict[str, str] = {}
    if d.get("user_id") is not None:
        external_ids["soundcloud_user_id"] = str(d["user_id"])
    extra: dict[str, str] = {"image": d.get("image") or ""}
    if d.get("artist_url"):
        extra["artist_url"] = d["artist_url"]
    if d.get("country"):
        extra["country"] = d["country"]
    if d.get("permalink"):
        extra["permalink"] = d["permalink"]
    if d.get("verified"):
        extra["verified"] = "1"
    for cnt_key in ("followers_count", "followings_count", "track_count"):
        if d.get(cnt_key) is not None:
            extra[cnt_key] = str(d[cnt_key])
    return Entity(
        name=d.get("artist") or "",
        kind=EntityKind.PERSON,
        external_ids=external_ids,
        extra=extra,
    )


def _set_dict_to_release(d: dict) -> Release:
    """Convert an internal playlist/set dict to a mediavocab Release.

    Optional ``tracks`` (list of internal track dicts) is converted to a
    typed ``Work.tracklist`` of :class:`mediavocab.Appearance` entries.
    """
    external_ids: dict[str, str] = {}
    if d.get("playlist_id") is not None:
        external_ids["soundcloud_playlist_id"] = str(d["playlist_id"])
    if d.get("user_id") is not None:
        external_ids["soundcloud_user_id"] = str(d["user_id"])

    credits: list[Credit] = []
    if d.get("artist"):
        artist_ref = EntityRef(
            name=d["artist"],
            kind=EntityKind.PERSON,
            external_ids=({"soundcloud_user_id": str(d["user_id"])}
                          if d.get("user_id") is not None else {}),
        )
        credits.append(Credit(
            entity=artist_ref,
            role="Creator",
            relation_role=RelationRole.CREATOR,
            section=CreditSection.PRINCIPAL,
        ))

    tracklist: list[Appearance] = []
    for i, t in enumerate(d.get("tracks") or [], start=1):
        if not t.get("title"):
            continue
        track_release = _track_dict_to_release(t)
        tracklist.append(Appearance(work=track_release.work, position=i))

    work = Work(
        title=d.get("title") or "",
        media_type=MediaType.MUSIC,
        credits=credits,
        content_genres=list(d.get("content_genres") or []),
        aka=[d["permalink"]] if d.get("permalink") else [],
        tracklist=tracklist,
        external_ids=external_ids,
        extra=({"artist_url": d["artist_url"]} if d.get("artist_url") else {}),
    )
    return Release(
        work=work,
        uri=d.get("url") or "",
        image=d.get("image") or "",
        stream_mode=StreamMode.ON_DEMAND,
        license=d.get("license") or "",
        release_date=d.get("release_date") or None,
        external_ids=external_ids,
    )


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------

class SoundCloudBase(ABC):
    """Abstract interface — one class per backend, all methods required.

    All public methods return mediavocab objects:
    - track methods yield ``Release`` (with ``Work`` embedded)
    - people/user methods yield or return ``Entity``
    - set methods yield ``Release``
    """

    # -- required ------------------------------------------------------------

    @abstractmethod
    def search_tracks(self, query: str, limit: int = 10) -> Iterator[Release]:
        """Yield Release objects matching *query*."""

    @abstractmethod
    def search_people(self, query: str, limit: int = 10) -> Iterator[Entity]:
        """Yield Entity objects matching *query*."""

    @abstractmethod
    def search_sets(self, query: str, limit: int = 10) -> Iterator[Release]:
        """Yield Release objects for playlists/sets matching *query*."""

    @abstractmethod
    def get_tracks(self, url: str, limit: int = 200) -> Iterator[Release]:
        """Yield Release objects for an artist profile or set URL."""

    @abstractmethod
    def resolve_stream(self, track_url: str, prefer: str = "progressive",
                       allow_restricted: bool = True) -> str:
        """Resolve a SoundCloud track URL to a direct audio stream URL.

        Parameters
        ----------
        track_url:
            SoundCloud track permalink.
        prefer:
            ``"progressive"`` (direct MP3/AAC, seekable) or ``"hls"`` (m3u8).
        allow_restricted:
            ``False`` raises :class:`StreamRestricted` when there is only a
            preview, a blocked or an encrypted stream. By default such a stream
            is returned, its ``restriction`` names the cause, and a warning is
            logged.

        Raises :class:`NotFound` when the track or its stream does not exist.
        """

    @abstractmethod
    def resolve_user(self, profile_url: str) -> Entity:
        """Resolve a profile URL to an Entity, or raise :class:`NotFound`."""

    @abstractmethod
    def resolve_track(self, track_url: str) -> Release:
        """Resolve a track permalink URL to a Release, or raise :class:`NotFound`."""

    # -- concrete shared -----------------------------------------------------

    def crawl(
        self,
        seeds: list[str],
        *,
        social_depth: int = 50,
        max_artists: int = 0,
        seen: set[str] | None = None,
    ) -> Iterator[Entity]:
        """Yield Entity objects discovered from *seeds* via social-graph BFS.

        The default implementation does a flat search-people expansion with no
        social-graph traversal (suitable for HTML/yt-dlp backends that lack
        follower APIs).  Override in subclasses that have follower endpoints.

        A seed that does not exist is left out. Raises :class:`Unavailable`
        after the last seed if the reply for a seed could not be read.
        """
        if seen is None:
            seen = set()
        yielded = 0
        unreadable: list[tuple[str, Exception]] = []
        for seed in seeds:
            query = seed if not seed.startswith("http") else ""
            if not query:
                try:
                    entity = self.resolve_user(seed)
                except NotFound:
                    continue
                except UnreadableReply as exc:
                    unreadable.append((seed, exc))
                    continue
                if entity and seed not in seen:
                    seen.add(seed)
                    yield entity
                    yielded += 1
                    if max_artists and yielded >= max_artists:
                        break
            else:
                for entity in self.search_people(query, limit=social_depth):
                    url = entity.extra.get("artist_url") or ""
                    if url and url not in seen:
                        seen.add(url)
                        yield entity
                        yielded += 1
                        if max_artists and yielded >= max_artists:
                            break
            if max_artists and yielded >= max_artists:
                break
        if unreadable:
            raise _crawl_error(unreadable)

    def search(self, query: str, limit: int = 10) -> Iterator[Release]:
        """Combined search: artist tracks + set tracks + direct track search."""
        for person in self.search_people(query, limit=3):
            url = person.extra.get("artist_url") or ""
            if url:
                yield from self.get_tracks(url, limit=5)
        for pl in self.search_sets(query, limit=3):
            url = pl.uri or ""
            if url:
                yield from self.get_tracks(url, limit=5)
        yield from self.search_tracks(query, limit=limit)


# ---------------------------------------------------------------------------
# Backend 1: SoundCloud API v2
# ---------------------------------------------------------------------------

class SoundCloudAPI(SoundCloudBase):
    """SoundCloud internal API v2 backend.

    Full metadata (display name, artwork, duration) in a single call per query.
    Requires only ``requests`` — no yt-dlp for search, listing, or stream
    resolution.  Stream resolution uses the transcodings endpoint natively.

    Pass ``session=`` to inject a custom HTTP session (e.g. ``curl_cffi``
    for browser impersonation).  Defaults to :func:`transport.default_session`.
    """

    timeout = None  # a subclass may not call __init__

    def __init__(self, session=None, timeout: float | None = None):
        """*timeout* is the limit in seconds of each request; the default is 10,
        and 60 for a download."""
        self.session = session if session is not None else default_session()
        self.timeout = timeout

    def _call(self, endpoint: str, *, from_reply: bool = False, **params) -> dict:
        """Call an API v2 endpoint; refresh client_id automatically on 401/403."""
        item = params.get("url") or params.get("q") or ""
        item = str(item).split("?")[0]
        try:
            path = urllib.parse.urlsplit(endpoint).path
        except ValueError:  # only an address of a reply can be this broken
            raise UnreadableReply("SoundCloud: an address of a reply cannot be read") from None
        what = _clean(f"SoundCloud {path} {item}".strip())
        for attempt in range(2):
            limit = {} if self.timeout is None else {"timeout": self.timeout}
            cid = _get_client_id(session=self.session, **limit)
            try:
                resp = _get(
                    self.session, endpoint, what, from_reply=from_reply,
                    params={"client_id": cid, **params},
                    timeout=self.timeout or 10,
                    headers=_SC_HEADERS,
                )
                break
            except NotFound as exc:
                # the API answers JSON: a 404 page does not say the item is gone
                kind = str(exc.response.headers.get("Content-Type") or "").lower()
                if "html" not in kind:
                    raise
                raise _HTTPUnavailable(str(exc), 404, response=exc.response) from exc.__cause__
            except (AccessDenied, Unavailable) as exc:
                # a rejected id, or a challenge that a new id may pass
                rejected = (isinstance(exc, AccessDenied)
                            or exc.status in (401, 403)
                            or isinstance(exc.__cause__, RuntimeError))
                if attempt or not rejected:
                    raise
                log.debug("%s, refreshing client_id", exc)
                _invalidate_client_id()
        try:
            data = resp.json()
        except (ValueError, RecursionError) as exc:
            cause, raised = _cause(exc), type(exc)
        else:
            # /tracks?ids= is the one endpoint that answers with a list
            wanted = list if urllib.parse.urlsplit(endpoint).path == "/tracks" else dict
            if isinstance(data, wanted):
                return data
            raise UnreadableReply(f"{what}: the reply has an unknown layout")
        error = _NotJSON(f"{what}: the reply is not JSON")
        if raised is RecursionError:
            error = _with_base(error, raised)
        raise error from cause

    def _page(self, endpoint: str, *, may_lack: bool = False, **params) -> dict:
        """A reply that has a ``collection`` list, which can be empty.

        With *may_lack*, a missing or ``null`` list is empty too.
        """
        data = self._call(endpoint, **params)
        if may_lack and data.get("collection") is None:
            log.warning("%s: the reply has no list, read as empty",
                        _clean(urllib.parse.urlsplit(endpoint).path.strip("/")))
            data["collection"] = []
        if not isinstance(data.get("collection"), list):
            what = _clean(urllib.parse.urlsplit(endpoint).path.strip("/"))
            raise UnreadableReply(f"{what}: the reply has no list of items")
        return data

    def _resolve(self, url: str) -> dict:
        """The resource at *url*."""
        return self._call("https://api-v2.soundcloud.com/resolve", url=url)

    def _resolve_kind(self, url: str, kind: str) -> dict:
        resource = self._resolve(url)
        if _kind(resource, url) != kind:
            raise NotFound(_clean(f"no {kind} at {url.split('?')[0]}"))
        return resource

    def _user_id(self, profile_url: str):
        return self._id_of(self._resolve_kind(profile_url, "user"), profile_url)

    @staticmethod
    def _id_of(resource: dict, profile_url: str) -> int:
        user_id = resource.get("id")
        if not user_id or not isinstance(user_id, int):
            raise UnreadableReply(_clean(f"no user id for {profile_url.split('?')[0]}"))
        return user_id

    def _list(self, what: str, endpoint: str, limit: int, size: int, convert,
              may_lack: bool = False) -> Iterator:
        """The items of the pages of *endpoint*, at most *limit*. With
        *may_lack*, the first page may lack its list."""
        limit = sys.maxsize if limit is None else limit
        items, collected, bad_pages, seen = _Items(what), 0, 0, set()
        while endpoint and collected < limit:
            if endpoint in seen:
                if not items.read:
                    raise UnreadableReply(f"{what}: the pages repeat")
                # an error would drop the items that were read
                log.warning("%s: the pages repeat, so the list ends here", what)
                break
            seen.add(endpoint)
            page = self._page(endpoint, may_lack=may_lack, limit=min(size, limit - collected),
                              linked_partitioning=1,
                              from_reply=len(seen) > 1)  # a next_href
            may_lack = False
            before = items.read
            for item in items.each(page["collection"], convert):
                yield item
                collected += 1
                if collected >= limit:
                    items.report()
                    return
            # two pages in a row with nothing readable end the list
            bad_pages = bad_pages + 1 if items.report() and items.read == before else 0
            if bad_pages >= 2:
                if items.read:
                    log.warning("%s: two pages cannot be read, so the list ends here", what)
                break
            endpoint = page.get("next_href")
            if endpoint and not str(endpoint).startswith("http"):
                raise UnreadableReply(f"{what}: the address of the next page cannot be read")
        items.end()

    @staticmethod
    def _parse_track(t: dict, artist_url: str | None = None) -> dict:
        user = t.get("user") or {}
        image = t.get("artwork_url") or user.get("avatar_url") or ""
        duration = _seconds(t.get("duration"))
        duration = duration // 1000 if duration is not None else None
        codec, bitrate = _parse_transcodings(_transcodings(t))
        # SoundCloud release dates are ISO 8601 (e.g. ``2018-09-25T15:36:31Z``).
        # Take the date prefix only — Release.release_date is validated as IsoDate.
        release_date = _release_date(t.get("display_date") or t.get("created_at"))
        return {
            "title": t.get("title") or "",
            "url": t.get("permalink_url") or "",
            "artist": user.get("username") or "",
            # the page of the set or list only for a track with no user data
            "artist_url": (user.get("permalink_url") if user else artist_url) or "",
            "restriction": restriction(t),
            "image": image,
            "duration": duration,
            "track_id": t.get("id"),
            "user_id": user.get("id"),
            "permalink": t.get("permalink") or "",
            "content_genres": _build_genres(t.get("genre"), t.get("tag_list")),
            "license": _map_license(t.get("license")),
            "release_date": release_date,
            "codec": codec,
            "bitrate": bitrate,
            "audio_channels": _AUDIO_CHANNELS_STEREO if codec else "",
            "country": (user.get("country_code") or "") if user else "",
        }

    def _search(self, kind: str, query: str, limit: int, convert) -> Iterator:
        limit = _limit(limit)
        what = _clean(f"SoundCloud search {kind} {str(query).split('?')[0]}")
        with _reading(what):
            data = self._page(f"https://api-v2.soundcloud.com/search/{kind}",
                              q=query, limit=limit)
            items = _Items(what)
            yield from items.each(data["collection"], convert)
            items.end()

    def _track(self, t: dict, artist_url: str | None = None) -> Release:
        return _track_dict_to_release(self._parse_track(t, artist_url=artist_url))

    def search_tracks(self, query: str, limit: int = 10) -> Iterator[Release]:
        yield from self._search("tracks", query, limit, self._track)

    def search_people(self, query: str, limit: int = 10) -> Iterator[Entity]:
        yield from self._search("users", query, limit, lambda u: _user_dict_to_entity(
            _sc_user_to_dict(u)))

    def search_sets(self, query: str, limit: int = 10) -> Iterator[Release]:
        yield from self._search("playlists", query, limit, self._set)

    def _set(self, p: dict) -> Release:
        user = p.get("user") or {}
        artist_url = user.get("permalink_url") or ""

        def listed(t):
            if not t.get("title"):
                return None
            parsed = self._parse_track(t, artist_url=artist_url)
            _track_dict_to_release(parsed)  # a bad track is left out, not the set
            return parsed

        return _set_dict_to_release({
            "title": p.get("title") or "",
            "url": p.get("permalink_url") or "",
            "artist": user.get("username") or "",
            "artist_url": artist_url,
            "image": p.get("artwork_url") or user.get("avatar_url") or "",
            "playlist_id": p.get("id"),
            "user_id": user.get("id"),
            "permalink": p.get("permalink") or "",
            "content_genres": _build_genres(p.get("genre"), p.get("tag_list")),
            "license": _map_license(p.get("license")),
            "release_date": _release_date(p.get("display_date") or p.get("created_at")),
            "tracks": list(_Items("SoundCloud set").each(p.get("tracks") or [], listed)),
        })

    def get_tracks(self, url: str, limit: int = 200) -> Iterator[Release]:
        what = _clean(f"SoundCloud tracks of {url.split('?')[0]}")
        limit = _limit(limit)
        with _reading(what):
            resource = self._resolve(url)
            kind = _kind(resource, url)
            if kind == "user":
                user_id = self._id_of(resource, url)
                artist_url = resource.get("permalink_url") or url
                yield from self._list(
                    what, f"https://api-v2.soundcloud.com/users/{user_id}/tracks",
                    limit, 50, lambda t: self._track(t, artist_url))
            elif kind == "playlist":
                yield from self._set_tracks(what, resource, url, limit)
            else:
                log.debug("get_tracks: unexpected resource kind %r for %s", kind, _clean(url))

    def _set_tracks(self, what: str, resource: dict, url: str,
                    limit: int) -> Iterator[Release]:
        artist_url = (resource.get("user") or {}).get("permalink_url") or ""
        tracks = resource.get("tracks")
        if not isinstance(tracks, list):
            raise UnreadableReply(f"{what}: the set has no list of tracks")
        tracks = _head(tracks, limit)
        items = _Items(what)
        # a long set names its later tracks by id only
        ids = [str(t["id"]) for t in tracks if isinstance(t, dict)
               and not t.get("title") and isinstance(t.get("id"), int)]
        full = {}
        for start in range(0, len(ids), 50):
            for number, t in enumerate(self._call("https://api-v2.soundcloud.com/tracks",
                                                  ids=",".join(ids[start:start + 50]))):
                if isinstance(t, dict) and isinstance(t.get("id"), int):
                    full[t["id"]] = t
                else:
                    items.bad(t, number, TypeError("a track without an id"))
        untitled = []

        def listed(t):
            if not t.get("title"):
                t = full.get(t.get("id"), t)
            if not t.get("title"):
                untitled.append(t)
                return None
            return self._track(t, artist_url)

        found = list(items.each(tracks, listed))
        if untitled:
            log.warning("%d of %d tracks of %s have no data and are left out",
                        len(untitled), len(tracks), _clean(url))
        yield from found
        items.end()

    def resolve_stream(self, track_url: str, prefer: str = "progressive",
                       allow_restricted: bool = True) -> str:
        """Resolve track URL to a direct audio stream via transcodings — no yt-dlp.

        Parameters
        ----------
        prefer:
            ``"progressive"`` (direct MP3/AAC, seekable) or ``"hls"`` (m3u8).
        allow_restricted:
            ``False`` raises :class:`StreamRestricted` when there is only a
            restricted stream.
        """
        if prefer not in _PREFER_VALUES:
            raise ValueError(f"prefer must be 'progressive' or 'hls'; got {prefer!r}")
        what = _clean(f"stream of {track_url.split('?')[0]}")
        with _reading(what):
            return self._stream(what, track_url, prefer, allow_restricted)

    def _stream(self, what: str, track_url: str, prefer: str,
                allow_restricted: bool) -> str:
        resource = self._resolve_kind(track_url, "track")
        reason = restriction(resource)
        if reason and not allow_restricted:
            raise StreamRestricted(f"{what}: only a restricted stream ({reason})", reason)
        transcodings = _transcodings(resource)
        if not allow_restricted:
            transcodings = [t for t in transcodings if not _encrypted(t)]
        # Prefer the requested protocol, then the highest quality within it
        # (mirrors _parse_transcodings so resolve_stream/download_track pick
        # the same best-quality entry that codec/bitrate metadata describes).
        quality_rank = {"hq": 0, "sq": 1}
        ordered = sorted(
            transcodings,
            key=lambda t: (
                _encrypted(t),
                0 if (t.get("format") or {}).get("protocol") == prefer else 1,
                quality_rank.get(str(t.get("quality") or "").lower(), 9),
            ),
        )
        failure = None
        for tc in ordered:
            stream_url = tc.get("url")
            if not stream_url:
                continue
            if not isinstance(stream_url, str):
                failure = UnreadableReply(f"{what}: a transcoding has no address")
                continue
            try:
                reply = self._call(stream_url, from_reply=True)
            except SoundCloudError as exc:  # another transcoding may work
                failure = exc
                continue
            result = reply.get("url")
            if result and isinstance(result, str):
                return _restricted(StreamURL(result),
                                   reason or ("encrypted" if _encrypted(tc) else ""), what)
            failure = UnreadableReply(f"{what}: the reply has no address")
        if failure:
            raise failure
        raise NotFound(f"{what}: the track has no stream")

    def resolve_user(self, profile_url: str) -> Entity:
        """Resolve a profile URL to an Entity via API v2."""
        with _reading(_clean(f"SoundCloud user {profile_url.split('?')[0]}")):
            u = self._resolve_kind(profile_url, "user")
            return _user_dict_to_entity(_sc_user_to_dict(u, artist_url=profile_url))

    def resolve_track(self, track_url: str) -> Release:
        """Resolve a track URL to a Release via API v2."""
        with _reading(_clean(f"SoundCloud track {track_url.split('?')[0]}")):
            return self._track(self._resolve_kind(track_url, "track"))

    def _people(self, profile_url: str, kind: str, limit: int) -> Iterator[Entity]:
        what = _clean(f"SoundCloud {kind} of {profile_url.split('?')[0]}")
        limit = _limit(limit)
        with _reading(what):
            user_id = self._user_id(profile_url)
            yield from self._list(
                what, f"https://api-v2.soundcloud.com/users/{user_id}/{kind}", limit, 200,
                lambda u: _user_dict_to_entity(_sc_user_to_dict(u)))

    def get_followers(self, profile_url: str, limit: int = 200) -> Iterator[Entity]:
        """Yield Entity objects for users who follow the given profile."""
        yield from self._people(profile_url, "followers", limit)

    def get_following(self, profile_url: str, limit: int = 200) -> Iterator[Entity]:
        """Yield Entity objects for users that the given profile follows."""
        yield from self._people(profile_url, "followings", limit)

    def get_reposts(self, profile_url: str, limit: int = 50) -> Iterator[Release]:
        """Yield Release objects for tracks reposted by the given profile."""
        what = _clean(f"SoundCloud reposts of {profile_url.split('?')[0]}")

        def reposted(item):
            track = item.get("track") or {}
            if not track.get("title"):
                return None
            user = track.get("user") or {}
            return self._track(track, user.get("permalink_url") or "")

        limit = _limit(limit)
        with _reading(what):
            user_id = self._user_id(profile_url)
            # SoundCloud's web client reads a missing list here as empty; on a
            # later page that would pass a cut list as complete
            yield from self._list(
                what, f"https://api-v2.soundcloud.com/stream/users/{user_id}/reposts",
                limit, 50, reposted, may_lack=True)

    # -- crawl (social-graph BFS) --------------------------------------------

    def crawl(
        self,
        seeds: list[str],
        *,
        social_depth: int = 50,
        max_artists: int = 0,
        seen: set[str] | None = None,
        pending: list[str] | None = None,
    ) -> Iterator[Entity]:
        """Yield Entity objects via social-graph BFS from seed profile URLs.

        Starting from *seeds* (SoundCloud profile URLs), each artist's
        followers and followings are fetched and added to the frontier.  This
        discovers artists that have no MusicBrainz or Wikidata presence —
        they only appear because they are socially connected to known artists.

        Parameters
        ----------
        seeds:
            Iterable of SoundCloud profile URLs, e.g.
            ``["https://soundcloud.com/noisia"]``.  Keyword queries are also
            accepted: if a value does not start with ``"http"``, it is treated
            as a ``search_people`` query and the first result's URL is used as
            the seed.
        social_depth:
            How many followers / followings to enqueue per artist.
        max_artists:
            Stop after this many artists have been yielded.  0 = unlimited.
        seen:
            Optional external set of already-visited profile URLs — lets the
            caller resume across multiple ``crawl()`` calls without revisiting
            the same profiles.  The set is mutated in-place. Only a profile
            that was read in full is added to it.
        pending:
            Profile URLs left by a previous crawl. At the end, replace the
            list contents with failed and unvisited profiles for the next run.

        Raises :class:`Unavailable` after the last profile if a seed or a
        profile could not be read. A profile that does not exist is left out.
        """
        from collections import deque

        if seen is None:
            seen = set()

        frontier: deque[str] = deque(pending or ())
        errors: list[tuple[str, Exception]] = []

        # Resolve seeds: queries → profile URLs
        for seed in seeds:
            if seed.startswith("http"):
                frontier.append(seed)
            else:
                try:
                    for entity in self.search_people(seed, limit=1):
                        url = entity.extra.get("artist_url") or ""
                        if url:
                            frontier.append(url)
                        break
                except Exception as exc:
                    errors.append((seed, exc))

        yielded = 0
        tried: set[str] = set()

        while frontier:
            url = frontier.popleft()
            if url in seen or url in tried:
                continue
            tried.add(url)

            # read the profile and its neighbours before it counts as seen
            try:
                try:
                    entity = self.resolve_user(url)
                except NotFound:
                    seen.add(url)
                    continue
                neighbours = list(self.get_followers(url, limit=social_depth))
                neighbours += list(self.get_following(url, limit=social_depth))
            except Exception as exc:
                log.warning("crawl: %s failed: %s", _clean(url), exc)
                errors.append((url, exc))
                continue
            seen.add(url)

            for neighbour in neighbours:
                furl = neighbour.extra.get("artist_url") or ""
                if furl and furl not in seen:
                    frontier.append(furl)

            yield entity
            yielded += 1
            if max_artists and yielded >= max_artists:
                break

        if pending is not None:
            # A seen parent will not be expanded again on the next run.
            pending[:] = sorted(tried - seen)
            pending.extend(dict.fromkeys(url for url in frontier if url not in seen and url not in tried))

        if errors:
            raise _crawl_error(errors)

    # -- download (pure requests, no yt-dlp) ---------------------------------

    @staticmethod
    def _safe_filename(s: str) -> str:
        """Strip characters that are illegal in filenames on common OSes."""
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s).strip()

    def download_track(self, track_url: str, output_dir: str = ".",
                       verbose: bool = False,
                       allow_restricted: bool = True) -> Path:
        """Download a single track via the API — no yt-dlp required.

        Resolves the progressive (direct MP3/AAC) stream URL and streams the
        response to disk.  The filename is derived from the track's real title
        and artist name fetched from the API.

        Parameters
        ----------
        track_url:
            SoundCloud track permalink.
        output_dir:
            Destination directory (created if absent).
        verbose:
            Log progress to debug.

        Returns the path of the saved file.
        A preview is saved, with a warning, and the ``restriction`` of the
        returned path names it. ``allow_restricted=False`` raises
        :class:`StreamRestricted` instead.

        Raises :class:`NotFound` if there is no stream,
        :class:`UnreadableReply` for an HLS playlist, and :class:`Unavailable`
        if the download is cut.
        """
        try:
            stream_url = self.resolve_stream(track_url, prefer="progressive",
                                             allow_restricted=allow_restricted)
        except NotFound as exc:
            raise _NoStream(str(exc), exc.response) from exc.__cause__
        except UnreadableReply as exc:
            raise _with_base(exc, RuntimeError) from exc.__cause__
        except Unavailable as exc:
            if exc.status != 404:  # a 404 page of the API
                raise
            raise _with_base(exc, RuntimeError) from exc.__cause__
        what = _clean(f"download of {track_url.split('?')[0]}")

        # Fetch metadata for a proper filename
        page = track_url.split("?")[0].rstrip("/")
        slug = _clean(page).rstrip("/").split("/")[-1] or "track"
        private = _clean(page) != page  # the token is not a part of the name
        try:
            resource = self._call("https://api-v2.soundcloud.com/resolve",
                                  url=track_url)
            title = resource.get("title") or (
                f"{slug}-{resource['id']}" if private and resource.get("id") else
                f"{slug}-{hashlib.sha1(page.encode()).hexdigest()[:8]}" if private
                else slug)
            artist = (resource.get("user") or {}).get("username") or ""
            if artist and not title.lower().startswith(artist.lower()):
                fname = f"{artist} - {title}.mp3"
            else:
                fname = f"{title}.mp3"
        except Exception:
            # no id: a digest of the address keeps two private tracks apart
            digest = f"-{hashlib.sha1(page.encode()).hexdigest()[:8]}" if private else ""
            fname = f"{slug}{digest}.mp3"

        fname = self._safe_filename(fname)
        out = Path(output_dir).expanduser()
        out.mkdir(parents=True, exist_ok=True)
        dest = out / fname

        log.debug("Downloading %s → %s", _clean(track_url), dest)
        # stream_url is a pre-signed CDN edge URL (CloudFront/Akamai), not a
        # soundcloud.com endpoint — it isn't Cloudflare-gated, so it doesn't
        # need CloudflareSession/curl_cffi impersonation. Both of those
        # backends buffer the full body regardless of stream=True (curl_cffi
        # has no true streaming mode here, and CloudflareSession._via_curl's
        # kwarg allowlist drops "stream" before it reaches curl_cffi), which
        # would defeat chunked writing for large tracks. Use a plain
        # requests session for this one call so stream=True is honoured.
        part = dest.with_name(dest.name + ".part")
        failure = None
        try:
            with _get(requests, stream_url, what, from_reply=True, stream=True,
                      timeout=self.timeout or 60, headers=_SC_HEADERS) as r:
                size = 0
                with open(part, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        if not size and chunk.startswith(b"#EXTM3U"):
                            raise _RuntimeUnreadable(
                                f"{what}: only an HLS stream, which this backend "
                                "cannot download; use SoundCloudYTDLP")
                        size += len(chunk)
                        f.write(chunk)
                with _reading(what):
                    length = r.headers.get("Content-Length")
                    length = int(length) if length else None
                # with a Content-Encoding the length counts the encoded bytes
                if (length is not None and not r.headers.get("Content-Encoding")
                        and size != length):
                    raise _CutDownload(f"{what}: cut after {size} of {length} bytes")
            part.replace(dest)
        except SoundCloudError:
            raise
        except requests.RequestException as exc:  # the stream stopped
            failure = _cause(exc)
        finally:
            part.unlink(missing_ok=True)
        if failure:
            raise _CutDownload(f"{what}: the stream stopped") from failure

        saved = DownloadedTrack(dest)
        saved.restriction = stream_url.restriction  # resolve_stream warned
        return saved

    def download_tracks(self, track_urls, output_dir: str = ".",
                        verbose: bool = False,
                        allow_restricted: bool = True) -> list[Path]:
        """Download multiple tracks via the API.

        Returns a list of successfully downloaded file paths; failures are
        logged and omitted. Raises the last error if every track failed.
        """
        results = []
        failure = None
        for url in track_urls:
            try:
                results.append(self.download_track(
                    url, output_dir=output_dir, verbose=verbose,
                    allow_restricted=allow_restricted))
            except Exception as exc:
                log.warning("download_track failed for %s: %s", _clean(url), exc)
                failure = exc
        if failure and not results:
            raise failure
        return results

    def download_playlist(self, playlist_url: str, output_dir: str = ".",
                          verbose: bool = False,
                          allow_restricted: bool = True) -> list[Path]:
        """Download every track in an artist page or set URL via the API.

        Tracks are saved into a sub-folder named after the artist inside
        *output_dir*.
        """
        tracks = list(self.get_tracks(playlist_url, limit=sys.maxsize))
        if not tracks:
            return []
        first_credits = tracks[0].work.credits
        artist = (first_credits[0].entity.name if first_credits else None) or "SoundCloud"
        dest_dir = Path(output_dir).expanduser() / self._safe_filename(artist)
        return self.download_tracks(
            (t.uri for t in tracks), output_dir=str(dest_dir), verbose=verbose,
            allow_restricted=allow_restricted,
        )


# ---------------------------------------------------------------------------
# Backend 2: HTML scraper
# ---------------------------------------------------------------------------

class SoundCloudHTML(SoundCloudBase):
    """HTML page scraping backend.

    No API key or yt-dlp needed for metadata.  Artist/set pages return full
    track metadata (artist, artist_url, duration) via schema.org markup.
    Search result pages return title + URL only (no artwork or duration in
    SoundCloud's search HTML).

    ``resolve_stream()`` raises ``NotImplementedError``.  ``resolve_user()`` scrapes Open Graph / JSON-LD from the profile
    page — no API required.

    All track dicts always include the canonical key set; missing values are
    empty string or ``None`` for duration.

    Pass ``session=`` to inject a custom HTTP session (e.g. ``curl_cffi``
    for browser impersonation).  Defaults to :func:`transport.default_session`.
    """

    timeout = None  # a subclass may not call __init__

    def __init__(self, session=None, timeout: float | None = None):
        """*timeout* is the limit in seconds of each request; the default is 10."""
        self.session = session if session is not None else default_session()
        self.timeout = timeout

    def _get_soup(self, url: str) -> BeautifulSoup:
        resp = _get(self.session, url, _clean(f"SoundCloud page {url.split('?')[0]}"),
                    timeout=self.timeout or 10, headers=_SC_HEADERS)
        return BeautifulSoup(resp.content, "html.parser")

    @staticmethod
    def _abs(href: str) -> str:
        return href if href.startswith("http") else "https://soundcloud.com" + href

    @staticmethod
    def _parse_duration(iso: str | None) -> int | None:
        """Parse ISO 8601 duration ``PT00H03M09S`` → seconds, or None on failure."""
        if not iso:
            return None
        m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso)
        # Require at least one component to be present; reject bare "PT"
        if not m or not any(m.groups()):
            return None
        h, mins, s = (int(x or 0) for x in m.groups())
        return h * 3600 + mins * 60 + s

    def _results(self, kind: str, query: str, limit: int, convert) -> Iterator:
        what = _clean(f"SoundCloud page search {kind} {str(query).split('?')[0]}")
        limit = _limit(limit)
        with _reading(what):
            soup = self._get_soup(
                f"https://soundcloud.com/search/{kind}?q=" + urllib.parse.quote(str(query)))

            headings = [h2 for number, h2 in enumerate(soup.find_all("h2"))
                        if limit is None or not number >= limit]

            def linked(h2):
                a = h2.find("a")
                return convert(a.get_text(strip=True), self._abs(a.get("href", ""))) if a else None

            items = _Items(what)
            yield from items.each(headings, linked)
            items.end()

    def search_tracks(self, query: str, limit: int = 10) -> Iterator[Release]:
        yield from self._results("sounds", query, limit, lambda title, url: (
            _track_dict_to_release({
                "title": title, "url": url, "artist": "", "artist_url": "", "image": "",
                "duration": None, "track_id": None, "user_id": None})))

    def search_people(self, query: str, limit: int = 10) -> Iterator[Entity]:
        yield from self._results("people", query, limit, lambda name, url: (
            _user_dict_to_entity({
                "artist": name, "artist_url": url, "image": "", "user_id": None})))

    def search_sets(self, query: str, limit: int = 10) -> Iterator[Release]:
        yield from self._results("sets", query, limit, lambda title, url: (
            _set_dict_to_release({
                "title": title, "url": url, "artist": "", "artist_url": "", "image": "",
                "playlist_id": None, "user_id": None})))

    def get_tracks(self, url: str, limit: int = 20) -> Iterator[Release]:
        """Scrape tracks from an artist or set page.

        Extracts title, URL, artist, artist_url, and duration from the
        schema.org MusicRecording markup — no extra requests, no yt-dlp.
        Images are not available via HTML scraping (empty string).
        """
        what = _clean(f"SoundCloud page tracks of {url.split('?')[0]}")

        limit = _limit(limit)
        limit = sys.maxsize if limit is None else limit

        def listed(item):
            h2 = item.find("h2", itemprop="name")
            links = h2.find_all("a") if h2 else []
            if not links:
                return None
            track_href = self._abs(links[0].get("href", ""))
            if track_href == url:
                return None
            artist_name, artist_href = "", ""
            if len(links) >= 2:
                artist_name = links[1].get_text(strip=True)
                artist_href = self._abs(links[1].get("href", ""))
            dur_meta = item.find("meta", itemprop="duration")
            return _track_dict_to_release({
                "title": links[0].get_text(strip=True),
                "url": track_href,
                "artist": artist_name,
                "artist_url": artist_href,
                "image": "",
                "duration": self._parse_duration(
                    dur_meta.get("content") if dur_meta else None),
                "track_id": None,
                "user_id": None,
            })

        with _reading(what):
            soup = self._get_soup(url)
            items, collected = _Items(what), 0
            if limit <= 0:
                return
            for release in items.each(soup.find_all("article", itemprop="track"), listed):
                yield release
                collected += 1
                if collected >= limit:
                    items.report()
                    return
            items.end()

    def resolve_stream(self, track_url: str, prefer: str = "progressive",
                       allow_restricted: bool = True) -> str:
        """Not supported by the HTML backend.

        SoundCloud stream URLs are signed and not available in page HTML.
        Use ``SoundCloudAPI`` or ``SoundCloudYTDLP`` for stream resolution.
        """
        raise NotImplementedError(
            "SoundCloudHTML cannot resolve stream URLs. "
            "Use SoundCloudAPI (no extra deps) or SoundCloudYTDLP."
        )

    def resolve_user(self, profile_url: str) -> Entity:
        """Scrape display name and avatar from a profile page via Open Graph / JSON-LD."""
        with _reading(_clean(f"SoundCloud page {profile_url.split('?')[0]}")):
            return self._profile(profile_url)

    def _profile(self, profile_url: str) -> Entity:
        import json as _json  # noqa: PLC0415
        soup = self._get_soup(profile_url)
        artist: str | None = None
        image: str | None = None

        og_title = soup.find("meta", property="og:title")
        if og_title:
            artist = og_title.get("content", "").split(" |")[0].strip() or None
        og_img = soup.find("meta", property="og:image")
        if og_img:
            image = og_img.get("content")

        if not artist:
            ld = soup.find("script", type="application/ld+json")
            if ld:
                try:
                    artist = _json.loads(ld.string or "{}").get("name") or None
                except Exception:
                    pass

        if not artist:
            raise UnreadableReply(_clean(f"no profile on the page {profile_url.split('?')[0]}"))
        return _user_dict_to_entity({"artist": artist, "artist_url": profile_url,
                                     "image": image or "", "user_id": None})

    def resolve_track(self, track_url: str) -> Release:
        """Best-effort scrape of a track page — no numeric ids.

        SoundCloud doesn't expose the track id in plain HTML in a stable
        location, so this backend returns ``track_id``/``user_id`` as
        ``None``. Callers needing the numeric id should let the
        :class:`SoundCloud` orchestrator fall through to the API v2 or
        yt-dlp backends.
        """
        with _reading(_clean(f"SoundCloud page {track_url.split('?')[0]}")):
            return self._page_track(track_url)

    def _page_track(self, track_url: str) -> Release:
        meta = self.get_track_meta(track_url)
        if not meta:
            raise UnreadableReply(_clean(f"no track on the page {track_url.split('?')[0]}"))
        soup = self._get_soup(track_url)
        og_title = soup.find("meta", property="og:title")
        title = og_title.get("content", "").strip() if og_title else ""
        return _track_dict_to_release({
            "title": title,
            "url": track_url,
            "artist": meta.get("artist") or "",
            "artist_url": "",
            "image": meta.get("image") or "",
            "duration": None,
            "track_id": None,
            "user_id": None,
        })

    # -- HTML-specific helpers -----------------------------------------------

    def get_track_meta(self, track_url: str) -> dict:
        """Scrape artist name and thumbnail from a track page (no yt-dlp).

        Makes one extra HTTP request.  Use ``get_tracks()`` on an artist page
        for bulk metadata without extra requests.
        """
        with _reading(_clean(f"SoundCloud page {track_url.split('?')[0]}")):
            return self._meta(track_url)

    def _meta(self, track_url: str) -> dict:
        import json as _json  # noqa: PLC0415
        soup = self._get_soup(track_url)
        image, artist = None, None
        og_img = soup.find("meta", property="og:image")
        if og_img:
            image = og_img.get("content")
        ld = soup.find("script", type="application/ld+json")
        if ld:
            try:
                artist = (_json.loads(ld.string or "{}").get("author") or {}).get("name")
            except Exception:
                pass
        if not artist:
            tag = soup.find("a", attrs={"itemprop": "url"})
            if tag:
                artist = tag.get_text(strip=True)
        return {k: v for k, v in {"artist": artist, "image": image}.items() if v}

    def search_tracks_enriched(self, query: str, limit: int = 10) -> Iterator[Release]:
        """search_tracks with artist + image added (one extra HTTP request per track).

        Prefer ``SoundCloudAPI.search_tracks()`` when full metadata is needed
        without extra requests.
        """
        for release in self.search_tracks(query, limit=limit):
            try:
                meta = self.get_track_meta(release.uri)
                artist = meta.get("artist") or ""
                image = meta.get("image") or ""
                updates: dict = {}
                if artist and not release.work.credits:
                    artist_ref = EntityRef(name=artist, kind=EntityKind.PERSON)
                    new_credits = [Credit(entity=artist_ref, role="Performer",
                                         relation_role=RelationRole.PERFORMER,
                                         section=CreditSection.PRINCIPAL)]
                    updates["work"] = release.work.model_copy(
                        update={"credits": new_credits}
                    )
                if image and not release.image:
                    updates["image"] = image
                if updates:
                    release = release.model_copy(update=updates)
            except Exception as exc:
                log.debug("Enrichment failed for %s: %s", _clean(release.uri), exc)
            yield release


# Keep old name as alias for backwards compatibility
SoundCloudScraper = SoundCloudHTML


# ---------------------------------------------------------------------------
# Backend 3: yt-dlp
# ---------------------------------------------------------------------------

class SoundCloudYTDLP(SoundCloudBase):
    """yt-dlp backed SoundCloud client.

    All operations go through yt-dlp.  Provides the most resilient stream
    resolution (yt-dlp tends to be patched faster when SoundCloud rotates
    their signing scheme), but is slower and has no people/set search.

    ``search_people()`` and ``search_sets()`` yield nothing — yt-dlp does not
    expose those endpoints.

    Requires ``pip install nuvem_de_som[yt-dlp]``.
    """

    _limit: dict = {}  # a subclass may not call __init__

    def __init__(self, timeout: float | None = None):
        """*timeout* is the socket limit of yt-dlp in seconds; yt-dlp has its
        own default."""
        self._limit = {"socket_timeout": timeout} if timeout else {}

    def _ydl(self, extra_opts: dict | None = None):
        yt_dlp = _ydl_import()
        opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
        }
        opts.update(self._limit)
        opts.update(extra_opts or {})
        return yt_dlp.YoutubeDL(opts)

    @staticmethod
    def _entry_to_track(entry: dict, artist_url: str = "") -> dict:
        raw_id = entry.get("id")
        try:
            track_id = int(raw_id) if raw_id is not None else None
        except (OverflowError, TypeError, ValueError):
            track_id = None
        return {
            "title": entry.get("title") or "",
            "url": entry.get("url") or entry.get("webpage_url") or "",
            "artist": entry.get("uploader") or entry.get("channel") or "",
            "artist_url": artist_url,
            "image": entry.get("thumbnail") or "",
            "duration": entry.get("duration"),
            "track_id": track_id,
            "user_id": None,
        }

    def search_tracks(self, query: str, limit: int = 10) -> Iterator[Release]:
        what = _clean(f"SoundCloud search {query}")
        limit = _limit(limit)
        count = "all" if limit is None else limit
        with _reading(what):
            with self._ydl() as ydl:
                info = _ydl_call(what, lambda: ydl.extract_info(
                    f"scsearch{count}:{query}", download=False)) or {}
            yield from self._entries(what, info, "")

    def _entries(self, what: str, info: dict, artist_url: str) -> Iterator[Release]:
        items = _Items(what)
        yield from items.each(info.get("entries") or [], lambda entry: _track_dict_to_release(
            self._entry_to_track(entry, artist_url=artist_url)))
        items.end()

    def search_people(self, query: str, limit: int = 10) -> Iterator[Entity]:
        # yt-dlp has no people search endpoint
        return iter([])

    def search_sets(self, query: str, limit: int = 10) -> Iterator[Release]:
        # yt-dlp has no set search endpoint
        return iter([])

    def get_tracks(self, url: str, limit: int = 200) -> Iterator[Release]:
        what = _clean(f"tracks of {url.split('?')[0]}")
        limit = _limit(limit)
        with _reading(what):
            with self._ydl({"playlistend": limit}) as ydl:
                info = _ydl_call(what, lambda: ydl.extract_info(url, download=False)) or {}
            yield from self._entries(what, info, url if "/sets/" not in url else "")

    def resolve_stream(self, track_url: str, prefer: str = "progressive",
                       allow_restricted: bool = True) -> str:
        """Resolve stream URL via yt-dlp full extraction."""
        if prefer not in _PREFER_VALUES:
            raise ValueError(f"prefer must be 'progressive' or 'hls'; got {prefer!r}")
        yt_dlp = _ydl_import()
        what = _clean(f"stream of {track_url.split('?')[0]}")
        with _reading(what):
            return self._stream(yt_dlp, what, track_url, prefer, allow_restricted)

    def _stream(self, yt_dlp, what: str, track_url: str, prefer: str,
                allow_restricted: bool) -> str:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, **self._limit}) as ydl:
            info = _ydl_call(what, lambda: ydl.extract_info(track_url, download=False)) or {}
        formats = info.get("formats") or []
        if not allow_restricted:
            full = [f for f in formats if "preview" not in str(f.get("format_id") or "")]
            if formats and not full:
                raise StreamRestricted(f"{what}: only a preview", "preview")
            formats = full
        target_protocol = "https" if prefer == "progressive" else "m3u8_native"
        # fall back to any format if preferred protocol not found
        chosen = next((f for f in reversed(formats) if f.get("protocol") == target_protocol),
                      formats[-1] if formats else info)
        if chosen.get("url") and not isinstance(chosen["url"], str):
            raise UnreadableReply(f"{what}: the stream address is not text")
        if not chosen.get("url"):
            raise NotFound(f"{what}: the track has no stream")
        preview = "preview" in str(chosen.get("format_id") or "")
        return _restricted(StreamURL(chosen["url"]), "preview" if preview else "", what)

    def resolve_user(self, profile_url: str) -> Entity:
        """Resolve user metadata via yt-dlp channel extraction."""
        with _reading(_clean(f"profile {profile_url.split('?')[0]}")):
            return self._profile(profile_url)

    def _profile(self, profile_url: str) -> Entity:
        yt_dlp = _ydl_import()
        what = _clean(f"profile {profile_url.split('?')[0]}")
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, **self._limit,
                               "extract_flat": True, "playlistend": 0}) as ydl:
            info = _ydl_call(what, lambda: ydl.extract_info(profile_url, download=False)) or {}
        uploader = info.get("uploader") or info.get("channel") or ""
        if not uploader:
            raise UnreadableReply(f"{what}: yt-dlp gave no name")
        return _user_dict_to_entity({
            "artist": uploader,
            "artist_url": profile_url,
            "image": info.get("thumbnail") or "",
            "user_id": info.get("uploader_id") or None,
        })

    def resolve_track(self, track_url: str) -> Release:
        """Resolve a track URL via yt-dlp metadata extraction.

        Backends without a v2 ``/resolve`` endpoint fall back to yt-dlp's
        full metadata pull. The ``track_id`` is what SoundCloud's HTML
        encodes via ``soundcloud:tracks:<id>``.
        """
        with _reading(_clean(f"track {track_url.split('?')[0]}")):
            return self._track(track_url)

    def _track(self, track_url: str) -> Release:
        yt_dlp = _ydl_import()
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, **self._limit}) as ydl:
            info = _ydl_call(_clean(f"track {track_url.split('?')[0]}"),
                             lambda: ydl.extract_info(track_url, download=False)) or {}
        # Pass-through other extractors too — caller asked us to resolve.
        track_id = info.get("id")
        try:
            track_id = int(track_id) if track_id is not None else None
        except (OverflowError, TypeError, ValueError):
            pass
        return _track_dict_to_release({
            "title": info.get("title") or "",
            "url": info.get("webpage_url") or track_url,
            "artist": info.get("uploader") or info.get("artist") or "",
            "artist_url": info.get("uploader_url") or "",
            "image": info.get("thumbnail") or "",
            "duration": info.get("duration"),
            "track_id": track_id,
            "user_id": info.get("uploader_id") or None,
        })

    # -- download ------------------------------------------------------------

    def _download_urls(self, urls: list[str], output_dir: str,
                       verbose: bool, outtmpl_suffix: str,
                       allow_restricted: bool) -> list[Path]:
        yt_dlp = _ydl_import()
        out = Path(output_dir).expanduser()
        out.mkdir(parents=True, exist_ok=True)
        outtmpl = str(out / outtmpl_suffix)
        downloaded: list[Path] = []

        class _Hook:
            def __call__(self, d):
                if d["status"] == "finished":
                    info = d.get("info_dict") or {}
                    preview = "preview" in str(info.get("format_id") or "")
                    downloaded.append(_restricted(
                        DownloadedTrack(d["filename"]), "preview" if preview else "",
                        _clean(f"download of {d['filename']}")))

        opts = {
            "quiet": not verbose,
            "outtmpl": outtmpl,
            "progress_hooks": [_Hook()],
        }
        if not allow_restricted:
            opts["format"] = "bestaudio[format_id!*=preview]/best[format_id!*=preview]"
        with yt_dlp.YoutubeDL({**opts, **self._limit}) as ydl:
            _ydl_call(_clean("download of " + " ".join(u.split("?")[0] for u in urls)),
                      lambda: ydl.download(urls))
        return downloaded

    def download_track(self, track_url: str, output_dir: str = ".",
                       verbose: bool = False,
                       allow_restricted: bool = True) -> Path | None:
        """Download a single track via yt-dlp in its native format.

        Returns the path of the downloaded file, or ``None`` on failure.
        """
        if not allow_restricted:  # raises StreamRestricted for a preview only
            self.resolve_stream(track_url, allow_restricted=False)
        files = self._download_urls(
            [track_url], output_dir, verbose,
            outtmpl_suffix="%(uploader)s - %(title)s.%(ext)s",
            allow_restricted=allow_restricted,
        )
        return files[0] if files else None

    def download_tracks(self, track_urls, output_dir: str = ".",
                        verbose: bool = False,
                        allow_restricted: bool = True) -> list[Path]:
        """Download multiple tracks via yt-dlp.

        Returns only paths of successfully downloaded files.
        """
        results = []
        for u in track_urls:
            path = self.download_track(u, output_dir=output_dir, verbose=verbose,
                                       allow_restricted=allow_restricted)
            if path is not None:
                results.append(path)
        return results

    def download_playlist(self, playlist_url: str, output_dir: str = ".",
                          verbose: bool = False,
                          allow_restricted: bool = True) -> list[Path]:
        """Download every track in an artist page or set URL via yt-dlp.

        A sub-folder named after the artist is created automatically inside
        *output_dir*.
        """
        return self._download_urls(
            [playlist_url], output_dir, verbose,
            outtmpl_suffix="%(uploader)s/%(title)s.%(ext)s",
            allow_restricted=allow_restricted,
        )


# ---------------------------------------------------------------------------
# Orchestrator — subclass of SoundCloudBase, falls through to concrete backends
# ---------------------------------------------------------------------------

class SoundCloud(SoundCloudBase):
    """SoundCloud orchestrator — API v2 → yt-dlp → HTML, with transparent fallback.

    Use the concrete classes directly when you need a specific backend:

    - ``SoundCloudAPI()``    — full metadata, no yt-dlp
    - ``SoundCloudHTML()``   — HTML scraper, no extra deps
    - ``SoundCloudYTDLP()``  — yt-dlp backed stream resolution

    Pass ``session=`` to inject a custom HTTP session for the API and HTML
    backends.  Note: :class:`SoundCloudYTDLP` uses yt-dlp internally and
    does NOT honour an injected session.
    """

    def __init__(self, session=None, timeout: float | None = None):
        """*timeout* is the limit in seconds of each request of every backend."""
        self.session = session if session is not None else default_session()
        limit = {} if timeout is None else {"timeout": timeout}
        self._chain: list[SoundCloudBase] = [
            SoundCloudAPI(session=self.session, **limit),
            SoundCloudYTDLP(**limit),
            SoundCloudHTML(session=self.session, **limit),
        ]

    def _try_each(self, method: str, *args, **kwargs) -> Iterator[dict]:
        """Yield from the first backend that returns results.

        An empty answer stays empty. If a backend failed before any backend
        answered, and none has results, its error is raised.
        """
        answered = False
        failure = None
        for b in self._chain:
            try:
                results = list(getattr(b, method)(*args, **kwargs))
            except _WrongArgument:
                raise
            except Exception as exc:
                log.debug("%s.%s failed, trying next backend: %s",
                          type(b).__name__, method, exc)
                failure = failure or exc
                continue
            if results:
                yield from results
                return
            answered = answered or failure is None
        if failure and not answered:
            raise failure

    def _try_each_value(self, method: str, *args, **kwargs):
        """The result of the first backend that has one; the first failure is
        raised when none has. :class:`StreamRestricted` is an answer."""
        failure = None
        for b in self._chain:
            try:
                return getattr(b, method)(*args, **kwargs)
            except StreamRestricted:
                raise
            except Exception as exc:
                log.debug("%s.%s failed, trying next backend: %s",
                          type(b).__name__, method, exc)
                failure = failure or exc
        raise failure

    def search_tracks(self, query: str, limit: int = 10) -> Iterator[Release]:
        yield from self._try_each("search_tracks", query, limit=limit)

    def search_people(self, query: str, limit: int = 10) -> Iterator[Entity]:
        yield from self._try_each("search_people", query, limit=limit)

    def search_sets(self, query: str, limit: int = 10) -> Iterator[Release]:
        yield from self._try_each("search_sets", query, limit=limit)

    def get_tracks(self, url: str, limit: int = 200) -> Iterator[Release]:
        yield from self._try_each("get_tracks", url, limit=limit)

    def resolve_stream(self, track_url: str, prefer: str = "progressive",
                       allow_restricted: bool = True) -> str:
        if prefer not in _PREFER_VALUES:
            raise ValueError(f"prefer must be 'progressive' or 'hls'; got {prefer!r}")
        return self._try_each_value("resolve_stream", track_url, prefer=prefer,
                                    allow_restricted=allow_restricted)

    def resolve_user(self, profile_url: str) -> Entity:
        return self._try_each_value("resolve_user", profile_url)

    def resolve_track(self, track_url: str) -> Release:
        return self._try_each_value("resolve_track", track_url)

    # -- downloads (API first, yt-dlp fallback) ------------------------------

    @property
    def _api(self) -> SoundCloudAPI:
        for b in self._chain:
            if isinstance(b, SoundCloudAPI):
                return b
        raise RuntimeError("SoundCloudAPI backend not found in chain")

    @property
    def _ytdlp(self) -> SoundCloudYTDLP:
        for b in self._chain:
            if isinstance(b, SoundCloudYTDLP):
                return b
        raise RuntimeError("SoundCloudYTDLP backend not found in chain")

    def download_track(self, track_url: str, output_dir: str = ".",
                       verbose: bool = False,
                       allow_restricted: bool = True) -> Path | None:
        """Download a single track.

        Tries the API backend first (pure requests, no extra deps).  Falls back
        to ``SoundCloudYTDLP`` if the API stream fails — yt-dlp must be
        installed for the fallback (``pip install nuvem_de_som[yt-dlp]``).
        """
        try:
            return self._api.download_track(track_url, output_dir=output_dir,
                                            verbose=verbose,
                                            allow_restricted=allow_restricted)
        except StreamRestricted:
            raise
        except Exception as exc:
            log.debug("API download failed for %s (%s), trying yt-dlp", _clean(track_url), exc)
        return self._ytdlp.download_track(track_url, output_dir=output_dir,
                                          verbose=verbose,
                                          allow_restricted=allow_restricted)

    def download_tracks(self, track_urls, output_dir: str = ".",
                        verbose: bool = False,
                        allow_restricted: bool = True) -> list[Path]:
        """Download multiple tracks (API first, yt-dlp fallback per track)."""
        results = []
        for url in track_urls:
            path = self.download_track(url, output_dir=output_dir, verbose=verbose,
                                       allow_restricted=allow_restricted)
            if path is not None:
                results.append(path)
        return results

    def download_playlist(self, playlist_url: str, output_dir: str = ".",
                          verbose: bool = False,
                          allow_restricted: bool = True) -> list[Path]:
        """Download every track in an artist page or set URL.

        Tries the API backend first (no yt-dlp required).  Falls back to
        yt-dlp if the API stream fails.
        """
        try:
            return self._api.download_playlist(playlist_url, output_dir=output_dir,
                                               verbose=verbose,
                                               allow_restricted=allow_restricted)
        except StreamRestricted:
            raise
        except Exception as exc:
            log.debug("API download_playlist failed (%s), trying yt-dlp", exc)
        return self._ytdlp.download_playlist(playlist_url, output_dir=output_dir,
                                             verbose=verbose,
                                             allow_restricted=allow_restricted)
