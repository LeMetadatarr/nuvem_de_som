from __future__ import annotations

import dataclasses
import json
import sys
import time
from pathlib import Path
from typing import Optional

from nuvem_de_som import SoundCloudAPI, SoundCloudError

_DEFAULT_SEEDS = [
    "electronic",
    "hip-hop",
    "jazz",
]


def _entity_to_dict(entity) -> dict:
    if hasattr(entity, "model_dump"):
        return entity.model_dump()
    if dataclasses.is_dataclass(entity):
        return dataclasses.asdict(entity)
    return vars(entity)


def export_jsonl(
    path: str | Path,
    *,
    seeds: Optional[list[str]] = None,
    max_artists: int = 0,
    seen: Optional[set] = None,
    delay: float = 1.0,
    verbose: bool = False,
) -> int:
    """Crawl from *seeds* and append one row for each artist to *path*.

    ``<path>.seen`` lists profiles already read. ``<path>.pending`` holds failed
    and unvisited profiles. Both are updated when the crawl ends, not when
    it is interrupted.
    Raises ``Unavailable`` after the crawl if a seed or a profile could not be
    read.
    """
    path = Path(path)
    sidecar = Path(str(path) + ".seen")
    backlog = Path(str(path) + ".pending")
    pending = []
    if backlog.exists():
        pending = json.loads(backlog.read_text(encoding="utf-8"))
        if not isinstance(pending, list) or not all(isinstance(url, str) for url in pending):
            raise ValueError(f"Expected a list of profile URLs in {backlog}")

    if seen is None:
        seen = set()
    if sidecar.exists():
        for line in sidecar.read_text().splitlines():
            line = line.strip()
            if line:
                seen.add(line)

    def save_progress():
        if pending:
            backlog.write_text(json.dumps(pending), encoding="utf-8")
        sidecar.write_text("\n".join(sorted(seen)) + "\n")
        if not pending:
            backlog.unlink(missing_ok=True)

    if seeds is None:
        seeds = list(_DEFAULT_SEEDS)

    count = 0
    api = SoundCloudAPI()
    with path.open("a", encoding="utf-8") as fout:
        try:
            for entity in api.crawl(seeds, max_artists=max_artists, seen=seen, pending=pending):
                row = _entity_to_dict(entity)
                fout.write(json.dumps(row, default=str) + "\n")
                fout.flush()
                count += 1
                if verbose and count % 25 == 0:
                    print(f"[soundcloud] {count} entities written", flush=True)
                if delay > 0:
                    time.sleep(delay)
        except SoundCloudError:  # raised by crawl() after its last profile
            save_progress()
            raise

    save_progress()
    return count


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Export SoundCloud entities to JSONL")
    parser.add_argument("--out", default="soundcloud.jsonl", help="Output JSONL file")
    parser.add_argument("--limit", type=int, default=0, help="Max artists (0=unlimited)")
    parser.add_argument("--seeds", nargs="+", default=None, help="Seed queries or profile URLs")
    parser.add_argument("--delay", type=float, default=1.0, help="Delay between requests")
    parser.add_argument("--quiet", action="store_true", help="Suppress progress output")
    args = parser.parse_args()

    n = export_jsonl(
        args.out,
        seeds=args.seeds,
        max_artists=args.limit,
        delay=args.delay,
        verbose=not args.quiet,
    )
    print(f"Done: {n} entities written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
