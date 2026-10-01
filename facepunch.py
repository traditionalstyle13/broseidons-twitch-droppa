"""Reads the Rust skin streamers from Facepunch's drops page (twitch.facepunch.com).

Twitch no longer gives app clients a full list of campaigns, so this is how Droppa
knows which streamers hand out Rust skins - even before they go live.
"""
import re

from twitch import http

FACEPUNCH_URL = "https://twitch.facepunch.com/"


class FacepunchError(Exception):
    pass


def skin_streamers():
    """Twitch logins listed under 'Streamer Drops'."""
    status, _, html = http("GET", FACEPUNCH_URL, headers={"User-Agent": "Mozilla/5.0"})
    if status != 200:
        raise FacepunchError(f"page answered {status}")
    start = html.find("Streamer Drops")
    if start < 0:
        raise FacepunchError("no 'Streamer Drops' section")
    end = html.find("Drops Metrics", start)
    section = html[start:end if end > 0 else None]
    logins = re.findall(
        r'href="https://www\.twitch\.tv/([A-Za-z0-9_]+)"[^>]*class="streamer-info"', section
    )
    if not logins:
        raise FacepunchError("no streamers found in the 'Streamer Drops' section")
    return list(dict.fromkeys(login.lower() for login in logins))
