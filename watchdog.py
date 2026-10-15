"""Notices when Twitch changes something Droppa depends on, fixes what it can, and tells you.

Two ways of noticing:
  1. Breakage: Twitch rejects a request, sends data in a new layout, refuses the
     watch signal, or progress stops counting while we're "watching".
  2. Upstream: TwitchDropsMiner (an actively maintained miner that does the same
     thing) updates the values Droppa copies from it. Usually that means Twitch
     changed something and the fix is already out - Droppa applies it by itself.

Changes to *how* things work (not just values) need a new Droppa version.
"""
import hashlib
import json
import re
import shutil
import threading
import time
from datetime import datetime

from notify import notify
from twitch import HERE, OPS_PATH, NetworkError, http, load_ops

STATE_PATH = HERE / "watchdog_state.json"
ALERTS_PATH = HERE / "ALERTS.txt"
UPSTREAM = "https://raw.githubusercontent.com/DevilXD/TwitchDropsMiner/master/"
UPSTREAM_PAGE = "https://github.com/DevilXD/TwitchDropsMiner/commits/master"

STALL_MINUTES = 20        # watching this long with no progress → alert
WATCH_FAIL_LIMIT = 3      # watch signals rejected in a row → alert
REPEAT_ALERT_HOURS = 6    # don't repeat the same pop-up more often than this

NEW_VERSION_HINT = (
    "Droppa needs a new version. It installs it from GitHub by itself as soon as one is out. "
    "(If you build it: ask Claude to update Broseidons Twitch Droppa, then run publish.bat.)"
)


def fetch_upstream():
    """The Twitch-specific values TwitchDropsMiner currently uses, for our client type."""
    client_type = load_ops()["client"].get("type", "ANDROID_APP")
    _, _, constants = http("GET", UPSTREAM + "constants.py")
    _, _, channel = http("GET", UPSTREAM + "channel.py")

    hashes = dict(re.findall(r'GQLPersistedQuery\(\s*"([^"]+)",\s*"([0-9a-f]{64})"', constants))
    block = re.search(rf"{client_type} = ClientInfo\((.*?)\n    \)", constants, re.S)
    if not hashes or not block:
        raise ValueError("TwitchDropsMiner's constants.py layout changed")
    client_url, client_id = re.search(r'URL\("([^"]+)"\),\s*"([^"]+)"', block.group(1)).groups()
    user_agents = ["".join(parts) for parts in re.findall(r'\(\s*"([^"]*)"\s*"([^"]*)"\s*\)', block.group(1))]

    return {
        "hashes": hashes,
        "client_url": client_url,
        "client_id": client_id,
        "user_agents": user_agents,
        "watch_code": watch_code_fingerprint(channel),
    }


def watch_code_fingerprint(channel_py):
    """Fingerprint of TwitchDropsMiner's watch code. If it changes, *how* watching works
    changed, which needs a code change in Droppa rather than new values."""
    parts = []
    for name in ("get_stream_url", "send_watch"):
        match = re.search(rf"\n    (?:async )?def {name}\(.*?(?=\n    (?:@|async def|def )|\Z)", channel_py, re.S)
        parts.append(match.group(0) if match else f"<missing {name}>")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def compare(ops, upstream):
    """List of (kind, description). kind is 'values' (Droppa can fix it itself)
    or 'code' (Droppa needs a new version)."""
    changes = []
    for op in ops["gql"].values():
        new = upstream["hashes"].get(op["name"])
        if new is None:
            changes.append(("code", f"TwitchDropsMiner stopped using the '{op['name']}' request"))
        elif new != op["sha256"]:
            changes.append(("values", f"new ID for the '{op['name']}' request"))
    if upstream["client_id"] != ops["client"]["client_id"]:
        changes.append(("values", "new app client ID (you'll need to log in again)"))
    if upstream["user_agents"] and upstream["user_agents"] != ops["client"]["user_agents"]:
        changes.append(("values", "newer Twitch app version to pose as"))
    baseline = ops.get("watch_code_fingerprint")
    if baseline and upstream["watch_code"] != baseline:
        changes.append(("code", "the way watch time is reported changed"))
    return changes


def apply_values(upstream):
    """Copies the new values into ops.json (old file kept as ops.json.bak)."""
    ops = load_ops()
    shutil.copy(OPS_PATH, OPS_PATH.with_suffix(".json.bak"))
    for op in ops["gql"].values():
        if op["name"] in upstream["hashes"]:
            op["sha256"] = upstream["hashes"][op["name"]]
    ops["client"]["client_id"] = upstream["client_id"]
    ops["client"]["client_url"] = upstream["client_url"]
    if upstream["user_agents"]:
        ops["client"]["user_agents"] = upstream["user_agents"]
    if not ops.get("watch_code_fingerprint"):
        ops["watch_code_fingerprint"] = upstream["watch_code"]
    OPS_PATH.write_text(json.dumps(ops, indent=2), "utf-8")


class Watchdog:
    """Shared by all accounts: saved state, alerts, and the update check."""

    def __init__(self, log, check_every_hours, auto_apply):
        self.log = log
        self.check_every = check_every_hours * 3600
        self.auto_apply = auto_apply
        self.state = json.loads(STATE_PATH.read_text("utf-8")) if STATE_PATH.exists() else {}
        self.state.setdefault("alerts", {})
        self.strikes = {}
        self.lock = threading.RLock()
        self.generation = 0  # goes up each time new Twitch values are applied

    def _save(self):
        STATE_PATH.write_text(json.dumps(self.state, indent=2), "utf-8")

    def alert(self, key, message, hint=None):
        """Logs, writes ALERTS.txt, and pops up (at most every few hours per problem)."""
        full = f"{message} {hint or ''}".strip()
        self.log(f"!! {full}")
        with self.lock:
            with ALERTS_PATH.open("a", encoding="utf-8") as f:
                f.write(f"[{datetime.now():%Y-%m-%d %H:%M}] {full}\n")
            last = self.state["alerts"].get(key, 0)
            if time.time() - last >= REPEAT_ALERT_HOURS * 3600:
                notify("Droppa needs attention", full)
                self.state["alerts"][key] = time.time()
                self._save()

    def resolved(self, key):
        with self.lock:
            self.strikes.pop(key, None)
            if self.state["alerts"].pop(key, None) is not None:
                self._save()

    def strike(self, key, message, limit=3, hint=None):
        """For errors that might be temporary: only alert if it keeps happening."""
        with self.lock:
            self.strikes[key] = self.strikes.get(key, 0) + 1
            hit = self.strikes[key] >= limit
        if hit:
            self.alert(key, message, hint)

    def broken(self, key, message, seen_generation):
        """Twitch changed something. Returns True if Droppa fixed itself (caller should reload)."""
        with self.lock:
            if self.generation != seen_generation:
                return True  # another account already applied a fix
            if self.maybe_check_upstream(force=True):
                self.log(f"{message} Fixed automatically with values from TwitchDropsMiner.")
                return True
        if self.state.get("upstream_needs_code"):
            hint = NEW_VERSION_HINT
        else:
            hint = "No fix is out yet - Droppa will keep retrying and fix itself once one is."
        self.alert(key, message, hint)
        return False

    # ----- upstream check -----

    def maybe_check_upstream(self, force=False):
        """Compares with TwitchDropsMiner. Returns True if new values were applied."""
        with self.lock:
            if not force and time.time() - self.state.get("last_upstream_check", 0) < self.check_every:
                return False
            self.state["last_upstream_check"] = time.time()
            self._save()
            try:
                upstream = fetch_upstream()
                changes = compare(load_ops(), upstream)
            except (NetworkError, ValueError, AttributeError) as e:
                self.strike("upstream", f"Couldn't check for Twitch changes ({e}).",
                            hint=f"See {UPSTREAM_PAGE}")
                return False
            self.resolved("upstream")

            needs_code = [text for kind, text in changes if kind == "code"]
            values = [text for kind, text in changes if kind == "values"]
            self.state["upstream_needs_code"] = bool(needs_code)
            self._save()
            if needs_code:
                self.alert("update-code", f"Twitch changed how something works: {'; '.join(needs_code)}.",
                           NEW_VERSION_HINT)
            else:
                self.resolved("update-code")

            if not values:
                if not changes:
                    self.log("Update check: up to date.")
                return False
            if not self.auto_apply:
                self.alert("update-values", f"Twitch changed: {'; '.join(values)}.",
                           hint="Run Droppa with --sync to apply the fix.")
                return False
            apply_values(upstream)
            self.generation += 1
            self.log(f"Applied Twitch changes automatically: {'; '.join(values)}.")
            notify("Droppa updated itself", f"Twitch changed: {'; '.join(values)}. Already fixed.")
            return True


class AccountWatch:
    """One account's side of the watchdog: its own problem counters and stall tracking,
    reporting into the shared Watchdog. name=None means the only account (no labels)."""

    def __init__(self, shared, name=None):
        self.shared = shared
        self.key_prefix = f"{name}:" if name else ""
        self.label = f"[{name}] " if name else ""
        self.watch_failures = 0
        self.progress_marker = None
        self.progress_changed_at = time.time()

    @property
    def generation(self):
        return self.shared.generation

    def alert(self, key, message, hint=None):
        self.shared.alert(self.key_prefix + key, self.label + message, hint)

    def resolved(self, key):
        self.shared.resolved(self.key_prefix + key)

    def strike(self, key, message, limit=3, hint=None):
        self.shared.strike(self.key_prefix + key, self.label + message, limit, hint)

    def broken(self, key, message, seen_generation):
        return self.shared.broken(self.key_prefix + key, self.label + message, seen_generation)

    def maybe_check_upstream(self):
        return self.shared.maybe_check_upstream()

    def _code_hint(self):
        return NEW_VERSION_HINT if self.shared.state.get("upstream_needs_code") else None

    # ----- breakage signals from the main loop -----

    def watch_result(self, accepted):
        if accepted:
            self.watch_failures = 0
            self.resolved("watch-rejected")
            return
        self.watch_failures += 1
        if self.watch_failures >= WATCH_FAIL_LIMIT:
            self.alert("watch-rejected", "Twitch keeps rejecting Droppa's 'minute watched' signal.",
                       self._code_hint())

    def progress(self, marker):
        """Call each minute while watching with something that changes when progress moves."""
        if marker != self.progress_marker:
            self.progress_marker = marker
            self.progress_changed_at = time.time()
            self.resolved("stalled")
        elif time.time() - self.progress_changed_at >= STALL_MINUTES * 60:
            self.alert("stalled", f"Drop progress hasn't moved in {STALL_MINUTES} minutes of watching.",
                       self._code_hint())
            self.progress_changed_at = time.time()  # don't re-check every minute

    def stopped_watching(self):
        self.progress_marker = None
        self.progress_changed_at = time.time()
