"""The errors of nuvem_de_som. A message names the operation and the item, and
holds no key and no URL query."""
from __future__ import annotations


class SoundCloudError(Exception):
    """Base class of every error that this package raises."""


class NotFound(SoundCloudError):
    """SoundCloud answered that the item does not exist."""


class Unavailable(SoundCloudError):
    """No usable answer: time limit, connection, 429, 5xx or a block page."""

    def __init__(self, message: str, status: int | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class AccessDenied(SoundCloudError):
    """The key or login is missing or refused."""


class StreamRestricted(AccessDenied):
    """SoundCloud has no full, plain stream of the track for this caller.

    ``reason`` is ``"preview"`` (only a part of the track), ``"blocked"`` (not
    served) or ``"encrypted"`` (streams that need a decryption key).
    """

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


class UnreadableReply(SoundCloudError):
    """The parser does not know the reply, or cannot tell a miss from a failure."""
