# The nds command
<!-- agent-hint
covers: commands, options and players
source: nuvem_de_som/cli.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md
-->

`nds` needs the `cli` extra. Each command sends requests to SoundCloud.

```bash
uv pip install --prerelease=allow "nuvem_de_som[cli]"
```

## Global options

```text
nds [--backend BACKEND] [--player PLAYER] COMMAND
```

| Option | Default | Meaning |
| :--- | :--- | :--- |
| `--backend`, `-b` | `auto` | `auto` is `SoundCloud`. `api`, `html` and `ytdlp` are one backend |
| `--player` | the first one found | program name or full path, also from `NDS_PLAYER` |

## search

```bash
nds search "nuclear chill"
nds search "acidkid" --people
nds search "chill mixes" --sets --limit 50
```

`--tracks` is the default and `--limit` is 25. For tracks, `nds` shows a numbered list. Type a number, then `p` to play, `d` to download or `b` to go back. Type `q` to stop. `--people` and `--sets` print the list and end.

## browse

```bash
nds browse https://soundcloud.com/acidkid --limit 100
```

It loads the tracks of an artist or a set, 50 by default, and shows the same list as `search`.

## play

```bash
nds play https://soundcloud.com/acidkid/piratech-nuclear-chill
```

With `--backend html`, `play` takes the stream address from `SoundCloudAPI`.

## download

```bash
nds download https://soundcloud.com/acidkid/piratech-nuclear-chill -o music
nds download https://soundcloud.com/acidkid --playlist -o music
```

| Option | Default | Meaning |
| :--- | :--- | :--- |
| `-o`, `--output-dir` | `.` | folder of the files |
| `-p`, `--playlist` | off | download all tracks of an artist or a set |

The `html` backend cannot download. With `--backend html`, `download` prints this and exits with status 1.

## Players

With no `--player`, `nds` takes the first of `mpv`, `vlc`, `ffplay`, `mplayer`, `afplay` and `cvlc`.

| Player | Options that `nds` adds |
| :--- | :--- |
| `mpv` | `--no-video --really-quiet` |
| `vlc`, `cvlc` | `--intf dummy --play-and-exit` |
| `ffplay` | `-nodisp -autoexit -loglevel quiet` |
| `mplayer` | `-really-quiet` |
| `afplay` | none, and it plays local files only |
| another program | none, the address is the one argument |

---
[← Prev](transport.md) · [Home](index.md) · [Next →](arrkit.md)
