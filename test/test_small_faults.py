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
