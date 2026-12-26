"""Keeps the listings up to date and answers the add-on's questions."""
import json
import re
import time
import traceback
import urllib.error
from datetime import datetime, timedelta, timezone

from . import net
from .broadcasters import bbc_day, bbc_now, c4_episodes, c5_episodes, each_day, itv_day, missed
from .freeview import Freeview
from .links import APPS, BBC, OFFICIAL, live, official, service
from .matching import label_for, rank_episodes
from .space import Space, is_hd, size
from .store import Store
from .text import LONDON, alike, norm, plain, without_new
from .tvheadend import AS_PROFILE, RECORD_ALL, TVH


class Guide:
    def __init__(self, config):
        self.config = config
        self.store = Store(config.db_path, config.days_back)
        self.tvh = TVH(config.tvh_url, config.tvh_user, config.tvh_pass) if config.tvheadend else None
        self.disk = Space(self.tvh)
        self.room = None    # what it last said about disk space
        self.fv = Freeview(config.postcode, config.nid)
        self.status = {}    # how each source got on last time
        self.full = {}      # when each source last loaded the whole week
        self.cache = {}     # recent catch-up lookups
        self.synced = 0     # when recordings were last checked

    # ---- keeping listings up to date

    def step(self, name, fn):
        try:
            detail = str(fn())
            self.status[name] = {"ok": True, "detail": detail, "at": int(time.time())}
            if "will be retried" not in detail and time.time() - self.full.get(name, 0) > 12 * 3600:
                self.full[name] = time.time()
        except Exception as x:
            self.status[name] = {"ok": False, "detail": "%s: %s" % (type(x).__name__, x), "at": int(time.time())}
        net.log(name, "ok" if self.status[name]["ok"] else "FAILED", self.status[name]["detail"])

    def by_norm(self):
        out = {}
        for c in self.store.q("SELECT * FROM channels"):
            out.setdefault((c["norm"], c["shift"]), []).append(c["key"])
        return out

    def use_channels(self, chans):
        if {c["key"] for c in chans} != {c["key"] for c in self.store.q("SELECT key FROM channels")}:
            self.full.clear()       # different channels: load the whole week again for them
        self.store.set_channels(chans)

    def load_tvh(self):
        try:
            chans = self.tvh.channels()
        except urllib.error.HTTPError as x:
            if x.code in (401, 403):
                raise ValueError("login refused (%s). Check TVH_USER and TVH_PASS, and that the user's access entry "
                                 "allows this server's address" % x.code)
            raise
        except urllib.error.URLError as x:
            if "SSL" in str(x):
                raise ValueError("something other than TVHeadend answered at %s. Check TVH_URL, including the port, "
                                 "which is usually :9981 (%s)" % (self.config.tvh_url, x.reason))
            raise
        if not chans:
            raise ValueError("TVHeadend returned no channels: check the user name and its access rights")
        self.use_channels(chans)
        return "%d channels, %d programmes" % (len(chans), sum(
            self.store.add_events(k, v, "tvh") for k, v in self.tvh.events().items() if k))

    def load_freeview(self):
        if not self.tvh or not self.store.q("SELECT 1 FROM channels LIMIT 1"):
            chans = self.fv.channels()
            if not chans:
                raise ValueError("Freeview returned no channels")
            self.use_channels(chans)
        days = self.days("Freeview", self.config.days_back + 1, self.config.days_ahead)
        names, n, got = self.by_norm(), 0, 0
        # The Freeview API wants the start of a day.
        today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        for d in days:
            data = self.fv.day((today + timedelta(days=d)).timestamp())
            got += any(data.values())
            for title, evs in data.items():
                for key in names.get(norm(title), []):
                    n += self.store.add_events(key, evs, "freeview")
        return "%d of %d days had listings, %d programmes used" % (got, len(days), n)

    def save(self, slug, evs, links, src, names):
        now = time.time()
        self.store.set_links(slug, evs, links)
        return sum(self.store.add_events(k, [e for e in evs if e["start"] < now], src)
                   for k in names.get((slug, 0), []))

    def load_itv(self):
        names, links, days = self.by_norm(), 0, self.days("ITVX", self.config.days_back, self.config.days_ahead)
        today = datetime.now(LONDON).date()

        def one(d):
            nonlocal links
            for slug, (evs, ln) in itv_day(today + timedelta(days=d)).items():
                self.save(slug, evs, ln, "itv", names)
                links += len(ln)
            time.sleep(.3)
        bad = each_day(days, one)
        return "%d programmes with catch-up links%s" % (links, missed(bad))

    def load_bbc(self):
        names, links, days = self.by_norm(), 0, self.days("iPlayer", self.config.days_back, self.config.days_ahead)
        today = datetime.now(LONDON).date()
        def one(d):
            nonlocal links
            for slug in BBC.values():
                if (slug, 0) in names:
                    evs, ln = bbc_day(slug, today + timedelta(days=d))
                    self.save(slug, evs, ln, "bbc", names)
                    links += len(ln)
                    time.sleep(.3)
        bad = each_day(days, one)
        return "%d programmes with catch-up links%s" % (links, missed(bad))

    def days(self, name, back, ahead):
        """Every day twice a day, and just the days around now in between."""
        if time.time() - self.full.get(name, 0) > 12 * 3600:
            return range(-back, ahead + 1)
        return range(-min(back, 1), min(ahead, 1) + 1)

    def refresh(self):
        c = self.config
        if self.tvh:
            self.step("TVHeadend", self.load_tvh)
        if c.freeview:
            self.step("Freeview", self.load_freeview)
        if "itv" in c.services:
            self.step("ITVX", self.load_itv)
        if "bbc" in c.services:
            self.step("iPlayer", self.load_bbc)
        if c.recording:
            self.step("Recordings", self.sync_recordings)
        if self.store.q("SELECT 1 FROM watchlist LIMIT 1"):
            self.step("Watchlist", self.check_watchlist)
        self.store.prune()

    def run(self):
        while True:
            self.refresh()
            # come back sooner while something is failing
            wait = 1800 if all(v["ok"] for v in self.status.values()) else 300
            for left in range(wait, 0, -600):
                time.sleep(min(left, 600))
                if left > 600 and self.store.q(self.JUST_ENDED, time.time() - 6 * 3600, time.time(), time.time() - 540):
                    self.step("Watchlist", lambda: self.check_watchlist(just_ended=True))

    # On the watchlist and finished in the last few hours, so likely to appear at any moment
    JUST_ENDED = "SELECT id, stop FROM watchlist WHERE answer IS NULL AND stop BETWEEN ? AND ? AND tried<?"

    # ---- answers for the add-on
    def grid(self, start, end):
        c = self.config
        if c.recording and time.time() - self.synced > 60:
            try:
                self.sync_recordings(timeout=5)
                self.space()
            except Exception as x:
                net.log("couldn't refresh recordings:", x)
        evs = {}
        for e in self.store.q("SELECT %s FROM events WHERE stop>? AND start<? ORDER BY start" % self.EVENT, start, end):
            evs.setdefault(e["chan"], []).append(e)
        out = self.channels()
        for ch in out:
            ch["events"] = evs.get(ch["key"], [])
        self.annotate(out)
        return {"now": int(time.time()), "start": start, "end": end, "channels": out, "features": {
            "live": c.live, "recording": c.recording, "tvheadend": c.tvheadend, "tuners": c.tuners,
            "no_recording": "" if not c.recording or any(ch["events"] and ch["key"][:2] != "fv" for ch in out) else
            "TVHeadend isn't answering the guide server, so nothing can be recorded at the moment.",
            "ready": self.ready(), "watching": self.store.q("SELECT COUNT(*) n FROM watchlist")[0]["n"], "timers": self.store.q(
                "SELECT COUNT(*) n FROM events WHERE dvr IS NOT NULL AND stop>?", time.time())[0]["n"] if c.recording else 0,
            "space": self.room if c.recording else None, "days_back": c.days_back, "days_ahead": c.days_ahead}}

    EVENT = ("id,chan,start,stop,title,subtitle,descr,image,series,episode,dvr,tvh_id IS NOT NULL AS can_series")

    def channels(self):
        """Every channel being shown, with its services and, for an SD channel, the key of its HD version."""
        c, out, best = self.config, [], {}
        for ch in self.store.q("SELECT key,name,number,logo,norm,shift,uuid FROM channels ORDER BY number,name"):
            if self.hidden(ch):
                continue
            ch["hd"] = is_hd(ch["name"])
            ch["service"] = self.service(ch["norm"])
            ch["live"] = live(ch["norm"], ch["shift"]) if ch["service"] and c.live != "off" else None
            if ch["hd"]:
                best.setdefault((ch["norm"], ch["shift"]), ch["key"])
            out.append(ch)
        for ch in out:
            ch["hd_key"] = None if ch["hd"] else best.get((ch["norm"], ch["shift"]))
        return out

    def annotate(self, chans):
        """Add what the add-on needs to know about each channel's events."""
        c = self.config
        early = {}          # programmes still to come that a service already has
        for x in self.store.q("SELECT norm, start, title FROM links WHERE stop>?", time.time()):
            early.setdefault(x["norm"], []).append(x)
        listed = self.store.q("SELECT id, norm, shift, start FROM watchlist")
        for ch in chans:
            key, shift = ch["norm"], ch["shift"]
            for e in ch["events"]:
                # A series needs TVHeadend's own listing. One programme can be recorded by its times alone.
                e["can_record"] = bool(ch["uuid"] and c.recording and e["stop"] > time.time())
                e["can_series"] = bool(e["can_series"] and e["can_record"])
                e["can_follow"] = bool(ch["uuid"] and c.recording and e["title"] and e["stop"] <= time.time())
                e["dvr"] = e["dvr"] if c.recording else None
                e["watch"] = next((w["id"] for w in listed if (w["norm"], w["shift"]) == (key, shift)
                                   and abs(w["start"] - e["start"]) <= 600), None)
                if e["start"] > time.time() and ch["service"]:
                    e["early"] = bool(self.best_link(early.get(key, []), e["start"] - shift, e["title"]))
        # The same programme on the HD version of an SD channel
        events = {ch["key"]: ch["events"] for ch in chans}
        for ch in chans:
            for e in ch["events"] if ch["hd_key"] else []:
                twins = events[ch["hd_key"]] if ch["hd_key"] in events else self.store.q(
                    "SELECT id, start, stop, dvr FROM events WHERE chan=? AND ABS(start-?)<=600", ch["hd_key"], e["start"])
                twin = min((t for t in twins if abs(t["start"] - e["start"]) <= 600),
                           key=lambda t: abs(t["start"] - e["start"]), default=None)
                if twin:
                    e["hd_id"], e["hd_dvr"] = twin["id"], twin["dvr"] if c.recording else None
        for ch in chans:
            for k in ("norm", "shift", "uuid"):
                del ch[k]

    def search(self, words):
        """Programmes matching some words: what's on or coming up first, then the past, newest first."""
        words, now = plain(words).split(), time.time()
        if not words:
            return []
        chans = {}
        for ch in self.channels():      # one row per programme, not one for each of SD, HD and +1
            if not ch["shift"] and not (ch["hd"] and any(o["hd_key"] == ch["key"] for o in chans.values())):
                chans[ch["key"]] = ch
        test = " AND ".join("plain(title || ' ' || COALESCE(%s,'')) LIKE ?" % "subtitle" for _ in words)
        rows = [e for e in self.store.q("SELECT %s FROM events WHERE %s" % (self.EVENT, test), *("%%%s%%" % w for w in words))
                if e["chan"] in chans]
        in_title = lambda e: all(w in plain(e["title"]) for w in words)
        rows.sort(key=lambda e: (not in_title(e), e["stop"] <= now, e["start"] if e["stop"] > now else -e["start"]))
        out = []
        for e in rows[:100]:
            out.append({**chans[e["chan"]], "events": [e]})
        self.annotate(out)
        return out

    def service(self, key):
        """The catch-up service for a channel, if it has one and it's switched on."""
        svc = service(key)
        return svc if svc in self.config.services else ""

    def hidden(self, ch):
        return bool(self.config.hidden & {str(ch["number"]), ch["name"].lower(),
                                          re.sub(r"\s+hd$", "", ch["name"].lower())})

    @staticmethod
    def best_link(rows, start, title):
        """The link for a programme, allowing for small differences in its time and name."""
        near = sorted((r for r in rows if abs(r["start"] - start) <= 1200), key=lambda r: abs(r["start"] - start))
        return next((r for r in near if alike(title, r["title"]) >= .6 or plain(title) in plain(r["title"])
                     or plain(r["title"]) in plain(title)), None)

    def link(self, slug, start, title):
        return self.best_link(self.store.q("SELECT * FROM links WHERE norm=? AND start BETWEEN ? AND ?",
                                           slug, start - 1200, start + 1200), start, title)

    def resolve(self, eid):
        """How to watch a programme on catch-up, whether or not it has been on yet."""
        rows = self.store.q("SELECT e.*, c.norm, c.shift, c.name FROM events e JOIN channels c ON c.key=e.chan "
                            "WHERE e.id=?", eid)
        if not rows:
            return {"result": "none", "message": "That programme is no longer in the guide."}
        cached = self.cache.get(eid)
        if cached and time.time() - cached[0] < 900:
            ans = cached[1]
        else:
            ans = self.look_up(rows[0])
            if ans["result"] != "none":
                self.cache[eid] = (time.time(), ans)
        return {**ans, **self.restart(rows[0])}

    def restart(self, ev):
        """For what's on now: opening the channel live in its app, where most let you go back to the start."""
        svc, now = self.service(ev["norm"]), time.time()
        if not svc or not ev["start"] <= now < ev["stop"]:
            return {}
        link = live(ev["norm"], ev["shift"])
        if not link:
            return {}
        return {"restart": link, "restart_note": "iPlayer only goes back two hours, so rewind as far as it lets you"
                if svc == "bbc" and now - ev["start"] > 2 * 3600 else
                "Choose Watch from start in BBC iPlayer" if svc == "bbc" else
                "If %s offers it, choose to watch from the start" % APPS[svc]}

    def look_up(self, ev):
        svc = self.service(ev["norm"])
        if not svc:
            return {"result": "none", "message": "%s doesn't have a catch-up service this guide can open." % ev["name"]}
        base = {"app": APPS[svc], "home": {"package": OFFICIAL[svc]["package"]}}
        ev = {**ev, "start": ev["start"] - ev["shift"], "stop": ev["stop"] - ev["shift"]}   # +1 shares the main channel
        early = ev["stop"] > time.time()
        try:
            return {**base, **self.find(ev, svc, early)}
        except Exception as x:
            net.log("lookup failed for", ev["title"], traceback.format_exc())
            return {**base, "result": "none", "message": "Couldn't look this up on %s just now." % APPS[svc],
                    "error": "%s: %s" % (type(x).__name__, x)}

    def find(self, ev, svc, early):
        app, started = APPS[svc], ev["start"] <= time.time()
        missing = {"result": "none", "message": "%s doesn't have this one until it finishes." % app if early and started
                   else "%s doesn't have this one yet." % app if early
                   else "%s isn't offering this one on catch-up." % app}
        if svc in ("itv", "bbc"):
            hit = self.link(ev["norm"], ev["start"], ev["title"])
            if not hit and svc == "bbc" and early and started:
                pid = bbc_now(BBC[ev["norm"]], ev["start"])
                hit = {"episode": pid, "film": 0} if pid else None
            elif not hit:       # it may have appeared since the last refresh
                day = datetime.fromtimestamp(ev["start"], LONDON).date()
                found = itv_day(day) if svc == "itv" else {ev["norm"]: bbc_day(BBC[ev["norm"]], day)}
                for slug, (evs, links) in found.items():
                    self.store.set_links(slug, evs, links)
                hit = self.link(ev["norm"], ev["start"], ev["title"])
            if not hit:
                return missing
            note = ""
            if svc == "itv" and not hit["film"]:
                when = datetime.fromtimestamp(ev["start"], LONDON)
                series = " (series %s)" % ev["series"] if ev["series"] else ""
                note = "Pick the episode you want" + series if not started else "Look for the one shown %s %d %s%s" % (
                    when.strftime("%a"), when.day, when.strftime("%b, %H:%M"), series)
            return {"result": "play", "note": note, "official": official(svc, episode=hit["episode"])}
        eps, sure = rank_episodes(ev, (c4_episodes if svc == "c4" else c5_episodes)(ev), early)
        if not eps:
            return missing
        if sure:
            return {"result": "play", "label": label_for(eps[0]), "official": eps[0]["official"]}
        return {"result": "choose", "options": [{"label": label_for(e), "official": e["official"]} for e in eps[:40]]}

    # ---- watchlist
    def watchlist(self):
        out = []
        for w in self.store.q("SELECT * FROM watchlist ORDER BY start DESC"):
            svc = self.service(w["norm"])
            out.append({k: w[k] for k in ("id", "name", "start", "stop", "title", "subtitle", "descr", "image")})
            out[-1].update(app=APPS.get(svc, ""), ready=bool(w["answer"]))
        return out

    def add_to_watchlist(self, eid):
        rows = self.store.q("SELECT e.*, c.norm, c.shift, c.name, c.number FROM events e "
                            "JOIN channels c ON c.key=e.chan WHERE e.id=?", eid)
        if not rows:
            return {"ok": False, "message": "That programme is no longer in the guide."}
        ev = rows[0]
        if not self.service(ev["norm"]):
            return {"ok": False, "message": "%s doesn't have a catch-up service, so there'd be nothing to open later."
                    % ev["name"]}
        cols = ("norm", "shift", "name", "number", "start", "stop", "title", "subtitle", "descr", "image", "series", "episode")
        ev["told"] = int(ev["stop"] <= time.time())     # only worth saying it's ready if it had to be waited for
        cols += ("told",)
        self.store.run("INSERT OR IGNORE INTO watchlist(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))),
                       *(ev[c] for c in cols))
        return {"ok": True, "message": "Added to your watchlist: " + ev["title"]}

    def remove_from_watchlist(self, wid):
        ok = self.store.run("DELETE FROM watchlist WHERE id=?", wid)
        return {"ok": bool(ok), "message": "Removed from your watchlist" if ok else "That wasn't on your watchlist"}

    def ready(self):
        """Programmes on the watchlist that have become available since anyone was told."""
        return [{"id": w["id"], "title": without_new(w["title"]), "app": APPS.get(self.service(w["norm"]), "catch-up")}
                for w in self.store.q("SELECT id, title, norm FROM watchlist WHERE answer IS NOT NULL AND told=0")]

    def told(self, wid):
        self.store.run("UPDATE watchlist SET told=1 WHERE id=?", wid)
        return {"ok": True}

    def resolve_watch(self, wid):
        rows = self.store.q("SELECT * FROM watchlist WHERE id=?", wid)
        if not rows:
            return {"result": "none", "message": "That's no longer on your watchlist."}
        if rows[0]["answer"]:
            return json.loads(rows[0]["answer"])
        ans = self.look_up(rows[0])
        if ans["result"] == "play":
            self.store.run("UPDATE watchlist SET answer=? WHERE id=?", json.dumps(ans), wid)
        return ans

    def check_watchlist(self, just_ended=False):
        """Find and keep each link while the listings still have it, as they only go back a week."""
        now, found = time.time(), 0
        rows = self.store.q(self.JUST_ENDED, now - 6 * 3600, now, now - 540)
        if not just_ended:
            rows += [w for w in self.store.q("SELECT id, stop FROM watchlist WHERE answer IS NULL AND stop>? AND tried<?",
                                             now - 14 * 86400, now - 3 * 3600) if w not in rows]
        for w in rows:
            ans = self.resolve_watch(w["id"])
            found += ans["result"] == "play"
            if w["stop"] < now or ans["result"] == "play":
                self.store.run("UPDATE watchlist SET tried=? WHERE id=?", now, w["id"])
        return "%d new links found" % found

    def pictures(self, titles):
        """{title: image address} for as many of these as are known."""
        known = {p["title"]: p["image"] for p in self.store.q("SELECT title, image FROM pictures")}
        return {t: known[plain(t)] for t in titles if plain(t) in known}

    # ---- recording
    def timers(self):
        """What's set to record, soonest first, with pictures and descriptions where the listings have them."""
        out = []
        recordings = self.tvh.recordings() if self.config.recording else []
        for r in sorted(recordings, key=lambda r: r["start"]):
            ev = (self.store.q("SELECT subtitle, descr, image FROM events WHERE chan=? AND ABS(start-?)<=60",
                               r.get("channel"), r["start"]) or [{}])[0]
            out.append({"uuid": r["uuid"], "title": r.get("disp_title") or "Recording", "channel": r.get("channel"),
                        "name": r.get("channelname") or "", "start": r["start"], "stop": r["stop"],
                        "subtitle": r.get("disp_subtitle") or ev.get("subtitle") or "",
                        "descr": r.get("disp_description") or ev.get("descr") or "", "image": ev.get("image") or "",
                        "recording": r.get("sched_status") == "recording", "series": bool(r.get("autorec"))})
        # A series with nothing in the listings yet would otherwise be impossible to see or cancel.
        names = {c["uuid"]: c["name"] for c in self.store.q("SELECT uuid, name FROM channels")}
        busy = {r.get("autorec") for r in recordings}
        rules = self.waiting_rules() if self.config.recording else []
        usual = self.tvh.dvr_config().get("record", RECORD_ALL) if any(r.get("record") == AS_PROFILE for r in rules) else 0
        repeats = {r["uuid"] for r in rules if (usual if r.get("record") == AS_PROFILE else r.get("record")) == RECORD_ALL}
        for t, r in zip(out, sorted(recordings, key=lambda r: r["start"])):
            t["repeats"] = r.get("autorec") in repeats
        for r in rules:
            if r["uuid"] not in busy:
                out.append({"uuid": r["uuid"], "title": self.rule_name(r), "channel": r.get("channel"), "start": 0, "stop": 0,
                            "name": names.get(r.get("channel"), ""), "subtitle": "", "image": "", "recording": False,
                            "series": True, "waiting": True, "repeats": r["uuid"] in repeats, "descr": "It will be recorded when it's next in the listings."})
        missing = self.pictures([t["title"] for t in out if not t["image"]])
        for t in out:
            t["image"] = t["image"] or missing.get(t["title"], "")
        return out

    def waiting_rules(self):
        try:
            return self.tvh.series()
        except Exception as x:          # the recordings themselves are still worth showing
            net.log("couldn't get the series list:", x)
            return []

    def sync_recordings(self, timeout=30):
        """Mark programmes so the guide matches TVHeadend, whoever set the recording."""
        self.synced = time.time()
        marks = [(("recording" if e.get("sched_status") == "recording" else "scheduled")
                  + ("-series" if e.get("autorec") else ""), e.get("channel"), e.get("start"))
                 for e in self.tvh.recordings(timeout)]
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE events SET dvr=NULL WHERE dvr IS NOT NULL")
            self.store.db.executemany("UPDATE events SET dvr=? WHERE chan=? AND ABS(start-?)<=60", marks)

    def space(self, recordings=None, new=None):
        """Room left for recordings. {} if TVHeadend won't say, which never gets in the way of recording."""
        try:
            now = self.disk.check(self.tvh.recordings() if recordings is None else recordings, new) if self.config.recording else None
        except Exception as x:
            net.log("couldn't check disk space:", x)
            now = None
        self.room = {k: v for k, v in now.items() if k != "new"} if now else None
        return now or {}

    def space_warning(self, ev, recordings):
        """Why there might not be room for a programme, or an empty string."""
        name = (self.store.q("SELECT name FROM channels WHERE key=?", ev["chan"]) or [{"name": ""}])[0]["name"]
        new = self.space(recordings, {"channel": ev["chan"], "channelname": name, "start": ev["start"],
                                      "stop": ev["stop"]}).get("new")
        if not new:
            return ""
        if not new["fits"]:
            return "There may not be enough space to record %s. It needs about %s, and %s." % (
                ev["title"], size(new["needs"]), "there'll be %s left by then" % size(new["left"]) if new["left"] >= 1e8
                else "the space is full or already spoken for")
        if new["spoils"]:
            return "There's room for %s, but then there may not be enough for %s." % (
                ev["title"], self.describe(new["spoils"][0]))
        return ""

    def tell_tvh(self, eid, action):
        """Run action(event), then refresh the marks. Turns failures into something readable."""
        if not self.config.recording:
            return {"ok": False, "message": "Recording is switched off on the guide server."}
        rows = self.store.q("SELECT e.*, c.uuid FROM events e JOIN channels c ON c.key=e.chan WHERE e.id=?", eid)
        if not rows or not rows[0]["uuid"]:
            return {"ok": False, "message": "TVHeadend doesn't have that programme's channel."}
        return self.change_tvh(lambda: action(rows[0]))

    def change_tvh(self, action):
        try:
            message = action()
            if isinstance(message, dict):
                return message
            time.sleep(1)           # series recordings take a moment to find their episodes
            self.sync_recordings()
            self.space()
        except LookupError as x:
            return {"ok": False, "message": str(x.args[0])}
        except urllib.error.HTTPError as x:
            return {"ok": False, "message": "TVHeadend refused (error %s). Its user may not be allowed to record." % x.code}
        except Exception as x:
            return {"ok": False, "message": "Couldn't reach TVHeadend: %s" % x}
        return {"ok": True, "message": message}

    def clash(self, chan, start, stop, recordings):
        """A recording on another channel that leaves no tuner free, or None."""
        if not self.config.tuners:
            return None
        others = [r for r in recordings if r.get("channel") != chan and r["start"] < stop - 60 and r["stop"] > start + 60]
        for t in [start] + [r["start"] for r in others if r["start"] > start]:
            on = {r["channel"]: r for r in others if r["start"] <= t < r["stop"]}
            if len(on) >= self.config.tuners:
                return next(iter(on.values()))
        return None

    @staticmethod
    def describe(r):
        a, b = (datetime.fromtimestamp(r[k], LONDON) for k in ("start", "stop"))
        return "%s on %s, %s %d %s to %s" % (r.get("disp_title") or "another programme", r.get("channelname") or "another channel",
                                             a.strftime("%a"), a.day, a.strftime("%b, %H:%M"), b.strftime("%H:%M"))

    def record(self, eid, series=False, anyway=False):
        """Set a recording. If space looks short it asks first, unless `anyway` is set."""
        def go(ev):
            every, late, intro = self.tvh.recordings(), ev["stop"] <= time.time(), ""
            if late:                    # it has been on, so start from the next one
                if not series:
                    raise LookupError("That has already finished, so it can't be recorded.")
                if self.following(ev):
                    raise LookupError("%s is already set to record as a series." % without_new(ev["title"]))
                nxt = self.next_showing(ev)
                if not nxt:
                    self.tvh.record_series(ev["uuid"], ev["title"])
                    return "%s will be recorded when it's next on. There are no more in the listings yet." % without_new(ev["title"])
                ev = {**nxt, "uuid": ev["uuid"]}
                a = datetime.fromtimestamp(ev["start"], LONDON)
                intro = ". The next one is %s %d %s, %s" % (a.strftime("%a"), a.day, a.strftime("%b"), a.strftime("%H:%M"))
            busy = self.clash(ev["chan"], max(ev["start"], int(time.time())), ev["stop"], every)
            if busy:
                raise LookupError("Can't record %s. Your tuner is already set to record %s." % (ev["title"], self.describe(busy)))
            warning = "" if anyway else self.space_warning(ev, every)
            if warning:
                return {"ok": False, "confirm": True, "message": warning}
            if ev["tvh_id"]:
                path = "dvr/autorec/create_by_series" if series else "dvr/entry/create_by_event"
                made = self.tvh.api(path, {"event_id": ev["tvh_id"], "config_uuid": ""}, post=True)
                if series:
                    intro += self.skip_repeats(ev, made)
            elif series:
                raise LookupError("TVHeadend hasn't got this programme in its own listings yet, so it can't record the "
                                  "series. You can still record this one.")
            else:
                self.tvh.record_times(ev["uuid"], ev["start"], ev["stop"], ev["title"], ev["subtitle"])
            if series:
                return "Recording the series: " + ev["title"] + intro + self.series_problems(ev)
            return ("Recording the rest of " if ev["start"] <= time.time() else "Set to record: ") + ev["title"]
        return self.tell_tvh(eid, go)

    def skip_repeats(self, ev, made):
        """Tell a new series rule not to record repeats. Returns a warning if TVHeadend won't have it."""
        try:
            rule = made.get("uuid")
            rule = rule[0] if isinstance(rule, list) and rule else rule or next(
                r["uuid"] for r in self.tvh.series() if plain(self.rule_name(r)) == plain(ev["title"])
                and r.get("channel") in (ev["uuid"], "", None))
            self.tvh.record_once(rule)
            return ""
        except Exception as x:
            net.log("couldn't switch off repeats:", x)
            return ". It may record repeats, as TVHeadend wouldn't change that setting"

    def series_once(self, uuid):
        """Stop recording repeats of a series, given one of its recordings or the rule itself."""
        def go():
            rule = next((r["autorec"] for r in self.tvh.recordings() if r["uuid"] == uuid and r.get("autorec")), uuid)
            if not any(r["uuid"] == rule for r in self.tvh.series()):
                raise LookupError("That series is no longer set to record.")
            self.tvh.record_once(rule)
            return "Repeats of this series won't be recorded"
        if not self.config.recording:
            return {"ok": False, "message": "Recording is switched off on the guide server."}
        return self.change_tvh(go)

    def next_showing(self, ev):
        """The next programme with the same name on the same channel that TVHeadend knows about."""
        return next((e for e in self.store.q("SELECT * FROM events WHERE chan=? AND start>? AND tvh_id IS NOT NULL ORDER BY start",
                                             ev["chan"], time.time()) if plain(e["title"]) == plain(ev["title"])), None)

    @staticmethod
    def rule_name(r):
        """A series rule's name, or its pattern with the punctuation taken off."""
        return r.get("name") or re.sub(r"^\^(\(New: \*\)\?)?|\$$|\\\\", "", r.get("title") or "") or "Series"

    def following(self, ev):
        """Is there already a series rule for this programme on this channel?"""
        return any(plain(self.rule_name(r)) == plain(ev["title"]) and r.get("channel") in (ev["uuid"], "", None)
                   for r in self.tvh.series())

    def series_problems(self, ev):
        """A warning about later episodes that another recording, or a full disk, would get in the way of."""
        time.sleep(1)               # TVHeadend takes a moment to find the episodes
        every = self.tvh.recordings()
        auto = {r["autorec"] for r in every if r.get("autorec") and r["channel"] == ev["chan"]
                and abs(r["start"] - ev["start"]) <= 60}
        bad = [b for b in (self.clash(r["channel"], r["start"], r["stop"], every)
                           for r in every if r.get("autorec") in auto) if b]
        out = ". But your tuner can't do every episode. It clashes with " + "; ".join(
            self.describe(b) for b in bad[:3]) if bad else ""
        short = self.space(every).get("short")
        return out + (". There may not be enough space for everything that's set to record." if short else "")

    def cancel(self, eid, series=False):
        def go(ev):
            mine = [e for e in self.tvh.recordings()
                    if e.get("channel") == ev["chan"] and abs(e.get("start", 0) - ev["start"]) <= 60]
            if not mine:
                raise LookupError("TVHeadend isn't set to record that.")
            return self.stop_recording(mine[0], series)
        return self.tell_tvh(eid, go)

    def cancel_timer(self, uuid, series=False):
        """The same, from the list of what's set to record."""
        def go():
            mine = [r for r in self.tvh.recordings() if r["uuid"] == uuid]
            if not mine and any(r["uuid"] == uuid for r in self.tvh.series()):
                self.tvh.api("idnode/delete", {"uuid": uuid}, post=True)
                return "Series recording cancelled"
            if not mine:
                raise LookupError("That's no longer set to record.")
            return self.stop_recording(mine[0], series)
        if not self.config.recording:
            return {"ok": False, "message": "Recording is switched off on the guide server."}
        return self.change_tvh(go)

    def stop_recording(self, r, series):
        if series and r.get("autorec"):
            self.tvh.api("idnode/delete", {"uuid": r["autorec"]}, post=True)
        running = r.get("sched_status") == "recording"
        if running:                 # stop keeps what has been recorded so far
            self.tvh.api("dvr/entry/stop", {"uuid": r["uuid"]}, post=True)
        elif not series:
            self.tvh.api("dvr/entry/cancel", {"uuid": r["uuid"]}, post=True)
        return "Series recording cancelled" if series else "Recording stopped" if running else "Recording cancelled"
