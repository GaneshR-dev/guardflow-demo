"""One-time import of a data snapshot into this instance.

Open only while the instance still holds sample data. It closes for good after one run.
The snapshot is sent by the operator over HTTPS and is never stored in the repo.
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timezone

from demo_db import engine
from demo_security import password_hash
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text

# Parents first. Reminder settings stay: they hold push keys and subscriptions.
ORDER = [
    "demo_companies",
    "demo_locations",
    "demo_location_shifts",
    "demo_users",
    "demo_user_locations",
    "demo_disabled_users",
    "demo_employees",
    "demo_attendance",
    "demo_attendance_shifts",
    "demo_audit",
    "demo_audit_scope",
]
RESET_ALSO = [
    "demo_sessions",
    "demo_login_attempts",
    "demo_shift_reminder_cfg",
    "demo_reminder_sent",
    "demo_reminder_overrides",
    "demo_reminder_settings",
    "demo_reminder_roles",
    "demo_leaves",
    "demo_notifications",
]
FLAG = "live_import_done"
# The import route stays closed unless this variable holds a key. Set it only on an instance that may
# still be imported into, and send the same value in the X-Import-Key header. Without the variable the
# route answers 404 and does nothing, so a live instance can never be wiped by a stray call.
IMPORT_KEY_ENV = "IMPORT_KEY"


def remove_other_sites() -> None:
    """Owner decision (Dec 9): this instance keeps only the site Global Village. Runs once, after the import.

    Removes the other sites with their shifts, attendance records, prices, rules and access links.
    Guards of those sites stay, with no site (test guards named "ZZ ..." are removed with their records).
    """
    keep = "loc-global-village"
    with engine.begin() as c:
        if c.execute(text("SELECT 1 FROM demo_reminder_keys WHERE name='other_sites_removed'")).first():
            return
        if not c.execute(text("SELECT 1 FROM demo_reminder_keys WHERE name=:n"), {"n": FLAG}).first():
            return
        gone = [r[0] for r in c.execute(text("SELECT id FROM demo_locations WHERE id<>:k"), {"k": keep})]
        test_guards = [r[0] for r in c.execute(text("SELECT id FROM demo_employees WHERE name LIKE 'ZZ %'"))]
        for g in test_guards:
            c.execute(text("DELETE FROM demo_employee_type WHERE employee_id=:g"), {"g": g})
            c.execute(
                text(
                    "DELETE FROM demo_attendance_actual WHERE attendance_id IN (SELECT id FROM demo_attendance WHERE employee_id=:g)"
                ),
                {"g": g},
            )
            c.execute(
                text(
                    "DELETE FROM demo_attendance_shifts WHERE attendance_id IN (SELECT id FROM demo_attendance WHERE employee_id=:g)"
                ),
                {"g": g},
            )
            c.execute(text("DELETE FROM demo_attendance WHERE employee_id=:g"), {"g": g})
            c.execute(text("DELETE FROM demo_employees WHERE id=:g"), {"g": g})
        for loc in gone:
            p = {"l": loc}
            c.execute(
                text(
                    "DELETE FROM demo_attendance_actual WHERE attendance_id IN (SELECT id FROM demo_attendance WHERE location_id=:l)"
                ),
                p,
            )
            c.execute(
                text(
                    "DELETE FROM demo_attendance_shifts WHERE attendance_id IN (SELECT id FROM demo_attendance WHERE location_id=:l)"
                ),
                p,
            )
            c.execute(text("DELETE FROM demo_attendance WHERE location_id=:l"), p)
            c.execute(text("UPDATE demo_employees SET location_id=NULL,default_shift_id=NULL WHERE location_id=:l"), p)
            for table in (
                "demo_location_shifts",
                "demo_user_locations",
                "demo_site_billing",
                "demo_site_prices",
                "demo_site_rules",
            ):
                c.execute(text(f"DELETE FROM {table} WHERE location_id=:l"), p)
            c.execute(text("DELETE FROM demo_locations WHERE id=:l"), p)
        c.execute(text("INSERT INTO demo_reminder_keys (name,value) VALUES ('other_sites_removed','1')"))


def remove_orphan_alerts() -> None:
    """Cleanup (Dec 10): an alert that points at a shift that no longer exists is removed. Runs once.

    The inbox held an auto check-out alert of a test site that the earlier cleanup deleted. Nothing can
    act on such an alert: its shift is gone. Alerts without a shift, and alerts of a shift that still
    exists, stay.
    """
    with engine.begin() as c:
        if c.execute(text("SELECT 1 FROM demo_reminder_keys WHERE name='orphan_alerts_removed'")).first():
            return
        if not c.execute(text("SELECT 1 FROM demo_reminder_keys WHERE name=:n"), {"n": FLAG}).first():
            return
        c.execute(
            text(
                "DELETE FROM demo_notifications WHERE shift_id IS NOT NULL "
                "AND shift_id NOT IN (SELECT id FROM demo_location_shifts)"
            )
        )
        c.execute(text("INSERT INTO demo_reminder_keys (name,value) VALUES ('orphan_alerts_removed','1')"))


def restore_admin_demo_password() -> None:
    """Owner decision: admin.demo keeps the same password as the source instance. Runs once."""
    with engine.begin() as c:
        if c.execute(text("SELECT 1 FROM demo_reminder_keys WHERE name='admin_demo_restored'")).first():
            return
        if not c.execute(text("SELECT 1 FROM demo_reminder_keys WHERE name=:n"), {"n": FLAG}).first():
            return
        salt = secrets.token_hex(16)
        c.execute(
            text("UPDATE demo_users SET salt=:s,password=:p WHERE id='admin.demo'"),
            {"s": salt, "p": password_hash("demo123", salt)},
        )
        c.execute(text("DELETE FROM demo_sessions WHERE user_id='admin.demo'"))
        c.execute(text("INSERT INTO demo_reminder_keys (name,value) VALUES ('admin_demo_restored','1')"))


def build_router(current_user):
    restore_admin_demo_password()
    remove_other_sites()
    remove_orphan_alerts()
    router = APIRouter()

    @router.post("/api/admin/import-snapshot")
    async def import_snapshot(request: Request, user=Depends(current_user)):
        key = os.environ.get(IMPORT_KEY_ENV, "").strip()
        if not key:
            raise HTTPException(404, "Not Found")
        if not secrets.compare_digest(request.headers.get("x-import-key", ""), key):
            raise HTTPException(403, "Forbidden")
        if user["role"] != "admin":
            raise HTTPException(403, "Admins only")
        payload = await request.json()
        with engine.begin() as c:
            if c.execute(text("SELECT 1 FROM demo_reminder_keys WHERE name=:n"), {"n": FLAG}).first():
                raise HTTPException(409, "The import already ran")
            for t in RESET_ALSO + ORDER[::-1]:
                c.execute(text(f"DELETE FROM {t}"))
            counts = {}
            for t in ORDER:
                rows = payload.get(t) or []
                for r in rows:
                    cols = list(r.keys())
                    c.execute(
                        text(f"INSERT INTO {t} ({','.join(cols)}) VALUES ({','.join(':' + k for k in cols)})"),
                        r,
                    )
                counts[t] = len(rows)
            c.execute(
                text("INSERT INTO demo_reminder_keys (name,value) VALUES (:n,:v)"),
                {"n": FLAG, "v": datetime.now(timezone.utc).isoformat() + secrets.token_hex(2)},
            )
        return {"imported": counts}

    @router.post("/api/admin/replace-sample-password")
    async def replace_sample_password(request: Request, user=Depends(current_user)):
        """Works only while this account still has the public sample password. Then it never works again."""
        body = await request.json()
        new = str(body.get("password") or "")
        if len(new) < 12 or len(new) > 100:
            raise HTTPException(422, "Use 12 to 100 characters")
        with engine.begin() as c:
            row = c.execute(text("SELECT salt,password FROM demo_users WHERE id=:u"), {"u": user["id"]}).first()
            if not row or row[1] != password_hash("demo123", row[0]):
                raise HTTPException(409, "Not a sample password")
            salt = secrets.token_hex(16)
            c.execute(
                text("UPDATE demo_users SET salt=:s,password=:p WHERE id=:u"),
                {"s": salt, "p": password_hash(new, salt), "u": user["id"]},
            )
            c.execute(text("DELETE FROM demo_sessions WHERE user_id=:u"), {"u": user["id"]})
        return {"ok": True}

    return router
