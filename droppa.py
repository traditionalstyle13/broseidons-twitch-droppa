"""Broseidons Twitch Droppa - earns Twitch drops without playing any video.

    Droppa.exe / python droppa.py     open the Droppa window and farm on every account
    --console                         no window: run in the console, games from settings.json
    --add-account                     log in another Twitch account (console)
    --sync                            apply Twitch changes published by TwitchDropsMiner now
    --check                           just check whether Droppa is up to date
    --diagnose                        show what Twitch's drops list returns (for troubleshooting)
    --kick-diagnose                   show what Kick's drops progress returns (for troubleshooting)
"""
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta

import facepunch
import kick as kk
import updater
import watchdog as wd
from notify import notify
from twitch import (
    ACCOUNTS_DIR, HERE, OLD_AUTH_PATH, AuthError, GQLError, NetworkError, Twitch, TwitchChanged,
    WrongAccount, account_path, build_campaign, game_name, load_ops, parsing, utcnow,
)

SETTINGS_PATH = HERE / "settings.json"
LOG_PATH = HERE / "droppa.log"
DEFAULT_SETTINGS = {
    "_help": (
        "Pick games in the Droppa window - this file is saved for you. "
        "games: which games to farm (as named on Twitch). all_games: farm every game that has drops. "
        "extra_streamers: Twitch names of streamers with their own drops, only needed when Twitch "
        "hides its campaign list. auto_apply_twitch_fixes: let Droppa update itself when Twitch "
        "changes request IDs. auto_update: install new Droppa versions from GitHub by itself. "
        "kick_games / kick_all_games: the same as games / all_games, for Kick."
    ),
    "games": [],
    "all_games": False,
    "kick_games": [],
    "kick_all_games": False,
    "extra_streamers": [],
    "check_for_updates_every_hours": 12,
    "auto_apply_twitch_fixes": True,
    "auto_update": True,
}

WATCH_INTERVAL = 20              # seconds between "watching" signals
REFRESH_EVERY = 10 * 60          # re-read campaigns & progress from Twitch
REPICK_EVERY = 5 * 60            # re-check which channel is best
IDLE_SLEEP = 10 * 60             # nothing to farm: wait this long
CATALOG_RETRY = 60 * 60          # Twitch hid its campaign list: try it again this often
PROBE_MINUTES = 3                # watch an unidentified listed streamer this long to learn their campaign
PROBE_RETRY = 60 * 60            # don't re-check the same streamer more often than this
STREAMER_CAMPAIGN_MAX_CHANNELS = 3   # offered by this few listed streamers only = a streamer-specific drop
ACL_LOOKUP_MAX = 100             # channels checked per streamer-limited campaign
NEW_ACCOUNT_SCAN = 30            # how often to look for accounts added while running
SINGLE_INSTANCE_PORT = 47823     # held while Droppa runs, so a second copy can't farm the same accounts

BANNER = r"""
    ____                      _     __               ______         _ __       __
   / __ )_________  ________ (_)___/ /___  ____  _____/_  __/      __(_) /______/ /_
  / __  / ___/ __ \/ ___/ _ \/ / __  / __ \/ __ \/ ___// / | | /| / / / __/ ___/ __ \
 / /_/ / /  / /_/ (__  )  __/ / /_/ / /_/ / / / (__  )/ /  | |/ |/ / / /_/ /__/ / / /
/_____/_/   \____/____/\___/_/\__,_/\____/_/ /_/____//_/   |__/|__/_/\__/\___/_/ /_/
                         ____
                        / __ \_________  ____  ____  ____ _
                       / / / / ___/ __ \/ __ \/ __ \/ __ `/
                      / /_/ / /  / /_/ / /_/ / /_/ / /_/ /
                     /_____/_/   \____/ .___/ .___/\__,_/
                                     /_/   /_/
"""

TRIDENT = r"""
          /\        /\        /\
         /  \      /  \      /  \
        /_  _\    /_  _\    /_  _\
          ||        ||        ||
          ||        ||        ||
           \\       ||       //
            \\______||______//
             `------||------'
                   [==]
                    ||
                    ||
                    ||
                   [==]
                    ||
       ~^~^~^~^~^~^~||~^~^~^~^~^~^~
     ~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~
"""


def print_banner():
    """Gold trident rising from blue water, then the title."""
    color = CONSOLE.fancy
    gold, sea, title, reset = (
        ("\033[93m", "\033[94m", "\033[96m", "\033[0m") if color else ("", "", "", "")
    )
    for line in TRIDENT.strip("\n").splitlines():
        line = " " * 24 + line
        if "~" in line:
            line = sea + line.replace("||", f"{gold}||{sea}")
        else:
            line = gold + line
        _write(line + reset + "\n")
    _write(title + BANNER + reset + "\n")


# ---------- console output: log lines scroll, one progress line per account stays at the bottom ----------

SPINNER = "|/-\\"


def _write(text):
    if sys.stdout is None:  # the windowed .exe has no console
        return
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:  # console without Unicode: draw the bar with plain characters
        plain = text.translate(str.maketrans({"█": "#", "░": "-", "·": "-", "…": "~"}))
        sys.stdout.write(plain.encode("ascii", "replace").decode())
    sys.stdout.flush()


def _fit(text):
    width = shutil.get_terminal_size((100, 20)).columns - 1
    return text if len(text) <= width else text[:width - 1] + "…"


class Console:
    """Keeps each account's status line pinned under the scrolling log, spinner turning.

    The Droppa window (gui.py) offers the same methods; UI is whichever one is in use."""

    def __init__(self):
        self.lock = threading.RLock()
        self.lines = {}   # account -> status text or None (insertion order = display order)
        self.drawn = 0    # status lines currently on screen
        self.spin = 0
        self.fancy = bool(sys.stdout) and sys.stdout.isatty()
        if self.fancy and sys.platform == "win32":
            os.system("")  # switches on colour / cursor control in the classic Windows console

    def start(self):
        threading.Thread(target=self._spin, daemon=True, name="console").start()

    def _spin(self):
        while True:
            time.sleep(0.5)
            with self.lock:
                self.spin += 1
                _write(self._erase() + self._draw())

    def _erase(self):
        """Escape codes that wipe the status lines, leaving the cursor where the first one was."""
        if not self.drawn:
            return ""
        up = "\033[1A" * (self.drawn - 1)
        self.drawn = 0
        return "\r" + up + "\033[J"

    def _draw(self):
        if not self.fancy:
            return ""
        many = len(self.lines) > 1
        texts = [f"{name} · {text}" if many else text for name, text in self.lines.items() if text]
        self.drawn = len(texts)
        spinner = SPINNER[self.spin % len(SPINNER)]
        return "\n".join(_fit(f"{spinner} {text}") for text in texts)

    def add(self, account):
        with self.lock:
            self.lines.setdefault(account, None)

    def status(self, account, text):
        with self.lock:
            if self.lines.get(account) != text:
                self.lines[account] = text
                _write(self._erase() + self._draw())

    def print(self, line):
        with self.lock:
            _write(self._erase() + line + "\n" + self._draw())

    def progress(self, account, channel, game, rewards, minutes, required, eta):
        self.status(account, f"{channel} · {rewards}  [{progress_bar(minutes, required)}] "
                             f"{minutes}/{required} min · {eta}")

    def login_code(self, account, code, url):
        pass  # the code is already in the log

    def login_done(self):
        pass

    def update_status(self, release, text, can_install):
        pass  # the log says it


CONSOLE = Console()
UI = CONSOLE
_log_lock = threading.Lock()


def eta_text(minutes, required):
    left = required - minutes
    if left <= 0:
        return "done - claiming..."
    done_at = (datetime.now() + timedelta(minutes=left)).strftime("%H:%M")
    return f"{left} min left (done ~{done_at})"


def progress_bar(current, required, width=25):
    filled = round(width * min(current, required) / required) if required else width
    return "█" * filled + "░" * (width - filled)


def log(message, console=True):
    line = f"[{datetime.now():%H:%M:%S}] {message}"
    if console:
        UI.print(line)
    with _log_lock:
        try:
            if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2_000_000:
                LOG_PATH.unlink()
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d} {line}\n")
        except OSError:
            pass


# ---------- settings: shared by every account, changed from the window ----------

class Settings:
    def __init__(self):
        self.lock = threading.RLock()
        if not SETTINGS_PATH.exists():
            SETTINGS_PATH.write_text(json.dumps(DEFAULT_SETTINGS, indent=2), "utf-8")
        try:
            saved = json.loads(SETTINGS_PATH.read_text("utf-8"))
        except ValueError:
            log("settings.json was broken - starting from the default settings.")
            saved = {}
        self.data = {**DEFAULT_SETTINGS, **saved}

    def __getitem__(self, key):
        with self.lock:
            return self.data[key]

    def get(self, key, default=None):
        with self.lock:
            return self.data.get(key, default)

    def update(self, **changes):
        with self.lock:
            self.data.update(changes)
            try:
                SETTINGS_PATH.write_text(json.dumps(self.data, indent=2), "utf-8")
            except OSError as e:
                log(f"Couldn't save settings.json ({e}).")

    def wanted(self, game, prefix=""):
        """prefix "kick_" asks about the games picked on the Kick tab."""
        with self.lock:
            return (self.data[prefix + "all_games"]
                    or game.lower() in {g.lower() for g in self.data[prefix + "games"]})

    def describe(self, prefix=""):
        with self.lock:
            if self.data[prefix + "all_games"]:
                return "every game with drops"
            return ", ".join(self.data[prefix + "games"]) or "nothing yet - pick some games"


def slugify(name):
    slug = re.sub(r"'", "", name.lower())
    return re.sub(r"-{2,}", "-", re.sub(r"\W+", "-", slug).strip("-"))


# ---------- what every account knows about campaigns, for the window ----------

class Board:
    def __init__(self):
        self.lock = threading.Lock()
        self.campaigns = {}   # account -> its campaigns (every game, or only picked ones if not complete)
        self.complete = {}    # account -> True if Twitch gave the full campaign list
        self.version = 0      # goes up on every change, so the window knows to redraw

    def publish(self, account, campaigns, complete):
        with self.lock:
            self.campaigns[account] = campaigns
            self.complete[account] = complete
            self.version += 1

    def touch(self):
        """A campaign's progress changed in place."""
        with self.lock:
            self.version += 1

    def snapshot(self):
        with self.lock:
            return dict(self.campaigns), all(self.complete.values()) if self.complete else True


BOARD = Board()
KICK_BOARD = Board()
PAUSED = threading.Event()


# ---------- campaign rules ----------

def drop_earnable(campaign, drop, now):
    if drop["claimed"] or drop["required"] <= 0 or drop["current"] >= drop["required"]:
        return False
    if not drop["starts"] <= now < drop["ends"]:
        return False
    claimed = {d["id"] for d in campaign["drops"] if d["claimed"]}
    return all(p in claimed for p in drop["preconditions"])


def campaign_earnable(campaign, now):
    return (
        campaign["linked"]
        and campaign["status"] not in ("EXPIRED", "UPCOMING")
        and campaign["starts"] <= now < campaign["ends"]
        # Rewards not described yet: watching a drops stream reveals them.
        and (campaign.get("details_missing") or any(drop_earnable(campaign, d, now) for d in campaign["drops"]))
    )


def minutes_left(campaign, now):
    return min(
        (d["required"] - d["current"] for d in campaign["drops"] if drop_earnable(campaign, d, now)),
        default=10**9,
    )


def next_drop(campaign, now):
    earnable = [d for d in campaign["drops"] if drop_earnable(campaign, d, now)]
    return min(earnable, key=lambda d: d["required"] - d["current"]) if earnable else None


# ---------- the farmer ----------

_login_lock = threading.Lock()  # one login code on screen at a time
RUNNING = []                    # every account's Droppa


def wake_all():
    """Games were picked or Droppa was paused/resumed: every account re-checks now."""
    for droppa in list(RUNNING) + list(KICK_RUNNING):
        droppa.next_refresh = droppa.next_pick = 0
        droppa.wake.set()


class Droppa:
    """Farms drops for one Twitch account."""

    def __init__(self, settings, auth_path, watchdog):
        self.settings = settings
        self.auth_path = auth_path
        self.account = auth_path.stem
        self.twitch = Twitch(auth_path)
        self.watchdog = wd.AccountWatch(watchdog, self.account)
        self.ops_generation = watchdog.generation
        self.campaigns = []         # campaigns of the games you picked
        self.live_listed = {}       # login -> stream, for live streamers from Facepunch / extra_streamers
        self.probed = {}            # login -> when we last watched them to identify their campaign
        self.stream = None          # what we're watching
        self.campaign_id = None     # which campaign we picked it for
        self.kind = None            # "skin" (streamer-specific), "probe", or "general"
        self.next_refresh = 0.0
        self.next_pick = 0.0
        self.catalog_retry_at = 0.0  # when to try Twitch's full campaign list again, if it's hidden
        self.link_warned = set()
        self.idle_logged = False
        self.last_summary = None
        self.last_catalog = None
        self.wake = threading.Event()
        UI.add(self.account)

    @property
    def label(self):
        return f"[{self.account}] " if len(RUNNING) > 1 else ""

    def log(self, message, console=True):
        log(self.label + message, console)

    def notify(self, title, body):
        notify(title, self.label + body)

    def set_status(self, text):
        UI.status(self.account, text)

    def set_progress(self, game, rewards, minutes, required):
        UI.progress(self.account, self.stream["name"], game, rewards, minutes, required,
                    eta_text(minutes, required))

    def wanted(self, game):
        return self.settings.wanted(game)

    def nap(self, seconds):
        """Sleeps, but wakes early when games are picked or Droppa is paused."""
        woke = self.wake.wait(seconds)
        self.wake.clear()
        return woke

    def stop_watching(self):
        self.stream = self.campaign_id = self.kind = None
        self.set_status(None)
        self.watchdog.stopped_watching()

    # ----- login -----

    def login(self):
        """Logs in, retrying until it works. Only asks for a code if the saved login stopped working."""
        def show_code(code, url):
            log(f"Log in as {self.account}: go to {url} and enter the code  {code}"
                "   (that page must be logged in as this account - a private window helps)")
            notify("Log in to Twitch", f"Log in as {self.account} and enter code {code} at twitch.tv/activate")
            UI.login_code(self.account, code, url)
            webbrowser.open(url)

        while True:
            try:
                with _login_lock:
                    try:
                        self.twitch.ensure_login(show_code, expected_login=self.account)
                    finally:
                        UI.login_done()
                break
            except WrongAccount as e:
                self.log(f"{e} Try again, logged in to Twitch as {self.account}.")
            except AuthError as e:
                self.log(f"Couldn't log in ({e}). Retrying in a minute.")
                time.sleep(60)
            except NetworkError as e:
                self.log(f"Can't reach Twitch to log in ({e}). Retrying in a minute.")
                time.sleep(60)
            except TwitchChanged as e:
                if not self.watchdog.broken(e.key, str(e), self.ops_generation):
                    time.sleep(IDLE_SLEEP)
                self.ops_generation = self.watchdog.generation
                self.twitch = Twitch(self.auth_path)
        self.log(f"Logged in as {self.twitch.login}.")

    def reload_twitch(self):
        """After Droppa updated its Twitch values: reconnect with them."""
        self.ops_generation = self.watchdog.generation
        self.twitch = Twitch(self.auth_path)
        self.login()
        self.next_refresh = self.next_pick = 0

    # ----- campaigns -----

    def refresh(self):
        campaigns = None
        if time.time() >= self.catalog_retry_at:
            try:
                campaigns, _ = self.twitch.all_campaigns()
                if self.catalog_retry_at:
                    self.log("Twitch shows its full drops list again.")
                self.catalog_retry_at = 0.0
            except (TwitchChanged, GQLError) as e:
                if not self.catalog_retry_at:
                    self.log(f"Twitch is hiding its full drops list ({e}). Finding drops through the "
                             "games you picked instead - other games won't show until it's back.")
                self.catalog_retry_at = time.time() + CATALOG_RETRY
        if campaigns is not None:
            stats = self.twitch.catalog_stats
            games = len({c["game"] for c in campaigns})
            if stats["source"] == "catalog":
                text = (f"Found {stats['listed']} drop campaign(s) for {games} game(s) in the public drops "
                        "list (Twitch hides its own list from apps)")
            else:
                text = f"Twitch lists {stats['listed']} drop campaign(s) for {games} game(s)"
            if stats["detailed"] < stats["listed"]:
                text += (f"; it only described the rewards of {stats['detailed']} - the rest show up "
                         "once Droppa watches them")
            if text != self.last_catalog:
                self.last_catalog = text
                self.log(text + ".")
            self.live_listed = {}
            BOARD.publish(self.account, campaigns, complete=True)
            self.campaigns = [c for c in campaigns if self.wanted(c["game"])]
        else:
            self.campaigns = self.discover()
            BOARD.publish(self.account, self.campaigns, complete=False)

        now = utcnow()
        for c in self.campaigns:
            if not c["linked"] and c["id"] not in self.link_warned and c["starts"] <= now < c["ends"]:
                self.link_warned.add(c["id"])
                self.log(f"Your account isn't linked for '{c['name']}': {c['link_url']}")
                self.notify("Link your game account", f"'{c['name']}' needs your account linked: {c['link_url']}")
        farmable = [c for c in self.campaigns if campaign_earnable(c, now)]
        summary = "; ".join(
            f"{c['name']} ({'streamer: ' + ', '.join(ch['name'] for ch in c['acl'][:5]) if c['acl'] else 'general'})"
            for c in farmable
        )
        if farmable and summary != self.last_summary:
            self.idle_logged = False
            self.log(f"{len(farmable)} campaign(s) to farm: {summary}")
        self.last_summary = summary
        self.claim_ready()

    def listed_streamers(self):
        """Streamers named on drop pages: Facepunch's for Rust, plus your extra_streamers."""
        logins = [s.lower() for s in self.settings.get("extra_streamers", [])]
        if self.wanted("Rust"):
            try:
                logins += facepunch.skin_streamers()
                self.watchdog.resolved("facepunch")
            except (facepunch.FacepunchError, NetworkError) as e:
                self.watchdog.strike(
                    "facepunch", f"Couldn't read Facepunch's drops page ({e}).",
                    hint="Droppa still farms, but may miss streamer-specific skins.",
                )
        return list(dict.fromkeys(logins))

    def discover(self):
        """Without Twitch's full list: ask live channels of the picked games what they offer."""
        started, claimed = self.twitch.inventory()
        campaigns = {c["id"]: c for c in started if self.wanted(c["game"])}
        linked = {c["game_id"]: c["linked"] for c in campaigns.values()}

        # Live channels to ask "which drops do you offer?"
        candidates = {}
        self.live_listed = {}
        for login, s in self.twitch.get_streams(self.listed_streamers()).items():
            if s and self.wanted(s["game_name"]):
                self.live_listed[login] = s
                candidates[s["channel_id"]] = s
        for game in self.settings["games"]:
            for s in self.twitch.drops_streams(slugify(game)):
                candidates.setdefault(s["channel_id"], s)

        seen_on = {}
        for channel_id, raws in self.twitch.available_campaigns(candidates).items():
            for raw in raws:
                if not raw.get("game") or not raw.get("timeBasedDrops"):
                    continue
                if not self.wanted(game_name(raw["game"])):
                    continue
                seen_on.setdefault(raw["id"], []).append(candidates[channel_id])
                if raw["id"] not in campaigns:
                    with parsing("DropsHighlightService_AvailableDrops"):
                        campaigns[raw["id"]] = build_campaign(
                            raw, claimed, linked_default=linked.get(str(raw["game"]["id"]), True)
                        )

        # A campaign offered only by one or two listed streamers is their own drop.
        listed_ids = {s["channel_id"] for s in self.live_listed.values()}
        for c in campaigns.values():
            seen = seen_on.get(c["id"], [])
            c["offered_on"] = seen
            if (not c["acl"] and 0 < len(seen) <= STREAMER_CAMPAIGN_MAX_CHANNELS
                    and all(s["channel_id"] in listed_ids for s in seen)):
                c["acl"] = [{"login": s["login"], "name": s["name"]} for s in seen]
        return list(campaigns.values())

    def claim_ready(self):
        now = utcnow()
        for c in self.campaigns:
            for d in c["drops"]:
                if d["claimed"] or d["required"] <= 0 or d["current"] < d["required"]:
                    continue
                if now > c["ends"] + timedelta(hours=24):
                    continue
                instance = d["instance_id"] or f"{self.twitch.user_id}#{c['id']}#{d['id']}"
                if self.twitch.claim(instance):
                    d["claimed"] = True
                    BOARD.touch()
                    self.log(f"CLAIMED: {d['rewards']} ({c['game']})")
                    self.notify("Drop claimed!", f"{d['rewards']} ({c['game']})")
                else:
                    self.log(f"{d['rewards']} is done but Twitch isn't ready to hand it out yet; retrying soon.")
                    self.next_refresh = min(self.next_refresh, time.time() + 120)

    # ----- choosing a channel -----

    def best_option(self):
        """(stream, campaign, kind) to watch, or None. Order: streamer-specific drops,
        then identifying unknown listed streamers, then general drops."""
        now = utcnow()
        earnable = sorted(
            (c for c in self.campaigns if campaign_earnable(c, now)), key=lambda c: minutes_left(c, now)
        )
        streamer_campaigns = [c for c in earnable if c["acl"]]
        if streamer_campaigns:
            streams = self.twitch.get_streams(
                ch["login"] for c in streamer_campaigns for ch in c["acl"][:ACL_LOOKUP_MAX]
            )
            for c in streamer_campaigns:
                for ch in c["acl"][:ACL_LOOKUP_MAX]:
                    s = streams.get(ch["login"])
                    if s and s["game_id"] == c["game_id"]:
                        return s, c, "skin"

        # Twitch doesn't always say which campaign a streamer runs until you've watched
        # them once. Those minutes still count toward any general drops.
        identified = {ch["login"] for c in self.campaigns for ch in c["acl"]}
        for login, s in self.live_listed.items():
            if login not in identified and time.time() - self.probed.get(login, 0) > PROBE_RETRY:
                return s, None, "probe"

        for c in earnable:
            if c["acl"]:
                continue
            # Channels Twitch said offer this campaign, else any drops-enabled stream of the game.
            if c.get("offered_on"):
                return c["offered_on"][0], c, "general"
            for s in self.twitch.drops_streams(c["slug"] or slugify(c["game"])):
                if s["game_id"] == c["game_id"]:
                    return s, c, "general"
        return None

    def current_still_good(self):
        if self.stream is None or self.kind == "probe":
            return False
        campaign = next((c for c in self.campaigns if c["id"] == self.campaign_id), None)
        if campaign is None or not campaign_earnable(campaign, utcnow()):
            return False
        live = self.twitch.get_streams([self.stream["login"]]).get(self.stream["login"])
        if live is None or live["game_id"] != campaign["game_id"]:
            return False
        self.stream = live  # broadcast ID changes if they restarted the stream
        return True

    def pick(self):
        keep = self.current_still_good()
        if keep and self.kind == "skin":
            return
        best = self.best_option()
        if keep and (best is None or best[2] == "general"):
            return  # current general stream is fine
        if best is None:
            if self.stream:
                self.log("Nothing left to farm on any live channel right now.")
            self.stop_watching()
            return

        stream, campaign, kind = best
        campaign_id = campaign["id"] if campaign else None
        if (self.stream and stream["login"] == self.stream["login"]
                and campaign_id == self.campaign_id and kind == self.kind):
            return
        self.stream, self.campaign_id, self.kind = stream, campaign_id, kind
        self.watchdog.stopped_watching()

        if kind == "probe":
            self.probed[stream["login"]] = time.time()
            self.next_refresh = time.time() + PROBE_MINUTES * 60
            self.next_pick = self.next_refresh + 30
            self.log(f"Now watching {stream['name']} for {PROBE_MINUTES} min to find out which drop they give.")
            self.set_status(f"{stream['name']} · finding out which drop they give...")
            return
        drop = next_drop(campaign, utcnow())
        what = f"{drop['rewards']} ({drop['current']}/{drop['required']} min)" if drop else campaign["name"]
        label = "streamer drop" if kind == "skin" else "general drop"
        self.log(f"Now watching {stream['name']} for {what} [{campaign['game']} · {label}]")
        if drop:
            self.set_progress(campaign["game"], drop["rewards"], drop["current"], drop["required"])
        else:
            self.set_status(f"{stream['name']} · starting...")

    # ----- progress -----

    def check_progress(self):
        try:
            current = self.twitch.current_drop(self.stream["channel_id"])
        except GQLError as e:
            self.log(f"Couldn't read progress ({e}).")
            return
        self.watchdog.progress(current)
        if current is None:
            if self.kind != "probe":
                self.set_status(f"{self.stream['name']} · waiting for Twitch to report progress...")
            return
        drop_id, minutes = current
        for c in self.campaigns:
            for d in c["drops"]:
                if d["id"] == drop_id:
                    if minutes > d["current"]:
                        d["current"] = minutes
                        BOARD.touch()
                    self.log(f"  {self.stream['name']}: {d['rewards']} {minutes}/{d['required']} min", console=False)
                    self.set_progress(c["game"], d["rewards"], minutes, d["required"])
                    if minutes >= d["required"]:
                        self.next_refresh = time.time()  # fetch the claim ID and claim it
                    return

    def watch_a_minute(self):
        """Sends the 'watching' signal every 20 seconds for a minute, then checks progress."""
        accepted = False
        for _ in range(3):
            sent_at = time.time()
            accepted = self.twitch.send_watch(self.stream) or accepted
            if self.nap(max(0, WATCH_INTERVAL - (time.time() - sent_at))):
                return  # woken: games changed or paused
        if not accepted:
            # The video servers wouldn't talk to us; the old signal still helps while live.
            accepted = self.twitch.send_watch_spade(self.stream)
            self.next_pick = min(self.next_pick, time.time() + 60)  # maybe they went offline
        self.watchdog.watch_result(accepted)
        self.check_progress()

    # ----- main loop -----

    def cycle(self):
        self.watchdog.maybe_check_upstream()
        if self.ops_generation != self.watchdog.generation:
            self.reload_twitch()  # new Twitch values were applied (by this or another account)
        if PAUSED.is_set():
            if self.stream:
                self.log("Paused.")
                self.stop_watching()
            self.set_status("Paused")
            self.nap(IDLE_SLEEP)
            return
        now = time.time()
        if now >= self.next_refresh:
            self.next_refresh = now + REFRESH_EVERY
            self.refresh()
        if self.stream is None or now >= self.next_pick:
            self.next_pick = now + REPICK_EVERY
            self.pick()
        if self.stream is None:
            # Normal between drop events - wait quietly.
            if not self.idle_logged:
                self.log(f"No drops to farm right now for {self.settings.describe()}. "
                         f"Checking every {IDLE_SLEEP // 60} minutes.")
                self.idle_logged = True
            self.set_status("Nothing to farm right now - waiting for drops")
            self.nap(IDLE_SLEEP)
            self.next_refresh = 0
            return
        self.watch_a_minute()

    def run(self):
        self.login()
        while True:
            try:
                self.cycle()
                self.watchdog.resolved("network")
            except TwitchChanged as e:
                self.stream = None
                if self.watchdog.broken(e.key, str(e), self.ops_generation):
                    self.reload_twitch()
                else:
                    self.nap(IDLE_SLEEP)
            except AuthError:
                self.log("Twitch login expired - logging in again.")
                self.stream = None
                self.twitch.auth.pop("access_token", None)
                self.login()
            except GQLError as e:
                self.watchdog.strike("gql-error", f"Twitch keeps returning an error: {e}")
                self.log(f"Twitch error: {e}. Retrying in a minute.")
                time.sleep(60)
            except NetworkError as e:
                self.log(f"Connection problem: {e}. Retrying in a minute.")
                self.watchdog.strike("network", f"Can't reach Twitch: {e}", limit=15)
                time.sleep(60)

    def run_safely(self):
        """run(), but a crash only pauses this account instead of stopping every account."""
        while True:
            try:
                self.run()
            except Exception as e:
                self.log(f"Crashed: {e!r}. Restarting this account in 5 minutes.")
                self.notify("Droppa hit a problem", f"It crashed ({e}) and will retry in 5 minutes.")
                self.stop_watching()
                time.sleep(5 * 60)
                self.ops_generation = self.watchdog.generation
                self.twitch = Twitch(self.auth_path)
                self.next_refresh = self.next_pick = 0


# ---------- Kick: the same idea, separate accounts, games picked on the Kick tab ----------

KICK_RUNNING = []                 # every Kick account's farmer
KICK_PREFIX = "kick/"             # how Kick accounts are told apart from Twitch ones in the window
KICK_NO_PROGRESS_WARN = 20        # minutes watching without progress before suggesting to connect
KICK_CHANNEL_LOOKUPS = 25         # streamers checked per streamer-specific Kick campaign


class KickDroppa:
    """Farms Kick drops for one Kick account."""

    def __init__(self, settings, auth_path):
        self.settings = settings
        self.auth_path = auth_path
        self.kick = kk.Kick(auth_path)
        self.name = auth_path.stem
        self.account = KICK_PREFIX + self.name
        self.socket = kk.ViewerSocket(self.kick)
        self.campaigns = []
        self.stream = None
        self.campaign_id = None
        self.kind = None
        self.next_refresh = 0.0
        self.next_pick = 0.0
        self.idle_logged = False
        self.last_summary = None
        self.stuck_minutes = 0       # minutes watched without Kick counting any
        self.stuck_warned = set()
        self.wake = threading.Event()
        UI.add(self.account)

    def log(self, message, console=True):
        log(f"[Kick {self.name}] {message}", console)

    def notify(self, title, body):
        notify(title, f"[Kick {self.name}] {body}")

    def set_status(self, text):
        UI.status(self.account, text)

    def set_progress(self, game, rewards, minutes, required):
        UI.progress(self.account, self.stream["name"], game, rewards, minutes, required,
                    eta_text(minutes, required))

    def wanted(self, game):
        return self.settings.wanted(game, "kick_")

    def nap(self, seconds):
        woke = self.wake.wait(seconds)
        self.wake.clear()
        return woke

    def stop_watching(self):
        self.stream = self.campaign_id = self.kind = None
        self.socket.stop()
        self.stuck_minutes = 0
        self.set_status(None)

    # ----- campaigns -----

    def refresh(self):
        campaigns = self.kick.campaigns()
        KICK_BOARD.publish(self.account, campaigns, complete=True)
        self.campaigns = [c for c in campaigns if self.wanted(c["game"])]
        now = utcnow()
        farmable = [c for c in self.campaigns if campaign_earnable(c, now)]
        summary = "; ".join(
            f"{c['name']} ({'streamer: ' + ', '.join(ch['name'] for ch in c['acl'][:5]) if c['acl'] else 'general'})"
            for c in farmable
        )
        if farmable and summary != self.last_summary:
            self.idle_logged = False
            self.log(f"{len(farmable)} campaign(s) to farm: {summary}")
        self.last_summary = summary
        self.claim_ready()

    def claim_ready(self):
        now = utcnow()
        for c in self.campaigns:
            for d in c["drops"]:
                if d["claimed"] or d["required"] <= 0 or d["current"] < d["required"]:
                    continue
                if now > c["ends"] + timedelta(hours=24):
                    continue
                if self.kick.claim(c["id"], d["id"]):
                    d["claimed"] = True
                    KICK_BOARD.touch()
                    self.log(f"CLAIMED: {d['rewards']} ({c['game']})")
                    self.notify("Kick drop claimed!", f"{d['rewards']} ({c['game']})")
                else:
                    self.log(f"{d['rewards']} is done but Kick didn't hand it out yet; retrying soon. "
                             f"You can also claim it at {kk.INVENTORY_URL}")
                    self.next_refresh = min(self.next_refresh, time.time() + 120)

    # ----- choosing a channel -----

    def best_option(self):
        """(stream, campaign, kind): streamer-specific campaigns first, then general ones."""
        now = utcnow()
        earnable = sorted((c for c in self.campaigns if campaign_earnable(c, now)),
                          key=lambda c: minutes_left(c, now))
        for c in earnable:
            for ch in c["acl"][:KICK_CHANNEL_LOOKUPS]:
                live = self.kick.live_stream(ch["login"])
                if live and live["game_id"] == c["game_id"]:
                    return live, c, "skin"
        for c in earnable:
            if c["acl"]:
                continue
            for s in self.kick.category_streams(c["game_id"])[:5]:
                live = self.kick.live_stream(s["login"])  # the stream ID the watch signal needs
                if live and live["game_id"] == c["game_id"]:
                    return live, c, "general"
        return None

    def current_still_good(self):
        if self.stream is None:
            return False
        campaign = next((c for c in self.campaigns if c["id"] == self.campaign_id), None)
        if campaign is None or not campaign_earnable(campaign, utcnow()):
            return False
        live = self.kick.live_stream(self.stream["login"])
        if live is None or live["game_id"] != campaign["game_id"]:
            return False
        self.stream = live
        self.socket.watch(live)
        return True

    def pick(self):
        keep = self.current_still_good()
        if keep and self.kind == "skin":
            return
        best = self.best_option()
        if keep and (best is None or best[2] == "general"):
            return
        if best is None:
            if self.stream:
                self.log("Nothing left to farm on any live Kick channel right now.")
            self.stop_watching()
            return
        stream, campaign, kind = best
        if self.stream and stream["login"] == self.stream["login"] and campaign["id"] == self.campaign_id:
            return
        self.stream, self.campaign_id, self.kind = stream, campaign["id"], kind
        self.stuck_minutes = 0
        self.socket.watch(stream)
        drop = next_drop(campaign, utcnow())
        what = f"{drop['rewards']} ({drop['current']}/{drop['required']} min)" if drop else campaign["name"]
        label = "streamer drop" if kind == "skin" else "general drop"
        self.log(f"Now watching {stream['name']} for {what} [{campaign['game']} · {label}]")
        if drop:
            self.set_progress(campaign["game"], drop["rewards"], drop["current"], drop["required"])
        else:
            self.set_status(f"{stream['name']} · starting...")

    # ----- progress -----

    def check_progress(self):
        before = {d["id"]: d["current"] for c in self.campaigns for d in c["drops"]}
        progress = self.kick.progress()
        fresh = {c["id"]: c for c in kk.build_campaigns(kk.campaigns_raw(), progress)}
        moved = False
        for c in self.campaigns:
            new = fresh.get(c["id"])
            if new:
                c["drops"] = new["drops"]
                moved = moved or any(d["current"] > before.get(d["id"], 0) for d in c["drops"])
        KICK_BOARD.touch()
        campaign = next((c for c in self.campaigns if c["id"] == self.campaign_id), None)
        if campaign is None:
            return
        drop = next_drop(campaign, utcnow())
        if drop:
            self.set_progress(campaign["game"], drop["rewards"], drop["current"], drop["required"])
            self.log(f"  {self.stream['name']}: {drop['rewards']} {drop['current']}/{drop['required']} min",
                     console=False)
        if any(d["current"] >= d["required"] and not d["claimed"] for d in campaign["drops"]):
            self.claim_ready()
            self.next_pick = 0
        self.stuck_minutes = 0 if moved else self.stuck_minutes + 1
        if self.stuck_minutes >= KICK_NO_PROGRESS_WARN and campaign["id"] not in self.stuck_warned:
            self.stuck_warned.add(campaign["id"])
            self.log(f"!! No Kick progress on '{campaign['name']}' after {KICK_NO_PROGRESS_WARN} min. "
                     f"Is your game account connected? {campaign['link_url']}")
            self.notify("Kick drops not counting", f"Connect your game account for '{campaign['name']}'.")

    def watch_a_minute(self):
        alive = False
        for _ in range(4):
            alive = self.socket.keep_alive() or alive
            if self.nap(15):
                return
        if not alive:
            self.log(f"Couldn't hold the connection to {self.stream['name']}; trying another channel.")
            self.next_pick = 0
        self.check_progress()

    # ----- main loop -----

    def cycle(self):
        if PAUSED.is_set():
            if self.stream:
                self.log("Paused.")
                self.stop_watching()
            self.set_status("Paused")
            self.nap(IDLE_SLEEP)
            return
        now = time.time()
        if now >= self.next_refresh:
            self.next_refresh = now + REFRESH_EVERY
            self.refresh()
        if self.stream is None or now >= self.next_pick:
            self.next_pick = now + REPICK_EVERY
            self.pick()
        if self.stream is None:
            if not self.idle_logged:
                self.log(f"No Kick drops to farm right now for {self.settings.describe('kick_')}. "
                         f"Checking every {IDLE_SLEEP // 60} minutes.")
                self.idle_logged = True
            self.set_status("Nothing to farm right now - waiting for drops")
            self.nap(IDLE_SLEEP)
            self.next_refresh = 0
            return
        self.watch_a_minute()

    def run_safely(self):
        """Never stops: problems are logged and retried, a crash only pauses this account."""
        warned_login = False
        while True:
            try:
                self.cycle()
                warned_login = False
            except kk.KickAuthError:
                self.stop_watching()
                if not warned_login:
                    warned_login = True
                    self.log("!! Kick doesn't accept this account's login any more. Click 'Connect Kick "
                             "account' on the Kick tab and paste a fresh session_token.")
                    self.notify("Kick login expired", "Connect your Kick account again on the Kick tab.")
                self.set_status("⚠ Login expired - connect this Kick account again")
                time.sleep(60)
                self.kick = kk.Kick(self.auth_path)  # picks up a re-connected token
                self.socket = kk.ViewerSocket(self.kick)
                self.next_refresh = self.next_pick = 0
            except (kk.KickError, NetworkError) as e:
                self.log(f"Kick problem: {e}. Retrying in a minute.")
                time.sleep(60)
            except Exception as e:
                self.log(f"Crashed: {e!r}. Restarting this Kick account in 5 minutes.")
                self.stop_watching()
                time.sleep(5 * 60)
                self.next_refresh = self.next_pick = 0


def kick_farm(settings):
    """Runs one KickDroppa per connected Kick account, picking up new ones while running."""
    started = set()
    while True:
        new = [path for path in kk.kick_account_files() if path not in started]
        if new:
            started.update(new)
            droppas = [KickDroppa(settings, path) for path in new]
            KICK_RUNNING.extend(droppas)
            log(f"Farming Kick on {len(KICK_RUNNING)} account(s): {', '.join(d.name for d in KICK_RUNNING)}")
            for droppa in droppas:
                threading.Thread(target=droppa.run_safely, daemon=True, name=droppa.account).start()
        time.sleep(NEW_ACCOUNT_SCAN)


def add_kick_account(token):
    """Checks a pasted Kick session token and saves it as accounts/kick/<username>.json."""
    token = kk.clean_token(token)
    if len(token) < 20:
        log("!! That doesn't look like a Kick session_token - copy the whole Value of the cookie.")
        return
    kk.KICK_ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True)
    temp = kk.KICK_ACCOUNTS_DIR / "new-account.tmp"
    k = kk.Kick(temp)
    k.auth = {"token": token}
    try:
        name = k.whoami()
    except kk.KickAuthError:
        log("!! Kick didn't accept that token. Make sure you're logged in on kick.com and copy the "
            "session_token cookie again.")
        return
    except (kk.KickError, NetworkError) as e:
        log(f"Couldn't check the Kick login ({e}). Try again in a minute.")
        return
    if not name:
        name = f"kick{len(kk.kick_account_files()) + 1}"
    k.auth["username"] = name
    target = kk.kick_account_path(name)
    existed = target.exists()
    k.auth_path = target
    k.save()
    if existed:
        log(f"Kick account {name} reconnected.")
    else:
        log(f"Connected Kick account {name}. It starts farming within a minute. Connect your game "
            f"accounts on each campaign's page ({kk.DROPS_URL}).")


def add_kick_account_safely(token):
    try:
        add_kick_account(token)
    except Exception as e:
        log(f"Couldn't connect the Kick account ({e!r}). Try again.")


def kick_diagnose():
    """Shows what Kick returns for the first Kick account (no login details)."""
    files = kk.kick_account_files()
    print(f"Kick campaigns in the public list: {len(kk.campaigns_raw())}")
    if not files:
        print("No Kick account connected yet - connect one on the Kick tab first.")
        return
    k = kk.Kick(files[0])
    print(f"Account: {k.login}")
    try:
        print("whoami:", k.whoami())
        k.progress()
        print("Progress answer:", json.dumps(k.progress_raw, indent=1)[:3000])
    except kk.KickError as e:
        print("Problem:", e)
    now = utcnow()
    for c in k.campaigns():
        if c["starts"] <= now < c["ends"]:
            drops = ", ".join(f"{d['rewards']} {d['current']}/{d['required']}" + (" ✓" if d["claimed"] else "")
                              for d in c["drops"])
            print(f"  {c['game']} - {c['name']}: {drops}")


# ---------- commands ----------

def sync():
    print("Checking TwitchDropsMiner for the latest Twitch values...")
    upstream = wd.fetch_upstream()
    changes = wd.compare(wd.load_ops(), upstream)
    if not changes:
        print("Already up to date - nothing to change.")
        return
    for kind, text in changes:
        print(f"  - {text}" + ("   (needs a new Droppa version)" if kind == "code" else ""))
    if any(kind == "values" for kind, _ in changes):
        wd.apply_values(upstream)
        print("Updated ops.json (previous version saved as ops.json.bak).")
    if any(kind == "code" for kind, _ in changes):
        print("\n" + wd.NEW_VERSION_HINT)


def check():
    changes = wd.compare(wd.load_ops(), wd.fetch_upstream())
    if not changes:
        print("Droppa is up to date with TwitchDropsMiner.")
    for kind, text in changes:
        print(f"  - {text}  [{'fixable with --sync' if kind == 'values' else 'needs a new version'}]")


def diagnose():
    """Shows what Twitch's campaign list returns for the first account (no login details)."""
    from twitch import GQL_URL, http
    files = account_files()
    if not files:
        print("No account logged in yet - start Droppa once first.")
        return
    tw = Twitch(files[0])
    tw.ensure_login(lambda code, url: print(f"Log in: enter {code} at {url}"))
    print(f"Account: {tw.login}")

    def raw(key, variables):
        status, _, body = http("POST", GQL_URL, headers=tw._headers(gql=True),
                               json_body=tw._operation(key, variables))
        data = json.loads(body) if body.strip().startswith(("{", "[")) else {"http": status, "body": body[:200]}
        return data[0] if isinstance(data, list) else data

    dash = raw("Campaigns", {"fetchRewardCampaigns": False})
    print("Dashboard errors:", dash.get("errors"))
    camps = ((dash.get("data") or {}).get("currentUser") or {}).get("dropCampaigns") or []
    print(f"Dashboard campaigns: {len(camps)}")
    for c in sorted(camps, key=lambda c: (c.get("game") or {}).get("displayName") or ""):
        game = (c.get("game") or {}).get("displayName") or (c.get("game") or {}).get("name")
        linked = (c.get("self") or {}).get("isAccountConnected")
        print(f"  {c.get('status'):9} linked={linked!s:5} {game} - {c.get('name')}")
    for c in [c for c in camps if c.get("status") == "ACTIVE"][:3]:
        det = raw("CampaignDetails", {"channelLogin": str(tw.user_id), "dropID": c["id"]})
        campaign = ((det.get("data") or {}).get("user") or {}).get("dropCampaign")
        drops = len((campaign or {}).get("timeBasedDrops") or [])
        print(f"Details for '{c.get('name')}': campaign={'yes' if campaign else 'no'} drops={drops} "
              f"errors={det.get('errors')}")


def move_old_login():
    """Droppa used to keep a single login in auth.json; it now lives in the accounts folder."""
    if not OLD_AUTH_PATH.exists():
        return
    ACCOUNTS_DIR.mkdir(exist_ok=True)
    auth = json.loads(OLD_AUTH_PATH.read_text("utf-8"))
    target = account_path(auth.get("login") or "main")
    if not target.exists():
        OLD_AUTH_PATH.replace(target)


def add_account():
    """Logs in a Twitch account and saves it as accounts/<login>.json."""
    ACCOUNTS_DIR.mkdir(exist_ok=True)
    temp = ACCOUNTS_DIR / "new-account.tmp"

    def show_code(code, url):
        log(f"Log in: go to {url} and enter the code  {code}")
        notify("Log in to Twitch", f"Enter code {code} at twitch.tv/activate")
        UI.login_code(None, code, url)
        webbrowser.open(url)

    with _login_lock:
        temp.unlink(missing_ok=True)
        log("Adding a Twitch account. The page that opens must be logged in as the account you want "
            "to add - if your browser is logged in as another one, open the link in a private window.")
        twitch = Twitch(temp)
        try:
            twitch.ensure_login(show_code)
        finally:
            UI.login_done()
    target = account_path(twitch.login)
    existed = target.exists()
    temp.replace(target)
    if existed:
        log(f"{twitch.login} was already added - its login has been refreshed.")
    else:
        log(f"Added {twitch.login}. Link its game accounts at https://www.twitch.tv/drops/campaigns")


def add_account_safely():
    """add_account() for the window's button: problems are logged instead of crashing."""
    try:
        add_account()
    except Exception as e:
        log(f"Couldn't add the account ({e}). Try again.")


def account_files():
    return sorted(ACCOUNTS_DIR.glob("*.json")) if ACCOUNTS_DIR.exists() else []


def farm(settings):
    """Runs one Droppa per account, and picks up accounts added while it runs."""
    while not account_files():
        add_account_safely()
    watchdog = wd.Watchdog(log, settings["check_for_updates_every_hours"], settings["auto_apply_twitch_fixes"])
    started = set()
    while True:
        new = [path for path in account_files() if path not in started]
        if new:
            started.update(new)
            droppas = [Droppa(settings, path, watchdog) for path in new]
            RUNNING.extend(droppas)
            log(f"Farming on {len(RUNNING)} account(s): {', '.join(d.account for d in RUNNING)}")
            for droppa in droppas:
                threading.Thread(target=droppa.run_safely, daemon=True, name=droppa.account).start()
        time.sleep(NEW_ACCOUNT_SCAN)


_instance_socket = None


def already_running():
    """Holds a local port while Droppa runs. True if another Droppa holds it.
    Right after an update the old copy may still be closing, so wait for it a bit."""
    global _instance_socket
    for _ in range(40 if "--after-update" in sys.argv else 1):
        _instance_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            _instance_socket.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
            return False
        except OSError:
            _instance_socket.close()
            time.sleep(0.5)
    return True


def release_instance():
    if _instance_socket:
        _instance_socket.close()


# ---------- updates from GitHub ----------

_update_lock = threading.Lock()


def install_update(release):
    """Downloads, checks and installs a release, then restarts Droppa. Logs problems."""
    if not _update_lock.acquire(blocking=False):
        return  # already updating
    try:
        log(f"Downloading Droppa v{release['version']}...")
        UI.update_status(release, "Downloading...", False)
        updater.download(release, lambda percent: UI.update_status(release, f"Downloading... {percent}%", False))
        log(f"Installing Droppa v{release['version']} and restarting.")
        notify("Droppa is updating", f"Installing version {release['version']} - it restarts by itself.")
        UI.update_status(release, "Restarting...", False)
        updater.install_and_restart(before_restart=release_instance)
    except updater.UpdateError as e:
        log(f"Couldn't update to v{release['version']}: {e}. Trying again later.")
        UI.update_status(release, "Update failed - try again", True)
    finally:
        _update_lock.release()


def update_loop(settings):
    """Checks GitHub for a newer Droppa now and then; installs it if auto_update is on."""
    time.sleep(10)  # let Droppa start up first
    announced = None
    while True:
        try:
            release = updater.check()
        except updater.UpdateError as e:
            log(f"Couldn't check for a new Droppa version ({e}).", console=False)
            release = None
        if release:
            if updater.FROZEN and settings.get("auto_update", True):
                install_update(release)
            elif release["version"] != announced:
                announced = release["version"]
                where = "" if updater.FROZEN else f" Get it at {release['page']}"
                log(f"Droppa v{release['version']} is out (you have v{updater.VERSION}).{where}")
                UI.update_status(release, f"Droppa v{release['version']} is out", updater.FROZEN)
        time.sleep(max(1, settings["check_for_updates_every_hours"]) * 3600)


def run_console(settings):
    if sys.platform == "win32":
        os.system("title Broseidons Twitch Droppa")
    print_banner()
    CONSOLE.start()
    log(f"Droppa v{updater.VERSION}. Farming drops for: {settings.describe()}   (change this in settings.json)")
    threading.Thread(target=update_loop, args=(settings,), daemon=True, name="updates").start()
    if kk.kick_account_files():
        log(f"Kick drops for: {settings.describe('kick_')}   (kick_games in settings.json)")
        threading.Thread(target=kick_farm, args=(settings,), daemon=True, name="kick-farm").start()
    log('To farm on more accounts at once, run "python droppa.py --add-account".')
    try:
        farm(settings)
    except KeyboardInterrupt:
        log("Stopped.")


def run_window(settings):
    global UI
    import gui

    def set_paused(paused):
        if paused:
            PAUSED.set()
        else:
            PAUSED.clear()
            log("Resumed.")
        wake_all()

    app = gui.App(
        settings=settings,
        board=BOARD,
        kick_board=KICK_BOARD,
        on_games_changed=wake_all,
        on_pause=set_paused,
        on_add_account=lambda: threading.Thread(target=add_account_safely, daemon=True).start(),
        on_add_kick_account=lambda token: threading.Thread(
            target=add_kick_account_safely, args=(token,), daemon=True).start(),
        on_update=lambda release: threading.Thread(target=install_update, args=(release,), daemon=True).start(),
        version=updater.VERSION,
    )
    UI = app
    if "--after-update" in sys.argv:
        log(f"Updated to Droppa v{updater.VERSION}.")
    log(f"Droppa v{updater.VERSION}. Farming drops for: {settings.describe()}")
    threading.Thread(target=farm, args=(settings,), daemon=True, name="farm").start()
    threading.Thread(target=kick_farm, args=(settings,), daemon=True, name="kick-farm").start()
    threading.Thread(target=update_loop, args=(settings,), daemon=True, name="updates").start()
    app.run()


def main():
    if "--sync" in sys.argv:
        return sync()
    if "--check" in sys.argv:
        return check()
    if "--diagnose" in sys.argv:
        return diagnose()
    if "--kick-diagnose" in sys.argv:
        return kick_diagnose()
    load_ops()  # refresh ops.json once, before the accounts start reading it
    move_old_login()
    if "--add-account" in sys.argv:
        add_account()
        print("If Droppa is already running, it starts farming on this account within a minute.")
        return
    updater.clean_up()
    settings = Settings()
    console = "--console" in sys.argv
    if already_running():
        message = "Droppa is already running. Look for its window (or its icon in the taskbar)."
        if console:
            print(message)
        else:
            show_error(message)
        return
    if console:
        run_console(settings)
    else:
        run_window(settings)


def show_error(message):
    """A message box when there's a window, otherwise the console."""
    if "--console" not in sys.argv:
        try:
            from tkinter import Tk, messagebox
            root = Tk()
            root.withdraw()
            messagebox.showerror("Broseidons Twitch Droppa", message)
            root.destroy()
            return
        except Exception:
            pass
    print(message)
    if sys.stdin:
        input("Press Enter to close...")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # keep something on screen so a double-clicked .exe shows what happened
        log(f"Droppa crashed: {e!r}", console=False)
        notify("Droppa stopped", f"It crashed: {e}")
        show_error(f"Droppa crashed: {e!r}\n\nDetails are in droppa.log.")
        raise
