"""Keeps Droppa up to date from its GitHub releases.

Publishing a new release (publish.bat) is all it takes: every copy checks the latest
release now and then, downloads the new .exe, checks it against GitHub's SHA-256,
swaps it in for the running one and restarts.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "2.1.0"  # bump this before publish.bat
REPO = "traditionalstyle13/broseidons-twitch-droppa"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
USER_AGENT = f"BroseidonsTwitchDroppa/{VERSION}"

FROZEN = getattr(sys, "frozen", False)  # running as the .exe (only then can it replace itself)
EXE = Path(sys.executable)
NEW_EXE = EXE.with_name(EXE.name + ".new")
OLD_EXE = EXE.with_name(EXE.name + ".old")


class UpdateError(Exception):
    pass


def version_tuple(text):
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def check():
    """The latest release if it's newer than this copy, else None."""
    request = urllib.request.Request(LATEST_API, headers={
        "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json",
    })
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            release = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None  # nothing published yet
        raise UpdateError(f"GitHub answered {e.code}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise UpdateError(f"couldn't reach GitHub ({e})") from e

    tag = release.get("tag_name") or ""
    if not tag or version_tuple(tag) <= version_tuple(VERSION):
        return None
    asset = next((a for a in release.get("assets") or [] if a["name"].lower().endswith(".exe")), None)
    if asset is None:
        return None  # a release without an .exe isn't for us
    digest = asset.get("digest") or ""
    return {
        "version": tag.lstrip("vV"),
        "notes": (release.get("body") or "").strip(),
        "page": release.get("html_url") or RELEASES_PAGE,
        "url": asset["browser_download_url"],
        "size": asset.get("size"),
        "sha256": digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else None,
    }


def download(release, on_progress=None):
    """Downloads the new .exe next to the running one and checks it. on_progress(percent)."""
    request = urllib.request.Request(release["url"], headers={"User-Agent": USER_AGENT})
    sha = hashlib.sha256()
    done = 0
    try:
        with urllib.request.urlopen(request, timeout=60) as response, NEW_EXE.open("wb") as out:
            total = release["size"] or int(response.headers.get("Content-Length") or 0)
            while chunk := response.read(256 * 1024):
                out.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if on_progress and total:
                    on_progress(min(100, round(100 * done / total)))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        NEW_EXE.unlink(missing_ok=True)
        raise UpdateError(f"download failed ({e})") from e

    problem = None
    if release["size"] and done != release["size"]:
        problem = f"got {done} bytes instead of {release['size']}"
    elif release["sha256"] and sha.hexdigest() != release["sha256"]:
        problem = "it doesn't match GitHub's checksum"
    else:
        with NEW_EXE.open("rb") as f:
            if f.read(2) != b"MZ":
                problem = "it isn't a Windows program"
    if problem:
        NEW_EXE.unlink(missing_ok=True)
        raise UpdateError(f"the download looks wrong: {problem}")


def install_and_restart(before_restart=None):
    """Swaps in the downloaded .exe and starts it. Doesn't return if it worked."""
    if not FROZEN:
        raise UpdateError("only the .exe can update itself")
    OLD_EXE.unlink(missing_ok=True)
    EXE.replace(OLD_EXE)  # Windows lets a running program be renamed, not overwritten
    try:
        NEW_EXE.replace(EXE)
    except OSError as e:
        OLD_EXE.replace(EXE)
        raise UpdateError(f"couldn't swap in the new version ({e})") from e
    if before_restart:
        before_restart()
    # A fresh environment, so the new .exe unpacks itself instead of reusing our files.
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    subprocess.Popen([str(EXE), "--after-update"], env=env, close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    os._exit(0)


def clean_up():
    """Removes the previous version left behind by an update (it may still be closing)."""
    if not FROZEN:
        return
    for _ in range(20):
        try:
            OLD_EXE.unlink(missing_ok=True)
            NEW_EXE.unlink(missing_ok=True)
            return
        except OSError:
            time.sleep(0.5)
