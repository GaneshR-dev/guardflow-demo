"""Shift reminders and web push for the Guardian attendance API.

Reminders belong to a shift, not to a guard. They go to admins and supervisors (the roles are
a table, not code). Quiet hours are always on: nothing is sent inside them. Every send is
recorded under a unique key, so two app instances never send the same reminder twice.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sys
import threading
from datetime import datetime, timedelta, timezone

from demo_db import LOCAL_TZ, engine
from demo_shifts import clock, shift_instances, with_names
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

log = logging.getLogger("guardian.reminders")

KINDS = ("start", "late_checkin", "late_checkout")
ROLES = ("admin", "supervisor")
DEFAULT_QUIET = ("22:30", "06:00")
SNOOZE_HOURS = (1, 2, 4)
EXTEND_HOURS = (1, 2, 3, 4)
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "mailto:ganeshramankutty@gmail.com")

TABLES = [
    "CREATE TABLE IF NOT EXISTS demo_push_subscriptions (endpoint TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
    "p256dh TEXT NOT NULL, auth TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS demo_reminder_settings (company_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, "
    "quiet_start TEXT NOT NULL, quiet_end TEXT NOT NULL, first_late_minutes INTEGER NOT NULL DEFAULT 10, "
    "checkin_cap INTEGER NOT NULL DEFAULT 4, checkout_cap INTEGER NOT NULL DEFAULT 6)",
    "CREATE TABLE IF NOT EXISTS demo_shift_reminder_cfg (shift_id TEXT PRIMARY KEY, lead_minutes INTEGER NOT NULL DEFAULT 0, "
    "guards_needed INTEGER NOT NULL DEFAULT 1)",
    "CREATE TABLE IF NOT EXISTS demo_reminder_roles (company_id TEXT NOT NULL, role TEXT NOT NULL, kind TEXT NOT NULL, "
    "enabled INTEGER NOT NULL DEFAULT 1, all_sites INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (company_id, role, kind))",
    "CREATE TABLE IF NOT EXISTS demo_reminder_sent (dedupe TEXT PRIMARY KEY, sent_at TEXT NOT NULL, status TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS demo_reminder_overrides (shift_id TEXT NOT NULL, instance_start TEXT NOT NULL, "
    "stopped INTEGER NOT NULL DEFAULT 0, snooze_until TEXT, extend_minutes INTEGER NOT NULL DEFAULT 0, "
    "PRIMARY KEY (shift_id, instance_start))",
    "CREATE TABLE IF NOT EXISTS demo_leaves (employee_id TEXT NOT NULL, day TEXT NOT NULL, company_id TEXT, "
    "PRIMARY KEY (employee_id, day))",
    "CREATE TABLE IF NOT EXISTS demo_notifications (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL, "
    "title TEXT NOT NULL, body TEXT NOT NULL, shift_id TEXT, instance_start TEXT, action_token TEXT, "
    "created_at TEXT NOT NULL, read_at TEXT)",
    "CREATE TABLE IF NOT EXISTS demo_reminder_keys (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
]


def init_reminders() -> None:
    with engine.begin() as c:
        for statement in TABLES:
            c.execute(text(statement))
        columns = (
            {r[1] for r in c.execute(text("PRAGMA table_info(demo_reminder_settings)"))}
            if engine.dialect.name == "sqlite"
            else set()
        )
        if engine.dialect.name == "sqlite" and "repeat_alerts" not in columns:
            c.execute(text("ALTER TABLE demo_reminder_settings ADD COLUMN repeat_alerts INTEGER NOT NULL DEFAULT 1"))
        elif engine.dialect.name != "sqlite":
            c.execute(
                text(
                    "ALTER TABLE demo_reminder_settings ADD COLUMN IF NOT EXISTS repeat_alerts INTEGER NOT NULL DEFAULT 1"
                )
            )


# ---------------------------------------------------------------- helpers


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _minutes(hhmm: str) -> int:
    value = clock(hhmm)
    return value.hour * 60 + value.minute


def in_quiet_hours(local: datetime, quiet_start: str, quiet_end: str) -> bool:
    """True when the local time is inside the quiet window (it may cross midnight)."""
    now_m = local.hour * 60 + local.minute
    start, end = _minutes(quiet_start), _minutes(quiet_end)
    if start == end:
        return False
    if start < end:
        return start <= now_m < end
    return now_m >= start or now_m < end


def late_checkin_offsets(first: int, cap: int) -> list[int]:
    """Minutes after the shift start: first, 2*first, 3*first, then +30 each. `cap` reminders."""
    offsets: list[int] = []
    for k in range(1, cap + 1):
        offsets.append(first * k if k <= 3 else offsets[-1] + 30)
    return offsets


def late_checkout_offsets(first: int, cap: int) -> list[int]:
    """Minutes after the shift end: first, then +10, +10, then every 30. `cap` reminders."""
    offsets: list[int] = []
    for k in range(1, cap + 1):
        if k <= 3:
            offsets.append(first * k)
        else:
            offsets.append(offsets[-1] + 30)
    return offsets


def settings_for(c, company_id: str) -> dict:
    row = (
        c.execute(text("SELECT * FROM demo_reminder_settings WHERE company_id=:c"), {"c": company_id})
        .mappings()
        .first()
    )
    if row:
        return dict(row)
    return {
        "company_id": company_id,
        "enabled": 1,
        "quiet_start": DEFAULT_QUIET[0],
        "quiet_end": DEFAULT_QUIET[1],
        "first_late_minutes": 10,
        "checkin_cap": 4,
        "checkout_cap": 6,
        "repeat_alerts": 1,
    }


def roles_for(c, company_id: str) -> list[dict]:
    rows = [
        dict(r)
        for r in c.execute(
            text("SELECT role,kind,enabled,all_sites FROM demo_reminder_roles WHERE company_id=:c"),
            {"c": company_id},
        ).mappings()
    ]
    have = {(r["role"], r["kind"]) for r in rows}
    for role in ROLES:
        for kind in KINDS:
            if (role, kind) not in have:
                rows.append({"role": role, "kind": kind, "enabled": 1, "all_sites": 1 if role == "admin" else 0})
    return sorted(rows, key=lambda r: (ROLES.index(r["role"]), KINDS.index(r["kind"])))


# ---------------------------------------------------------------- VAPID and push


def vapid_keys() -> tuple[str, str]:
    """(private PEM, public key as base64url). From the environment, else made once and stored."""
    private = os.environ.get("VAPID_PRIVATE_KEY_PEM", "").replace("\\n", "\n")
    public = os.environ.get("VAPID_PUBLIC_KEY", "")
    if private and public:
        return private, public
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid

    with engine.begin() as c:
        rows = dict(c.execute(text("SELECT name,value FROM demo_reminder_keys")).all())
        if "private" not in rows:
            vapid = Vapid()
            vapid.generate_keys()
            pem = vapid.private_pem().decode()
            raw = vapid.public_key.public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
            )
            pub = __import__("base64").urlsafe_b64encode(raw).rstrip(b"=").decode()
            try:
                c.execute(text("INSERT INTO demo_reminder_keys VALUES ('private',:v)"), {"v": pem})
                c.execute(text("INSERT INTO demo_reminder_keys VALUES ('public',:v)"), {"v": pub})
            except IntegrityError:
                pass
            return pem, pub
    return rows["private"], rows["public"]


LAST_PUSH: dict = {}
LAST_ERROR: list = [""]


def send_push(subscription: dict, payload: dict) -> bool:
    """Send one web push. Returns False when the browser says the subscription is gone."""
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush

    private, _ = vapid_keys()
    LAST_ERROR[0] = ""
    try:
        webpush(
            subscription_info=subscription,
            data=json.dumps(payload),
            vapid_private_key=Vapid.from_pem(private.encode()),
            vapid_claims={"sub": VAPID_SUBJECT},
            ttl=3600,
        )
        return True
    except WebPushException as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        LAST_ERROR[0] = f"push service answered {status}"
        if status in (404, 410):
            return False
        log.warning("push failed: %s", error)
        return True
    except Exception as error:  # a bad network must not stop the other reminders
        LAST_ERROR[0] = f"error {type(error).__name__}"
        log.warning("push error: %s", error)
        return True


def alert_url(c, shift_id: str, kind: str, note_id: str) -> str:
    """Where a tap on the alert goes: the site's guard list, where the work is done."""
    loc = (
        c.execute(text("SELECT location_id FROM demo_location_shifts WHERE id=:s"), {"s": shift_id}).scalar()
        if shift_id
        else None
    )
    if not loc:
        return f"/app/attendance?alert={note_id}"
    status = "checked_in" if kind == "late_checkout" else "not_in"
    return f"/app/attendance?location={loc}&status={status}&alert={note_id}"


def notify(c, user_id: str, kind: str, title: str, body: str, shift_id: str, instance_start: str) -> str:
    """Store one in-app notification, then push it to every device of the user."""
    note_id = secrets.token_hex(12)
    token = secrets.token_urlsafe(24)
    c.execute(
        text(
            "INSERT INTO demo_notifications (id,user_id,kind,title,body,shift_id,instance_start,action_token,created_at) "
            "VALUES (:id,:u,:k,:t,:b,:s,:i,:a,:at)"
        ),
        {
            "id": note_id,
            "u": user_id,
            "k": kind,
            "t": title,
            "b": body,
            "s": shift_id,
            "i": instance_start,
            "a": token,
            "at": _now().isoformat(),
        },
    )
    subs = c.execute(
        text("SELECT endpoint,p256dh,auth FROM demo_push_subscriptions WHERE user_id=:u"), {"u": user_id}
    ).all()
    payload = {
        "id": note_id,
        "kind": kind,
        "title": title,
        "body": body,
        "token": token,
        "url": alert_url(c, shift_id, kind, note_id),
    }
    LAST_PUSH[user_id] = {"devices": len(subs), "results": [], "at": _now().isoformat()}
    for endpoint, p256dh, auth in subs:
        alive = send_push({"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}, payload)
        LAST_PUSH[user_id]["results"].append(LAST_ERROR[0] or "accepted by push service")
        if not alive:
            c.execute(text("DELETE FROM demo_push_subscriptions WHERE endpoint=:e"), {"e": endpoint})
    return note_id


# ---------------------------------------------------------------- engine


def _count_state(c, shift: dict, start: datetime, end: datetime) -> dict:
    """Who is in, who has not checked out, for one shift instance."""
    lo = (start - timedelta(hours=6)).astimezone(timezone.utc).isoformat()
    hi = (end + timedelta(hours=2)).astimezone(timezone.utc).isoformat()
    rows = c.execute(
        text(
            "SELECT a.employee_id,a.check_in,a.check_out FROM demo_attendance a "
            "JOIN demo_attendance_shifts s ON s.attendance_id=a.id "
            "WHERE s.shift_id=:s AND a.check_in IS NOT NULL AND a.check_in>=:lo AND a.check_in<=:hi"
        ),
        {"s": shift["id"], "lo": lo, "hi": hi},
    ).all()
    present = {r[0] for r in rows}
    open_ = {r[0] for r in rows if not r[2]}
    leave = (
        c.execute(
            text(
                "SELECT COUNT(*) FROM demo_leaves l JOIN demo_employees e ON e.id=l.employee_id "
                "WHERE e.location_id=:loc AND l.day=:day"
            ),
            {"loc": shift["location_id"], "day": start.astimezone(LOCAL_TZ).date().isoformat()},
        ).scalar()
        or 0
    )
    total = (
        c.execute(
            text("SELECT COUNT(*) FROM demo_employees WHERE location_id=:loc AND active=1"),
            {"loc": shift["location_id"]},
        ).scalar()
        or 0
    )
    # One guard is the minimum and there is no maximum. Nobody is needed only when every guard is on leave.
    return {
        "present": len(present),
        "open": len(open_),
        "needed": 0 if total and leave >= total else 1,
    }


def due_steps(
    shift: dict, start: datetime, end: datetime, cfg: dict, settings: dict, state: dict, override: dict, now: datetime
) -> list[dict]:
    """The reminder steps that are due and still true now, oldest first. Each has a `key`."""
    steps: list[dict] = []
    if override.get("stopped"):
        return steps
    first = settings["first_late_minutes"]
    sid, stamp = shift["id"], start.astimezone(timezone.utc).isoformat()
    lead = cfg["lead_minutes"]
    if lead > 0 and state["present"] < state["needed"]:
        at = start - timedelta(minutes=lead)
        if at <= now < start:
            steps.append({"kind": "start", "key": f"{sid}|{stamp}|start|0", "k": 0, "at": at})
    repeat = bool(settings.get("repeat_alerts", 1))
    if state["present"] < state["needed"]:
        for k, offset in enumerate(late_checkin_offsets(first, settings["checkin_cap"]), start=1):
            if k > 1 and not repeat:
                break
            at = start + timedelta(minutes=offset)
            if at <= now < end:
                steps.append({"kind": "late_checkin", "key": f"{sid}|{stamp}|late_checkin|{k}", "k": k, "at": at})
    real_end = end + timedelta(minutes=override.get("extend_minutes") or 0)
    if state["open"] > 0:
        for k, offset in enumerate(late_checkout_offsets(first, settings["checkout_cap"]), start=1):
            if k > 1 and not repeat:
                break
            at = real_end + timedelta(minutes=offset)
            if at <= now:
                steps.append({"kind": "late_checkout", "key": f"{sid}|{stamp}|late_checkout|{k}", "k": k, "at": at})
    return steps


def _message(kind: str, shift: dict, start: datetime, state: dict, k: int) -> tuple[str, str]:
    name = f"{shift['site']} - {shift['name']}"
    local = start.astimezone(LOCAL_TZ)
    when = f"{local.hour % 12 or 12}:{local.minute:02d} {'am' if local.hour < 12 else 'pm'}"
    if kind == "start":
        return (
            f"Shift starts soon: {name}",
            f"The shift starts at {when}.",
        )
    if kind == "late_checkin":
        return (
            f"Check-in is late: {name}",
            f"The shift started at {when}. No guard has checked in.",
        )
    return (
        f"Check-out is late: {name}",
        f"{state['open']} guard{'s' if state['open'] != 1 else ''} did not check out.",
    )


def _recipients(c, company_id: str, location_id: str, kind: str) -> list[str]:
    roles = {(r["role"], r["kind"]): r for r in roles_for(c, company_id)}
    users = c.execute(
        text(
            "SELECT id,role FROM demo_users WHERE company_id=:c AND id NOT IN (SELECT user_id FROM demo_disabled_users) AND role IN ('admin','supervisor')"
        ),
        {"c": company_id},
    ).all()
    out = []
    for user_id, role in users:
        rule = roles.get((role, kind))
        if not rule or not rule["enabled"]:
            continue
        if not rule["all_sites"]:
            assigned = c.execute(
                text("SELECT 1 FROM demo_user_locations WHERE user_id=:u AND location_id=:l"),
                {"u": user_id, "l": location_id},
            ).first()
            if not assigned:
                continue
        out.append(user_id)
    return out


def _active_shifts(c, company_id: str) -> list[dict]:
    rows = [
        dict(r)
        for r in c.execute(
            text(
                "SELECT s.id,s.location_id,s.label,s.shift_start,s.shift_end,l.name AS site FROM demo_location_shifts s "
                "JOIN demo_locations l ON l.id=s.location_id WHERE l.company_id=:c AND l.active=1 AND s.active=1 "
                "ORDER BY s.location_id,s.position"
            ),
            {"c": company_id},
        ).mappings()
    ]
    named: list[dict] = []
    by_site: dict[str, list[dict]] = {}
    for row in rows:
        by_site.setdefault(row["location_id"], []).append(row)
    for site_rows in by_site.values():
        named.extend(with_names(site_rows))
    return named


def tick(now: datetime | None = None) -> int:
    """Send every reminder that is due at `now`. Returns the number of reminders sent."""
    now = now or _now()
    local = now.astimezone(LOCAL_TZ)
    sent = 0
    try:
        import demo_siterules

        demo_siterules.auto_checkout_tick(now)
    except Exception:  # noqa: BLE001 - a failed auto check-out must not stop the alerts
        logging.getLogger(__name__).exception("auto check-out failed")
    with engine.begin() as c:
        companies = [r[0] for r in c.execute(text("SELECT id FROM demo_companies WHERE active=1")).all()]
    for company_id in companies:
        with engine.begin() as c:
            settings = settings_for(c, company_id)
            if not settings["enabled"]:
                continue
            quiet = in_quiet_hours(local, settings["quiet_start"], settings["quiet_end"])
            import demo_siterules

            no_late = demo_siterules.reset_sites(c, company_id)
            for shift in _active_shifts(c, company_id):
                cfg = (
                    c.execute(
                        text("SELECT lead_minutes FROM demo_shift_reminder_cfg WHERE shift_id=:s"),
                        {"s": shift["id"]},
                    )
                    .mappings()
                    .first()
                ) or {"lead_minutes": 0}
                for start, end in shift_instances(shift, local):
                    stamp = start.astimezone(timezone.utc).isoformat()
                    override = (
                        c.execute(
                            text("SELECT * FROM demo_reminder_overrides WHERE shift_id=:s AND instance_start=:i"),
                            {"s": shift["id"], "i": stamp},
                        )
                        .mappings()
                        .first()
                    ) or {}
                    if override.get("snooze_until") and now < datetime.fromisoformat(override["snooze_until"]):
                        continue
                    state = _count_state(c, shift, start, end)
                    steps = due_steps(shift, start, end, cfg, settings, state, override, now)
                    if shift["location_id"] in no_late:  # Reset to shift defaults: no late alerts at this site
                        steps = [x for x in steps if x["kind"] == "start"]
                    pending = [
                        s
                        for s in steps
                        if not c.execute(
                            text("SELECT 1 FROM demo_reminder_sent WHERE dedupe=:k"), {"k": s["key"]}
                        ).first()
                    ]
                    if quiet or not pending:
                        continue
                    for kind in KINDS:
                        group = [s for s in pending if s["kind"] == kind]
                        if not group:
                            continue
                        for old in group[:-1]:  # a held step that is no longer the latest is skipped
                            c.execute(
                                text("INSERT INTO demo_reminder_sent VALUES (:k,:at,'skipped')"),
                                {"k": old["key"], "at": now.isoformat()},
                            )
                        step = group[-1]
                        try:
                            with c.begin_nested():
                                c.execute(
                                    text("INSERT INTO demo_reminder_sent VALUES (:k,:at,'sent')"),
                                    {"k": step["key"], "at": now.isoformat()},
                                )
                        except IntegrityError:
                            continue  # another instance sent it first
                        title, body = _message(kind, shift, start, state, step["k"])
                        for user_id in _recipients(c, company_id, shift["location_id"], kind):
                            notify(c, user_id, kind, title, body, shift["id"], stamp)
                            sent += 1
    return sent


_thread: threading.Thread | None = None


def start_scheduler() -> None:
    """Tick every 60 seconds in a background thread. Off when REMINDERS_SCHEDULER=0 or under pytest."""
    global _thread  # noqa: PLW0603
    if _thread or os.environ.get("REMINDERS_SCHEDULER", "1") == "0" or "pytest" in sys.modules:
        return
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(60):
            try:
                tick()
            except Exception:  # keep ticking after a bad tick
                log.exception("reminder tick failed")

    _thread = threading.Thread(target=loop, name="reminder-scheduler", daemon=True)
    _thread.start()


# ---------------------------------------------------------------- API


class Subscription(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)
    p256dh: str = Field(min_length=10, max_length=300)
    auth: str = Field(min_length=4, max_length=100)


class RoleRule(BaseModel):
    role: str
    kind: str
    enabled: bool
    all_sites: bool


class SettingsIn(BaseModel):
    enabled: bool = True
    quiet_start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    quiet_end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    first_late_minutes: int = Field(default=10, ge=5, le=60)
    checkin_cap: int = Field(default=4, ge=1, le=12)
    checkout_cap: int = Field(default=6, ge=1, le=12)
    repeat_alerts: bool = True
    roles: list[RoleRule] = []


class ShiftCfgIn(BaseModel):
    lead_minutes: int = Field(default=0, ge=0, le=240)


class ActionIn(BaseModel):
    token: str = Field(min_length=10, max_length=100)
    action: str
    hours: int = Field(default=1, ge=1, le=4)
    until: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class LeaveIn(BaseModel):
    employee_id: str
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


def build_router(current_user, audit) -> APIRouter:
    router = APIRouter(prefix="/api/reminders")

    def admin_only(user) -> None:
        if user["role"] != "admin":
            raise HTTPException(403, "Admin required")

    @router.get("/vapid-key")
    def get_vapid_key(user=Depends(current_user)):
        return {"public_key": vapid_keys()[1]}

    @router.post("/subscribe")
    def subscribe(body: Subscription, user=Depends(current_user)):
        with engine.begin() as c:
            c.execute(text("DELETE FROM demo_push_subscriptions WHERE endpoint=:e"), {"e": body.endpoint})
            c.execute(
                text("INSERT INTO demo_push_subscriptions VALUES (:e,:u,:p,:a,:at)"),
                {"e": body.endpoint, "u": user["id"], "p": body.p256dh, "a": body.auth, "at": _now().isoformat()},
            )
        return {"ok": True}

    @router.post("/unsubscribe")
    def unsubscribe(body: Subscription, user=Depends(current_user)):
        with engine.begin() as c:
            c.execute(
                text("DELETE FROM demo_push_subscriptions WHERE endpoint=:e AND user_id=:u"),
                {"e": body.endpoint, "u": user["id"]},
            )
        return {"ok": True}

    @router.get("/settings")
    def get_settings(user=Depends(current_user)):
        with engine.connect() as c:
            settings = settings_for(c, user["company_id"])
            shifts = _active_shifts(c, user["company_id"])
            cfgs = {r["shift_id"]: dict(r) for r in c.execute(text("SELECT * FROM demo_shift_reminder_cfg")).mappings()}
            if user["role"] != "admin":
                assigned = {
                    r[0]
                    for r in c.execute(
                        text("SELECT location_id FROM demo_user_locations WHERE user_id=:u"), {"u": user["id"]}
                    )
                }
                shifts = [s for s in shifts if s["location_id"] in assigned]
            roles = roles_for(c, user["company_id"])
            devices = c.execute(
                text("SELECT COUNT(*) FROM demo_push_subscriptions WHERE user_id=:u"), {"u": user["id"]}
            ).scalar()
        return {
            "enabled": bool(settings["enabled"]),
            "quiet_start": settings["quiet_start"],
            "quiet_end": settings["quiet_end"],
            "first_late_minutes": settings["first_late_minutes"],
            "checkin_cap": settings["checkin_cap"],
            "checkout_cap": settings["checkout_cap"],
            "repeat_alerts": bool(settings.get("repeat_alerts", 1)),
            "roles": [{**r, "enabled": bool(r["enabled"]), "all_sites": bool(r["all_sites"])} for r in roles],
            "shifts": [
                {
                    "id": s["id"],
                    "site": s["site"],
                    "name": s["name"],
                    "shift_start": s["shift_start"],
                    "shift_end": s["shift_end"],
                    "lead_minutes": (cfgs.get(s["id"]) or {}).get("lead_minutes", 0),
                }
                for s in shifts
            ],
            "devices": devices,
            "can_edit": user["role"] == "admin",
        }

    @router.put("/settings")
    def put_settings(body: SettingsIn, user=Depends(current_user)):
        admin_only(user)
        company = user["company_id"]
        for rule in body.roles:
            if rule.role not in ROLES or rule.kind not in KINDS:
                raise HTTPException(422, "Unknown role or reminder type")
        with engine.begin() as c:
            c.execute(text("DELETE FROM demo_reminder_settings WHERE company_id=:c"), {"c": company})
            c.execute(
                text(
                    "INSERT INTO demo_reminder_settings (company_id,enabled,quiet_start,quiet_end,first_late_minutes,checkin_cap,checkout_cap,repeat_alerts) VALUES (:c,:e,:qs,:qe,:f,:ci,:co,:ra)"
                ),
                {
                    "c": company,
                    "e": int(body.enabled),
                    "qs": body.quiet_start,
                    "qe": body.quiet_end,
                    "f": body.first_late_minutes,
                    "ci": body.checkin_cap,
                    "co": body.checkout_cap,
                    "ra": int(body.repeat_alerts),
                },
            )
            for rule in body.roles:
                c.execute(
                    text("DELETE FROM demo_reminder_roles WHERE company_id=:c AND role=:r AND kind=:k"),
                    {"c": company, "r": rule.role, "k": rule.kind},
                )
                c.execute(
                    text("INSERT INTO demo_reminder_roles VALUES (:c,:r,:k,:e,:a)"),
                    {"c": company, "r": rule.role, "k": rule.kind, "e": int(rule.enabled), "a": int(rule.all_sites)},
                )
            audit(c, user, "reminder_settings", {"quiet": [body.quiet_start, body.quiet_end], "enabled": body.enabled})
        return {"ok": True}

    @router.put("/shifts/{shift_id}")
    def put_shift_cfg(shift_id: str, body: ShiftCfgIn, user=Depends(current_user)):
        admin_only(user)
        with engine.begin() as c:
            if shift_id not in {s["id"] for s in _active_shifts(c, user["company_id"])}:
                raise HTTPException(404, "Shift not found")
            c.execute(text("DELETE FROM demo_shift_reminder_cfg WHERE shift_id=:s"), {"s": shift_id})
            c.execute(
                text("INSERT INTO demo_shift_reminder_cfg VALUES (:s,:l,:g)"),
                {"s": shift_id, "l": body.lead_minutes, "g": 1},
            )
            audit(c, user, "reminder_shift_config", {"shift": shift_id, **body.model_dump()})
        return {"ok": True}

    @router.get("/inbox")
    def inbox(user=Depends(current_user)):
        with engine.connect() as c:
            rows = (
                c.execute(
                    text(
                        "SELECT id,kind,title,body,shift_id,created_at,read_at,action_token FROM demo_notifications "
                        "WHERE user_id=:u ORDER BY created_at DESC LIMIT 50"
                    ),
                    {"u": user["id"]},
                )
                .mappings()
                .all()
            )
            items = []
            for r in rows:
                d = dict(r)
                d["read"] = bool(r["read_at"])
                d["url"] = alert_url(c, r["shift_id"], r["kind"], r["id"])
                items.append(d)
        return {"items": items}

    @router.post("/inbox/{note_id}/read")
    def mark_read(note_id: str, user=Depends(current_user)):
        with engine.begin() as c:
            c.execute(
                text("UPDATE demo_notifications SET read_at=:at WHERE id=:id AND user_id=:u AND read_at IS NULL"),
                {"at": _now().isoformat(), "id": note_id, "u": user["id"]},
            )
        return {"ok": True}

    @router.post("/action")
    def action(body: ActionIn):
        """Stop, snooze or extend from a notification button. The one-time token is the sign-in."""
        if body.action not in ("stop", "snooze", "extend"):
            raise HTTPException(422, "Unknown action")
        if body.action == "snooze" and not body.until and body.hours not in SNOOZE_HOURS:
            raise HTTPException(422, "Snooze is 1, 2 or 4 hours")
        with engine.begin() as c:
            note = (
                c.execute(
                    text("SELECT id,user_id,shift_id,instance_start FROM demo_notifications WHERE action_token=:t"),
                    {"t": body.token},
                )
                .mappings()
                .first()
            )
            if not note:
                raise HTTPException(404, "This reminder is not valid any more")
            user = (
                c.execute(
                    text(
                        "SELECT id,role,company_id FROM demo_users WHERE id=:u AND id NOT IN (SELECT user_id FROM demo_disabled_users)"
                    ),
                    {"u": note["user_id"]},
                )
                .mappings()
                .first()
            )
            if not user:
                raise HTTPException(403, "This account has been disabled.")
            key = {"s": note["shift_id"], "i": note["instance_start"]}
            c.execute(
                text(
                    "INSERT INTO demo_reminder_overrides (shift_id,instance_start) VALUES (:s,:i) ON CONFLICT DO NOTHING"
                ),
                key,
            )
            if body.action == "stop":
                c.execute(
                    text("UPDATE demo_reminder_overrides SET stopped=1 WHERE shift_id=:s AND instance_start=:i"), key
                )
            elif body.action == "snooze":
                if body.until:
                    local_now = _now().astimezone(LOCAL_TZ)
                    hh, mm = (int(x) for x in body.until.split(":"))
                    target = local_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                    if target <= local_now:
                        target += timedelta(days=1)
                    until = target.astimezone(timezone.utc).isoformat()
                else:
                    until = (_now() + timedelta(hours=body.hours)).isoformat()
                c.execute(
                    text("UPDATE demo_reminder_overrides SET snooze_until=:u WHERE shift_id=:s AND instance_start=:i"),
                    {**key, "u": until},
                )
            else:
                if body.hours not in EXTEND_HOURS:
                    raise HTTPException(422, "Extend is 1 to 4 hours")
                c.execute(
                    text(
                        "UPDATE demo_reminder_overrides SET extend_minutes=:m WHERE shift_id=:s AND instance_start=:i"
                    ),
                    {**key, "m": body.hours * 60},
                )
            c.execute(
                text("UPDATE demo_notifications SET read_at=:at WHERE id=:id"),
                {"at": _now().isoformat(), "id": note["id"]},
            )
            audit(
                c,
                dict(user),
                f"reminder_{body.action}",
                {"shift": note["shift_id"], "instance": note["instance_start"], "hours": body.hours},
                company_id=user["company_id"],
            )
        return {"ok": True}

    @router.post("/leaves")
    def add_leave(body: LeaveIn, user=Depends(current_user)):
        admin_only(user)
        with engine.begin() as c:
            emp = c.execute(
                text("SELECT 1 FROM demo_employees WHERE id=:e AND company_id=:c"),
                {"e": body.employee_id, "c": user["company_id"]},
            ).first()
            if not emp:
                raise HTTPException(404, "Guard not found")
            c.execute(
                text("DELETE FROM demo_leaves WHERE employee_id=:e AND day=:d"), {"e": body.employee_id, "d": body.day}
            )
            c.execute(
                text("INSERT INTO demo_leaves VALUES (:e,:d,:c)"),
                {"e": body.employee_id, "d": body.day, "c": user["company_id"]},
            )
            audit(c, user, "guard_leave_added", {"employee": body.employee_id, "day": body.day})
        return {"ok": True}

    @router.post("/leaves/remove")
    def remove_leave(body: LeaveIn, user=Depends(current_user)):
        admin_only(user)
        with engine.begin() as c:
            c.execute(
                text("DELETE FROM demo_leaves WHERE employee_id=:e AND day=:d AND company_id=:c"),
                {"e": body.employee_id, "d": body.day, "c": user["company_id"]},
            )
            audit(c, user, "guard_leave_removed", {"employee": body.employee_id, "day": body.day})
        return {"ok": True}

    @router.post("/test")
    def test_push(user=Depends(current_user)):
        with engine.begin() as c:
            note = notify(c, user["id"], "test", "Test alert", "Alerts work on this device.", "", "")
        return {"id": note, **LAST_PUSH.get(user["id"], {})}

    return router
