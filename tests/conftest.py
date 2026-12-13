"""Shared test set-up.

The app clock is fixed at 11:00 local time on the day of the run, and moves on one millisecond at each
reading. Every clock the app reads for a request comes from this one place, so the suite gives the same
result at any hour of the day.

Without it, the suite depended on the hour: the sample site (9:00 - 18:00) seeds 16 guards still
checked in, so after 18:00 those records count as missed check-outs and the strict check-in rule
refuses every check-in. 12 tests failed after 18:00 and passed in the morning.

A test that needs another time sets the clock itself (monkeypatch demo_app.utcnow), as before.
"""

import os
import sys
from datetime import datetime, time, timedelta, timezone

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

TEST_HOUR = int(os.environ.get("TEST_CLOCK_HOUR", "11"))

_clock = {"start": None, "ticks": 0}


def clock_now() -> datetime:
    from demo_db import LOCAL_TZ

    if _clock["start"] is None:
        _clock["start"] = datetime.combine(
            datetime.now(LOCAL_TZ).date(), time(TEST_HOUR, 0), tzinfo=LOCAL_TZ
        ).astimezone(timezone.utc)
    _clock["ticks"] += 1
    return _clock["start"] + timedelta(milliseconds=_clock["ticks"])


@pytest.fixture(autouse=True)
def steady_clock(monkeypatch):
    import demo_app
    import demo_reminders
    import demo_security
    import demo_siterules

    class SiteRulesClock:
        """The clock demo_siterules reads: now(), and the datetime.fromisoformat it also uses."""

        fromisoformat = staticmethod(datetime.fromisoformat)

        @staticmethod
        def now(tz=None):
            return clock_now().astimezone(tz)

    monkeypatch.setattr(demo_security, "utcnow", clock_now)
    monkeypatch.setattr(demo_app, "utcnow", clock_now)
    monkeypatch.setattr(demo_reminders, "_now", clock_now)
    monkeypatch.setattr(demo_siterules, "datetime", SiteRulesClock)
