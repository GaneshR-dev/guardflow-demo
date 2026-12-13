"""Per-site check-in rules: the buffer time to check in, "Reset to shift defaults" and "Auto check-out".

Reset to shift defaults (per site): a check-in before the buffer ends is stored at the shift start,
a check-out at or after the shift end is stored at the shift end. A mid-shift check-out keeps the real time.
The real clock times stay in demo_attendance_actual. The site then sends no late alerts.
Auto check-out (per site): at the shift end, each guard still checked in is checked out at the shift end,
and the admins get one alert with the number of guards.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone

from demo_db import LOCAL_TZ, engine
from demo_shifts import instance_of
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

TABLES = [
    "CREATE TABLE IF NOT EXISTS demo_site_rules (location_id TEXT PRIMARY KEY, reset_defaults INTEGER NOT NULL DEFAULT 0, "
    "auto_checkout INTEGER NOT NULL DEFAULT 0, buffer_minutes INTEGER)",
    "CREATE TABLE IF NOT EXISTS demo_attendance_actual (attendance_id TEXT PRIMARY KEY, actual_check_in TEXT, "
    "actual_check_out TEXT)",
]


def init_site_rules() -> None:
    with engine.begin() as c:
        for statement in TABLES:
            c.execute(text(statement))


def site_rules(c, location_id: str) -> dict:
    row = (
        c.execute(
            text("SELECT reset_defaults,auto_checkout,buffer_minutes FROM demo_site_rules WHERE location_id=:l"),
            {"l": location_id},
        )
        .mappings()
        .first()
    )
    if not row:
        return {"reset_defaults": False, "auto_checkout": False, "buffer_minutes": None}
    return {
        "reset_defaults": bool(row["reset_defaults"]),
        "auto_checkout": bool(row["auto_checkout"]),
        "buffer_minutes": row["buffer_minutes"],
    }


def default_window_minutes(start: datetime, end: datetime) -> int | None:
    """Shift hours / 2, minus 1 hour, in minutes. A shift of 2 hours or less has none (it never snaps)."""
    hours = (end - start).total_seconds() / 3600
    if hours <= 2:
        return None
    return round((hours / 2 - 1) * 60)


def window_minutes(start: datetime, end: datetime, override: int | None) -> int | None:
    if default_window_minutes(start, end) is None:
        return None
    return override if override is not None else default_window_minutes(start, end)


def snapped_check_in(now: datetime, start: datetime, end: datetime, rules: dict, early_minutes: int) -> datetime:
    """The stored check-in time. The shift start when the site resets to the shift defaults and the
    check-in is before the end of the buffer (and not earlier than the early check-in limit)."""
    if not rules["reset_defaults"]:
        return now
    window = window_minutes(start, end, rules["buffer_minutes"])
    if window is None:
        return now
    if start - timedelta(minutes=early_minutes) <= now < start + timedelta(minutes=window):
        return start
    return now


def snapped_check_out(now: datetime, end: datetime, rules: dict) -> datetime:
    """The stored check-out time: the shift end when the site resets and the check-out is at or after it."""
    if rules["reset_defaults"] and now >= end:
        return end
    return now


def save_actual(c, attendance_id: str, check_in: str | None = None, check_out: str | None = None) -> None:
    row = c.execute(text("SELECT 1 FROM demo_attendance_actual WHERE attendance_id=:i"), {"i": attendance_id}).first()
    if not row:
        c.execute(
            text(
                "INSERT INTO demo_attendance_actual (attendance_id,actual_check_in,actual_check_out) VALUES (:i,NULL,NULL)"
            ),
            {"i": attendance_id},
        )
    if check_in is not None:
        c.execute(
            text("UPDATE demo_attendance_actual SET actual_check_in=:v WHERE attendance_id=:i"),
            {"v": check_in, "i": attendance_id},
        )
    if check_out is not None:
        c.execute(
            text("UPDATE demo_attendance_actual SET actual_check_out=:v WHERE attendance_id=:i"),
            {"v": check_out, "i": attendance_id},
        )


def actuals_for(c, ids: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(ids), 200):
        chunk = ids[i : i + 200]
        params = {f"i{n}": v for n, v in enumerate(chunk)}
        marks = ",".join(f":i{n}" for n in range(len(chunk)))
        for r in c.execute(
            text(
                f"SELECT attendance_id,actual_check_in,actual_check_out FROM demo_attendance_actual WHERE attendance_id IN ({marks})"
            ),
            params,
        ):
            out[r[0]] = {"actual_check_in": r[1], "actual_check_out": r[2]}
    return out


def reset_sites(c, company_id: str) -> set[str]:
    return {
        r[0]
        for r in c.execute(
            text(
                "SELECT r.location_id FROM demo_site_rules r JOIN demo_locations l ON l.id=r.location_id "
                "WHERE r.reset_defaults=1 AND l.company_id=:c"
            ),
            {"c": company_id},
        )
    }


def auto_checkout_tick(now: datetime, early_minutes: int = 60) -> int:
    """Check out each guard still in after the shift end, at sites with Auto check-out on.
    Sends one alert per site and shift. Returns the number of guards checked out."""
    from demo_reminders import notify  # late import: demo_reminders does not import this module

    total = 0
    with engine.begin() as c:
        rows = (
            c.execute(
                text(
                    "SELECT a.id,a.employee_id,a.location_id,a.check_in,s.shift_id,s.shift_label,s.shift_start,s.shift_end,"
                    "l.name site,l.company_id FROM demo_attendance a JOIN demo_site_rules r ON r.location_id=a.location_id "
                    "JOIN demo_locations l ON l.id=a.location_id "
                    "JOIN demo_attendance_shifts s ON s.attendance_id=a.id "
                    "WHERE a.status='checked_in' AND r.auto_checkout=1 AND a.check_in IS NOT NULL"
                )
            )
            .mappings()
            .all()
        )
        groups: dict[tuple, dict] = {}
        for r in rows:
            try:
                cin = datetime.fromisoformat(r["check_in"]).astimezone(LOCAL_TZ)
                start, end = instance_of(r["shift_start"], r["shift_end"], cin, early_minutes)
            except (ValueError, TypeError):
                continue
            if now < end:
                continue
            # A check-in after the shift end is closed at once at its own time, never before it.
            stamp = max(end, cin).astimezone(timezone.utc).isoformat()
            done = c.execute(
                text(
                    "UPDATE demo_attendance SET status='completed',check_out=:o,source='auto check-out' WHERE id=:i AND status='checked_in'"
                ),
                {"o": stamp, "i": r["id"]},
            )
            if not done.rowcount:
                continue
            save_actual(c, r["id"], check_out=now.astimezone(timezone.utc).isoformat())
            c.execute(
                text("UPDATE demo_attendance_shifts SET billed_check_out=:o WHERE attendance_id=:i"),
                {"o": stamp, "i": r["id"]},
            )
            audit_id = secrets.token_hex(16)
            c.execute(
                text("INSERT INTO demo_audit VALUES (:id,:at,'system',:a,:d)"),
                {
                    "id": audit_id,
                    "at": now.isoformat(),
                    "a": "attendance.autocheckout",
                    "d": json.dumps(
                        {"employee_id": r["employee_id"], "location_id": r["location_id"], "shift_id": r["shift_id"]}
                    ),
                },
            )
            c.execute(
                text("INSERT INTO demo_audit_scope (audit_id,company_id) VALUES (:id,:c)"),
                {"id": audit_id, "c": r["company_id"]},
            )
            g = groups.setdefault(
                (r["company_id"], r["location_id"], r["shift_id"], stamp),
                {"site": r["site"], "label": r["shift_label"] or "", "n": 0},
            )
            g["n"] += 1
            total += 1
        for (company_id, _loc, shift_id, stamp), g in groups.items():
            admins = [
                u[0]
                for u in c.execute(
                    text(
                        "SELECT id FROM demo_users WHERE company_id=:c AND role='admin' "
                        "AND id NOT IN (SELECT user_id FROM demo_disabled_users)"
                    ),
                    {"c": company_id},
                )
            ]
            site = g["site"].split(",")[0]
            where = f"{site} - {g['label']}" if g["label"] else site
            n = g["n"]
            for user_id in admins:
                notify(
                    c,
                    user_id,
                    "auto_checkout",
                    f"Auto check-out done: {where}",
                    f"{n} guard{'s' if n != 1 else ''} checked out at the shift end.",
                    shift_id or "",
                    stamp,
                )
    return total


class RulesIn(BaseModel):
    reset_defaults: bool
    auto_checkout: bool
    buffer_minutes: int | None = Field(default=None, ge=0, le=1440)


def build_router(current_user, audit) -> APIRouter:
    router = APIRouter(prefix="/api/site-rules")

    def site_of(c, user, location_id: str):
        if user["role"] != "admin":
            raise HTTPException(403, "Admin required")
        if not c.execute(
            text("SELECT 1 FROM demo_locations WHERE id=:i AND company_id=:c"),
            {"i": location_id, "c": user["company_id"]},
        ).first():
            raise HTTPException(404, "Site not found")

    @router.get("/{location_id}")
    def get_rules(location_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            site_of(c, user, location_id)
            rules = site_rules(c, location_id)
            shifts = []
            for s in c.execute(
                text(
                    "SELECT id,label,shift_start,shift_end FROM demo_location_shifts WHERE location_id=:l AND active=1 ORDER BY position"
                ),
                {"l": location_id},
            ).mappings():
                start, end = instance_of(s["shift_start"], s["shift_end"], datetime.now(LOCAL_TZ), 0)
                shifts.append({"id": s["id"], "default_buffer_minutes": default_window_minutes(start, end)})
        return {**rules, "shifts": shifts}

    @router.put("/{location_id}")
    def put_rules(location_id: str, body: RulesIn, user=Depends(current_user)):
        with engine.begin() as c:
            site_of(c, user, location_id)
            c.execute(text("DELETE FROM demo_site_rules WHERE location_id=:l"), {"l": location_id})
            c.execute(
                text(
                    "INSERT INTO demo_site_rules (location_id,reset_defaults,auto_checkout,buffer_minutes) VALUES (:l,:r,:a,:b)"
                ),
                {
                    "l": location_id,
                    "r": int(body.reset_defaults),
                    "a": int(body.auto_checkout),
                    "b": body.buffer_minutes,
                },
            )
            audit(c, user, "settings.site.rules", {"location_id": location_id, **body.model_dump()})
        return {"ok": True}

    return router
