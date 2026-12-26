"""Runs the tests as if at a fixed moment, so they don't depend on the time of day. Import this first.

Set TEST_CLOCK to try another, for example TEST_CLOCK=2026-07-15T19:10:00+00:00
"""
import datetime
import os
import time

_real, _local = time.time, time.localtime
_start = datetime.datetime.fromisoformat(os.environ.get("TEST_CLOCK", "2026-12-26T19:10:00+00:00")).timestamp()
_offset = _start - _real()


def now():
    return _real() + _offset


class Clock(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(now(), tz)


os.environ["TZ"] = "Europe/London"
time.tzset()
time.time = now
time.localtime = lambda t=None: _local(now() if t is None else t)
datetime.datetime = Clock
