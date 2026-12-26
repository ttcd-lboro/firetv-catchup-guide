import clock  # noqa: F401  (must come first)
import importlib
import time
import unittest
import xml.dom.minidom
from pathlib import Path

import fake_kodi
from fake_kodi import kodi
from helpers import REAL_FETCH, fake_sites, make_guide, serve

fake_kodi.install()
from resources.lib import guide as G  # noqa: E402

LEFT, RIGHT, UP, DOWN, OK, BACK, MENU, PLAY, REWIND = 1, 2, 3, 4, 7, 92, 117, 12, 78


class Key:
    def __init__(self, n):
        self.n = n

    def getId(self):
        return self.n


class Base(unittest.TestCase):
    def setUp(self):
        kodi.reset()

    def open(self, guide):
        kodi.settings["server"] = serve(guide)
        self.state = G.State()
        return self.window()

    def window(self):
        self.win = G.GuideWindow("guide.xml", G.PATH, "Default", "1080i").setup(self.state)
        self.win.onInit()
        return self.win

    def press(self, *keys):
        for k in keys:
            self.win.onAction(Key(k))

    def past(self, down, title):
        """Highlight a finished showing of a programme, `down` rows from the top."""
        self.press(PLAY, *[DOWN] * down)
        for _ in range(200):
            self.press(LEFT)
            ev = self.state.event()
            if ev["title"] == title and ev["stop"] < fake_sites.NOW - 3600:
                return ev
        self.fail("never reached " + title)


class WithoutTVHeadend(Base):
    @classmethod
    def setUpClass(cls):
        cls.guide = make_guide()

    def test_live_opens_the_app_and_keeps_the_guide(self):
        kodi.true.add("System.Platform.Android")
        self.open(self.guide)
        self.assertEqual(self.win.hint.text, "OK to watch live or from the beginning on BBC iPlayer")
        kodi.pick = ["Watch live", "Watch live"]
        self.press(OK, DOWN, DOWN, OK)
        self.assertIn('"uk.co.bbc.iplayer","android.intent.action.VIEW","","https://www.live', kodi.did[0])
        self.assertIn(r'"[{\"type\": \"string\", \"key\": \"channelName\", \"value\": \"itv\"}]"', kodi.did[1])
        self.assertFalse(self.win.closed)

    def test_live_without_android_or_a_tuner(self):
        self.open(self.guide)
        kodi.pick = ["Watch live"]
        self.press(OK)
        self.assertFalse(G.start(self.win.choice))
        self.assertIn("doesn't have BBC ONE", kodi.told[-1])

    def test_no_recording_offered(self):
        self.open(self.guide)
        self.press(MENU, RIGHT, OK)
        self.assertFalse([o for o in kodi.menus[0] if "ecord" in o])
        self.assertEqual([b["name"] for b in self.win.button_list()], ["Watchlist", "Search", "On now"])
        self.assertEqual(kodi.menus[1], ["Add to my watchlist"])

    def test_scrolls_a_week_each_way(self):
        self.open(self.guide)
        n = 0
        while self.state.t0 > fake_sites.NOW - 6.9 * 86400:
            self.press(LEFT)
            ev = self.state.event()
            self.assertTrue(ev["stop"] > self.state.t0 and ev["start"] < self.state.t0 + G.SPAN)
            n += 1
            self.assertLess(n, 1000)
        self.press(PLAY, REWIND)
        self.assertEqual(G.day_name(self.state.t0 + G.SLOT), "Yesterday")

    def test_missed_show_opens_the_official_app(self):
        kodi.true.add("System.Platform.Android")
        self.open(self.guide)
        self.past(2, "Emmerdale")
        self.press(OK)
        self.assertTrue(kodi.notes[-1].startswith("Look for the one shown"))
        self.assertIn("air.ITVMobilePlayer", kodi.did[-1])
        self.assertFalse(self.win.closed)

    def test_missed_show_needs_android(self):
        self.open(self.guide)
        self.past(0, "EastEnders")
        self.press(OK)
        self.assertIn("only works on a Fire TV", kodi.told[-1])
        self.assertEqual(kodi.did, [])

    def test_nothing_uses_kodi_addons(self):
        for folder in ("addon", "server"):
            for f in (Path(fake_kodi.ROOT).parent.parent / folder).rglob("*.py"):
                self.assertNotIn("plugin://", f.read_text())

    def test_old_kodi_is_told(self):
        kodi.true.add("System.Platform.Android")
        kodi.version = "19.5"
        self.assertFalse(G.open_app({"package": "a", "class": "a.B"}, "X"))
        self.assertTrue(G.open_app({"package": "a", "data": "x://y"}, "X"))
        self.assertTrue(G.open_app({"package": "a"}, "X"))
        self.assertEqual(kodi.did[-1], 'StartAndroidActivity("a")')

    def test_server_down(self):
        kodi.settings["server"] = "127.0.0.1:9"
        self.state = G.State()
        self.window()
        self.press(LEFT, RIGHT, DOWN, OK)
        self.assertEqual(self.win.title.text, "Can't reach the guide server")


class WithTVHeadend(Base):
    def setUp(self):
        super().setUp()
        self.tvh = fake_sites.TVHeadend()
        self.open(make_guide(self.tvh))

    def test_ok_watches_through_kodi(self):
        kodi.pvr["PVR.GetChannels"] = {"channels": [{"channelid": 7, "label": "BBC ONE Lon HD", "channelnumber": 1}]}
        kodi.pick = ["Watch live"]
        self.press(OK)
        self.assertEqual(kodi.menus[-1], ["Watch live", "Watch from the beginning on BBC iPlayer",
                                          "Watch on BBC iPlayer as soon as it's ready"])
        self.assertTrue(G.start(self.win.choice))
        self.assertEqual(kodi.rpc[-1]["params"], {"item": {"channelid": 7}})

    def test_menu_records_the_rest_then_stops(self):
        self.assertEqual(self.win.hint.text, "OK to watch live or from the beginning - Menu to record the rest")
        kodi.pick = 1
        self.press(MENU)
        self.assertEqual(kodi.menus[-1][:3], ["Watch from the beginning on BBC iPlayer", "Record the rest of this",
                                                "Record the whole series"])
        self.assertEqual(self.win.hint.text, "Recording now - OK to watch, Menu to stop")
        self.press(MENU)
        self.assertEqual(kodi.menus[-1][1], "Stop recording")
        self.assertFalse(self.tvh.dvr)

    def test_ok_records_and_cancels_a_series(self):
        kodi.pick = ["Record the whole series", "Cancel the whole series"]
        while self.state.event()["title"] != "EastEnders" or self.state.event()["start"] < fake_sites.NOW:
            self.press(RIGHT)
        self.press(OK)
        self.assertEqual(self.win.hint.text, "Set to record - OK to change")
        self.press(OK)
        self.assertEqual(kodi.menus[-1], ["Cancel this recording", "Cancel the whole series", "Add to my watchlist"])
        self.assertEqual(self.win.hint.text, "OK to record or add to your watchlist")


class OneTuner(Base):
    def setUp(self):
        super().setUp()
        self.tvh = fake_sites.TVHeadend()
        self.open(make_guide(self.tvh, TUNERS="1"))
        kodi.pick = ["Record the rest", "Record the rest"]
        self.press(MENU, DOWN)

    def test_second_recording_is_an_error(self):
        self.press(MENU)
        self.assertIn("Your tuner is already set to record", kodi.told[-1])
        self.assertEqual(len(self.tvh.dvr), 1)

    def test_live_moves_to_the_app_while_recording(self):
        kodi.true.add("System.Platform.Android")
        kodi.pick = ["Watch live"]
        self.press(DOWN, OK)
        self.assertIn("Your tuner is recording", kodi.notes[-1])
        self.assertIn("air.ITVMobilePlayer", kodi.did[-1])

    def test_live_explains_when_there_is_no_app(self):
        kodi.pick = ["Watch live"]
        self.press(OK)
        self.assertIn("busy recording", kodi.told[-1])
        self.assertFalse(self.win.closed)

    def test_channel_being_recorded_can_be_watched(self):
        kodi.pick = ["Watch live"]
        self.press(1 + 2, OK)       # up, then OK
        self.assertEqual(self.win.choice["kind"], "live")


class ComingUpAndWatchlist(Base):
    def setUp(self):
        super().setUp()
        self.guide = make_guide(fake_sites.TVHeadend())
        self.open(self.guide)
        kodi.true.add("System.Platform.Android")

    def ahead(self, down, title):
        self.press(PLAY, *[DOWN] * down)
        for _ in range(100):
            self.press(RIGHT)
            ev = self.state.event()
            if ev["title"] == title and ev["start"] > fake_sites.NOW:
                return ev
        self.fail("never reached " + title)

    def test_already_on_catch_up(self):
        self.ahead(0, "Pointless")
        self.assertEqual(self.win.hint.text, "Already on BBC iPlayer - OK to watch it now")
        kodi.pick = ["Watch it now"]
        self.press(OK)
        self.assertEqual(kodi.heads, ["Pointless is already on BBC iPlayer"])
        self.assertEqual(kodi.menus[0][1:], ["Record this", "Record the whole series", "Add to my watchlist"])
        self.assertIn("deeplink=tv/playback/m", kodi.did[-1])

    def test_not_there_yet_offers_the_rest(self):
        self.ahead(0, "EastEnders")
        self.press(OK)
        self.assertEqual(kodi.notes, ["BBC iPlayer doesn't have this one yet."])
        self.assertEqual(kodi.menus[0][0], "Record this")

    def test_five_offers_to_look(self):
        self.ahead(4, "Police Interceptors")
        kodi.pick = ["See which episodes", "S1 E1"]
        self.press(OK)
        self.assertIn("my5://watch/C5", kodi.did[-1])

    def test_watchlist_from_adding_to_watching(self):
        self.past(0, "EastEnders")
        kodi.pick = ["Add to my watchlist", "My watchlist", "EastEnders", "Watch it on", "Remove from my watchlist"]
        self.press(MENU)
        self.assertTrue(self.state.event()["watch"])
        self.press(PLAY, MENU)
        self.assertIn("deeplink=tv/playback/m", kodi.did[-1])
        self.assertFalse(self.win.closed)
        self.past(0, "EastEnders")
        self.press(MENU)
        self.assertEqual(self.guide.watchlist(), [])

    def recorded(self, ev, share):
        stamp = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))
        kodi.pvr["PVR.GetRecordings"] = {"recordings": [{
            "recordingid": 9, "title": ev["title"], "channel": "BBC ONE Lon", "endtime": stamp(ev["stop"]),
            "starttime": stamp(ev["stop"] - share * (ev["stop"] - ev["start"]))}]}

    def test_watchlist_offers_a_recording_too(self):
        ev = self.past(0, "EastEnders")
        self.recorded(ev, 1)
        kodi.pick = ["Add to my watchlist", "My watchlist", "EastEnders", "Watch it on BBC iPlayer",
                     "My watchlist", "EastEnders", "Play your recording"]
        self.press(MENU, MENU)
        self.assertTrue(kodi.lists[0][0].label2.endswith("- Recorded"))
        self.assertEqual(kodi.menus[3], ["Play your recording", "Watch it on BBC iPlayer", "Remove from my watchlist"])
        self.assertIn("deeplink=tv/playback/m", kodi.did[-1])
        self.press(MENU)
        self.assertEqual(self.win.choice, {"kind": "recording", "id": 9})

    def test_watchlist_puts_a_part_recording_second(self):
        self.recorded(self.past(0, "EastEnders"), .5)
        kodi.pick = ["Add to my watchlist", "My watchlist", "EastEnders", "Play the part you recorded"]
        self.press(MENU, MENU)
        self.assertEqual(kodi.menus[3][:2], ["Watch it on BBC iPlayer", "Play the part you recorded"])
        self.assertEqual(self.win.choice["id"], 9)

    def test_empty_watchlist(self):
        kodi.pick = ["My watchlist"]
        self.press(MENU)
        self.assertIn("Your watchlist is empty", kodi.told[0])


class TVHeadendMissing(Base):
    def test_ok_explains_why_there_is_no_recording(self):
        self.open(make_guide(TVH_URL="http://127.0.0.1:9"))
        kodi.pick = ["Why can't I record this?"]
        self.press(RIGHT, OK)
        self.assertIn("isn't answering", kodi.told[-1])


class Buttons(Base):
    def setUp(self):
        super().setUp()
        self.tvh = fake_sites.TVHeadend()
        self.guide = make_guide(self.tvh)
        self.open(self.guide)

    def test_up_from_the_top_channel_reaches_them(self):
        self.press(UP)
        self.assertEqual(self.win.title.text, "Watchlist")
        self.press(RIGHT, RIGHT)
        self.assertEqual(self.win.title.text, "Recording timers")
        self.press(*[RIGHT] * 9)
        self.assertEqual(self.win.title.text, "On now")
        self.press(DOWN)
        self.assertIsNone(self.state.button)
        self.assertEqual(self.win.title.text, self.state.event()["title"])

    def test_counts_show_on_the_buttons(self):
        kodi.pick = ["Record the rest", "Add to my watchlist"]
        self.press(MENU, MENU)
        self.assertEqual([b["name"] for b in self.win.button_list()], [
            "Watchlist", "My recordings", "Recording timers", "Search", "Filter channels", "On now"])
        self.assertEqual([b["sub"] for b in self.win.button_list()][:3], ["1 saved", "500 GB free", "1 set"])
        for b in self.win.button_list():
            self.assertTrue((Path(G.MEDIA) / ("icon_%s.png" % b["icon"])).exists())

    def test_timers_have_details_and_can_be_cancelled(self):
        kodi.pick = ["Record the rest"]
        self.press(MENU)
        kodi.pick = [self.state.event()["title"], "Stop recording"]
        self.press(UP, RIGHT, RIGHT, OK)
        row = kodi.lists[0][0]
        self.assertTrue(row.label2.endswith("- Recording now"))
        self.assertIn("All about", row.props["about"])
        self.assertIn("BBC ONE", row.props["when"])
        self.assertTrue(row.art["thumb"].startswith("https://"))
        self.assertFalse(self.tvh.dvr)
        self.assertIn("Nothing is set to record", kodi.told[-1])

    def test_timer_shown_in_the_guide(self):
        ev = self.guide.store.q("SELECT id, title, start FROM events WHERE chan='u5' AND start>? ORDER BY start",
                                fake_sites.NOW + 30000)[0]
        self.guide.record(ev["id"])
        kodi.pick = [ev["title"], "Show it in the guide"]
        self.press(UP, RIGHT, RIGHT, OK)
        self.assertIsNone(self.state.button)
        self.assertEqual(self.state.event()["id"], ev["id"])

    def test_on_now(self):
        self.press(REWIND, UP, *[RIGHT] * 9, OK)
        self.assertTrue(self.state.at_now())
        self.assertIsNone(self.state.button)

    def test_old_recordings_borrow_a_picture_and_keep_their_own_text(self):
        kodi.pvr["PVR.GetRecordings"] = {"recordings": [
            {"recordingid": 1, "title": "Pointless", "channel": "BBC ONE", "starttime": "2025-01-01 10:00:00",
             "endtime": "2025-01-01 11:00:00", "plot": "Armstrong and friends."}]}
        self.press(UP, RIGHT, OK)
        row = kodi.lists[0][0]
        self.assertTrue(row.art["thumb"].startswith("https://"))
        self.assertEqual(row.props["about"], "Armstrong and friends.")


class FromTheStart(Base):
    def setUp(self):
        super().setUp()
        self.sites = fake_sites.Sites(REAL_FETCH)
        self.guide = make_guide(fake_sites.TVHeadend(), sites=self.sites)
        self.open(self.guide)
        kodi.true.add("System.Platform.Android")

    def start_over(self, down=0):
        kodi.pick = ["Watch from the beginning"]
        self.press(PLAY, *[DOWN] * down, MENU)

    def test_opens_the_episode_if_it_is_there(self):
        self.start_over()
        self.assertRegex(kodi.did[-1], r"deeplink=tv/playback/m\d{7}")

    def test_opens_the_live_channel_if_not(self):
        self.sites.bbc_has_it = False
        self.start_over()
        self.assertIn("service:bbc_one/live", kodi.did[-1])
        self.assertIn("Choose Watch from start in BBC iPlayer", kodi.notes)

    def test_told_when_it_is_ready(self):
        kodi.pick = ["Watch on BBC iPlayer as soon"]
        self.press(OK)
        self.assertIn("The guide will tell you", kodi.notes[-1])
        self.assertFalse([n for n in kodi.notes if " is ready on " in n])
        self.guide.store.run("UPDATE watchlist SET stop=?", fake_sites.NOW - 60)
        self.assertEqual(self.guide.store.q(self.guide.JUST_ENDED, 0, fake_sites.NOW, 1)[0]["id"], 1)
        w = self.guide.store.q("SELECT * FROM watchlist")[0]            # iPlayer adds it once it's over
        self.guide.store.set_links("bbcone", [], [("bbcone", w["start"], w["stop"], w["title"], "m0000001", 0)])
        self.guide.check_watchlist(just_ended=True)
        kodi.notes.clear()
        for _ in range(2):          # said once, not every time
            self.state.loaded = 0
            self.win.tick()
        self.assertEqual(len([n for n in kodi.notes if "is ready on BBC iPlayer" in n]), 1)

    def test_still_offered_past_the_two_hour_limit(self):
        self.sites.bbc_has_it = False
        ev = self.state.event()
        self.guide.store.run("UPDATE events SET start=start-9000 WHERE id=?", ev["id"])
        self.guide.store.run("DELETE FROM links")
        self.assertIn("rewind as far as it lets you", self.guide.resolve(ev["id"])["restart_note"])

    def test_itv(self):
        self.start_over(2)
        self.assertIn("?ccid=cc", kodi.did[-1])

    def test_not_offered_for_other_times(self):
        self.past(0, "EastEnders")
        self.press(MENU)
        self.assertFalse([o for o in kodi.menus[-1] if "beginning" in o])


class SeriesFromThePast(Base):
    def setUp(self):
        super().setUp()
        self.tvh = fake_sites.TVHeadend()
        self.open(make_guide(self.tvh))

    def test_records_future_episodes(self):
        self.past(0, "EastEnders")
        self.assertIn("Menu to record future episodes", self.win.hint.text)
        kodi.pick = ["Record future episodes"]
        self.press(MENU)
        self.assertGreater(len(self.tvh.dvr), 1)
        self.assertTrue(all(r["stop"] > fake_sites.NOW for r in self.tvh.dvr.values()))
        self.assertTrue(any("The next one is" in n for n in kodi.notes), kodi.notes)

    def test_an_older_series_can_stop_recording_repeats(self):
        self.past(0, "EastEnders")
        kodi.pick = ["Record future episodes"]
        self.press(MENU)
        self.assertEqual(self.tvh.rules[0]["record"], 14)       # new ones skip repeats from the start
        for before, asked in ((15, True), (0, True), (1, False)):
            self.tvh.rules[0]["record"] = before
            kodi.pick = ["EastEnders", "Don't record repeats"] if asked else ["EastEnders"]
            kodi.menus.clear()
            self.win.timers()
            self.assertEqual("Don't record repeats of this series" in kodi.menus[1], asked)
            self.assertEqual(self.tvh.rules[0]["record"], 14 if asked else 1)

    def test_waits_for_one_that_is_not_listed_and_can_be_cancelled(self):
        guide = make_guide(self.tvh)
        guide.store.run("UPDATE events SET title='New: Dr. Who?' WHERE stop<? AND title='EastEnders'", fake_sites.NOW)
        self.open(guide)
        self.past(0, "New: Dr. Who?")
        kodi.pick = ["Record future episodes"]
        self.press(MENU)
        self.assertEqual(self.tvh.rules[0]["record"], 14)
        self.assertEqual(self.tvh.rules[0]["title"], r"^(New: *)?Dr\. Who\?$")
        self.assertIn("Dr. Who? will be recorded when it's next on", kodi.told[-1])
        kodi.pick = ["Record future episodes"]
        self.press(MENU)
        self.assertIn("already set to record as a series", kodi.told[-1])
        self.assertEqual(len(self.tvh.rules), 1)
        kodi.pick = ["Dr. Who?", "Cancel the whole series"]
        self.win.timers()
        self.assertEqual(kodi.lists[0][0].label2, "Series - none in the listings yet")
        self.assertFalse(self.tvh.rules)


class DiskSpace(Base):
    def setUp(self):
        super().setUp()
        self.tvh = fake_sites.TVHeadend()
        self.guide = make_guide(self.tvh)
        self.open(self.guide)

    def test_bar_on_the_timers_list(self):
        kodi.pick = ["Record the rest"]
        self.press(MENU)
        kodi.bars.clear()
        self.press(UP, RIGHT, RIGHT, OK)
        texts = [c.made for c in kodi.bars[0]]
        self.assertEqual([t[2] for t in texts[:2]], [740, 370])     # the whole disk, and half of it used
        self.assertGreaterEqual(texts[2][2], 4)
        self.assertEqual(texts[3][4], "500 GB free of 1.0 TB")
        self.assertIn("Recording timers need about", texts[4][4])

    def test_asks_before_recording_without_room(self):
        self.tvh.free = 1.05e9
        for yes in (False, True):
            kodi.yes, kodi.pick = yes, ["Record the rest"]
            self.press(MENU)
            self.assertEqual(len(self.tvh.dvr), yes)
        self.assertTrue(any("Record it anyway?" in n for n in kodi.notes))
        self.assertIn("low space", self.win.button_list()[2]["sub"])

    def test_no_bar_if_tvheadend_will_not_say(self):
        self.tvh.total = 0
        kodi.pick = ["Record the rest"]
        self.press(MENU)
        kodi.bars.clear()
        self.press(UP, RIGHT, RIGHT, OK)
        self.assertTrue(kodi.lists[-1])
        self.assertFalse(kodi.bars)


class Colours(Base):
    def test_highlighted_text_is_dark(self):
        self.open(make_guide())
        cell = lambda: self.win.rows[self.state.row]["cells"][self.state.col][1].text
        self.assertIn("[COLOR %s]" % G.DARK, cell())
        self.press(DOWN)
        self.assertIn("[COLOR %s]" % G.DARK, cell())
        self.assertNotIn(G.DARK, self.win.rows[0]["cells"][0][1].text)
        self.press(UP, UP)
        self.assertIn(G.DARK, self.win.buttons[0]["name"].text)
        self.assertNotIn(G.DARK, self.win.buttons[1]["name"].text + self.win.rows[0]["cells"][0][1].text)


class HD(Base):
    CHANNELS = [("BBC ONE Lon", 1), ("ITV1", 3), ("U&Dave", 19), ("BBC ONE Lon HD", 101), ("ITV1 HD", 103),
                ("BBC TWO HD", 102)]

    def setUp(self):
        super().setUp()
        self.tvh = fake_sites.TVHeadend(self.CHANNELS)
        self.open(make_guide(self.tvh, TUNERS="1"))

    def shown(self):
        return [(c["number"], c["name"]) for c in self.state.channels]

    def test_filter(self):
        self.assertEqual(len(self.shown()), 6)
        kodi.pick = ["HD if available", "HD channels only"]
        self.press(UP, *[RIGHT] * 4, OK)
        self.assertEqual(self.shown(), [(1, "BBC ONE Lon HD"), (3, "ITV1 HD"), (19, "U&Dave"), (102, "BBC TWO HD")])
        self.assertEqual(kodi.settings["channels"], "best")
        self.press(OK)
        self.assertEqual([n for n, _ in self.shown()], [101, 102, 103])
        self.assertTrue(any("HD channels only" in b["sub"].text for b in self.win.buttons))
        self.assertEqual(G.State().filter, "hd")        # remembered next time

    def test_watching_asks(self):
        for answer, number in (("Watch in HD", 101), ("Watch in standard", 1)):
            kodi.pick = ["Watch live", answer]
            self.window()
            self.press(OK)
            self.assertEqual(self.win.choice["channel"]["number"], number)
        kodi.pick = ["Watch live"]      # then Back
        self.window()
        self.press(OK)
        self.assertIsNone(self.win.choice)

    def test_always_hd_stops_asking(self):
        kodi.pick = ["Watch live", "Always use HD"]
        self.press(OK)
        self.assertEqual(self.win.choice["channel"]["number"], 101)
        self.window()
        kodi.menus.clear()
        kodi.pick = ["Watch live"]
        self.press(OK)
        self.assertEqual((self.win.choice["channel"]["number"], len(kodi.menus)), (101, 1))

    def test_no_question_without_a_choice(self):
        self.press(DOWN, DOWN, OK)
        self.assertEqual((self.win.choice["channel"]["number"], kodi.menus), (19, []))

    def test_recording_in_hd_shows_and_cancels_on_the_sd_row(self):
        kodi.pick = ["Record the rest", "Record in HD"]
        self.press(MENU)
        self.assertEqual([r["channel"] for r in self.tvh.dvr.values()], ["u101"])
        self.assertEqual(self.win.hint.text, "Recording now - OK to watch, Menu to stop")
        kodi.pick = ["Watch live"]
        self.press(OK)                                  # the tuner is on the HD one, so no question
        self.assertEqual(self.win.choice["channel"]["number"], 101)
        self.window()
        kodi.pick = ["Stop recording"]
        self.press(MENU)
        self.assertFalse(self.tvh.dvr)


class Searching(Base):
    def setUp(self):
        super().setUp()
        self.open(make_guide(fake_sites.TVHeadend(HD.CHANNELS)))

    def test_finds_each_showing_once_soonest_first(self):
        kodi.typed = "no such thing"
        kodi.pick = -1
        self.win.search()
        self.assertIn("Nothing in the guide", kodi.told[-1])
        kodi.typed = "east enders"        # spaces and capitals don't matter
        self.win.search()
        rows = kodi.lists[0]
        self.assertTrue(all(r.label == "EastEnders" for r in rows))
        self.assertEqual(len({r.props["when"] for r in rows}), len(rows))
        self.assertNotIn("Been on", rows[0].label2)
        self.assertIn("Been on", rows[-1].label2)

    def test_show_in_the_guide_even_if_filtered_out(self):
        self.state.set_filter("hd")
        kodi.typed = "top gear"
        kodi.pick = ["Top Gear", "Show it"]
        self.press(UP, *[RIGHT] * 3, OK)
        self.assertEqual(self.state.event()["title"], "Top Gear")
        self.assertEqual(self.state.channel(self.state.row)["name"], "U&Dave")

    def test_watch_or_record_from_a_result(self):
        kodi.typed = "pointless"
        kodi.pick = ["Pointless", "Watch"]
        self.win.search()
        self.assertTrue(any("Record" in o for m in kodi.menus for o in m) or self.win.choice)


class Recordings(Base):
    def setUp(self):
        super().setUp()
        self.open(make_guide(fake_sites.TVHeadend()))
        kodi.true.add("System.Platform.Android")

    def recorded(self, *rows):
        """rows: (id, title, channel, start, stop)"""
        stamp = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))
        kodi.pvr["PVR.GetRecordings"] = {"recordings": [
            {"recordingid": i, "title": t, "channel": c, "starttime": stamp(a), "endtime": stamp(b)}
            for i, t, c, a, b in rows]}

    def test_browse_and_play(self):
        now = fake_sites.NOW
        self.recorded((1, "EastEnders", "BBC ONE", now - 90000, now - 88000), (2, "QI", "Dave", now - 5000, now - 3000),
                      (3, "EastEnders", "BBC ONE", now - 9000, now - 7000))
        kodi.pick = ["My recordings", "EastEnders", G.day_name(now - 90000)]
        self.press(MENU)
        self.assertEqual(kodi.menus[1][0], "QI")                    # newest first
        self.assertEqual(kodi.lists[0][1].label2, "2 recordings")
        self.assertEqual(self.win.choice, {"kind": "recording", "id": 1})
        self.assertTrue(G.start(self.win.choice))
        self.assertEqual(kodi.rpc[-1]["params"], {"item": {"recordingid": 1}, "options": {"resume": True}})

    def test_none_yet(self):
        kodi.pick = ["My recordings"]
        self.press(MENU)
        self.assertEqual(kodi.told, ["There are no recordings yet."])

    def test_manage_goes_to_kodi(self):
        self.recorded((1, "QI", "Dave", 1000, 2000))
        kodi.pick = ["My recordings", "Delete or manage"]
        self.press(MENU)
        self.assertIsNone(G.start(self.win.choice))
        self.assertEqual(kodi.did, ["ActivateWindow(TVRecordings)"])

    def test_whole_recording_beats_catch_up(self):
        ev = self.past(0, "EastEnders")
        self.recorded((5, "EastEnders", "BBC ONE Lon", ev["start"] - 60, ev["stop"] + 60))
        self.press(OK)
        self.assertEqual(self.win.choice, {"kind": "recording", "id": 5})

    def test_part_recording_offers_both(self):
        ev = self.past(0, "EastEnders")
        self.recorded((5, "EastEnders", "BBC ONE Lon HD", (ev["start"] + ev["stop"]) / 2, ev["stop"]))
        kodi.pick = ["Play the part"]
        self.press(OK)
        self.assertEqual(kodi.menus[-1], ["Watch it on BBC iPlayer", "Play the part you recorded"])
        self.assertEqual(self.win.choice["id"], 5)

    def test_part_recording_with_nowhere_else_to_watch(self):
        ev = self.past(7, "QI")
        self.recorded((6, "QI", "U&Dave", (ev["start"] + ev["stop"]) / 2, ev["stop"]))
        self.press(OK)
        self.assertEqual(self.win.choice, {"kind": "recording", "id": 6})


class GettingAround(Base):
    @classmethod
    def setUpClass(cls):
        cls.guide = make_guide()

    def test_back_returns_to_now_first(self):
        self.open(self.guide)
        self.press(REWIND, BACK)
        self.assertFalse(self.win.closed)
        self.assertTrue(self.state.at_now())
        self.assertEqual(self.state.button, 0)      # and the buttons are lit, ready to use
        self.press(BACK)
        self.assertTrue(self.win.closed)

    def test_jump_to_a_day_and_a_channel(self):
        self.open(self.guide)
        kodi.pick = ["Go to another day", "Yesterday", "Go to a channel", "U&Dave"]
        self.press(MENU, MENU)
        self.assertEqual(G.day_name(self.state.at), "Yesterday")
        self.assertEqual(self.state.channel(self.state.row)["name"], "U&Dave")

    def test_a_guide_left_open_goes_back_to_now(self):
        self.open(self.guide)
        self.press(REWIND)
        self.win.tick()
        self.assertFalse(self.state.at_now())
        self.win.touched -= G.IDLE + 1
        self.win.tick()
        self.assertTrue(self.state.at_now())

    def test_keys_pressed_while_busy_are_ignored(self):
        self.open(self.guide)
        self.win.lock.acquire()
        self.press(BACK)
        self.win.tick()
        self.assertFalse(self.win.closed)


class Leaving(Base):
    """What main() does after the guide closes."""

    def leave(self, *keys, **settings):
        guide = make_guide()
        kodi.settings.update(server=serve(guide), **settings)
        test, opened = self, []

        def modal(win):
            win.onInit()
            test.win = win
            opened.append(win)
            test.press(*(keys if len(opened) == 1 else [BACK, BACK]))
        G.GuideWindow.doModal = modal
        G.main()
        return len(opened)

    def test_back_closes_kodi_only_if_asked(self):
        self.leave(BACK, BACK)
        self.assertEqual(kodi.did, [])
        self.leave(BACK, BACK, closekodi="true")
        self.assertEqual(kodi.did, ["Quit"])

    def test_kodis_menus_can_always_be_reached(self):
        kodi.pick = ["Open Kodi's own menus"]
        self.assertEqual(self.leave(MENU, closekodi="true"), 1)
        self.assertEqual(kodi.did, [])

    def test_guide_returns_after_a_kodi_screen(self):
        states = iter([False, False, True])
        real = G.xbmc.getCondVisibility
        G.xbmc.getCondVisibility = lambda c: next(states, True) if c == "Window.IsVisible(home)" else real(c)
        try:
            self.assertTrue(G.wait_for_home(fake_kodi.Monitor()))
        finally:
            G.xbmc.getCondVisibility = real


class Versions(Base):
    def test_mismatch_is_mentioned_once(self):
        guide = make_guide()
        self.open(guide)
        self.assertEqual(kodi.told, [])
        kodi.addon_version = "1.0"
        self.open(guide)
        self.state.load(self.state.t0, force=True)
        self.assertEqual(len(kodi.told), 1)
        self.assertIn("this add-on is 1.0", kodi.told[0])


class Startup(Base):
    def run_service(self):
        import service
        importlib.reload(service)
        kodi.did.clear()
        importlib.reload(service)
        return kodi.did

    def test_opens_only_when_asked(self):
        kodi.true.add("Window.IsVisible(home)")
        self.assertEqual(self.run_service(), [])
        kodi.settings["autostart"] = "true"
        self.assertEqual(self.run_service(), ["RunScript(script.catchup.guide)"])

    def test_files_are_valid(self):
        for f in Path(fake_kodi.ROOT).rglob("*.xml"):
            xml.dom.minidom.parse(str(f))


if __name__ == "__main__":
    unittest.main()
