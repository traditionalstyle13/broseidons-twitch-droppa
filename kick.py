"""Talking to Kick: drop campaigns, your progress, claiming, and the 'watching' socket.

Kick has no device login like Twitch, so each Kick account is the browser's
session_token cookie, pasted once into Droppa and saved in accounts/kick/<name>.json.

Watching works like Kick's own player: a websocket to websockets.kick.com that says
"I'm in this channel" and pings every few seconds. No video is downloaded.
"""
import base64
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.parse

from twitch import ACCOUNTS_DIR, NetworkError, http, parse_time

KICK_ACCOUNTS_DIR = ACCOUNTS_DIR / "kick"
CAMPAIGNS_URL = "https://web.kick.com/api/v1/drops/campaigns"
PROGRESS_URL = "https://web.kick.com/api/v1/drops/progress"
CLAIM_URL = "https://web.kick.com/api/v1/drops/claim"
LIVESTREAMS_URL = "https://web.kick.com/api/v1/livestreams"
CHANNEL_URL = "https://kick.com/api/v2/channels/{}"
USER_URLS = ("https://kick.com/api/v1/user", "https://web.kick.com/api/v1/user")
WS_TOKEN_URL = "https://websockets.kick.com/viewer/v1/token"
WS_HOST = "websockets.kick.com"
WS_PATH = "/viewer/v1/connect?token={}"
# The public client token Kick's own web player sends with the viewer-token request.
CLIENT_TOKEN = "e1393935a959b4020a4491574f6490129f678acdaa92760471263db43487f823"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36")
INVENTORY_URL = "https://kick.com/drops/inventory"
DROPS_URL = "https://kick.com/drops"
CATALOG_CACHE = 5 * 60


class KickError(Exception):
    pass


class KickAuthError(KickError):
    """The saved session token stopped working (logged out, expired)."""


def kick_account_path(name):
    return KICK_ACCOUNTS_DIR / f"{name.lower()}.json"


def kick_account_files():
    return sorted(KICK_ACCOUNTS_DIR.glob("*.json")) if KICK_ACCOUNTS_DIR.exists() else []


def clean_token(text):
    """Accepts the cookie value as copied (URL-encoded, quoted, with 'session_token=')."""
    text = text.strip().strip('"').strip("'")
    if text.lower().startswith("session_token="):
        text = text.split("=", 1)[1]
    text = text.split(";")[0].strip()
    return urllib.parse.unquote(text)


def _headers(token=None):
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Language": "en-US",
        "Origin": "https://kick.com",
        "Referer": "https://kick.com/",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _json(status, body, what):
    try:
        return json.loads(body)
    except ValueError:
        raise KickError(f"Kick's {what} answered {status} with something that isn't JSON") from None


_catalog = {"at": 0.0, "raw": None}
_catalog_lock = threading.Lock()


def campaigns_raw():
    """Every Kick drop campaign, public, cached a few minutes and shared by all accounts."""
    with _catalog_lock:
        if _catalog["raw"] is not None and time.time() - _catalog["at"] < CATALOG_CACHE:
            return _catalog["raw"]
        status, _, body = http("GET", CAMPAIGNS_URL, headers=_headers())
        if status != 200:
            raise KickError(f"Kick's drops list answered {status}")
        data = _json(status, body, "drops list").get("data")
        if not isinstance(data, list):
            raise KickError("Kick changed the layout of its drops list")
        _catalog.update(at=time.time(), raw=data)
        return data


def _minutes(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def build_campaigns(raw_campaigns, progress):
    """Kick campaigns in the same shape as Twitch's (see twitch.build_campaign), so the
    window and the farming rules treat both alike. progress: campaign id -> progress entry."""
    campaigns = []
    for raw in raw_campaigns:
        try:
            category = raw.get("category") or {}
            mine = progress.get(raw["id"]) or {}
            done_units = _minutes(mine.get("progress_units"))
            reward_state = {r.get("id"): r for r in mine.get("rewards") or [] if isinstance(r, dict)}
            starts, ends = parse_time(raw["starts_at"]), parse_time(raw["ends_at"])
            drops = []
            for r in raw.get("rewards") or []:
                required = _minutes(r.get("required_units"))
                state = reward_state.get(r["id"], {})
                claimed = bool(state.get("claimed") or state.get("is_claimed")
                               or str(state.get("status", "")).lower() == "claimed")
                if "progress_units" in state:
                    current = _minutes(state["progress_units"])
                elif isinstance(state.get("progress"), (int, float)) and state["progress"] <= 1:
                    current = round(state["progress"] * required)
                else:
                    current = done_units
                drops.append({
                    "id": r["id"],
                    "rewards": r.get("name") or "reward",
                    "required": required,
                    "current": required if claimed else min(current, required),
                    "claimed": claimed,
                    "instance_id": None,
                    "starts": starts,
                    "ends": ends,
                    "preconditions": [],
                })
            # Kick hands rewards out in order as minutes add up; show them that way.
            drops.sort(key=lambda d: d["required"])
            channels = raw.get("channels") or []
            campaigns.append({
                "id": raw["id"],
                "name": " ".join((raw.get("name") or "").split()),
                "game": category.get("name") or "?",
                "game_id": str(category.get("id")),
                "slug": category.get("slug"),
                "linked": True,  # Kick doesn't say; the campaign page has the Connect button
                "link_url": raw.get("connect_url") or raw.get("url") or DROPS_URL,
                "status": "EXPIRED" if str(raw.get("status")).lower() == "expired" else "ACTIVE",
                "starts": starts,
                "ends": ends,
                "acl": [
                    {"login": ch["slug"].lower(), "name": (ch.get("user") or {}).get("username") or ch["slug"],
                     "channel_id": ch.get("id")}
                    for ch in channels if ch.get("slug")
                ],
                "drops": drops,
            })
        except (KeyError, TypeError, ValueError, AttributeError):
            continue  # one odd campaign shouldn't hide the rest
    return campaigns


class Kick:
    """One Kick account."""

    def __init__(self, auth_path):
        self.auth_path = auth_path
        self.auth = json.loads(auth_path.read_text("utf-8")) if auth_path.exists() else {}
        self.progress_raw = None   # last progress answer, for --kick-diagnose

    @property
    def token(self):
        return self.auth.get("token", "")

    @property
    def login(self):
        return self.auth.get("username") or self.auth_path.stem

    def _get(self, url, *, auth=True):
        status, _, body = http("GET", url, headers=_headers(self.token if auth else None))
        if status in (401, 403) and auth:
            raise KickAuthError(f"Kick refused the saved login ({status})")
        if status != 200:
            raise KickError(f"{url.split('?')[0]} answered {status}")
        return _json(status, body, url.split("/api/")[-1].split("?")[0])

    # ---------- login ----------

    def whoami(self):
        """The username the token belongs to. Raises KickAuthError if it doesn't work."""
        for url in USER_URLS:
            try:
                data = self._get(url)
            except KickAuthError:
                continue
            except KickError:
                continue
            user = data.get("data", data) if isinstance(data, dict) else {}
            name = user.get("username") or (user.get("user") or {}).get("username")
            if name:
                return name
        # Some accounts only answer on the drops endpoints; if those accept the token, it's good.
        self.progress()
        return None

    def save(self):
        self.auth_path.parent.mkdir(parents=True, exist_ok=True)
        self.auth_path.write_text(json.dumps(self.auth, indent=2), "utf-8")

    # ---------- drops ----------

    def progress(self):
        """campaign id -> your progress on it."""
        data = self._get(PROGRESS_URL)
        self.progress_raw = data
        items = data.get("data") if isinstance(data, dict) else data
        if isinstance(items, dict):
            items = items.get("campaigns") or items.get("progress") or []
        result = {}
        for item in items or []:
            if isinstance(item, dict):
                cid = item.get("id") or item.get("campaign_id")
                if cid:
                    result[cid] = item
        return result

    def campaigns(self):
        return build_campaigns(campaigns_raw(), self.progress())

    def claim(self, campaign_id, reward_id):
        status, _, body = http("POST", CLAIM_URL, headers=_headers(self.token),
                               json_body={"campaign_id": campaign_id, "reward_id": reward_id})
        if status in (401, 403):
            raise KickAuthError(f"Kick refused the saved login ({status})")
        if status in (200, 201, 204):
            return True
        return "already" in body.lower() and "claim" in body.lower()

    # ---------- streams ----------

    def channel(self, slug):
        """Channel info with its live stream, or None if Kick doesn't know the channel."""
        try:
            data = self._get(CHANNEL_URL.format(urllib.parse.quote(slug)), auth=False)
        except KickError:
            return None
        live = data.get("livestream") or {}
        if not live.get("is_live"):
            return {"channel_id": data.get("id"), "login": slug, "live": None}
        categories = live.get("categories") or []
        return {
            "channel_id": data.get("id"),
            "login": slug,
            "live": {
                "channel_id": data.get("id"),
                "livestream_id": live.get("id"),
                "login": slug,
                "name": (data.get("user") or {}).get("username") or slug,
                "game_id": str(categories[0]["id"]) if categories else None,
                "title": live.get("session_title") or "",
            },
        }

    def live_stream(self, slug):
        info = self.channel(slug)
        return info and info["live"]

    def category_streams(self, category_id, limit=24):
        """Live streams of a category, most viewers first; titles mentioning drops come first."""
        query = urllib.parse.urlencode({"limit": limit, "sort": "viewer_count_desc",
                                        "category_id": category_id})
        data = self._get(f"{LIVESTREAMS_URL}?{query}", auth=False)
        streams = []
        for s in ((data.get("data") or {}).get("livestreams") or []):
            ch = s.get("channel") or {}
            if not ch.get("slug"):
                continue
            streams.append({
                "channel_id": ch.get("id"),
                "livestream_id": None,  # looked up when picked (this list gives a different ID)
                "login": ch["slug"].lower(),
                "name": ch.get("username") or ch["slug"],
                "game_id": str((s.get("category") or {}).get("id")),
                "title": s.get("title") or "",
            })
        streams.sort(key=lambda s: "drop" not in s["title"].lower())
        return streams

    def viewer_token(self):
        headers = {**_headers(self.token), "X-CLIENT-TOKEN": CLIENT_TOKEN}
        status, _, body = http("GET", WS_TOKEN_URL, headers=headers)
        if status in (401, 403):
            raise KickAuthError(f"Kick refused the saved login ({status})")
        if status != 200:
            raise KickError(f"Kick's viewer token answered {status}")
        token = (_json(status, body, "viewer token").get("data") or {}).get("token")
        if not token:
            raise KickError("Kick didn't hand out a viewer token")
        return token


class ViewerSocket:
    """Kick's 'I'm watching this channel' websocket, kept up with pings.

    Minimal websocket client (text frames only) so Droppa needs nothing beyond Python."""

    PING_EVERY = 15
    HANDSHAKE_EVERY = 60

    def __init__(self, kick):
        self.kick = kick
        self.sock = None
        self.channel_id = None
        self.livestream_id = None
        self.last_ping = 0.0
        self.last_handshake = 0.0

    # ----- frames -----

    def _send(self, obj, opcode=0x1):
        payload = json.dumps(obj, separators=(",", ":")).encode() if obj is not None else b""
        mask = os.urandom(4)
        n = len(payload)
        if n < 126:
            header = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            header = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            header = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
        self.sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _read_exact(self, n):
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("Kick closed the viewer connection")
            data += chunk
        return data

    def _drain(self):
        """Reads whatever Kick sent (pongs, pings) without waiting."""
        self.sock.settimeout(0.5)
        try:
            while True:
                first, second = self._read_exact(2)
                n = second & 0x7F
                if n == 126:
                    n = struct.unpack("!H", self._read_exact(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", self._read_exact(8))[0]
                payload = self._read_exact(n)
                opcode = first & 0x0F
                if opcode == 0x8:
                    raise ConnectionError("Kick closed the viewer connection")
                if opcode == 0x9:  # websocket ping -> pong
                    self.sock.sendall(struct.pack("!BB", 0x8A, 0x80) + os.urandom(4))
                del payload
        except (socket.timeout, TimeoutError):
            pass
        finally:
            if self.sock:
                self.sock.settimeout(20)

    # ----- connection -----

    def _connect(self):
        token = self.kick.viewer_token()
        raw = socket.create_connection((WS_HOST, 443), timeout=20)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=WS_HOST)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET {WS_PATH.format(token)} HTTP/1.1\r\nHost: {WS_HOST}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            f"Origin: https://kick.com\r\nUser-Agent: {USER_AGENT}\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self.sock.recv(4096)
            if not chunk:
                break
            response += chunk
        if b" 101 " not in response.split(b"\r\n", 1)[0]:
            status = response.split(b"\r\n", 1)[0].decode(errors="replace")
            self.close()
            raise KickError(f"Kick refused the viewer connection ({status or 'no answer'})")
        self.last_handshake = 0.0

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def watch(self, stream):
        """Start (or switch to) watching this stream."""
        if stream["channel_id"] != self.channel_id:
            self.close()
        self.channel_id = stream["channel_id"]
        self.livestream_id = stream.get("livestream_id")

    def keep_alive(self):
        """Call every few seconds while watching. True if Kick still has us in the channel."""
        if self.channel_id is None:
            return False
        try:
            if self.sock is None:
                self._connect()
            now = time.time()
            if now - self.last_handshake >= self.HANDSHAKE_EVERY:
                self._send({"type": "channel_handshake",
                            "data": {"message": {"channelId": str(self.channel_id)}}})
                if self.livestream_id:
                    self._send({"type": "user_event", "data": {"message": {
                        "name": "tracking.user.watch.livestream",
                        "channel_id": self.channel_id,
                        "livestream_id": self.livestream_id,
                    }}})
                self.last_handshake = now
            if now - self.last_ping >= self.PING_EVERY:
                self._send({"type": "ping"})
                self.last_ping = now
            self._drain()
            return True
        except (OSError, ConnectionError, ssl.SSLError, NetworkError, KickError):
            self.close()
            return False

    def stop(self):
        self.close()
        self.channel_id = self.livestream_id = None
