import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def config_vars():
    src = (ROOT / "src/rdkb_modem_exporter/config.py").read_text()
    return set(re.findall(r'(?:get\w*|env\.get)\(\s*"([A-Z][A-Z0-9_]+)"', src))


def test_every_env_var_documented():
    readme = (ROOT / "README.md").read_text()
    example = (ROOT / ".env.example").read_text()
    names = config_vars()
    assert len(names) > 25
    for n in sorted(names):
        assert f"`{n}`" in readme, f"{n} missing from README"
        assert re.search(rf"^{n}=", example, re.M), f"{n} missing from .env.example"
