"""Big settings come from the bundled file; an environment variable of the same name wins."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hshub import settings


def test_file_then_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "hshub_config.json"
    f.write_text(json.dumps({"WS_THREADS": '[{"slot": 0}]', "DIGEST": 5}), encoding="utf-8")
    monkeypatch.setattr(settings, "FILE", f)
    settings._file.cache_clear()
    monkeypatch.delenv("WS_THREADS", raising=False)
    monkeypatch.delenv("DIGEST", raising=False)
    assert settings.get("WS_THREADS", "[]") == '[{"slot": 0}]'
    assert settings.get("DIGEST", "{}") == "{}"  # not a string: ignored
    monkeypatch.setenv("WS_THREADS", "[]")
    assert settings.get("WS_THREADS") == "[]"
    settings._file.cache_clear()
