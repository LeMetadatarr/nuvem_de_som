# Transport
<!-- agent-hint
covers: sessions, proxies of blocked requests, environment variables
source: nuvem_de_som/transport.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md
-->

Give any object with a `get` method as `session=` to `SoundCloudAPI`, `SoundCloudHTML` or `SoundCloud`. With no `session=`, `default_session()` makes one:

| Order | Condition | Session |
| :--- | :--- | :--- |
| 1 | `NUVEM_TRANSPORT=curl_cffi` | `curl_cffi` as Chrome. Without the package: a warning and `requests.Session` |
| 2 | `unblock_requests` is installed, as with the `stealth` extra | `CloudflareSession(env_prefix="NUVEM")`, with the Wayback Machine on |
| 3 | else | `requests.Session` |

## Caution: the Wayback Machine

The session of row 2 asks the [Wayback Machine](https://web.archive.org) when a `GET` gets no answer or a block page. `NUVEM_WAYBACK_FALLBACK=0` turns this off.

- The address goes to web.archive.org. For an API call it holds the `client_id`, which is the public id of the web player, and the address of the track or profile.
- A warning of `unblock_requests` in the log shows the address. It hides the `url` of an API call, and each part of a path that starts with `s-`. The debug lines of `urllib3` show addresses when a program turns them on.
- The reply can be an old copy.

In the default mode, the address of a private link gets no archive copy, and the log and the error texts do not show its token. Such an address holds `secret_token=`, or a part `s-...` after the track or the set, also inside its query. When the live request fails, the call raises `Unavailable`. This applies to the session of row 2 and to a `CloudflareSession` that you give. A release of `unblock_requests` before 0.4.4a1 cannot mark a link as private: the client then turns the archive off for that link, and one warning names the release to install.

When `unblock_requests` is installed and its session cannot start, a warning says why, and a plain `requests` session is used.

A release of `unblock_requests` before 1.3.0a1 does not have the two masks. The session then starts without them, its own log lines can show the `url` of an API call or an `s-` part, and one warning names the release to install.

A short link, `on.soundcloud.com/...`, does not show where it leads. The client cannot tell whether it is private, so it can go to the Wayback Machine.

Two settings send the address of a private link to the Wayback Machine, with a warning in the log:

- `NUVEM_WAYBACK_FALLBACK=private`: after a failed live request, as for each other address. When the archive answers, the warning of `unblock_requests` hides the token, in the `url` of an API call and in a track or set address.
- `NUVEM_TRANSPORT=wayback`: the mode reads copies only.

`unblock_requests` itself refuses an address whose own query has `secret_token`, with each of the two settings.

To send requests to SoundCloud only, set `NUVEM_TRANSPORT=curl_cffi` or give a session:

```py
import requests
from nuvem_de_som import SoundCloudAPI

sc = SoundCloudAPI(session=requests.Session())
```

## Variables of the session of row 2

`unblock_requests` reads `NUVEM_TRANSPORT` (`requests`, `wayback`, `flaresolverr`, `browserless`), `NUVEM_WAYBACK_FALLBACK` (`1`, `0` or `private`), `NUVEM_FLARESOLVERR_URL` and `NUVEM_BROWSERLESS_URL`. See [its documentation](https://github.com/LeMetadatarr/unblock_requests). The mode `wayback` reads copies only.

## Requests that do not use the session

- `SoundCloudYTDLP`: yt-dlp sends its own requests.
- `SoundCloudAPI.download_track` gets the audio file with plain `requests`.

## Time limit

A request has a limit of 10 seconds and a download has 60. `timeout=` replaces both. A request through a FlareSolverr server does not take this value: it has the time for one solve and 30 seconds more, 90 seconds at the start. See [Errors](errors.md#time-limit).

## Fingerprint of a browser

SoundCloud can block a client by its TLS fingerprint. `curl_cffi` uses the fingerprint of a browser.

```bash
uv pip install --prerelease=allow "nuvem_de_som[stealth]"
NUVEM_TRANSPORT=curl_cffi python myscript.py
```

---
[← Prev](errors.md) · [Home](index.md) · [Next →](cli.md)
