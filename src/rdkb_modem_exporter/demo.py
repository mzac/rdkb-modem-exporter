"""``rdkb-modem-exporter demo``: the real UI, API and /metrics on synthetic data.

Nothing here talks to a modem. A seeded generator writes days of plausible history into a
temporary SQLite database (through the real :class:`Storage`, so every event, delta and
counter wrap goes through the production code) and then keeps adding a new reading every few
seconds. Used for the README screenshots and to try the UI without a modem. All values are
made up: documentation-range WAN address (203.0.113.0/24), no real identifiers.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import random
import tempfile
import threading
import time
from collections.abc import Mapping

from rdkb_modem_exporter.config import Config
from rdkb_modem_exporter.events import severity_of
from rdkb_modem_exporter.models import (
    DownstreamChannel,
    ModemInfo,
    PollResult,
    RegStep,
    Snapshot,
    UpstreamChannel,
)
from rdkb_modem_exporter.storage import Storage

log = logging.getLogger(__name__)

HISTORY_STEP = 300  # seconds between the generated historical polls
WRAP32 = 1 << 32
OFDM_IDS = (159, 160)


_STEPS = (
    ("hardware", "Initialize hardware"),
    ("downstream", "Acquire downstream channel"),
    ("ranging", "Upstream ranging"),
    ("dhcp", "DHCP bound"),
    ("tod", "Set time of day"),
    ("config", "Configuration file download"),
    ("registration", "Registration"),
)


def _demo_setup(lease_s: int | None, v6: bool = True) -> dict:
    """What the stats page would show, in documentation ranges only (RFC 5737 / 3849)."""
    wan = {
        "ipv4": "203.0.113.42",
        "gateway_v4": "203.0.113.1",
        "dns_v4": ["198.51.100.53", "198.51.100.54"],
        "ipv6": "2001:db8:100::42" if v6 else None,
        "gateway_v6": "fe80::1" if v6 else None,
        "delegated_prefix": "2001:db8:abcd::/56" if v6 else None,
        "dns_v6": ["2001:db8:53::53", "2001:db8:53::54"] if v6 else [],
        "link_local": "fe80::2a0:c9ff:fe00:42" if v6 else None,
        "dhcp_v4": {"state": "Enabled", "lease_remaining_s": lease_s},
        "dhcp_v6": {"state": "Enabled", "lease_remaining_s": None},
    }
    cm = {
        "ip": "192.0.2.42", "mask": "255.255.255.0", "gateway": "192.0.2.1", "tftp": None,
        "time_server": None, "lease_s": 5 * 86400 + 3600,
        "renew_s": 2 * 86400, "rebind_s": 4 * 86400,
    }  # fmt: skip
    return {"wan": wan, "cm": cm}


def _demo_conn(lease_s: int | None, router: bool) -> dict:
    out: dict = {"lan_clients": 6}
    if router:
        out["lan"] = {
            "ipv4": "10.0.0.1", "mask": "255.255.255.0", "dhcp_server": "Enabled",
            "dhcp_lease_s": 86400, "gateway_ll_v6": "fe80::1", "gateway_v6": "2001:db8:abcd::1",
            "delegated_prefix": "2001:db8:abcd::/64", "dns_v6": ["2001:db8:53::53"],
        }  # fmt: skip
    return out


def _registration(complete: int = 7) -> tuple[RegStep, ...]:
    return tuple(
        RegStep(k, label, "Complete" if i < complete else "In Progress", i < complete)
        for i, (k, label) in enumerate(_STEPS)
    )


class DemoModem:
    """A deterministic simulated gateway: ``step(ts)`` returns the poll at time ``ts``.

    Timeline (offsets from ``start``): a few correctable-error bursts on the high channels, one
    short uncorrectable spike, a single failed poll, and one outage with a modem reboot
    (4 polls without an answer, counters restart, one channel locks late).
    """

    SCENARIOS = ("ok", "degraded", "outage", "first-poll", "router", "unknown", "ingress")

    def __init__(self, start: float, days: float, seed: int = 7, scenario: str = "ok"):
        self.scenario = scenario
        self.rng = random.Random(seed)  # noqa: S311 - demo data, not security
        self.start = start
        self.end = start + days * 86400
        self.boot = start - 3 * 86400 - 17 * 3600 - 1234
        self.last_ts: float | None = None
        n = int(days * 86400 / HISTORY_STEP)
        self.bursts = {n * f // 100 for f in (14, 37, 55, 81)}  # indexes of burst polls
        self.spike = n * 68 // 100
        self.single_fail = n * 24 // 100
        self.outage = range(n * 46 // 100, n * 46 // 100 + 4)
        self.reboot_index = self.outage.stop
        self._n_total = n
        self._burst_left = 0
        self.counters = {
            cid: [int(self.rng.uniform(0.2, 1.0) * WRAP32), self.rng.randint(1000, 90000), 0]
            for cid in self._ds_ids()
        }  # unerrored, corrected, uncorrectable
        self._late_lock = 0

    def _scenario(self, info, ds, us):
        """Live readings of the non-default scenarios (the generated history stays the same)."""
        rep = dataclasses.replace
        sc = self.scenario
        if sc == "degraded":
            for i, c in enumerate(ds):
                if c.channel_id == 14:
                    ds[i] = rep(c, power_dbmv=-11.2)
                if c.channel_id in (3, 4):
                    ds[i] = rep(c, snr_db=31.6)
            us[2] = rep(us[2], power_dbmv=52.8)
        elif sc == "router":
            info = rep(
                info,
                bridge_mode=False,
                dhcp_lease_remaining_s=None,
                network=_demo_setup(None),
            )
        elif sc == "unknown":
            info = ModemInfo(
                internet_status=info.internet_status,
                internet_up=info.internet_up,
                uptime_text=info.uptime_text,
                uptime_seconds=info.uptime_seconds,
            )
            ds = [rep(c, kind="unknown", modulation="") for c in ds]
            us = [rep(c, kind="unknown", modulation="") for c in us]
        return info, ds, us

    @staticmethod
    def _ds_ids():
        return list(range(1, 17)) + list(OFDM_IDS)

    def index_of(self, ts: float) -> int:
        return int((ts - self.start) // HISTORY_STEP)

    def _drift(self, ts: float, amp: float, phase_h: float = 16.0) -> float:
        hour = (ts % 86400) / 3600
        return amp * math.sin(2 * math.pi * (hour - phase_h) / 24)

    def step(self, ts: float, dt: float = HISTORY_STEP) -> PollResult:
        idx = self.index_of(ts)
        history = ts < self.end
        if history and idx in self.outage:
            self.last_ts = ts
            return PollResult(ts, False, "timeout", "modem not answering", 30.0)
        if history and idx == self.single_fail:
            self.last_ts = ts
            return PollResult(ts, False, "timeout", "read timed out", 30.0)
        rebooted = history and idx == self.reboot_index
        if rebooted:
            self.boot = ts - 95
            for cid in self.counters:
                self.counters[cid] = [self.rng.randint(0, 5000), 0, 0]
            self._late_lock = 2
        scale = dt / HISTORY_STEP
        burst = history and idx in self.bursts
        spike = history and idx == self.spike
        # LTE-style ingress on the 627-669 MHz channels, for the last two hours of the timeline
        ingress = self.scenario == "ingress" and ts >= self.end - 7200
        rng = self.rng
        ds = []
        for i, cid in enumerate(self._ds_ids()):
            ofdm = cid in OFDM_IDS
            c = self.counters[cid]
            c[0] = (c[0] + int(scale * rng.uniform(5.8e6, 6.4e6) * (2.2 if ofdm else 1))) % WRAP32
            c[1] += int(scale * rng.choice((0, 0, 1, 3, 8, 21))) * (4 if ofdm else 1)
            if burst and (cid > 11 or ofdm):
                c[1] += int(rng.uniform(40_000, 160_000))
            if ingress and cid > 8 and cid not in OFDM_IDS:
                c[2] += int(scale * rng.randint(500, 2000))
                c[1] += int(scale * rng.randint(20_000, 60_000))
            if spike and cid in (14, 15, 160):
                c[2] += rng.randint(90, 260)
                c[1] += rng.randint(20_000, 50_000)
            elif rng.random() < 0.01:
                c[2] += 1
            tilt = i if not ofdm else 8
            locked = not (self._late_lock and cid == 16)
            ds.append(
                DownstreamChannel(
                    channel_id=cid,
                    index=i,
                    locked=locked,
                    lock_status="Locked" if locked else "Not locked",
                    frequency_hz=(300_000_000 + 96_000_000 * (cid - 159))
                    if ofdm
                    else 555_000_000 + 6_000_000 * (cid - 1) + (24_000_000 if cid > 8 else 0),
                    snr_db=round(
                        (40.4 if ofdm else 38.6 - 0.18 * tilt)
                        + self._drift(ts, 0.25)
                        + rng.gauss(0, 0.12)
                        - (1.6 if burst and (cid > 11 or ofdm) else 0)
                        - (6.4 + 0.3 * (cid % 3) if ingress and cid > 8 and not ofdm else 0),
                        1,
                    ),
                    power_dbmv=round(
                        (0.5 if ofdm else 1.2 - 0.17 * tilt)
                        + self._drift(ts, 0.3, 14)
                        + rng.gauss(0, 0.06),
                        1,
                    ),
                    modulation="OFDM" if ofdm else "256QAM",
                    kind="ofdm" if ofdm else "sc-qam",
                    unerrored=c[0],
                    corrected=c[1],
                    uncorrectable=c[2],
                )
            )
        self._late_lock = max(0, self._late_lock - 1)
        us = []
        for i, cid in enumerate((1, 2, 3, 4)):
            ofdma = cid == 4
            us.append(
                UpstreamChannel(
                    channel_id=cid,
                    index=i,
                    locked=True,
                    lock_status="Locked",
                    frequency_hz=(18_000_000, 24_400_000, 30_800_000, 37_200_000)[i],
                    symbol_rate=5_120_000 if not ofdma else None,
                    power_dbmv=round(
                        (43.2, 44.8, 45.5, 41.6 if ofdma else 0)[i]
                        + self._drift(ts, 0.35, 15)
                        + rng.gauss(0, 0.08),
                        1,
                    ),
                    modulation="OFDMA" if ofdma else "64QAM",
                    channel_type="OFDMA" if ofdma else "ATDMA",
                    kind="ofdma" if ofdma else "sc-qam",
                )
            )
        up = int(ts - self.boot)
        info = ModemInfo(
            internet_status="Active",
            internet_up=True,
            uptime_text=f"{up // 86400} days {up % 86400 // 3600}h: {up % 3600 // 60}m: {up % 60}s",
            uptime_seconds=up,
            wan_ipv4="203.0.113.42",
            model="CGM4331COM",
            firmware="Prod_24.2_PD",
            vendor="Technicolor",
            product_type="XB7",
            registration=_registration(complete=4 if rebooted else 7),
            primary_downstream=1,
            dhcp_lease_remaining_s=int((self.boot + 6 * 86400 - ts) % (2 * 86400 + 3600) + 600),
            bridge_mode=True,
            local_time=ts - 5 * 3600,
        )
        info = dataclasses.replace(info, network=_demo_setup(info.dhcp_lease_remaining_s))
        if not history:
            info, ds, us = self._scenario(info, ds, us)
        snap = Snapshot(ts, info, tuple(ds), tuple(us))
        dur = round(rng.uniform(3.6, 5.4) + (3 if burst else 0), 2)
        self.last_ts = ts
        return PollResult(ts, True, "", "", dur, True, snap)


def backfill(storage: Storage, modem: DemoModem) -> PollResult | None:
    """Write the history from modem.start up to its end; returns the last result."""
    last = None
    ts = modem.start
    while ts < modem.end:
        last = modem.step(ts)
        storage.record(last)
        ts += HISTORY_STEP
    return last


class _NullClient:
    """Stands in for ModemClient: the demo never opens a connection to anything."""

    login_results = {"success": 1, "rejected": 0, "error": 0}

    def logout(self, timeout: float = 0) -> None:
        pass

    def close(self) -> None:
        pass

    def has_session(self) -> bool:
        return True


def run_demo(
    environ: Mapping[str, str],
    *,
    port: int = 8080,
    addr: str = "127.0.0.1",
    days: float = 10,
    interval: float = 30,
    data_dir: str | None = None,
    seed: int = 7,
    scenario: str = "ok",
    ingress_port: int = 0,
    ready: threading.Event | None = None,
    stop: threading.Event | None = None,
) -> int:
    from rdkb_modem_exporter.app import App

    own_dir = None
    if data_dir is None:
        own_dir = tempfile.TemporaryDirectory(prefix="rdkb-demo-")
        data_dir = own_dir.name
    env = {k: v for k, v in environ.items() if k.startswith("WEB_")}
    env.update(
        MODEM_PASSWORD="demo",  # noqa: S106 - placeholder, never sent anywhere
        DATA_DIR=data_dir,
        LISTEN_ADDR=addr,
        LISTEN_PORT=str(port),
        INGRESS_PORT=str(ingress_port),
        INGRESS_ALLOWED="127.0.0.1",  # a test proxy on this machine stands in for the Supervisor
        RETENTION_DAYS=str(max(30, int(days) + 1)),
        STALE_AFTER=str(max(600, int(interval * 4))),
        LOG_LEVEL="WARNING",
    )
    cfg = Config.from_env(env)
    now = time.time()
    start = (now - days * 86400) // HISTORY_STEP * HISTORY_STEP
    modem = DemoModem(start, days, seed, scenario)
    modem.end = start + (now - start) // HISTORY_STEP * HISTORY_STEP  # history ends "now"
    seed_store = Storage(data_dir, retention_days=cfg.retention_days, db_max_mb=cfg.db_max_mb)
    seed_store.open()
    last = None if scenario == "first-poll" else backfill(seed_store, modem)
    seed_store.close()

    app = App(cfg, client=_NullClient(), run_poller=False)
    app.start()
    state = app.state
    state.set_poller_alive(True)
    # the poller's counters, so the "Poller" card and metrics look lived-in
    for page, secs in (("login", 1.9), ("stats", 4.4), ("logout", 0.6)):
        state.observe_request(page, secs)
    state.set_logins(_NullClient.login_results)
    if last is not None and last.ok:
        state.update(last)
    state.set_extended(
        {
            "hardware": {
                "memory": {
                    "dram_total": 1024**3,
                    "dram_used": 610 * 1024**2,
                    "flash_total": 256 * 1024**2,
                }
            },
            "lan": {
                "ports": [
                    {"port": 1, "up": True, "speed_bps": 10**9},
                    {"port": 2, "up": False, "speed_bps": None},
                    {"port": 3, "up": False, "speed_bps": None},
                    {"port": 4, "up": True, "speed_bps": 2_500_000_000},
                ]
            },
            "connection_status": _demo_conn(None, scenario == "router"),
        },
        {
            n: {"ok": True, "error": "", "last_success": time.time(), "last_attempt": time.time()}
            for n in ("hardware", "lan", "connection_status")
        },
    )
    stop = stop or threading.Event()
    if scenario == "outage":  # the modem has not answered for a few polls already
        for back in (3, 2):
            state.update(
                PollResult(now - back * interval * 2, False, "timeout", "modem not answering", 30.0)
            )

    def live() -> None:
        while not stop.is_set():
            ts = time.time()
            if scenario == "first-poll":
                state.beat()
                stop.wait(interval)
                continue
            res = modem.step(ts, dt=interval)
            if scenario == "outage":
                res = PollResult(ts, False, "timeout", "modem not answering", 30.0)
            events = app.storage.record(res)
            state.update(res)
            state.add_events([(k, severity_of(k, d)) for k, d in events])
            state.set_schedule(ts + interval, None)
            state.set_db(True, 0, app.storage.db_info()["size_bytes"])
            state.beat()
            stop.wait(interval)

    t = threading.Thread(target=live, name="demo-live", daemon=True)
    t.start()
    print(
        f"DEMO MODE: synthetic data, no modem is contacted.\n"
        f"Open http://{addr}:{app.port}/  (history {days:g} days, new reading every "
        f"{interval:g} s; Ctrl-C to stop)",
        flush=True,
    )
    if ready is not None:
        ready.set()
    try:
        stop.wait()
    except KeyboardInterrupt:
        pass
    stop.set()
    app.stop()
    if own_dir is not None:
        own_dir.cleanup()
    return 0
