"""The guide's database: channels, programmes and catch-up links."""
import sqlite3
import threading
import time

from .text import DAY, plain


class Store:
    # Listing sources in order of trust. TVHeadend matches what is really on air.
    RANK = {"tvh": 3, "itv": 2, "bbc": 2, "freeview": 1}

    def __init__(self, path, days_back=7):
        self.keep = (days_back + 1) * DAY
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("plain", 1, plain)
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS channels(key TEXT PRIMARY KEY, name TEXT, number INT,
            uuid TEXT, logo TEXT, norm TEXT, shift INT);
          CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, chan TEXT,
            start INT, stop INT, title TEXT, subtitle TEXT, descr TEXT, image TEXT,
            series INT, episode INT, src TEXT, tvh_id INT, dvr TEXT, UNIQUE(chan,start));
          CREATE INDEX IF NOT EXISTS ev ON events(chan,start,stop);
        """)
        # Links are fetched again at every start, so an older layout can simply be replaced.
        if "episode" not in [r["name"] for r in self.db.execute("PRAGMA table_info(links)")]:
            self.db.executescript("""
              DROP TABLE IF EXISTS links;
              CREATE TABLE links(norm TEXT, start INT, stop INT, title TEXT, episode TEXT, film INT,
                PRIMARY KEY(norm,start));
            """)
        # One picture for each title, kept so recordings still have one after the listings have gone.
        self.db.execute("CREATE TABLE IF NOT EXISTS pictures(title TEXT PRIMARY KEY, image TEXT, seen INT)")
        # The watchlist keeps its own copy of each programme, so it outlives the listings.
        self.db.execute("""CREATE TABLE IF NOT EXISTS watchlist(id INTEGER PRIMARY KEY AUTOINCREMENT, norm TEXT,
            shift INT, name TEXT, number INT, start INT, stop INT, title TEXT, subtitle TEXT, descr TEXT,
            image TEXT, series INT, episode INT, answer TEXT, tried INT DEFAULT 0, UNIQUE(norm,shift,start))""")
        # `told` is set once someone knows a programme is ready to watch.
        if "told" not in [r["name"] for r in self.db.execute("PRAGMA table_info(watchlist)")]:
            self.db.executescript("ALTER TABLE watchlist ADD COLUMN told INT DEFAULT 0; UPDATE watchlist SET told=1;")

    def q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, a)]

    def set_channels(self, chans):
        with self.lock, self.db:
            self.db.execute("DELETE FROM channels")
            self.db.executemany("INSERT OR REPLACE INTO channels VALUES(:key,:name,:number,:uuid,:logo,:norm,:shift)", chans)

    def add_events(self, chan, events, src):
        """Insert events; a more trusted source replaces what it overlaps."""
        rank, n = self.RANK[src], 0
        with self.lock, self.db:
            for e in events:
                if not e["start"] or not e["stop"] or e["stop"] <= e["start"]:
                    continue
                clash = self.db.execute(
                    "SELECT id,src,image,start FROM events WHERE chan=? AND start<? AND stop>?",
                    (chan, e["stop"] - 60, e["start"] + 60)).fetchall()
                if any(self.RANK[c["src"]] > rank for c in clash):
                    for c in clash:   # keep the better listing, borrow its missing picture
                        if not c["image"] and e.get("image") and abs(c["start"] - e["start"]) < 600:
                            self.db.execute("UPDATE events SET image=? WHERE id=?", (e["image"], c["id"]))
                    continue
                same = next((c for c in clash if c["start"] == e["start"]), None)
                for c in clash:
                    if c is not same:
                        self.db.execute("DELETE FROM events WHERE id=?", (c["id"],))
                row = {k: e.get(k) for k in ("start", "stop", "title", "subtitle", "descr", "image",
                                             "series", "episode", "tvh_id", "dvr")}
                row.update(chan=chan, src=src)
                if same:   # keep the id stable while someone has the guide open
                    row["image"] = row["image"] or same["image"]
                    self.db.execute("UPDATE events SET stop=:stop,title=:title,subtitle=:subtitle,descr=:descr,"
                                    "image=:image,series=:series,episode=:episode,src=:src,tvh_id=:tvh_id,dvr=:dvr "
                                    "WHERE id=%d" % same["id"], row)
                else:
                    self.db.execute("INSERT OR REPLACE INTO events(chan,start,stop,title,subtitle,descr,image,series,"
                                    "episode,src,tvh_id,dvr) VALUES(:chan,:start,:stop,:title,:subtitle,:descr,"
                                    ":image,:series,:episode,:src,:tvh_id,:dvr)", row)
                n += 1
        return n

    def run(self, sql, *a):
        with self.lock, self.db:
            return self.db.execute(sql, a).rowcount

    def set_links(self, norm, evs, rows):
        """Replace a channel's links over the stretch these listings cover, as availability changes."""
        if evs:
            self.run("DELETE FROM links WHERE norm=? AND start BETWEEN ? AND ?", norm,
                     min(e["start"] for e in evs), max(e["start"] for e in evs))
        with self.lock, self.db:
            self.db.executemany("INSERT OR REPLACE INTO links VALUES(?,?,?,?,?,?)", rows)

    def prune(self):
        with self.lock, self.db:
            old = time.time() - self.keep
            self.db.execute("DELETE FROM events WHERE stop<?", (old,))
            self.db.execute("DELETE FROM links WHERE stop<?", (old,))
            self.db.execute("INSERT OR REPLACE INTO pictures SELECT plain(title), image, MAX(start) FROM events "
                            "WHERE image<>'' AND title<>'' GROUP BY plain(title)")
