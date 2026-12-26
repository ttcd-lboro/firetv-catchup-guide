"""Working out which on-demand episode a broadcast was."""
import re
from datetime import datetime

from .text import LONDON, alike, plain, series_ep, without_new


def rank_episodes(ev, eps, early=False):
    """Score each on-demand episode against the broadcast. 70+ means sure."""
    day = datetime.fromtimestamp(ev["start"], LONDON).date().isoformat()
    s, n = ev.get("series"), ev.get("episode")
    if n is None:
        s, n = series_ep(ev.get("subtitle"), ev.get("descr"))
    named = [e for e in eps if plain(e.get("title")) == plain(ev["title"])]
    for e in eps:
        score = 0
        if n and e.get("episode"):
            if e["episode"] == n and (not s or not e.get("series") or e["series"] == s):
                score += 90 if s and e.get("series") else 55
            else:
                score -= 60
        if e.get("title") and (alike(ev.get("subtitle"), e["title"]) > .85
                               or (len(plain(e["title"])) > 7 and plain(e["title"]) in plain(ev.get("descr"))
                                   and plain(e["title"]) != plain(ev["title"]))):
            score += 75
        if len(named) == 1 and e is named[0]:      # the broadcast has the episode's name, not the show's
            score += 75
        if e.get("date") == day:
            score += 55
        if e.get("descr") and alike(ev.get("descr", "")[:180], e["descr"][:180]) > .6:
            score += 75
        e["score"] = score
    eps.sort(key=lambda e: -e["score"])
    # A lone episode is usually the one, unless it's a series whose next episode hasn't been shown yet.
    if len(eps) == 1 and eps[0]["score"] >= 0 and not (early and eps[0].get("episode")):
        eps[0]["score"] = max(75, eps[0]["score"])
    sure = bool(eps) and eps[0]["score"] >= 70 and (len(eps) == 1
                                                       or eps[0]["score"] - eps[1]["score"] >= 15)
    return eps, sure


def best_show(title, names):
    shows = sorted(((alike(title, n), v) for n, v in names), key=lambda x: -x[0])
    if shows and shows[0][0] >= .8:
        return shows[0][1]
    # "Big Fat Quiz of the Year 2026" is an episode of "Big Fat Quiz"
    inside = [(len(plain(n)), v) for n, v in names if " " in plain(n) and plain(title).startswith(plain(n) + " ")]
    return max(inside, key=lambda x: x[0])[1] if inside else None


def searches(title):
    """What to look for, most exact first: the title, the part before a colon, then its first three words."""
    title = without_new(title)
    short = re.split(r":| - ", title)[0].strip()
    return list(dict.fromkeys(x for x in (title, short, " ".join(short.split()[:3])) if x))


def label_for(e):
    bits = []
    if e.get("series") and e.get("episode"):
        bits.append("S%s E%s" % (e["series"], e["episode"]))
    elif e.get("series"):
        bits.append("Series %s" % e["series"])
    return " - ".join(bits + [e.get("title") or "Episode"])


