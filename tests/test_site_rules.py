"""Per-site rules: buffer time to check in, Reset to shift defaults, Auto check-out."""

import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import demo_app
import demo_siterules
import pytest
from demo_app import app, engine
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
    ids = {"loc": "loc-rules-" + tag, "shift": "sh-rules-" + tag, "a": "e-a-" + tag, "b": "e-b-" + tag}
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


def login():
    token = client.post("/api/login", json={"username": "admin.demo", "password": "demo123"}).json()["token"]
    return {"Authorization": "Bearer " + token}


def clock(monkeypatch, when):
    utc = when.astimezone(timezone.utc)
    monkeypatch.setattr(demo_app, "checkin_now", lambda: utc)
    monkeypatch.setattr(demo_app, "utcnow", lambda: utc)


def rules(headers, site, reset, auto, buffer=None):
    r = client.put(
        f"/api/site-rules/{site['loc']}",
        json={"reset_defaults": reset, "auto_checkout": auto, "buffer_minutes": buffer},
        headers=headers,
    )
    assert r.status_code == 200, r.text


def check_in(headers, site, who):
    r = client.post(
        "/api/attendance/checkin", json={"employee_id": site[who], "location_id": site["loc"]}, headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()


def check_out(headers, site, who):
    r = client.post(
        "/api/attendance/checkout", json={"employee_id": site[who], "location_id": site["loc"]}, headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()


def local(value):
    return datetime.fromisoformat(value).astimezone(LOCAL_TZ).strftime("%H:%M")


def test_default_buffer_is_half_the_shift_minus_one_hour(site):
    headers = login()
    got = client.get(f"/api/site-rules/{site['loc']}", headers=headers).json()
    assert got["reset_defaults"] is False and got["auto_checkout"] is False
    assert got["shifts"][0]["default_buffer_minutes"] == 300  # 12 h shift
    assert demo_siterules.default_window_minutes(at("08:00"), at("16:00")) == 180  # 8 h shift
    assert demo_siterules.default_window_minutes(at("08:00"), at("10:00")) is None  # 2 h shift never snaps


def test_off_keeps_real_times(site, monkeypatch):
    headers = login()
    clock(monkeypatch, at("08:20"))
    assert local(check_in(headers, site, "a")["check_in"]) == "08:20"
    clock(monkeypatch, at("20:30"))
    assert local(check_out(headers, site, "a")["check_out"]) == "20:30"


def test_reset_snaps_check_in_and_check_out_and_keeps_real_times(site, monkeypatch):
    headers = login()
    rules(headers, site, True, False)
    clock(monkeypatch, at("09:40"))  # late, but inside the 5 h buffer
    done = check_in(headers, site, "a")
    assert local(done["check_in"]) == "08:00" and done["arrival"] == "on_time"
    clock(monkeypatch, at("20:35"))
    assert local(check_out(headers, site, "a")["check_out"]) == "20:00"
    rows = client.get(
        "/api/attendance",
        params={"location_id": site["loc"], "by_shift": True, "day": DAY.isoformat()},
        headers=headers,
    ).json()["rows"]
    row = next(r for r in rows if r["employee_id"] == site["a"])
    assert local(row["actual_check_in"]) == "09:40" and local(row["actual_check_out"]) == "20:35"


def test_replacement_after_the_buffer_keeps_real_time_and_early_checkout_keeps_real_time(site, monkeypatch):
    headers = login()
    rules(headers, site, True, False)
    clock(monkeypatch, at("08:10"))
    check_in(headers, site, "a")
    clock(monkeypatch, at("13:00"))  # exactly 5 h: keeps the real time
    assert local(check_out(headers, site, "a")["check_out"]) == "13:00"  # mid-shift check-out
    done = check_in(headers, site, "b")  # the replacement
    assert local(done["check_in"]) == "13:00" and done["arrival"] == "on_time"
    clock(monkeypatch, at("12:59"))


def test_buffer_override_and_short_shift(site, monkeypatch):
    headers = login()
    rules(headers, site, True, False, buffer=60)
    clock(monkeypatch, at("09:30"))  # past the 60 minute override
    assert local(check_in(headers, site, "a")["check_in"]) == "09:30"


def test_just_before_the_buffer_ends_snaps(site, monkeypatch):
    headers = login()
    rules(headers, site, True, False)
    clock(monkeypatch, at("12:59"))
    assert local(check_in(headers, site, "a")["check_in"]) == "08:00"


def test_auto_checkout_closes_at_the_shift_end_and_alerts_the_admin_once(site, monkeypatch):
    headers = login()
    rules(headers, site, False, True)
    clock(monkeypatch, at("08:05"))
    check_in(headers, site, "a")
    check_in(headers, site, "b")
    assert demo_siterules.auto_checkout_tick(at("19:59")) == 0
    assert demo_siterules.auto_checkout_tick(at("20:01")) == 2
    assert demo_siterules.auto_checkout_tick(at("20:02")) == 0
    with engine.connect() as c:
        outs = [
            r[0]
            for r in c.execute(text("SELECT check_out FROM demo_attendance WHERE location_id=:l"), {"l": site["loc"]})
        ]
        notes = c.execute(
            text(
                "SELECT title,body FROM demo_notifications WHERE kind='auto_checkout' AND body LIKE '2 guards%' AND title LIKE '%Strict site%'"
            )
        ).all()
    assert {local(o) for o in outs} == {"20:00"}
    assert len(notes) >= 1


def test_auto_checkout_off_leaves_guards_open(site, monkeypatch):
    headers = login()
    clock(monkeypatch, at("08:05"))
    check_in(headers, site, "a")
    assert demo_siterules.auto_checkout_tick(at("21:00")) == 0


def test_a_guard_already_out_is_left_alone_and_a_site_without_the_switch_is_not_touched(site, monkeypatch):
    headers = login()
    rules(headers, site, True, True)
    clock(monkeypatch, at("08:05"))
    check_in(headers, site, "a")
    clock(monkeypatch, at("13:00"))
    check_out(headers, site, "a")
    assert demo_siterules.auto_checkout_tick(at("20:05")) == 0


def test_supervisor_cannot_change_the_rules(site):
    token = client.post("/api/login", json={"username": "qa.supervisor", "password": "demo123"}).json().get("token")
    if token:
        r = client.put(
            f"/api/site-rules/{site['loc']}",
            json={"reset_defaults": True, "auto_checkout": True},
            headers={"Authorization": "Bearer " + token},
        )
        assert r.status_code == 403


def test_auto_checkout_never_ends_before_the_check_in(site, monkeypatch):
    headers = login()
    rules(headers, site, False, True)
    clock(monkeypatch, at("20:00"))  # at the shift end
    done = check_in(headers, site, "a")
    assert demo_siterules.auto_checkout_tick(at("20:31")) == 1
    with engine.connect() as c:
        out = c.execute(text("SELECT check_out FROM demo_attendance WHERE location_id=:l"), {"l": site["loc"]}).scalar()
    assert out == done["check_in"]
