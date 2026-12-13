"""Strict check-in rule: no check-in at a site while an earlier shift has missed check-outs (no grace)."""

import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import demo_app
import pytest
from demo_app import app, engine, missed_checkouts
from demo_db import LOCAL_TZ
from fastapi.testclient import TestClient
from sqlalchemy import text

client = TestClient(app)
DAY = date(2026, 5, 20)


def at(hhmm, offset=0):
    h, m = (int(p) for p in hhmm.split(":"))
    return datetime.combine(DAY + timedelta(days=offset), datetime.min.time(), tzinfo=LOCAL_TZ).replace(
        hour=h, minute=m
    )


@pytest.fixture()
def site():
    tag = uuid.uuid4().hex[:6]
    ids = {"loc": "loc-strict-" + tag, "shift": "sh-strict-" + tag, "a": "e-a-" + tag, "b": "e-b-" + tag}
    with engine.begin() as c:
        company = c.execute(text("SELECT company_id FROM demo_users WHERE id='admin.demo'")).scalar()
        c.execute(
            text(
                "INSERT INTO demo_locations (id,name,area,assigned_count,active,company_id) VALUES (:i,'Strict site','x',2,1,:c)"
            ),
            {"i": ids["loc"], "c": company},
        )
        c.execute(
            text(
                "INSERT INTO demo_location_shifts (id,location_id,label,shift_start,shift_end,position,active) VALUES (:s,:l,'Day','08:00','20:00',0,1)"
            ),
            {"s": ids["shift"], "l": ids["loc"]},
        )
        for k in ("a", "b"):
            c.execute(
                text(
                    "INSERT INTO demo_employees (id,name,phone,role,location_id,active,company_id) VALUES (:i,:n,'1','Guard',:l,1,:c)"
                ),
                {"i": ids[k], "n": "Guard " + k.upper(), "l": ids["loc"], "c": company},
            )
    yield ids
    with engine.begin() as c:
        c.execute(
            text(
                "DELETE FROM demo_attendance_shifts WHERE attendance_id IN (SELECT id FROM demo_attendance WHERE location_id=:l)"
            ),
            {"l": ids["loc"]},
        )
        c.execute(text("DELETE FROM demo_attendance WHERE location_id=:l"), {"l": ids["loc"]})
        c.execute(text("DELETE FROM demo_employees WHERE location_id=:l"), {"l": ids["loc"]})
        c.execute(text("DELETE FROM demo_location_shifts WHERE location_id=:l"), {"l": ids["loc"]})
        c.execute(text("DELETE FROM demo_locations WHERE id=:l"), {"l": ids["loc"]})


def open_record(ids, who, check_in):
    rid = uuid.uuid4().hex[:12]
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO demo_attendance (id,employee_id,location_id,day,status,check_in,check_out,source) VALUES (:i,:e,:l,:d,'checked_in',:ci,NULL,'t')"
            ),
            {
                "i": rid,
                "e": ids[who],
                "l": ids["loc"],
                "d": DAY.isoformat(),
                "ci": check_in.astimezone(timezone.utc).isoformat(),
            },
        )
        c.execute(
            text(
                "INSERT INTO demo_attendance_shifts (attendance_id,shift_id,shift_label,shift_start,shift_end) VALUES (:i,:s,'Day','08:00','20:00')"
            ),
            {"i": rid, "s": ids["shift"]},
        )


def test_open_guard_is_not_missed_before_shift_end(site):
    open_record(site, "a", at("08:05"))
    with engine.connect() as c:
        assert missed_checkouts(c, site["loc"], at("19:59")) == []


def test_open_guard_is_missed_right_after_shift_end(site):
    open_record(site, "a", at("08:05"))
    with engine.connect() as c:
        got = missed_checkouts(c, site["loc"], at("20:01"))
    assert [m["employee_id"] for m in got] == [site["a"]]


def test_checkin_is_blocked_while_a_checkout_is_missing(site, monkeypatch):
    open_record(site, "a", at("08:05"))
    monkeypatch.setattr(demo_app, "checkin_now", lambda: at("20:10").astimezone(timezone.utc))
    token = client.post("/api/login", json={"username": "admin.demo", "password": "demo123"}).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    r = client.post(
        "/api/attendance/checkin", json={"employee_id": site["b"], "location_id": site["loc"]}, headers=headers
    )
    assert r.status_code == 409
    assert "Guard A" in r.json()["detail"]
    listing = client.get("/api/attendance", params={"location_id": site["loc"]}, headers=headers).json()
    assert "missed_checkouts" in listing
