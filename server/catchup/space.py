"""How much room is left for recordings, and whether what's set to record will fit."""
import re
import time
from statistics import median

HOUR, MB = 3600, 1024 * 1024
TYPICAL = {True: 3.0e9 / HOUR, False: 1.2e9 / HOUR}     # bytes a second on Freeview, for HD and standard channels
UNTIL_SPACE_NEEDED = 2147483646     # TVHeadend's number for "keep until space is needed"


def is_hd(name):
    return bool(re.search(r"HD\b", name or ""))


def size(n):
    """Bytes in words: '3 GB'"""
    if n >= 1e12:
        return "%.1f TB" % (n / 1e12)
    return "%d GB" % round(n / 1e9) if n >= 1e9 else "less than 1 GB"


def times(r):
    """When a recording really starts and stops, with any extra minutes TVHeadend adds."""
    return r.get("start_real") or r["start"], r.get("stop_real") or r["stop"]


class Space:
    def __init__(self, tvh):
        self.tvh = tvh
        self.learned, self.rates = 0, {}
        self.reserve, self.limit, self.clearable = 0, 0, 0

    def learn(self):
        """TVHeadend's own limits, and how big recordings have turned out so far."""
        config = self.tvh.dvr_config()
        self.reserve = config.get("storage-mfree", 1000) * MB
        self.limit = config.get("storage-mused", 0) * MB
        seen, self.clearable = {}, 0
        for r in self.tvh.finished():
            a, b = times(r)
            bytes_, hd = r.get("filesize") or 0, is_hd(r.get("channelname"))
            if (r.get("removal") or config.get("removal-days")) == UNTIL_SPACE_NEEDED:
                self.clearable += bytes_
            if b - a >= 600 and .15 < bytes_ / (b - a) / TYPICAL[hd] < 4:     # ignore ones that went wrong
                for k in (r.get("channel"), hd):
                    seen.setdefault(k, []).append(bytes_ / (b - a))
        self.rates = {k: median(v) for k, v in seen.items()}
        self.learned = time.time()

    def rate(self, channel, name):
        """Bytes a second: from this channel's recordings, else similar channels', else what's typical."""
        return self.rates.get(channel) or self.rates.get(is_hd(name)) or TYPICAL[is_hd(name)]

    def needs(self, r):
        a, b = times(r)
        return max(0, b - max(a, time.time())) * self.rate(r.get("channel"), r.get("channelname"))

    def check(self, recordings, new=None):
        """The state of the disk, or None if TVHeadend won't say. `new` is a recording that's being considered."""
        disk = self.tvh.disk()
        if not disk:
            return None
        if time.time() - self.learned > 600:
            self.learn()
        room = disk["free"] - self.reserve
        if self.limit:
            room = min(room, self.limit - disk["used"])
        room = max(0, room + self.clearable)

        def too_much(rows):
            """The recordings that won't fit, taking them in the order they'll happen."""
            total, out = 0, []
            for r in sorted(rows, key=lambda r: r["start"]):
                total += self.needs(r)
                if total > room:
                    out.append(r)
            return out
        short = too_much(recordings)
        out = {"free": disk["free"], "total": disk["total"], "booked": sum(map(self.needs, recordings)), "room": room,
               "short": [r.get("disp_title") or "Recording" for r in short], "clears": self.clearable > 0}
        if new:
            before = sum(self.needs(r) for r in recordings if r["start"] <= new["start"])
            worse = too_much(recordings + [new])
            out["new"] = {"needs": self.needs(new), "left": max(0, room - before), "fits": new not in worse,
                          "spoils": [r for r in worse if r is not new and r not in short]}
        return out
