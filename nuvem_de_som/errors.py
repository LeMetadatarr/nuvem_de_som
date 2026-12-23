"""The errors of nuvem_de_som. A message names the operation and the item, and
holds no key and no URL query."""
from __future__ import annotations

import functools

import requests


class SoundCloudError(Exception):
    """Base class of every error that this package raises."""


# Each class also inherits what a caller caught for that failure before these
# classes: an error of requests, RuntimeError or ValueError.


class _Reply(SoundCloudError, requests.RequestException):
    """``status`` is the HTTP status of the reply, or ``None``."""

    def __init__(self, message: str, response: requests.Response | None = None):
        requests.RequestException.__init__(self, message, response=response)
        self.status = None if response is None else response.status_code

    def __reduce__(self):
        public, bases = getattr(type(self), "_joins", (type(self), ()))
        return _copy, (public, bases, self.args, _state(self))


class NotFound(_Reply, requests.HTTPError):
    """SoundCloud answered that the item does not exist."""


class Unavailable(_Reply):
    """No usable answer: time limit, connection, 429, 5xx or a block page."""

    def __init__(self, message: str, status: int | None = None,
                 retry_after: float | None = None,
                 response: requests.Response | None = None):
        super().__init__(message, response)
        self.status = status
        self.retry_after = retry_after


class AccessDenied(_Reply, requests.HTTPError):
    """The key or login is missing or refused."""


class StreamRestricted(AccessDenied):
    """SoundCloud has no full, plain stream of the track for this caller.

    ``reason`` is ``"preview"`` (only a part of the track), ``"blocked"`` (not
    served) or ``"encrypted"`` (streams that need a decryption key).
    """

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


class UnreadableReply(_Reply, ValueError):
    """The parser does not know the reply, or cannot tell a miss from a failure."""


class _HTTPUnavailable(Unavailable, requests.HTTPError):
    pass


class _RuntimeUnavailable(Unavailable, RuntimeError):
    pass


class _CutDownload(Unavailable, requests.ConnectionError, RuntimeError):
    pass


class _HTTPUnreadable(UnreadableReply, requests.HTTPError):
    pass


class _RuntimeUnreadable(UnreadableReply, RuntimeError):
    pass


class _NotJSON(UnreadableReply, requests.exceptions.JSONDecodeError):
    msg, doc, pos = "the reply is not JSON", "", 0


class _NoStream(NotFound, RuntimeError):
    pass


# the private classes show the name of the public one
for _private in (_HTTPUnavailable, _RuntimeUnavailable, _CutDownload, _HTTPUnreadable,
                 _RuntimeUnreadable, _NotJSON, _NoStream):
    _private.__name__ = next(c.__name__ for c in _private.__mro__[1:]
                             if not c.__name__.startswith("_"))


@functools.lru_cache(maxsize=None)
def _joined(error: type, *bases: type) -> type:
    """The class that is *error* and each of *bases*, with the name of *error*.

    A base that two C layouts forbid, and each one after it, is left out.
    """
    extra = tuple(b for b in bases if not issubclass(error, b))
    while extra:
        try:
            return type(error.__name__, (error, *extra),
                        {"__module__": __name__, "_joins": (error, extra)})
        except TypeError:
            extra = extra[:-1]
    return error


def _state(error: BaseException) -> dict:
    state = {k: v for k, v in error.__dict__.items() if k != "exc_info"}
    if getattr(error, "errno", None) is not None:
        state["errno"] = error.errno
    return state


def _copy(error: type, bases: tuple, args: tuple, state: dict) -> SoundCloudError:
    out = OSError.__new__(_joined(error, *bases), *args)
    out.args = args
    for name, value in state.items():
        setattr(out, name, value)  # errno is not kept in __dict__
    return out


def _with_base(error: SoundCloudError, base: type) -> SoundCloudError:
    """*error* that is also a *base*."""
    public, bases = getattr(type(error), "_joins", (type(error), ()))
    return _copy(public, (*bases, base), error.args, _state(error))
