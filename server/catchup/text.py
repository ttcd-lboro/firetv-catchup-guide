"""Making sense of channel names, dates and listing text."""
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
DAY = 86400


def norm(name):
    """'ITV1 HD' -> ('itv1', 0); 'Channel 4+1' -> ('channel4', 3600)."""
    n = name.lower().strip()
    shift = 3600 if re.search(r"\+\s*1$|\+1\b", n) else 0
    n = re.sub(r"\+\s*1\b", "", n)
    n = re.sub(r"\b(hd|sd|uhd)\b", "", n)
    n = re.sub(r"[^a-z0-9]", "", n)
    n = {"itv": "itv1", "five": "5", "channel5": "5", "itvbe": "itvquiz"}.get(n, n)
    for base in ("bbcone", "bbctwo"):
        n = base if n.startswith(base) else n
    n = {"bbc1": "bbcone", "bbc2": "bbctwo", "bbc3": "bbcthree", "bbc4": "bbcfour"}.get(n, n)
    if n.startswith("itv1"):
        n = "itv1"
    return n, shift


def to_epoch(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v / 1000 if v > 1e11 else v)
    s = str(v).strip()
    if s.isdigit():
        return to_epoch(int(s))
    s = re.sub(r"\.\d+", "", s).replace("Z", "+00:00")
    s = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", s)
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())


def duration(s):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * DAY + h * 3600 + mi * 60 + se


def series_ep(*texts):
    """Find series and episode numbers in listing text."""
    for t in texts:
        for rx in (r"\bS(?:eries)?\.?\s*(\d+)[,:\s]*E(?:p(?:isode)?)?\.?\s*(\d+)",
                   r"\bSeason\s*(\d+)[,:\s]*Ep(?:isode)?\.?\s*(\d+)"):
            m = re.search(rx, t or "", re.I)
            if m:
                return int(m[1]), int(m[2])
        m = re.search(r"\bEp(?:isode)?\.?\s*(\d+)\b", t or "", re.I) or re.search(r"^\s*(\d+)/\d+", t or "")
        if m:
            return None, int(m[1])
    return None, None


def without_new(title):
    """Listings put "New: " in front of some titles, which the broadcasters' own searches don't understand."""
    return re.sub(r"^new:\s*", "", title or "", flags=re.I)


def plain(s):
    s = without_new((s or "").lower().replace("&", "and"))
    return re.sub(r"[^a-z0-9 ]", "", s).strip()


def alike(a, b):
    a, b = plain(a), plain(b)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0
