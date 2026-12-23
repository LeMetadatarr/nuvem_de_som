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
