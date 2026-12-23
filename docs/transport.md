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
| 2 | `unblock_requests` is installed, as with the `stealth` extra | `CloudflareSession(env_prefix="NUVEM", wayback_fallback=True)` |
| 3 | else | `requests.Session` |

## Caution: the Wayback Machine

The session of row 2 asks the [Wayback Machine](https://web.archive.org) when a `GET` gets no answer or a block page. The variable `NUVEM_WAYBACK_FALLBACK` does not turn this off.

- The address goes to web.archive.org. For an API call it holds the `client_id` and the address of the track or profile, with the token of a private link.
- A warning in the log shows that address. It masks values that look like a token, but the token of a private link stays visible.
- The reply can be an old copy.

To send requests to SoundCloud only, set `NUVEM_TRANSPORT=curl_cffi` or give a session:

```py
import requests
from nuvem_de_som import SoundCloudAPI

sc = SoundCloudAPI(session=requests.Session())
```

## Variables of the session of row 2

`unblock_requests` reads `NUVEM_TRANSPORT` (`requests`, `wayback`, `flaresolverr`, `browserless`), `NUVEM_FLARESOLVERR_URL` and `NUVEM_BROWSERLESS_URL`. See [its documentation](https://github.com/LeMetadatarr/unblock_requests). The mode `wayback` reads copies only.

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
