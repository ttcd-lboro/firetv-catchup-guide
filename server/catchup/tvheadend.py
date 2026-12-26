"""Optional: live channels, listings and recording from a TVHeadend server."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from . import net
from .text import norm, series_ep, without_new


# TVHeadend's numbers for how a series treats repeats
RECORD_ALL, DIFFERENT_EPISODE, UNIQUE, AS_PROFILE = 0, 1, 14, 15


class TVH:
    """The parts of TVHeadend's API that the guide uses."""

    def __init__(self, url, user="", password=""):
        self.url = url.rstrip("/")
        pw = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        handlers = [urllib.request.ProxyHandler({})]
        if user:
            pw.add_password(None, self.url, user, password)
            handlers += [urllib.request.HTTPDigestAuthHandler(pw), urllib.request.HTTPBasicAuthHandler(pw)]
        self.opener = urllib.request.build_opener(*handlers)

    def api(self, path, params=None, post=False, timeout=90):
        if post:
            return net.fetch_json(self.url + "/api/" + path, opener=self.opener,
                              data=urllib.parse.urlencode(params or {}).encode())
        return net.fetch_json(self.url + "/api/" + path, params, opener=self.opener, timeout=timeout)

    def channels(self):
        out = []
        for c in self.api("channel/grid", {"limit": 5000, "sort": "number"}).get("entries", []):
            if not c.get("enabled", True) or not c.get("name"):
                continue
            n, shift = norm(c["name"])
            icon = c.get("icon") or ""
            out.append(dict(key=c["uuid"], name=c["name"], number=int(float(c.get("number") or 9999)),
                            uuid=c["uuid"], logo=icon if icon.startswith("http") else "", norm=n, shift=shift))
        return out

    def events(self):
        by = {}
        for e in self.api("epg/events/grid", {"limit": 100000}).get("entries", []):
            s, p = e.get("seasonNumber"), e.get("episodeNumber")
            if p is None:
                s, p = series_ep(e.get("subtitle"), e.get("summary"), e.get("description"))
            img = e.get("image") or ""
            by.setdefault(e.get("channelUuid"), []).append(dict(
                start=e["start"], stop=e["stop"], title=e.get("title") or "", subtitle=e.get("subtitle") or "",
                descr=e.get("description") or e.get("summary") or "", image=img if img.startswith("http") else "",
                series=s, episode=p, tvh_id=e.get("eventId"), dvr=e.get("dvrState")))
        return by

    def recordings(self, timeout=30):
        """What TVHeadend will record, or is recording now."""
        every = self.api("dvr/entry/grid_upcoming", {"limit": 10000, "duplicates": 0}, timeout=timeout).get("entries", [])
        return [r for r in every if not r.get("duplicate")]     # it won't record repeats it has spotted

    def series(self):
        """The series rules that are switched on."""
        return [r for r in self.api("dvr/autorec/grid", {"limit": 10000}, timeout=10).get("entries", [])
                if r.get("enabled", True)]

    def once_mode(self):
        """TVHeadend's setting for skipping repeats. Newer versions compare the broadcaster's own programme ID, then
        episode numbers, then descriptions. Older ones can only do episode numbers."""
        try:
            props = self.api("dvr/autorec/class", timeout=10).get("props", [])
            modes = [o.get("key") for p in props if p.get("id") == "record" for o in p.get("enum") or []]
        except Exception as x:
            net.log("couldn't read the choices for repeats:", x)
            modes = []
        return UNIQUE if UNIQUE in modes else DIFFERENT_EPISODE

    def record_once(self, rule):
        """Stop a series rule from recording repeats."""
        self.api("idnode/save", {"node": json.dumps({"uuid": rule, "record": self.once_mode()})}, post=True)

    def record_series(self, channel, title):
        """Record everything with this name on a channel from now on, for when none are in the listings yet."""
        name = without_new(title)
        conf = {"enabled": True, "name": name, "channel": channel, "comment": "Catch-up Guide",
                "record": self.once_mode(), "title": "^(New: *)?%s$" % re.sub(r"([\\.\[\]{}()*+?^$|])", r"\\\1", name)}
        if not self.api("dvr/autorec/create", {"conf": json.dumps(conf)}, post=True).get("uuid"):
            raise LookupError("TVHeadend didn't accept that series.")

    def finished(self):
        """What has been recorded and kept."""
        return self.api("dvr/entry/grid_finished", {"limit": 10000}, timeout=10).get("entries", [])

    def dvr_config(self):
        """TVHeadend's default recording profile, or {} if this user can't see it."""
        try:
            every = self.api("dvr/config/grid", {"limit": 100}, timeout=10).get("entries", [])
        except urllib.error.HTTPError:
            return {}
        return next((c for c in every if not c.get("name")), every[0] if every else {})

    def disk(self):
        """Bytes free, in total, and used by recordings, on the default profile's disk. None if it won't say."""
        def ask(path, params=None):
            try:
                return net.fetch_json(self.url + path, params, opener=self.opener, timeout=5)
            except urllib.error.HTTPError:      # not in this version, or not allowed
                return {}
        info = ask("/api/access/whoami")
        if "totaldiskspace" not in info:        # older versions only say it here
            info = next((m for m in ask("/comet/poll", {"immediate": 1}).get("messages", []) if "totaldiskspace" in m), {})
        if not info.get("totaldiskspace"):
            return None
        return {"free": info.get("freediskspace", 0), "total": info["totaldiskspace"], "used": info.get("useddiskspace", 0)}

    def record_times(self, channel, start, stop, title, subtitle=""):
        """Record a channel between two times, for a programme that's missing from TVHeadend's own listings."""
        conf = {"enabled": True, "channel": channel, "start": start, "stop": stop, "lang": "eng",
                "disp_title": title or "Recording", "disp_subtitle": subtitle or "", "comment": "Catch-up Guide"}
        if not self.api("dvr/entry/create", {"conf": json.dumps(conf)}, post=True).get("uuid"):
            raise LookupError("TVHeadend didn't accept that recording. It may already be set to record it.")
