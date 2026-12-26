"""The guide window: draws the grid, handles the remote, starts playback."""
import calendar
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui

ADDON = xbmcaddon.Addon()
PATH = ADDON.getAddonInfo("path")
MEDIA = os.path.join(PATH, "resources", "skins", "Default", "media")
WHITE = os.path.join(MEDIA, "white.png")
NAME = "Catch-up Guide"

ROWS, TOP, ROW_H, GAP = 8, 484, 74, 4
LEFT, WIDTH = 300, 1620
SPAN = 150 * 60                 # seconds across the grid
SLOT = 1800
DAY = 86400
CELLS = 14                      # most programmes drawn on one row

CELL, PAST, LIVE, FOCUS = "FF1F2A36", "FF151D26", "FF2C4159", "FFF2F5F7"
TEXT, DIM, DARK, ACCENT = "FFF2F5F7", "FF8FA0B0", "FF0B1016", "FF39B5E0"
AMBER, RED = "FFE0A100", "FFE5484D"

A_LEFT, A_RIGHT, A_UP, A_DOWN, A_PGUP, A_PGDN, A_OK = 1, 2, 3, 4, 5, 6, 7
A_INFO, A_MENU = 11, 117
A_BACK = (9, 10, 92)
A_FF, A_REW = (14, 16, 77), (15, 17, 78)
A_PLAY = (12, 68, 79, 229)

FILTERS = [("all", "All channels"), ("best", "HD if available"), ("hd", "HD channels only")]

IDLE = 15 * 60                  # untouched for this long, the guide goes back to now

APPS = {"bbc": "BBC iPlayer", "itv": "ITVX", "c4": "Channel 4", "c5": "5"}


# ------------------------------------------------------------------ helpers
def server():
    url = ADDON.getSetting("server").strip().rstrip("/")
    return url if "://" in url else "http://" + url


def call(path, post=False, **params):
    url = "%s/api/%s?%s" % (server(), path, urllib.parse.urlencode(params))
    with urllib.request.urlopen(urllib.request.Request(url, data=b"" if post else None), timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def rpc(method, **params):
    ans = json.loads(xbmc.executeJSONRPC(json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})))
    return ans.get("result") or {}


def notify(msg):
    xbmcgui.Dialog().notification(NAME, msg, xbmcgui.NOTIFICATION_INFO, 5000)


def tint(text, colour):
    """Coloured text. Kodi's labels can't change colour once made, except by marking up the words."""
    return u"[COLOR %s]%s[/COLOR]" % (colour, text) if text else ""


def tell(msg):
    """Something that has to be read, so it waits for OK."""
    xbmcgui.Dialog().ok(NAME, msg)


def announce(msg):
    """A note about what's opening, up long enough to read before the app covers it."""
    notify(msg)
    xbmc.sleep(3000)


def clock(t):
    return time.strftime("%H:%M", time.localtime(t))


def day_name(t):
    a, b = time.localtime(t), time.localtime()
    noon = lambda x: time.mktime((x[0], x[1], x[2], 12, 0, 0, 0, 0, -1))
    diff = int(round((noon(a) - noon(b)) / DAY))
    return {0: "Today", -1: "Yesterday", 1: "Tomorrow"}.get(diff) or time.strftime("%a ", a) + str(a[2]) + time.strftime(" %b", a)


def tidy(name):
    """'BBC ONE Lon HD' -> 'BBC ONE'"""
    name = re.sub(r"\s+HD$", "", name, flags=re.I)
    return re.sub(r"^(BBC (?:ONE|TWO))\s+(?!\+)\S.*$", r"\1", name, flags=re.I)


def squash(name):
    n = "".join(c for c in name.lower() if c.isalnum())
    return n[:-2] if n.endswith("hd") else n


# ------------------------------------------------------------------ the window
class GuideWindow(xbmcgui.WindowXML):
    def setup(self, state):
        self.state = state
        self.choice = None          # what to play once the window has closed
        self.ready = False
        self.lock = threading.Lock()    # held while a key press is being dealt with
        self.touched = time.time()
        return self

    # ---- drawing
    def onInit(self):
        if self.ready:
            return
        s = self.state
        new, self.top = [], []

        def image(x, y, w, h, colour, file=WHITE):
            c = xbmcgui.ControlImage(x, y, w, h, file, 0 if file == WHITE else 2, "0x" + colour)
            new.append(c)
            return c

        def label(x, y, w, h, font, colour, align=4):
            c = xbmcgui.ControlLabel(x, y, w, h, "", font, "0x" + colour, alignment=align)
            new.append(c)
            return c

        self.art = xbmcgui.ControlImage(1367, 0, 553, 311, "", 1)
        new.append(self.art)
        self.when = label(60, 28, 1100, 36, "font12", ACCENT)
        self.title = label(60, 64, 1100, 56, "font37", TEXT)
        self.sub = label(60, 122, 1100, 38, "font13", TEXT)
        self.plot = xbmcgui.ControlTextBox(60, 164, 1240, 106, "font12", "0x" + DIM)
        new.append(self.plot)
        self.hint = label(60, 274, 1240, 38, "font12", ACCENT)
        self.buttons = []
        for i in range(6):
            x = 60 + i * 302
            self.buttons.append({
                "box": image(x, 322, 290, 88, CELL), "icon": image(x + 16, 344, 44, 44, TEXT, os.path.join(MEDIA, "icon_now.png")),
                "name": label(x + 76, 328, 208, 42, "font12", TEXT), "sub": label(x + 76, 366, 208, 36, "font10", DIM)})
        self.date = label(60, 424, 220, 44, "font13", TEXT)
        self.times = [label(0, 424, 200, 44, "font12", DIM) for _ in range(6)]
        self.rows = []
        for r in range(ROWS):
            y = TOP + r * ROW_H
            image(0, y, LEFT - GAP, ROW_H - GAP, CELL)
            row = {"num": label(20, y, 64, ROW_H - GAP, "font12", DIM),
                   "name": label(86, y, 200, ROW_H - GAP, "font13", TEXT), "cells": []}
            for _ in range(CELLS):
                row["cells"].append((image(LEFT, y, 10, ROW_H - GAP, CELL),
                                     label(LEFT, y, 10, ROW_H - GAP, "font12", TEXT)))
            self.rows.append(row)
        self.line = image(LEFT, TOP - 8, 3, ROWS * ROW_H + 4, ACCENT)
        self.addControls(new)
        self.drawn = {}
        self.ready = True
        if s.load(s.t0):
            s.place_focus()
        self.draw()
        self.news()

    def cell_style(self, ev, focused):
        now = time.time()
        if focused:
            return FOCUS, DARK
        if ev["start"] <= now < ev["stop"]:
            return LIVE, TEXT
        return (PAST, DIM) if ev["stop"] <= now else (CELL, TEXT)

    def paint(self, r, i, focused):
        ev = self.drawn.get((r, i))
        if ev:
            box, txt = self.rows[r]["cells"][i]
            back, fore = self.cell_style(ev, focused)
            box.setColorDiffuse("0x" + back)
            state = ev.get("dvr") or ev.get("hd_dvr") or ""
            dot = tint(u"\u25cf ", "FFE5484D" if state.startswith("recording") else fore) if state else ""
            if ev.get("watch"):
                dot += tint(u"\u25cf ", "FFE0A100")
            txt.setLabel(dot + tint(ev["title"] or "No information", fore))

    def draw(self):
        s = self.state
        self.drawn = {}
        px = WIDTH / float(SPAN)
        for i, c in enumerate(self.times):
            t = s.t0 + i * SLOT
            on = t < s.t0 + SPAN
            c.setVisible(on)
            c.setPosition(int(LEFT + (t - s.t0) * px) + 12, 424)
            c.setLabel(clock(t))
        self.date.setLabel(day_name(s.t0))
        for r, row in enumerate(self.rows):
            ch = s.channel(r)
            row["num"].setLabel(str(ch["number"]) if ch and ch["number"] < 9999 else "")
            row["name"].setLabel(tidy(ch["name"]) if ch else "")
            evs = s.cells(r)
            for i, (box, txt) in enumerate(row["cells"]):
                on = i < len(evs)
                box.setVisible(on)
                txt.setVisible(on)
                if not on:
                    continue
                ev = evs[i]
                x = int(LEFT + (max(ev["start"], s.t0) - s.t0) * px)
                w = max(4, int(LEFT + (min(ev["stop"], s.t0 + SPAN) - s.t0) * px) - x - GAP)
                y = TOP + r * ROW_H
                box.setPosition(x, y)
                box.setWidth(w)
                txt.setPosition(x + 12, y)
                txt.setWidth(max(1, w - 20))
                txt.setVisible(w > 45)
                self.drawn[(r, i)] = ev
                self.paint(r, i, s.button is None and r == s.row and i == s.col)
        now = time.time()
        inside = s.t0 <= now < s.t0 + SPAN
        self.line.setVisible(inside)
        if inside:
            self.line.setPosition(int(LEFT + (now - s.t0) * px), TOP - 8)
        self.paint_buttons()
        self.details()

    # ---- the buttons above the grid
    def button_list(self):
        """The buttons to show: name, the line under it, icon, what it's for, and what it does."""
        s, f = self.state, self.state.features

        def button(name, sub, icon, about, action):
            return {"name": name, "sub": sub, "icon": icon, "about": about, "action": action}
        out = [button("Watchlist", "%d saved" % f["watching"] if f.get("watching") else "Nothing saved", "watchlist",
                      "Programmes you've saved to watch later.", self.watchlist)]
        if s.has_recordings():
            sp, n = f.get("space"), f.get("timers")
            out += [button("My recordings", size(sp["free"]) + " free" if sp else "Watch them again", "recordings",
                           "Everything you've recorded, newest first.", self.recordings),
                    button("Recording timers", ("%d set" % n if n else "None set") + (" - low space" if sp and sp["short"] else ""),
                           "timers",
                           "What's going to be recorded, and what's recording now. You can cancel things here.", self.timers)]
        out.append(button("Search", "Find a programme", "search",
                          "Find a programme by name, from the past week or the week ahead.", self.search))
        if any(c["hd"] for c in s.every):
            out.append(button("Filter channels", dict(FILTERS)[s.filter], "filter",
                              "Choose which channels the guide shows: all of them, the HD version of each if there is one, "
                              "or HD channels only.", self.choose_filter))
        return out + [button("On now", "Go to now", "now", "Go back to what's on at the moment.", self.on_now)]

    def choose_filter(self):
        s = self.state
        i = xbmcgui.Dialog().select("Which channels?", [name for _, name in FILTERS])
        if i >= 0:
            ch = s.channel(s.row)
            s.set_filter(FILTERS[i][0])
            ADDON.setSetting("channels", s.filter)
            s.find_channel(ch["key"] if ch else None)
            self.draw()

    def search(self):
        words = xbmcgui.Dialog().input("Search the guide")
        if not words:
            return
        found = self.ask_server("Searching...", "search", words=words)
        if isinstance(found, dict):
            tell(found["message"])
            return
        if not found:
            tell("Nothing in the guide matches %s." % words)
            return
        now = time.time()

        def state(e):
            return "On now" if e["start"] <= now < e["stop"] else "Been on" if e["stop"] <= now else "Coming up"
        rows = [entry(c["events"][0]["title"], "%s - %s" % (when(c["events"][0]["start"]), state(c["events"][0])),
                      c["events"][0], c["name"]) for c in found]
        while True:
            i = pick_from("Search: " + words, rows)
            if i is None:
                return
            ch, ev = found[i], found[i]["events"][0]
            do = "Watch it" if ev["stop"] <= now else "Watch or record it"
            on = ev["start"] <= now < ev["stop"]
            opts = self.on_now_options(ev, ch) if on else [(do, lambda: self.choose(ev, ch))]
            if ev.get("can_follow"):
                opts += [(o[0], lambda o=o: self.change_recording(ev, o)) for o in self.recording_options(ev)]
            opts.append(("Show it in the guide", lambda: self.show_in_guide({"start": ev["start"], "channel": ch["key"]})))
            pick = xbmcgui.Dialog().select(ev["title"], [o[0] for o in opts])
            if pick >= 0:
                opts[pick][1]()
            if pick >= 0:
                return

    def on_now(self):
        self.state.button = None
        self.state.go_now()
        self.draw()

    def paint_buttons(self):
        have = self.button_list()
        for i, b in enumerate(self.buttons):
            for c in b.values():
                c.setVisible(i < len(have))
            if i < len(have):
                lit = i == self.state.button
                b["box"].setColorDiffuse("0x" + (FOCUS if lit else CELL))
                b["icon"].setImage(os.path.join(MEDIA, "icon_%s.png" % have[i]["icon"]))
                b["icon"].setColorDiffuse("0x" + (DARK if lit else ACCENT))
                b["name"].setLabel(tint(have[i]["name"], DARK if lit else TEXT))
                b["sub"].setLabel(tint(have[i]["sub"], "FF2C4159" if lit else DIM))

    def press_button(self, a):
        """A key press while one of the buttons is highlighted."""
        s, have = self.state, self.button_list()
        if a == A_OK:
            have[s.button]["action"]()
            return
        if a in A_BACK:
            self.close()
            return
        if a in (A_MENU, A_INFO):
            self.menu()
            return
        if a in (A_LEFT, A_RIGHT):
            s.button = min(max(s.button + (1 if a == A_RIGHT else -1), 0), len(have) - 1)
        elif a == A_DOWN:
            s.button = None
        else:
            return
        self.draw()

    def details(self):
        s = self.state
        if s.button is not None:
            b = self.button_list()[s.button]
            self.when.setLabel("")
            self.title.setLabel(b["name"])
            self.sub.setLabel("")
            self.plot.setText(b["about"])
            self.hint.setLabel("OK to open - Down for the guide - Back to leave")
            self.art.setImage("")
            return
        ev, ch = s.event(), s.channel(s.row)
        if not ev or not ch:
            self.when.setLabel("")
            self.title.setLabel(s.error or "Nothing in the guide yet")
            self.sub.setLabel("")
            self.plot.setText("" if not s.error else "Check that the guide server is running, and its address in this add-on's settings.")
            self.hint.setLabel("Press Menu for settings")
            self.art.setImage("")
            return
        self.when.setLabel("%s   %s - %s   %s" % (day_name(ev["start"]), clock(ev["start"]), clock(ev["stop"]), tidy(ch["name"])))
        self.title.setLabel(ev["title"] or "No information")
        self.sub.setLabel(ev.get("subtitle") or "")
        self.plot.setText(ev.get("descr") or "")
        self.art.setImage(ev.get("image") or "")
        self.art.setVisible(not xbmc.getCondVisibility("Player.HasVideo"))
        now = time.time()
        if ev["start"] <= now < ev["stop"]:
            hint = self.live_hint(ev, ch)
        elif not ev.get("id"):
            hint = ""
        elif ev["stop"] <= now:
            hint = "OK to watch on " + APPS[ch["service"]] if ch["service"] \
                else "OK to play it if you recorded it" if s.features.get("tvheadend") else "Not on a catch-up service"
            hint += " - Menu to record future episodes" if ev.get("can_follow") else ""
        else:
            hint = "Already on %s - OK to watch it now" % APPS[ch["service"]] if ev.get("early") \
                else "OK to check %s, or for more choices" % APPS[ch["service"]] if ch["service"] in ("c4", "c5") \
                else "Set to record - OK to change" if ev.get("dvr") or ev.get("hd_dvr") \
                else "OK to record or add to your watchlist" if ev.get("can_record") and ch["service"] \
                else "OK to record" if ev.get("can_record") else "OK to add to your watchlist" if ch["service"] else ""
        self.hint.setLabel(hint)

    def live_hint(self, ev, ch):
        live = self.state.features.get("live")
        if live == "off":
            return ""
        if live == "apps":
            return "OK to watch live or from the beginning on " + APPS[ch["service"]] if ch.get("live") else ""
        if (ev.get("dvr") or ev.get("hd_dvr") or "").startswith("recording"):
            return "Recording now - OK to watch, Menu to stop"
        return ("OK to watch live or from the beginning" if ch["service"] else "OK to watch") \
            + (" - Menu to record the rest" if ev.get("can_record") else "")

    # ---- remote control
    def onAction(self, action):
        # Kodi can deliver a key while an earlier one is still being dealt with. Drop it rather than wait.
        if not self.ready or not self.lock.acquire(False):
            return
        try:
            self.press(action.getId())
        finally:
            self.touched = time.time()
            self.lock.release()

    def tick(self):
        """Called now and then so a guide left open doesn't go stale."""
        if not self.ready or not self.lock.acquire(False):
            return                      # busy, or a menu is open
        try:
            s = self.state
            if time.time() - self.touched > IDLE and not s.at_now():
                s.go_now()
            elif s.load(s.t0):          # fetches again only when the listings are old
                s.keep_focus()
            self.draw()
            self.news()
        finally:
            self.lock.release()

    def press(self, a):
        s = self.state
        if s.button is not None:
            self.press_button(a)
            return
        if a == A_UP and s.channels and s.first + s.row == 0:
            s.button = 0
            self.draw()
            return
        if a in A_BACK:
            if s.channels:              # the first Back returns to now and the buttons, the next one leaves
                s.go_now()
                s.button = 0
                self.draw()
            else:
                self.close()
            return
        before = (s.t0, s.first, s.row, s.col)
        if a == A_LEFT:
            s.sideways(-1)
        elif a == A_RIGHT:
            s.sideways(1)
        elif a == A_UP:
            s.vertical(-1)
        elif a == A_DOWN:
            s.vertical(1)
        elif a == A_PGUP:
            s.vertical(-ROWS)
        elif a == A_PGDN:
            s.vertical(ROWS)
        elif a in A_FF:
            s.jump(DAY)
        elif a in A_REW:
            s.jump(-DAY)
        elif a in A_PLAY:
            s.go_now()
        elif a == A_OK:
            self.select()
            return
        elif a in (A_MENU, A_INFO):
            self.menu()
            return
        else:
            return
        if (s.t0, s.first) != before[:2]:
            self.draw()
        elif (s.row, s.col) != before[2:]:
            self.paint(before[2], before[3], False)
            self.paint(s.row, s.col, True)
            self.details()

    def play(self, **choice):
        self.choice = choice
        self.close()

    def select(self):
        s = self.state
        ev, ch = s.event(), s.channel(s.row)
        if not ev or not ch:
            s.load(s.t0, force=True)
            s.place_focus()
            self.draw()
        else:
            self.choose(ev, ch)

    def choose(self, ev, ch):
        """OK on a programme: watch it, or see what can be done about one that's still to come."""
        now = time.time()
        if ev["start"] <= now < ev["stop"]:
            opts = self.on_now_options(ev, ch)
            i = xbmcgui.Dialog().select(ev["title"], [o[0] for o in opts]) if len(opts) > 1 else 0
            if i >= 0:
                opts[i][1]()
        elif not ev.get("id"):
            notify("There's no information for this slot")
        elif ev["stop"] <= now:
            self.catch_up(ev, ch)
        else:
            self.coming_up(ev, ch)

    def on_now_options(self, ev, ch):
        """Ways to watch something that's on now. Just live, unless the channel has a catch-up service."""
        opts = [("Watch live", lambda: self.watch_live(ch))] if self.state.features.get("live") != "off" or not ch["service"] else []
        opts += self.from_start_option(ev, ch)
        if ch["service"] and ev.get("id") and not ev.get("watch"):
            opts.append(("Watch on %s as soon as it's ready" % APPS[ch["service"]], lambda: self.when_ready(ev)))
        return opts

    def when_ready(self, ev):
        """Save it, and say so in the guide once the service has it."""
        self.change_watchlist("add", ev["id"], "Saved to your watchlist. The guide will tell you when it's ready.")

    def news(self):
        """Mention anything on the watchlist that has just become available."""
        for w in self.state.features.get("ready") or []:
            notify("%s is ready on %s. It's in your watchlist." % (w["title"], w["app"]))
            try:
                call("watchlist/told", post=True, id=w["id"])
            except Exception as x:
                xbmc.log("%s: %s" % (NAME, x), xbmc.LOGERROR)
        self.state.features["ready"] = []

    def watch_live(self, ch):
        live, app = self.state.features.get("live"), APPS.get(ch["service"])
        busy = self.tuner_busy(ch)
        if live == "off":
            tell("Live TV is switched off on the guide server.")
        elif busy and not (ch.get("live") and can_open_apps()):
            tell("Your tuner is busy recording %s, so you can't watch %s until that finishes." % (busy, tidy(ch["name"])))
        elif busy:
            announce("Your tuner is recording %s, so this is opening on %s" % (busy, app))
            open_app(ch["live"], app)
        elif live == "apps" and ch.get("live") and can_open_apps():
            open_app(ch["live"], app)       # the guide stays open behind the app
        else:
            ch = self.live_version(ch)
            if ch:
                self.play(kind="live", channel=ch)

    # ---- HD
    def ask_hd(self, doing):
        """True for HD, False for standard, None if they changed their mind."""
        want = ADDON.getSetting("prefer_hd")
        if want in ("always", "never"):
            return want == "always"
        i = xbmcgui.Dialog().select("This channel is also in HD", ["%s in HD" % doing, "%s in standard quality" % doing,
                                                                   "Always use HD, and don't ask again"])
        if i == 2:
            ADDON.setSetting("prefer_hd", "always")
        return None if i < 0 else i != 1

    def live_version(self, ch):
        """The channel to play: this one or its HD version. None if they changed their mind."""
        hd = next((c for c in self.state.every if c["key"] == ch.get("hd_key")), None)
        if not hd:
            return ch
        recording = [c["key"] for c in self.recording_now()]
        if self.state.features.get("tuners") and (hd["key"] in recording or ch["key"] in recording):
            return hd if hd["key"] in recording else ch     # the tuner is already on this one
        want = self.ask_hd("Watch")
        return None if want is None else hd if want else ch

    def recording_now(self):
        now = time.time()
        return [c for c in self.state.every if any(
            e["start"] <= now < e["stop"] and (e.get("dvr") or "").startswith("recording") for e in c["events"])]

    def tuner_busy(self, ch):
        """What's being recorded on another channel, if that leaves no tuner to watch this one."""
        tuners, on = self.state.features.get("tuners"), self.recording_now()
        if not tuners or len(on) < tuners or any(c["key"] in (ch["key"], ch.get("hd_key")) for c in on):
            return None
        now = time.time()
        return next(e["title"] for e in on[0]["events"] if e["start"] <= now < e["stop"])

    def from_start(self, ev, ch):
        """Go back to the start of what's on now: the episode if the service has it already, or else its live channel."""
        app = APPS[ch["service"]]
        ans = self.ask_server("Finding %s..." % ev["title"], "resolve", id=ev["id"])
        if ans["result"] == "play":
            self.open_episode(ans, ans["app"])
            return
        opts = [("Open %s and start from the beginning" % app, "live")] if ans.get("restart") else []
        if ans["result"] == "choose":
            opts.append(("See which episodes %s has" % app, "list"))
        if not opts:
            if ev.get("watch"):
                tell(ans["message"])
            elif xbmcgui.Dialog().yesno(NAME, ans["message"] + " Save it, to watch as soon as it's ready?"):
                self.when_ready(ev)
            return
        i = xbmcgui.Dialog().select(ev["title"], [o[0] for o in opts]) if len(opts) > 1 else 0
        if i >= 0 and opts[i][1] == "list":
            self.choose_episode(ev, ans)
        elif i >= 0:
            self.open_episode({"note": ans["restart_note"], "official": ans["restart"]}, app)

    def from_start_option(self, ev, ch):
        on = ev and ev.get("id") and ev["start"] <= time.time() < ev["stop"]
        return [("Watch from the beginning on " + APPS[ch["service"]], lambda: self.from_start(ev, ch))] \
            if on and ch["service"] else []

    def coming_up(self, ev, ch):
        """OK on something that hasn't been on yet: see if it's on catch-up already, then offer the rest."""
        ans, head = {}, "%s - %s, %s" % (ev["title"], day_name(ev["start"]), clock(ev["start"]))
        if ch["service"]:
            ans = self.ask_server("Checking %s..." % APPS[ch["service"]], "resolve", id=ev["id"])
        opts = []
        if ans.get("result") == "play":
            head = "%s is already on %s" % (ev["title"], ans["app"])
            opts.append(("Watch it now on " + ans["app"], lambda: self.open_episode(ans, ans["app"])))
        elif ans.get("result") == "choose":
            opts.append(("See which episodes %s has" % ans["app"], lambda: self.choose_episode(ev, ans)))
        elif ans:
            notify(ans["message"])
        opts += [(o[0], lambda o=o: self.change_recording(ev, o)) for o in self.recording_options(ev)]
        opts += self.watchlist_option(ev, ch)
        why = self.state.features.get("no_recording")
        if why:
            opts.append(("Why can't I record this?", lambda: tell(why)))
        if not opts:
            notify("This hasn't been shown yet")
            return
        i = xbmcgui.Dialog().select(head, [o[0] for o in opts])
        if i >= 0:
            opts[i][1]()

    def ask_server(self, doing, path, post=False, **params):
        """Call the guide server with a "please wait" box. Failures come back as an answer too."""
        busy = xbmcgui.DialogProgress()
        busy.create(NAME, doing)
        try:
            return call(path, post=post, **params)
        except Exception as x:
            xbmc.log("%s: %s" % (NAME, x), xbmc.LOGERROR)
            return {"ok": False, "result": "none", "message": "The guide server didn't answer."}
        finally:
            busy.close()

    def reload(self):
        self.state.load(self.state.t0, force=True)
        self.state.keep_focus()
        self.draw()

    def recording_options(self, ev):
        """What can be done about recording this programme: [(label, action, whole series?)]."""
        if ev and ev.get("id") and ev.get("can_follow"):
            return [("Record future episodes of this", "record", 1)]
        if not ev or not ev.get("id") or not ev.get("can_record") or ev["stop"] <= time.time():
            return []
        state, on = ev.get("dvr") or ev.get("hd_dvr") or "", ev["start"] <= time.time()
        if state:
            out = [("Stop recording" if state.startswith("recording") else "Cancel this recording", "cancel", 0)]
            return out + ([("Cancel the whole series", "cancel", 1)] if state.endswith("-series") else [])
        return [("Record the rest of this" if on else "Record this", "record", 0)] \
            + ([("Record the whole series", "record", 1)] if ev.get("can_series", True) else [])

    def change_recording(self, ev, option):
        _, what, series = option
        number = ev["id"]
        if what == "cancel" and not ev.get("dvr"):
            number = ev["hd_id"]        # it's the HD version that's being recorded
        elif what == "record" and ev.get("hd_id"):
            want = self.ask_hd("Record")
            if want is None:
                return
            number = ev["hd_id"] if want else number
        ans = self.ask_server("Telling TVHeadend...", what, post=True, id=number, series=series)
        if ans.get("confirm"):          # it may not fit on the disk
            if not xbmcgui.Dialog().yesno(NAME, ans["message"] + " Record it anyway?"):
                return
            ans = self.ask_server("Telling TVHeadend...", what, post=True, id=number, series=series, anyway=1)
        if ans.get("ok"):
            self.reload()
        if ans.get("ok") and len(ans["message"]) < 80:
            notify(ans["message"])
        else:                       # errors and warnings stay up until they've been read
            tell(ans["message"])

    # ---- catch-up
    def open_episode(self, item, app):
        if item.get("note") and can_open_apps():
            announce(item["note"])
        open_app(item["official"], app)     # the guide stays open behind the app

    def choose_episode(self, ev, ans):
        opts = ans["options"]
        i = xbmcgui.Dialog().select("Which episode of %s?" % ev["title"], [o["label"] for o in opts])
        if i >= 0:
            self.open_episode(opts[i], ans["app"])

    def catch_up(self, ev, ch, recording=True, watch=None):
        """Play a finished programme: a recording if there is one, otherwise the broadcaster's app."""
        rec, whole = find_recording(ev, ch) if recording else (None, False)
        if whole:
            return self.play(kind="recording", id=rec)
        ans = self.ask_server("Finding %s..." % ev["title"], "resolve", **({"watch": watch} if watch else {"id": ev["id"]}))
        if rec and ans["result"] == "none":
            return self.play(kind="recording", id=rec)
        if rec:
            i = xbmcgui.Dialog().contextmenu(["Watch it on " + ans["app"], "Play the part you recorded"])
            if i < 0:
                return None
            if i == 1:
                return self.play(kind="recording", id=rec)
        if ans["result"] == "play":
            self.open_episode(ans, ans["app"])
        elif ans["result"] == "choose":
            self.choose_episode(ev, ans)
        elif ans.get("home") and can_open_apps():
            if xbmcgui.Dialog().yesno(NAME, "%s Open %s anyway?" % (ans["message"], ans["app"])):
                open_app(ans["home"], ans["app"])
        else:
            tell(ans["message"])

    # ---- watchlist
    def watchlist_option(self, ev, ch):
        if not ch["service"] or not ev.get("id"):
            return []
        if ev.get("watch"):
            return [("Remove from my watchlist", lambda: self.change_watchlist("remove", ev["watch"]))]
        return [("Add to my watchlist", lambda: self.change_watchlist("add", ev["id"]))]

    def change_watchlist(self, what, number, message=None):
        ans = self.ask_server("Updating your watchlist...", "watchlist/" + what, post=True, id=number)
        if ans.get("ok"):
            self.reload()
        notify(message if message and ans.get("ok") else ans["message"])

    def watchlist(self):
        while True:
            items = self.ask_server("Getting your watchlist...", "watchlist")
            if isinstance(items, dict):
                return tell(items["message"])
            if not items:
                return tell("Your watchlist is empty. Highlight a programme, press Menu, and choose Add to my watchlist.")
            now, recs = time.time(), recordings()

            def state(w):
                return "Recorded" if find_recording(w, w, recs)[0] else "Ready on " + w["app"] if w["ready"] \
                    else "Not shown yet" if w["stop"] > now else "On " + w["app"]
            i = pick_from("Watchlist", [entry(w["title"], "%s - %s" % (when(w["start"]), state(w)), w, w["name"])
                                        for w in items])
            if i is None or self.watchlist_choice(items[i], recs):
                return None

    def watchlist_choice(self, w, recs):
        """What to do with one programme. True once there's nothing more to do in the list."""
        rec, whole = find_recording(w, w, recs)
        opts = [("Play your recording" if whole else "Play the part you recorded",
                 lambda: self.play(kind="recording", id=rec))] if rec else []
        opts.append(("Watch it on " + (w["app"] or "catch-up"),
                     lambda: self.catch_up(w, w, recording=False, watch=w["id"])))
        if rec and not whole:
            opts.reverse()          # the full programme is the better first choice
        opts.append(("Remove from my watchlist", lambda: self.change_watchlist("remove", w["id"])))
        i = xbmcgui.Dialog().select(w["title"], [o[0] for o in opts])
        if i >= 0:
            opts[i][1]()
        return 0 <= i < len(opts) - 1

    # ---- what's set to record
    def space(self):
        """Disk space for the bar on the recording lists, or None if TVHeadend won't say."""
        sp = self.ask_server("Checking disk space...", "space")
        return sp if sp.get("total") else None

    def timers(self):
        while True:
            items = self.ask_server("Asking TVHeadend...", "timers")
            if isinstance(items, dict):
                return tell(items["message"])
            if not items:
                return tell("Nothing is set to record. Highlight a programme that's coming up and press OK.")
            i = pick_from("Recording timers", [entry(
                t["title"], "Series - none in the listings yet" if t.get("waiting") else when(t["start"]) + (" - Recording now" if t["recording"] else " - Series" if t["series"] else ""),
                t, t["name"]) for t in items], self.space())
            if i is None:
                return None
            t = items[i]
            opts = [] if t.get("waiting") else [
                ("Stop recording" if t["recording"] else "Cancel this recording", "timers/cancel", 0)]
            opts += [("Cancel the whole series", "timers/cancel", 1)] if t["series"] else []
            opts += [("Don't record repeats of this series", "timers/once", 1)] if t.get("repeats") else []
            opts += [] if t.get("waiting") else [("Show it in the guide", None, 0)]
            pick = xbmcgui.Dialog().select(t["title"], [o[0] for o in opts])
            if pick >= 0 and not opts[pick][1]:
                return self.show_in_guide(t)
            if pick >= 0:
                ans = self.ask_server("Telling TVHeadend...", opts[pick][1], post=True, uuid=t["uuid"], series=opts[pick][2])
                (notify if ans.get("ok") else tell)(ans["message"])
                self.reload()

    def show_in_guide(self, t):
        s = self.state
        s.button = None
        s.go_to_time(t["start"] + 1)
        if not s.find_channel(t["channel"]):
            s.set_filter("all")         # just for now: it isn't one of the channels being shown
            s.find_channel(t["channel"])
        self.draw()

    def menu(self):
        s = self.state
        ev, ch, now = s.event(), s.channel(s.row), time.time()
        opts = [("My watchlist", self.watchlist)] + ([("My recordings", self.recordings)] if s.has_recordings() else [])
        if s.has_recordings():
            opts.append(("Recording timers", self.timers))
        opts += [("Go to now", "now"), ("Go to another day", "day"), ("Go to a channel", "chan"), ("Search", self.search)]
        mine = []
        if ev and ev.get("id"):
            mine = self.from_start_option(ev, ch)
            mine += [(o[0], lambda o=o: self.change_recording(ev, o)) for o in self.recording_options(ev)]
            mine += self.watchlist_option(ev, ch)
            if ch["service"] and not self.from_start_option(ev, ch):
                mine.append(("Look for it on " + APPS[ch["service"]], lambda: self.catch_up(ev, ch, recording=False)))
        opts = mine + opts + [("Settings", "set"), ("Open Kodi's own menus", lambda: self.play(kind="leave"))]
        i = xbmcgui.Dialog().contextmenu([o[0] for o in opts])
        pick = opts[i][1] if i >= 0 else None
        if callable(pick):
            pick()
            return
        if pick:
            s.button = None
        if pick == "now":
            s.go_now()
        elif pick == "day":
            days = list(range(-s.features.get("days_back", 7), s.features.get("days_ahead", 7) + 1))
            i = xbmcgui.Dialog().select("Which day?", [day_name(now + d * DAY) for d in days])
            if i >= 0:
                s.go_to_time(now + days[i] * DAY)
        elif pick == "chan":
            i = xbmcgui.Dialog().select("Which channel?", [tidy(c["name"]) for c in s.channels])
            if i >= 0:
                s.go_to_channel(i)
        elif pick == "set":
            ADDON.openSettings()
            s.load(s.t0, force=True)
            s.place_focus()
        if pick:
            self.draw()


    # ---- recordings
    def recordings(self):
        """Everything recorded, newest first, with a series folded into one line."""
        shows = {}
        for r in recordings():
            shows.setdefault(r["title"], []).append(r)
        if not shows:
            tell("There are no recordings yet.")
            return
        lost = [n for n in shows if not any(r["image"] for r in shows[n])]
        found = self.ask_server("Getting your recordings...", "pictures", titles="\n".join(lost[:300])) if lost else {}
        for n in lost:
            for r in shows[n]:
                r["image"] = found.get(n, "")
        names = list(shows)
        rows = [entry(n, "%d recordings" % len(shows[n]) if len(shows[n]) > 1 else shows[n][0]["when"], shows[n][0],
                      shows[n][0]["channel"]) for n in names]
        rows.append(entry("Delete or manage recordings", "Opens Kodi's own recordings screen", {}))
        space = self.space()
        while True:
            i = pick_from("My recordings", rows, space)
            if i is None:
                return
            if i == len(names):
                self.play(kind="manage")
                return
            rec = shows[names[i]]
            n = 0 if len(rec) == 1 else pick_from(names[i], [
                entry(r["episode"] or r["when"], r["when"], r, r["channel"]) for r in rec], space)
            if n is not None:
                self.play(kind="recording", id=rec[n]["id"])
                return


# ------------------------------------------------------------------ lists with pictures
class ListWindow(xbmcgui.WindowXMLDialog):
    """A full-screen list. The layout is in resources/skins/Default/1080i/list.xml."""

    def setup(self, heading, items, space=None):
        self.heading, self.items, self.choice, self.space = heading, items, None, space
        return self

    def onInit(self):
        self.setProperty("heading", self.heading)
        if self.space:
            self.space_bar(self.space)
        rows = self.getControl(50)
        rows.reset()
        rows.addItems(self.items)
        self.setFocusId(50)

    def space_bar(self, sp):
        """How full the disk is: used, then what the timers will need, then free."""
        self.space = None               # only once, even if Kodi starts the window again
        x, y, w, h = 1120, 950, 740, 28
        used = min(w, max(0, int(w * (sp["total"] - sp["free"]) / float(sp["total"]))))
        booked = min(w - used, int(round(w * sp["booked"] / float(sp["total"]))))
        if sp["booked"] and used < w:
            booked = max(booked, 4)     # always enough to see
        first, second, colour = space_words(sp)
        bars = [(x, w, CELL), (x, used, ACCENT), (x + used, booked, RED if sp["short"] else AMBER)]
        self.addControls([xbmcgui.ControlImage(a, y, b, h, WHITE, 0, "0x" + c) for a, b, c in bars if b > 0] + [
            xbmcgui.ControlLabel(x, 904, w, 40, first, "font12", "0x" + TEXT, alignment=4),
            xbmcgui.ControlLabel(x, 986, w, 40, second, "font12", "0x" + colour, alignment=4)])

    def onClick(self, control):
        if control == 50:
            self.choice = self.getControl(50).getSelectedPosition()
            self.close()

    def onAction(self, action):
        if action.getId() in A_BACK:
            self.close()


def pick_from(heading, items, space=None):
    """Show a list and return the position chosen, or None."""
    win = ListWindow("list.xml", PATH, "Default", "1080i").setup(heading, items, space)
    win.doModal()
    choice = win.choice
    del win
    return choice


def entry(title, line, about, channel=""):
    """One row for pick_from. `about` is anything with start, stop, subtitle, descr and image."""
    item = xbmcgui.ListItem(title, line)
    item.setArt({"thumb": about.get("image") or "DefaultTVShows.png"})
    times = "%s to %s" % (when(about["start"]), clock(about["stop"])) if about.get("start") else ""
    item.setProperty("when", "   ".join(x for x in (times, tidy(channel)) if x))
    item.setProperty("about", "\n\n".join(x for x in (about.get("subtitle"), about.get("descr")) if x))
    return item


def size(n):
    if n >= 1e12:
        return "%.1f TB" % (n / 1e12)
    return "%d GB" % round(n / 1e9) if n >= 1e9 else "Less than 1 GB"


def space_words(sp):
    """Two lines about disk space, and the colour for the second."""
    first = "%s free of %s" % (size(sp["free"]), size(sp["total"]))
    if sp["short"]:
        return first, "Not enough space for all your recording timers", RED
    if sp["booked"]:
        return first, "Recording timers need about " + size(sp["booked"]).replace("Less", "less"), AMBER
    return first, "Oldest recordings are deleted to make room" if sp["clears"] else "Nothing is set to record", DIM


def when(t):
    return "%s, %s" % (day_name(t), clock(t))


# ------------------------------------------------------------------ position and data
class State:
    def __init__(self):
        self.t0 = int(time.time()) // SLOT * SLOT - SLOT
        self.at = time.time()       # the moment the highlight sits on
        self.first = self.row = self.col = 0
        self.every, self.channels = [], []      # all the channels, and the ones the filter lets through
        self.have, self.loaded, self.error = None, 0, ""
        self.filter = ADDON.getSetting("channels") or "all"
        self.features = {}          # what the server has switched on
        self.button = None          # which button is highlighted, or None when it's the grid
        self.warned = False

    def load(self, t0, force=False):
        """Make sure listings around t0 are here, fetching 12 hours at a time."""
        fresh = time.time() - self.loaded < 600
        if not force and fresh and self.have and self.have[0] <= t0 and t0 + SPAN <= self.have[1]:
            return True
        a, b = t0 - 4 * 3600, t0 + 8 * 3600
        try:
            data = call("guide", start=a, end=b)
        except Exception as x:
            xbmc.log("%s: %s" % (NAME, x), xbmc.LOGERROR)
            self.error = "Can't reach the guide server"
            return False
        self.every, self.have, self.loaded, self.error = data["channels"], (a, b), time.time(), ""
        self.features = data.get("features", {})
        theirs, ours = self.features.get("version"), ADDON.getAddonInfo("version")
        if theirs != ours and not self.warned:
            self.warned = True
            tell("The guide server is version %s but this add-on is %s. Update both, or some things may be missing."
                 % (theirs or "1.7.1 or older", ours))
        self.set_filter(self.filter)
        return True

    def set_filter(self, name):
        """Choose which channels to show. "best" puts the HD version in the SD channel's place."""
        self.filter = name if name in dict(FILTERS) else "all"
        by_key, paired = {c["key"]: c for c in self.every}, {c.get("hd_key") for c in self.every}
        if self.filter == "hd":
            self.channels = [c for c in self.every if c["hd"]]
        elif self.filter == "best":
            self.channels = [dict(by_key[c["hd_key"]], number=c["number"]) if c.get("hd_key") else c
                             for c in self.every if c["key"] not in paired]
        else:
            self.channels = self.every
        self.first = min(self.first, max(0, len(self.channels) - ROWS))
        self.row = min(self.row, max(0, len(self.channels) - self.first - 1))

    def find_channel(self, key):
        """Highlight a channel, or whichever of its SD and HD versions is showing. False if neither is."""
        same = {key} | {c.get("hd_key") for c in self.every if c["key"] == key} \
            | {c["key"] for c in self.every if c.get("hd_key") == key}
        for i, c in enumerate(self.channels):
            if c["key"] == key or c["key"] in same - {None}:
                self.go_to_channel(i)
                return True
        self.place_focus()
        return False

    def channel(self, r):
        i = self.first + r
        return self.channels[i] if i < len(self.channels) else None

    def cells(self, r):
        """Programmes on a row, with gaps filled so every time can be reached."""
        ch = self.channel(r)
        if not ch:
            return []
        out, t, end = [], self.t0, self.t0 + SPAN
        blank = lambda a, b: {"start": a, "stop": b, "title": "", "id": None}
        for e in ch["events"]:
            if e["stop"] <= self.t0 or e["start"] >= end:
                continue
            if e["start"] > t + 60:
                out.append(blank(t, e["start"]))
            out.append(e)
            t = e["stop"]
        if t < end - 60:
            out.append(blank(t, end))
        return out[:CELLS]

    def event(self):
        c = self.cells(self.row)
        return c[self.col] if self.col < len(c) else None

    def place_focus(self):
        """Put the highlight on whatever is on at the remembered moment."""
        c = self.cells(self.row)
        self.at = min(max(self.at, self.t0), self.t0 + SPAN - 1)
        self.col = next((i for i, e in enumerate(c) if e["stop"] > self.at), max(0, len(c) - 1))

    def scroll(self, t0):
        now = time.time()
        back, ahead = (self.features.get(k, 7) * DAY for k in ("days_back", "days_ahead"))
        t0 = int(min(max(t0, now - back), now + ahead)) // SLOT * SLOT
        if t0 == self.t0 or not self.load(t0):
            return False
        self.t0 = t0
        return True

    def sideways(self, step):
        c, i = self.cells(self.row), self.col + step
        ev = self.event()
        if 0 <= i < len(c):
            # slide along when the next programme runs off the edge
            hidden = c[i]["start"] < self.t0 if step < 0 else c[i]["stop"] > self.t0 + SPAN
            self.at = max(c[i]["start"], self.t0)
            if hidden and (c[i]["start"] < self.t0 or c[i]["start"] > self.t0 + SPAN - SLOT):
                self.scroll(self.t0 + step * SLOT * 2)
        elif ev:
            self.at = ev["start"] - 1 if step < 0 else ev["stop"] + 1
            if not self.scroll(self.t0 + step * SLOT * 2):
                return
            # a long programme can still fill the screen: keep going past it
            if not self.t0 <= self.at < self.t0 + SPAN:
                self.at = self.t0 if step < 0 else self.t0 + SPAN - 1
        self.place_focus()

    def vertical(self, step):
        n = len(self.channels)
        if not n:
            return
        ev = self.event()
        if ev and not ev["start"] <= self.at < ev["stop"]:
            self.at = max(ev["start"], self.t0)
        i = self.first + self.row + step
        i = i % n if abs(step) == 1 else min(max(i, 0), n - 1)
        if i < self.first:
            self.first = i
        elif i >= self.first + ROWS:
            self.first = i - ROWS + 1
        self.row = i - self.first
        self.place_focus()

    def jump(self, secs):
        if self.scroll(self.t0 + secs):
            self.at += secs
            self.place_focus()

    def go_to_channel(self, i):
        self.first = min(max(0, i - ROWS // 2), max(0, len(self.channels) - ROWS))
        self.row = i - self.first
        self.place_focus()

    def keep_focus(self):
        """Stay on the same moment after the listings have been fetched again."""
        ev = self.event()
        if ev and not ev["start"] <= self.at < ev["stop"]:
            self.at = max(ev["start"], self.t0)
        self.place_focus()

    def at_now(self):
        now = time.time()
        return self.t0 <= now < self.t0 + SPAN

    def has_recordings(self):
        return bool(self.features.get("tvheadend") or self.error)   # still reachable if the guide server is down

    def go_to_time(self, t):
        self.scroll(t - SLOT)
        self.at = t
        self.place_focus()

    def go_now(self):
        self.go_to_time(time.time())


# ------------------------------------------------------------------ playback
def recordings():
    """Kodi's recordings, newest first."""
    basic, out = ["title", "channel", "starttime", "endtime"], []
    ans = rpc("PVR.GetRecordings", properties=basic + ["plotoutline", "plot", "art", "isdeleted"])
    if "recordings" not in ans:         # an older Kodi may not know the extra details
        ans = rpc("PVR.GetRecordings", properties=basic)
    for r in ans.get("recordings", []):
        try:
            a, b = (calendar.timegm(time.strptime(r[k][:19], "%Y-%m-%d %H:%M:%S")) for k in ("starttime", "endtime"))
        except (KeyError, TypeError, ValueError):
            continue
        if not r.get("isdeleted"):
            out.append({"id": r["recordingid"], "title": r.get("title") or r.get("label") or "Recording",
                        "episode": (r.get("plotoutline") or "")[:60], "channel": r.get("channel") or "",
                        "start": a, "stop": b, "when": when(a), "subtitle": r.get("plotoutline") or "",
                        "descr": r.get("plot") or "", "image": (r.get("art") or {}).get("thumb") or ""})
    return sorted(out, key=lambda r: -r["start"])


def find_recording(ev, ch, among=None):
    """(id, is it nearly all there?) for the best recording of a programme, or (None, False)."""
    best, share = None, 0
    for r in recordings() if among is None else among:
        got = (min(r["stop"], ev["stop"]) - max(r["start"], ev["start"])) / float(ev["stop"] - ev["start"])
        if got > max(share, .1) and squash(r["channel"]) == squash(ch["name"]):
            best, share = r["id"], got
    return best, share >= .8


def can_open_apps():
    return xbmc.getCondVisibility("System.Platform.Android")


def open_app(link, app):
    """Start a broadcaster's own app at a link. Says why if it can't."""
    if not can_open_apps():
        tell("This opens in the %s app, so it only works on a Fire TV or another Android TV device." % app)
        return False
    version = re.match(r"\d+", xbmc.getInfoLabel("System.BuildVersion") or "")
    if (link.get("class") or link.get("extras")) and int(version.group() if version else 0) < 20:
        tell("Opening the %s app here needs Kodi 20 or newer." % app)
        return False
    extras = json.dumps([{"type": "string", "key": k, "value": v} for k, v in sorted(link["extras"].items())]) \
        if link.get("extras") else ""
    args = [link["package"]]        # on its own, this just opens the app
    if link.get("data") or extras or link.get("class"):
        args += ["android.intent.action.VIEW", "", link.get("data", "")]
    if extras or link.get("class"):
        args += ["", extras, "", "", link.get("class", "")]
    if xbmc.getCondVisibility("Player.HasMedia"):
        xbmc.executebuiltin("PlayerControl(Stop)")
        xbmc.sleep(500)
    xbmc.executebuiltin("StartAndroidActivity(%s)" % ",".join('"%s"' % a.replace('"', '\\"') for a in args))
    return True


def play_live(ch):
    """Play a channel through Kodi's own live TV, or its official app if Kodi doesn't have it."""
    found = [c for group in ("alltv", "allradio") for c in
             rpc("PVR.GetChannels", channelgroupid=group, properties=["channelnumber"]).get("channels", [])]
    pick = ([c for c in found if c["label"] == ch["name"]]
            or [c for c in found if squash(c["label"]) == squash(ch["name"])]
            or [c for c in found if c.get("channelnumber") == ch["number"]])
    if not pick:
        if ch.get("live") and can_open_apps():
            open_app(ch["live"], APPS[ch["service"]])
        else:
            tell("Kodi's live TV doesn't have %s." % tidy(ch["name"]))
        return False
    rpc("Player.Open", item={"channelid": pick[0]["channelid"]})
    return True


def start(c):
    """Begin playback. True if there's video to wait for, None if another Kodi screen has taken over."""
    if c["kind"] == "live":
        return play_live(c["channel"])
    if c["kind"] == "recording":
        rpc("Player.Open", item={"recordingid": c["id"]}, options={"resume": True})
        return True
    if c["kind"] == "manage":
        xbmc.executebuiltin("ActivateWindow(TVRecordings)")
        return None
    return False


def wait_for_playback(mon):
    """Return when the viewer leaves full-screen video, so the guide can come back."""
    began, quiet, seen = time.time(), 0, False
    while not mon.waitForAbort(0.5):
        full = xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)")
        if full and xbmc.getCondVisibility("Player.HasVideo"):
            seen, quiet = True, 0
        elif seen:
            quiet += 1
            if quiet >= 3:
                return True
        elif xbmc.getCondVisibility("Player.HasVideo") and time.time() - began > 4:
            xbmc.executebuiltin("ActivateWindow(fullscreenvideo)")
        elif xbmc.getCondVisibility("Player.HasAudio"):
            return True                 # radio plays on behind the guide
        elif time.time() - began > 60:
            notify("That didn't start playing")
            return True
    return False


def wait_for_home(mon):
    """After visiting another Kodi screen, return once the viewer is back at Kodi's home."""
    began, left = time.time(), False
    while not mon.waitForAbort(0.5):
        if not xbmc.getCondVisibility("Window.IsVisible(home)"):
            left = True
        elif left or time.time() - began > 20:
            return True
    return False


def show(win, mon):
    """Show the guide until it closes, keeping it fresh meanwhile. Returns what was chosen."""
    done = threading.Event()

    def refresh():
        while not done.wait(30) and not mon.abortRequested():
            try:
                win.tick()
            except Exception as x:
                xbmc.log("%s: refresh failed: %s" % (NAME, x), xbmc.LOGERROR)
    helper = threading.Thread(target=refresh)
    helper.daemon = True
    helper.start()
    try:
        win.doModal()
    finally:
        done.set()
        helper.join(2)
    return win.choice


def main():
    home = xbmcgui.Window(10000)
    if home.getProperty("catchupguide") == "open":
        return
    home.setProperty("catchupguide", "open")
    try:
        mon, state = xbmc.Monitor(), State()
        while not mon.abortRequested():
            win = GuideWindow("guide.xml", PATH, "Default", "1080i").setup(state)
            choice = show(win, mon)
            del win
            if not choice:
                if ADDON.getSetting("closekodi") == "true":
                    xbmc.executebuiltin("Quit")
                break
            if choice["kind"] == "leave":
                break
            going = start(choice)
            if going is None and not wait_for_home(mon) or going and not wait_for_playback(mon):
                break
    finally:
        home.clearProperty("catchupguide")
