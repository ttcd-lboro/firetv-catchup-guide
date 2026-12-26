import clock  # noqa: F401  (must come first)
import io
import time
import unittest
import urllib.request
import zipfile
from datetime import datetime, timedelta

from helpers import REAL_FETCH, channel, coming, fake_sites, make_guide, past, serve
from catchup.config import Config, ConfigError
from catchup.matching import best_show, rank_episodes, searches
from catchup.text import duration, norm, series_ep, to_epoch
from catchup.web import byte_range


class Settings(unittest.TestCase):
    def test_empty_env_works(self):
        c = Config({})
        self.assertFalse(c.tvheadend or c.recording or c.open_on_start)
        self.assertEqual((c.live, c.port, c.days_back), ("apps", 9985, 7))
        self.assertEqual(c.services, {"bbc", "itv", "c4", "c5"})

    def test_blank_values_mean_default(self):
        self.assertEqual(Config({"TVH_URL": "", "USE_BBC": "", "PORT": " "}).summary(), Config({}).summary())

    def test_tvheadend_turns_on_recording(self):
        c = Config({"TVH_URL": "tv:9981"})
        self.assertEqual((c.tvh_url, c.recording, c.live), ("http://tv:9981", True, "tvheadend"))
        self.assertFalse(Config({"TVH_URL": "tv:9981", "RECORDING": "no"}).recording)

    def test_tvheadend_address(self):
        for given, want in (("192.168.1.5", "http://192.168.1.5:9981"), ("tv:9982/", "http://tv:9982"),
                            ("http://tv/tvheadend", "http://tv/tvheadend")):
            self.assertEqual(Config({"TVH_URL": given}).tvh_url, want)
        self.assertNotIn("secret", Config({"TVH_URL": "http://me:secret@tv:9981"}).summary())

    def test_freeview_cannot_be_off_without_tvheadend(self):
        self.assertTrue(Config({"USE_FREEVIEW": "no"}).freeview)
        self.assertFalse(Config({"USE_FREEVIEW": "no", "TVH_URL": "tv"}).freeview)

    def test_mistakes_are_explained(self):
        for env in ({"USE_BBC": "maybe"}, {"DAYS_BACK": "30"}, {"LIVE_TV": "sky"}, {"LIVE_TV": "tvheadend"}):
            with self.assertRaises(ConfigError):
                Config(env)


class Text(unittest.TestCase):
    def test_channel_names(self):
        for name, want in {"ITV1 HD": ("itv1", 0), "Channel 4+1": ("channel4", 3600), "BBC ONE Lon HD": ("bbcone", 0),
                           "5 +1": ("5", 3600), "Channel 5": ("5", 0), "ITVBe": ("itvquiz", 0)}.items():
            self.assertEqual(norm(name), want)

    def test_listing_text(self):
        self.assertEqual(series_ep("Series 22, Episode 3"), (22, 3))
        self.assertEqual(series_ep("S3 Ep4"), (3, 4))
        self.assertEqual(duration("PT1H15M"), 4500)
        self.assertEqual(to_epoch("2026-12-25T17:25:00+0000"), to_epoch("2026-12-25T17:25:00.000Z"))


class WithoutTVHeadend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = make_guide()

    def test_sources(self):
        self.assertEqual(set(self.guide.status), {"Freeview", "ITVX", "iPlayer"})
        self.assertTrue(all(s["ok"] for s in self.guide.status.values()), self.guide.status)

    def test_listings_reach_back_and_forward_without_overlapping(self):
        n = self.guide.store.q("SELECT MIN(start) a, MAX(stop) b FROM events")[0]
        self.assertLess(n["a"], fake_sites.NOW - 7 * 86400)
        self.assertGreater(n["b"], fake_sites.NOW + 6 * 86400)
        self.assertEqual(self.guide.store.q(
            "SELECT 1 FROM events a JOIN events b ON a.chan=b.chan AND a.id<b.id "
            "AND a.start<b.stop-60 AND a.stop>b.start+60"), [])

    def test_live_uses_the_official_apps(self):
        links = {n: channel(self.guide, n)["live"] for n in (1, 3, 4, 5, 15, 19)}
        self.assertTrue(links[1]["data"].endswith("deeplink=tv/playback/urn:bbc:iplayer:service:bbc_one/live"))
        self.assertEqual(links[3]["extras"], {"channelName": "itv"})
        self.assertEqual(links[4]["data"], "channel4://www.channel4.com/now/C4")
        self.assertEqual(links[5]["extras"], {"channel_id": "C5"})
        self.assertIsNone(links[15])
        self.assertIsNone(links[19])

    def test_no_recording(self):
        ch = channel(self.guide, 1)
        self.assertFalse(any(e["can_record"] for e in ch["events"]))
        self.assertFalse(self.guide.record(ch["events"][0]["id"])["ok"])


class CatchUp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = make_guide()

    def find(self, number, title):
        return self.guide.resolve(past(self.guide, number, title))

    def test_bbc(self):
        a = self.find(1, "EastEnders")
        self.assertRegex(a["official"]["data"], r"deeplink=tv/playback/m\d{7}$")

    def test_itv_opens_the_show_and_says_which_episode(self):
        a = self.find(3, "Emmerdale")
        self.assertRegex(a["official"]["data"], r"\?ccid=cc\d+&intent=programme$")
        self.assertRegex(a["note"], r"^Look for the one shown \w{3} \d+ \w{3}, \d\d:\d\d \(series 5\)$")

    def test_itv_film_needs_no_note(self):
        self.assertEqual(self.find(3, "Uncle Buck")["note"], "")

    def test_channel_4_and_its_plus_one(self):
        for number in (4, 15):
            a = self.find(number, "Taskmaster")
            self.assertEqual(a["official"]["data"], "channel4://programmes/taskmaster/on-demand/79022-003")

    def test_five_offers_a_choice_when_unsure(self):
        a = self.find(5, "Police Interceptors")
        self.assertEqual(a["result"], "choose")
        self.assertEqual(a["options"][0]["official"]["data"][:12], "my5://watch/")

    def test_five_one_off(self):
        self.assertEqual(self.find(5, "Milkshake!")["official"]["data"], "my5://watch/C5528180001")

    def test_channel_with_no_service(self):
        self.assertEqual(self.find(19, "QI")["result"], "none")


class Early(unittest.TestCase):
    """Programmes still to come that a service already has."""

    @classmethod
    def setUpClass(cls):
        cls.guide = make_guide()

    def test_bbc_and_itv_are_marked_in_the_guide(self):
        end = fake_sites.NOW + 86400
        grid = {c["number"]: c["events"] for c in self.guide.grid(fake_sites.NOW, end)["channels"]}
        for number, title in ((1, "Pointless"), (3, "Emmerdale")):
            for e in grid[number]:
                if e["start"] > fake_sites.NOW:
                    self.assertEqual(e["early"], e["title"] == title, e["title"])

    def test_watching_early(self):
        self.assertEqual(self.guide.resolve(coming(self.guide, 1, "Pointless")["id"])["result"], "play")
        a = self.guide.resolve(coming(self.guide, 3, "Emmerdale")["id"])
        self.assertTrue(a["note"].startswith("Pick the episode you want"))

    def test_not_there_yet(self):
        a = self.guide.resolve(coming(self.guide, 1, "EastEnders")["id"])
        self.assertEqual((a["result"], a["message"]), ("none", "BBC iPlayer doesn't have this one yet."))

    def test_channel_4_is_matched_by_episode(self):
        self.assertEqual(self.guide.resolve(coming(self.guide, 4, "Taskmaster")["id"])["result"], "play")

    def test_a_lone_old_episode_is_not_taken_for_a_new_one(self):
        ev = {"title": "X", "start": fake_sites.NOW + 9999, "series": None, "episode": None, "subtitle": "", "descr": ""}
        old = [{"title": "Episode 1", "episode": 1}]
        self.assertTrue(rank_episodes(ev, [dict(old[0])])[1])
        self.assertFalse(rank_episodes(ev, [dict(old[0])], early=True)[1])


class Titles(unittest.TestCase):
    def test_channel_4_names_that_differ(self):
        self.assertEqual(searches("New: Big Fat Quiz of the Year 2026"), ["Big Fat Quiz of the Year 2026", "Big Fat Quiz"])
        shows = [("Big Fat Quiz", 1), ("Big Fat Quiz: Best Bits", 2)]
        self.assertEqual(best_show("New: Big Fat Quiz of the Year 2026", shows), 1)
        self.assertEqual(best_show("Big Fat Quiz: Best Bits", shows), 2)
        self.assertIsNone(best_show("Gogglebox Australia", [("Gogglebox", 1)]))

    def test_episode_with_the_same_name_as_the_broadcast(self):
        ev = {"title": "New: Big Fat Quiz of the Year 2026", "start": fake_sites.NOW, "subtitle": "", "descr": ""}
        eps, sure = rank_episodes(ev, [{"title": "Big Fat Quiz of the Year %d" % y, "episode": 1, "series": y} for y in (2025, 2026)])
        self.assertEqual((eps[0]["series"], sure), (2026, True))

    def test_new_in_front_of_a_channel_4_title(self):
        g = make_guide()
        eid = past(g, 4, "Taskmaster")
        g.store.run("UPDATE events SET title='New: Taskmaster' WHERE id=?", eid)
        self.assertEqual(g.resolve(eid)["result"], "play")


class Watchlist(unittest.TestCase):
    def setUp(self):
        self.guide = make_guide()

    def test_add_find_and_remove(self):
        eid = past(self.guide, 1, "EastEnders")
        self.assertTrue(self.guide.add_to_watchlist(eid)["ok"])
        self.guide.add_to_watchlist(eid)
        (w,) = self.guide.watchlist()       # adding twice makes no difference
        self.assertEqual((w["title"], w["app"], w["ready"]), ("EastEnders", "BBC iPlayer", False))
        self.guide.refresh()
        self.assertTrue(self.guide.watchlist()[0]["ready"])
        self.assertTrue(self.guide.remove_from_watchlist(w["id"])["ok"])
        self.assertEqual(self.guide.watchlist(), [])

    def test_link_outlives_the_listings(self):
        self.guide.add_to_watchlist(past(self.guide, 3, "Emmerdale"))
        self.guide.check_watchlist()
        for table in ("events", "links"):
            self.guide.store.run("DELETE FROM " + table)
        a = self.guide.resolve_watch(self.guide.watchlist()[0]["id"])
        self.assertIn("ccid=", a["official"]["data"])

    def test_coming_up_is_marked_in_the_guide(self):
        ev = coming(self.guide, 1)
        self.guide.add_to_watchlist(ev["id"])
        shown = [e["watch"] for c in self.guide.grid(ev["start"], ev["stop"])["channels"] for e in c["events"]
                 if e["id"] == ev["id"]]
        self.assertEqual(shown, [self.guide.watchlist()[0]["id"]])

    def test_needs_a_catch_up_service(self):
        self.assertFalse(self.guide.add_to_watchlist(past(self.guide, 19, "QI"))["ok"])


class SwitchedOff(unittest.TestCase):
    def test_one_service_off(self):
        g = make_guide(USE_ITV="no", USE_CHANNEL5="no")
        self.assertNotIn("ITVX", g.status)
        self.assertEqual((channel(g, 3)["service"], channel(g, 3)["live"]), ("", None))
        self.assertEqual(g.resolve(past(g, 3, "Emmerdale"))["result"], "none")
        self.assertEqual(channel(g, 1)["service"], "bbc")

    def test_hidden_channels_and_days(self):
        g = make_guide(HIDE_CHANNELS="U&Dave, 28", DAYS_BACK="2", DAYS_AHEAD="1")
        grid = g.grid(0, 1)
        self.assertFalse({19, 28} & {c["number"] for c in grid["channels"]})
        self.assertEqual((grid["features"]["days_back"], grid["features"]["days_ahead"]), (2, 1))

    def test_one_bad_day_does_not_lose_the_week(self):
        sites = fake_sites.Sites(REAL_FETCH)
        sites.broken_day = (datetime.now() - timedelta(days=3)).date().isoformat()
        g = make_guide(sites=sites)
        self.assertIn("1 days didn't load", g.status["ITVX"]["detail"])
        sites.broken_day = None
        sites.asked.clear()
        g.refresh()
        self.assertEqual(len([u for u in sites.asked if "itv.com" in u]), 15)     # the whole week again
        sites.asked.clear()
        g.refresh()
        self.assertEqual(len([u for u in sites.asked if "itv.com" in u]), 3)     # then just the latest


class WithTVHeadend(unittest.TestCase):
    def setUp(self):
        self.tvh = fake_sites.TVHeadend()
        self.guide = make_guide(self.tvh)

    def on_now(self, number=1):
        return channel(self.guide, number)["events"][0]

    def test_sources(self):
        self.assertEqual(set(self.guide.status), {"TVHeadend", "Freeview", "ITVX", "iPlayer", "Recordings"})
        self.assertTrue(all(s["ok"] for s in self.guide.status.values()), self.guide.status)
        self.assertEqual(self.guide.grid(0, 1)["features"]["live"], "tvheadend")

    def test_wrong_password_is_explained(self):
        g = make_guide(self.tvh, TVH_PASS="wrong")
        self.assertIn("TVH_PASS", g.status["TVHeadend"]["detail"])
        self.assertTrue(g.grid(0, 1)["channels"])       # Freeview fills in

    def test_record_and_stop_the_current_programme(self):
        ev = self.on_now()
        self.assertTrue(self.guide.record(ev["id"])["message"].startswith("Recording the rest of"))
        self.assertEqual(self.on_now()["dvr"], "recording")
        self.assertEqual(self.guide.cancel(ev["id"])["message"], "Recording stopped")
        self.assertIsNone(self.on_now()["dvr"])
        self.assertEqual(self.tvh.posts, ["dvr/entry/create_by_event", "dvr/entry/stop"])

    def test_record_and_cancel_a_series(self):
        ev = self.guide.store.q("SELECT id FROM events WHERE tvh_id IS NOT NULL AND start>? ORDER BY start LIMIT 1",
                                fake_sites.NOW)[0]
        self.assertTrue(self.guide.record(ev["id"], series=True)["ok"])
        count = "SELECT COUNT(*) n FROM events WHERE dvr='scheduled-series'"
        self.assertGreater(self.guide.store.q(count)[0]["n"], 1)
        self.assertTrue(self.guide.cancel(ev["id"], series=True)["ok"])
        self.assertEqual(self.guide.store.q(count)[0]["n"], 0)

    def test_repeats_on_an_older_tvheadend(self):
        self.tvh.modes = range(6)
        self.assertEqual(self.guide.tvh.once_mode(), 1)
        self.tvh.modes = []
        self.assertEqual(self.guide.tvh.once_mode(), 1)

    def test_spotted_repeats_are_not_shown_as_recordings(self):
        ev = coming(self.guide, 1)
        self.guide.record(ev["id"])
        next(iter(self.tvh.dvr.values()))["duplicate"] = 1
        self.assertEqual(self.guide.timers(), [])

    def test_records_by_time_when_only_freeview_lists_it(self):
        self.tvh.listed = 3600
        g = make_guide(self.tvh)
        ev = g.store.q("SELECT id, start, stop FROM events WHERE chan='u1' AND tvh_id IS NULL AND start>? "
                       "ORDER BY start LIMIT 1", time.time())[0]
        find = lambda: next(e for c in g.grid(ev["start"], ev["stop"])["channels"] for e in c["events"] if e["id"] == ev["id"])
        self.assertEqual((find()["can_record"], find()["can_series"]), (True, False))
        self.assertFalse(g.record(ev["id"], series=True)["ok"])
        self.assertTrue(g.record(ev["id"])["ok"])
        self.assertEqual((self.tvh.dvr["t"]["start"], self.tvh.dvr["t"]["stop"]), (ev["start"], ev["stop"]))
        self.assertEqual(find()["dvr"], "scheduled")
        self.assertTrue(g.cancel(ev["id"])["ok"])

    def test_says_when_tvheadend_is_missing(self):
        self.assertEqual(self.guide.grid(fake_sites.NOW, fake_sites.NOW + 9)["features"]["no_recording"], "")
        g = make_guide(TVH_URL="http://127.0.0.1:9")
        self.assertIn("isn't answering", g.grid(fake_sites.NOW, fake_sites.NOW + 9)["features"]["no_recording"])

    def test_one_tuner_refuses_a_clash(self):
        g = make_guide(self.tvh, TUNERS="1")
        a, b, c = (channel(g, n)["events"][0] for n in (1, 2, 1))
        self.assertTrue(g.record(a["id"])["ok"])
        no = g.record(b["id"])
        self.assertFalse(no["ok"])
        self.assertRegex(no["message"], r"already set to record .+ on BBC ONE Lon HD, \w{3} \d+ \w{3}, [\d:]+ to [\d:]+\.$")
        self.assertEqual(len(self.tvh.dvr), 1)
        self.assertTrue(g.cancel(c["id"])["ok"])
        self.assertTrue(g.record(b["id"])["ok"])

    def test_two_tuners_allow_two(self):
        g = make_guide(self.tvh, TUNERS="2")
        results = [g.record(channel(g, n)["events"][0]["id"])["ok"] for n in (1, 2, 3)]
        self.assertEqual(results, [True, True, False])

    def test_tuners_not_set_means_no_check(self):
        self.assertTrue(all(self.guide.record(self.on_now(n)["id"])["ok"] for n in (1, 2, 3)))

    def test_back_to_back_is_not_a_clash(self):
        g = make_guide(self.tvh, TUNERS="1")
        self.assertIsNone(g.clash("a", 1000, 2000, [{"channel": "b", "start": 2000, "stop": 3000}]))
        self.assertIsNone(g.clash("a", 1000, 2000, [{"channel": "a", "start": 1500, "stop": 3000}]))
        self.assertTrue(g.clash("a", 1000, 2000, [{"channel": "b", "start": 1500, "stop": 3000}]))

    def test_series_warns_about_later_clashes(self):
        g = make_guide(self.tvh, TUNERS="1")
        rows = g.store.q("SELECT a.id mine, b.id other FROM events a JOIN events b ON a.title='Pointless' AND a.chan='u1' "
                         "AND b.chan='u3' AND b.start<a.stop-60 AND b.stop>a.start+60 AND a.tvh_id>0 AND b.tvh_id>0 "
                         "AND a.start>? ORDER BY a.start", time.time() + 86400)
        self.assertTrue(g.record(rows[0]["other"])["ok"])
        first = coming(g, 1, "Pointless")
        a = g.record(first["id"], series=True)
        self.assertTrue(a["ok"])
        self.assertIn("It clashes with", a["message"])

    def test_recording_off(self):
        g = make_guide(self.tvh, RECORDING="no")
        self.assertNotIn("Recordings", g.status)
        self.assertFalse(channel(g, 1)["events"][0]["can_record"])


class DiskSpace(unittest.TestCase):
    """Without any past recordings, HD is taken to need 3 GB an hour, and 1 GB is always kept free."""

    def setUp(self):
        self.tvh = fake_sites.TVHeadend()
        self.guide = make_guide(self.tvh)

    def ahead(self, chan="u1"):
        return self.guide.store.q("SELECT id, title, start, stop FROM events WHERE chan=? AND tvh_id>0 AND start>? "
                                  "ORDER BY start", chan, fake_sites.NOW)

    def test_reported_by_new_and_old_tvheadend(self):
        for old in (False, True):
            self.tvh.old = old
            sp = self.guide.space()
            self.assertEqual((sp["free"], sp["total"], sp["booked"], sp["short"]), (500e9, 1000e9, 0, []))

    def test_not_reported_never_blocks_recording(self):
        self.tvh.total = 0
        self.assertEqual(self.guide.space(), {})
        self.assertTrue(self.guide.record(self.ahead()[0]["id"])["ok"])

    def test_warns_then_records_anyway(self):
        self.tvh.free = 1.2e9
        ev = self.ahead()[0]
        no = self.guide.record(ev["id"])
        self.assertTrue(no["confirm"])
        self.assertIn("may not be enough space to record " + ev["title"], no["message"])
        self.assertFalse(self.tvh.dvr)
        self.assertTrue(self.guide.record(ev["id"], anyway=True)["ok"])
        self.assertEqual(self.guide.space()["short"], [ev["title"]])

    def test_warns_when_it_pushes_out_a_later_recording(self):
        first, *_, last = self.ahead()[:4]
        self.assertTrue(self.guide.record(last["id"])["ok"])
        need = self.guide.space()["booked"]
        self.assertAlmostEqual(need, (last["stop"] - last["start"]) * 3e9 / 3600, delta=1e6)
        self.tvh.free = 1000 * 1024 * 1024 + max(need, (first["stop"] - first["start"]) * 3e9 / 3600) + 1e6
        no = self.guide.record(first["id"])
        self.assertIn("There's room for %s, but then" % first["title"], no["message"])

    def test_learns_from_past_recordings(self):
        self.tvh.kept = [{"channel": "u1", "channelname": "BBC ONE HD", "start": 0, "stop": 3600, "filesize": 5 * 10**9},
                         {"channel": "u1", "channelname": "BBC ONE HD", "start": 0, "stop": 3600, "filesize": 10}]
        self.guide.space()
        self.guide.disk.learn()
        self.assertAlmostEqual(self.guide.disk.rate("u1", "BBC ONE HD") * 3600, 5e9, delta=1)
        self.assertAlmostEqual(self.guide.disk.rate("u99", "Other") * 3600, 1.2e9, delta=1)

    def test_no_warning_if_tvheadend_makes_room_itself(self):
        self.tvh.free, self.tvh.profile = 1.1e9, {"storage-mfree": 1000, "removal-days": 2147483646}
        self.tvh.kept = [{"channel": "u1", "channelname": "BBC ONE HD", "start": 0, "stop": 36000, "filesize": 30 * 10**9}]
        self.guide.disk.learned = 0
        self.assertTrue(self.guide.record(self.ahead()[0]["id"])["ok"])
        self.assertTrue(self.guide.space()["clears"])


class Web(unittest.TestCase):
    def setUp(self):
        self.guide = make_guide(OPEN_ON_START="yes")
        self.host = serve(self.guide)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path, **headers):
        r = self.opener.open(urllib.request.Request("http://%s%s" % (self.host, path), headers=headers))
        return r.status, r.read()

    def test_ranges(self):
        self.assertEqual(byte_range("bytes=0-99", 500), (0, 99))
        self.assertEqual(byte_range("bytes=-100", 500), (400, 499))
        self.assertIsNone(byte_range(None, 500))
        self.assertIs(byte_range("bytes=500-", 500), False)

    def test_addon_zip_is_ready_to_install(self):
        page = self.get("/addon/")[1].decode()
        path = "/addon/" + page.split('href="')[1].split('"')[0]
        whole = self.get(path)[1]
        code, part = self.get(path, Range="bytes=10-19")
        self.assertEqual((code, part), (206, whole[10:20]))
        z = zipfile.ZipFile(io.BytesIO(whole))
        self.assertEqual({n.split("/")[0] for n in z.namelist()}, {"script.catchup.guide"})
        settings = z.read("script.catchup.guide/resources/settings.xml").decode()
        self.assertIn("http://%s<" % self.host, settings)
        self.assertRegex(settings, r'(?s)id="autostart".*?<default>true.*?id="closekodi".*?<default>false')

    def test_password_is_never_shown(self):
        tvh = fake_sites.TVHeadend()
        self.host = serve(make_guide(tvh, TVH_PASS="hunter2"))
        self.assertNotIn(b"hunter2", self.get("/api/status")[1])


if __name__ == "__main__":
    unittest.main()
