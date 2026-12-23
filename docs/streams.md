# Streams and transcodings

## resolve_stream

```python
url = sc.resolve_stream(track_url, prefer="progressive")
url = sc.resolve_stream(track_url, prefer="hls")
```

`prefer` accepts only `"progressive"` or `"hls"`. Any other value raises a
`ValueError`.

`resolve_stream` returns the direct audio URL as a string. It raises `NotFound`
when the track does not exist or has no stream. See [Errors](errors.md).

`SoundCloudAPI.download_track` writes a temporary file, checks its length and
renames it. It raises `UnreadableReply` for an HLS stream; `SoundCloud` then
tries yt-dlp, which can download HLS.

## Restricted streams

Some tracks have no full, plain stream. `resolve_stream` returns the stream
that SoundCloud gives, logs a warning, and names the cause in the
`restriction` attribute of the returned string:

| `restriction` | Cause |
|---|---|
| `""` | A full, plain stream |
| `"preview"` | SoundCloud serves only a part of the track (Go+) |
| `"blocked"` | SoundCloud does not serve the track to this caller |
| `"encrypted"` | The stream needs a decryption key |

`download_track` saves the same stream. The `restriction` attribute of the
returned path holds the same value.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `allow_restricted` | `bool` | `True` | `False` raises `StreamRestricted`, with the cause in `exc.reason` |

`download_track`, `download_tracks` and `download_playlist` take the same
parameter. `SoundCloudYTDLP.download_playlist(allow_restricted=False)` raises
`Unavailable` for a track that has only a preview. With `SoundCloudYTDLP`, `restriction` is `""` or `"preview"`.

A `Release` from `SoundCloudAPI` has the cause in `work.extra["restriction"]`.
A full track has no such key.

### SoundCloudAPI path

`SoundCloudAPI.resolve_stream`: `nuvem_de_som/__init__.py:660`

1. Calls `GET /resolve?url=<track_url>` to get the track JSON.
2. Reads `media.transcodings[]`, and sorts by preferred protocol first, then any.
3. For each transcoding entry, calls `GET <transcoding.url>?client_id=<cid>`.
4. Returns the `url` field from the first successful response.

No yt-dlp is involved at any point.

### SoundCloudYTDLP path

`SoundCloudYTDLP.resolve_stream`: `nuvem_de_som/__init__.py:1330`

Runs `yt_dlp.YoutubeDL.extract_info(track_url)` without downloading, then
walks `info["formats"]` in reverse (highest quality last). It maps:

- `prefer="progressive"` to `format.protocol == "https"`
- `prefer="hls"` to `format.protocol == "m3u8_native"`

It falls back to the last format entry, or to `info["url"]`, if no match is found.

### SoundCloudHTML

`resolve_stream` raises `NotImplementedError`. SoundCloud's signed stream
URLs are not present in the page HTML.

---

## _parse_transcodings: codec and bitrate on Release

`_parse_transcodings`: `nuvem_de_som/__init__.py:150`

`SoundCloudAPI._parse_track` calls this on the `media.transcodings[]` array
from the API. It returns `(codec, bitrate)`:

1. Filters to `protocol == "progressive"` entries. If none exist, it uses all entries.
2. Sorts by `quality`: `hq` (0) before `sq` (1) before anything else.
3. Reads the best entry: `codec = format.mime_type` (for example `"audio/mpeg"`), and `bitrate = "256"` for `hq` or `"128"` for `sq`.

These values populate `Release.codec`, `Release.bitrate`, and
`Release.audio_channels` (`"stereo"` whenever a codec is known, `""` otherwise).

## Progressive vs HLS

| Type | `prefer=` | Format | Seekable | Notes |
|---|---|---|---|---|
| Progressive | `"progressive"` | MP3 / AAC direct URL | Yes | Default |
| HLS | `"hls"` | `.m3u8` playlist | Player-dependent | Useful for live/DRM content |

SoundCloud serves most tracks in both formats. Progressive is the default
and works directly in any HTTP-capable media player.

---
[← Backends reference](backends.md) · [Home](../README.md) · [mediavocab converters →](converters.md)
