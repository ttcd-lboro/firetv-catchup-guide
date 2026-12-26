# Catch-up Guide

One TV guide for UK Freeview viewers that scrolls **back a week** as well as forward, inside Kodi. Pick something
you missed and it opens in BBC iPlayer, ITVX, Channel 4 or 5.

![The guide, with made-up listings](docs/images/guide.png)

![The watchlist, with made-up programmes](docs/images/watchlist.png)

It has two parts: a small server that runs in Docker on any always-on computer, and a Kodi add-on for the TV.
It's made for a Fire TV Stick: missed programmes open in the broadcasters' own apps, never in Kodi add-ons.

## What it does

| | With nothing set up | With TVHeadend |
| --- | --- | --- |
| Guide, a week back and a week ahead | Yes | Yes |
| Missed programmes on BBC, ITV, Channel 4 and 5 | Yes | Yes, or your own recording if you have one |
| Watch something early, if a service already has it | Yes | Yes |
| A watchlist, to catch up later without recording | Yes | Yes |
| Watch what's on now | In the official apps (Fire TV) | From your own tuner, through Kodi |
| Record a programme, the rest of one, or a series | No | Yes |
| Browse and play your recordings | No | Yes |

Every feature can be switched off in `.env`.

### Where a missed programme opens

| App | Opens at |
| --- | --- |
| BBC iPlayer | The episode |
| ITVX | The show's page, and the guide says which episode to pick |
| Channel 4 | The episode |
| 5 | The episode |

For Channel 4 and 5 the guide works out the episode from its title, number and date. If it isn't sure, it asks.

### HD

**Filter channels** shows every channel, the HD version of each where there is one, or HD channels only. If you watch or record a
standard channel that's also in HD, it asks which you want, or you can tell it to always use HD. This needs TVHeadend.

### Programmes you've partly or completely missed

For something that's on now, OK offers to watch it live or **from the beginning**. If the service already has the episode, it opens
there. If not, the channel opens live in the app, where iPlayer has a **Watch from start** choice for up to two hours. The other
apps don't always offer one. You can also save it, and the guide will tell you when it's ready on catch-up.

For something that has finished, press Menu and choose **Record future episodes of this**. If none are in the listings yet,
TVHeadend waits for the next one, matching by name on that channel. Recording timers shows these too, so you can cancel them.

### Disk space

My recordings and Recording timers show how full TVHeadend's disk is and how much the timers will need. The guide warns you before
setting a recording that may not fit. Sizes are estimates, based on your past recordings or, until there are some, on 3 GB an hour
for HD and 1.2 GB for standard channels. It looks at the disk used by TVHeadend's default recording profile.

![Recording timers, with the disk space bar](docs/images/timers.png)

### Programmes that haven't been on yet

The guide marks anything BBC iPlayer or ITVX already has, and OK takes you to it. For Channel 4 and 5, press OK and it
checks. If it isn't there yet, you can add it to your watchlist or record it.

### Watchlist

Add anything on a channel with a catch-up service, before or after it's been on. The server finds the link while the
listings still have it and keeps it, so the watchlist works for longer than the guide's one week. Programmes stay on it
until you remove them, but a service can still take a programme down.

## What you need

- Docker with Compose 2.24 or newer, on a UK internet connection. Don't route it through a VPN outside the UK.
- A Fire TV device with Kodi 20 or newer, and the broadcasters' apps installed and signed in. Kodi elsewhere can show the
  guide, and play live TV and recordings from TVHeadend, but can't open the apps.
- Optional: [TVHeadend](https://tvheadend.org), with its client add-on set up in Kodi.

You need a TV Licence to watch live TV on any service, and to use BBC iPlayer.

## Set up the server

    git clone <this repository> catchup-guide
    cd catchup-guide
    cp .env.example .env        # optional: change anything you like
    docker compose up -d --build

After a few minutes, open `http://SERVER-IP:9985/`. Each source should say `"ok": true`.

If the computer has a firewall, allow port 9985 from your home network only. With firewalld:

    sudo firewall-cmd --permanent --add-rich-rule='rule family="ipv4" source address="192.168.1.0/24" port port="9985" protocol="tcp" accept'
    sudo firewall-cmd --reload

**The server has no password.** Keep it on your home network and don't forward its port.

On Docker Desktop (Mac or Windows), replace `network_mode: host` in `docker-compose.yml` with:

    ports:
      - "9985:9985"

## Install the add-on

1. In Kodi, go to Settings > System > Add-ons and turn on **Unknown sources**.
2. Go to Settings > File manager > Add source, and enter `http://SERVER-IP:9985/addon/`.
3. Go to Add-ons > Install from zip file, choose that source, then the zip.
4. Open **Catch-up Guide** from your add-ons.

The server fills in its own address, so there is nothing to type in the add-on.

## Remote control

| Button | Keyboard | What it does |
| --- | --- | --- |
| Left / Right | Arrows | Back / forward in time |
| Rewind / Fast forward | R / F | Back / forward a day |
| Play/Pause | Space | Jump to now |
| OK | Enter | Watch. For something on now: live, or from the beginning. For something still to come: watch it early, record it, or add it to your watchlist |
| Menu | C | Record, record future episodes, my watchlist, my recordings, jump to a day or channel, settings |
| Up from the top channel | Up | The buttons: watchlist, recordings, recording timers, search, which channels to show, on now |
| Back | Backspace | Return to now with the buttons lit, then leave the guide |

The watchlist, recordings, timers and search results open full screen with pictures and descriptions.

After watching in an official app, open Kodi again: the guide is still there.

**Easy mode:** set `OPEN_ON_START=yes` and `CLOSE_KODI_ON_EXIT=yes`. Opening Kodi then goes straight to the guide, and
Back goes straight out again. To reach Kodi itself, choose Menu > Open Kodi's own menus.

## Settings

All in `.env`, all optional. Run `docker compose up -d --force-recreate` after a change.

| Setting | Default | What it does |
| --- | --- | --- |
| `TVH_URL` | empty | Your TVHeadend, such as `http://127.0.0.1:9981`. Empty switches off everything that needs it |
| `TVH_USER`, `TVH_PASS` | empty | A TVHeadend user with web interface, streaming and recording rights |
| `RECORDING` | `yes` | Recording through TVHeadend |
| `TUNERS` | empty | How many channels you can record at once. Empty means no check for clashes |
| `LIVE_TV` | `auto` | `tvheadend`, `apps` or `off`. `auto` uses TVHeadend if set up, otherwise the apps |
| `USE_BBC`, `USE_ITV`, `USE_CHANNEL4`, `USE_CHANNEL5` | `yes` | Each service, for catch-up and live |
| `POSTCODE` | empty | Picks your Freeview region. Empty means London |
| `FREEVIEW_NID` | empty | Freeview's region number, if you know it. Overrides the postcode |
| `DAYS_BACK`, `DAYS_AHEAD` | `7` | How far the guide reaches: 0 to 7 back, 1 to 7 ahead |
| `USE_FREEVIEW` | `yes` | With TVHeadend, `no` uses only its listings and the broadcasters' |
| `HIDE_CHANNELS` | empty | Names or numbers to leave out, separated by commas |
| `OPEN_ON_START`, `CLOSE_KODI_ON_EXIT` | `no` | Starting values for the add-on's own settings |
| `PORT` | `9985` | The server's port |

`OPEN_ON_START` and `CLOSE_KODI_ON_EXIT` are built into the add-on when Kodi downloads it, so reinstall it after
changing them, or change them in the add-on's settings.

## If something doesn't work

- **A source isn't ok:** run `docker compose logs`. It tries again every five minutes.
- **TVHeadend refuses the login:** check the user's allowed networks. If it only allows your home network, use the
  server's own address in `TVH_URL`, not `127.0.0.1`.
- **An app opens, then quits:** an ad blocker may be blocking something it needs. ITVX needs `cpt.itv.com`.
- **An app opens at its home screen:** the broadcaster may have changed its links. See [docs/app-links.md](docs/app-links.md).
- **Kodi crashes installing the zip:** download it from `http://SERVER-IP:9985/addon/` in a browser and install the file.

## Good to know

- Listings and links come from the broadcasters' and Freeview's own websites, which can change without notice.
- +1 channels share the main channel's catch-up, and can only be watched live with TVHeadend.
- With `TUNERS` set, the guide refuses a recording that would need one tuner too many, and warns about later episodes of a
  series. It only checks recordings made in the guide, and ignores any extra minutes TVHeadend adds at each end.
- Series skip repeats using TVHeadend's own duplicate check: the broadcaster's programme ID, then episode numbers, then the
  description. It compares with what TVHeadend has recorded, so an old episode it has never recorded still counts as new. By
  default it forgets a recording once you delete it. To change that, raise "Recording info retention period" in its DVR profile.
- Opening live BBC One, ITV1, Channel 4 and 5 in the apps has been checked. Their sister channels follow the same
  pattern but haven't been.

## Development

    python3 -m unittest discover -s tests

The tests need only Python 3.11 or newer. They use stand-ins for Kodi, TVHeadend and the websites, and never go online.

    server/app.py            starts the server
    server/catchup/          settings, listings, matching, app links and the web API
    addon/                   the Kodi add-on
    docs/app-links.md        how each app is told to open a programme

## Disclaimer

This is an unofficial hobby project. It isn't connected with, or endorsed by, Freeview, the BBC, ITV, Channel 4, 5, Amazon,
Kodi or TVHeadend, and their names belong to them. It contains no programmes and doesn't get round any sign-in, payment
or copy protection. Catch-up plays in the services' own apps, and live TV there or from your own tuner. Check each service's
terms before you use it.

[MIT licence](LICENSE)
