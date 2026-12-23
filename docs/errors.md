# Errors
<!-- agent-hint
covers: error classes, limits, changes for a caller
source: nuvem_de_som/errors.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md
-->

A failed call raises one of these classes. All of them are subclasses of
`SoundCloudError`. You can import them from `nuvem_de_som` or from
`nuvem_de_som.errors`.

| Class | When | Attributes |
|---|---|---|
| `NotFound` | SoundCloud answers that the item does not exist (404 or 410), `resolve_track` or `resolve_user` gets a URL of a different kind, or a track has no stream | |
| `Unavailable` | No usable answer: time limit, connection, 429, 5xx, a block page, or a cut download | `status` (HTTP status or `None`), `retry_after` (seconds or `None`) |
| `AccessDenied` | 401 or 403 that is not a block page | |
| `StreamRestricted` | A subclass of `AccessDenied`: the caller set `allow_restricted=False`, and the track has no full, plain stream | `reason`: `"preview"`, `"blocked"` or `"encrypted"` |
| `UnreadableReply` | The reply has a layout or a value that the library cannot read | |

```py
from nuvem_de_som import NotFound, SoundCloud, SoundCloudError, StreamRestricted

try:
    url = SoundCloud().resolve_stream(track_url)
except NotFound:
    print("no such track")
except StreamRestricted as exc:
    print("no full stream:", exc.reason)
except SoundCloudError as exc:
    print("failed:", exc)
```

The message names the operation and the item. The message and the cause hold no
`client_id` and no URL query.

A wrong argument raises `ValueError` before any request. A missing optional
package raises `ImportError`. `SoundCloudHTML.resolve_stream` raises
`NotImplementedError`.

## Single items and lists

`resolve_track`, `resolve_user` and `resolve_stream` return one item or raise.
A search returns an empty list when nothing matches. `get_tracks`,
`get_followers`, `get_following` and `get_reposts` raise `NotFound` when the
URL does not exist.

A search or a list leaves out the items that it cannot read, with a warning for
each page that gives their count and names, and gives the other items. It raises
`UnreadableReply`, after the last item, when it could read none of the items.
`get_tracks` of a user, followers, following and reposts stop after two pages in
a row with nothing readable: with a warning when items were read, and with
`UnreadableReply` when none were. They also raise it when the address of the
next page is not an address. When that address repeats, the list ends with a
warning if items were read, and raises `UnreadableReply` if none were.

`limit=None` and `float("inf")` are no limit. `SoundCloudAPI` still asks for one
page of the size that SoundCloud gives, `SoundCloudHTML` gives each result of its
one page, and `SoundCloudYTDLP` asks yt-dlp for all results. A text
that is a number is read as that number. Another number (a fraction, a negative
number, `nan`) does what it did before in each backend. A value that is no
number raises `TypeError`, and no other backend is tried. A call for one item raises
`UnreadableReply`. An unknown date or duration does not make an item
unreadable: `release_date` or `work.runtime` is `None`. A set without a list of
tracks and a reply without `kind` raise `UnreadableReply`. A set with an empty
list of tracks is empty.

No call raises another class for a bad reply. The `__cause__` keeps the type of
the first error. The arr indexer follows the same rule for its search and for
RSS.

`crawl` leaves out a profile that does not exist. `SoundCloudAPI.crawl` raises
`Unavailable` after the last profile when a seed, a profile or its followers
cannot be read. The `crawl` of the other classes raises it for a reply that it
cannot read, and stops at once for a request that fails.

## Change the code of a caller

A "request error" is `requests.HTTPError`, `ConnectionError`, `Timeout`, a
`RuntimeError` from a challenge, or a JSON decode error.

A new class also inherits the error that 0.8.3a1 raised for the same failure, so
that the `except` of an older program still catches it:

- Every class is a `requests.RequestException`.
- `NotFound`, `AccessDenied` and an error for an HTTP status are a
  `requests.HTTPError` with its `response` (status and headers, no body, and an
  address without the query).
- A request without a reply is also the class that the session raised, for
  example `SSLError`, `ReadTimeout` or `ChunkedEncodingError`.
- A challenge, the `client_id` search, a failed download and an unread `crawl`
  are a `RuntimeError`.
- `UnreadableReply` is a `ValueError`; for a body that is not JSON it is a
  `requests.exceptions.JSONDecodeError`.
- A yt-dlp failure is also the error class of yt-dlp.

A reply that the parser cannot read raises `UnreadableReply`, which is also the
`TypeError`, `KeyError` or `RecursionError` that the parser met. It cannot also
be an `AttributeError`.

A malformed URL or header of the caller raises the error of `requests`, or of
`curl_cffi` with that transport, because the argument is wrong. A malformed
address that a reply gave (the next page, a transcoding, a download) is
`Unavailable`, which is also that error. A next page or a transcoding address
that cannot be split into its parts, such as `https://[x/`, is
`UnreadableReply`.

An error of the session that carries a reply with a status of 400 or more, for
example from a `raise_for_status` hook, gives the class of that status, which is
also the class that the session raised. Below 400 it is `Unavailable` with no
`status`. A 404 with an HTML page from the API is `Unavailable`, not `NotFound`.

Every class has `status`, the HTTP status or `None`. HTTP 408 is `Unavailable`.
`retry_after` reads the number and the date form of `Retry-After`.

## Time limit

Each request has a limit of 10 seconds, and a download has 60. `timeout=` on
`SoundCloud`, `SoundCloudAPI` and `SoundCloudHTML` replaces both. On
`SoundCloudYTDLP` it is the socket limit of yt-dlp.
A request through a FlareSolverr server does not take this value: it has the
time for one solve and 30 seconds more, 90 seconds at the start. See
[Transport](transport.md).

| Reply | Class |
|---|---|
| 404, 410 | `NotFound` |
| 401, 403 | `AccessDenied` |
| 401 or 403 with an HTML body | `Unavailable` with `status` |
| 429, 5xx | `Unavailable` with `status` and `retry_after` |
| no answer | `Unavailable`, `status` is `None` |
| another 4xx, or a body that is not JSON | `UnreadableReply` |

In 0.8.0a1 to 0.8.2a1, `resolve_*` returned `None` on every failure, and
followers, following and reposts ended early or empty.

| Function | 0.8.3a1 | This version |
|---|---|---|
| API or HTML call, request fails | request error | a class from the table above |
| API or HTML call, missing URL, not named below | `HTTPError` 404 | `NotFound` |
| yt-dlp call fails | yt-dlp error | by the "HTTP Error NNN" in its text (403 is `AccessDenied`), else `Unavailable` |
| `client_id` page fails | request error or `RuntimeError` | from the table above; 404 is `Unavailable` |
| `client_id` not in the scripts | `RuntimeError` | `UnreadableReply`, or `Unavailable` if a script did not load |
| `client_id` script meets a challenge | stops | tries the other scripts |
| `resolve_track`, `resolve_user` (API): missing, or other kind | `None` | `NotFound` |
| `resolve_track`, `resolve_user` (API): reply without `kind` | `None` | `UnreadableReply` |
| `resolve_track`, `resolve_user` (HTML, yt-dlp): 404 | `None` | `NotFound` |
| `resolve_user` (HTML, yt-dlp), `resolve_track` (HTML): nothing to read | `None` | `UnreadableReply` |
| `resolve_stream` (API): missing, other kind, or no stream | `None` | `NotFound` |
| `resolve_stream` (API): reply without `kind` | the stream, or `None` | `UnreadableReply` |
| `resolve_stream` (API): no transcoding reply has an address | `None` | `UnreadableReply` |
| `resolve_stream` (API): each transcoding address is 404 | `HTTPError` | `NotFound` |
| `resolve_stream` (yt-dlp): 404, or no stream | `None` | `NotFound` |
| `resolve_*` (`SoundCloud`): no backend has it | `None`, or the first error | the first error |
| `resolve_stream`: preview or encrypted | `str` | `StreamURL` with `restriction`, and a warning; `StreamRestricted` only with `allow_restricted=False` |
| `resolve_stream`: blocked, no transcodings | `None` | `NotFound`; with `allow_restricted=False`, `StreamRestricted` |
| `get_tracks`: missing URL | `HTTPError` 404 | `NotFound` |
| `get_tracks`: URL of a track or an unknown kind | empty | empty |
| `get_followers`, `get_following`, `get_reposts`: missing URL | empty | `NotFound` |
| the same three: URL of a track or a set | used the wrong id | `NotFound` |
| the same three: reply without `kind` | used the id, or empty | `UnreadableReply` |
| API call: the reply is `null` or a list | `AttributeError`, or empty | `UnreadableReply` |
| `search_*`: nothing found | empty | empty |
| search or list: one item that cannot be read | `TypeError`, `AttributeError` or `ValidationError`, and no items after it | the other items, with a warning |
| search or list: no item can be read | the same errors | `UnreadableReply` after the last item, or after two such pages |
| a list whose next page repeats, after items | no end | the items, with a warning |
| a list whose next page repeats with no item, or is not an address | no end, or a request error | `UnreadableReply` |
| single item that cannot be read | the same errors, or `KeyError` | `UnreadableReply` |
| track with an unknown duration or date | `TypeError` or `ValidationError` | the track, with `None` |
| `get_tracks` of a set without a list of tracks | empty | `UnreadableReply` |
| `get_tracks`: reply without `kind` | empty | `UnreadableReply` |
| API search, `get_tracks` of a user, followers, following: reply without a `collection` list | empty, or ended early | `UnreadableReply`, after the items of the earlier pages |
| `get_reposts`, first page: `collection` is missing or `null` | empty | empty, with a warning |
| `get_reposts`, later page: `collection` is missing or `null` | ended early | `UnreadableReply`, after the items of the earlier pages |
| `get_reposts`: `collection` is not a list | error, or empty | `UnreadableReply` |
| `download_track` (API): no stream | `RuntimeError` | `NotFound` |
| `download_track` (API): HLS | `RuntimeError` | `UnreadableReply` |
| `download_track` (API): short file or stopped stream | `RuntimeError` or request error | `Unavailable` |
| `download_track` (API, `SoundCloud`): success | `Path` | `DownloadedTrack` with `restriction` |
| `download_track` (`SoundCloud`): API fails and no yt-dlp | `ImportError` | `ImportError` |
| `download_tracks`, `download_playlist` (API): each track fails | the last error | the last error, with these classes |
| `SoundCloudAPI.crawl`, `export_jsonl`: unreadable profile | `RuntimeError` at the end | `Unavailable` at the end |
| `crawl` of the other classes: missing seed | left out | left out |
| `crawl` of the other classes: page with no name | left out | left out, `Unavailable` at the end |
| `work.extra["artist_url"]` of a track in a set | the owner of the set | the uploader; `""` if the user data has no `permalink_url` |
| subclass of `SoundCloudBase` | `resolve_stream(url, prefer)` | must also accept `allow_restricted` |

---
[← Prev](api.md) · [Home](index.md) · [Next →](transport.md)
