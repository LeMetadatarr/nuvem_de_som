"""Pluggable HTTP transport for nuvem_de_som.

SoundCloud increasingly fingerprints HTTP clients (TLS/JA3, HTTP/2 frames,
header order) to gate API and HTML responses.  This module returns a session
object compatible with ``requests.Session`` — one of three implementations,
selected in this order:

Selection
---------
1. ``NUVEM_TRANSPORT=curl_cffi`` set AND ``curl_cffi`` importable →
   ``curl_cffi.requests.Session(impersonate="chrome")``.
2. Otherwise, if ``unblock_requests`` is importable → its
   ``CloudflareSession`` (a drop-in ``requests.Session`` with anti-bot
   handling, an escalation ladder, and Wayback fallback). This is the
   default when the ``stealth`` extra is installed and no transport is
   forced via the environment. ``NUVEM_WAYBACK_FALLBACK=0`` turns the
   fallback off. By default the address of a private link gets no archive
   copy; ``NUVEM_WAYBACK_FALLBACK=private`` or ``NUVEM_TRANSPORT=wayback``
   sends it there.
3. Otherwise → plain ``requests.Session()``.

Users can also pass any compatible session directly via the ``session=`` kwarg
on :class:`nuvem_de_som.SoundCloudAPI`, :class:`nuvem_de_som.SoundCloudHTML`,
and the :class:`nuvem_de_som.SoundCloud` orchestrator.

Note: :class:`nuvem_de_som.SoundCloudYTDLP` uses yt-dlp internally for its
HTTP traffic and does NOT honour an injected session.
"""
from __future__ import annotations

import functools
import inspect
import logging
import os
from importlib import metadata

import requests

log = logging.getLogger(__name__)

ENV_VAR = "NUVEM_TRANSPORT"
CURL_CFFI = "curl_cffi"

#: The release to install when the one here lacks an argument.
UNBLOCK = "unblock_requests>=1.3.0a1"

#: A part of a path that can be the token of a private link. It only masks logs
#: and errors, so a track that is really called "s-something" loses nothing else.
_PATH_TOKEN = r"(?i)/s-[\w-]+"


def _unblock_version() -> str:
    try:
        return metadata.version("unblock_requests")
    except metadata.PackageNotFoundError:
        return "(unknown version)"


@functools.lru_cache(maxsize=None)
def warn_no_private():
    """Say once that a private link goes out without the help of the archive."""
    log.warning("the session of unblock_requests %s does not take the argument private; private links "
                "get no archive copy. Install '%s'; a subclass must pass the argument on",
                _unblock_version(), UNBLOCK)


def _takes(function, name: str) -> bool:
    """Whether *function* takes the argument *name*, by name or with ``**kwargs``."""
    parameters = inspect.signature(function).parameters
    return name in parameters or any(p.kind is p.VAR_KEYWORD for p in parameters.values())


def takes_private(session) -> bool:
    """Whether ``session.get(url, private=True)`` reaches unblock_requests.

    The signature decides, not the version: a subclass can drop the argument.
    """
    from unblock_requests import CloudflareSession  # noqa: PLC0415
    if "private" not in inspect.signature(CloudflareSession.request).parameters:
        return False
    for kind in type(session).__mro__:
        if kind is CloudflareSession:
            return True
        if not all(_takes(vars(kind)[name], "private") for name in ("get", "request") if name in vars(kind)):
            return False
    return False


def without_archive(session):
    """*session* with the archive off: a second object with the same cookies,
    headers and proxies, so that other threads keep the archive."""
    quiet = object.__new__(type(session))
    quiet.__dict__.update(session.__dict__, wayback_fallback=False, private=True)
    return quiet


def _unblock_session():
    """A ``CloudflareSession``, or ``None`` with the reason in the log."""
    # NUVEM_WAYBACK_FALLBACK decides when it is set
    chosen = os.environ.get("NUVEM_WAYBACK_FALLBACK", "").strip().lower()
    options = {
        "env_prefix": "NUVEM",
        # "url" is the address of a resolve call: masked in logs, also a private one
        "masked_names": ("url",),
        "masked_patterns": (_PATH_TOKEN,),
        "wayback_fallback": True if chosen in ("", "private") else None,
    }
    try:
        from unblock_requests import CloudflareSession  # noqa: PLC0415
        missing = [name for name in options if not _takes(CloudflareSession, name)]
        if missing:
            log.warning("unblock_requests %s has no option %s; the session starts without it. "
                        "Install '%s'", _unblock_version(), ", ".join(missing), UNBLOCK)
        return CloudflareSession(**{name: value for name, value in options.items() if name not in missing})
    except ModuleNotFoundError as exc:
        if exc.name == "unblock_requests":
            return None  # the extra is not installed
        reason = exc
    except Exception as exc:  # a broken install must not stop the library
        reason = exc
    log.warning("the session of unblock_requests cannot start (%s: %s); a plain requests session "
                "is used", type(reason).__name__, reason)
    return None


def default_session():
    """Return a session object based on env config.

    Returns ``curl_cffi.requests.Session(impersonate="chrome")`` when
    ``NUVEM_TRANSPORT=curl_cffi`` is set and that package is importable.
    Otherwise prefers ``unblock_requests.CloudflareSession`` (a drop-in
    ``requests.Session`` with anti-bot and Wayback fallback) when the package
    is importable, falling back to a plain ``requests.Session()``. When that
    package is installed but its session cannot start, a warning says why.
    """
    if os.environ.get(ENV_VAR) != CURL_CFFI:
        session = _unblock_session()
        if session is not None:
            return session
    if os.environ.get(ENV_VAR) == CURL_CFFI:
        try:
            from curl_cffi import requests as cffi_requests  # noqa: PLC0415
            return cffi_requests.Session(impersonate="chrome")
        except ImportError:
            log.warning(
                "%s=%s requested but curl_cffi is not installed; "
                "falling back to requests. Install with: "
                "pip install nuvem_de_som[stealth]",
                ENV_VAR, CURL_CFFI,
            )
    return requests.Session()
