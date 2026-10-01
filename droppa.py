"""Broseidons Twitch Droppa - earns Twitch drops without playing any video.

    Droppa.exe / python droppa.py     farm drops
    --sync                            apply Twitch changes published by TwitchDropsMiner now
    --check                           just check whether Droppa is up to date
"""
import json
import os
import re
import shutil
import sys
import time
import webbrowser
from datetime import datetime, timedelta

import facepunch
import watchdog as wd
from notify import notify
from twitch import (
    HERE, AuthError, GQLError, NetworkError, Twitch, TwitchChanged,
    build_campaign, game_name, parsing, utcnow,
)

SETTINGS_PATH = HERE / "settings.json"
LOG_PATH = HERE / "droppa.log"
DEFAULT_SETTINGS = {
    "_help": (
        "games: which games to farm (as named on Twitch). "
        "extra_streamers: Twitch names of streamers with their own drops (e.g. from a game's drops page); "
        "Rust's are found automatically on twitch.facepunch.com. "
        "auto_apply_twitch_fixes: let Droppa update itself when Twitch changes request IDs."
    ),
    "games": ["Rust"],
    "extra_streamers": [],
    "check_for_updates_every_hours": 12,
    "auto_apply_twitch_fixes": True,
}

WATCH_INTERVAL = 59              # seconds between "minute watched" signals
REFRESH_EVERY = 10 * 60          # re-read campaigns & progress from Twitch
REPICK_EVERY = 5 * 60            # re-check which channel is best
IDLE_SLEEP = 10 * 60             # nothing to farm: wait this long
PROBE_MINUTES = 3                # watch an unidentified listed streamer this long to learn their campaign
PROBE_RETRY = 60 * 60            # don't re-check the same streamer more often than this
STREAMER_CAMPAIGN_MAX_CHANNELS = 3   # offered by this few listed streamers only = a streamer-specific drop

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
    color = sys.stdout.isatty()
    if color and sys.platform == "win32":
        os.system("")  # switches on colour support in the classic Windows console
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


# ---------- console output: log lines scroll, the progress bar stays on the bottom line ----------

_status_line = ""
SPINNER = "|/-\\"


def _write(text):
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:  # console without Unicode: draw the bar with plain characters
        plain = text.translate(str.maketrans({"█": "#", "░": "-", "·": "-", "…": "~"}))
        sys.stdout.write(plain.encode("ascii", "replace").decode())
    sys.stdout.flush()


def _fit(text):
    width = shutil.get_terminal_size((100, 20)).columns - 1
    return text if len(text) <= width else text[:width - 1] + "…"


def show_status(text):
    """Redraws the bottom status line in place."""
    global _status_line
    text = _fit(text)
    _write("\r" + text + " " * max(0, len(_status_line) - len(text)))
    _status_line = text


def clear_status():
    global _status_line
    if _status_line:
        _write("\r" + " " * len(_status_line) + "\r")
        _status_line = ""


def progress_bar(current, required, width=25):
    filled = round(width * min(current, required) / required) if required else width
    return "█" * filled + "░" * (width - filled)


def log(message, console=True):
    line = f"[{datetime.now():%H:%M:%S}] {message}"
    if console:
        status = _status_line
        clear_status()
        _write(line + "\n")
        if status:
            show_status(status)
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2_000_000:
            LOG_PATH.unlink()
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d} {line}\n")
    except OSError:
        pass


def load_settings():
    if not SETTINGS_PATH.exists():
        SETTINGS_PATH.write_text(json.dumps(DEFAULT_SETTINGS, indent=2), "utf-8")
    return {**DEFAULT_SETTINGS, **json.loads(SETTINGS_PATH.read_text("utf-8"))}


def slugify(name):
    slug = re.sub(r"'", "", name.lower())
    return re.sub(r"-{2,}", "-", re.sub(r"\W+", "-", slug).strip("-"))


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
        and campaign["status"] != "EXPIRED"
        and campaign["starts"] <= now < campaign["ends"]
        and any(drop_earnable(campaign, d, now) for d in campaign["drops"])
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

class Droppa:
    def __init__(self, settings):
        self.settings = settings
        self.games = {g.lower() for g in settings["games"]}
        self.twitch = Twitch()
        self.watchdog = wd.Watchdog(
            log, settings["check_for_updates_every_hours"], settings["auto_apply_twitch_fixes"]
        )
        self.campaigns = []
        self.live_listed = {}       # login -> stream, for live streamers from Facepunch / extra_streamers
        self.probed = {}            # login -> when we last watched them to identify their campaign
        self.stream = None          # what we're watching
        self.campaign_id = None     # which campaign we picked it for
        self.kind = None            # "skin" (streamer-specific), "probe", or "general"
        self.next_refresh = 0.0
        self.next_pick = 0.0
        self.link_warned = set()
        self.idle_logged = False
        self.status_text = None     # the progress bar line
        self.spin = 0

    def wanted(self, game):
        return game.lower() in self.games

    # ----- login -----

    def login(self):
        def show_code(code, url):
            log(f"Log in: go to {url} and enter the code  {code}")
            notify("Log in to Twitch", f"Enter code {code} at twitch.tv/activate")
            webbrowser.open(url)

        self.twitch.ensure_login(show_code)
        log(f"Logged in as {self.twitch.login}.")

    def reload_twitch(self):
        """After Droppa updated its Twitch values: reconnect with them."""
        self.twitch = Twitch()
        self.login()
        self.next_refresh = self.next_pick = 0

    # ----- campaigns -----

    def listed_streamers(self):
        """Streamers named on drop pages: Facepunch's for Rust, plus your extra_streamers."""
        logins = [s.lower() for s in self.settings.get("extra_streamers", [])]
        if "rust" in self.games:
            try:
                logins += facepunch.skin_streamers()
                self.watchdog.resolved("facepunch")
            except (facepunch.FacepunchError, NetworkError) as e:
                self.watchdog.strike(
                    "facepunch", f"Couldn't read Facepunch's drops page ({e}).",
                    hint="Droppa still farms, but may miss streamer-specific skins.",
                )
        return list(dict.fromkeys(logins))

    def refresh(self):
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
        self.campaigns = list(campaigns.values())

        now = utcnow()
        for c in self.campaigns:
            if not c["linked"] and c["id"] not in self.link_warned and c["ends"] > now:
                self.link_warned.add(c["id"])
                log(f"Your account isn't linked for '{c['name']}': {c['link_url']}")
                notify("Link your game account", f"'{c['name']}' needs your account linked: {c['link_url']}")
        farmable = [c for c in self.campaigns if campaign_earnable(c, now)]
        if farmable:
            self.idle_logged = False
            summary = []
            for c in farmable:
                who = ", ".join(ch["name"] for ch in c["acl"])
                summary.append(f"{c['name']} ({'streamer: ' + who if who else 'general'})")
            log(f"{len(farmable)} campaign(s) to farm: " + "; ".join(summary))
        self.claim_ready()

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
                    log(f"CLAIMED: {d['rewards']} ({c['game']})")
                    notify("Drop claimed!", f"{d['rewards']} ({c['game']})")
                else:
                    log(f"{d['rewards']} is done but Twitch isn't ready to hand it out yet; retrying soon.")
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
            streams = self.twitch.get_streams(ch["login"] for c in streamer_campaigns for ch in c["acl"])
            for c in streamer_campaigns:
                for ch in c["acl"]:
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
                log("Nothing left to farm on any live channel right now.")
            self.stream = self.campaign_id = self.kind = self.status_text = None
            clear_status()
            self.watchdog.stopped_watching()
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
            log(f"Now watching {stream['name']} for {PROBE_MINUTES} min to find out which drop they give.")
            self.status_text = f"{stream['name']} · finding out which drop they give..."
            return
        drop = next_drop(campaign, utcnow())
        what = f"{drop['rewards']} ({drop['current']}/{drop['required']} min)" if drop else campaign["name"]
        label = "streamer drop" if kind == "skin" else "general drop"
        log(f"Now watching {stream['name']} for {what} [{label}]")
        if drop:
            self.status_text = self.progress_text(drop["rewards"], drop["current"], drop["required"])
        else:
            self.status_text = f"{stream['name']} · starting..."

    def progress_text(self, rewards, minutes, required):
        left = required - minutes
        if left > 0:
            done_at = (datetime.now() + timedelta(minutes=left)).strftime("%H:%M")
            eta = f"{left} min left (done ~{done_at})"
        else:
            eta = "done - claiming..."
        return (f"{self.stream['name']} · {rewards}  [{progress_bar(minutes, required)}] "
                f"{minutes}/{required} min · {eta}")

    def wait(self, seconds):
        """Sleeps while keeping the progress bar's spinner turning."""
        end = time.time() + seconds
        while (remaining := end - time.time()) > 0:
            if self.status_text:
                show_status(f"{SPINNER[self.spin % len(SPINNER)]} {self.status_text}")
                self.spin += 1
            time.sleep(min(0.5, remaining))

    # ----- progress -----

    def check_progress(self):
        try:
            current = self.twitch.current_drop(self.stream["channel_id"])
        except GQLError as e:
            log(f"Couldn't read progress ({e}).")
            return
        self.watchdog.progress(current)
        if current is None:
            if self.kind != "probe":
                self.status_text = f"{self.stream['name']} · waiting for Twitch to report progress..."
            return
        drop_id, minutes = current
        for c in self.campaigns:
            for d in c["drops"]:
                if d["id"] == drop_id:
                    d["current"] = max(d["current"], minutes)
                    log(f"  {self.stream['name']}: {d['rewards']} {minutes}/{d['required']} min", console=False)
                    self.status_text = self.progress_text(d["rewards"], minutes, d["required"])
                    if minutes >= d["required"]:
                        self.next_refresh = time.time()  # fetch the claim ID and claim it
                    return

    # ----- main loop -----

    def cycle(self):
        if self.watchdog.maybe_check_upstream():
            self.reload_twitch()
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
                log(f"No drops to farm right now. Checking every {IDLE_SLEEP // 60} minutes.")
                self.idle_logged = True
            time.sleep(IDLE_SLEEP)
            self.next_refresh = 0
            return

        sent_at = time.time()
        self.watchdog.watch_result(self.twitch.send_watch(self.stream))
        self.wait(20)  # give Twitch a moment to count it
        self.check_progress()
        self.wait(max(0, WATCH_INTERVAL - (time.time() - sent_at)))

    def run(self):
        while True:
            try:
                self.login()
                break
            except NetworkError as e:
                log(f"Can't reach Twitch to log in ({e}). Retrying in a minute.")
                time.sleep(60)
            except TwitchChanged as e:
                if not self.watchdog.broken(e.key, str(e)):
                    time.sleep(IDLE_SLEEP)
                self.twitch = Twitch()
        while True:
            try:
                self.cycle()
                self.watchdog.resolved("network")
            except TwitchChanged as e:
                self.stream = None
                if self.watchdog.broken(e.key, str(e)):
                    self.reload_twitch()
                else:
                    time.sleep(IDLE_SLEEP)
            except AuthError:
                log("Twitch login expired - logging in again.")
                self.twitch.auth.pop("access_token", None)
                self.login()
            except GQLError as e:
                self.watchdog.strike("gql-error", f"Twitch keeps returning an error: {e}")
                log(f"Twitch error: {e}. Retrying in a minute.")
                time.sleep(60)
            except NetworkError as e:
                log(f"Connection problem: {e}. Retrying in a minute.")
                self.watchdog.strike("network", f"Can't reach Twitch: {e}", limit=15)
                time.sleep(60)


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


def main():
    if "--sync" in sys.argv:
        return sync()
    if "--check" in sys.argv:
        return check()
    if sys.platform == "win32":
        os.system("title Broseidons Twitch Droppa")
    print_banner()
    settings = load_settings()
    log(f"Farming drops for: {', '.join(settings['games'])}   (change this in settings.json)")
    try:
        Droppa(settings).run()
    except KeyboardInterrupt:
        log("Stopped.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # keep the window open so a double-clicked .exe shows what happened
        log(f"Droppa crashed: {e!r}")
        notify("Droppa stopped", f"It crashed: {e}")
        input("Press Enter to close...")
        raise
