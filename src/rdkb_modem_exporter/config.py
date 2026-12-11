"""Configuration from environment variables (see README for the reference table)."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from urllib.parse import urlsplit

_TRUE = {"true", "1", "yes", "on"}
_FALSE = {"false", "0", "no", "off"}
MIN_POLL_INTERVAL = 60
_SECRET_FIELDS = ("modem_password", "mqtt_password", "web_password")


ENTITY_GROUPS = (
    "registration", "system", "lan", "wan", "wifi", "moca", "security", "events", "battery",
)  # fmt: skip


class ConfigError(Exception):
    """One or more invalid settings; ``errors`` has one line per problem."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class Config:
    modem_url: str = "http://10.0.0.1"
    modem_username: str = "admin"
    modem_password: str = ""
    modem_tls_verify: bool = False
    modem_timeout: int = 30
    connect_timeout: int = 5
    request_gap: float = 1.0
    poll_jitter_pct: int = 10
    backoff_max: int = 900
    breaker_threshold: int = 3
    login_min_interval: int = 300
    config_warnings: tuple[str, ...] = ()
    session_mode: str = "reuse"
    poll_interval: int = 120
    stale_after: int = 600
    listen_addr: str = "0.0.0.0"  # noqa: S104 - container default, the chart/compose decide exposure
    listen_port: int = 8080
    metrics_only: bool = False
    ingress_port: int = 0
    ingress_allowed: tuple[str, ...] = ("172.30.32.2",)
    data_dir: str = "/data"
    history_enabled: bool = True
    retention_days: int = 30
    db_max_mb: int = 256
    expose_wan_ip: bool = True
    debug_save_html: bool = False
    extended_stats: bool = True
    extended_interval: int = 600
    extended_pages: tuple = ()
    web_username: str = ""
    web_password: str = ""
    web_auth_metrics: bool = False
    log_level: str = "INFO"
    log_format: str = "text"
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_tls: bool = False
    mqtt_tls_insecure: bool = False
    mqtt_discovery_prefix: str = "homeassistant"
    device_name: str = "helix_modem"
    mqtt_device_label: str = ""
    mqtt_per_channel: str = "legacy"
    mqtt_entities: tuple = ()

    @property
    def web_auth_enabled(self) -> bool:
        return bool(self.web_username and self.web_password)

    @property
    def mqtt_enabled(self) -> bool:
        return bool(self.mqtt_host)

    def redacted(self) -> dict[str, object]:
        out: dict[str, object] = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name in _SECRET_FIELDS:
                v = "***" if v else ""
            out[f.name] = v
        return out

    def __repr__(self) -> str:
        return "Config(" + ", ".join(f"{k}={v!r}" for k, v in self.redacted().items()) + ")"

    __str__ = __repr__

    @classmethod
    def from_env(cls, environ: Mapping[str, str], *, require_password: bool = True) -> Config:
        errors: list[str] = []
        env = {k: v for k, v in environ.items() if v is not None}

        def get(name: str, default: str = "") -> str:
            v = env.get(name)
            return default if v is None or v.strip() == "" else v.strip()

        def get_int(name: str, default: int, lo: int, hi: int) -> int:
            raw = get(name)
            if raw == "":
                return default
            try:
                val = int(raw)
            except ValueError:
                errors.append(f"{name}: {raw!r} is not an integer")
                return default
            if not lo <= val <= hi:
                errors.append(f"{name}: {val} is outside the range {lo}-{hi}")
                return default
            return val

        def get_float(name: str, default: float, lo: float, hi: float) -> float:
            raw = get(name)
            if raw == "":
                return default
            try:
                val = float(raw)
            except ValueError:
                errors.append(f"{name}: {raw!r} is not a number")
                return default
            if not lo <= val <= hi:
                errors.append(f"{name}: {val} is outside the range {lo}-{hi}")
                return default
            return val

        def get_bool(name: str, default: bool) -> bool:
            raw = get(name)
            if raw == "":
                return default
            low = raw.lower()
            if low in _TRUE:
                return True
            if low in _FALSE:
                return False
            errors.append(f"{name}: {raw!r} is not a boolean (true/false/1/0/yes/no/on/off)")
            return default

        def get_enum(name: str, default: str, allowed: tuple[str, ...], lower: bool = True) -> str:
            raw = get(name)
            if raw == "":
                return default
            val = raw.lower() if lower else raw.upper()
            if val not in allowed:
                errors.append(f"{name}: {raw!r} is not one of {', '.join(allowed)}")
                return default
            return val

        # Modem URL (MODEM_HOST is the 1.x name, used only when MODEM_URL is unset)
        url = get("MODEM_URL")
        if not url:
            host = get("MODEM_HOST")
            url = f"http://{host}" if host else "http://10.0.0.1"
        url = url.rstrip("/")
        try:
            parts = urlsplit(url)
            _ = parts.port
        except ValueError:
            parts = None
        if (
            parts is None
            or parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
            or parts.username
            or parts.password
        ):
            if parts is not None and (parts.username or parts.password):
                # never echo it: the URL holds credentials
                errors.append(
                    "MODEM_URL: must not contain a user name or password "
                    "(use MODEM_USERNAME and MODEM_PASSWORD)"
                )
            else:
                errors.append(
                    f"MODEM_URL: {url!r} must look like http://host or https://host[:port] "
                    "(no path)"
                )
            url = "http://10.0.0.1"

        username = get("MODEM_USERNAME", "admin").lower()

        # Password: env or file, never both
        password = env.get("MODEM_PASSWORD", "")
        pw_file = get("MODEM_PASSWORD_FILE")
        if password and pw_file:
            errors.append("MODEM_PASSWORD and MODEM_PASSWORD_FILE are both set: use one")
        elif pw_file:
            try:
                password = Path(pw_file).read_text(encoding="utf-8").rstrip("\r\n")
            except OSError as e:
                errors.append(f"MODEM_PASSWORD_FILE: cannot read {pw_file!r}: {type(e).__name__}")
        if require_password and not password and not any("MODEM_PASSWORD" in e for e in errors):
            errors.append("MODEM_PASSWORD (or MODEM_PASSWORD_FILE) is required")

        # Optional web UI login: both or neither
        web_user = get("WEB_USERNAME")
        web_pw = env.get("WEB_PASSWORD", "")
        web_pw_file = get("WEB_PASSWORD_FILE")
        if web_pw and web_pw_file:
            errors.append("WEB_PASSWORD and WEB_PASSWORD_FILE are both set: use one")
        elif web_pw_file:
            try:
                web_pw = Path(web_pw_file).read_text(encoding="utf-8").rstrip("\r\n")
            except OSError as e:
                errors.append(f"WEB_PASSWORD_FILE: cannot read {web_pw_file!r}: {type(e).__name__}")
        web_pw_named = bool(web_pw or web_pw_file)
        if web_user and not web_pw_named:
            errors.append("WEB_USERNAME is set but WEB_PASSWORD (or WEB_PASSWORD_FILE) is not")
        elif web_pw_named and not web_user:
            errors.append("WEB_PASSWORD (or WEB_PASSWORD_FILE) is set but WEB_USERNAME is not")
        elif web_user and not web_pw and not any("WEB_PASSWORD" in e for e in errors):
            errors.append("WEB_PASSWORD (or WEB_PASSWORD_FILE) is empty")
        if ":" in web_user or any(ord(ch) < 32 for ch in web_user):
            errors.append("WEB_USERNAME must not contain ':' or control characters")
        web_auth_metrics = get_bool("WEB_AUTH_METRICS", False)
        if web_auth_metrics and not (web_user and web_pw):
            errors.append("WEB_AUTH_METRICS=true needs WEB_USERNAME and WEB_PASSWORD")

        warnings: list[str] = []
        poll = get_int("POLL_INTERVAL", 120, 1, 3600)
        if poll < MIN_POLL_INTERVAL:
            warnings.append(
                f"POLL_INTERVAL={poll} is below the hard minimum, using {MIN_POLL_INTERVAL} s "
                "(the modem's web UI is slow and single-threaded)"
            )
            poll = MIN_POLL_INTERVAL
        backoff_max = get_int("MODEM_BACKOFF_MAX", 900, 60, 3600)
        # gaps in Grafana during an outage are the truth: stop exporting the last snapshot soon
        stale = get_int("STALE_AFTER", max(3 * poll, 600), 1, 86400 * 7)

        device = get("DEVICE_NAME", "helix_modem")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", device):
            errors.append(f"DEVICE_NAME: {device!r} must match [A-Za-z0-9_-]+")
            device = "helix_modem"

        entities = tuple(
            dict.fromkeys(x.strip().lower() for x in get("MQTT_ENTITIES").split(",") if x.strip())
        )
        for g in entities:
            if g not in ENTITY_GROUPS:
                errors.append(
                    f"MQTT_ENTITIES: unknown group {g!r} (use {', '.join(ENTITY_GROUPS)})"
                )
        from rdkb_modem_exporter.pages import PAGES as _EXT

        ext_pages = tuple(
            dict.fromkeys(x.strip().lower() for x in get("EXTENDED_PAGES").split(",") if x.strip())
        )
        for g in ext_pages:
            if g not in {p.name for p in _EXT}:
                errors.append(f"EXTENDED_PAGES: unknown page {g!r}")
        ingress_allowed = tuple(
            dict.fromkeys(
                x.strip() for x in get("INGRESS_ALLOWED", "172.30.32.2").split(",") if x.strip()
            )
        )
        for net in ingress_allowed:
            try:
                ipaddress.ip_network(net, strict=False)
            except ValueError:
                errors.append(f"INGRESS_ALLOWED: {net!r} is not an IP address or network")
        tls = get_bool("MQTT_TLS", False)
        tls_insecure = get_bool("MQTT_TLS_INSECURE", False)
        if tls_insecure and not tls:
            errors.append("MQTT_TLS_INSECURE needs MQTT_TLS=true")

        ingress_port = get_int("INGRESS_PORT", 0, 0, 65535)
        listen_port = get_int("LISTEN_PORT", 8080, 1, 65535)
        if ingress_port and ingress_port == listen_port:
            errors.append("INGRESS_PORT and LISTEN_PORT must differ")
        cfg = cls(
            modem_url=url,
            modem_username=username,
            modem_password=password,
            modem_tls_verify=get_bool("MODEM_TLS_VERIFY", False),
            modem_timeout=get_int("MODEM_TIMEOUT", 30, 5, 120),
            connect_timeout=get_int("MODEM_CONNECT_TIMEOUT", 5, 1, 30),
            request_gap=get_float("MODEM_REQUEST_GAP", 1.0, 0.0, 10.0),
            poll_jitter_pct=get_int("POLL_JITTER", 10, 0, 50),
            backoff_max=backoff_max,
            breaker_threshold=get_int("MODEM_BREAKER_THRESHOLD", 3, 2, 20),
            login_min_interval=get_int("MODEM_LOGIN_MIN_INTERVAL", 300, 0, 3600),
            config_warnings=tuple(warnings),
            session_mode=get_enum("MODEM_SESSION_MODE", "reuse", ("reuse", "per_poll")),
            poll_interval=poll,
            stale_after=stale,
            listen_addr=get("LISTEN_ADDR", "0.0.0.0"),  # noqa: S104
            listen_port=listen_port,
            metrics_only=get_bool("METRICS_ONLY", False),
            ingress_port=ingress_port,
            ingress_allowed=ingress_allowed,
            data_dir=get("DATA_DIR", "/data"),
            history_enabled=get_bool("HISTORY_ENABLED", True),
            retention_days=get_int("RETENTION_DAYS", 30, 1, 3650),
            db_max_mb=get_int("DB_MAX_MB", 256, 16, 10240),
            expose_wan_ip=get_bool("EXPOSE_WAN_IP", True),
            debug_save_html=get_bool("DEBUG_SAVE_HTML", False),
            extended_stats=get_bool("EXTENDED_STATS", True),
            extended_interval=get_int("EXTENDED_INTERVAL", 600, 300, 86400),
            extended_pages=ext_pages,
            web_username=web_user,
            web_password=web_pw,
            web_auth_metrics=web_auth_metrics,
            log_level=get_enum("LOG_LEVEL", "INFO", ("DEBUG", "INFO", "WARNING", "ERROR"), False),
            log_format=get_enum("LOG_FORMAT", "text", ("text", "json")),
            mqtt_host=get("MQTT_HOST"),
            mqtt_port=get_int("MQTT_PORT", 1883, 1, 65535),
            mqtt_username=get("MQTT_USERNAME"),
            mqtt_password=env.get("MQTT_PASSWORD", ""),
            mqtt_tls=tls,
            mqtt_tls_insecure=tls_insecure,
            mqtt_discovery_prefix=get("MQTT_DISCOVERY_PREFIX", "homeassistant").strip("/"),
            device_name=device,
            mqtt_device_label=get("MQTT_DEVICE_LABEL").strip()[:100],
            mqtt_per_channel=get_enum("MQTT_PER_CHANNEL", "legacy", ("legacy", "all", "none")),
            mqtt_entities=entities,
        )
        if errors:
            raise ConfigError(errors)
        return cfg

    def public_dict(self) -> dict[str, object]:
        """The config block shown by /api/v1/status (no secrets, no credentials)."""
        return {
            "modem_url": self.modem_url,
            "poll_interval": self.poll_interval,
            "stale_after": self.stale_after,
            "poll_jitter_pct": self.poll_jitter_pct,
            "request_gap": self.request_gap,
            "backoff_max": self.backoff_max,
            "breaker_threshold": self.breaker_threshold,
            "session_mode": self.session_mode,
            "history_enabled": self.history_enabled,
            "retention_days": self.retention_days,
            "db_max_mb": self.db_max_mb,
            "mqtt_enabled": self.mqtt_enabled,
            "ingress": self.ingress_port > 0,
            "expose_wan_ip": self.expose_wan_ip,
            "web_auth": self.web_auth_enabled,
            "web_auth_metrics": self.web_auth_metrics and self.web_auth_enabled,
        }
