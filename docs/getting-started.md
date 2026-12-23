# Quickstart
<!-- agent-hint
covers: install, first calls, example without requests
source: nuvem_de_som/__init__.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md
-->

## Install

The package needs Python 3.11 or later. Give `--prerelease=allow`: without it you get 0.0.2, which is older than these pages.

```bash
uv venv
source .venv/bin/activate
uv pip install --prerelease=allow nuvem_de_som
```

| Extra | Adds |
| :--- | :--- |
| `yt-dlp` | the `SoundCloudYTDLP` backend and the fallback for streams and downloads |
| `cli` | `click`, which the `nds` command needs |
| `stealth` | `curl_cffi` and `unblock_requests`. It changes how requests go out: read [Transport](transport.md) first |

You are responsible for the terms of SoundCloud.

## First calls

This example sends requests to soundcloud.com and to api-v2.soundcloud.com.

```py
from nuvem_de_som import SoundCloud

sc = SoundCloud()
for release in sc.search_tracks("nuclear chill", limit=5):
    print(release.work.title, release.uri)
```

`SoundCloud` asks the API first, then yt-dlp, then the HTML pages. See [Backends](backends.md).

## Without requests

A session is any object with a `get` method. This one answers from made-up replies, so the example runs offline.

```python
import json

import requests

from nuvem_de_som import SoundCloudAPI

TRACK = {"kind": "track", "id": 1, "title": "Example Song", "duration": 189000,
         "permalink_url": "https://soundcloud.com/example-artist/example-song",
         "genre": "Ambient", "tag_list": '"drum and bass" chill', "license": "cc-by",
         "display_date": "2020-01-31T12:00:00Z",
         "user": {"id": 2, "username": "Example Artist",
                  "permalink_url": "https://soundcloud.com/example-artist"},
         "media": {"transcodings": [{"url": "https://api-v2.soundcloud.com/media/1", "quality": "sq",
                                     "format": {"protocol": "progressive", "mime_type": "audio/mpeg"}}]}}


class MadeUpReplies:
    """A session that answers from memory, so no request leaves the computer."""

    replies = {
        "https://soundcloud.com/": '<script src="https://cdn.example/app.js"></script>',
        "https://cdn.example/app.js": 'client_id:"' + "0" * 32 + '"',
        "https://api-v2.soundcloud.com/search/tracks": json.dumps({"collection": [TRACK]}),
        "https://api-v2.soundcloud.com/resolve": json.dumps(TRACK),
        "https://api-v2.soundcloud.com/media/1": json.dumps({"url": "https://cdn.example/song.mp3"}),
    }

    def get(self, url, **kwargs):
        reply = requests.Response()
        reply.status_code, reply.url = 200, url
        reply._content = self.replies[url].encode()
        return reply


sc = SoundCloudAPI(session=MadeUpReplies())
for release in sc.search_tracks("example", limit=1):
    print(release.work.title, "|", release.work.credits[0].entity.name, "|", release.work.runtime)
    print(release.uri)

url = sc.resolve_stream("https://soundcloud.com/example-artist/example-song")
print(url, repr(url.restriction))
release = sc.resolve_track("https://soundcloud.com/example-artist/example-song")
print(release.codec, release.bitrate, release.license, release.release_date)
print(release.work.content_genres)
```

```text
Example Song | Example Artist | 189.0
https://soundcloud.com/example-artist/example-song
https://cdn.example/song.mp3 ''
audio/mpeg 128 CC-BY-4.0 2020-01-31
['ambient', 'drum_and_bass', 'chill']
```

The first API call reads a `client_id` from the scripts of soundcloud.com. The process keeps it and reads it again when the API refuses it.

## Log messages

```python
import logging

logging.getLogger("nuvem_de_som").setLevel(logging.DEBUG)
```

The numbered scripts in [`examples/`](../examples/) send requests to SoundCloud.

---
[← Prev](index.md) · [Home](index.md) · [Next →](backends.md)
