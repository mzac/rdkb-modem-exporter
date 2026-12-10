import json

import pytest

from rdkb_modem_exporter import __version__
from rdkb_modem_exporter.cli import main


def test_version(capsys):
    assert main(["version"], {}) == 0
    assert capsys.readouterr().out.strip() == __version__ == "2.0.0"


def test_once_html_pretty_no_network(capsys, monkeypatch):
    # the autouse socket guard fails the test on any non-local connection
    assert (
        main(["once", "--pretty", "--html", "tests/fixtures/synthetic_network_setup.html"], {}) == 0
    )
    d = json.loads(capsys.readouterr().out)
    assert d["summary"]["ds_total"] == 33 and d["summary"]["us_total"] == 4
    assert d["summary"]["errors"] is None and d["stale"] is False


def test_once_html_real_fixture(capsys):
    assert main(["once", "--html", "tests/fixtures/real/prod_24.2_PD.html"], {}) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["summary"]["ds_total"] == 18 and d["modem"]["model"] == "CGM4331COM"
    assert (d["modem"]["vendor"], d["modem"]["product_type"]) == ("Technicolor", "XB7")
    assert d["modem"]["firmware"] == "Prod_24.2_PD"


def test_once_html_unparseable(capsys, tmp_path):
    f = tmp_path / "x.html"
    f.write_text("<html>nothing</html>")
    assert main(["once", "--html", str(f)], {}) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_once_needs_password(capsys):
    assert main(["once"], {}) == 2
    assert "MODEM_PASSWORD" in capsys.readouterr().err


def test_no_password_argument_exists():
    with pytest.raises(SystemExit):
        main(["once", "--password", "x"], {})
    with pytest.raises(SystemExit):
        main(["--modem-password", "x"], {})


def test_healthcheck_fails_when_nothing_listens():
    assert main(["healthcheck"], {"LISTEN_PORT": "1"}) == 1


def test_serve_config_error_exit_2(capsys):
    assert main(["serve"], {"POLL_INTERVAL": "abc", "MODEM_PASSWORD": "x"}) == 2
    assert "POLL_INTERVAL" in capsys.readouterr().err


def test_capture_raw_file_is_owner_only(tmp_path, monkeypatch):
    import stat

    from rdkb_modem_exporter import cli

    class FakeClient:
        def __init__(self, cfg):
            pass

        def fetch_stats_html(self):
            return "<html>raw</html>", True

        def logout(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(cli, "ModemClient", FakeClient)
    out = tmp_path / "page.html"
    assert main(["capture", "--raw", "--out", str(out)], {"MODEM_PASSWORD": "x"}) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_capture_all_writes_sanitized_pages_and_manifest(tmp_path, monkeypatch):
    import json

    from rdkb_modem_exporter import cli
    from rdkb_modem_exporter.pages import PAGES

    gets = []

    class FakeClient:
        def __init__(self, cfg):
            pass

        def fetch_stats_html(self):
            gets.append("network_setup")
            return "<html><body><p>hello</p></body></html>", True

        def fetch_page(self, path, page, timeout=10.0):
            gets.append(page)
            return "<html><body><p>page</p></body></html>"

        def logout(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(cli, "ModemClient", FakeClient)
    out = tmp_path / "cap"
    rc = main(["capture", "--all", str(out)], {"MODEM_PASSWORD": "x"})
    assert gets == ["network_setup", *[p.name for p in PAGES]]
    man = json.loads((out / "manifest.json").read_text())
    assert {m["page"] for m in man} == {"network_setup", *[p.name for p in PAGES]}
    assert rc in (0, 1)  # the sanitizer may refuse a page with no tables; no raw file either way
    assert main(["capture", "--all", str(out), "--raw"], {"MODEM_PASSWORD": "x"}) == 2
    assert main(["capture"], {"MODEM_PASSWORD": "x"}) == 2
