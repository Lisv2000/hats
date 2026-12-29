from __future__ import annotations

from pathlib import Path

from hats.app import ControlFile, ControlState


def test_control_file_defaults_when_missing(tmp_path: Path) -> None:
    cf = ControlFile(tmp_path / "control.json")
    c = cf.read()
    assert c.state == "RUN"
    assert c.allow_long is True and c.allow_short is True
    assert c.emergency_close is False


def test_control_file_roundtrip(tmp_path: Path) -> None:
    cf = ControlFile(tmp_path / "control.json")
    cf.write(ControlState(state="PAUSE", allow_long=False, allow_short=True, allow_overnight=False,
                          emergency_close=True))
    c = cf.read()
    assert c.state == "PAUSE"
    assert c.allow_long is False
    assert c.allow_overnight is False
    assert c.emergency_close is True


def test_control_file_invalid_values_fallback(tmp_path: Path) -> None:
    p = tmp_path / "control.json"
    p.write_text('{"state": "BANANA"}', encoding="utf-8")
    assert ControlFile(p).read().state == "PAUSE"
    p.write_text("not json", encoding="utf-8")
    assert ControlFile(p).read().state == "RUN"
    p.write_text('["array"]', encoding="utf-8")
    assert ControlFile(p).read().state == "RUN"
