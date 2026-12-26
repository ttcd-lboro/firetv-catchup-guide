"""Channels and listings from Freeview."""
import re

from . import net
from .text import duration, norm, series_ep, to_epoch


class Freeview:
    BASE = "https://www.freeview.co.uk/api/"

    """Channels and listings from freeview.co.uk, which also keeps the past week."""

    def __init__(self, postcode="", nid=""):
        self.postcode, self.nid = postcode, nid

    def region(self):
        if not self.nid:
            self.nid = "64257"
            if self.postcode:
                try:
                    d = net.fetch_json(self.BASE + "get-network-id", {"postcode": self.postcode.replace(" ", "")})
                    self.nid = str(d["data"]["network_id"])
                except Exception as x:
                    net.log("Freeview region lookup failed, using London:", x)
        return self.nid

    def channels(self):
        d = net.fetch_json(self.BASE + "channel-list", {"nid": self.region()})
        out = []
        for s in (d.get("data") or {}).get("services", []):
            n, shift = norm(s.get("title") or "")
            out.append(dict(key="fv" + str(s["service_id"]), name=s.get("title") or "",
                            number=int(s.get("logical_channel_number") or 9999), uuid="",
                            logo=s.get("service_image") or "", norm=n, shift=shift))
        return out

    def day(self, start):
        """{channel title: [events]} for the day beginning at `start`."""
        d = net.fetch_json(self.BASE + "tv-guide", {"nid": self.region(), "start": int(start)})
        out = {}
        for p in (d.get("data") or {}).get("programs", []):
            evs = out.setdefault(p.get("title") or "", [])
            for e in p.get("events", []):
                st = to_epoch(e.get("start_time"))
                if not st:
                    continue
                sub = re.sub(r"^\d{5,}\.\s*", "", e.get("secondary_title") or "")   # stray internal ids
                s, n = series_ep(sub)
                evs.append(dict(start=st, stop=st + duration(e.get("duration")), title=e.get("main_title") or "",
                                subtitle=sub, descr="", image=e.get("image_url") or e.get("fallback_image_url") or "",
                                series=s, episode=n))
        return out
