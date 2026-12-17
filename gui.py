"""The Droppa window: pick games, see what each account is farming, log in, read the log.

The farming runs on other threads. They call add/status/progress/print/login_code/login_done
(the same methods as droppa.Console); those only queue the change, and the window
applies it on its own thread.
"""
import math
import queue
import re
import sys
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk

from twitch import HERE, utcnow

TITLE = "Broseidons Twitch Droppa"
INVENTORY_URL = "https://www.twitch.tv/drops/inventory"
CAMPAIGNS_URL = "https://www.twitch.tv/drops/campaigns"
KICK_INVENTORY_URL = "https://kick.com/drops/inventory"
KICK_DROPS_URL = "https://kick.com/drops"
KICK_PREFIX = "kick/"   # Kick accounts arrive as "kick/<name>" (see droppa.KickDroppa)
ICON_PATH = Path(getattr(sys, "_MEIPASS", HERE)) / "trident.ico"
CHECKED, UNCHECKED = "☑", "☐"
MAX_LOG_LINES = 1000

# Broseidon's colours: deep sea, gold trident, Twitch purple.
ABYSS = "#0b111d"      # window background
DEEP = "#121a2b"       # panels
SHOAL = "#1a2438"      # cards, inputs, rows
REEF = "#26324b"       # borders, hover
FOAM = "#e8ecf4"       # text
MIST = "#8892a8"       # quiet text
GOLD = "#f2c14e"
GOLD_DARK = "#b8860b"
SEA = "#2fa8d8"
SEA_DARK = "#145b7d"
PURPLE = "#9147ff"
PURPLE_DARK = "#772ce8"
GREEN = "#3ddc84"
RED = "#ff6b6b"
KICK = "#53fc18"       # Kick green
KICK_DARK = "#3cc30c"

FONT = "Segoe UI"
MONO = "Consolas"


def when(dt):
    return dt.astimezone().strftime("%b %d, %H:%M")


def day(dt):
    return dt.astimezone().strftime("%b %d")


def trident_polygons(x, y, size):
    """Broseidon's trident as polygons ([x1, y1, x2, y2, ...]) filling a size × size box."""
    shapes = [
        [41, 12, 50, 0, 59, 12],                        # middle tip
        [46, 12, 54, 12, 54, 52, 46, 52],               # middle prong
        [13, 20, 22, 5, 31, 20],                        # left tip
        [18, 20, 26, 20, 26, 34, 18, 34],               # left prong
        [69, 20, 78, 5, 87, 20],                        # right tip
        [74, 20, 82, 20, 82, 34, 74, 34],               # right prong
        [18, 32, 26, 32, 30, 40, 70, 40, 74, 32, 82, 32,
         80, 46, 62, 52, 38, 52, 20, 46],               # curved crossbar
        [46, 50, 54, 50, 54, 90, 46, 90],               # shaft
        [43, 56, 57, 56, 57, 60, 43, 60],               # grip bands
        [43, 82, 57, 82, 57, 86, 43, 86],
        [50, 86, 56, 93, 50, 100, 44, 93],              # pommel
    ]
    scale = size / 100
    return [[(v * scale) + (x if i % 2 == 0 else y) for i, v in enumerate(shape)] for shape in shapes]


def mix(a, b, t):
    """Colour between a and b (t from 0 to 1)."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


class Header(tk.Canvas):
    """Gradient sea, a glowing gold trident rising from moving waves, and the title."""

    HEIGHT = 112

    def __init__(self, parent, version):
        super().__init__(parent, height=self.HEIGHT, highlightthickness=0, background=ABYSS)
        self.version = version
        self.phase = 0.0
        self.claimed = 0
        self.bind("<Configure>", lambda e: self.draw())
        self.after(60, self._animate)

    def _animate(self):
        self.phase += 0.12
        self._draw_waves()
        self.after(60, self._animate)

    def draw(self):
        self.delete("all")
        width, height = self.winfo_width(), self.HEIGHT
        for row in range(0, height, 2):  # night sky into deep water
            self.create_rectangle(0, row, width, row + 2, outline="",
                                  fill=mix("#0d1526", "#0a2a3f", row / height))
        # glow behind the trident
        for i, r in enumerate(range(48, 12, -6)):
            self.create_oval(64 - r, 50 - r, 64 + r, 50 + r, outline="",
                             fill=mix("#0c1a2c", "#4a3a12", (i + 1) / 7))
        for shape in trident_polygons(30, 14, 68):
            self.create_polygon(shape, fill=GOLD, outline=GOLD_DARK, width=1)
        self.create_text(128, 30, anchor="w", text="BROSEIDONS", fill=GOLD,
                         font=(FONT, 24, "bold"))
        self.create_text(130, 62, anchor="w", text="TWITCH  DROPPA", fill=FOAM,
                         font=(FONT, 13, "bold"))
        self.create_text(130, 84, anchor="w", text="Free drops while you do nothing",
                         fill=MIST, font=(FONT, 9, "italic"))
        self.create_text(width - 18, 22, anchor="e", text=f"v{self.version}", fill=MIST, font=(FONT, 9))
        self.counter = self.create_text(width - 18, 92, anchor="e", fill=GREEN, font=(FONT, 10, "bold"),
                                        text=self._counter_text())
        self._draw_waves()

    def _draw_waves(self):
        self.delete("wave")
        width, height = self.winfo_width(), self.HEIGHT
        if width < 2:
            return
        for layer, (color, base, amp, speed) in enumerate(
                ((SEA_DARK, height - 18, 4, 1.0), (SEA, height - 10, 3, -1.4), ("#7fd3f0", height - 4, 2, 0.8))):
            points = []
            for x in range(-10, width + 20, 12):
                points += [x, base + amp * math.sin(x / 26 + self.phase * speed + layer)]
            points += [width + 20, height + 4, -10, height + 4]
            self.create_polygon(points, fill=color, outline="", smooth=True, tags="wave")
        if hasattr(self, "counter"):
            self.tag_raise(self.counter)

    def _counter_text(self):
        if not self.claimed:
            return ""
        return f"🔱 {self.claimed} drop{'s' if self.claimed > 1 else ''} claimed this session"

    def add_claim(self):
        self.claimed += 1
        self.itemconfigure(self.counter, text=self._counter_text())


class AccountCard(tk.Frame):
    """One account: who it's watching, which reward, and a progress bar."""

    def __init__(self, parent, account, accent=GOLD):
        super().__init__(parent, background=SHOAL, padx=12, pady=8,
                         highlightthickness=1, highlightbackground=REEF)
        self.columnconfigure(1, weight=1)
        tk.Label(self, text="🔱", background=SHOAL, foreground=accent, font=(FONT, 14)).grid(
            row=0, column=0, rowspan=2, padx=(0, 10))
        self.title = tk.Label(self, text=account, background=SHOAL, foreground=accent,
                              font=(FONT, 11, "bold"), anchor="w")
        self.title.grid(row=0, column=1, sticky="w")
        self.detail = tk.Label(self, text="Logging in...", background=SHOAL, foreground=MIST,
                               font=(FONT, 10), anchor="w")
        self.detail.grid(row=1, column=1, sticky="we")
        bar_style = "Kick.Horizontal.TProgressbar" if accent == KICK else "Gold.Horizontal.TProgressbar"
        self.bar = ttk.Progressbar(self, style=bar_style, maximum=100, length=260)
        self.bar.grid(row=0, column=2, sticky="e", padx=(12, 0))
        self.eta = tk.Label(self, text="", background=SHOAL, foreground=FOAM, font=(FONT, 9), anchor="e")
        self.eta.grid(row=1, column=2, sticky="e", padx=(12, 0))
        self.account = account
        self.bar.grid_remove()

    def show_status(self, text):
        self.title.configure(text=self.account)
        self.detail.configure(text=text or "Looking for drops...", foreground=MIST)
        self.bar.grid_remove()
        self.eta.configure(text="")

    def show_progress(self, channel, game, rewards, minutes, required, eta):
        self.title.configure(text=f"{self.account}  ·  watching {channel}")
        self.detail.configure(text=f"{rewards}   ({game})", foreground=FOAM)
        self.bar.grid()
        self.bar.configure(value=100 * min(minutes, required) / required if required else 100)
        self.eta.configure(text=f"{minutes}/{required} min  ·  {eta}")


class DropsTab:
    """One platform's page (Twitch or Kick): account cards, the games list and the rewards.

    prefix picks the settings: "" uses games/all_games, "kick_" uses kick_games/kick_all_games."""

    def __init__(self, app, parent, *, board, prefix, accent, campaigns_url, platform):
        self.app = app
        self.settings = app.settings
        self.board = board
        self.prefix = prefix
        self.accent = accent
        self.campaigns_url = campaigns_url
        self.platform = platform
        self.board_version = -1
        self.accounts = {}         # account -> its AccountCard
        self.games = {}            # lower name -> game info for the list
        self.campaign_rows = {}    # rewards tree row -> campaign (for "double-click to link")

        self.frame = ttk.Frame(parent, style="Abyss.TFrame")
        self.bar = ttk.Frame(self.frame, style="Abyss.TFrame", padding=(16, 10, 16, 0))
        self.bar.pack(fill="x")
        ttk.Label(self.bar, text="NOW FARMING", style="Section.TLabel").pack(side="left", anchor="s")

        self.accounts_frame = ttk.Frame(self.frame, style="Abyss.TFrame", padding=(16, 6, 16, 4))
        self.accounts_frame.pack(fill="x")
        self.no_accounts = ttk.Label(self.accounts_frame, style="Section.TLabel", foreground=MIST,
                                     text="Logging in..." if not prefix else
                                     "No Kick account connected yet - click 'Connect Kick account'.")
        self.no_accounts.pack(anchor="w")

        panes = ttk.PanedWindow(self.frame, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=16, pady=(8, 0))

        # ----- left: games -----
        left = app._panel(panes, "🎮  Games with drops",
                          f"Tick the games you want {platform} drops for. Changes apply right away.")
        panes.add(left, weight=2)
        self.all_games = tk.BooleanVar(value=bool(self.settings[prefix + "all_games"]))
        ttk.Checkbutton(left, text="Farm every game that has drops", variable=self.all_games,
                        command=self._toggle_all).pack(anchor="w", pady=(0, 6))
        self.search = tk.StringVar()
        search = ttk.Entry(left, textvariable=self.search)
        search.pack(fill="x", pady=(0, 2))
        app._placeholder(search, self.search, "🔍  Search games")

        self.games_tree = app._tree(left, columns=("pick", "game", "info"), show="headings",
                                    selectmode="browse")
        self.games_tree.heading("pick", text="")
        self.games_tree.heading("game", text="GAME", anchor="w")
        self.games_tree.heading("info", text="DROPS", anchor="w")
        self.games_tree.column("pick", width=36, stretch=False, anchor="center")
        self.games_tree.column("game", width=200)
        self.games_tree.column("info", width=180)
        self.games_tree.tag_configure("picked", foreground=accent)
        self.games_tree.tag_configure("off", foreground=MIST)
        self.games_tree.tag_configure("warn", foreground=RED)
        self.games_tree.bind("<Button-1>", self._games_click)
        self.games_tree.bind("<space>", lambda e: self._toggle_game(self.games_tree.focus()))
        self.games_tree.bind("<<TreeviewSelect>>", lambda e: self._draw_rewards())
        self.search.trace_add("write", lambda *_: self._draw_games())

        self.catalog_note = ttk.Label(left, style="Hint.TLabel", wraplength=380, justify="left")
        self.catalog_note.pack(anchor="w")
        add_row = ttk.Frame(left, style="Deep.TFrame")
        add_row.pack(fill="x", pady=(4, 0))
        self.new_game = tk.StringVar()
        entry = ttk.Entry(add_row, textvariable=self.new_game)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda e: self._add_game())
        app._placeholder(entry, self.new_game, f"Game not listed? Type its {platform} name")
        ttk.Button(add_row, text="Add", style="Gold.TButton" if not prefix else "Kick.TButton",
                   command=self._add_game).pack(side="left", padx=(6, 0))

        # ----- right: rewards of the selected game -----
        right = app._panel(panes, "🏆  Rewards", "Click a game to see its rewards.")
        panes.add(right, weight=3)
        self.rewards_title = right.winfo_children()[0]
        self.rewards_hint = right.hint
        self.rewards_tree = app._tree(right, columns=("progress", "ends"), show="tree headings")
        self.rewards_tree.heading("#0", text="CAMPAIGN / REWARD", anchor="w")
        self.rewards_tree.heading("progress", text="PROGRESS", anchor="w")
        self.rewards_tree.heading("ends", text="ENDS", anchor="w")
        self.rewards_tree.column("#0", width=320)
        self.rewards_tree.column("progress", width=200)
        self.rewards_tree.column("ends", width=120, stretch=False)
        self.rewards_tree.tag_configure("campaign", foreground=accent, font=(FONT, 10, "bold"))
        self.rewards_tree.tag_configure("warn", foreground=RED, font=(FONT, 10, "bold"))
        self.rewards_tree.tag_configure("done", foreground=GREEN)
        self.rewards_tree.tag_configure("off", foreground=MIST)
        self.rewards_tree.bind("<Double-1>", self._open_campaign)

    # ---------- accounts ----------

    def card(self, account):
        if account not in self.accounts:
            self.no_accounts.pack_forget()
            name = account[len(KICK_PREFIX):] if account.startswith(KICK_PREFIX) else account
            card = AccountCard(self.accounts_frame, name, accent=self.accent)
            card.pack(fill="x", pady=3)
            self.accounts[account] = card
        return self.accounts[account]

    # ---------- settings ----------

    def _games_setting(self):
        return self.settings[self.prefix + "games"]

    def _save_games(self, games):
        self.settings.update(**{self.prefix + "games": sorted(games, key=str.lower)})
        self.app.on_games_changed()

    def _picked(self):
        return {g.lower() for g in self._games_setting()}

    def _toggle_all(self):
        self.settings.update(**{self.prefix + "all_games": self.all_games.get()})
        self.app.on_games_changed()
        self._draw_games()

    def _toggle_game(self, key):
        if not key or key not in self.games or self.all_games.get():
            return
        name = self.games[key]["name"]
        games = [g for g in self._games_setting() if g.lower() != key]
        if key not in self._picked():
            games.append(name)
        self._save_games(games)
        self._collect_games()
        self._draw_games()

    def _games_click(self, event):
        row = self.games_tree.identify_row(event.y)
        if row and self.games_tree.identify_column(event.x) == "#1":
            self._toggle_game(row)

    def _add_game(self):
        name = self.new_game.get().strip()
        if not name or name.startswith("Game not listed?"):
            return
        if name.lower() not in self._picked():
            self._save_games([*self._games_setting(), name])
            self.app.print(f"Added {name} ({self.platform}). Use the exact name of its {self.platform} category.")
        self.new_game.set("")
        self._collect_games()
        self._draw_games()

    def _open_campaign(self, event):
        campaign = self.campaign_rows.get(self.rewards_tree.identify_row(event.y))
        if campaign:
            webbrowser.open(campaign["link_url"] or self.campaigns_url)

    # ---------- drawing ----------

    def refresh_if_changed(self):
        if self.board.version != self.board_version:
            self.board_version = self.board.version
            self._collect_games()
            self._draw_games()
            self._draw_rewards()

    def _collect_games(self):
        """Groups every account's campaigns by game."""
        by_account, complete = self.board.snapshot()
        games = {}
        for account, campaigns in by_account.items():
            for c in campaigns:
                game = games.setdefault(c["game"].lower(), {"name": c["game"], "campaigns": {}})
                game["campaigns"].setdefault(c["id"], {})[account] = c
        for name in self._games_setting():
            games.setdefault(name.lower(), {"name": name, "campaigns": {}})
        self.games = games
        if not by_account:
            note = (f"Loading the games with drops from {self.platform}..." if not self.prefix or self.accounts
                    else "Connect a Kick account to see Kick's drops.")
        elif complete:
            note = ""
        else:
            note = ("Twitch is hiding its full drops list right now, so only games you picked are "
                    "shown. Add others by name below - Droppa checks again every hour.")
        self.catalog_note.configure(text=note)

    def _game_info(self, game):
        """(text, tag) describing a game's drops."""
        now = utcnow()
        copies = [c for per_account in game["campaigns"].values() for c in per_account.values()
                  if c["ends"] > now]
        if not copies:
            return "no drops right now", "off"
        active = [c for c in copies if c["starts"] <= now < c["ends"]]
        if not active:
            return f"⏳ starts {day(min(c['starts'] for c in copies))}", "off"
        if any(not c["linked"] for c in active):
            return "⚠ account not linked", "warn"
        drops = [d for c in active for d in c["drops"]]
        if drops and all(d["claimed"] for d in drops):
            return "✓ all claimed", "off"
        count = len({c["id"] for c in active})
        return f"{count} campaign{'s' if count > 1 else ''} · ends {day(min(c['ends'] for c in active))}", None

    def _draw_games(self):
        tree = self.games_tree
        selected = tree.selection()
        top = tree.yview()[0]
        tree.delete(*tree.get_children())
        everything = self.all_games.get()
        picked = self._picked()
        search = self.search.get().strip().lower()
        if search.startswith("🔍"):
            search = ""
        now = utcnow()
        shown = 0
        for key in sorted(self.games):
            game = self.games[key]
            if search and search not in key:
                continue
            on = everything or key in picked
            # Kick keeps finished campaigns in its list; hide games with only those, unless picked.
            current = any(c["ends"] > now for per in game["campaigns"].values() for c in per.values())
            if game["campaigns"] and not current and not on:
                continue
            info, info_tag = self._game_info(game)
            tags = ["odd"] if shown % 2 else []
            tags.append("picked" if on else info_tag or "")
            tree.insert("", "end", iid=key, tags=tags,
                        values=(CHECKED if on else UNCHECKED, game["name"], info))
            shown += 1
        if not self.games:
            tree.insert("", "end", iid="__loading", values=("", "Loading..." if not self.prefix or self.accounts
                                                            else "No Kick account yet", ""), tags=("off",))
        keep = [iid for iid in selected if tree.exists(iid)]
        if keep:
            tree.selection_set(keep)
        tree.yview_moveto(top)

    def _draw_rewards(self):
        tree = self.rewards_tree
        tree.delete(*tree.get_children())
        self.campaign_rows = {}
        selected = self.games_tree.selection()
        game = self.games.get(selected[0]) if selected else None
        if not game:
            self.rewards_title.configure(text="🏆  Rewards")
            self.rewards_hint.configure(text="Click a game to see its rewards.")
            return
        self.rewards_title.configure(text=f"🏆  {game['name']}")
        now = utcnow()
        campaigns = [per for per in game["campaigns"].values()
                     if max(c["ends"] for c in per.values()) > now]
        if not campaigns:
            self.rewards_hint.configure(text="No drops for this game right now. Droppa starts by itself "
                                             "when they show up.")
            return
        self.rewards_hint.configure(text="Double-click a campaign to open its page "
                                         "(that's also where you link your game account).")
        many = len(self.accounts) > 1
        campaigns.sort(key=lambda per: min(c["ends"] for c in per.values()))
        for per_account in campaigns:
            first = next(iter(per_account.values()))
            unlinked = [a for a, c in per_account.items() if not c["linked"]]
            if first["starts"] > now:
                state, tags = f"⏳ starts {when(first['starts'])}", ("off",)
            elif unlinked:
                state = "⚠ link your account" + (f" ({', '.join(unlinked)})" if many else "")
                tags = ("warn",)
            elif first["acl"]:
                names = ", ".join(ch["name"] for ch in first["acl"][:3])
                more = f" +{len(first['acl']) - 3}" if len(first["acl"]) > 3 else ""
                state, tags = f"📺 {names}{more}", ("campaign",)
            else:
                state, tags = "📺 any drops stream", ("campaign",)
            row = tree.insert("", "end", text=first["name"], values=(state, when(first["ends"])),
                              open=True, tags=tags)
            self.campaign_rows[row] = first
            if not first["drops"]:
                tree.insert(row, "end", text="   The rewards show up once Droppa has watched a bit",
                            tags=("off",))
            for drop in first["drops"]:
                copies = {a: next((d for d in c["drops"] if d["id"] == drop["id"]), drop)
                          for a, c in per_account.items()}
                parts = []
                for account, d in copies.items():
                    if d["claimed"]:
                        text = "✓ claimed"
                    else:
                        done = min(d["current"], d["required"])
                        percent = round(100 * done / d["required"]) if d["required"] else 100
                        text = f"{done} / {d['required']} min  ({percent}%)"
                    who = account[len(KICK_PREFIX):] if account.startswith(KICK_PREFIX) else account
                    parts.append(f"{who} {text}" if many else text)
                done = all(d["claimed"] for d in copies.values())
                tree.insert(row, "end", text=f"   {drop['rewards']}", values=("  ·  ".join(parts), when(drop["ends"])),
                            tags=("done",) if done else ())


class KickConnectDialog:
    """Asks for the Kick session_token cookie (Kick has no TV-style login like Twitch)."""

    STEPS = (
        "Kick has no code login like Twitch, so Droppa uses your browser's Kick login:\n\n"
        "1.  Log in at kick.com in Chrome, Edge or Firefox (button below).\n"
        "2.  Press F12, open Application (Chrome/Edge) or Storage (Firefox).\n"
        "3.  Cookies  →  https://kick.com  →  find  session_token.\n"
        "4.  Double-click its Value, copy it (Ctrl+C) and paste it here.\n\n"
        "That value is a password for your Kick account: Droppa keeps it only in its\n"
        "accounts\\kick folder on this PC. Never send that folder to anyone.\n"
        "Logging out on kick.com makes it stop working - then paste a fresh one."
    )

    def __init__(self, root, on_token):
        self.on_token = on_token
        win = self.win = tk.Toplevel(root, background=DEEP, padx=20, pady=16)
        win.title("Connect Kick account")
        win.transient(root)
        win.resizable(False, False)
        tk.Label(win, text="Connect a Kick account", background=DEEP, foreground=KICK,
                 font=(FONT, 13, "bold")).pack(anchor="w")
        tk.Label(win, text=self.STEPS, background=DEEP, foreground=FOAM, justify="left",
                 font=(FONT, 10)).pack(anchor="w", pady=(8, 10))
        self.token = tk.StringVar()
        entry = ttk.Entry(win, textvariable=self.token, width=70, show="•")
        entry.pack(fill="x")
        entry.bind("<Return>", lambda e: self._connect())
        entry.focus_set()
        row = tk.Frame(win, background=DEEP)
        row.pack(fill="x", pady=(12, 0))
        ttk.Button(row, text="Connect", style="Kick.TButton", command=self._connect).pack(side="right")
        ttk.Button(row, text="Cancel", command=win.destroy).pack(side="right", padx=8)
        ttk.Button(row, text="Open kick.com", command=lambda: webbrowser.open("https://kick.com")).pack(side="left")
        win.grab_set()

    def _connect(self):
        token = self.token.get().strip()
        if token:
            self.on_token(token)
            self.win.destroy()


class App:
    def __init__(self, *, settings, board, kick_board, on_games_changed, on_pause, on_add_account,
                 on_add_kick_account, on_update, version):
        self.settings = settings
        self.board = board
        self.kick_board = kick_board
        self.on_games_changed = on_games_changed
        self.on_pause = on_pause
        self.on_add_account = on_add_account
        self.on_add_kick_account = on_add_kick_account
        self.on_update = on_update
        self.version = version
        self.release = None        # newer Droppa on GitHub, while one is waiting
        self.events = queue.Queue()
        self.login = None          # (code, url) while a login code is on screen
        self.paused = False

        self.root = tk.Tk()
        self.root.title(f"{TITLE}  v{version}")
        self.root.geometry("1180x820")
        self.root.minsize(900, 640)
        self.root.configure(background=ABYSS)
        try:
            self.root.iconbitmap(default=str(ICON_PATH))
        except tk.TclError:
            pass  # no icon file next to the source - not worth stopping for
        self._style()
        self._build()

    # ---------- called from the farming threads ----------

    def add(self, account):
        self.events.put(("add", account))

    def status(self, account, text):
        self.events.put(("status", account, text))

    def progress(self, account, channel, game, rewards, minutes, required, eta):
        self.events.put(("progress", account, channel, game, rewards, minutes, required, eta))

    def print(self, line):
        self.events.put(("print", line))

    def login_code(self, account, code, url):
        self.events.put(("login", account, code, url))

    def login_done(self):
        self.events.put(("login_done",))

    def update_status(self, release, text, can_install):
        self.events.put(("update", release, text, can_install))

    # ---------- look ----------

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=DEEP, foreground=FOAM, fieldbackground=SHOAL,
                        bordercolor=REEF, lightcolor=DEEP, darkcolor=DEEP, troughcolor=ABYSS,
                        font=(FONT, 10))
        style.configure("Deep.TFrame", background=DEEP)
        style.configure("Abyss.TFrame", background=ABYSS)
        style.configure("TLabel", background=DEEP, foreground=FOAM)
        style.configure("Heading.TLabel", background=DEEP, foreground=GOLD, font=(FONT, 12, "bold"))
        style.configure("Hint.TLabel", background=DEEP, foreground=MIST, font=(FONT, 9))
        style.configure("Section.TLabel", background=ABYSS, foreground=GOLD, font=(FONT, 10, "bold"))

        style.configure("TButton", background=SHOAL, foreground=FOAM, bordercolor=REEF,
                        focuscolor=SHOAL, padding=(12, 6), font=(FONT, 10, "bold"))
        style.map("TButton", background=[("active", REEF), ("pressed", REEF)])
        style.configure("Accent.TButton", background=PURPLE, foreground="white", bordercolor=PURPLE)
        style.map("Accent.TButton", background=[("active", PURPLE_DARK), ("pressed", PURPLE_DARK)])
        style.configure("Gold.TButton", background=GOLD, foreground=ABYSS, bordercolor=GOLD)
        style.map("Gold.TButton", background=[("active", "#ffd76e"), ("pressed", GOLD_DARK)])
        style.configure("Kick.TButton", background=KICK, foreground=ABYSS, bordercolor=KICK)
        style.map("Kick.TButton", background=[("active", KICK_DARK), ("pressed", KICK_DARK)])

        style.configure("TCheckbutton", background=DEEP, foreground=FOAM, indicatorbackground=SHOAL,
                        indicatorforeground=GOLD, focuscolor=DEEP)
        style.map("TCheckbutton", background=[("active", DEEP)],
                  indicatorbackground=[("selected", SHOAL)])
        style.configure("TEntry", fieldbackground=SHOAL, foreground=FOAM, insertcolor=GOLD,
                        bordercolor=REEF, padding=5)
        style.map("TEntry", bordercolor=[("focus", GOLD)])

        style.configure("Treeview", background=SHOAL, fieldbackground=SHOAL, foreground=FOAM,
                        bordercolor=REEF, rowheight=28, font=(FONT, 10))
        style.map("Treeview", background=[("selected", REEF)], foreground=[("selected", GOLD)])
        style.configure("Treeview.Heading", background=DEEP, foreground=MIST, bordercolor=REEF,
                        font=(FONT, 9, "bold"), padding=(6, 4))
        style.map("Treeview.Heading", background=[("active", SHOAL)])
        style.configure("Vertical.TScrollbar", background=SHOAL, troughcolor=DEEP, bordercolor=DEEP,
                        arrowcolor=MIST, lightcolor=SHOAL, darkcolor=SHOAL)
        style.map("Vertical.TScrollbar", background=[("active", REEF)])
        style.configure("Gold.Horizontal.TProgressbar", background=GOLD, troughcolor=ABYSS,
                        bordercolor=REEF, lightcolor="#ffd76e", darkcolor=GOLD_DARK, thickness=14)
        style.configure("Kick.Horizontal.TProgressbar", background=KICK, troughcolor=ABYSS,
                        bordercolor=REEF, lightcolor="#8dff5e", darkcolor=KICK_DARK, thickness=14)
        style.configure("TPanedwindow", background=ABYSS)
        style.configure("Sash", sashthickness=10, background=ABYSS, gripcount=0)

        style.configure("TNotebook", background=ABYSS, bordercolor=REEF, tabmargins=(16, 8, 16, 0))
        style.configure("TNotebook.Tab", background=DEEP, foreground=MIST, bordercolor=REEF,
                        padding=(18, 6), font=(FONT, 10, "bold"))
        style.map("TNotebook.Tab", background=[("selected", SHOAL)],
                  foreground=[("selected", GOLD)], expand=[("selected", (0, 2, 0, 0))])

    def _panel(self, parent, title, subtitle=None):
        frame = ttk.Frame(parent, style="Deep.TFrame", padding=(14, 12))
        ttk.Label(frame, text=title, style="Heading.TLabel").pack(anchor="w")
        if subtitle is not None:
            hint = ttk.Label(frame, text=subtitle, style="Hint.TLabel")
            hint.pack(anchor="w", pady=(0, 6))
            frame.hint = hint
        return frame

    def _tree(self, parent, **options):
        box = ttk.Frame(parent, style="Deep.TFrame")
        box.pack(fill="both", expand=True, pady=4)
        tree = ttk.Treeview(box, **options)
        scroll = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        tree.tag_configure("odd", background="#172034")
        return tree

    # ---------- layout ----------

    def _build(self):
        root = self.root

        self.header = Header(root, self.version)
        self.header.pack(fill="x")

        # Update bar, only shown when GitHub has a newer Droppa.
        self.update_frame = tk.Frame(root, background=SEA_DARK, padx=16, pady=8)
        self.update_text = tk.Label(self.update_frame, background=SEA_DARK, foreground=FOAM,
                                    font=(FONT, 11, "bold"))
        self.update_text.pack(side="left")
        self.update_button = ttk.Button(self.update_frame, text="⬇  Update now", style="Gold.TButton",
                                        command=lambda: self.release and self.on_update(self.release))
        self.update_button.pack(side="right")
        ttk.Button(self.update_frame, text="What's new",
                   command=lambda: self.release and webbrowser.open(self.release["page"])).pack(side="right", padx=8)

        # Login code banner, only shown while a login is waiting.
        self.login_frame = tk.Frame(root, background=GOLD, padx=16, pady=10)
        self.login_text = tk.Label(self.login_frame, background=GOLD, foreground=ABYSS, font=(FONT, 11))
        self.login_text.pack(side="left")
        self.code_label = tk.Label(self.login_frame, background=ABYSS, foreground=GOLD,
                                   font=(MONO, 18, "bold"), padx=12, pady=2)
        self.code_label.pack(side="left", padx=12)
        ttk.Button(self.login_frame, text="Copy code", command=self._copy_code).pack(side="left")
        ttk.Button(self.login_frame, text="Open login page", style="Accent.TButton",
                   command=lambda: self.login and webbrowser.open(self.login[1])).pack(side="left", padx=8)

        self._build_log()

        # Pause covers both tabs; it sits on the tab row's right.
        tabs_box = ttk.Frame(root, style="Abyss.TFrame")
        tabs_box.pack(fill="both", expand=True)
        self.pause_button = ttk.Button(tabs_box, text="‖  Pause", command=self._toggle_pause)
        self.pause_button.place(relx=1.0, x=-16, y=6, anchor="ne")
        self.notebook = ttk.Notebook(tabs_box)
        self.notebook.pack(fill="both", expand=True)

        self.twitch = DropsTab(self, self.notebook, board=self.board, prefix="", accent=GOLD,
                               campaigns_url=CAMPAIGNS_URL, platform="Twitch")
        ttk.Button(self.twitch.bar, text="＋  Add Twitch account", style="Accent.TButton",
                   command=self._add_account).pack(side="right")
        ttk.Button(self.twitch.bar, text="🎁  My drops on Twitch",
                   command=lambda: webbrowser.open(INVENTORY_URL)).pack(side="right", padx=8)
        self.notebook.add(self.twitch.frame, text="  Twitch  ")

        self.kick = DropsTab(self, self.notebook, board=self.kick_board, prefix="kick_", accent=KICK,
                             campaigns_url=KICK_DROPS_URL, platform="Kick")
        ttk.Button(self.kick.bar, text="＋  Connect Kick account", style="Kick.TButton",
                   command=self._add_kick_account).pack(side="right")
        ttk.Button(self.kick.bar, text="🎁  My drops on Kick",
                   command=lambda: webbrowser.open(KICK_INVENTORY_URL)).pack(side="right", padx=8)
        self.notebook.add(self.kick.frame, text="  Kick  ")
        self.pause_button.lift()

    def _build_log(self):
        log_frame = ttk.Frame(self.root, style="Abyss.TFrame", padding=(16, 10, 16, 14))
        log_frame.pack(side="bottom", fill="x")
        ttk.Label(log_frame, text="CAPTAIN'S LOG", style="Section.TLabel").pack(anchor="w")
        box = tk.Frame(log_frame, background=DEEP, highlightthickness=1, highlightbackground=REEF)
        box.pack(fill="x", pady=(4, 0))
        self.log_text = tk.Text(box, height=7, wrap="word", font=(MONO, 9), state="disabled",
                                relief="flat", background=DEEP, foreground=FOAM, padx=10, pady=6,
                                insertbackground=GOLD, selectbackground=REEF, borderwidth=0)
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.log_text.tag_configure("time", foreground=MIST)
        self.log_text.tag_configure("claimed", foreground=GREEN, font=(MONO, 9, "bold"))
        self.log_text.tag_configure("alert", foreground=RED)
        self.log_text.tag_configure("watching", foreground=GOLD)
        self.log_text.tag_configure("kick", foreground=KICK)

    def _placeholder(self, entry, var, text):
        """Grey hint text inside an empty entry box."""
        def show(_=None):
            if not var.get():
                entry.configure(foreground=MIST)
                entry.insert(0, text)
                entry.placeholder = True

        def hide(_=None):
            if getattr(entry, "placeholder", False):
                entry.placeholder = False
                entry.delete(0, "end")
                entry.configure(foreground=FOAM)

        entry.bind("<FocusIn>", hide, add="+")
        entry.bind("<FocusOut>", show, add="+")
        show()

    # ---------- running ----------

    def run(self):
        self.root.after(100, self._pump)
        self.root.mainloop()

    def _pump(self):
        try:
            while True:
                event = self.events.get_nowait()
                getattr(self, "_on_" + event[0])(*event[1:])
        except queue.Empty:
            pass
        self.twitch.refresh_if_changed()
        self.kick.refresh_if_changed()
        self.root.after(250, self._pump)

    def _tab_for(self, account):
        return self.kick if account.startswith(KICK_PREFIX) else self.twitch

    def _on_add(self, account):
        self._tab_for(account).card(account)

    def _on_status(self, account, text):
        self._tab_for(account).card(account).show_status(text)

    def _on_progress(self, account, channel, game, rewards, minutes, required, eta):
        self._tab_for(account).card(account).show_progress(channel, game, rewards, minutes, required, eta)

    def _on_print(self, line):
        self.log_text.configure(state="normal")
        stamp = re.match(r"\[\d\d:\d\d:\d\d\] ", line)
        if stamp:
            self.log_text.insert("end", stamp.group(0), "time")
            line = line[stamp.end():]
        tag = ()
        if "CLAIMED:" in line:
            tag = ("claimed",)
            self.header.add_claim()
        elif "!!" in line or "Crashed" in line or "isn't linked" in line:
            tag = ("alert",)
        elif "Now watching" in line:
            tag = ("kick",) if line.startswith("[Kick") else ("watching",)
        self.log_text.insert("end", line + "\n", tag)
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > MAX_LOG_LINES:
            self.log_text.delete("1.0", f"{lines - MAX_LOG_LINES}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _on_login(self, account, code, url):
        self.login = (code, url)
        who = f" as {account}" if account else ""
        self.login_text.configure(text=f"🔑  Log in to Twitch{who}: on the page that opened, enter")
        self.code_label.configure(text=code)
        self.login_frame.pack(fill="x", after=self.header)
        self.notebook.select(self.twitch.frame)
        self.root.deiconify()
        self.root.lift()

    def _on_update(self, release, text, can_install):
        self.release = release
        self.update_text.configure(text=f"🔱  {text}   (you have v{self.version})")
        if can_install:
            self.update_button.pack(side="right")
            self.update_button.state(["!disabled"])
        else:
            self.update_button.state(["disabled"])
        if not self.update_frame.winfo_ismapped():
            self.update_frame.pack(fill="x", after=self.header)

    def _on_login_done(self):
        self.login = None
        self.login_frame.pack_forget()

    # ---------- buttons ----------

    def _copy_code(self):
        if self.login:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.login[0])

    def _toggle_pause(self):
        self.paused = not self.paused
        self.pause_button.configure(text="▶  Resume" if self.paused else "‖  Pause",
                                    style="Gold.TButton" if self.paused else "TButton")
        self.on_pause(self.paused)

    def _add_account(self):
        self.print("Adding an account - a Twitch login page will open.")
        self.on_add_account()

    def _add_kick_account(self):
        def got_token(token):
            self.print("Checking the Kick login...")
            self.on_add_kick_account(token)
        KickConnectDialog(self.root, got_token)
