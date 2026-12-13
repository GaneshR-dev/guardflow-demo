"""Guardian attendance demo API.

FastAPI + SQLAlchemy, SQLite for local development and PostgreSQL through
DATABASE_URL for the approved office-PC/Cloudflare Tunnel deployment plan.
The seed data is fictional sample history for the demo, never real business records.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import sys
import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator
from sqlalchemy import bindparam, text
from sqlalchemy.exc import IntegrityError

# Sibling modules resolve whether uvicorn loads this file as `demo_app`
# (cwd = backend/) or as `backend.demo_app` (cwd = repo root, as on ethiodeploy).
sys.path.insert(0, str(Path(__file__).resolve().parent))

import demo_billing
import demo_import
import demo_reminders
import demo_siterules
from demo_db import DB_URL, DEMO_MODE, LOCAL_TZ, ROOT, engine, init_db, run_company_backfill
from demo_logging import event, setup_logging
from demo_reports import attendance_workbook
from demo_security import (
    insert_user,
    local_today,
    login_throttle_check,
    login_throttle_clear,
    login_throttle_record,
    password_hash,
    token_digest,
    utcnow,
)
from demo_seed import retire_legacy_demo_account, seed_access, seed_demo
from demo_shifts import (
    BUFFER_CHOICES,
    MAX_SHIFT_LABEL,
    arrival,
    as_local,
    billed_check_out,
    clean_label,
    clock,
    instance_of,
    instance_start,
    nearest_shift,
    pick_shift,
    shift_name,
    with_names,
)

setup_logging()
init_db()
demo_reminders.init_reminders()
demo_billing.init_billing()
demo_siterules.init_site_rules()
if DEMO_MODE:
    seed_demo()
seed_access()
retire_legacy_demo_account()
run_company_backfill()

API_DOCS_ENABLED = os.environ.get("API_DOCS", "true").lower() == "true"
app = FastAPI(
    title="Guardian Attendance API",
    version="0.5.0",
    docs_url="/docs" if API_DOCS_ENABLED else None,
    redoc_url="/redoc" if API_DOCS_ENABLED else None,
    openapi_url="/openapi.json" if API_DOCS_ENABLED else None,
)
bearer = HTTPBearer(auto_error=False)
DB_KIND = "postgresql" if DB_URL.startswith("postgres") else "sqlite"
event(logging.INFO, "app.start", database=DB_KIND, demo_mode=DEMO_MODE)
SERVER_ERROR = "The server had a problem. Try again in a moment."


SECURITY_HEADERS = {
    # The frontend is one self-contained HTML file with inline style/script, so CSP allows inline for those only.
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # Browsers ignore HSTS on plain-HTTP responses, so this is safe to send unconditionally.
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


# Registered before security_headers, so it runs inside it and its 500 response also gets the headers.
@app.middleware("http")
async def request_log(request: Request, call_next):
    """Log one line per API request: route template, status, time, request ID, user ID.

    No bodies, no query strings, no headers: they can hold passwords, tokens or personal data.
    """
    path = request.url.path
    if not path.startswith("/api/") or path == "/api/health":
        return await call_next(request)
    request_id = secrets.token_hex(8)
    request.state.request_id = request_id
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        event(
            logging.ERROR,
            "request.error",
            exc_info=True,
            **request_fields(request, request_id, 500, started),
        )
        response = JSONResponse({"detail": SERVER_ERROR}, status_code=500)
    else:
        status = response.status_code
        level = logging.ERROR if status >= 500 else logging.WARNING if status in (401, 403, 429) else logging.INFO
        event(level, "request", **request_fields(request, request_id, status, started))
    response.headers["X-Request-ID"] = request_id
    return response


def request_fields(request: Request, request_id: str, status: int, started: float) -> dict:
    route = request.scope.get("route")
    return {
        "request_id": request_id,
        "method": request.method,
        # The route template (/api/employees/{employee_id}) keeps IDs and names out of the log.
        "route": getattr(route, "path", "unmatched"),
        "status": status,
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "user_id": getattr(request.state, "user_id", None),
        "role": getattr(request.state, "role", None),
    }


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=100)


class CheckBody(BaseModel):
    confirm_second_shift: bool = False
    employee_id: str = Field(min_length=2, max_length=40)
    location_id: str = Field(min_length=2, max_length=40)


class EmployeeBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    phone: str = Field(min_length=7, max_length=25, pattern=r"^[0-9+() -]+$")
    role: str = Field(default="Guard", max_length=40)
    # Optional: an employee can be created first and assigned to a location later.
    location_id: str | None = Field(default=None, min_length=2, max_length=40)

    @field_validator("role")
    @classmethod
    def role_allowed(cls, value: str) -> str:
        allowed = {"Guard", "Senior Guard", "Supervisor"}
        if value not in allowed:
            raise ValueError("Role must be Guard, Senior Guard or Supervisor")
        return value


class EmployeeCreateBody(EmployeeBody):
    # The usual shift (optional). It must be an active shift of the guard's site.
    default_shift_id: str | None = Field(default=None, min_length=1, max_length=80)


class EmployeeEditBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    phone: str = Field(min_length=7, max_length=25, pattern=r"^[0-9+() -]+$")
    # None removes the site: the guard waits for a new site.
    location_id: str | None = Field(default=None, min_length=2, max_length=40)
    # Omitted: keep the usual shift (a change of site clears it). None: no fixed shift.
    default_shift_id: str | None = Field(default=None, min_length=1, max_length=80)


class EmployeeImportRow(EmployeeBody):
    id: str | None = Field(default=None, max_length=40)


class EmployeeImportBody(BaseModel):
    rows: list[EmployeeImportRow] = Field(min_length=1, max_length=500)


class ProfileBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)


SHIFT_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"


# Bound on how many windows one branch can carry; display-only metadata. Five
# matches the slot limit in the UI reference the user picked.
MAX_SHIFTS_PER_LOCATION = 5


def _unique_windows(shifts: list[ShiftBody]) -> list[ShiftBody]:
    """Two windows with the same start and end are a duplicate entry, not two shifts."""
    if shifts is not None and len({(s.shift_start, s.shift_end) for s in shifts}) != len(shifts):
        raise ValueError("Duplicate shift window")
    return shifts


class ShiftBody(BaseModel):
    # One branch shift window. Both times are required; an optional label ("Morning shift")
    # is display-only. Overnight windows (end before start) are allowed and display-only.
    # The label is trimmed; an empty label is no label (the app shows the suggested name).
    label: str | None = Field(default=None, max_length=200)
    shift_start: str = Field(pattern=SHIFT_PATTERN)
    shift_end: str = Field(pattern=SHIFT_PATTERN)

    @field_validator("label")
    @classmethod
    def _clean_label(cls, value):
        value = clean_label(value)
        if value is not None and len(value) > MAX_SHIFT_LABEL:
            raise ValueError(f"Use {MAX_SHIFT_LABEL} characters or fewer for the shift name")
        return value

    @model_validator(mode="after")
    def _nonzero_window(self):
        # A zero-length window (start == end) is a data entry error, not a 24h shift.
        if self.shift_start == self.shift_end:
            raise ValueError("Shift start and end must differ")
        return self


class LocationBody(BaseModel):
    supervisor_id: str | None = Field(default=None, min_length=3, max_length=80)
    # Optional: without an ID, the server makes a unique one from the name.
    id: str | None = Field(default=None, min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=3, max_length=100)
    area: str = Field(min_length=2, max_length=100)
    assigned_count: int = Field(default=0, ge=0, le=10000)
    shift_start: str | None = Field(default=None, pattern=SHIFT_PATTERN)
    shift_end: str | None = Field(default=None, pattern=SHIFT_PATTERN)
    # Multiple shift timings per branch. Omitted: the legacy pair above still works.
    # Explicitly empty: no windows. A non-empty list wins over the pair, which then
    # mirrors the first window for older readers.
    shifts: list[ShiftBody] | None = Field(default=None, max_length=MAX_SHIFTS_PER_LOCATION)

    _unique_shifts = field_validator("shifts")(_unique_windows)

    @model_validator(mode="after")
    def _legacy_pair_complete(self):
        # A half-sent legacy pair (only one side) is a client bug: reject it instead of
        # silently dropping the timing.
        if (self.shift_start is None) != (self.shift_end is None):
            raise ValueError("Provide both shift_start and shift_end, or neither")
        # The equal-time rule lives here too, not only on ShiftBody: the create endpoint
        # wraps the pair in ShiftBody itself, and a pydantic error raised there would be
        # an uncontrolled 500 instead of this clean 422.
        if self.shift_start is not None and self.shift_start == self.shift_end:
            raise ValueError("Shift start and end must differ")
        return self


class LocationEditBody(BaseModel):
    name: str = Field(min_length=3, max_length=100)
    area: str = Field(min_length=2, max_length=100)


class ShiftEditBody(ShiftBody):
    # The ID of an active shift of this site: the shift changes in place and keeps its links.
    # No ID: a new shift.
    id: str | None = Field(default=None, min_length=1, max_length=80)


class LocationShiftsBody(BaseModel):
    # The full replacement set for one branch. The field is required: a PUT without a
    # "shifts" key is a 422, not a silent clear. An explicit empty list clears the timings.
    shifts: list[ShiftEditBody] = Field(max_length=MAX_SHIFTS_PER_LOCATION)

    _unique_shifts = field_validator("shifts")(_unique_windows)

    @field_validator("shifts")
    @classmethod
    def _unique_ids(cls, shifts):
        ids = [s.id for s in shifts if s.id]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate shift id")
        return shifts


class AttendanceRulesBody(BaseModel):
    # Each rule is optional; a body must change at least one. Buffers are whole minutes.
    usual_shift_enabled: StrictBool | None = None
    checkin_buffer_minutes: int | None = Field(default=None, strict=True)
    checkout_buffer_minutes: int | None = Field(default=None, strict=True)

    @field_validator("checkin_buffer_minutes", "checkout_buffer_minutes")
    @classmethod
    def _buffer_choice(cls, value):
        if value is not None and value not in BUFFER_CHOICES:
            raise ValueError("Choose 0, 15, 30, 45 or 60 minutes")
        return value

    @model_validator(mode="after")
    def _one_rule(self):
        if not self.model_dump(exclude_none=True):
            raise ValueError("Send at least one rule")
        return self


class AccessBody(BaseModel):
    id: str = Field(min_length=3, max_length=80)
    name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=8, max_length=100)
    role: str = Field(pattern="^(admin|supervisor)$")
    location_ids: list[str] = Field(default_factory=list, max_length=50)


class AccessLocationsBody(BaseModel):
    # Deliberately allows an empty list: a supervisor with no sites fails closed
    # (scoped queries match nothing) until an admin grants a site again.
    location_ids: list[str] = Field(default_factory=list, max_length=50)


class ResetBody(BaseModel):
    confirm: str = Field(min_length=1, max_length=40)


class AttendanceTimeBody(BaseModel):
    """Admin correction of an existing record's check-in/check-out times (IST wall clock)."""

    record_id: str | None = Field(default=None, min_length=1, max_length=80)
    employee_id: str = Field(min_length=2, max_length=40)
    location_id: str = Field(min_length=2, max_length=40)
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    check_in: str = Field(pattern=SHIFT_PATTERN)
    check_out: str | None = Field(default=None, pattern=SHIFT_PATTERN)
    # Overnight corrections: checkout can land on a later IST date than the check-in record.
    check_out_day: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    # Mandatory: a correction is the exception path and must say why. Stored in the audit log.
    reason: str = Field(min_length=3, max_length=200)


class LocationImportRow(BaseModel):
    id: str | None = Field(default=None, max_length=40, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=3, max_length=100)
    area: str = Field(min_length=2, max_length=100)
    assigned_count: int = Field(default=0, ge=0, le=10000)


class LocationImportBody(BaseModel):
    rows: list[LocationImportRow] = Field(min_length=1, max_length=200)


@app.post("/api/login")
def login(body: LoginBody, request: Request):
    key = body.username.strip().lower()
    try:
        login_throttle_check(key)
    except HTTPException:
        # No username in the log: a user can type the password into that field by mistake.
        event(logging.WARNING, "login.throttled")
        raise
    with engine.begin() as c:
        # Lock the user row so sign-in serializes with admin disable/enable on PostgreSQL:
        # either this login commits first and disable deletes its fresh session, or disable
        # commits first and the marker check below rejects the sign-in. Without the lock a
        # login racing in the disable window could bank a session that revives on re-enable.
        lock_sql = " FOR UPDATE" if engine.dialect.name != "sqlite" else ""
        row = (
            c.execute(text(f"SELECT * FROM demo_users WHERE id=:id{lock_sql}"), {"id": body.username})
            .mappings()
            .first()
        )
        if not row or not hmac.compare_digest(password_hash(body.password, row["salt"]), row["password"]):
            login_throttle_record(key)
            event(logging.WARNING, "login.failed")
            raise HTTPException(401, "Invalid user ID or password")
        if c.execute(text("SELECT 1 FROM demo_disabled_users WHERE user_id=:id"), {"id": row["id"]}).first():
            # The password was correct, so the ID is a real account and safe to log.
            request.state.user_id = row["id"]
            request.state.role = row["role"]
            event(logging.WARNING, "login.disabled", user_id=row["id"], role=row["role"])
            raise HTTPException(403, "This account has been disabled. Ask an admin to re-enable it.")
        if row["role"] != "owner":
            company_active = c.execute(
                text("SELECT active FROM demo_companies WHERE id=:id"), {"id": row["company_id"]}
            ).scalar()
            if not company_active:
                raise HTTPException(403, "This company account is paused. Contact the owner.")
        login_throttle_clear(key)
        c.execute(text("DELETE FROM demo_sessions WHERE expires<:now"), {"now": utcnow().isoformat()})
        token = secrets.token_urlsafe(32)
        c.execute(
            text("INSERT INTO demo_sessions VALUES (:token,:user,:expires)"),
            {"token": token_digest(token), "user": row["id"], "expires": (utcnow() + timedelta(hours=10)).isoformat()},
        )
        event(logging.INFO, "login.ok", user_id=row["id"], role=row["role"])
        return {
            "token": token,
            "user": {"id": row["id"], "name": row["name"], "role": row["role"], "company_id": row["company_id"]},
        }


@app.post("/api/logout")
def logout(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if credentials:
        with engine.begin() as c:
            c.execute(
                text("DELETE FROM demo_sessions WHERE token=:token"), {"token": token_digest(credentials.credentials)}
            )
    return {"status": "signed out"}


def session_user(request: Request, credentials: HTTPAuthorizationCredentials | None):
    """Resolve the signed-in account from the session token. No company rules here."""
    if not credentials:
        raise HTTPException(401, "Sign in required")
    with engine.connect() as c:
        row = (
            c.execute(
                text(
                    "SELECT u.id,u.name,u.role,u.company_id,s.expires,d.user_id AS disabled,k.active AS company_active "
                    "FROM demo_sessions s JOIN demo_users u ON u.id=s.user_id "
                    "LEFT JOIN demo_disabled_users d ON d.user_id=u.id "
                    "LEFT JOIN demo_companies k ON k.id=u.company_id WHERE s.token=:token"
                ),
                {"token": token_digest(credentials.credentials)},
            )
            .mappings()
            .first()
        )
    if not row or datetime.fromisoformat(row["expires"]) < utcnow():
        raise HTTPException(401, "Session expired")
    # For the request log line: the user ID and role only, not the name.
    request.state.user_id = row["id"]
    request.state.role = row["role"]
    if row["disabled"] is not None:
        raise HTTPException(403, "This account has been disabled. Ask an admin to re-enable it.")
    if row["role"] != "owner" and not row["company_active"]:
        # Fails closed: a user with no company, or a paused company, reads and writes nothing.
        raise HTTPException(403, "This company account is paused. Contact the owner.")
    return dict(row)


def current_user(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    """The signed-in user for company routes. Every company route runs with one company.

    An admin or supervisor always works inside their own company. The owner works inside the
    one company named in the X-Company-Id header, with admin rights there and nowhere else.
    """
    row = session_user(request, credentials)
    row["is_owner"] = False
    if row["role"] == "owner":
        company_id = request.headers.get("X-Company-Id", "").strip()
        if not company_id:
            raise HTTPException(400, "Select a company first")
        with engine.connect() as c:
            company = (
                c.execute(text("SELECT id,name FROM demo_companies WHERE id=:id"), {"id": company_id})
                .mappings()
                .first()
            )
        if not company:
            raise HTTPException(404, "Company not found")
        row.update(role="admin", is_owner=True, company_id=company["id"])
    return row


def owner_user(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    """The signed-in owner for platform routes. Nobody else passes, whatever the request says."""
    row = session_user(request, credentials)
    if row["role"] != "owner":
        raise HTTPException(403, "Owner required")
    return row


def audit(c, user, action: str, details: dict, company_id: str | None = None) -> None:
    audit_id = secrets.token_hex(16)
    scope = company_id or user.get("company_id") or "platform"
    if user.get("is_owner"):
        details = {**details, "by_owner": True}
    c.execute(
        text("INSERT INTO demo_audit VALUES (:id,:at,:user,:action,:details)"),
        {
            "id": audit_id,
            "at": utcnow().isoformat(),
            "user": user["id"],
            "action": action,
            "details": json.dumps(details),
        },
    )
    c.execute(
        text("INSERT INTO demo_audit_scope (audit_id,company_id) VALUES (:id,:company)"),
        {"id": audit_id, "company": scope},
    )


app.include_router(demo_reminders.build_router(current_user, audit))
app.include_router(demo_import.build_router(current_user))
app.include_router(demo_billing.build_router(current_user, audit))
app.include_router(demo_siterules.build_router(current_user, audit))
demo_reminders.start_scheduler()


# Disabled employees stay listed under their branch, so location payloads also carry the
# disabled headcount: labels can say "0 active employees · 3 disabled" instead of a bare
# count that contradicts the greyed rows shown below it.
DISABLED_COUNT_SQL = "(SELECT COUNT(*) FROM demo_employees e WHERE e.location_id=l.id AND e.active=0) AS disabled_count"


def attach_shifts(c, rows: list[dict]) -> list[dict]:
    """Add each location's active shift windows (ordered by position) to location rows."""
    if not rows:
        return rows
    shifts: dict[str, list] = {}
    for s in c.execute(
        text(
            "SELECT id,location_id,label,shift_start,shift_end FROM demo_location_shifts "
            "WHERE location_id IN :ids AND active=1 ORDER BY location_id,position"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": [r["id"] for r in rows]},
    ).mappings():
        shifts.setdefault(s["location_id"], []).append(
            {"id": s["id"], "label": s["label"], "shift_start": s["shift_start"], "shift_end": s["shift_end"]}
        )
    return [{**r, "shifts": with_names(shifts.get(r["id"], []))} for r in rows]


def active_shifts(c, location_id: str) -> list[dict]:
    """The active shifts of one site, in position order: id, label, shift_start, shift_end, name."""
    return with_names(
        [
            dict(r)
            for r in c.execute(
                text(
                    "SELECT id,label,shift_start,shift_end FROM demo_location_shifts "
                    "WHERE location_id=:id AND active=1 ORDER BY position"
                ),
                {"id": location_id},
            ).mappings()
        ]
    )


def fill_record_shift_label(row: dict) -> dict:
    """A record's shift copy with no label (an old record) gets the suggested name of its start time."""
    if row.get("shift_id"):
        row["shift_label"] = shift_name(row.get("shift_label"), row.get("shift_start"))
    return row


SHIFT_NOT_AT_SITE = "This shift is not at this site."


def require_site_shift(c, user: dict, location_id: str | None, shift_id: str) -> None:
    """400 unless shift_id is an active shift of the site.

    Locks the site row first (FOR UPDATE on PostgreSQL), as PUT /shifts does, so a shift
    cannot be retired between this check and the write of the usual shift.
    """
    if location_id:
        require_location_access(c, user, location_id, lock=True)
    if (
        not location_id
        or not c.execute(
            text("SELECT 1 FROM demo_location_shifts WHERE id=:id AND location_id=:location AND active=1"),
            {"id": shift_id, "location": location_id},
        ).first()
    ):
        raise HTTPException(400, SHIFT_NOT_AT_SITE)


def usual_shift_enabled(c, company_id: str) -> bool:
    return bool(
        c.execute(text("SELECT usual_shift_enabled FROM demo_companies WHERE id=:id"), {"id": company_id}).scalar()
    )


def attendance_rules_of(c, company_id: str) -> dict:
    """The attendance rules of one company: usual shift and the two buffers (minutes)."""
    row = (
        c.execute(
            text(
                "SELECT usual_shift_enabled,checkin_buffer_minutes,checkout_buffer_minutes "
                "FROM demo_companies WHERE id=:id"
            ),
            {"id": company_id},
        )
        .mappings()
        .first()
    )
    if not row:
        return {"usual_shift_enabled": False, "checkin_buffer_minutes": 60, "checkout_buffer_minutes": 0}
    return {
        "usual_shift_enabled": bool(row["usual_shift_enabled"]),
        "checkin_buffer_minutes": int(row["checkin_buffer_minutes"]),
        "checkout_buffer_minutes": int(row["checkout_buffer_minutes"]),
    }


def utc_iso(value: datetime) -> str:
    """A time in the stored format of check_in and check_out (UTC ISO)."""
    return value.astimezone(timezone.utc).isoformat()


def billing_of(shift_start: str, shift_end: str, check_in: str, check_out: str | None, buffer_minutes: int) -> dict:
    """Arrival and billed times of one record with a shift, from its stored times."""
    at = as_local(check_in, LOCAL_TZ)
    start, end = instance_of(shift_start, shift_end, at, buffer_minutes)
    return billing_in_instance(start, end, check_in, check_out, buffer_minutes)


def billing_in_instance(start: datetime, end: datetime, check_in: str, check_out: str | None, buffer_minutes: int):
    """Arrival and billed times of one record for a known shift instance."""
    at = as_local(check_in, LOCAL_TZ)
    state, billed_in = arrival(start, end, at, buffer_minutes)
    billed_out = billed_check_out(end, as_local(check_out, LOCAL_TZ)) if check_out else None
    return {
        "arrival": state,
        "billed_check_in": check_in if billed_in == at else utc_iso(billed_in),
        "billed_check_out": None if billed_out is None else utc_iso(billed_out),
    }


# The shift copy of an attendance record lives in a side table (see demo_db._ensure_shift_links).
SHIFT_JOIN = " LEFT JOIN demo_attendance_shifts sh ON sh.attendance_id=a.id "
SHIFT_COLUMNS = (
    "sh.shift_id,sh.shift_label,sh.shift_start,sh.shift_end,sh.arrival,sh.billed_check_in,sh.billed_check_out"
)
NO_SHIFT = {
    "shift_id": None,
    "shift_label": None,
    "shift_start": None,
    "shift_end": None,
    "arrival": None,
    "billed_check_in": None,
    "billed_check_out": None,
}


def location_rows(user):
    with engine.connect() as c:
        if user["role"] == "admin":
            return attach_shifts(
                c,
                [
                    dict(r)
                    for r in c.execute(
                        text(
                            "SELECT l.*, "
                            + DISABLED_COUNT_SQL
                            + " FROM demo_locations l WHERE l.company_id=:company ORDER BY l.active DESC, l.name"
                        ),
                        {"company": user["company_id"]},
                    ).mappings()
                ],
            )
        return attach_shifts(
            c,
            [
                dict(r)
                for r in c.execute(
                    text(
                        "SELECT l.*, "
                        + DISABLED_COUNT_SQL
                        + " FROM demo_locations l JOIN demo_user_locations a ON a.location_id=l.id WHERE a.user_id=:user AND l.company_id=:company ORDER BY l.active DESC, l.name"
                    ),
                    {"user": user["id"], "company": user["company_id"]},
                ).mappings()
            ],
        )


def insert_shift_row(c, location_id: str, row: ShiftBody, position: int) -> str:
    """Store one new shift window of a branch. Returns its new ID."""
    shift_id = f"{location_id}-shift-{position + 1}-{secrets.token_hex(3)}"
    c.execute(
        text(
            "INSERT INTO demo_location_shifts (id,location_id,label,shift_start,shift_end,position,active) "
            "VALUES (:id,:location,:label,:start,:end,:position,1)"
        ),
        {
            "id": shift_id,
            "location": location_id,
            "label": row.label,
            "start": row.shift_start,
            "end": row.shift_end,
            "position": position,
        },
    )
    return shift_id


def insert_shift_rows(c, location_id: str, rows: list[ShiftBody]) -> None:
    """Store one branch's shift windows in display order."""
    for position, row in enumerate(rows):
        insert_shift_row(c, location_id, row, position)


def sync_legacy_shift_pair(c, location_id: str, rows: list[ShiftBody]) -> None:
    """Mirror the first window into the legacy shift columns so older readers stay sane."""
    first = rows[0] if rows else None
    c.execute(
        text("UPDATE demo_locations SET shift_start=:start, shift_end=:end WHERE id=:id"),
        {"start": first.shift_start if first else None, "end": first.shift_end if first else None, "id": location_id},
    )


def scoped_sql(user: dict, column: str) -> str:
    """Limit a location column to the user's company, then to the supervisor's assigned sites."""
    if user["role"] == "admin":
        return f"{column} IN (SELECT id FROM demo_locations WHERE company_id=:__company)"
    return (
        f"{column} IN (SELECT g.location_id FROM demo_user_locations g "
        "JOIN demo_locations gl ON gl.id=g.location_id "
        "WHERE g.user_id=:__scope_user AND gl.company_id=:__company)"
    )


def scope_params(user: dict) -> dict:
    if user["role"] == "admin":
        return {"__company": user["company_id"]}
    return {"__scope_user": user["id"], "__company": user["company_id"]}


def employee_scope_sql(user: dict, prefix: str = "") -> str:
    """Employees of the user's company. Supervisors also see only employees at assigned sites."""
    base = f"{prefix}company_id=:__company"
    if user["role"] == "admin":
        return base
    return base + " AND " + scoped_sql(user, f"{prefix}location_id")


def row_lock() -> str:
    """Dialect-safe row-lock suffix: serializes check-in against admin removals on PostgreSQL."""
    return " FOR UPDATE" if engine.dialect.name != "sqlite" else ""


def require_location_access(c, user: dict, location_id: str, lock: bool = False):
    row = (
        c.execute(
            text("SELECT * FROM demo_locations WHERE id=:id AND company_id=:company" + (row_lock() if lock else "")),
            {"id": location_id, "company": user["company_id"]},
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "Location not found")
    if (
        user["role"] != "admin"
        and not c.execute(
            text("SELECT 1 FROM demo_user_locations WHERE user_id=:user AND location_id=:location"),
            {"user": user["id"], "location": location_id},
        ).first()
    ):
        raise HTTPException(403, "No access to this location")
    return row


def require_role_write(user: dict, role: str) -> None:
    if user["role"] != "admin" and role == "Supervisor":
        raise HTTPException(403, "Only admins can create or import supervisors")


def worked_hours(check_in: str | None, check_out: str | None) -> float | None:
    if not check_in or not check_out:
        return None
    start = datetime.fromisoformat(check_in)
    end = datetime.fromisoformat(check_out)
    if end <= start:
        return None
    return round((end - start).total_seconds() / 3600, 2)


def attendance_summary(c, location_id: str, day: date) -> dict:
    rows = (
        c.execute(
            text(
                "SELECT status,COUNT(DISTINCT employee_id) count FROM demo_attendance a WHERE location_id=:location AND day=:day AND status IN ('checked_in','completed') AND (status='checked_in' OR NOT EXISTS (SELECT 1 FROM demo_attendance o WHERE o.employee_id=a.employee_id AND o.location_id=a.location_id AND o.day=a.day AND o.status='checked_in')) GROUP BY status"
            ),
            {"location": location_id, "day": day.isoformat()},
        )
        .mappings()
        .all()
    )
    counts = {"checked_in": 0, "completed": 0}
    counts.update({r["status"]: r["count"] for r in rows})
    # "Not in" counts only assigned employees with no actual attendance at THIS location
    # today (no row, or an explicit not_in row); ad-hoc workers from other sites add to
    # checked/completed without reducing it.
    not_in = (
        c.execute(
            text(
                "SELECT COUNT(*) FROM demo_employees e WHERE e.active=1 AND e.location_id=:location "
                "AND NOT EXISTS (SELECT 1 FROM demo_attendance a WHERE a.employee_id=e.id AND a.day=:day "
                "AND a.location_id=:location AND a.status IN ('checked_in','completed'))"
            ),
            {"location": location_id, "day": day.isoformat()},
        ).scalar()
        or 0
    )
    return {**counts, "not_in": not_in}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "data_notice": "Fictional sample data only",
        "database": DB_KIND,
        # The sign-in screen shows the demo accounts only in demo mode.
        "demo_mode": DEMO_MODE,
    }


@app.get("/api/locations")
def locations(user=Depends(current_user)):
    return location_rows(user)


@app.get("/api/employee-lookup")
def employee_lookup(employee_id: str, user=Depends(current_user)):
    # Resolve an EMP ID or name so an employee can check in/out at the site the
    # signed-in supervisor manages, including ad-hoc shifts away from their home
    # site. Returns the minimum needed to confirm the person; deliberately no
    # phone or other private fields. A name matching several people returns a
    # short pick list instead of guessing.
    with engine.connect() as c:
        emp = (
            c.execute(
                text(
                    "SELECT e.id,e.name,e.role,e.location_id,e.active,l.name location_name "
                    "FROM demo_employees e LEFT JOIN demo_locations l ON l.id=e.location_id "
                    "WHERE e.id=:id AND e.company_id=:company"
                ),
                {"id": employee_id.strip(), "company": user["company_id"]},
            )
            .mappings()
            .first()
        )
        if emp:
            return dict(emp)
        matches = [
            dict(r)
            for r in c.execute(
                text(
                    "SELECT e.id,e.name,e.role,e.location_id,e.active,l.name location_name "
                    "FROM demo_employees e LEFT JOIN demo_locations l ON l.id=e.location_id "
                    "WHERE lower(e.name) LIKE :q AND e.company_id=:company ORDER BY e.active DESC, e.name LIMIT 8"
                ),
                {"q": f"%{employee_id.strip().lower()}%", "company": user["company_id"]},
            ).mappings()
        ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        return {"matches": matches}
    raise HTTPException(404, "No employee matches that name or EMP ID")


@app.get("/api/employees")
def employees(location_id: str | None = None, q: str = "", user=Depends(current_user)):
    # Disabled employees stay visible (greyed out in the app) so both roles can see them
    # and their history. Unassigned employees stay in the directory so admins can place them.
    sql = "SELECT * FROM demo_employees WHERE " + employee_scope_sql(user)
    params = scope_params(user)
    with engine.connect() as c:
        if location_id:
            require_location_access(c, user, location_id)
            sql += " AND location_id=:location"
            params["location"] = location_id
        sql = add_name_search(sql, params, "name", "id", q)
        sql += " ORDER BY active DESC, name"
        return [dict(r) for r in c.execute(text(sql), params).mappings()]


def reject_duplicate_import_ids(ids, kind):
    """Reject an import file that repeats an explicit ID, naming the duplicates."""
    explicit = [value for value in ids if value]
    duplicates = sorted({value for value in explicit if explicit.count(value) > 1})
    if duplicates:
        raise HTTPException(400, f"Duplicate {kind} IDs in import: " + ", ".join(duplicates))


def insert_employee_row(c, employee_id, name, phone, role, location_id, company_id, default_shift_id=None):
    """Create an active employee and count them against their location, when assigned."""
    c.execute(
        text(
            "INSERT INTO demo_employees (id,name,phone,role,location_id,active,company_id,default_shift_id) "
            "VALUES (:id,:name,:phone,:role,:location,1,:company,:shift)"
        ),
        {
            "id": employee_id,
            "name": name,
            "phone": phone,
            "role": role,
            "location": location_id,
            "company": company_id,
            "shift": default_shift_id,
        },
    )
    if location_id:
        c.execute(text("UPDATE demo_locations SET assigned_count=assigned_count+1 WHERE id=:id"), {"id": location_id})


def update_employee_row(c, employee_id, name, phone, role, location_id, company_id):
    """Update details and placement. The active flag never changes here: re-enabling a
    disabled employee goes through the guarded Enable flow, not a file import."""
    c.execute(
        text(
            "UPDATE demo_employees SET name=:name,phone=:phone,role=:role,location_id=:location "
            "WHERE id=:id AND company_id=:company"
        ),
        {"id": employee_id, "name": name, "phone": phone, "role": role, "location": location_id, "company": company_id},
    )


def phone_digits(phone: str) -> str:
    return re.sub(r"\D", "", phone)


def duplicate_active_phone(c, phone: str, company_id: str, exclude_id: str | None = None) -> str | None:
    """Shared phones are legitimate (family or office phones), so a repeat warns instead of
    blocking: two ACTIVE records with one phone are often a duplicate that can pay one person
    twice, and the warning sends the admin to check."""
    digits = phone_digits(phone)[-10:]
    if len(digits) < 7:
        return None
    for row in c.execute(
        text("SELECT id,name,phone FROM demo_employees WHERE active=1 AND company_id=:company"),
        {"company": company_id},
    ).mappings():
        if row["id"] != exclude_id and phone_digits(row["phone"])[-10:] == digits:
            return (
                f"{row['name']} ({row['id']}) already has this phone number. Check that this is not a duplicate record."
            )
    return None


def require_active_location(c, user: dict, location_id: str):
    """Location access plus an active check: nobody adds people to a disabled branch."""
    location = require_location_access(c, user, location_id)
    if not location["active"]:
        raise HTTPException(409, f"Location {location_id} is disabled. Enable it first.")
    return location


def add_name_search(sql, params, name_col, id_col, query):
    """Append the shared case-insensitive name/ID search clause."""
    if query:
        sql += f" AND (lower({name_col}) LIKE :q OR lower({id_col}) LIKE :q)"
        params["q"] = f"%{query.lower()}%"
    return sql


def new_employee_id(c) -> str:
    """Random unique employee ID; avoids the count-based allocation race."""
    for _ in range(25):
        candidate = f"EMP{secrets.randbelow(9000) + 1000}"
        if not c.execute(text("SELECT 1 FROM demo_employees WHERE id=:id"), {"id": candidate}).first():
            return candidate
    raise HTTPException(500, "Could not allocate an employee ID")


@app.post("/api/employees")
def add_employee(body: EmployeeCreateBody, user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    require_role_write(user, body.role)
    with engine.begin() as c:
        if body.location_id:
            require_active_location(c, user, body.location_id)
        if body.default_shift_id:
            require_site_shift(c, user, body.location_id, body.default_shift_id)
        warning = duplicate_active_phone(c, body.phone, user["company_id"])
        employee_id = new_employee_id(c)
        insert_employee_row(
            c,
            employee_id,
            body.name,
            body.phone,
            body.role,
            body.location_id,
            user["company_id"],
            body.default_shift_id,
        )
        audit(
            c,
            user,
            "employee.create",
            {"employee_id": employee_id, "location_id": body.location_id, "default_shift_id": body.default_shift_id},
        )
        return {
            "id": employee_id,
            "name": body.name,
            "phone": body.phone,
            "role": body.role,
            "location_id": body.location_id,
            "default_shift_id": body.default_shift_id,
            "warning": warning,
        }


@app.delete("/api/employees/{employee_id}")
def disable_employee(employee_id: str, user=Depends(current_user)):
    """Admin disable. The record stays (active=0), visible greyed out, and history is kept."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        row = (
            c.execute(
                text("SELECT * FROM demo_employees WHERE id=:id AND active=1 AND company_id=:company" + row_lock()),
                {"id": employee_id, "company": user["company_id"]},
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "Employee not found")
        open_checkins = (
            c.execute(
                text("SELECT COUNT(*) FROM demo_attendance WHERE employee_id=:id AND status='checked_in'"),
                {"id": employee_id},
            ).scalar()
            or 0
        )
        if open_checkins:
            raise HTTPException(
                409,
                "Cannot disable this guard yet: the guard is still checked in. "
                "Record the check-out first, then disable the guard. Attendance history is kept either way.",
            )
        c.execute(text("UPDATE demo_employees SET active=0 WHERE id=:id"), {"id": employee_id})
        if row["location_id"]:
            c.execute(
                text(
                    "UPDATE demo_locations SET assigned_count=CASE WHEN assigned_count>0 THEN assigned_count-1 ELSE 0 END WHERE id=:id"
                ),
                {"id": row["location_id"]},
            )
        audit(c, user, "employee.disable", {"employee_id": employee_id, "location_id": row["location_id"]})
    return {"id": employee_id, "status": "disabled"}


@app.post("/api/employees/{employee_id}/enable")
def enable_employee(employee_id: str, user=Depends(current_user)):
    """Admin re-enable of a disabled employee. Their location must be active first."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        row = (
            c.execute(
                text("SELECT * FROM demo_employees WHERE id=:id AND active=0 AND company_id=:company" + row_lock()),
                {"id": employee_id, "company": user["company_id"]},
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "Disabled employee not found")
        if row["location_id"]:
            location_active = c.execute(
                text("SELECT active FROM demo_locations WHERE id=:id"), {"id": row["location_id"]}
            ).scalar()
            if not location_active:
                raise HTTPException(409, "Enable their location first, then enable this employee.")
        c.execute(text("UPDATE demo_employees SET active=1 WHERE id=:id"), {"id": employee_id})
        if row["location_id"]:
            c.execute(
                text("UPDATE demo_locations SET assigned_count=assigned_count+1 WHERE id=:id"),
                {"id": row["location_id"]},
            )
        audit(c, user, "employee.enable", {"employee_id": employee_id, "location_id": row["location_id"]})
    return {"id": employee_id, "status": "active"}


@app.patch("/api/employees/{employee_id}")
def edit_employee(employee_id: str, body: EmployeeEditBody, user=Depends(current_user)):
    """Admin edit of an active guard: name, phone and site. A site change is a transfer: the
    history stays at the old site, and the headcount of both sites changes."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        row = (
            c.execute(
                text("SELECT * FROM demo_employees WHERE id=:id AND company_id=:company" + row_lock()),
                {"id": employee_id, "company": user["company_id"]},
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "Guard not found")
        if not row["active"]:
            raise HTTPException(409, "Enable this guard first, then edit.")
        old_location = row["location_id"]
        moved = old_location != body.location_id
        if moved:
            if body.location_id:
                require_active_location(c, user, body.location_id)
            open_checkins = (
                c.execute(
                    text("SELECT COUNT(*) FROM demo_attendance WHERE employee_id=:id AND status='checked_in'"),
                    {"id": employee_id},
                ).scalar()
                or 0
            )
            if open_checkins:
                raise HTTPException(409, "This guard is checked in. Record their check-out first, then move the guard.")
        if "default_shift_id" in body.model_fields_set:
            default_shift = body.default_shift_id
            if default_shift:
                require_site_shift(c, user, body.location_id, default_shift)
        else:
            # A change of site without a new usual shift clears it: a shift belongs to one site.
            default_shift = None if moved else row["default_shift_id"]
        warning = duplicate_active_phone(c, body.phone, user["company_id"], exclude_id=employee_id)
        update_employee_row(c, employee_id, body.name, body.phone, row["role"], body.location_id, user["company_id"])
        c.execute(
            text("UPDATE demo_employees SET default_shift_id=:shift WHERE id=:id"),
            {"shift": default_shift, "id": employee_id},
        )
        if moved:
            if old_location:
                c.execute(
                    text(
                        "UPDATE demo_locations SET assigned_count=CASE WHEN assigned_count>0 "
                        "THEN assigned_count-1 ELSE 0 END WHERE id=:id"
                    ),
                    {"id": old_location},
                )
            if body.location_id:
                c.execute(
                    text("UPDATE demo_locations SET assigned_count=assigned_count+1 WHERE id=:id"),
                    {"id": body.location_id},
                )
            audit(
                c, user, "employee.transfer", {"employee_id": employee_id, "from": old_location, "to": body.location_id}
            )
        fields = [f for f in ("name", "phone") if row[f] != getattr(body, f)]
        if row["default_shift_id"] != default_shift:
            fields.append("default_shift_id")
        if fields:
            audit(c, user, "employee.update", {"employee_id": employee_id, "fields": fields})
    return {
        "id": employee_id,
        "name": body.name,
        "phone": body.phone,
        "role": row["role"],
        "location_id": body.location_id,
        "default_shift_id": default_shift,
        "active": 1,
        "warning": warning,
    }


@app.post("/api/employees/import")
def import_employees(body: EmployeeImportBody, user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    reject_duplicate_import_ids([row.id for row in body.rows], "employee")
    created = updated = 0
    warnings = []
    with engine.begin() as c:
        for row in body.rows:
            require_role_write(user, row.role)
            if row.location_id:
                require_active_location(c, user, row.location_id)
            employee_id = row.id or new_employee_id(c)
            existing = (
                c.execute(text("SELECT * FROM demo_employees WHERE id=:id"), {"id": employee_id}).mappings().first()
            )
            if existing and existing["company_id"] != user["company_id"]:
                # Same message whether the ID is free or not for the caller's own data: no detail about other companies.
                raise HTTPException(409, f"Employee ID {employee_id} cannot be used. Choose another ID.")
            if existing:
                if existing["location_id"]:
                    require_location_access(c, user, existing["location_id"])
                warning = duplicate_active_phone(c, row.phone, user["company_id"], exclude_id=employee_id)
                if warning:
                    warnings.append(f"{employee_id}: {warning}")
                old_location = existing["location_id"]
                update_employee_row(c, employee_id, row.name, row.phone, row.role, row.location_id, user["company_id"])
                if old_location != row.location_id:
                    # A usual shift belongs to one site, so a move clears it.
                    c.execute(text("UPDATE demo_employees SET default_shift_id=NULL WHERE id=:id"), {"id": employee_id})
                    audit(
                        c,
                        user,
                        "employee.transfer",
                        {"employee_id": employee_id, "from": old_location, "to": row.location_id},
                    )
                updated += 1
            else:
                warning = duplicate_active_phone(c, row.phone, user["company_id"])
                if warning:
                    warnings.append(f"{employee_id}: {warning}")
                insert_employee_row(c, employee_id, row.name, row.phone, row.role, row.location_id, user["company_id"])
                created += 1
        # assigned_count is a live headcount. Rebuild it from the real rows after each import,
        # so transfers and disables can never drift the numbers shown on the screens.
        c.execute(
            text(
                "UPDATE demo_locations SET assigned_count="
                "(SELECT COUNT(*) FROM demo_employees WHERE location_id=demo_locations.id AND active=1) "
                "WHERE company_id=:company"
            ),
            {"company": user["company_id"]},
        )
        audit(c, user, "employee.import", {"created": created, "updated": updated})
    return {"created": created, "updated": updated, "warnings": warnings}


@app.get("/api/attendance")
def attendance(
    location_id: str,
    day: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    q: str = "",
    status: str = "",
    by_shift: bool = False,
    user=Depends(current_user),
):
    selected_day = day or local_today().isoformat()
    try:
        parsed_day = date.fromisoformat(selected_day)
    except ValueError:
        raise HTTPException(400, "Invalid day") from None
    # by_shift=1 (React app): one row for each attendance record of the day (a guard with two
    # shifts has two rows). Default (old app): one row for each guard, the latest record only.
    # Both modes add one row for each active guard of the site with no record that day.
    latest_only = (
        ""
        if by_shift
        else """
        AND a.id=(SELECT latest.id FROM demo_attendance latest WHERE latest.employee_id=e.id
          AND latest.day=:day AND latest.location_id=:location
          ORDER BY latest.check_in DESC,latest.id DESC LIMIT 1)"""
    )
    sql = (
        """
      SELECT a.id,e.id employee_id,e.name,e.phone,e.role,e.location_id,e.default_shift_id,
             COALESCE(a.status,'not_in') status,a.check_in,a.check_out,
             COALESCE(a.source,'not recorded') source,"""
        + SHIFT_COLUMNS
        + """
      FROM demo_employees e
      LEFT JOIN demo_attendance a ON a.employee_id=e.id AND a.day=:day AND a.location_id=:location"""
        + latest_only
        + SHIFT_JOIN
        + """
      WHERE e.active=1 AND e.location_id=:location AND e.company_id=:company
    """
    )
    params = {"location": location_id, "day": selected_day, "company": user["company_id"]}
    sql = add_name_search(sql, params, "e.name", "e.id", q)
    if status:
        sql += " AND COALESCE(a.status,'not_in')=:status"
        params["status"] = status
    sql += " ORDER BY e.name,a.check_in,a.id"
    with engine.connect() as c:
        require_location_access(c, user, location_id)
        rows = [fill_record_shift_label(dict(r)) for r in c.execute(text(sql), params).mappings()]
        # Employees working an ad-hoc shift here whose home site is elsewhere (or unset)
        # would otherwise be invisible on this location's list.
        adhoc_sql = (
            """
          SELECT a.id,e.id employee_id,e.name,e.phone,e.role,e.location_id,e.default_shift_id,
                 a.status,a.check_in,a.check_out,COALESCE(a.source,'not recorded') source,"""
            + SHIFT_COLUMNS
            + """
          FROM demo_attendance a JOIN demo_employees e ON e.id=a.employee_id AND e.company_id=:company"""
            + SHIFT_JOIN
            + """
          WHERE a.day=:day AND a.location_id=:location
            AND (e.location_id IS NULL OR e.location_id<>:location)
        """
            + latest_only
        )
        adhoc_params = {"location": location_id, "day": selected_day, "company": user["company_id"]}
        adhoc_sql = add_name_search(adhoc_sql, adhoc_params, "e.name", "e.id", q)
        if status:
            adhoc_sql += " AND a.status=:status"
            adhoc_params["status"] = status
        adhoc_sql += " ORDER BY e.name,a.check_in,a.id"
        rows += [
            fill_record_shift_label(dict(r)) | {"adhoc": True}
            for r in c.execute(text(adhoc_sql), adhoc_params).mappings()
        ]
        summary = attendance_summary(c, location_id, parsed_day)
        stale_open = []
        if parsed_day == local_today():
            # Check-ins left open from earlier days: they need a check-out, not a new record.
            stale_open = [
                dict(r)
                for r in c.execute(
                    text(
                        "SELECT a.day,e.id employee_id,e.name,a.check_in,a.location_id "
                        "FROM demo_attendance a JOIN demo_employees e ON e.id=a.employee_id "
                        "WHERE a.location_id=:location AND a.status='checked_in' AND a.day<:day ORDER BY a.day,e.name"
                    ),
                    {"location": location_id, "day": selected_day},
                ).mappings()
            ]
        shifts = active_shifts(c, location_id)
        rules = attendance_rules_of(c, user["company_id"])
        missed = missed_checkouts(c, location_id, checkin_now())
        if user["role"] == "admin":  # the real times show to admins only
            actual = demo_siterules.actuals_for(c, [r["id"] for r in rows if r.get("id")])
            for r in rows:
                r.update(actual.get(r.get("id"), {}))
    return {
        "missed_checkouts": missed,
        "day": selected_day,
        "summary": summary,
        "rows": rows,
        "stale_open": stale_open,
        "shifts": shifts,
        **rules,
    }


def checkin_now() -> datetime:
    """The check-in time. A separate function, so a test can set the clock of a check-in."""
    return utcnow()


@app.post("/api/attendance/checkin")
def check_in(body: CheckBody, user=Depends(current_user)):
    now = checkin_now()
    today = now.astimezone(LOCAL_TZ).date().isoformat()
    stamp = now.isoformat()
    with engine.begin() as c:
        emp = (
            c.execute(
                text("SELECT * FROM demo_employees WHERE id=:id AND company_id=:company" + row_lock()),
                {"id": body.employee_id, "company": user["company_id"]},
            )
            .mappings()
            .first()
        )
        if not emp:
            raise HTTPException(404, "Employee not found")
        if not emp["active"]:
            raise HTTPException(
                409, "This employee is disabled. An admin can enable them again in the Employees screen."
            )
        location = require_location_access(c, user, body.location_id, lock=True)
        # Pre-assignment is a default, not a restriction: any active employee may take an
        # ad-hoc shift at a site the signed-in supervisor manages, even when their home
        # assignment is another site or not set. The attendance row records the site
        # actually worked; the home assignment stays untouched and is kept in the audit.
        adhoc = emp["location_id"] != body.location_id
        if not location["active"]:
            raise HTTPException(409, "This location is disabled. An admin can enable it again in the Locations screen.")
        # The employee row lock serializes all locations on PostgreSQL. SQLite
        # serializes writes. Check the global open shift before checking today's history.
        open_row = (
            c.execute(
                text("SELECT day FROM demo_attendance WHERE employee_id=:employee AND status='checked_in'"),
                {"employee": body.employee_id},
            )
            .mappings()
            .first()
        )
        if open_row:
            raise HTTPException(
                409, f"Still checked in from {open_row['day']}. Record that check-out first, then check in again."
            )
        # Strict rule: no new check-in at a site while a guard of an earlier shift has not checked out.
        late_out = missed_checkouts(c, body.location_id, now)
        if late_out:
            names = ", ".join(m["name"] for m in late_out[:3]) + (" and others" if len(late_out) > 3 else "")
            raise HTTPException(
                409,
                f"Check-out is missing for an earlier shift: {names}. Check them out first, then check in.",
            )
        # The running shift of the site. A site with no shifts records no shift, as before.
        rules = attendance_rules_of(c, user["company_id"])
        usual = emp["default_shift_id"] if rules["usual_shift_enabled"] else None
        buffer_in = rules["checkin_buffer_minutes"]
        picked = pick_shift(active_shifts(c, body.location_id), now.astimezone(LOCAL_TZ), usual, buffer_in)
        shift = picked[0] if picked else None
        site_cfg = demo_siterules.site_rules(c, body.location_id)
        real_now = now
        if picked and site_cfg["reset_defaults"]:
            now = demo_siterules.snapped_check_in(now, picked[1], picked[2], site_cfg, buffer_in)
            stamp = now.isoformat()
        if picked and same_shift_instance(c, body.employee_id, shift["id"], picked[1]):
            raise HTTPException(409, "Already checked in to this shift today.")
        prior_shifts = c.execute(
            text(
                "SELECT COUNT(*) FROM demo_attendance WHERE employee_id=:employee AND (day=:day OR check_out>=:midnight) AND status='completed'"
            ),
            {"employee": body.employee_id, "day": today, "midnight": ist_stamp(today, "00:00")},
        ).scalar()
        if prior_shifts and os.environ.get("ALLOW_SEQUENTIAL_SHIFTS", "true").lower() != "true":
            raise HTTPException(409, "Additional shifts are temporarily paused. Contact your admin.")
        if prior_shifts and not body.confirm_second_shift:
            return {
                "requires_confirmation": True,
                "prior_shifts": prior_shifts,
                "employee_id": body.employee_id,
                "name": emp["name"],
            }
        # A not_in placeholder is not a worked shift. Reuse it, but never replace history.
        waiting = c.execute(
            text(
                "SELECT id FROM demo_attendance WHERE employee_id=:employee AND location_id=:location "
                "AND day=:day AND status='not_in'"
            ),
            {"employee": body.employee_id, "location": body.location_id, "day": today},
        ).scalar()
        if waiting:
            record_id = waiting
            c.execute(
                text(
                    "UPDATE demo_attendance SET status='checked_in',check_in=:cin,check_out=NULL,source='live demo' WHERE id=:id"
                ),
                {"id": waiting, "cin": stamp},
            )
        else:
            record_id = secrets.token_hex(12)
            c.execute(
                text(
                    "INSERT INTO demo_attendance (id,employee_id,location_id,day,status,check_in,check_out,source) "
                    "VALUES (:id,:employee,:location,:day,'checked_in',:cin,NULL,'live demo')"
                ),
                {
                    "id": record_id,
                    "employee": body.employee_id,
                    "location": body.location_id,
                    "day": today,
                    "cin": stamp,
                },
            )
        c.execute(text("DELETE FROM demo_attendance_shifts WHERE attendance_id=:id"), {"id": record_id})
        billing = {"arrival": None, "billed_check_in": None}
        if shift:
            # Arrival and billed check-in use the buffer of this moment, so a later setting
            # change does not change this record.
            state, billed_in = arrival(picked[1], picked[2], now.astimezone(LOCAL_TZ), buffer_in)
            if site_cfg["reset_defaults"]:
                state, billed_in = "on_time", now  # this site has no late tags
            billing = {
                "arrival": state,
                "billed_check_in": stamp if state != "on_time" else utc_iso(billed_in),
            }
            # A copy of the display name and times: an admin edit of the shift later does not change this record.
            c.execute(
                text(
                    "INSERT INTO demo_attendance_shifts "
                    "(attendance_id,shift_id,shift_label,shift_start,shift_end,arrival,billed_check_in) "
                    "VALUES (:id,:shift,:label,:start,:end,:arrival,:billed_in)"
                ),
                {
                    "id": record_id,
                    "shift": shift["id"],
                    "label": shift["name"],
                    "start": shift["shift_start"],
                    "end": shift["shift_end"],
                    "arrival": billing["arrival"],
                    "billed_in": billing["billed_check_in"],
                },
            )
        if site_cfg["reset_defaults"]:
            demo_siterules.save_actual(c, record_id, check_in=real_now.isoformat())
        details = body.model_dump()
        details["prior_shifts"] = prior_shifts
        details["shift_id"] = shift["id"] if shift else None
        details["arrival"] = billing["arrival"]
        if adhoc:
            details["adhoc"] = True
            details["home_location_id"] = emp["location_id"]
        audit(c, user, "attendance.checkin", details)
        result = {
            "employee_id": body.employee_id,
            "name": emp["name"],
            "status": "checked_in",
            "check_in": stamp,
            "shift": shift,
            **billing,
        }
        if adhoc:
            result["adhoc"] = True
            result["home_location_id"] = emp["location_id"]
        return result


@app.post("/api/attendance/checkout")
def check_out(body: CheckBody, user=Depends(current_user)):
    today = local_today().isoformat()
    stamp = utcnow().isoformat()
    with engine.begin() as c:
        if not c.execute(
            text("SELECT id FROM demo_employees WHERE id=:id AND company_id=:company" + row_lock()),
            {"id": body.employee_id, "company": user["company_id"]},
        ).first():
            raise HTTPException(404, "Employee not found")
        require_location_access(c, user, body.location_id)
        # Close the newest open check-in at this location, even from an earlier day. Overnight
        # shifts and forgotten check-outs must not strand open records. A late close is marked
        # in the export so the extra hours get reviewed.
        row = (
            c.execute(
                text(
                    "SELECT a.*,e.name,sh.shift_start sh_start,sh.shift_end sh_end,sh.billed_check_in sh_billed_in "
                    "FROM demo_attendance a JOIN demo_employees e ON e.id=a.employee_id"
                    + SHIFT_JOIN
                    + "WHERE a.employee_id=:employee AND a.location_id=:location AND a.status='checked_in' "
                    "ORDER BY a.day DESC,a.check_in DESC"
                ),
                {"employee": body.employee_id, "location": body.location_id},
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(409, "Employee is not currently checked in")
        late = row["day"] != today
        source = "live demo - late checkout" if late else "live demo"
        real_out = stamp
        site_cfg = demo_siterules.site_rules(c, body.location_id)
        if site_cfg["reset_defaults"] and row["sh_start"] and row["sh_end"] and row["check_in"]:
            try:
                _s, shift_end = instance_of(
                    row["sh_start"],
                    row["sh_end"],
                    as_local(row["check_in"], LOCAL_TZ),
                    attendance_rules_of(c, user["company_id"])["checkin_buffer_minutes"],
                )
                stamp = demo_siterules.snapped_check_out(utcnow(), shift_end, site_cfg).isoformat()
                late = False
                source = "live demo"
            except (ValueError, TypeError):
                pass
        if site_cfg["reset_defaults"]:
            demo_siterules.save_actual(c, row["id"], check_out=real_out)
        c.execute(
            text("UPDATE demo_attendance SET status='completed',check_out=:stamp,source=:source WHERE id=:id"),
            {"stamp": stamp, "source": source, "id": row["id"]},
        )
        billed_out = None
        # Only records made with the buffer rules (billed check-in known) get a billed check-out.
        # A live check-out is never blocked: the bill is capped at the shift end instead.
        if row["sh_billed_in"] and row["check_in"]:
            try:
                billed_out = billing_of(
                    row["sh_start"],
                    row["sh_end"],
                    row["check_in"],
                    stamp,
                    attendance_rules_of(c, user["company_id"])["checkin_buffer_minutes"],
                )["billed_check_out"]
            except (ValueError, TypeError):
                billed_out = None  # an unreadable stored time gets no billed check-out
            c.execute(
                text("UPDATE demo_attendance_shifts SET billed_check_out=:out WHERE attendance_id=:id"),
                {"out": billed_out, "id": row["id"]},
            )
        audit(c, user, "attendance.checkout", {**body.model_dump(), "record_day": row["day"], "late_checkout": late})
        result = {
            "employee_id": body.employee_id,
            "name": row["name"],
            "status": "completed",
            "check_out": stamp,
            "billed_check_out": billed_out,
        }
        if late:
            result["record_day"] = row["day"]
            result["note"] = f"Closed the check-in left open since {row['day']}. Check the hours in the report."
        return result


_clock = clock


def same_shift_instance(c, employee_id: str, shift_id: str, start: datetime) -> bool:
    """True when the guard already has a record for this shift with the same start."""
    rows = c.execute(
        text(
            "SELECT a.check_in,sh.shift_start,sh.shift_end FROM demo_attendance a"
            + SHIFT_JOIN
            + "WHERE a.employee_id=:employee AND sh.shift_id=:shift AND a.check_in IS NOT NULL "
            "AND a.status IN ('checked_in','completed') AND a.day>=:since"
        ),
        {"employee": employee_id, "shift": shift_id, "since": (start.date() - timedelta(days=2)).isoformat()},
    ).mappings()
    for row in rows:
        try:
            other = instance_start(row["shift_start"], row["shift_end"], as_local(row["check_in"], LOCAL_TZ))
        except (ValueError, TypeError):
            continue  # an unreadable stored time cannot match
        if other == start:
            return True
    return False


def fmt_clock(value: datetime) -> str:
    """'6:00 pm' for messages, the same format as the app."""
    return f"{value.hour % 12 or 12}:{value.minute:02d} {'am' if value.hour < 12 else 'pm'}"


def shift_window(shifts: list[dict], day: date, check_in_hhmm: str) -> tuple[datetime, datetime] | None:
    """Return the IST start and end of the shift that a check-in belongs to, or None if the site has no shift.

    The shift is the one whose start (on the day before, the day, or the day after) is nearest to the
    check-in; a tie goes to the earlier start. This covers an early check-in (8:50 for a 9:00 shift) and
    an overnight shift (22:00-06:00, with a check-in at 01:00). End = start + duration; a shift whose
    end is not after its start runs past midnight.
    """
    picked = nearest_shift(shifts, datetime.combine(day, _clock(check_in_hhmm), tzinfo=LOCAL_TZ))
    return None if picked is None else (picked[1], picked[2])


def missed_checkouts(c, location_id: str, now: datetime) -> list[dict]:
    """Guards still checked in at a site after the end of the shift they checked in to (no grace).

    A record with no shift counts when it is from an earlier day. Used by the strict check-in rule.
    """
    rows = (
        c.execute(
            text(
                "SELECT a.id,a.day,a.check_in,a.employee_id,e.name,s.shift_start,s.shift_end "
                "FROM demo_attendance a JOIN demo_employees e ON e.id=a.employee_id "
                "LEFT JOIN demo_attendance_shifts s ON s.attendance_id=a.id "
                "WHERE a.location_id=:location AND a.status='checked_in' ORDER BY a.check_in,e.name"
            ),
            {"location": location_id},
        )
        .mappings()
        .all()
    )
    local_now = now.astimezone(LOCAL_TZ)
    missed = []
    for r in rows:
        if not r["check_in"]:
            continue
        cin = datetime.fromisoformat(r["check_in"]).astimezone(LOCAL_TZ)
        if r["shift_start"] and r["shift_end"]:
            picked = nearest_shift([{"shift_start": r["shift_start"], "shift_end": r["shift_end"]}], cin)
            over = picked is not None and local_now > picked[2]
        else:
            over = r["day"] < local_now.date().isoformat()
        if over:
            missed.append(
                {
                    "id": r["id"],
                    "employee_id": r["employee_id"],
                    "name": r["name"],
                    "check_in": r["check_in"],
                    "day": r["day"],
                }
            )
    return missed


def location_shift_rows(c, location_id: str) -> list[dict]:
    """The shift windows of one site. Falls back to the legacy single pair on the site row."""
    rows = [
        dict(r)
        for r in c.execute(
            text(
                "SELECT shift_start,shift_end FROM demo_location_shifts WHERE location_id=:id AND active=1 "
                "ORDER BY position"
            ),
            {"id": location_id},
        ).mappings()
    ]
    if rows:
        return rows
    legacy = (
        c.execute(text("SELECT shift_start,shift_end FROM demo_locations WHERE id=:id"), {"id": location_id})
        .mappings()
        .first()
    )
    return [dict(legacy)] if legacy and legacy["shift_start"] and legacy["shift_end"] else []


def ist_stamp(day_text: str, hhmm: str) -> str:
    """Convert an IST wall-clock day + HH:MM into the stored UTC ISO timestamp."""
    hour, minute = (int(part) for part in hhmm.split(":"))
    local_value = datetime.combine(date.fromisoformat(day_text), dt_time(hour, minute), tzinfo=LOCAL_TZ)
    return local_value.astimezone(timezone.utc).isoformat()


@app.patch("/api/attendance/times")
def edit_attendance_times(body: AttendanceTimeBody, user=Depends(current_user)):
    """Admin-only time correction for an existing attendance record."""
    if user["role"] != "admin":
        raise HTTPException(403, "Only admins can modify attendance times")
    try:
        parsed_day = date.fromisoformat(body.day)
    except ValueError:
        raise HTTPException(400, "Invalid day") from None
    # The React app does not send the check-out date: a check-out that is not later than the
    # check-in on the clock is on the next day (a shift is shorter than 24 hours).
    out_day_text = body.check_out_day or (
        (parsed_day + timedelta(days=1)).isoformat() if body.check_out and body.check_out <= body.check_in else body.day
    )
    try:
        out_day = date.fromisoformat(out_day_text)
    except ValueError:
        raise HTTPException(400, "Invalid check-out date") from None
    if body.check_out and out_day < parsed_day:
        raise HTTPException(400, "Check-out date cannot be before the check-in date")
    check_in = ist_stamp(body.day, body.check_in)
    check_out = ist_stamp(out_day_text, body.check_out) if body.check_out else None
    if check_out and check_out <= check_in:
        raise HTTPException(400, "Check-out must be after the check-in time")
    # Long shifts (for example a forgotten check-out spanning days) are allowed but
    # flagged in the audit so they get reviewed; there is no hard cap until the owner
    # confirms one. The required reason keeps them explainable.
    long_shift = bool(
        check_out and datetime.fromisoformat(check_out) - datetime.fromisoformat(check_in) > timedelta(hours=24)
    )
    with engine.begin() as c:
        if not c.execute(
            text("SELECT id FROM demo_employees WHERE id=:id AND company_id=:company" + row_lock()),
            {"id": body.employee_id, "company": user["company_id"]},
        ).first():
            raise HTTPException(404, "Employee not found")
        require_location_access(c, user, body.location_id)
        rules = attendance_rules_of(c, user["company_id"])
        params = {"employee": body.employee_id, "day": parsed_day.isoformat(), "location": body.location_id}
        sql = "SELECT * FROM demo_attendance WHERE employee_id=:employee AND day=:day AND location_id=:location"
        if body.record_id:
            sql += " AND id=:record"
            params["record"] = body.record_id
        rows = c.execute(text(sql), params).mappings().all()
        if not rows:
            raise HTTPException(404, "No attendance record to modify for this employee and day")
        if len(rows) != 1:
            raise HTTPException(409, "This employee has multiple shifts. Select the shift to edit.")
        row = rows[0]
        buffer_in = rules["checkin_buffer_minutes"]
        snapshot = (
            c.execute(
                text("SELECT shift_start,shift_end FROM demo_attendance_shifts WHERE attendance_id=:id"),
                {"id": row["id"]},
            )
            .mappings()
            .first()
        )
        # The shift instance of this record: its saved shift copy, around its stored check-in
        # (the edited check-in when none is stored). Records with no shift copy use the nearest
        # site shift (shift_window). Sites with no shift have no limit and no billing.
        window = None
        if snapshot:
            try:
                anchor = as_local(row["check_in"] or check_in, LOCAL_TZ)
                window = instance_of(snapshot["shift_start"], snapshot["shift_end"], anchor, buffer_in)
            except (ValueError, TypeError, AttributeError):
                snapshot = None  # an unreadable saved shift: use the site rule, store NULL billing
        if not window:
            window = shift_window(location_shift_rows(c, body.location_id), parsed_day, body.check_in)
        # An edit cannot put the check-in after the shift end, or the check-out after the
        # shift end plus the company check-out buffer (the owner's rule).
        if window:
            shift_end = window[1]
            if datetime.fromisoformat(check_in) >= shift_end:
                raise HTTPException(400, f"Check-in is after the shift end ({fmt_clock(shift_end)}). Check the time.")
            buffer_out = rules["checkout_buffer_minutes"]
            out_limit = shift_end + timedelta(minutes=buffer_out)
            if check_out and datetime.fromisoformat(check_out) > out_limit:
                if buffer_out:
                    raise HTTPException(
                        400,
                        f"Check-out must be at or before {fmt_clock(out_limit)} "
                        f"({buffer_out} minutes after the shift end).",
                    )
                raise HTTPException(400, f"Check-out must be at or before the shift end ({fmt_clock(shift_end)}).")
        status = "completed" if check_out else "checked_in"
        if (
            status == "checked_in"
            and c.execute(
                text(
                    "SELECT id FROM demo_attendance WHERE employee_id=:employee AND status='checked_in' AND id<>:record"
                ),
                {"employee": body.employee_id, "record": row["id"]},
            ).first()
        ):
            raise HTTPException(
                409, "This employee is checked in elsewhere. Check them out before reopening this shift."
            )
        c.execute(
            text(
                "UPDATE demo_attendance SET status=:status,check_in=:cin,check_out=:cout,source='admin edit' WHERE id=:id"
            ),
            {"status": status, "cin": check_in, "cout": check_out, "id": row["id"]},
        )
        # Work out the arrival and the billed times again from the edited times (current buffer),
        # in the shift instance of the record.
        billing = {"arrival": None, "billed_check_in": None, "billed_check_out": None}
        has_copy = (
            c.execute(text("SELECT 1 FROM demo_attendance_shifts WHERE attendance_id=:id"), {"id": row["id"]}).first()
            is not None
        )
        if has_copy:
            if snapshot and window:
                billing = billing_in_instance(window[0], window[1], check_in, check_out, buffer_in)
            # else: an unreadable saved shift gets NULL billing; the time edit itself is saved
            c.execute(
                text(
                    "UPDATE demo_attendance_shifts SET arrival=:arrival,billed_check_in=:billed_check_in,"
                    "billed_check_out=:billed_check_out WHERE attendance_id=:id"
                ),
                {**billing, "id": row["id"]},
            )
        audit(
            c,
            user,
            "attendance.times.edit",
            {
                "employee_id": body.employee_id,
                "location_id": body.location_id,
                "day": parsed_day.isoformat(),
                "reason": body.reason,
                "long_shift": long_shift,
                "before": {"check_in": row["check_in"], "check_out": row["check_out"], "status": row["status"]},
                "after": {"check_in": check_in, "check_out": check_out, "status": status},
            },
        )
    return {
        "employee_id": body.employee_id,
        "day": parsed_day.isoformat(),
        "check_out_day": out_day.isoformat() if check_out else None,
        "status": status,
        "long_shift": long_shift,
        "check_in": check_in,
        "check_out": check_out,
        **billing,
    }


@app.get("/api/dashboard")
def dashboard(user=Depends(current_user)):
    today = local_today().isoformat()
    scope = scoped_sql(user, "location_id")
    employee_scope = employee_scope_sql(user)
    params = {"day": today, **scope_params(user)}
    # Only employees of active branches count as expected today; disabled branches pause attendance.
    on_active_branch = "(location_id IS NULL OR location_id IN (SELECT id FROM demo_locations WHERE active=1))"
    with engine.connect() as c:
        total_employees = (
            c.execute(
                text(
                    "SELECT COUNT(*) FROM demo_employees WHERE active=1 AND "
                    + on_active_branch
                    + " AND "
                    + employee_scope
                ),
                params,
            ).scalar()
            or 0
        )
        employee_rows = c.execute(
            text(
                "SELECT location_id,COUNT(*) count FROM demo_employees WHERE active=1 AND "
                + on_active_branch
                + " AND "
                + employee_scope
                + " GROUP BY location_id"
            ),
            params,
        ).mappings()
        rows = c.execute(
            text(
                "SELECT location_id,status,COUNT(DISTINCT employee_id) count FROM demo_attendance a WHERE day=:day AND status IN ('checked_in','completed') AND (status='checked_in' OR NOT EXISTS (SELECT 1 FROM demo_attendance o WHERE o.employee_id=a.employee_id AND o.location_id=a.location_id AND o.day=a.day AND o.status='checked_in')) AND "
                + scope
                + " GROUP BY location_id,status"
            ),
            params,
        ).mappings()
        employee_counts = {row["location_id"]: row["count"] for row in employee_rows}
        by_location = {}
        for row in rows:
            by_location.setdefault(row["location_id"], {"checked_in": 0, "completed": 0})[row["status"]] = row["count"]
        # Overview counts people, not shifts. A worker at two sites must not count twice.
        people = c.execute(
            text(
                "SELECT status,COUNT(*) count FROM (SELECT employee_id, "
                "CASE WHEN MAX(CASE WHEN status='checked_in' THEN 1 ELSE 0 END)=1 "
                "THEN 'checked_in' ELSE 'completed' END status FROM demo_attendance "
                "WHERE day=:day AND status IN ('checked_in','completed') AND "
                + scope
                + " GROUP BY employee_id) people GROUP BY status"
            ),
            params,
        ).mappings()
        totals = {row["status"]: row["count"] for row in people}
        checked = totals.get("checked_in", 0)
        completed = totals.get("completed", 0)
        for loc in location_rows(user):
            counts = by_location.setdefault(loc["id"], {"checked_in": 0, "completed": 0})
            counts["not_in"] = max(employee_counts.get(loc["id"], 0) - counts["checked_in"] - counts["completed"], 0)
    return {
        "day": today,
        "employees": total_employees,
        "checked_in": checked,
        "completed": completed,
        "not_checked_in": max(total_employees - checked - completed, 0),
        "locations": [
            {**loc, "today": by_location.get(loc["id"], {"checked_in": 0, "completed": 0, "not_in": 0})}
            for loc in location_rows(user)
        ],
    }


def unrecorded_today(c, user: dict, location_id: str = "") -> list[dict]:
    """Active employees with no attendance row today, as "not_in" report rows.

    The attendance screen counts these employees as "not in" (attendance_summary);
    reports include them for today so both screens agree. Past days are not filled
    in, because the employee list may have changed since then.
    """
    today = local_today().isoformat()
    params = {"day": today, **scope_params(user)}
    sql = (
        "SELECT e.id employee_id,e.name employee_name,e.default_shift_id,e.location_id,l.name location_name "
        "FROM demo_employees e JOIN demo_locations l ON l.id=e.location_id "
        "WHERE e.active=1 AND l.active=1 AND e.company_id=:__company AND "
        + scoped_sql(user, "e.location_id")
        + " AND NOT EXISTS "
        "(SELECT 1 FROM demo_attendance a WHERE a.employee_id=e.id AND a.day=:day AND a.location_id=e.location_id)"
    )
    if location_id:
        sql += " AND e.location_id=:location"
        params["location"] = location_id
    return [
        {
            **dict(r),
            **NO_SHIFT,
            "day": today,
            "status": "not_in",
            "check_in": None,
            "check_out": None,
            "source": "not recorded",
        }
        for r in c.execute(text(sql), params).mappings()
    ]


def includes_today(month: str, day: str | None) -> bool:
    today = local_today().isoformat()
    return day == today if day else today.startswith(month + "-")


@app.get("/api/reports/monthly")
def monthly_report(
    month: str = Query(pattern=r"^\d{4}-\d{2}$"),
    day: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    location_id: str = "",
    user=Depends(current_user),
):
    params = {"month": month + "-%", **scope_params(user)}
    scope = scoped_sql(user, "a.location_id")
    sql = f"""
      SELECT a.day,a.employee_id,e.name employee_name,e.default_shift_id,a.location_id,l.name location_name,
             a.status,a.check_in,a.check_out,a.source,{SHIFT_COLUMNS}
      FROM demo_attendance a
      JOIN demo_employees e ON e.id=a.employee_id
      JOIN demo_locations l ON l.id=a.location_id
      {SHIFT_JOIN}
      WHERE a.day LIKE :month AND {scope}
    """
    with engine.connect() as c:
        if day:
            if not day.startswith(month + "-"):
                raise HTTPException(400, "Day must be inside the selected month")
            sql += " AND a.day=:day"
            params["day"] = day
        if location_id:
            require_location_access(c, user, location_id)
            sql += " AND a.location_id=:location"
            params["location"] = location_id
        sql += " ORDER BY a.day DESC,l.name,e.name LIMIT 500"
        rows = [fill_record_shift_label(dict(r)) for r in c.execute(text(sql), params).mappings()]
        # Only the Day report (day=today) lists unrecorded employees. A whole-month list
        # stays a list of stored attendance history.
        if day and includes_today(month, day):
            rows += unrecorded_today(c, user, location_id)
            rows.sort(key=lambda r: (r["location_name"], r["employee_name"]))
            rows.sort(key=lambda r: r["day"], reverse=True)
            rows = rows[:500]
    for row in rows:
        row["hours"] = worked_hours(row.get("check_in"), row.get("check_out"))
    return {"month": month, "day": day, "rows": rows, "data_notice": "Fictional sample data only"}


@app.get("/api/reports/months")
def month_history(months: int = Query(6, ge=1, le=12), user=Depends(current_user)):
    today = local_today().replace(day=1)
    starts = []
    year, month = today.year, today.month
    for _ in range(months):
        starts.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    result = []
    with engine.connect() as c:
        for item in starts:
            params = {"month": item + "-%", **scope_params(user)}
            rows = (
                c.execute(
                    text(
                        "SELECT status,COUNT(*) count FROM demo_attendance WHERE day LIKE :month AND "
                        + scoped_sql(user, "location_id")
                        + " GROUP BY status"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            counts = {"checked_in": 0, "completed": 0, "not_in": 0}
            counts.update({r["status"]: r["count"] for r in rows})
            if includes_today(item, None):
                counts["not_in"] += len(unrecorded_today(c, user))
            result.append({"month": item, **counts, "total_records": sum(counts.values())})
    return result


def _tally(bucket: dict, row: dict) -> None:
    bucket["records"] += 1
    if row.get("arrival") == "late":
        bucket["late"] += 1
    bucket[row["status"]] = bucket.get(row["status"], 0) + 1
    hours = worked_hours(row.get("check_in"), row.get("check_out"))
    if hours:
        bucket["_hours"].append(hours)


def _new_bucket(**extra) -> dict:
    return {"records": 0, "completed": 0, "checked_in": 0, "not_in": 0, "late": 0, "_hours": [], **extra}


def _finish(bucket: dict) -> dict:
    hours = bucket.pop("_hours")
    bucket["avg_hours"] = round(sum(hours) / len(hours), 1) if hours else None
    return bucket


@app.get("/api/reports/summary")
def month_summary(
    month: str = Query(pattern=r"^\d{4}-\d{2}$"),
    location_id: str = "",
    user=Depends(current_user),
):
    """Whole-month totals (no row limit) for the Month report and its location detail."""
    params = {"month": month + "-%", **scope_params(user)}
    sql = (
        "SELECT a.day,a.employee_id,a.location_id,a.status,a.check_in,a.check_out,"
        + SHIFT_COLUMNS
        + " FROM demo_attendance a"
        + SHIFT_JOIN
        + "WHERE a.day LIKE :month AND "
        + scoped_sql(user, "a.location_id")
    )
    site_shifts: list[dict] = []
    expected: dict | None = None
    with engine.connect() as c:
        if location_id:
            require_location_access(c, user, location_id)
            sql += " AND a.location_id=:location"
            params["location"] = location_id
        rows = list(c.execute(text(sql), params).mappings().all())
        if includes_today(month, None):
            rows += unrecorded_today(c, user, location_id)
        usual = usual_shift_enabled(c, user["company_id"])
        if location_id:
            site_shifts = active_shifts(c, location_id)
            if usual:
                expected = {}
                for r in c.execute(
                    text(
                        "SELECT id,default_shift_id FROM demo_employees WHERE active=1 AND location_id=:location "
                        "AND default_shift_id IS NOT NULL"
                    ),
                    {"location": location_id},
                ).mappings():
                    expected.setdefault(r["default_shift_id"], set()).add(r["id"])
    locations = [loc for loc in location_rows(user) if not location_id or loc["id"] == location_id]
    totals = _new_bucket()
    by_location = {
        loc["id"]: _new_bucket(
            id=loc["id"],
            name=loc["name"],
            area=loc["area"],
            assigned_count=loc.get("assigned_count", 0),
            active=loc["active"],
        )
        for loc in locations
    }
    by_day: dict = {}
    by_day_shift: dict = {}
    for row in rows:
        _tally(totals, row)
        if row["location_id"] in by_location:
            _tally(by_location[row["location_id"]], row)
        if location_id:
            _tally(by_day.setdefault(row["day"], _new_bucket(day=row["day"])), row)
            if row["status"] in ("checked_in", "completed"):
                by_day_shift.setdefault(row["day"], {}).setdefault(row.get("shift_id"), []).append(row)
    days = []
    for d in sorted(by_day, reverse=True):
        day_bucket = _finish(by_day[d])
        if location_id:
            day_bucket["shifts"] = day_shift_entries(by_day_shift.get(d, {}), site_shifts, expected)
        days.append(day_bucket)
    return {
        "month": month,
        "location_id": location_id or None,
        "usual_shift_enabled": usual,
        "totals": _finish(totals),
        "locations": [_finish(b) for b in by_location.values()],
        "days": days,
    }


def day_shift_entries(groups: dict, site_shifts: list[dict], expected: dict | None) -> list[dict]:
    """One entry for each shift that had check-in records on one day, in the site's shift order.

    Records with no shift (old records) are one entry with shift_id null, last. `expected` is
    the active guards with that usual shift when the setting is on, else null; `not_in` is how
    many of them have no record in that shift.
    """
    order = {s["id"]: i for i, s in enumerate(site_shifts)}
    entries = []
    for shift_id, records in groups.items():
        first = records[0]
        came = {r["employee_id"] for r in records}
        usual = None if expected is None or shift_id is None else expected.get(shift_id, set())
        entries.append(
            {
                "shift_id": shift_id,
                "label": shift_name(first.get("shift_label"), first.get("shift_start")) if shift_id else None,
                "shift_start": first.get("shift_start") if shift_id else None,
                "shift_end": first.get("shift_end") if shift_id else None,
                "records": len(records),
                "completed": sum(r["status"] == "completed" for r in records),
                "checked_in": sum(r["status"] == "checked_in" for r in records),
                "late": sum(r.get("arrival") == "late" for r in records),
                "not_in": len(usual - came) if usual is not None else 0,
                "expected": len(usual) if usual is not None else None,
            }
        )
    entries.sort(
        key=lambda e: (
            e["shift_id"] is None,
            order.get(e["shift_id"], len(order)),
            e["shift_start"] or "",
            e["shift_id"] or "",
        )
    )
    return entries


def export_rows(month, day, location_id, user):
    params = {"month": month + "-%", **scope_params(user)}
    sql = (
        "SELECT a.day,e.id employee_id,e.name,l.name location,a.status,a.check_in,a.check_out,a.source,"
        "sh.shift_id,sh.shift_label,sh.shift_start,sh.shift_end,sh.billed_check_in,sh.billed_check_out,sh.arrival "
        "FROM demo_attendance a "
        "JOIN demo_employees e ON e.id=a.employee_id JOIN demo_locations l ON l.id=a.location_id"
        + SHIFT_JOIN
        + "WHERE a.day LIKE :month AND "
        + scoped_sql(user, "a.location_id")
    )
    with engine.connect() as c:
        if day:
            if not day.startswith(month + "-"):
                raise HTTPException(400, "Day must be inside the selected month")
            sql += " AND a.day=:day"
            params["day"] = day
        if location_id:
            require_location_access(c, user, location_id)
            sql += " AND a.location_id=:location"
            params["location"] = location_id
        sql += " ORDER BY a.day,e.id"
        rows = []
        for r in c.execute(text(sql), params).mappings():
            row = dict(r)
            # The stored name of the shift; an old record with no name gets the suggested name.
            label, start, has_shift = row.pop("shift_label"), row.pop("shift_start"), row.pop("shift_id")
            row.pop("shift_end")
            row["shift"] = shift_name(label, start) if has_shift else ""
            rows.append(row)
        if includes_today(month, day):
            rows += [
                {
                    "day": r["day"],
                    "employee_id": r["employee_id"],
                    "name": r["employee_name"],
                    "location": r["location_name"],
                    "status": r["status"],
                    "check_in": None,
                    "check_out": None,
                    "source": r["source"],
                    "shift": "",
                    "billed_check_in": None,
                    "billed_check_out": None,
                    "arrival": None,
                }
                for r in unrecorded_today(c, user, location_id)
            ]
            rows.sort(key=lambda r: (r["day"], r["employee_id"]))
        return rows


def csv_cell_safe(value):
    """Keep user-controlled text from opening as a formula in spreadsheet apps (CSV export only)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@app.get("/api/reports/export.csv")
def export_csv(
    month: str = Query(pattern=r"^\d{4}-\d{2}$"),
    location_id: str = "",
    day: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    user=Depends(current_user),
):
    # Existing CSV consumers retain the original field names and timestamp values.
    rows = export_rows(month, day, location_id, user)
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        # New columns go last, so readers that use the column order of older files keep working.
        fieldnames=[
            "day",
            "employee_id",
            "name",
            "location",
            "status",
            "check_in",
            "check_out",
            "source",
            "shift",
            "billed_check_in",
            "billed_check_out",
            "arrival",
        ],
    )
    writer.writeheader()
    writer.writerows({key: csv_cell_safe(value) for key, value in row.items()} for row in rows)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=guardian-{day or month}.csv"},
    )


@app.get("/api/reports/export.xlsx")
def export_excel(
    month: str = Query(pattern=r"^\d{4}-\d{2}$"),
    location_id: str = "",
    day: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    user=Depends(current_user),
):
    rows = export_rows(month, day, location_id, user)
    if len(rows) > 1048575:
        raise HTTPException(400, "Too many rows for Excel. Choose a day or location filter.")
    payload = attendance_workbook(rows, LOCAL_TZ, month, day or "", location_id or "All permitted locations")
    return StreamingResponse(
        iter([payload]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=guardian-attendance-{day or month}.xlsx"},
    )


@app.get("/api/audit")
def audit_log(limit: int = Query(100, ge=1, le=500), user=Depends(current_user)):
    """Admin-only activity log: each recorded write, newest first. This is how time
    corrections, transfers and disables stay visible instead of silent."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.connect() as c:
        rows = [
            dict(r)
            for r in c.execute(
                text(
                    "SELECT a.at,a.user_id,a.action,a.details FROM demo_audit a "
                    "JOIN demo_audit_scope s ON s.audit_id=a.id WHERE s.company_id=:company "
                    "ORDER BY a.at DESC LIMIT :limit"
                ),
                {"limit": limit, "company": user["company_id"]},
            ).mappings()
        ]
        # Resolve current names within this company, including disabled records.
        # Keep the immutable audit details and the CSV export unchanged.
        employees = dict(
            c.execute(
                text("SELECT id,name FROM demo_employees WHERE company_id=:company"),
                {"company": user["company_id"]},
            ).all()
        )
        locations = dict(
            c.execute(
                text("SELECT id,name FROM demo_locations WHERE company_id=:company"),
                {"company": user["company_id"]},
            ).all()
        )
    for row in rows:
        details = json.loads(row["details"])
        row["details"] = details
        row["labels"] = {
            "employee_name": employees.get(details.get("employee_id")),
            "location_name": locations.get(details.get("location_id")),
            "from_name": locations.get(details.get("from")),
            "to_name": locations.get(details.get("to")),
        }
    return {"rows": rows}


@app.get("/api/audit/export")
def audit_export(user=Depends(current_user)):
    """Admin-only CSV export of the activity log, for reviewing changes in detail."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.connect() as c:
        rows = [
            dict(r)
            for r in c.execute(
                text(
                    "SELECT a.at,a.user_id,a.action,a.details FROM demo_audit a "
                    "JOIN demo_audit_scope s ON s.audit_id=a.id WHERE s.company_id=:company ORDER BY a.at DESC"
                ),
                {"company": user["company_id"]},
            ).mappings()
        ]
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["at", "user_id", "action", "details"])
    writer.writeheader()
    writer.writerows({key: csv_cell_safe(value) for key, value in row.items()} for row in rows)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=guardian-activity-log.csv"},
    )


def company_summary(company_id: str) -> dict:
    with engine.connect() as c:
        row = (
            c.execute(text("SELECT id,name,active FROM demo_companies WHERE id=:id"), {"id": company_id})
            .mappings()
            .first()
        )
    return dict(row) if row else {"id": company_id, "name": "", "active": 0}


@app.get("/api/settings")
def settings(user=Depends(current_user)):
    locations = location_rows(user)
    with engine.connect() as c:
        if user["role"] == "admin":
            users = [
                dict(r)
                for r in c.execute(
                    text(
                        "SELECT u.id,u.name,u.role,CASE WHEN d.user_id IS NULL THEN 1 ELSE 0 END AS active FROM demo_users u LEFT JOIN demo_disabled_users d ON d.user_id=u.id WHERE u.company_id=:company ORDER BY u.role,u.id"
                    ),
                    {"company": user["company_id"]},
                ).mappings()
            ]
            grants = (
                c.execute(
                    text(
                        "SELECT g.user_id,g.location_id FROM demo_user_locations g "
                        "JOIN demo_locations l ON l.id=g.location_id WHERE l.company_id=:company"
                    ),
                    {"company": user["company_id"]},
                )
                .mappings()
                .all()
            )
            by_user = {}
            for grant in grants:
                by_user.setdefault(grant["user_id"], []).append(grant["location_id"])
            access = [{**u, "location_ids": by_user.get(u["id"], [])} for u in users]
        else:
            access = [
                {
                    "id": user["id"],
                    "name": user["name"],
                    "role": user["role"],
                    "location_ids": [loc["id"] for loc in locations],
                }
            ]
    return {
        "profile": {
            "name": user["name"],
            "id": user["id"],
            "role": user["role"],
            "is_owner": user["is_owner"],
            "company_id": user["company_id"],
        },
        "company": company_summary(user["company_id"]),
        "locations": locations,
        "access": access,
        "data_notice": "Demo environment. Demo credentials are disabled unless DEMO_MODE=true.",
    }


@app.get("/api/settings/attendance-rules")
def attendance_rules(user=Depends(current_user)):
    """The attendance rules of the user's company. Admins and supervisors can read them."""
    with engine.connect() as c:
        return attendance_rules_of(c, user["company_id"])


@app.patch("/api/settings/attendance-rules")
def update_attendance_rules(body: AttendanceRulesBody, user=Depends(current_user)):
    """Admin only. "Usual shift" shows each guard under the usual shift; it never blocks a check-in."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    changes = body.model_dump(exclude_none=True)
    with engine.begin() as c:
        before = attendance_rules_of(c, user["company_id"])
        # Fixed column names only; each value is a bound parameter.
        values = {
            "usual_shift_enabled": 1 if changes.get("usual_shift_enabled", before["usual_shift_enabled"]) else 0,
            "checkin_buffer_minutes": changes.get("checkin_buffer_minutes", before["checkin_buffer_minutes"]),
            "checkout_buffer_minutes": changes.get("checkout_buffer_minutes", before["checkout_buffer_minutes"]),
        }
        c.execute(
            text(
                "UPDATE demo_companies SET usual_shift_enabled=:usual_shift_enabled,"
                "checkin_buffer_minutes=:checkin_buffer_minutes,checkout_buffer_minutes=:checkout_buffer_minutes "
                "WHERE id=:id"
            ),
            {**values, "id": user["company_id"]},
        )
        audit(
            c,
            user,
            "settings.attendance_rules",
            {key: {"before": before[key], "after": value} for key, value in changes.items()},
        )
        return attendance_rules_of(c, user["company_id"])


@app.patch("/api/settings/profile")
def update_profile(body: ProfileBody, user=Depends(current_user)):
    with engine.begin() as c:
        c.execute(text("UPDATE demo_users SET name=:name WHERE id=:id"), {"name": body.name, "id": user["id"]})
        audit(c, user, "settings.profile.update", {"name": body.name})
    return {"id": user["id"], "name": body.name, "role": user["role"]}


@app.post("/api/settings/locations")
def create_location(body: LocationBody, user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        if body.id is None:
            body.id = unique_location_id(c, body.name)
        elif c.execute(text("SELECT 1 FROM demo_locations WHERE id=:id"), {"id": body.id}).first():
            raise HTTPException(409, "Location ID already exists")
        if body.supervisor_id is not None:
            supervisor = c.execute(
                text("SELECT role FROM demo_users WHERE id=:id AND company_id=:company"),
                {"id": body.supervisor_id, "company": user["company_id"]},
            ).scalar()
            if supervisor != "supervisor":
                raise HTTPException(400, "Choose an existing supervisor")
        if body.shifts is not None:
            # An explicit list wins, including an explicit empty list (no windows).
            shift_rows = body.shifts
        elif body.shift_start and body.shift_end:
            shift_rows = [ShiftBody(shift_start=body.shift_start, shift_end=body.shift_end)]
        else:
            shift_rows = []
        first = shift_rows[0] if shift_rows else None
        c.execute(
            text(
                "INSERT INTO demo_locations (id,name,area,assigned_count,shift_start,shift_end,active,company_id) VALUES (:id,:name,:area,:count,:shift_start,:shift_end,1,:company)"
            ),
            {
                "company": user["company_id"],
                "id": body.id,
                "name": body.name,
                "area": body.area,
                "count": body.assigned_count,
                "shift_start": first.shift_start if first else None,
                "shift_end": first.shift_end if first else None,
            },
        )
        insert_shift_rows(c, body.id, shift_rows)
        if body.supervisor_id is not None:
            c.execute(
                text("INSERT INTO demo_user_locations VALUES (:user,:location)"),
                {"user": body.supervisor_id, "location": body.id},
            )
        audit(c, user, "settings.location.create", body.model_dump())
        created_shifts = active_shifts(c, body.id)
    return {**body.model_dump(), "shifts": created_shifts}


@app.patch("/api/settings/locations/{location_id}")
def edit_location(location_id: str, body: LocationEditBody, user=Depends(current_user)):
    """Admin edit of a site's name and area. A disabled site can be edited too: the name
    does not change any attendance record."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        row = (
            c.execute(
                text("SELECT * FROM demo_locations WHERE id=:id AND company_id=:company" + row_lock()),
                {"id": location_id, "company": user["company_id"]},
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "Site not found")
        fields = [f for f in ("name", "area") if row[f] != getattr(body, f)]
        if fields:
            c.execute(
                text("UPDATE demo_locations SET name=:name,area=:area WHERE id=:id"),
                {"id": location_id, "name": body.name, "area": body.area},
            )
            audit(c, user, "settings.location.update", {"location_id": location_id, "fields": fields})
    return {"id": location_id, "name": body.name, "area": body.area}


@app.put("/api/settings/locations/{location_id}/shifts")
def replace_location_shifts(location_id: str, body: LocationShiftsBody, user=Depends(current_user)):
    """Replace a branch's shift timings. Display-only metadata: employee assignments,
    attendance cardinality, history and reports are untouched. Admin-only write; both
    roles read the timings through their existing scoped location lists."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        # Lock the parent row first (FOR UPDATE on PostgreSQL, where each request gets
        # its own connection): concurrent replacements and a concurrent boot backfill
        # serialize on this branch, so the read + delete + insert + mirror below is the
        # only writer of this branch's windows at a time, and the unique
        # (location_id, position) index rejects any remaining interleave loudly.
        # NOTE: SQLite demo mode serves all requests over one shared in-memory
        # connection (StaticPool), so overlapping requests interleave at the driver
        # level regardless of endpoint code - a pre-existing demo-mode limitation
        # that applies to every multi-statement endpoint, not specific to this one.
        require_location_access(c, user, location_id, lock=True)
        stored = [
            dict(r)
            for r in c.execute(
                text(
                    "SELECT id,label,shift_start,shift_end,position,active FROM demo_location_shifts "
                    "WHERE location_id=:id ORDER BY position"
                ),
                {"id": location_id},
            ).mappings()
        ]
        active = {r["id"]: r for r in stored if r["active"]}
        before = [{k: r[k] for k in ("id", "label", "shift_start", "shift_end")} for r in active.values()]
        for row in body.shifts:
            if row.id and row.id not in active:
                raise HTTPException(400, SHIFT_NOT_AT_SITE)
        kept = {row.id for row in body.shifts if row.id}
        retired, deleted = [], []
        for shift_id in active:
            if shift_id in kept:
                continue
            if shift_has_links(c, shift_id):
                # Records and guards point to this shift: keep it, but inactive, so history keeps its name.
                c.execute(text("UPDATE demo_location_shifts SET active=0 WHERE id=:id"), {"id": shift_id})
                c.execute(
                    text("UPDATE demo_employees SET default_shift_id=NULL WHERE default_shift_id=:id"), {"id": shift_id}
                )
                retired.append(shift_id)
            else:
                c.execute(text("DELETE FROM demo_location_shifts WHERE id=:id"), {"id": shift_id})
                deleted.append(shift_id)
        # Positions are unique for each site, inactive rows too. Move the rows out of the way
        # first, then give the active shifts 0..n-1 and the inactive ones the places after 1000.
        remaining = [r for r in stored if r["id"] not in deleted]
        for index, row in enumerate(remaining):
            c.execute(
                text("UPDATE demo_location_shifts SET position=:p WHERE id=:id"), {"p": 100000 + index, "id": row["id"]}
            )
        for position, row in enumerate(body.shifts):
            if row.id:
                c.execute(
                    text(
                        "UPDATE demo_location_shifts SET label=:label,shift_start=:start,shift_end=:end,position=:p "
                        "WHERE id=:id"
                    ),
                    {"label": row.label, "start": row.shift_start, "end": row.shift_end, "p": position, "id": row.id},
                )
            else:
                insert_shift_row(c, location_id, row, position)
        inactive = [r["id"] for r in remaining if not r["active"] or r["id"] in retired]
        for index, shift_id in enumerate(inactive):
            c.execute(
                text("UPDATE demo_location_shifts SET position=:p WHERE id=:id"), {"p": 1000 + index, "id": shift_id}
            )
        sync_legacy_shift_pair(c, location_id, body.shifts)
        after = active_shifts(c, location_id)
        audit(
            c,
            user,
            "settings.location.shifts",
            {"location_id": location_id, "before": before, "after": after, "inactive": retired},
        )
    return {"id": location_id, "shifts": after}


def shift_has_links(c, shift_id: str) -> bool:
    """True when an attendance record or a guard's usual shift points to this shift."""
    return bool(
        c.execute(text("SELECT 1 FROM demo_attendance_shifts WHERE shift_id=:id"), {"id": shift_id}).first()
        or c.execute(text("SELECT 1 FROM demo_employees WHERE default_shift_id=:id"), {"id": shift_id}).first()
    )


@app.delete("/api/settings/locations/{location_id}")
def disable_location(location_id: str, user=Depends(current_user)):
    """Admin disable. The branch stays (active=0): both roles still see it, greyed out, and
    attendance history is kept. Supervisor grants stay, so access resumes on re-enable."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        row = (
            c.execute(
                text("SELECT * FROM demo_locations WHERE id=:id AND active=1 AND company_id=:company" + row_lock()),
                {"id": location_id, "company": user["company_id"]},
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "Location not found")
        open_checkins = (
            c.execute(
                text("SELECT COUNT(*) FROM demo_attendance WHERE location_id=:id AND status='checked_in'"),
                {"id": location_id},
            ).scalar()
            or 0
        )
        if open_checkins:
            raise HTTPException(
                409,
                f"Cannot disable this site yet: {open_checkins} "
                + ("guard is" if open_checkins == 1 else "guards are")
                + " still checked in. Record the check-outs first. Attendance history is kept either way.",
            )
        c.execute(text("UPDATE demo_locations SET active=0 WHERE id=:id"), {"id": location_id})
        audit(c, user, "settings.location.disable", {"location_id": location_id, "name": row["name"]})
    return {"id": location_id, "status": "disabled"}


@app.post("/api/settings/locations/{location_id}/enable")
def enable_location(location_id: str, user=Depends(current_user)):
    """Admin re-enable of a disabled branch. Its employees stay assigned but disabled records
    keep their own state: an employee disabled one by one stays disabled until enabled."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        row = (
            c.execute(
                text("SELECT * FROM demo_locations WHERE id=:id AND active=0 AND company_id=:company" + row_lock()),
                {"id": location_id, "company": user["company_id"]},
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "Disabled location not found")
        c.execute(text("UPDATE demo_locations SET active=1 WHERE id=:id"), {"id": location_id})
        audit(c, user, "settings.location.enable", {"location_id": location_id, "name": row["name"]})
    return {"id": location_id, "status": "active"}


def generated_location_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return "loc-" + (slug or secrets.token_hex(4))


def unique_location_id(c, name: str) -> str:
    """A new site ID from the name that no company uses yet: loc-hsr-layout, loc-hsr-layout-2, …"""
    base = generated_location_id(name)[:36].rstrip("-")
    candidate, n = base, 1
    while c.execute(text("SELECT 1 FROM demo_locations WHERE id=:id"), {"id": candidate}).first():
        n += 1
        candidate = f"{base}-{n}"
    return candidate


@app.post("/api/settings/locations/import")
def import_locations(body: LocationImportBody, user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    reject_duplicate_import_ids([row.id for row in body.rows], "location")
    created = updated = 0
    with engine.begin() as c:
        for row in body.rows:
            location_id = row.id or generated_location_id(row.name)
            existing = (
                c.execute(text("SELECT * FROM demo_locations WHERE id=:id"), {"id": location_id}).mappings().first()
            )
            if existing and existing["company_id"] != user["company_id"]:
                raise HTTPException(409, f"Location ID {location_id} cannot be used. Choose another ID.")
            if existing:
                c.execute(
                    text("UPDATE demo_locations SET name=:name,area=:area,assigned_count=:count,active=1 WHERE id=:id"),
                    {"id": location_id, "name": row.name, "area": row.area, "count": row.assigned_count},
                )
                updated += 1
            else:
                c.execute(
                    text(
                        "INSERT INTO demo_locations (id,name,area,assigned_count,shift_start,shift_end,active,company_id) VALUES (:id,:name,:area,:count,NULL,NULL,1,:company)"
                    ),
                    {
                        "id": location_id,
                        "name": row.name,
                        "area": row.area,
                        "count": row.assigned_count,
                        "company": user["company_id"],
                    },
                )
                created += 1
        audit(c, user, "settings.location.import", {"created": created, "updated": updated})
    return {"created": created, "updated": updated}


@app.post("/api/settings/access")
def create_access(body: AccessBody, user=Depends(current_user)):
    """Create a supervisor login. Only the owner creates admin logins, on the owner screens."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    if body.role != "supervisor":
        raise HTTPException(403, "Only the owner can create admin accounts")
    with engine.begin() as c:
        if c.execute(text("SELECT 1 FROM demo_users WHERE id=:id"), {"id": body.id}).first():
            raise HTTPException(409, "User ID already exists")
        for location_id in body.location_ids:
            if not c.execute(
                text("SELECT 1 FROM demo_locations WHERE id=:id AND company_id=:company"),
                {"id": location_id, "company": user["company_id"]},
            ).first():
                raise HTTPException(404, f"Location not found: {location_id}")
        insert_user(c, body.id, body.name, body.role, body.password, user["company_id"])
        if body.role == "supervisor":
            for location_id in body.location_ids:
                c.execute(
                    text("INSERT INTO demo_user_locations VALUES (:user,:location)"),
                    {"user": body.id, "location": location_id},
                )
        audit(c, user, "settings.access.create", {"id": body.id, "role": body.role, "location_ids": body.location_ids})
    return {"id": body.id, "name": body.name, "role": body.role, "location_ids": body.location_ids}


def supervisor_row(c, user_id: str, company_id: str, active: int | None = None, lock: bool = False):
    """Load a user for access management. Supervisor-only by design: admin account
    management is out of scope for these endpoints.

    The lock is taken on the base user row alone, and the disabled marker is read by a
    separate statement AFTER lock acquisition. Filtering with a LEFT JOIN predicate
    instead would evaluate the join on the pre-wait snapshot under READ COMMITTED: two
    concurrent disables could both pass the filter, and the second would proceed on the
    stale join result and duplicate-insert the marker.
    """
    lock_sql = " FOR UPDATE" if lock and engine.dialect.name != "sqlite" else ""
    row = (
        c.execute(
            text(f"SELECT u.* FROM demo_users u WHERE u.id=:id AND u.company_id=:company{lock_sql}"),
            {"id": user_id, "company": company_id},
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "Supervisor not found")
    if row["role"] != "supervisor":
        raise HTTPException(400, "Only supervisor accounts can be changed here")
    if active is not None:
        disabled = (
            c.execute(text("SELECT 1 FROM demo_disabled_users WHERE user_id=:id"), {"id": user_id}).first() is not None
        )
        if disabled == bool(active):
            raise HTTPException(404, "Supervisor not found")
    return row


def grant_site_ids(c, user_id: str) -> list[str]:
    return [
        r[0]
        for r in c.execute(
            text("SELECT location_id FROM demo_user_locations WHERE user_id=:id ORDER BY location_id"), {"id": user_id}
        )
    ]


def unsupervised_sites(c, site_ids: list[str]) -> list[str]:
    """Sites left without any active supervisor. A warning, never a block: an admin may
    deliberately run a site unsupervised, and attendance history is unaffected."""
    left = []
    for site_id in site_ids:
        covered = c.execute(
            text(
                "SELECT 1 FROM demo_user_locations g JOIN demo_users u ON u.id=g.user_id "
                "LEFT JOIN demo_disabled_users d ON d.user_id=u.id "
                "WHERE g.location_id=:loc AND u.role='supervisor' AND d.user_id IS NULL"
            ),
            {"loc": site_id},
        ).first()
        if not covered:
            left.append(site_id)
    return left


@app.patch("/api/settings/access/{user_id}/locations")
def update_access_locations(user_id: str, body: AccessLocationsBody, user=Depends(current_user)):
    """Admin edit of an existing supervisor's site coverage. Grants are replaced in one
    transaction and read live by every scoped query, so the change applies on the
    supervisor's next request. Attendance rows reference locations, not supervisors,
    so history, reports and exports are untouched."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        # Lock the user row: grants are replaced as DELETE+INSERT, and two concurrent edits
        # under READ COMMITTED could otherwise interleave into a union of both edits (or a
        # unique violation). The lock makes per-user replacements strictly serialized, so
        # the last committer's set is exactly what remains.
        supervisor_row(c, user_id, user["company_id"], lock=True)
        after = list(dict.fromkeys(body.location_ids))
        for location_id in after:
            if not c.execute(
                text("SELECT 1 FROM demo_locations WHERE id=:id AND company_id=:company"),
                {"id": location_id, "company": user["company_id"]},
            ).first():
                raise HTTPException(404, f"Location not found: {location_id}")
        before = grant_site_ids(c, user_id)
        c.execute(text("DELETE FROM demo_user_locations WHERE user_id=:id"), {"id": user_id})
        for location_id in after:
            c.execute(
                text("INSERT INTO demo_user_locations VALUES (:user,:location)"),
                {"user": user_id, "location": location_id},
            )
        audit(c, user, "settings.access.locations", {"id": user_id, "before": before, "after": after})
        unsupervised = unsupervised_sites(c, sorted(set(before) | set(after)))
    return {"id": user_id, "location_ids": after, "unsupervised": unsupervised}


@app.delete("/api/settings/access/{user_id}")
def disable_access(user_id: str, user=Depends(current_user)):
    """Admin disable of a departing supervisor's login. The account, site grants and all
    history stay (enable restores coverage as it was); sessions are revoked immediately
    and sign-in is blocked. current_user also re-checks the flag on every request, so a
    session that survives revocation is still rejected."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    if user_id == user["id"]:
        raise HTTPException(400, "You cannot disable your own account")
    with engine.begin() as c:
        row = supervisor_row(c, user_id, user["company_id"], active=1, lock=True)
        sites = grant_site_ids(c, user_id)
        c.execute(
            text("INSERT INTO demo_disabled_users VALUES (:id,:at,:by)"),
            {"id": user_id, "at": utcnow().isoformat(), "by": user["id"]},
        )
        c.execute(text("DELETE FROM demo_sessions WHERE user_id=:id"), {"id": user_id})
        audit(c, user, "settings.access.disable", {"id": user_id, "name": row["name"], "location_ids": sites})
        unsupervised = unsupervised_sites(c, sites)
    return {"id": user_id, "status": "disabled", "unsupervised": unsupervised}


class PasswordResetBody(BaseModel):
    password: str = Field(min_length=8, max_length=100)


@app.post("/api/settings/access/{user_id}/password")
def reset_access_password(user_id: str, body: PasswordResetBody, user=Depends(current_user)):
    """An admin sets a new password for a supervisor of their own company. Supervisors only:
    admin accounts, other companies and the owner are refused. The supervisor's sessions end
    in the same transaction. The password is never logged, audited or returned."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        row = supervisor_row(c, user_id, user["company_id"], lock=True)
        salt = secrets.token_hex(16)
        c.execute(
            text("UPDATE demo_users SET salt=:salt, password=:password WHERE id=:id AND company_id=:company"),
            {
                "salt": salt,
                "password": password_hash(body.password, salt),
                "id": user_id,
                "company": user["company_id"],
            },
        )
        c.execute(text("DELETE FROM demo_sessions WHERE user_id=:id"), {"id": user_id})
        audit(c, user, "settings.access.password_reset", {"id": user_id, "name": row["name"]})
    login_throttle_clear(user_id.strip().lower())
    return {"id": user_id, "status": "password_reset"}


@app.post("/api/settings/access/{user_id}/enable")
def enable_access(user_id: str, user=Depends(current_user)):
    """Re-enable a disabled supervisor. Site grants were kept, so coverage resumes exactly
    as before the disable; the supervisor signs in with their existing password."""
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    with engine.begin() as c:
        row = supervisor_row(c, user_id, user["company_id"], active=0, lock=True)
        c.execute(text("DELETE FROM demo_disabled_users WHERE user_id=:id"), {"id": user_id})
        # Purge any session row that somehow outlived the disabled window, so no token
        # minted before or during it can revive on re-enable. Login already serializes
        # with disable on the user row lock; this keeps the guarantee independent of how
        # any future code path creates sessions.
        c.execute(text("DELETE FROM demo_sessions WHERE user_id=:id"), {"id": user_id})
        audit(c, user, "settings.access.enable", {"id": user_id, "name": row["name"]})
    return {"id": user_id, "status": "active"}


# ---------------------------------------------------------------------------
# Owner (platform) routes. Only an account with the owner role passes owner_user.
# The owner creates companies and company admins. These routes never return
# attendance, employee or report data. To work inside one company, the owner
# selects it with the X-Company-Id header on the normal company routes.
# ---------------------------------------------------------------------------
class OwnerSetupBody(BaseModel):
    token: str = Field(min_length=8, max_length=200)
    id: str = Field(min_length=3, max_length=80)
    name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=10, max_length=100)


class CompanyBody(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    address: str | None = Field(default=None, max_length=200)
    contact_person: str | None = Field(default=None, max_length=100)
    contact_phone: str | None = Field(default=None, max_length=30)


COMPANY_DETAIL_FIELDS = ("address", "contact_person", "contact_phone")


def clean_detail(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


class CompanyAdminBody(BaseModel):
    id: str = Field(min_length=3, max_length=80)
    name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=8, max_length=100)


def company_or_404(c, company_id: str):
    row = c.execute(text("SELECT * FROM demo_companies WHERE id=:id"), {"id": company_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Company not found")
    return row


@app.post("/api/owner/setup")
def owner_setup(body: OwnerSetupBody):
    """Create the first owner. Works once, and only when the host has set OWNER_SETUP_TOKEN.

    The password is typed by the owner into this request. It is never sent in a chat.
    """
    expected = os.environ.get("OWNER_SETUP_TOKEN", "")
    login_throttle_check("owner-setup")
    if not expected or not hmac.compare_digest(body.token.encode(), expected.encode()):
        login_throttle_record("owner-setup")
        raise HTTPException(403, "Setup is not available")
    with engine.begin() as c:
        if c.execute(text("SELECT 1 FROM demo_users WHERE role='owner'")).first():
            raise HTTPException(409, "An owner already exists")
        if c.execute(text("SELECT 1 FROM demo_users WHERE id=:id"), {"id": body.id}).first():
            raise HTTPException(409, "User ID already exists")
        try:
            with c.begin_nested():
                insert_user(c, body.id, body.name, "owner", body.password, None)
        except IntegrityError:
            raise HTTPException(409, "An owner already exists") from None
        audit(c, {"id": body.id}, "owner.setup", {"id": body.id}, company_id="platform")
    login_throttle_clear("owner-setup")
    return {"id": body.id, "role": "owner"}


@app.get("/api/owner/companies")
def owner_companies(owner=Depends(owner_user)):
    with engine.connect() as c:
        rows = [
            dict(r)
            for r in c.execute(
                text(
                    "SELECT id,name,active,created_at,address,contact_person,contact_phone FROM demo_companies ORDER BY name"
                )
            ).mappings()
        ]
        for row in rows:
            counts = {"company": row["id"]}
            row["admins"] = c.execute(
                text("SELECT COUNT(*) FROM demo_users WHERE company_id=:company AND role='admin'"), counts
            ).scalar()
            row["supervisors"] = c.execute(
                text("SELECT COUNT(*) FROM demo_users WHERE company_id=:company AND role='supervisor'"), counts
            ).scalar()
            row["locations"] = c.execute(
                text("SELECT COUNT(*) FROM demo_locations WHERE company_id=:company"), counts
            ).scalar()
    return {"companies": rows}


@app.post("/api/owner/companies")
def owner_create_company(body: CompanyBody, owner=Depends(owner_user)):
    slug = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "company"
    with engine.begin() as c:
        company_id = "co-" + slug[:30]
        if c.execute(text("SELECT 1 FROM demo_companies WHERE id=:id"), {"id": company_id}).first():
            company_id = f"{company_id}-{secrets.token_hex(3)}"
        c.execute(
            text(
                "INSERT INTO demo_companies (id,name,active,created_at,created_by,address,contact_person,contact_phone) "
                "VALUES (:id,:name,1,:at,:by,:address,:contact_person,:contact_phone)"
            ),
            {
                "id": company_id,
                "name": body.name.strip(),
                "at": utcnow().isoformat(),
                "by": owner["id"],
                **{f: clean_detail(getattr(body, f)) for f in COMPANY_DETAIL_FIELDS},
            },
        )
        audit(
            c,
            owner,
            "owner.company.create",
            {"company_id": company_id, "name": body.name.strip()},
            company_id=company_id,
        )
    return {"id": company_id, "name": body.name.strip(), "active": 1}


@app.patch("/api/owner/companies/{company_id}")
def owner_update_company(company_id: str, body: CompanyBody, owner=Depends(owner_user)):
    """Edit the company name and the optional details. Only company-level text changes here;
    no attendance, employee or location data is touched."""
    name = body.name.strip()
    with engine.begin() as c:
        row = company_or_404(c, company_id)
        details = {f: clean_detail(getattr(body, f)) for f in COMPANY_DETAIL_FIELDS}
        changed = [f for f in COMPANY_DETAIL_FIELDS if (row.get(f) if isinstance(row, dict) else row[f]) != details[f]]
        c.execute(
            text(
                "UPDATE demo_companies SET name=:name, address=:address, contact_person=:contact_person, contact_phone=:contact_phone WHERE id=:id"
            ),
            {"name": name, "id": company_id, **details},
        )
        if row["name"] != name:
            audit(c, owner, "owner.company.rename", {"before": row["name"], "after": name}, company_id=company_id)
        if changed:
            audit(c, owner, "owner.company.details", {"fields": ", ".join(changed)}, company_id=company_id)
    return {"id": company_id, "name": name, **details}


@app.post("/api/owner/companies/{company_id}/disable")
def owner_disable_company(company_id: str, owner=Depends(owner_user)):
    """Pause a company. Its people cannot sign in and open sessions end. All data stays."""
    with engine.begin() as c:
        company_or_404(c, company_id)
        c.execute(text("UPDATE demo_companies SET active=0 WHERE id=:id"), {"id": company_id})
        c.execute(
            text("DELETE FROM demo_sessions WHERE user_id IN (SELECT id FROM demo_users WHERE company_id=:id)"),
            {"id": company_id},
        )
        audit(c, owner, "owner.company.disable", {"company_id": company_id}, company_id=company_id)
    return {"id": company_id, "status": "paused"}


@app.post("/api/owner/companies/{company_id}/enable")
def owner_enable_company(company_id: str, owner=Depends(owner_user)):
    with engine.begin() as c:
        company_or_404(c, company_id)
        c.execute(text("UPDATE demo_companies SET active=1 WHERE id=:id"), {"id": company_id})
        audit(c, owner, "owner.company.enable", {"company_id": company_id}, company_id=company_id)
    return {"id": company_id, "status": "active"}


@app.get("/api/owner/companies/{company_id}/admins")
def owner_company_admins(company_id: str, owner=Depends(owner_user)):
    with engine.connect() as c:
        company_or_404(c, company_id)
        rows = [
            dict(r)
            for r in c.execute(
                text(
                    "SELECT u.id,u.name,CASE WHEN d.user_id IS NULL THEN 1 ELSE 0 END AS active "
                    "FROM demo_users u LEFT JOIN demo_disabled_users d ON d.user_id=u.id "
                    "WHERE u.company_id=:company AND u.role='admin' ORDER BY u.id"
                ),
                {"company": company_id},
            ).mappings()
        ]
    return {"admins": rows}


@app.post("/api/owner/companies/{company_id}/admins")
def owner_create_admin(company_id: str, body: CompanyAdminBody, owner=Depends(owner_user)):
    """The only way to create an admin login. A company can have many admins."""
    with engine.begin() as c:
        company_or_404(c, company_id)
        if c.execute(text("SELECT 1 FROM demo_users WHERE id=:id"), {"id": body.id}).first():
            raise HTTPException(409, "User ID already exists")
        insert_user(c, body.id, body.name, "admin", body.password, company_id)
        audit(c, owner, "owner.admin.create", {"id": body.id, "company_id": company_id}, company_id=company_id)
    return {"id": body.id, "name": body.name, "role": "admin", "company_id": company_id}


def company_admin_row(c, user_id: str):
    row = c.execute(text("SELECT * FROM demo_users WHERE id=:id AND role='admin'"), {"id": user_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Admin not found")
    return row


@app.post("/api/owner/admins/{user_id}/disable")
def owner_disable_admin(user_id: str, owner=Depends(owner_user)):
    with engine.begin() as c:
        row = company_admin_row(c, user_id)
        if c.execute(text("SELECT 1 FROM demo_disabled_users WHERE user_id=:id"), {"id": user_id}).first():
            raise HTTPException(409, "This admin is already disabled")
        c.execute(
            text("INSERT INTO demo_disabled_users VALUES (:id,:at,:by)"),
            {"id": user_id, "at": utcnow().isoformat(), "by": owner["id"]},
        )
        c.execute(text("DELETE FROM demo_sessions WHERE user_id=:id"), {"id": user_id})
        audit(c, owner, "owner.admin.disable", {"id": user_id}, company_id=row["company_id"])
    return {"id": user_id, "status": "disabled"}


@app.post("/api/owner/admins/{user_id}/enable")
def owner_enable_admin(user_id: str, owner=Depends(owner_user)):
    with engine.begin() as c:
        row = company_admin_row(c, user_id)
        if not c.execute(text("SELECT 1 FROM demo_disabled_users WHERE user_id=:id"), {"id": user_id}).first():
            raise HTTPException(409, "This admin is already active")
        c.execute(text("DELETE FROM demo_disabled_users WHERE user_id=:id"), {"id": user_id})
        c.execute(text("DELETE FROM demo_sessions WHERE user_id=:id"), {"id": user_id})
        audit(c, owner, "owner.admin.enable", {"id": user_id}, company_id=row["company_id"])
    return {"id": user_id, "status": "active"}


# The frontend is three static files: this HTML shell plus its stylesheet and script below.
# The shell references the assets with a content fingerprint (?v=...) so a deploy that
# changes them gets a fresh URL, and the shell itself is no-cache so clients always
# pick up the current fingerprint.
def _asset_version(*paths: Path) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


ASSET_VERSION = _asset_version(ROOT / "attendance-app.js", ROOT / "attendance-app.css")


@app.get("/")
def landing():
    """Use the same app entry for a bare-domain visit."""
    return RedirectResponse("/app", status_code=307)


@app.get("/legacy", include_in_schema=False)
def frontend():
    """The old app. It moved from /app, so the React app can answer on /app."""
    html = (ROOT / "attendance-app.html").read_text(encoding="utf-8")
    html = html.replace('href="/attendance-app.css"', f'href="/attendance-app.css?v={ASSET_VERSION}"')
    html = html.replace('src="/attendance-app.js"', f'src="/attendance-app.js?v={ASSET_VERSION}"')
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/attendance-app.css")
def frontend_css():
    return FileResponse(ROOT / "attendance-app.css", media_type="text/css")


@app.get("/attendance-app.js")
def frontend_js():
    return FileResponse(ROOT / "attendance-app.js", media_type="text/javascript")


# The React app in frontend/ builds into frontend/dist. FastAPI serves it at /next and at /app
# while the screens move from the old app. The old app stays at /legacy. Vite gives the files in assets/ hashed names, so they can be
# cached for a long time. Other paths are client routes, so they get index.html (no-cache).
NEXT_DIST = ROOT / "frontend" / "dist"


@app.get("/next", include_in_schema=False)
@app.get("/next/{path:path}", include_in_schema=False)
def next_frontend(path: str = ""):
    dist = NEXT_DIST.resolve()
    index = dist / "index.html"
    if not index.is_file():
        raise HTTPException(404, "The new app is not built yet")
    if path:
        target = (dist / path).resolve()
        if target.is_relative_to(dist) and target.is_file():
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(target, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            raise HTTPException(404, "File not found")
    return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-cache"})


@app.get("/app", include_in_schema=False)
@app.get("/app/{path:path}", include_in_schema=False)
def app_frontend(path: str = ""):
    """Serve the React app at /app. Without a build (for example in a local run), serve the old app."""
    if not (NEXT_DIST / "index.html").is_file():
        return frontend()
    return next_frontend(path)
