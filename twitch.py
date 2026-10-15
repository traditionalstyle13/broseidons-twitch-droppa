"""Talking to Twitch: login, GQL requests, and the 'minute watched' signal.

Mirrors how TwitchDropsMiner (github.com/DevilXD/TwitchDropsMiner) does it.
Values that Twitch changes over time live in ops.json, not in this file.
"""
import base64
import gzip
import json
import random
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

# As a packaged .exe, user files (settings, login, logs) live next to the .exe, while
# the default ops.json is bundled inside it.
if getattr(sys, "frozen", False):
    HERE = Path(sys.executable).resolve().parent
else:
    HERE = Path(__file__).resolve().parent
BUNDLED_OPS_PATH = Path(getattr(sys, "_MEIPASS", HERE)) / "ops.json"
OPS_PATH = HERE / "ops.json"
ACCOUNTS_DIR = HERE / "accounts"   # one login file per Twitch account
OLD_AUTH_PATH = HERE / "auth.json"  # where the single login lived before multi-account

GQL_URL = "https://gql.twitch.tv/gql"
# Since Sept 2026 Twitch gives app logins an empty campaign list. This public catalog
# (also used by TwitchDropsMiner forks) mirrors it. Only fetched, never sent anything.
CATALOG_URL = "https://twitch-drops-api.sunkwi.com/v2/drops"
CATALOG_CACHE = 5 * 60
# The Smart TV page's address carries a query string (?allow_stream=true).
SPADE_PATTERN = r'"spade_?url": ?"(https://[^"\s]+)"'
SETTINGS_PATTERN = r'src="(https://[\w.]+/config/settings\.[0-9a-f]{32}\.js)"'
FALLBACK_SPADE_URL = "https://spade.twitch.tv/track"
TRANSIENT_GQL_ERRORS = {
    "service error", "service timeout", "request cancelled",
    "service unavailable", "context deadline exceeded",
}


class TwitchError(Exception):
    pass


class NetworkError(TwitchError):
    """Couldn't reach Twitch (internet down, Twitch down). Not our fault - just wait."""


class AuthError(TwitchError):
    """The saved login stopped working."""


class WrongAccount(AuthError):
    """The login code was approved by a different Twitch account than the one being logged in."""


class GQLError(TwitchError):
    """Twitch returned an error for a request. Could be temporary."""


class CatalogError(TwitchError):
    """The public drops catalog couldn't be read."""


class TwitchChanged(TwitchError):
    """Twitch responded in a way that means Droppa is out of date."""

    def __init__(self, key, message):
        super().__init__(message)
        self.key = key


@contextmanager
def parsing(op):
    """Turn 'missing field' crashes while reading a response into a TwitchChanged alert."""
    try:
        yield
    except (KeyError, TypeError, IndexError, ValueError) as e:
        raise TwitchChanged(
            f"shape:{op}", f"Twitch changed the layout of its '{op}' data (problem reading {e!r})."
        ) from e


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def utcnow():
    return datetime.now(timezone.utc)


def load_ops():
    """The local ops.json, refreshed from the bundled copy when a newer Droppa ships one."""
    if OPS_PATH != BUNDLED_OPS_PATH:
        bundled = json.loads(BUNDLED_OPS_PATH.read_text("utf-8"))
        local = json.loads(OPS_PATH.read_text("utf-8")) if OPS_PATH.exists() else None
        if local is None or local.get("version", 0) < bundled.get("version", 0):
            shutil.copy(BUNDLED_OPS_PATH, OPS_PATH)
    return json.loads(OPS_PATH.read_text("utf-8"))


def http(method, url, *, headers=None, form=None, json_body=None, timeout=30, retries=3):
    """Returns (status, headers, text). Retries connection problems and 5xx errors."""
    headers = dict(headers or {})
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif json_body is not None:
        data = json.dumps(json_body, separators=(",", ":")).encode()
        headers.setdefault("Content-Type", "application/json")

    last_error = None
    for attempt in range(retries):
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, response.headers, _read(response)
        except urllib.error.HTTPError as e:
            if e.code < 500:
                return e.code, e.headers, _read(e)
            last_error = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_error = e
        time.sleep(3 * (attempt + 1))
    raise NetworkError(f"{method} {url.split('?')[0]} failed: {last_error}")


def _read(response):
    body = response.read()
    if response.headers.get("Content-Encoding") == "gzip":
        body = gzip.decompress(body)
    return body.decode("utf-8", "replace")


_catalog = {"at": 0.0, "campaigns": None}
_catalog_lock = threading.Lock()


def public_catalog():
    """Every current drop campaign (raw, Twitch's own layout) from the public catalog.
    Shared by all accounts and cached a few minutes. No Twitch login is sent."""
    with _catalog_lock:
        if _catalog["campaigns"] is not None and time.time() - _catalog["at"] < CATALOG_CACHE:
            return _catalog["campaigns"]
        status, _, body = http("GET", CATALOG_URL, headers={
            "User-Agent": "BroseidonsTwitchDroppa", "Accept": "application/json",
        })
        if status != 200:
            raise CatalogError(f"the public drops list answered {status}")
        try:
            games = json.loads(body)["data"]
            campaigns = [c for game in games for c in game.get("rewards") or [] if c.get("game")]
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise CatalogError(f"the public drops list changed its layout ({e!r})") from e
        _catalog.update(at=time.time(), campaigns=campaigns)
        return campaigns


def account_path(login):
    return ACCOUNTS_DIR / f"{login.lower()}.json"


class Twitch:
    def __init__(self, auth_path):
        self.ops = load_ops()
        client = self.ops["client"]
        self.client_id = client["client_id"]
        self.client_url = client["client_url"]
        self.user_agent = random.choice(client["user_agents"])
        self.session_id = secrets.token_hex(8)
        self.auth_path = auth_path
        self.auth = json.loads(auth_path.read_text("utf-8")) if auth_path.exists() else {}
        self._spade_url = None
        self._spade_fetched_at = 0.0
        self.spade_fallback_used = False
        self._playlists = {}  # login -> (broadcast ID, playlist address, when fetched)
        self.catalog_stats = None  # how many campaigns Twitch listed / described, after all_campaigns()

    @property
    def user_id(self):
        return self.auth["user_id"]

    @property
    def login(self):
        return self.auth.get("login", "?")

    def _headers(self, *, gql=False):
        headers = {
            "Accept": "*/*",
            "Accept-Language": "en-US",
            "Client-Id": self.client_id,
            "Client-Session-Id": self.session_id,
            "User-Agent": self.user_agent,
        }
        if self.auth.get("device_id"):
            headers["X-Device-Id"] = self.auth["device_id"]
        if gql:
            headers["Origin"] = self.client_url
            headers["Referer"] = self.client_url
            headers["Authorization"] = f"OAuth {self.auth['access_token']}"
        return headers

    def _save_auth(self):
        self.auth_path.write_text(json.dumps(self.auth, indent=2), "utf-8")

    # ---------- login ----------

    def ensure_login(self, show_code, expected_login=None):
        """show_code(user_code, url) is called when the user needs to approve the login.
        With expected_login, a code approved by any other account is refused (WrongAccount)."""
        if not self.auth.get("device_id"):
            self.auth["device_id"] = self._fetch_device_id()
        for _ in range(3):
            if self.auth.get("access_token"):
                info = self._validate()
                if info is not None and info.get("client_id") == self.client_id:
                    login = info.get("login", "")
                    if expected_login and login.lower() != expected_login.lower():
                        self.auth.pop("access_token")
                        raise WrongAccount(f"That code was approved by '{login}', not '{expected_login}'.")
                    self.auth["user_id"] = int(info["user_id"])
                    self.auth["login"] = login
                    self._save_auth()
                    return
                # Expired, or issued for an older client ID: log in again.
                self.auth.pop("access_token", None)
            self.auth["access_token"] = self._device_login(show_code)
        raise AuthError("Couldn't log in to Twitch after several tries.")

    def _fetch_device_id(self):
        # Twitch hands out a device ID as the "unique_id" cookie on its homepage.
        try:
            _, headers, _ = http("GET", self.client_url, headers={"User-Agent": self.user_agent})
            for cookie in headers.get_all("Set-Cookie") or []:
                match = re.match(r"unique_id=([^;]+)", cookie)
                if match:
                    return match.group(1)
        except NetworkError:
            pass
        return secrets.token_hex(16)

    def _validate(self):
        status, _, body = http(
            "GET", "https://id.twitch.tv/oauth2/validate",
            headers={"Authorization": f"OAuth {self.auth['access_token']}"},
        )
        if status == 200:
            return json.loads(body)
        if status == 401:
            return None
        raise TwitchChanged("login:validate", f"Twitch's login check answered {status}: {body[:200]}")

    def _device_login(self, show_code):
        headers = {
            **self._headers(),
            "Accept": "application/json",
            "Origin": self.client_url,
            "Referer": self.client_url,
        }
        while True:
            status, _, body = http(
                "POST", "https://id.twitch.tv/oauth2/device",
                headers=headers, form={"client_id": self.client_id, "scopes": ""},
            )
            if status != 200:
                raise TwitchChanged(
                    "login:device", f"Twitch refused to hand out a login code ({status}): {body[:200]}"
                )
            with parsing("oauth2/device"):
                code = json.loads(body)
                device_code = code["device_code"]
                interval = code.get("interval", 5)
                deadline = time.time() + code["expires_in"]
                show_code(code["user_code"], code["verification_uri"])

            while time.time() < deadline:
                time.sleep(interval)
                status, _, body = http(
                    "POST", "https://id.twitch.tv/oauth2/token", headers=headers,
                    form={
                        "client_id": self.client_id,
                        "device_code": device_code,
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    },
                )
                # 400 means "not approved yet"
                if status == 200:
                    with parsing("oauth2/token"):
                        return json.loads(body)["access_token"]
            # Code expired before it was entered; get a fresh one.

    # ---------- GQL ----------

    def _operation(self, key, variables):
        op = self.ops["gql"][key]
        return {
            "operationName": op["name"],
            "extensions": {"persistedQuery": {"version": 1, "sha256Hash": op["sha256"]}},
            "variables": variables,
        }

    def gql(self, key, variables):
        return self.gql_batch(key, [variables])[0]

    def gql_batch(self, key, variables_list):
        """Runs one operation many times (20 per request). Returns each response's 'data'."""
        results = []
        for i in range(0, len(variables_list), 20):
            chunk = [self._operation(key, v) for v in variables_list[i:i + 20]]
            results.extend(self._post_gql(chunk))
        return results

    def _post_gql(self, payload):
        retried_hash = False
        for attempt in range(4):
            status, _, body = http("POST", GQL_URL, headers=self._headers(gql=True), json_body=payload)
            if status == 401:
                raise AuthError("Twitch login expired.")
            if status == 429:
                time.sleep(30)
                continue
            if status != 200:
                raise TwitchChanged(f"gql-http:{status}", f"Twitch's GQL server answered {status}: {body[:200]}")
            with parsing("GQL"):
                responses = json.loads(body)
            if isinstance(responses, dict):
                responses = [responses]

            retry = False
            for response, sent in zip(responses, payload):
                name = sent["operationName"]
                if "error" in response and "errors" not in response:
                    raise TwitchChanged(f"gql:{name}", f"Twitch rejected '{name}': {response.get('message', response)}")
                for error in response.get("errors") or []:
                    message = error.get("message", "")
                    if message == "PersistedQueryNotFound":
                        # Occasionally a hiccup; twice in a row means the request ID changed.
                        if retried_hash:
                            raise TwitchChanged(
                                f"hash:{name}",
                                f"Twitch no longer recognises the '{name}' request (its ID changed).",
                            )
                        retried_hash = retry = True
                    elif message in TRANSIENT_GQL_ERRORS:
                        retry = True
                    elif "integrity" in message.lower():
                        raise TwitchChanged(
                            "integrity", f"Twitch now demands an 'integrity check' for '{name}'."
                        )
                    elif message == "server error":
                        pass  # partial data; the affected field is null
                    else:
                        raise GQLError(f"'{name}': {message}")
            if not retry:
                return [response.get("data") for response in responses]
            time.sleep(5 * (attempt + 1))
        raise NetworkError("Twitch keeps timing out.")

    # ---------- streams ----------

    def get_streams(self, logins):
        """login -> stream dict, or None if offline."""
        logins = list(dict.fromkeys(logins))
        datas = self.gql_batch("GetStreamInfo", [{"channel": login} for login in logins])
        streams = {}
        with parsing("VideoPlayerStreamInfoOverlayChannel"):
            for login, data in zip(logins, datas):
                user = data["user"] if data else None
                if not user or not user["stream"]:
                    streams[login] = None
                    continue
                game = user["broadcastSettings"]["game"] or {}
                streams[login] = {
                    "channel_id": str(user["id"]),
                    "login": login,
                    "name": user.get("displayName") or login,
                    "broadcast_id": str(user["stream"]["id"]),
                    "game_id": str(game.get("id", "")),
                    "game_name": game.get("displayName") or game.get("name") or "",
                }
        return streams

    def drops_streams(self, slug, limit=30):
        """Live drops-enabled streams for a game, most relevant first."""
        data = self.gql("GameDirectory", {
            "limit": limit,
            "slug": slug,
            "imageWidth": 50,
            "includeCostreaming": False,
            "options": {
                "broadcasterLanguages": [],
                "freeformTags": None,
                "includeRestricted": ["SUB_ONLY_LIVE"],
                "recommendationsContext": {"platform": "web"},
                "sort": "RELEVANCE",
                "systemFilters": ["DROPS_ENABLED"],
                "tags": [],
                "requestID": "JIRA-VXP-2397",
            },
            "sortTypeIsRecency": False,
        })
        streams = []
        with parsing("DirectoryPage_Game"):
            if not data or not data["game"]:
                return streams
            for edge in data["game"]["streams"]["edges"]:
                node = edge["node"]
                broadcaster = node["broadcaster"]
                if broadcaster is None:
                    continue
                game = node.get("game") or {}
                streams.append({
                    "channel_id": str(broadcaster["id"]),
                    "login": broadcaster["login"].lower(),
                    "name": broadcaster.get("displayName") or broadcaster["login"],
                    "broadcast_id": str(node["id"]),
                    "game_id": str(game.get("id", "")),
                    "game_name": game.get("displayName") or game.get("name") or "",
                })
        return streams

    # ---------- watching ----------

    def _fetch_page(self, url):
        # One attempt only: the Smart TV site sometimes answers HTTP 555 for a while.
        try:
            status, _, text = http("GET", url, headers={"User-Agent": self.user_agent}, retries=1)
        except NetworkError:
            return None
        return text if status < 400 else None

    def _spade(self, login):
        """The address the Twitch player reports watch time to. Refreshed hourly."""
        if self._spade_url and time.time() - self._spade_fetched_at < 3600:
            return self._spade_url
        found = None
        for page in (f"{self.client_url}/{login}", f"https://www.twitch.tv/{login}"):
            html = self._fetch_page(page)
            if html is None:
                continue
            match = re.search(SPADE_PATTERN, html, re.I)
            if not match:
                settings = re.search(SETTINGS_PATTERN, html, re.I)
                js = self._fetch_page(settings.group(1)) if settings else None
                match = re.search(SPADE_PATTERN, js, re.I) if js else None
            if match:
                found = match.group(1)
                break
        # The address has been the same for years, so fall back to it rather than stop.
        self.spade_fallback_used = found is None
        self._spade_url = found or FALLBACK_SPADE_URL
        self._spade_fetched_at = time.time()
        return self._spade_url

    def send_watch(self, stream):
        """Pretends to watch a few seconds of this stream. True if Twitch accepted it.

        Since Oct 2026 drops only count what the video servers see, so (like
        TwitchDropsMiner) this asks for the newest video pieces without downloading
        them. Call it about every 20 seconds."""
        for _ in range(2):
            playlist = self._playlist_url(stream)
            if playlist is None:
                return False  # offline, or Twitch won't hand out the video
            try:
                status, _, text = http("GET", playlist, headers={
                    "User-Agent": self.user_agent, "Connection": "close",
                }, retries=1)
            except NetworkError:
                return False
            if status < 400 and text.lstrip().startswith("#EXTM3U"):
                break
            self._playlists.pop(stream["login"], None)  # address expired: get a fresh one
        else:
            return False
        chunks = [line for line in text.splitlines() if line.startswith("http")]
        if not chunks:
            return False
        for chunk in chunks:
            try:
                status, _, _ = http("HEAD", chunk, headers={"User-Agent": self.user_agent}, retries=1)
            except NetworkError:
                return False
            if status != 200:
                return False
        return True

    def _playlist_url(self, stream):
        """The address of the stream's lowest quality video playlist (cached ~10 min)."""
        cached = self._playlists.get(stream["login"])
        if cached and cached[0] == stream["broadcast_id"] and time.time() - cached[2] < 600:
            return cached[1]
        data = self.gql("PlaybackAccessToken", {
            "isLive": True, "isVod": False, "login": stream["login"],
            "platform": "web", "playerType": "site", "vodID": "",
        })
        with parsing("PlaybackAccessToken"):
            token = (data or {}).get("streamPlaybackAccessToken")
            if not token:
                return None
            query = urllib.parse.urlencode({"sig": token["signature"], "token": token["value"]})
        url = f"https://usher.ttvnw.net/api/channel/hls/{stream['login']}.m3u8?{query}"
        try:
            status, _, text = http("GET", url, headers={"User-Agent": self.user_agent}, retries=1)
        except NetworkError:
            return None
        variants = [line for line in text.splitlines() if line.startswith("http")]
        if status >= 400 or not variants:
            return None
        self._playlists[stream["login"]] = (stream["broadcast_id"], variants[-1], time.time())
        return variants[-1]

    def send_watch_spade(self, stream):
        """The old way: tell Twitch's tracker we watched one more minute. True if accepted."""
        event = [{
            "event": "minute-watched",
            "properties": {
                "broadcast_id": stream["broadcast_id"],
                "channel_id": stream["channel_id"],
                "channel": stream["login"],
                "client_time": utcnow().isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "game": stream["game_name"],
                "game_id": stream["game_id"],
                "hidden": False,
                "is_live": True,
                "live": True,
                "logged_in": True,
                "minutes_logged": 1,
                "muted": False,
                "user_id": self.user_id,
            },
        }]
        encoded = base64.b64encode(json.dumps(event, separators=(",", ":")).encode()).decode()
        status, _, _ = http(
            "POST", self._spade(stream["login"]),
            headers={"User-Agent": self.user_agent}, form={"data": encoded},
        )
        return status == 204

    # ---------- drops ----------

    def current_drop(self, channel_id):
        """(drop_id, minutes_watched) for the drop being earned on this channel, or None."""
        data = self.gql("CurrentDrop", {"channelID": str(channel_id), "channelLogin": ""})
        with parsing("DropCurrentSessionContext"):
            session = data["currentUser"]["dropCurrentSession"]
            if not session:
                return None
            return session["dropID"], session["currentMinutesWatched"]

    def claim(self, instance_id):
        try:
            data = self.gql("ClaimDrop", {"input": {"dropInstanceID": instance_id}})
        except GQLError:
            return False
        result = (data or {}).get("claimDropRewards")
        return bool(result) and result.get("status") in ("ELIGIBLE_FOR_ALL", "DROP_INSTANCE_ALREADY_CLAIMED")

    def _inventory_raw(self):
        """({campaign ID: raw campaign you've started}, {reward ID: when it was awarded})."""
        data = self.gql("Inventory", {"fetchRewardCampaigns": False})
        with parsing("Inventory"):
            inventory = data["currentUser"]["inventory"]
            claimed_benefits = {
                b["id"]: parse_time(b["lastAwardedAt"]) for b in inventory["gameEventDrops"] or []
            }
            raws = {c["id"]: c for c in inventory["dropCampaignsInProgress"] or []}
        return raws, claimed_benefits

    def inventory(self):
        """(campaigns you've started, {reward ID: when it was awarded})."""
        raws, claimed_benefits = self._inventory_raw()
        with parsing("Inventory"):
            campaigns = [build_campaign(c, claimed_benefits) for c in raws.values() if c.get("game")]
        return campaigns, claimed_benefits

    def all_campaigns(self):
        """Every active or upcoming drop campaign on Twitch, with your progress.

        Returns (campaigns, {reward ID: when awarded}). Raises TwitchChanged if Twitch
        hides the list (it did for a while in Sept 2026) - use available_campaigns then."""
        raws, claimed_benefits = self._inventory_raw()
        dashboard = self.gql("Campaigns", {"fetchRewardCampaigns": False})
        with parsing("ViewerDropsDashboard"):
            listed = {
                c["id"]: c for c in dashboard["currentUser"]["dropCampaigns"] or []
                if c["status"] in ("ACTIVE", "UPCOMING")
            }
        ids = list(listed)
        detailed = 0
        if ids:
            source = "twitch"
            details = self.gql_batch("CampaignDetails", [
                {"channelLogin": str(self.user_id), "dropID": cid} for cid in ids
            ])
            with parsing("DropCampaignDetails"):
                for cid, data in zip(ids, details):
                    detail = ((data or {}).get("user") or {}).get("dropCampaign") or {}
                    detailed += bool(detail.get("timeBasedDrops"))
                    merged = _merge(listed[cid], detail)
                    raws[cid] = _merge(raws[cid], merged) if cid in raws else merged
        else:
            # Twitch hides the list from app logins: use the public catalog, with your
            # own inventory data winning wherever both know a campaign.
            source = "catalog"
            now = utcnow()
            try:
                catalog = public_catalog()
            except (CatalogError, NetworkError) as e:
                raise TwitchChanged("catalog", f"Twitch hides its drops list and {e}") from e
            for raw in catalog:
                with parsing("public drops list"):
                    if raw.get("status") not in ("ACTIVE", "UPCOMING") or parse_time(raw["endAt"]) <= now:
                        continue
                ids.append(raw["id"])
                detailed += bool(raw.get("timeBasedDrops"))
                raws[raw["id"]] = _merge(raws[raw["id"]], raw) if raw["id"] in raws else raw
        # Whether your game account is linked is only known for games you've started.
        linked = {
            str(raw["game"]["id"]): (raw.get("self") or {}).get("isAccountConnected")
            for raw in raws.values() if raw.get("game") and (raw.get("self") or {}).get("isAccountConnected") is not None
        }
        with parsing("DropCampaignDetails"):
            campaigns = []
            for raw in raws.values():
                if not raw.get("game"):
                    continue
                campaign = build_campaign(raw, claimed_benefits,
                                          linked_default=linked.get(str(raw["game"]["id"]), True))
                # Twitch sometimes won't say what a campaign gives until you've watched a bit.
                campaign["details_missing"] = not raw.get("timeBasedDrops")
                campaigns.append(campaign)
        self.catalog_stats = {"listed": len(ids), "detailed": detailed, "source": source}
        return campaigns, claimed_benefits

    def available_campaigns(self, channel_ids):
        """channel ID -> raw campaigns Twitch offers on that live channel.

        Twitch put the full campaign list behind an "integrity check" in Sept 2026,
        but still tells you what a live channel offers."""
        channel_ids = list(channel_ids)
        datas = self.gql_batch("AvailableDrops", [{"channelID": cid} for cid in channel_ids])
        offers = {}
        with parsing("DropsHighlightService_AvailableDrops"):
            for cid, data in zip(channel_ids, datas):
                channel = data["channel"] if data else None
                offers[cid] = (channel["viewerDropCampaigns"] or []) if channel else []
        return offers


def _merge(primary, secondary):
    """Combines two copies of the same campaign; primary wins, nested dicts are combined."""
    merged = dict(secondary)
    for key, value in primary.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(value, merged[key])
        elif value is not None or key not in merged:
            merged[key] = value
    return merged


def game_name(game):
    return game.get("displayName") or game.get("name") or ""


def build_campaign(raw, claimed_benefits, *, linked_default=True):
    """Normalises campaign data from Inventory (full) or AvailableDrops (partial)."""
    game = raw["game"]
    allow = raw.get("allow") or {}
    acl = []
    if allow.get("isEnabled", True):
        acl = [
            {"login": ch["name"].lower(), "name": ch.get("displayName") or ch["name"]}
            for ch in allow.get("channels") or []
        ]

    drops = []
    for d in raw.get("timeBasedDrops") or []:
        progress = d.get("self") or {}
        benefits = [edge["benefit"] for edge in d.get("benefitEdges") or []]
        starts, ends = parse_time(d["startAt"]), parse_time(d["endAt"])
        required = d["requiredMinutesWatched"]
        if progress:
            claimed = bool(progress.get("isClaimed"))
        else:
            # Same trick as TwitchDropsMiner: a reward handed out during this drop's
            # window means the drop was claimed.
            awarded = [claimed_benefits[b["id"]] for b in benefits if b["id"] in claimed_benefits]
            claimed = bool(awarded) and all(starts <= t < ends for t in awarded)
        drops.append({
            "id": d["id"],
            "rewards": ", ".join(b["name"] for b in benefits) or d["name"],
            "required": required,
            "current": required if claimed else (progress.get("currentMinutesWatched") or 0),
            "claimed": claimed,
            "instance_id": progress.get("dropInstanceID"),
            "starts": starts,
            "ends": ends,
            "preconditions": [p["id"] for p in d.get("preconditionDrops") or []],
        })

    starts = raw.get("startAt") or min((d["startAt"] for d in raw.get("timeBasedDrops") or []), default=raw["endAt"])
    return {
        "id": raw["id"],
        "name": raw["name"],
        "game": game_name(game),
        "game_id": str(game["id"]),
        "slug": game.get("slug"),
        "linked": bool((raw.get("self") or {}).get("isAccountConnected", linked_default)),
        "link_url": raw.get("accountLinkURL") or raw.get("detailsURL") or "",
        "status": raw.get("status") or "ACTIVE",
        "starts": parse_time(starts),
        "ends": parse_time(raw["endAt"]),
        "acl": acl,
        "drops": drops,
    }
