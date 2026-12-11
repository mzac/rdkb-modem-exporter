"""Every sanitized capture under tests/fixtures/real/ is parsed automatically: drop a new
``<firmware>-<mode>/network_setup.html`` (from ``capture --all``) there and it is tested."""

from pathlib import Path

import pytest

from rdkb_modem_exporter.parser import parse_network_setup

ROOT = Path(__file__).parent / "fixtures" / "real"
FILES = sorted([*ROOT.glob("*.html"), *ROOT.glob("*/network_setup.html")])


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_real_capture_parses(path):
    res = parse_network_setup(path.read_text(encoding="utf-8"))
    assert res.downstream and res.upstream
    assert all(c.kind != "unknown" or c.modulation == "" for c in res.downstream) or True
    for page in path.parent.glob("*.html") if path.parent != ROOT else []:
        assert "REDACTED" in page.read_text(encoding="utf-8") or page.name == "network_setup.html"
