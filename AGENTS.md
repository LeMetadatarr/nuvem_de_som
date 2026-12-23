# AGENTS.md

SoundCloud client: search, stream addresses, downloads. Track methods return `mediavocab.Release`, people methods `mediavocab.Entity`. User docs: [docs/index.md](docs/index.md).

## Setup and tests

```bash
uv venv
uv pip install --prerelease=allow -e '.[test,cli]'
.venv/bin/python -m pytest
uvx ruff check .
```

- Tests run offline. `-m integration` is the live set, deselected by default.
- `test/test_*_vcr.py` replays the cassettes in `test/cassettes/`. The nightly job runs them against the live site. To record them again (live requests): `.venv/bin/python -m pytest --vcr-record=all test/test_*_vcr.py`.
- `tests_arrkit/` needs Python 3.12 and a clone of arrkit: `uv pip install --prerelease=allow ../arrkit -e '.[test]'`, then `.venv/bin/python -m pytest tests_arrkit`.

## Layout

| Path | Content |
| :--- | :--- |
| `nuvem_de_som/__init__.py` | converters, `client_id`, `SoundCloudBase` and the four backends |
| `nuvem_de_som/errors.py` | error classes |
| `nuvem_de_som/transport.py` | `default_session()` |
| `nuvem_de_som/arr.py` | arrkit indexer and download client; the one module that imports arrkit |
| `nuvem_de_som/cli.py` | `nds` |
| `nuvem_de_som/dataset.py` | JSONL export |

## Rules

- Branches: `dev` for work, `master` for releases.
- Do not edit `nuvem_de_som/version.py`. The release workflow sets it from the commit prefixes.
- Docs examples in a `python` block run offline in CI. A live example is a `py` block.
