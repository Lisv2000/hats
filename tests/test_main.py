from __future__ import annotations

import json
from pathlib import Path

import pytest

from hats.main import bootstrap, main

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "default.yaml"


def test_bootstrap_records_config_version_and_event(tmp_path: Path) -> None:
    store_path = tmp_path / "state.sqlite"
    log_file = tmp_path / "hats.log"
    rt = bootstrap(CONFIG_PATH, store_path, log_file=log_file, env={})
    try:
        assert rt.config.trading.mode == "PAPER"
        assert rt.store.schema_version() == 1
        versions = list(rt.store.list_config_versions())
        assert versions and versions[0]["version"] == rt.config.version()
        events = rt.store.list_events()
        assert any(e["event"] == "app.bootstrap" for e in events)
        log_lines = log_file.read_text(encoding="utf-8").strip().splitlines()
        assert json.loads(log_lines[-1])["msg"] == "app.bootstrap"
    finally:
        rt.store.close()


def test_main_prints_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(
        [
            "--config",
            str(CONFIG_PATH),
            "--store",
            str(tmp_path / "state.sqlite"),
            "--log",
            str(tmp_path / "hats.log"),
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["mode"] == "PAPER"
    assert payload["journal_mode"] == "wal"
