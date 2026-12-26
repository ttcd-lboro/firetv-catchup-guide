"""Stand-ins for TVHeadend and the broadcasters' sites, shaped like the real replies. Nothing here goes online."""
import json
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from hashlib import md5
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DAY = 86400
NOW = int(time.time())
CHANNELS = [("BBC ONE Lon HD", 1), ("BBC TWO HD", 2), ("ITV1 HD", 3), ("Channel 4 HD", 4), ("5 HD", 5), ("ITV2", 6),
            ("Channel 4+1", 15), ("U&Dave", 19), ("ITV Quiz", 28)]
SHOWS = {"BBC": ["Breakfast", "Homes Under the Hammer", "Pointless", "The One Show", "EastEnders"],
         "ITV": ["This Morning", "Loose Women", "Emmerdale", "Coronation Street", "Uncle Buck"],
         "Cha": ["Countdown", "A Place in the Sun", "Taskmaster", "Gogglebox"],
         "5 H": ["Police Interceptors", "Milkshake!", "5 News"], "U&D": ["Top Gear", "QI"]}


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def schedule(name, start, end):
    pool, i, out = SHOWS[name[:3]], 0, []
    while start < end:
        length = [1800, 3600, 2700, 5400, 1800][(i + len(name)) % 5]
        out.append((start, start + length, pool[i % len(pool)]))
        start += length
        i += 1
    return out


class Sites:
    """Replaces catchup.net.fetch for everything except TVHeadend."""

    def __init__(self, real_fetch):
        self.real, self.broken_day, self.asked = real_fetch, None, []
        self.bbc_has_it = True      # can iPlayer play what's on now before it has finished?

    def __call__(self, url, params=None, headers=None, data=None, opener=None, timeout=30):
        if opener:
            return self.real(url, params, headers, data, opener, timeout)
        self.asked.append(url)
        for part, reply in (("channel-list", self.freeview_channels), ("api/tv-guide", self.freeview_day),
                            ("itv.com/watch/tv-guide", self.itv), ("iplayer/guide", self.bbc),
                            ("iplayer/live", self.bbc_live), ("iplayer/episode", self.bbc_episode),
                            ("all4nav", self.c4_search), ("channel4.com/programmes", self.c4_show),
                            ("corona", self.five)):
            if part in url:
                return reply(url, params)
        raise AssertionError("unexpected address " + url)

    def freeview_channels(self, url, params):
        return json.dumps({"data": {"services": [{"service_id": str(n), "title": c.replace(" HD", ""),
                                                  "logical_channel_number": n} for c, n in CHANNELS]}})

    def freeview_day(self, url, params):
        a = params["start"]
        assert a % DAY == 0
        return json.dumps({"data": {"programs": [{"title": c.replace(" HD", ""), "events": [
            {"main_title": t, "secondary_title": "20266226. Series 22 Episode 3" if t == "Taskmaster" else "",
             "start_time": iso(x) + "+0000", "duration": "PT%dM" % ((y - x) // 60), "image_url": "https://img/x.jpg"}
            for x, y, t in schedule(c, a, a + DAY)]} for c, n in CHANNELS]}})

    def itv(self, url, params):
        if self.broken_day and url.endswith(self.broken_day):
            raise TimeoutError("The read operation timed out")
        a = int(datetime.fromisoformat(url[-10:] + "T00:00:00+00:00").timestamp())
        guide = {}
        for key, name in (("ITV1", "ITV1 HD"), ("ITV2", "ITV2"), ("ITVBe", "ITV Quiz")):
            guide[key] = []
            for x, y, t in schedule(name, a, a + DAY):
                film = t == "Uncle Buck"
                i = {"title": t, "start": iso(x) + "Z", "end": iso(y) + "Z", "seriesNumber": None if film else 5,
                     "programmeLink": "/uncle-buck/27328", "titleCCId": "cc%d" % x}
                i["episodeAvailableNow"] = x < NOW or t == "Emmerdale"      # one that ITVX has early
                guide[key].append(i)
        return '<script id="__NEXT_DATA__" type="application/json">%s</script>' % json.dumps(
            {"props": {"pageProps": {"tvGuideData": guide}}})

    def bbc(self, url, params):
        a = int(datetime.strptime(url[-8:] + "+0000", "%Y%m%d%z").timestamp())
        name = {"bbcone": "BBC ONE Lon HD", "bbctwo": "BBC TWO HD"}[url.split("/")[-2]]
        items = [{"type": "AVAILABLE", "props": {"href": "/iplayer/live/x" if x <= NOW < y else ("/iplayer/episode/m%07d/x" if x < NOW or t == "Pointless"
                                                           else "/programmes/m%07d") % (x % 10 ** 7), "title": t,
                                                 "imageTemplate": "https://ichef/{recipe}/p.jpg", "synopsis": "About " + t},
                  "meta": {"scheduledStart": iso(x) + ".000Z", "scheduledEnd": iso(y) + ".000Z"}}
                 for x, y, t in schedule(name, a, a + DAY)]
        return "<script>window.__IPLAYER_REDUX_STATE__ = %s;</script>" % json.dumps({"schedule": {"items": items}})

    def bbc_live(self, url, params):
        name = {"bbcone": "BBC ONE Lon HD", "bbctwo": "BBC TWO HD"}[url.split("/")[-1]]
        x = next(x for x, y, t in schedule(name, NOW // DAY * DAY, NOW // DAY * DAY + DAY) if x <= NOW < y)
        return "<script>window.__IPLAYER_REDUX_STATE__ = %s;</script>" % json.dumps(
            {"broadcasts": {"items": [{"scheduledStart": x, "episodeId": "m%07d" % (x % 10 ** 7)}]}})

    def bbc_episode(self, url, params):
        return '<script>window.__IPLAYER_REDUX_STATE__ = {"episode":{"live":false},"versions":[{"id":"v"}]};</script>' \
            if self.bbc_has_it else "<html>Programme information</html>"

    def c4_search(self, url, params):
        if params["q"].startswith("New:") or "Year" in params["q"]:
            return json.dumps({"results": {"title": "No Matches"}})
        return json.dumps({"results": [{"brand": {"title": params["q"], "websafeTitle": "taskmaster"}}]})

    def c4_show(self, url, params):
        eps = [{"title": "Series %d Episode %d" % (s, e), "originalTitle": "T%d%d" % (s, e), "seriesNumber": s,
                "episodeNumber": e, "dateLabel": "First shown: Thu 3 Sep 2026", "assetId": s * 100 + e,
                "programmeId": "790%d/%03d" % (s, e)} for s in (21, 22) for e in range(1, 5)]
        return 'x<script>window.__PARAMS__ = {"initialData":{"brand":{"exclusive":undefined,"episodes":%s}}};</script>' \
            % json.dumps(eps)

    def five(self, url, params):
        if "search.json" in url:
            alone = params["query"] == "Milkshake!"
            return json.dumps({"shows": [{"title": params["query"], "f_name": "show", "id": "1", "standalone": alone}]})
        if "next.json" in url:
            return json.dumps({"id": "C5528180001"})
        if "seasons.json" in url:
            return json.dumps({"seasons": [{"seasonNumber": "1"}]})
        return json.dumps({"episodes": [{"id": "C5%d" % i, "title": "Episode %d" % i, "f_name": "ep%d" % i, "ep_num": i,
                                         "sea_f_name": "s1", "vod_s": NOW - i * 40 * DAY} for i in (1, 2, 3)]})


class TVHeadend:
    """A small TVHeadend with digest sign-in, a guide, and a recorder."""

    def __init__(self, channels=CHANNELS):
        self.channels = channels
        self.modes = range(16)          # its ways of treating repeats
        self.dvr, self.rules, self.posts, self.listed = {}, [], [], 99 * DAY    # how far ahead its own listings go
        self.free, self.total, self.kept, self.old, self.profile = 500e9, 1000e9, [], False, {"storage-mfree": 1000}
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, obj=None, **headers):
                body = json.dumps(obj).encode() if obj is not None else b""
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k.replace("_", "-"), v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if not self.signed_in():
                    return self.reply(401, WWW_Authenticate='Digest realm="tvh", qop="auth", nonce="abc", opaque="x"')
                length = int(self.headers.get("Content-Length") or 0)
                form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode()))
                path, disk = urllib.parse.urlparse(self.path).path, {
                    "freediskspace": int(outer.free), "useddiskspace": 0, "totaldiskspace": int(outer.total)}
                if path == "/comet/poll":
                    return self.reply(200, {"boxid": "x", "messages": [{"notificationClass": "accessUpdate", **disk}]})
                if path == "/api/access/whoami":
                    return self.reply(404) if outer.old else self.reply(200, disk)
                self.reply(200, outer.answer(urllib.parse.urlparse(self.path).path[5:], form))
            do_POST = do_GET

            def signed_in(self):
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("Digest "):
                    return False
                f = {k: v.strip('"') for k, v in (x.strip().split("=", 1) for x in auth[7:].split(", "))}
                h = lambda x: md5(x.encode()).hexdigest()
                return f["response"] == h(":".join([h("kodi:tvh:pw"), "abc", f["nc"], f["cnonce"], "auth",
                                                    h(self.command + ":" + f["uri"])]))

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def events(self, name):
        """The same listings as the sites have, from the programme on now."""
        if (name + " HD") in [c for c, _ in self.channels]:
            name += " HD"           # both versions of a channel show the same things
        midnight, out = NOW // DAY * DAY, []
        for day in range(midnight, midnight + 3 * DAY, DAY):
            out += [(a, min(b, day + DAY), t) for a, b, t in schedule(name, day, day + DAY)]
        return [e for e in out if e[1] > NOW]

    def answer(self, path, form):
        if path == "channel/grid":
            return {"entries": [{"uuid": "u%d" % n, "name": c, "number": n, "enabled": True} for c, n in self.channels]}
        if path == "epg/events/grid":
            return {"entries": [{"eventId": n * 10000 + i, "channelUuid": "u%d" % n, "start": a, "stop": b, "title": t,
                                 "description": "A description of " + t}
                                for c, n in self.channels for i, (a, b, t) in enumerate(self.events(c))
                                if a < NOW + self.listed]}
        if path == "dvr/entry/grid_upcoming":
            return {"entries": list(self.dvr.values())}
        if path == "dvr/entry/grid_finished":
            return {"entries": self.kept}
        if path == "dvr/autorec/grid":
            return {"entries": self.rules}
        if path == "dvr/autorec/class":
            return {"props": [{"id": "record", "enum": [{"key": k, "val": "x"} for k in self.modes]}]}
        if path == "dvr/config/grid":
            return {"entries": [{"name": "", **self.profile}]}
        self.posts.append(path)
        if path == "dvr/entry/create":
            c = json.loads(form["conf"])
            self.dvr["t"] = {"uuid": "t", "channel": c["channel"], "start": c["start"], "stop": c["stop"], "autorec": "",
                             "sched_status": "scheduled", "disp_title": c["disp_title"], "channelname": "x"}
            return {"uuid": "t"}
        if path == "dvr/autorec/create":
            self.rules.append({"uuid": "rule", **json.loads(form["conf"])})
            return {"uuid": "rule"}
        if path == "idnode/save":
            node = json.loads(form["node"])
            next(r for r in self.rules if r["uuid"] == node["uuid"]).update(node)
            return {}
        if "create_by" in path:
            n, i = divmod(int(form["event_id"]), 10000)
            evs, series = self.events(next(c for c, m in self.channels if m == n)), "series" in path
            for k, (a, b, t) in enumerate(evs):
                if k == i or series and t == evs[i][2]:
                    self.dvr["%d-%d" % (n, k)] = {"uuid": "%d-%d" % (n, k), "channel": "u%d" % n, "start": a, "stop": b,
                                                  "disp_title": t, "disp_description": "All about " + t, "channelname": dict((m, c) for c, m in self.channels)[n],
                                                  "sched_status": "recording" if a <= NOW < b else "scheduled",
                                                  "autorec": "auto%d" % n if series else ""}
            if series:
                self.rules.append({"uuid": "auto%d" % n, "name": evs[i][2], "channel": "u%d" % n, "record": 15})
                return {"uuid": ["auto%d" % n]}
        elif path == "idnode/delete":
            self.rules = [r for r in self.rules if r["uuid"] != form["uuid"]]
            for k in [k for k, v in self.dvr.items() if v["autorec"] == form["uuid"] and v["sched_status"] == "scheduled"]:
                del self.dvr[k]
        else:
            del self.dvr[form["uuid"]]
        return {}
