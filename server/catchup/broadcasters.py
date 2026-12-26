"""Reading each broadcaster's own site for listings and on-demand episodes."""
import json
import re
import time
from datetime import datetime

from . import net
from .links import official
from .matching import best_show, searches
from .text import LONDON, norm, series_ep, to_epoch


def page_props(html):
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise ValueError("ITVX page had no data in it")
    return json.loads(m[1])["props"]["pageProps"]


ITV_HEADERS = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
               "Origin": "https://www.itv.com", "Referer": "https://www.itv.com/", "Sec-Fetch-Dest": "empty",
               "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-site", "Cache-Control": "no-cache"}


def each_day(days, fn):
    """Run fn for every day, trying a failed day once more. One bad day doesn't lose the rest."""
    bad, last = 0, None
    for d in days:
        for attempt in (1, 2):
            try:
                fn(d)
                break
            except Exception as x:
                last = x
                if attempt == 2:
                    bad += 1
                else:
                    time.sleep(3)
        if bad >= 3 and bad == d - days[0] + 1:    # nothing is getting through, so stop asking
            raise last
    if bad == len(days):
        raise last
    return bad


def missed(bad):
    return ", %d days didn't load and will be retried" % bad if bad else ""


def itv_day(day):
    """ITVX's own guide for one date: {norm channel: (events, links)}."""
    page = net.fetch("https://www.itv.com/watch/tv-guide/" + day.isoformat(), headers=ITV_HEADERS)
    data = page_props(page).get("tvGuideData") or {}
    out = {}
    for chan, items in data.items():
        key = norm(chan)[0]
        evs, links = out.setdefault(key, ([], []))
        for i in items or []:
            st, en = to_epoch(i.get("start")), to_epoch(i.get("end"))
            if not st or not en:
                continue
            s, n = i.get("seriesNumber"), i.get("episodeNumber")
            evs.append(dict(start=st, stop=en, title=i.get("title") or "", descr=i.get("description") or "",
                            subtitle="Series %s, Episode %s" % (s, n) if s and n else "",
                            image="", series=s, episode=n))
            # Set for programmes still to come as well, if ITVX already has them.
            if i.get("episodeAvailableNow") and i.get("programmeLink") and i.get("titleCCId"):
                links.append((key, st, en, i.get("title") or "", i["titleCCId"], int(not s)))
    return out


def walk(o):
    if isinstance(o, dict):
        yield o
        o = o.values()
    elif not isinstance(o, list):
        return
    for v in o:
        yield from walk(v)


def redux(html):
    m = re.search(r"__IPLAYER_REDUX_STATE__\s*=\s*", html)
    if not m:
        raise ValueError("iPlayer page had no data in it")
    return json.JSONDecoder().raw_decode(html, m.end())[0]


def first(d, *names):
    """First value under any of these names, looking through nested dicts."""
    for x in walk(d):
        for n in names:
            if isinstance(x.get(n), (str, int, float)) and x[n] != "":
                return x[n]
    return None


def bbc_day(slug, day):
    """iPlayer's guide for one channel and date: (events, links)."""
    state = redux(net.fetch("https://www.bbc.co.uk/iplayer/guide/%s/%s" % (slug, day.strftime("%Y%m%d"))))
    evs, links, seen = [], [], set()
    for lst in (x for d in walk(state) for x in d.values() if isinstance(x, list)):
        for i in lst:
            if not isinstance(i, dict):
                continue
            st = to_epoch(first(i, "scheduledStart", "scheduled_start"))
            en = to_epoch(first(i, "scheduledEnd", "scheduled_end"))
            title = first(i, "title")
            if not st or not en or not title or st in seen:
                continue
            seen.add(st)
            sub = first(i, "subtitle", "secondaryTitle") or ""
            s, n = series_ep(str(sub))
            evs.append(dict(start=st, stop=en, title=str(title), subtitle=str(sub),
                            descr=str(first(i, "synopsis", "description") or ""), series=s, episode=n,
                            image=str(first(i, "imageTemplate") or "").replace("{recipe}", "640x360")))
            m = re.search(r"/iplayer/episode/([a-z0-9]{8,})", str(first(i, "href") or ""))
            if m:       # programmes iPlayer doesn't have link to /programmes/ instead
                links.append((slug, st, en, str(title), m[1], 0))
    return evs, links


def bbc_now(slug, start):
    """The episode a BBC channel is showing, if iPlayer can already play it. The day's guide only links to the live channel."""
    on = redux(net.fetch("https://www.bbc.co.uk/iplayer/live/" + slug)).get("broadcasts") or {}
    pid = next((b.get("episodeId") for b in on.get("items") or []
                if abs((to_epoch(b.get("scheduledStart")) or 0) - start) <= 1200), None)
    if not pid:
        return None
    try:
        page = redux(net.fetch("https://www.bbc.co.uk/iplayer/episode/" + pid))
    except ValueError:          # it went to the programme's information page instead, so there's nothing to play
        return None
    return pid if page.get("versions") and not (page.get("episode") or {}).get("live") else None


def c4_episodes(ev):
    """Every episode Channel 4 has of this show."""
    slug = None
    for words in searches(ev["title"]):
        found = net.fetch_json("https://all4nav.channel4.com/v1/api/search",
                               {"expand": "default", "q": words, "limit": 20, "offset": 0}).get("results")
        if isinstance(found, list):     # it's a message when there are none
            slug = best_show(ev["title"], [(r["brand"]["title"], r["brand"]["websafeTitle"])
                                           for r in found if r.get("brand")])
        if slug:
            break
    if not slug:
        return []
    html = net.fetch("https://www.channel4.com/programmes/" + slug)
    m = re.search(r"window\.__PARAMS__\s*=\s*", html)
    if not m:
        return []
    raw = re.sub(r"(?<=[:\[,])\s*undefined\b", "null", html[m.end():html.find("</script>", m.end())])
    out = []
    for e in json.JSONDecoder().raw_decode(raw.strip())[0]["initialData"]["brand"].get("episodes", []):
        if not e.get("assetId"):
            continue
        date = ""
        dm = re.search(r"(\d{1,2} [A-Z][a-z]{2})[a-z]* (\d{4})", e.get("dateLabel") or "")
        if dm:
            date = datetime.strptime(dm[1] + " " + dm[2], "%d %b %Y").date().isoformat()
        out.append(dict(series=e.get("seriesNumber"), episode=e.get("episodeNumber"), date=date,
                        title=e.get("originalTitle") or e.get("title") or "", descr=e.get("summary") or "",
                        official=official("c4", show=slug, episode=str(e["programmeId"]).replace("/", "-"))))
    return out


def c5_episodes(ev):
    """The episodes 5 has of this show, from its latest few series."""
    base, std = "https://corona.channel5.com/shows/", {"platform": "my5desktop", "friendly": 1}
    show = None
    for words in searches(ev["title"]):
        d = net.fetch_json(base + "search.json", {**std, "query": words, "limit": 20, "offset": 0})
        show = best_show(ev["title"], [(s.get("title") or "", s) for s in d.get("shows") or []])
        if show:
            break
    if not show:
        return []
    if show.get("standalone"):
        try:    # one-offs and films have a single episode with its own number
            one = net.fetch_json(base + show["f_name"] + "/episodes/next.json", std)
        except Exception as x:
            net.log("5 one-off lookup failed:", x)
            one = {}
        return [dict(title=show["title"], descr=show.get("s_desc") or "", official=official("c5", episode=one["id"]))] \
            if one.get("id") else []
    seasons = net.fetch_json(base + show["f_name"] + "/seasons.json", std).get("seasons", [])
    nums = [s.get("seasonNumber") for s in seasons if s.get("seasonNumber") is not None]
    nums.sort(key=lambda n: (str(n) != str(ev.get("series")), -int(n) if str(n).isdigit() else 0))
    out = []
    for n in nums[:4]:
        for e in net.fetch_json("%s%s/seasons/%s/episodes.json" % (base, show["f_name"], n), std).get("episodes", []):
            num, shown = str(e.get("ep_num") or ""), to_epoch(e.get("vod_s"))
            if shown and shown > time.time():
                continue
            out.append(dict(series=int(n) if str(n).isdigit() else None,
                            episode=int(num) if num.isdigit() else series_ep(e.get("title"))[1],
                            date=datetime.fromtimestamp(shown, LONDON).date().isoformat() if shown else "",
                            title=e.get("title") or "", descr=e.get("m_desc") or e.get("s_desc") or "",
                            official=official("c5", episode=e["id"])))
    return out


