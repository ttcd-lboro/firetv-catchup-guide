"""Settings from the environment. Everything has a default, so an empty .env works."""
import os
import re

YES, NO = {"yes", "y", "true", "1", "on"}, {"no", "n", "false", "0", "off"}
SERVICES = {"bbc": "USE_BBC", "itv": "USE_ITV", "c4": "USE_CHANNEL4", "c5": "USE_CHANNEL5"}


class ConfigError(ValueError):
    pass


class Config:
    def __init__(self, env=None):
        env = os.environ if env is None else env

        def text(name, default=""):
            return (env.get(name) or "").strip() or default

        def flag(name, default=True):
            v = text(name).lower()
            if v and v not in YES | NO:
                raise ConfigError("%s should be yes or no, not %r" % (name, v))
            return v in YES if v else default

        def number(name, default, low, high):
            v = text(name, str(default))
            if not v.isdigit() or not low <= int(v) <= high:
                raise ConfigError("%s should be a number from %d to %d, not %r" % (name, low, high, v))
            return int(v)

        self.tvh_url = text("TVH_URL")
        if self.tvh_url and "://" not in self.tvh_url:
            # Just an address: TVHeadend's own port, not port 80, where another web server may answer.
            self.tvh_url = "http://" + self.tvh_url.rstrip("/") + ("" if re.search(r":\d+/?$", self.tvh_url) else ":9981")
        self.tvh_user, self.tvh_pass = text("TVH_USER"), env.get("TVH_PASS") or ""
        self.tvheadend = bool(self.tvh_url)
        self.recording = self.tvheadend and flag("RECORDING")
        self.tuners = number("TUNERS", 0, 0, 16)    # 0 means don't check for clashes

        self.services = {svc for svc, name in SERVICES.items() if flag(name)}
        self.live = text("LIVE_TV", "auto").lower()
        if self.live not in ("auto", "tvheadend", "apps", "off"):
            raise ConfigError("LIVE_TV should be auto, tvheadend, apps or off, not %r" % self.live)
        if self.live == "tvheadend" and not self.tvheadend:
            raise ConfigError("LIVE_TV is set to tvheadend, but TVH_URL is empty")
        if self.live == "auto":
            self.live = "tvheadend" if self.tvheadend else "apps"

        # Without TVHeadend, Freeview is the only place the channel list can come from.
        self.freeview = flag("USE_FREEVIEW") or not self.tvheadend
        self.postcode, self.nid = text("POSTCODE"), text("FREEVIEW_NID")
        self.days_back = number("DAYS_BACK", 7, 0, 7)
        self.days_ahead = number("DAYS_AHEAD", 7, 1, 7)
        self.hidden = {h.strip().lower() for h in text("HIDE_CHANNELS").split(",") if h.strip()}

        self.open_on_start = flag("OPEN_ON_START", False)
        self.close_kodi = flag("CLOSE_KODI_ON_EXIT", False)
        self.port = number("PORT", 9985, 1, 65535)
        self.db_path = text("DB_PATH", "/data/guide.db")

    def summary(self):
        on = [n for svc, n in (("bbc", "BBC"), ("itv", "ITV"), ("c4", "Channel 4"), ("c5", "5")) if svc in self.services]
        return "TVHeadend: %s | recording: %s | live TV: %s | catch-up: %s" % (
            "on at " + re.sub(r"//[^/@]*@", "//", self.tvh_url) if self.tvheadend else "off", "on" if self.recording else "off", self.live, ", ".join(on) or "off")
