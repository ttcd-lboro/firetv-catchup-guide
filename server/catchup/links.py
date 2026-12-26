"""How to open each service's official Fire TV app.

docs/app-links.md explains where these formats come from.
"""
BBC = {"bbcone": "bbcone", "bbctwo": "bbctwo", "bbcthree": "bbcthree", "bbcfour": "bbcfour",
       "cbbc": "cbbc", "cbeebies": "cbeebies", "bbcnews": "bbcnews", "bbcscotland": "bbcscotland",
       "bbcalba": "bbcalba", "bbcparliament": "bbcparliament"}
C4 = {"channel4", "e4", "more4", "film4", "4seven", "e4extra"}
C5 = {"5", "5usa", "5star", "5action", "5select", "5drama"}


def service(key):
    if key in BBC:
        return "bbc"
    if key.startswith("itv"):
        return "itv"
    if key in C4:
        return "c4"
    if key in C5:
        return "c5"
    return ""


APPS = {"bbc": "BBC iPlayer", "itv": "ITVX", "c4": "Channel 4", "c5": "5"}

# How each app is told to open one episode. Only formats seen working on a real Fire Stick belong here.
OFFICIAL = {
    "bbc": {"package": "uk.co.bbc.iplayer", "class": "uk.co.bbc.MainActivity",
            "data": "https://www.live.bbctvapps.co.uk/tap/iplayer?deeplink=tv/playback/{episode}"},
    "c4": {"package": "com.channel4.ondemand", "data": "channel4://programmes/{show}/on-demand/{episode}"},
    # ITVX has no link that reaches a single episode, so this opens the show's (or film's) own page.
    "itv": {"package": "air.ITVMobilePlayer",
            "data": "https://app.10ft.itv.com/amazonfiretv/?ccid={episode}&intent=programme"},
    "c5": {"package": "com.mobileiq.demand5", "data": "my5://watch/{episode}"},
}


def official(svc, **ids):
    """Launch details for the add-on to pass to Android, or None."""
    t = OFFICIAL.get(svc)
    if not t or not all(ids.values()):
        return None
    return {k: v.format(**ids) if isinstance(v, str) else v for k, v in t.items()}


# The same, for whatever a channel is showing now. These are what the Fire TV's own Live menu sends.
# Checked on a real Fire Stick: BBC One, ITV1, Channel 4 and 5. The rest follow the same pattern; if an app
# doesn't know one, it just opens at its home screen.
LIVE_IDS = {
    "bbc": {"bbcone": "bbc_one", "bbctwo": "bbc_two", "bbcthree": "bbc_three", "bbcfour": "bbc_four", "cbbc": "cbbc",
            "cbeebies": "cbeebies", "bbcnews": "bbc_news24", "bbcparliament": "bbc_parliament",
            "bbcscotland": "bbc_scotland_hd", "bbcalba": "bbc_alba"},
    "itv": {"itv1": "itv", "itv2": "itv2", "itv3": "itv3", "itv4": "itv4", "itvquiz": "itvbe"},
    "c4": {"channel4": "C4", "e4": "E4", "more4": "M4", "film4": "F4", "4seven": "4S"},
    "c5": {"5": "C5"},
}


def live(key, shift=0):
    """Launch details for watching a channel live in its official app, or None."""
    svc = service(key)
    if not svc or shift:            # the apps don't carry +1 channels
        return None
    cid, package = LIVE_IDS[svc].get(key), OFFICIAL[svc]["package"]
    if not cid:
        return {"package": package}
    if svc == "bbc":
        return {**OFFICIAL["bbc"], "data": OFFICIAL["bbc"]["data"].format(
            episode="urn:bbc:iplayer:service:%s/live" % cid)}
    if svc == "itv":
        return {"package": package, "class": "air.ITVMobilePlayer.ITVActivity", "extras": {"channelName": cid}}
    if svc == "c4":
        return {"package": package, "data": "channel4://www.channel4.com/now/" + cid}
    return {"package": package, "class": "com.channel5.my5.tv.ui.liveplayer.view.LivePlayerActivity",
            "extras": {"channel_id": cid}}
