# Errors

A failed call raises one of these classes. All of them are subclasses of
`SoundCloudError`. You can import them from `nuvem_de_som` or from
`nuvem_de_som.errors`.

| Class | When | Attributes |
|---|---|---|
| `NotFound` | SoundCloud answers that the item does not exist (404 or 410), `resolve_track` or `resolve_user` gets a URL of a different kind, or a track has no stream | |
| `Unavailable` | No usable answer: time limit, connection, 429, 5xx, a block page, or a cut download | `status` (HTTP status or `None`), `retry_after` (seconds or `None`) |
| `AccessDenied` | 401 or 403 that is not a block page | |
| `StreamRestricted` | A subclass of `AccessDenied`: the caller set `allow_restricted=False`, and the track has no full, plain stream | `reason`: `"preview"`, `"blocked"` or `"encrypted"` |
| `UnreadableReply` | The reply has a layout that the library does not know | |

```python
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

`crawl` leaves out a profile that does not exist. When a seed or a profile
cannot be read, it raises `Unavailable` after the last profile.

---
[API index](api.md) · [Home](../README.md)
