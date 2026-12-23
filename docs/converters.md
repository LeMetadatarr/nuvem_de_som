# Models
<!-- agent-hint
covers: fields of Release and Entity, license and genre maps
source: nuvem_de_som/__init__.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md
-->

The methods return objects of [`mediavocab`](https://github.com/OpenVoiceOS/mediavocab).

## Release

Track and set methods return `Release`.

| Field | Content |
| :--- | :--- |
| `uri` | the address of the track or set |
| `image` | the artwork, else the avatar of the uploader, else `""` |
| `stream_mode` | `StreamMode.ON_DEMAND` |
| `codec` | the mime type of the best stream, tracks only |
| `bitrate` | `"256"` for `hq`, `"128"` for `sq`, else `""` |
| `audio_channels` | `"stereo"` when the codec is known, else `""` |
| `license` | an SPDX id or the value of SoundCloud |
| `release_date` | the date, or `None` |
| `external_ids` | `soundcloud_track_id` or `soundcloud_playlist_id`, and `soundcloud_user_id` |
| `work.title` | the title |
| `work.media_type` | `MediaType.MUSIC` |
| `work.runtime` | seconds as a float, or `None`, tracks only |
| `work.credits[0]` | the uploader: `PERFORMER` for a track, `CREATOR` for a set |
| `work.extra["artist_url"]` | the profile of the uploader; for a track of a set with no user data, the owner of the set |
| `work.extra["restriction"]` | `SoundCloudAPI` tracks only, see [Streams](streams.md#restricted-streams) |
| `work.aka` | the slug of the address |
| `work.content_genres` | from `genre` and `tag_list` |
| `work.production_country` | the country of the uploader, tracks only |
| `work.tracklist` | the tracks of a set, as `Appearance` objects with a position from 1 |

A backend leaves a field empty when its source does not give it. The HTML search gives the title and the address only.

## Entity

`search_people`, `resolve_user`, `get_followers` and `get_following` return `Entity` with the kind `PERSON`.

| Field | Content |
| :--- | :--- |
| `name` | the display name |
| `external_ids["soundcloud_user_id"]` | the id, when known |
| `extra["artist_url"]` | the profile address |
| `extra["image"]` | the avatar, or `""` |
| `extra["country"]` | the country code |
| `extra["permalink"]` | the slug |
| `extra["verified"]` | `"1"` for a verified account; no key if not |
| `extra["followers_count"]`, `extra["followings_count"]`, `extra["track_count"]` | counts as strings |

A key without a value is not there, except `image`.

```python
from mediavocab import Entity, EntityKind

entity = Entity(name="Example Artist", kind=EntityKind.PERSON, extra={"followers_count": "12345"})
print(int(entity.extra.get("followers_count") or 0), bool(entity.extra.get("verified")))
```

```text
12345 False
```

## License

| SoundCloud value | `license` |
| :--- | :--- |
| `no-rights-reserved` | `CC0-1.0` |
| `cc-by` | `CC-BY-4.0` |
| `cc-by-nc` | `CC-BY-NC-4.0` |
| `cc-by-nd` | `CC-BY-ND-4.0` |
| `cc-by-sa` | `CC-BY-SA-4.0` |
| `cc-by-nc-nd` | `CC-BY-NC-ND-4.0` |
| `cc-by-nc-sa` | `CC-BY-NC-SA-4.0` |
| `all-rights-reserved` | `all-rights-reserved` |

## Genres

`content_genres` joins the `genre` field and the `tag_list` of SoundCloud. Quoted tags of more than one word stay together. A tag that matches a `GENRE_*` constant of `mediavocab.taxonomy.genre` gets its value. Other tags stay as they are, in lower case. Each value occurs one time.

---
[← Prev](streams.md) · [Home](index.md) · [Next →](api.md)
