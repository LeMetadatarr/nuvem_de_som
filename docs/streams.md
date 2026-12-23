# Streams and downloads
<!-- agent-hint
covers: stream addresses, restricted tracks, saved files
source: nuvem_de_som/__init__.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md
-->

These calls send requests to SoundCloud. An offline example is in the [quickstart](getting-started.md#without-requests).

## Stream address

```py
url = sc.resolve_stream(track_url)                    # progressive: one audio file
url = sc.resolve_stream(track_url, prefer="hls")      # an m3u8 playlist
```

`resolve_stream(track_url, prefer="progressive", allow_restricted=True)` returns a string. Another value of `prefer` raises `ValueError`. A track that does not exist or has no stream raises `NotFound`. See [Errors](errors.md).

`SoundCloudAPI` takes the streams of the track in this order: not encrypted first, then the preferred protocol, then `hq` before `sq`. It asks for the address of each until one gives it. So `prefer="hls"` can give a progressive address.

`SoundCloudYTDLP` reads the formats of yt-dlp. `"progressive"` is the protocol `https` and `"hls"` is `m3u8_native`. With no format of that protocol, it takes the last format.

`SoundCloudHTML.resolve_stream` raises `NotImplementedError`.

## Restricted streams

Some tracks have no full, plain stream. `resolve_stream` returns the stream that SoundCloud gives, logs a warning, and names the cause in the `restriction` attribute of the string:

| `restriction` | Cause |
| :--- | :--- |
| `""` | a full, plain stream |
| `"preview"` | SoundCloud serves only a part of the track (Go+) |
| `"blocked"` | SoundCloud does not serve the track to this caller |
| `"encrypted"` | the stream needs a decryption key |

With `allow_restricted=False`, the call raises `StreamRestricted`, with the cause in `exc.reason`. `download_track`, `download_tracks` and `download_playlist` take the same argument.

`SoundCloudYTDLP.download_playlist(allow_restricted=False)` raises `Unavailable` for a track that has only a preview. With `SoundCloudYTDLP`, `restriction` is `""` or `"preview"`.

A `Release` from `SoundCloudAPI` has the cause in `work.extra["restriction"]`. A full track has no such key.

## Downloads

```py
path = sc.download_track(track_url, output_dir="music")
paths = sc.download_playlist(artist_or_set_url, output_dir="music")
```

`download_track` returns the path, with the `restriction` of its stream.

`SoundCloudAPI.download_track` saves the progressive stream. It writes a `.part` file, checks the length and renames it. The name is `Artist - Title.mp3`, or `Title.mp3` when the title starts with the artist. The name ends in `.mp3` also when the stream is not MP3. An HLS stream raises `UnreadableReply`; `SoundCloud` then tries yt-dlp.

`SoundCloudAPI.download_playlist` saves all tracks into a folder with the name of the artist of the first track. `SoundCloudAPI.download_tracks` logs each failure, and raises the last one when all tracks failed.

`SoundCloudYTDLP` keeps the format of the stream. The name is `Uploader - Title`, or `Uploader/Title` for a list. `download_track` returns `None` when yt-dlp saves no file. Give it a full path: it does not expand `~` in `output_dir`.

---
[← Prev](backends.md) · [Home](index.md) · [Next →](converters.md)
