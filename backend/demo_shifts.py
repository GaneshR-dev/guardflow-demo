"""Shift instance rules: which shift a check-in belongs to. Pure functions, no database."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from datetime import time as dt_time

# The check-in buffer (issue #46) is a company setting. These are its allowed values and the
# default. A guard can check in this many minutes before a shift starts and still be in that
# shift; a check-in up to this many minutes after the start is on time.
BUFFER_CHOICES = (0, 15, 30, 45, 60)
DEFAULT_CHECKIN_BUFFER_MINUTES = 60
DEFAULT_CHECKOUT_BUFFER_MINUTES = 0


def clock(hhmm: str) -> dt_time:
    hour, minute = (int(part) for part in hhmm.split(":"))
    return dt_time(hour, minute)


def shift_instances(shift: dict, at: datetime) -> list[tuple[datetime, datetime]]:
    """The starts and ends of one shift on the day before, the day of, and the day after `at`.

    `at` is timezone-aware local time. A shift whose end is not after its start runs past midnight.
    """
    tz = at.tzinfo
    start_time, end_time = clock(shift["shift_start"]), clock(shift["shift_end"])
    day = at.date()
    duration = datetime.combine(day, end_time) - datetime.combine(day, start_time)
    if duration <= timedelta(0):
        duration += timedelta(days=1)
    result = []
    for offset in (-1, 0, 1):
        start = datetime.combine(day + timedelta(days=offset), start_time, tzinfo=tz)
        result.append((start, start + duration))
    return result


def nearest_shift(shifts: list[dict], at: datetime) -> tuple[dict, datetime, datetime] | None:
    """The shift instance whose start is nearest to `at` (a tie goes to the earlier start)."""
    best = None
    for shift in shifts:
        for start, end in shift_instances(shift, at):
            key = (abs(start - at), start)
            if best is None or key < best[0]:
                best = (key, shift, start, end)
    return None if best is None else best[1:]


def pick_shift(
    shifts: list[dict],
    at: datetime,
    default_shift_id: str | None = None,
    buffer_minutes: int = DEFAULT_CHECKIN_BUFFER_MINUTES,
):
    """Pick the running shift for a check-in at `at`. Returns (shift, start, end) or None.

    A shift fits when start - buffer_minutes <= at <= end (the company check-in buffer). When several fit, the
    guard's usual shift wins if it is one of them, else the nearest start (tie: earlier start).
    When none fits, the shift with the nearest start is used (until issue #51).
    """
    early = timedelta(minutes=buffer_minutes)
    fits = []
    for shift in shifts:
        for start, end in shift_instances(shift, at):
            if start - early <= at <= end:
                fits.append(((abs(start - at), start), shift, start, end))
    if not fits:
        return nearest_shift(shifts, at)
    usual = [f for f in fits if default_shift_id and f[1].get("id") == default_shift_id]
    chosen = min(usual or fits, key=lambda f: f[0])
    return chosen[1:]


def instance_of(
    shift_start: str, shift_end: str, at: datetime, buffer_minutes: int = DEFAULT_CHECKIN_BUFFER_MINUTES
) -> tuple[datetime, datetime]:
    """The start and end of the instance of one shift that a check-in at `at` belongs to."""
    picked = pick_shift([{"shift_start": shift_start, "shift_end": shift_end}], at, None, buffer_minutes)
    assert picked is not None
    return picked[1], picked[2]


def instance_start(shift_start: str, shift_end: str, at: datetime) -> datetime:
    """The start of the instance of one shift that a check-in at `at` belongs to."""
    return instance_of(shift_start, shift_end, at)[0]


def arrival(start: datetime, end: datetime, at: datetime, buffer_minutes: int) -> tuple[str | None, datetime]:
    """The arrival of a check-in at `at` for one shift instance, and the billed check-in time.

    start - buffer <= at <= start + buffer: 'on_time', billed at the shift start.
    start + buffer < at <= end: 'late', billed at the real time.
    Else (before start - buffer, or after the end): None, billed at the real time.
    """
    buffer = timedelta(minutes=buffer_minutes)
    if at < start - buffer or at > end:
        return None, at
    if at <= start + buffer:
        return "on_time", start
    return "late", at


def billed_check_out(end: datetime, at: datetime) -> datetime:
    """The billed check-out: the real check-out, capped at the shift instance end."""
    return min(at, end)


def shift_name(label: str | None, shift_start: str | None, shift_end: str | None) -> str:
    """The label, or the times ("8:00 pm – 8:00 am") when there is no label, or empty."""
    if label:
        return label
    if shift_start and shift_end:
        return f"{fmt_hhmm(shift_start)} – {fmt_hhmm(shift_end)}"
    return ""


def fmt_hhmm(hhmm: str) -> str:
    value = clock(hhmm)
    return f"{value.hour % 12 or 12}:{value.minute:02d} {'am' if value.hour < 12 else 'pm'}"


def as_local(stamp: str, tz) -> datetime:
    """A stored ISO timestamp as local time. A value without an offset is taken as UTC."""
    value = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(tz)


__all__ = [
    "BUFFER_CHOICES",
    "DEFAULT_CHECKIN_BUFFER_MINUTES",
    "DEFAULT_CHECKOUT_BUFFER_MINUTES",
    "arrival",
    "as_local",
    "billed_check_out",
    "clock",
    "fmt_hhmm",
    "instance_of",
    "instance_start",
    "nearest_shift",
    "pick_shift",
    "shift_instances",
    "shift_name",
]
