# nuvem_de_som

A SoundCloud client for search, stream addresses and downloads, in Python. The results are [`mediavocab`](https://github.com/OpenVoiceOS/mediavocab) `Release` and `Entity` objects. It has a terminal application, `nds`, and plugins for [arrkit](https://github.com/LeMetadatarr/arrkit) apps.

## Install

Python 3.11 or later:

```bash
uv venv
source .venv/bin/activate
uv pip install --prerelease=allow "nuvem_de_som[cli,yt-dlp]"
```

## Use

This example sends requests to SoundCloud.

```py
from nuvem_de_som import SoundCloud

sc = SoundCloud()
for release in sc.search_tracks("nuclear chill", limit=5):
    print(release.work.title, release.uri)
```

With the `stealth` extra, a failed request can go to the Wayback Machine with its full address. By default, the address of a private link does not go there. Read [Transport](docs/transport.md).

You are responsible for the terms of SoundCloud.

## Documentation

See [docs/index.md](docs/index.md). Scripts are in [examples/](examples/).

[soundcloud-ma-provider](https://github.com/TigreGotico/soundcloud-ma-provider) is a Music Assistant provider that uses this library.

## License

Apache-2.0
