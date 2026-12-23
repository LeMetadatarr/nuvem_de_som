# Backends
<!-- agent-hint
covers: the four classes, their methods and their limits
source: nuvem_de_som/__init__.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md
-->

| Class | Source | Extra |
| :--- | :--- | :--- |
| `SoundCloudAPI` | the internal API v2 of SoundCloud | none |
| `SoundCloudHTML` | the public pages | none |
| `SoundCloudYTDLP` | yt-dlp | `yt-dlp` |
| `SoundCloud` | API, then yt-dlp, then HTML | `yt-dlp` is optional |

## Methods

All four have `search_tracks`, `search_people`, `search_sets`, `get_tracks`, `resolve_track`, `resolve_user`, `resolve_stream`, `crawl` and `search`.

| Method | `SoundCloudAPI` | `SoundCloudHTML` | `SoundCloudYTDLP` |
| :--- | :--- | :--- | :--- |
| `search_tracks` | full data, one page | title and address | what yt-dlp gives |
| `search_people` | full data, one page | name and address | nothing |
| `search_sets` | full data, one page | title and address | nothing |
| `get_tracks` | artist or set, 200 at most by default | artist or set, 20 at most by default: title, address, artist, artist address and runtime | artist or set, 200 at most by default |
| `resolve_stream` | yes | raises `NotImplementedError` | yes |
| `download_track`, `download_tracks`, `download_playlist` | yes | no | yes |
| `get_followers`, `get_following`, `get_reposts` | yes | no | no |
| `crawl` | follows followers | no follower graph | no follower graph |

The `limit` of a search is 10 by default.

`search(query, limit=10)` gives the tracks of up to 3 artists and of up to 3 sets, 5 for each, then the tracks of the search. A result can occur more than one time.

## SoundCloudAPI

`SoundCloudAPI(session=None, timeout=None)`. It reads a `client_id` from the scripts of soundcloud.com, keeps it for the process, and reads it again after a refusal.

## SoundCloudHTML

`SoundCloudHTML(session=None, timeout=None)`. `SoundCloudScraper` is another name of the class.

It has three methods of its own:

| Method | Gives | Requests |
| :--- | :--- | :--- |
| `get_track_meta(track_url)` | a dictionary with `artist` and `image`, when the page has them | one |
| `search_tracks_enriched(query, limit=10)` | `search_tracks` with artist and image | one, and one for each track |
| `resolve_track(track_url)` | a `Release` without ids, runtime or license | two |

## SoundCloudYTDLP

`SoundCloudYTDLP(timeout=None)` takes no session, because yt-dlp sends its own requests. `timeout` is the socket limit of yt-dlp.

## SoundCloud

`SoundCloud(session=None, timeout=None)` gives the session and the time limit to the other classes.

A list method reads all results of one backend and then gives them. When a backend gives no result or fails, `SoundCloud` asks the next one. The list is empty when a backend answered with nothing before any backend failed. If not, the first error is raised.

`resolve_track`, `resolve_user` and `resolve_stream` give the first answer of a backend. A `StreamRestricted` error ends the search.

The downloads try `SoundCloudAPI` first, then `SoundCloudYTDLP`.

`SoundCloud.crawl` does not follow followers. Use `SoundCloudAPI.crawl` for that: see [Followers and crawl](api.md).

---
[← Prev](getting-started.md) · [Home](index.md) · [Next →](streams.md)
