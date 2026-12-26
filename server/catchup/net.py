"""Fetching web pages and JSON."""
import json
import time
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def fetch(url, params=None, headers=None, data=None, opener=None, timeout=30):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA, "Accept-Language": "en-GB,en;q=0.5", **(headers or {})})
    with (opener.open if opener else urllib.request.urlopen)(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_json(*a, **k):
    text = fetch(*a, **k)
    return json.loads(text) if text.strip() else {}
