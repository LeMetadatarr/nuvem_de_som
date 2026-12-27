# Followers, reposts and crawl
<!-- agent-hint
covers: social graph methods of SoundCloudAPI, JSONL export
source: nuvem_de_som/__init__.py, nuvem_de_som/dataset.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md
-->

The methods on this page send requests to SoundCloud.

## Followers, followed profiles and reposts

```py
from nuvem_de_som import SoundCloudAPI

sc = SoundCloudAPI()
for entity in sc.get_followers("https://soundcloud.com/noisia", limit=50):
    print(entity.name, entity.extra.get("followers_count"))
```

| Method | `limit` by default | Returns |
| :--- | :--- | :--- |
| `get_followers(profile_url, limit=200)` | 200 | `Entity` |
| `get_following(profile_url, limit=200)` | 200 | `Entity` |
| `get_reposts(profile_url, limit=50)` | 50 | `Release` |

Each method reads the id of the profile first and then the pages. A profile that does not exist raises `NotFound`. `get_reposts` leaves out an entry that has no track with a title.

## Crawl

`crawl(seeds, *, social_depth=50, max_artists=0, seen=None)` gives profiles as `Entity`.

```py
seen = set()
for entity in sc.crawl(["https://soundcloud.com/noisia", "black metal"],
                       social_depth=20, max_artists=100, seen=seen):
    print(entity.name)
```

A seed is a profile address, or a search text if it does not start with `http`. A search text gives the first result of `search_people`. `SoundCloudAPI.crawl` reads each profile, then up to `social_depth` followers and up to `social_depth` followed profiles, and puts them in the queue. It does not wait between requests.

`max_artists=0` is no limit. `seen` is a set of profile addresses that the crawl changes: a profile that was read goes into it. Give the same set to a later call to leave these out. A profile that cannot be read is logged, stays out of `seen`, and the crawl raises `Unavailable` after the last profile. A profile that does not exist is left out, and it goes into `seen`.

`SoundCloudAPI.crawl` also accepts a `pending` list of profile addresses. At the end of the crawl, even when it raises `Unavailable`, the list holds failed profiles and any profiles left in the queue at `max_artists`. Pass the same list and `seen` to the next call to resume.

The `crawl` of the other classes follows no followers. A profile seed gives that profile. A search text gives up to `social_depth` results of the search.

## Export to JSONL

```bash
python -m nuvem_de_som.dataset --out soundcloud.jsonl --limit 100 --seeds "black metal"
```

| Option | Default | Meaning |
| :--- | :--- | :--- |
| `--out` | `soundcloud.jsonl` | the file; rows are added at its end |
| `--limit` | 0 | rows at most, 0 is no limit |
| `--seeds` | `electronic`, `hip-hop`, `jazz` | search texts or profile addresses |
| `--delay` | 1.0 | seconds of pause after each row |
| `--quiet` | off | no progress lines |

One row is one `Entity`. `<out>.seen` holds the profiles that were read. `<out>.pending` holds failed and unvisited profiles for the next run and is removed when none remain. Both files are updated when the crawl ends, including at `--limit`. Interrupting a crawl does not save its progress. `export_jsonl(path, *, seeds=None, max_artists=0, seen=None, delay=1.0, verbose=False)` of `nuvem_de_som.dataset` does the same and returns the number of rows. It raises `Unavailable` after the crawl when a profile could not be read.

---
[← Prev](converters.md) · [Home](index.md) · [Next →](errors.md)
