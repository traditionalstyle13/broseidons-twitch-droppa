<p align="center">
  <img src="docs/screenshot.png" alt="Broseidons Twitch Droppa" width="900">
</p>

# 🔱 Broseidons Twitch Droppa

**Free Twitch drops while you do nothing.** Droppa earns Twitch drops (skins, crates, emotes and other in-game items) for any game on Twitch, and claims them for you automatically. You tick the games you want in its window, and Droppa finds the streams, earns the drops, claims them, and pops up a message when each one lands.

It never plays video or sound, so it barely uses your internet, CPU or memory.

**[⬇ Download the latest version](https://github.com/traditionalstyle13/broseidons-twitch-droppa/releases/latest/download/Broseidons-Twitch-Droppa.zip)** · Windows 10 / 11 · nothing to install

---

## What's new in 2.0

| | |
|---|---|
| 🎮 **Every game, not just Rust** | Droppa shows every game with Twitch drops right now (about 90 at a time) and farms whichever ones you tick. |
| 🖥️ **A proper window** | Pick games with checkboxes, see each game's rewards and your progress, watch live progress bars per account, and read the log. Replaces the old console. |
| 🔄 **Updates itself** | Droppa checks GitHub for new versions and installs them on its own, restarting where it left off. You never need to ask for a new zip again. |
| 📡 **Works with Twitch's October 2026 changes** | Twitch changed how watch time is counted (Oct 9) and hid its list of drops from apps like Droppa (Sept 18). Droppa handles both. |
| 👥 **Several accounts** | One window farms as many Twitch accounts as you like, each with its own progress bar. |
| ⏸️ **Pause / Resume** | Stop farming for a while without closing Droppa. |
| 🔱 **Broseidon's look** | Deep-sea dark theme, gold trident, animated waves. |

---

## Getting started (about 2 minutes, once)

1. **Download** [Broseidons-Twitch-Droppa.zip](https://github.com/traditionalstyle13/broseidons-twitch-droppa/releases/latest/download/Broseidons-Twitch-Droppa.zip) and unzip it somewhere permanent, for example `C:\Users\<you>\Droppa`. Droppa saves its files next to itself, so don't run it from inside the zip.

2. **Start** `Broseidons Twitch Droppa.exe`.
   If Windows says *"Windows protected your PC"*, click **More info → Run anyway**. That warning appears for any program that isn't signed by a big company.

3. **Log in to Twitch.** A Twitch page opens, and a gold bar in Droppa shows a code like `ABCDWXYZ`. Enter it on that page (there's a **Copy code** button) and click **Activate**. Twitch calls it a "Smart TV" login, which is expected. You only do this once.

4. **Pick your games.** The **Games with drops** list fills in after a few seconds. Tick the games you want, or tick **Farm every game that has drops**. Changes apply right away.

5. **Link your game accounts.** Twitch only gives drops to game accounts linked to your Twitch account. If a game says **⚠ account not linked**, click it, then double-click its campaign on the right. That opens the page where you click **Connect**. You can also do this at [twitch.tv/drops/campaigns](https://www.twitch.tv/drops/campaigns).

That's it. Leave Droppa open; minimizing it is fine.

---

## Using the window

### Now farming
One card per Twitch account, showing who it's watching, which reward, a progress bar, and when it'll be done (`6/30 min · 24 min left (done ~12:47)`).

| Button | What it does |
|---|---|
| 🎁 **My drops on Twitch** | Opens your real drops inventory on Twitch, handy for double-checking progress. |
| ‖ **Pause** / ▶ **Resume** | Stops watching for a while without closing Droppa. |
| ＋ **Add Twitch account** | Logs in another account to farm at the same time ([see below](#more-than-one-twitch-account)). |

### Games with drops
Every game that has drops right now. Tick a game to farm it. Next to each game:

| Shows | Means |
|---|---|
| `2 campaigns · ends Oct 20` | Drops running now. |
| `⏳ starts Oct 24` | Coming soon. Tick it now and Droppa starts by itself when it begins. |
| `⚠ account not linked` | Link your game account first (step 5). |
| `✓ all claimed` | You already have everything. |

- **Search** narrows the list.
- **Game not listed?** Type a game's exact Twitch category name and click **Add**. Droppa starts on it as soon as it has drops.

### Rewards
Click a game to see every campaign and reward, with your progress (`14 / 60 min (23%)`) and end dates.
- Campaigns marked **📺 hJune, hutnik** only count on those streamers. Droppa watches them first.
- **📺 any drops stream** means any stream of that game with drops turned on counts.
- Watching a streamer for their drop also counts toward that game's general drops at the same time.
- **Double-click a campaign** to open its Twitch page (and link your account there).

### Captain's Log
What Droppa is doing. Claims are green, problems are red, and stream switches are gold. Everything is also saved to `droppa.log`.

---

## Updates

Droppa keeps itself up to date from this repo's [releases](https://github.com/traditionalstyle13/broseidons-twitch-droppa/releases):

- A few seconds after starting, and then every 12 hours, it checks for a newer version.
- When there is one, it downloads it, **checks it against GitHub's SHA-256 checksum**, swaps it in, and restarts. A pop-up tells you. You stay logged in and keep your picked games.
- Want it right away? A blue bar appears with **⬇ Update now** and **What's new**.
- Rather approve updates yourself? Set `"auto_update": false` in `settings.json`. The blue bar then just asks.

> **On version 1.0.0?** That version can't update itself. Download the zip above once, close the old Droppa, and replace the old `.exe` with the new one (keep your other files so you stay logged in). From 2.0.0 on, updates are automatic.

---

## More than one Twitch account

One Droppa window can farm several accounts at once. They all farm the games you ticked.

1. Click **＋ Add Twitch account**.
2. A Twitch page opens with a code in the gold bar. **That page must be logged in as the account you're adding.** If your browser is logged in as a different account, open the link in a private/incognito window.
3. Link that account's game accounts too. Drops go to whichever game account is linked to each Twitch account.

It starts farming on the new account within a minute. To remove an account, close Droppa, delete its file from the `accounts` folder, and start Droppa again.

---

## Kick drops

The **Kick** tab farms Kick drops the same way: tick games, watch progress, rewards are claimed for you.

1. Click **＋ Connect Kick account** on the Kick tab.
2. Kick has no code login like Twitch, so Droppa uses your browser's Kick login: log in at kick.com, press **F12** → **Application** (Chrome/Edge) or **Storage** (Firefox) → **Cookies** → `https://kick.com`, copy the value of `session_token` and paste it into Droppa.
3. Connect your game accounts on each campaign's page (double-click a campaign on the Kick tab).

That token works like a password: it's kept only in `accounts\kick`. Logging out on kick.com stops it working; then connect again with a fresh one. Kick games you pick are saved as `kick_games` / `kick_all_games` in `settings.json`. **Pause** pauses both Twitch and Kick.

---

## Tips

- **Don't let your PC sleep.** Settings → System → Power → set *"Put my device to sleep"* to **Never** (turning the screen off is fine).
- **One farmer per account.** Don't run Droppa on two PCs with the same Twitch account, or alongside other farmers (TwitchDropsMiner, browser extensions). They confuse Twitch's progress tracking. Droppa refuses to open twice on the same PC.
- **Never share the `accounts` folder.** It holds your Twitch logins. Send friends the download link instead.
- **Start with Windows (optional):** press **Win + R**, type `shell:startup`, and put a shortcut to the `.exe` in the folder that opens.

---

## Settings

The window saves everything for you. `settings.json` (next to the `.exe`) also has a few extras. Close Droppa before editing it; if you break the file, delete it and Droppa makes a fresh one.

| Setting | Default | What it does |
|---|---|---|
| `games` | `[]` | The games you ticked (Twitch category names). |
| `all_games` | `false` | Farm every game that has drops. |
| `auto_update` | `true` | Install new versions from GitHub by itself. |
| `check_for_updates_every_hours` | `12` | How often to check for new Droppa versions and Twitch changes. |
| `auto_apply_twitch_fixes` | `true` | Let Droppa fix itself when Twitch changes small things. |
| `extra_streamers` | `[]` | Streamers with their own drops. Only needed if the drops list can't be read. |

---

## Troubleshooting

| Problem | Fix |
|---|---|
| The login code expired | Droppa gets a fresh one by itself. Use the newest code in the gold bar. |
| "That code was approved by 'X', not 'Y'" | The Twitch page was logged in as the wrong account. Enter the new code in a private window logged in as Y. |
| My game isn't in the list | It has no drops right now. Add it with **Game not listed?** and Droppa starts when drops appear. |
| A game isn't progressing | Make sure your game account is linked. Droppa can only tell whether a game is linked once you've started it, so it assumes the others are. After 20 minutes without progress it warns you. |
| Progress bar not moving | Check **My drops on Twitch**. Make sure no other farmer runs on the same account. |
| "Droppa is already running" | It's open somewhere; check the taskbar. |
| No pop-ups | Windows Settings → System → Notifications, and make sure Focus / Do not disturb isn't on. |
| Something else | Send `droppa.log` (**not** the `accounts` folder) to whoever gave you Droppa. Problems Droppa notices are also written to `ALERTS.txt`. |

**Stopping:** close the window or click **Pause**. Progress is saved on Twitch, so nothing is lost. **Removing:** close Droppa and delete its folder; it doesn't install anything.

---

## How it works

- **Logging in** uses Twitch's TV-style device login, so Droppa never sees your password. The login is stored only in the `accounts` folder on your PC.
- **Finding drops:** Since Sept 2026 Twitch hides its full list of drops from apps. Droppa reads the public list at [twitch-drops-api.sunkwi.com](https://twitch-drops-api.sunkwi.com/v2/drops) (also used by TwitchDropsMiner forks), and uses Twitch's own list whenever Twitch provides it. Your own progress and claims always come straight from Twitch. If neither list is available, Droppa asks live streams of your ticked games what they offer.
- **Watching:** Since Oct 2026 Twitch only counts watch time the video servers see. Droppa asks for the newest few seconds of the lowest-quality stream every 20 seconds, without downloading the video itself. This is the same method [TwitchDropsMiner](https://github.com/DevilXD/TwitchDropsMiner) uses.
- **Staying working:** Droppa compares itself with TwitchDropsMiner twice a day. When Twitch changes small things (request IDs, app versions), Droppa fixes itself. Bigger changes ship as a new release, which installs itself.
- **Who it talks to:** Twitch, Kick (only when a Kick account is connected), `twitch-drops-api.sunkwi.com` and `twitch.facepunch.com` (download only, they never receive anything about you), and GitHub (update checks and new versions).

> ⚠️ Automated watching is against Twitch's rules. Accounts rarely get in trouble for drop farming, but it's your account and your call.

---

## For developers

| File | What it is |
|---|---|
| `droppa.py` | Main program: finding drops, choosing streams, settings, accounts, update loop |
| `gui.py` | The window (tkinter): game picker, progress cards, login bar, update bar, log |
| `twitch.py` | Everything that talks to Twitch: login, GQL, drops list, watch signal, claiming |
| `updater.py` | GitHub release check, verified download, in-place swap and restart. **`VERSION` lives here.** |
| `watchdog.py` | Notices Twitch changes, applies TwitchDropsMiner's new values, raises alerts |
| `kick.py` | Everything that talks to Kick: drops list, progress, claiming, the viewer socket |
| `facepunch.py` | Rust skin streamers from twitch.facepunch.com (backup only) |
| `notify.py` | Windows pop-ups |
| `ops.json` | Twitch request IDs and client details |
| `trident.ico` | Window and `.exe` icon |

**Run from source** (Python 3.13 with tkinter, no other packages):

```
python droppa.py              the window
python droppa.py --console    the console view
python droppa.py --diagnose   show what Twitch's drops list returns
python droppa.py --kick-diagnose  show what Kick returns for your Kick account
python droppa.py --check      compare with TwitchDropsMiner
python droppa.py --sync       apply TwitchDropsMiner's new values now
```

**Build:** `build.bat` puts a standalone `dist\Broseidons Twitch Droppa.exe` together with PyInstaller (installed into a private `build-env`).

**Release** (everyone's copy updates itself):

1. Bump `VERSION` in `updater.py` (and `version` in `ops.json` if you changed its values).
2. Commit and push.
3. Run `publish.bat`. It builds, makes the friends' zip, asks for a one-line "what's new", and creates the GitHub release with `gh`. Every release needs an `.exe` asset; its SHA-256 is checked before installing.
