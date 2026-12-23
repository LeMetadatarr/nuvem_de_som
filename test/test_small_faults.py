"""The command line without click or a download method, and ``~`` for yt-dlp."""
import importlib
import sys
import types
from pathlib import Path

import pytest

import nuvem_de_som as nds


def test_the_command_line_without_click_says_so(monkeypatch):
    monkeypatch.setitem(sys.modules, "click", None)
    monkeypatch.delitem(sys.modules, "nuvem_de_som.cli", raising=False)
    with pytest.raises(ImportError, match="nds requires click"):
        importlib.import_module("nuvem_de_som.cli")


@pytest.mark.parametrize("extra", [[], ["--playlist"]])
def test_the_html_backend_says_that_it_cannot_download(extra):
    from click.testing import CliRunner

    from nuvem_de_som import cli

    result = CliRunner().invoke(cli.cli, ["--backend", "html", "download", "https://soundcloud.com/u/t", *extra])
    assert result.exit_code != 0 and "cannot download" in result.output


def test_ytdlp_expands_the_home_folder(monkeypatch, tmp_path):
    seen = {}

    class YoutubeDL:
        def __init__(self, opts):
            seen.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def download(self, urls):
            pass

        def extract_info(self, *args, **kwargs):
            return None

    monkeypatch.setitem(sys.modules, "yt_dlp", types.SimpleNamespace(YoutubeDL=YoutubeDL))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    nds.SoundCloudYTDLP().download_track("https://soundcloud.com/u/t", output_dir="~/music")
    assert seen["outtmpl"].startswith(str(tmp_path / "music"))
    assert not Path("~").exists()
