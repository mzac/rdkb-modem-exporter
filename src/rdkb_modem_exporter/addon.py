"""Home Assistant add-on glue: options, the Supervisor's MQTT service and privilege drop.

Only active inside an add-on (``SUPERVISOR_TOKEN`` in the environment and ``/data/options.json``
present, or ``ADDON_MODE=true``). Everything else in the exporter stays environment-variable
driven: the options are translated into the same variables, and a variable that is already set
always wins. Nothing here logs a password, a token or a broker credential.

Verified against https://contributors.home-assistant.io/apps/ (configuration, options, ingress,
services-discovery, communication): options arrive in /data/options.json, the Supervisor API is
http://supervisor with ``Authorization: Bearer $SUPERVISOR_TOKEN``, ``GET /services/mqtt`` answers
``{"result": "ok", "data": {host, port, ssl, protocol, username, password}}``, ingress requests
come only from 172.30.32.2.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path

log = logging.getLogger(__name__)
_notes: list[tuple[int, str]] = []  # collected before logging is set up, see flush_notes()


def _note(level: int, msg: str, *args: object) -> None:
    _notes.append((level, msg % args if args else msg))


def flush_notes() -> None:
    """Log what prepare() / drop_privileges() noted (they run before the log is configured)."""
    while _notes:
        level, msg = _notes.pop(0)
        log.log(level, "%s", msg)


OPTIONS_PATH = "/data/options.json"
SUPERVISOR_URL = "http://supervisor"
INGRESS_PORT = "8099"  # the add-on's ingress_port
SERVICE_UID = 10001
SERVICE_GID = 10001

# option name -> (environment variable, kind)
OPTION_ENV = {
    "modem_url": ("MODEM_URL", "str"),
    "modem_username": ("MODEM_USERNAME", "str"),
    "modem_password": ("MODEM_PASSWORD", "str"),
    "modem_tls_verify": ("MODEM_TLS_VERIFY", "bool"),
    "poll_interval": ("POLL_INTERVAL", "int"),
    "extended_stats": ("EXTENDED_STATS", "bool"),
    "expose_wan_ip": ("EXPOSE_WAN_IP", "bool"),
    "retention_days": ("RETENTION_DAYS", "int"),
    "mqtt_entities": ("MQTT_ENTITIES", "list"),
    "device_name": ("DEVICE_NAME", "str"),
    "device_label": ("MQTT_DEVICE_LABEL", "str"),
    "log_level": ("LOG_LEVEL", "str"),
    "mqtt_host": ("MQTT_HOST", "str"),
    "mqtt_port": ("MQTT_PORT", "int"),
    "mqtt_username": ("MQTT_USERNAME", "str"),
    "mqtt_password": ("MQTT_PASSWORD", "str"),
    "mqtt_tls": ("MQTT_TLS", "bool"),
    "mqtt_tls_insecure": ("MQTT_TLS_INSECURE", "bool"),
    "mqtt_discovery_prefix": ("MQTT_DISCOVERY_PREFIX", "str"),
}

NO_BROKER_HINT = (
    "no broker is registered with the Supervisor (the Mosquitto add-on registers one; EMQX and "
    "external brokers do not): set mqtt_host, mqtt_username and mqtt_password in the add-on options"
)


def in_addon(environ: Mapping[str, str], options_path: str = OPTIONS_PATH) -> bool:
    mode = environ.get("ADDON_MODE", "auto").strip().lower()
    if mode in ("false", "0", "no", "off"):
        return False
    if mode in ("true", "1", "yes", "on"):
        return True
    return bool(environ.get("SUPERVISOR_TOKEN")) and Path(options_path).is_file()


def load_options(path: str = OPTIONS_PATH) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise SystemExit(f"config error: cannot read the add-on options: {type(e).__name__}") from e
    return data if isinstance(data, dict) else {}


def options_to_env(options: Mapping[str, object]) -> dict[str, str]:
    """The environment variables the options stand for. Empty / null options are left out
    (the exporter's default applies)."""
    out: dict[str, str] = {}
    for key, (var, kind) in OPTION_ENV.items():
        v = options.get(key)
        if v is None or v == "" or v == []:
            continue
        if kind == "bool":
            out[var] = "true" if v is True or str(v).lower() == "true" else "false"
        elif kind == "list":
            out[var] = ",".join(str(x) for x in v) if isinstance(v, list) else str(v)
        else:
            out[var] = str(v)
    return out


def supervisor_mqtt(environ: Mapping[str, str], timeout: float = 5.0) -> dict | None:
    """The MQTT service from the Supervisor (``GET /services/mqtt``), or None when there is no
    broker add-on / the call fails. The credentials are never logged."""
    token = environ.get("SUPERVISOR_TOKEN", "")
    if not token:
        _note(logging.INFO, "no SUPERVISOR_TOKEN: cannot ask the Supervisor for an MQTT broker")
        return None
    base = environ.get("SUPERVISOR_URL", SUPERVISOR_URL).rstrip("/")
    req = urllib.request.Request(  # noqa: S310 - http://supervisor (or a test server)
        f"{base}/services/mqtt", headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            body = json.loads(r.read(65536))
    except urllib.error.HTTPError as e:
        _note(
            logging.INFO,
            "no MQTT service from the Supervisor (HTTP %d%s)",
            e.code,
            _error_message(e),
        )
        return None
    except (OSError, ValueError) as e:
        _note(logging.WARNING, "could not ask the Supervisor for MQTT: %s", type(e).__name__)
        return None
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict) or not data.get("host"):
        _note(logging.INFO, "the Supervisor offers no MQTT service")
        return None
    return data


def _error_message(e: urllib.error.HTTPError) -> str:
    """`: <message>` from the Supervisor's error body, short and printable; never anything else."""
    try:
        msg = json.loads(e.read(4096)).get("message")
    except (OSError, ValueError, AttributeError):
        return ""
    if not isinstance(msg, str):
        return ""
    msg = "".join(ch for ch in msg if ch.isprintable()).strip()[:120]
    return f": {msg}" if msg else ""


def mqtt_to_env(svc: Mapping[str, object]) -> dict[str, str]:
    out = {"MQTT_HOST": str(svc["host"]), "MQTT_PORT": str(svc.get("port") or 1883)}
    if svc.get("username"):
        out["MQTT_USERNAME"] = str(svc["username"])
    if svc.get("password"):
        out["MQTT_PASSWORD"] = str(svc["password"])
    if svc.get("ssl"):
        out["MQTT_TLS"] = "true"
    return out


def prepare(
    environ: Mapping[str, str], options_path: str = OPTIONS_PATH
) -> tuple[dict[str, str], bool]:
    """(environment to run with, in add-on mode). Outside an add-on: the environment unchanged."""
    if not in_addon(environ, options_path):
        return dict(environ), False
    env = dict(environ)
    opts = load_options(options_path)
    for var, val in options_to_env(opts).items():
        env.setdefault(var, val)  # an explicit variable wins
    env.setdefault("DATA_DIR", "/data")
    env.setdefault("LISTEN_PORT", "8080")  # metrics + probes only (see METRICS_ONLY)
    env.setdefault("METRICS_ONLY", "true")
    env.setdefault("INGRESS_PORT", INGRESS_PORT)
    _note(logging.INFO, "running as a Home Assistant add-on (%d options)", len(opts))
    if not env.get("MQTT_HOST"):
        svc = supervisor_mqtt(env)
        if svc is not None:
            for var, val in mqtt_to_env(svc).items():
                env.setdefault(var, val)
            _note(
                logging.INFO,
                "MQTT broker from the Supervisor: %s:%s",
                env["MQTT_HOST"],
                env.get("MQTT_PORT"),
            )
        else:
            _note(
                logging.WARNING,
                "no MQTT broker found, running without Home Assistant MQTT entities: %s",
                NO_BROKER_HINT,
            )
    env.pop("SUPERVISOR_TOKEN", None)  # nothing after start-up needs it
    return env, True


def drop_privileges(data_dir: str, uid: int = SERVICE_UID, gid: int = SERVICE_GID) -> bool:
    """When started as root (add-on images run as root: /data belongs to root), hand the data
    directory to the service user and continue as that user. Without the needed capabilities it
    keeps running as it is and says so. Returns True when it dropped."""
    if os.geteuid() != 0:
        return False
    try:
        _chown_tree(data_dir, uid, gid)
    except OSError as e:
        _note(logging.WARNING, "cannot hand %s to uid %d (%s)", data_dir, uid, type(e).__name__)
    try:
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
    except OSError as e:
        _note(
            logging.WARNING,
            "cannot drop root privileges (%s): continuing as root",
            type(e).__name__,
        )
        return False
    os.environ["HOME"] = "/nonexistent"
    _note(logging.INFO, "dropped root privileges to uid %d", uid)
    return True


def _chown_tree(path: str, uid: int, gid: int) -> None:
    def fix(p: str) -> None:
        st = os.lstat(p)
        if st.st_uid != uid or st.st_gid != gid:
            os.lchown(p, uid, gid)

    if not os.path.isdir(path):
        return
    fix(path)
    for root, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            fix(os.path.join(root, name))
