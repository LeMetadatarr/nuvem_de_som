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
        public, base = getattr(type(self), "_joins", (type(self), None))
        state = {k: v for k, v in self.__dict__.items() if k != "exc_info"}
        return _copy, (public, base, self.args, state)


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
def _joined(error: type, base: type) -> type:
    """The class that is both *error* and *base*, with the name of *error*."""
    if issubclass(error, base):
        return error
    try:
        return type(error.__name__, (error, base),
                    {"__module__": __name__, "_joins": (error, base)})
    except TypeError:  # two C layouts cannot be one class
        return error


def _copy(error: type, base: type | None, args: tuple, state: dict) -> SoundCloudError:
    kind = error if base is None else _joined(error, base)
    out = OSError.__new__(kind, *args)
    out.args = args
    out.__dict__.update(state)
    return out


def _with_base(error: SoundCloudError, base: type) -> SoundCloudError:
    """*error* that is also a *base*."""
    public, own = getattr(type(error), "_joins", (type(error), None))
    return _copy(_joined(public, own) if own else public, base, error.args, error.__dict__)
