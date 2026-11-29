"""Buffer time (issue #46): check-in and check-out buffers, arrival and billed times.

Unit tests cover the rules in demo_shifts. API tests use their own site with a day shift
(08:00-20:00) and a night shift (20:00-08:00) on a fixed past date. They remove all their
data and put the company buffers back after each test. The clock is set with
demo_app.utcnow (check-in and check-out use it).
"""

import csv
import io
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import demo_app
import pytest
from demo_app import app, engine
from demo_db import LOCAL_TZ
from demo_reports import attendance_workbook
from demo_shifts import arrival, billed_check_out, instance_of, pick_shift
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import text

client = TestClient(app)
DAY = date(2026, 4, 14)  # a fixed past date: no other test writes records on it
MONTH = DAY.isoformat()[:7]
RULES = "/api/settings/attendance-rules"


def auth(username="admin.demo", password="demo123"):
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["token"]}


def at(hhmm, offset=0):
    hour, minute = (int(p) for p in hhmm.split(":"))
    return datetime.combine(DAY + timedelta(days=offset), datetime.min.time(), tzinfo=LOCAL_TZ).replace(
        hour=hour, minute=minute
    )


def utc(hhmm, offset=0):
    return at(hhmm, offset).astimezone(timezone.utc).isoformat()


# ---- Unit tests: arrival and billed times ----

NIGHT = (at("20:00"), at("08:00", 1))


def test_on_time_limits_with_a_60_minute_buffer():
    start, end = NIGHT
    assert arrival(start, end, at("19:00"), 60) == ("on_time", start)  # exactly start - buffer
    assert arrival(start, end, at("21:00"), 60) == ("on_time", start)  # exactly start + buffer
    assert arrival(start, end, at("21:01"), 60) == ("late", at("21:01"))  # one minute after
    assert arrival(start, end, at("18:59"), 60) == (None, at("18:59"))  # before the window
    assert arrival(start, end, at("08:00", 1), 60) == ("late", at("08:00", 1))  # at the end
    assert arrival(start, end, at("08:01", 1), 60) == (None, at("08:01", 1))  # after the end


def test_zero_buffer_is_on_time_only_at_the_start():
    start, end = NIGHT
    assert arrival(start, end, at("20:00"), 0) == ("on_time", start)
    assert arrival(start, end, at("20:01"), 0) == ("late", at("20:01"))
    assert arrival(start, end, at("19:59"), 0) == (None, at("19:59"))


def test_overnight_shift_after_midnight():
    start, end = instance_of("23:30", "07:30", at("00:30", 1), 60)
    assert (start, end) == (at("23:30"), at("07:30", 1))
    assert arrival(start, end, at("00:30", 1), 60) == ("on_time", start)
    assert arrival(start, end, at("00:31", 1), 60) == ("late", at("00:31", 1))


def test_billed_check_out_is_capped_at_the_shift_end():
    end = NIGHT[1]
    assert billed_check_out(end, at("09:30", 1)) == end
    assert billed_check_out(end, at("07:00", 1)) == at("07:00", 1)


def test_pick_shift_uses_the_check_in_buffer():
    day = {"id": "d", "shift_start": "08:00", "shift_end": "20:00"}
    night = {"id": "n", "shift_start": "20:00", "shift_end": "08:00"}
    # 19:30: with 60 minutes both fit and the nearest start wins; with 15 only the day shift fits.
    assert pick_shift([day, night], at("19:30"), None, 60)[0]["id"] == "n"
    assert pick_shift([day, night], at("19:30"), None, 15)[0]["id"] == "d"
    assert pick_shift([day, night], at("19:45"), None, 15)[0]["id"] == "n"  # exactly start - 15


def test_excel_billed_columns():
    row = {
        "day": DAY.isoformat(),
        "employee_id": "TEST",
        "name": "Sample",
        "location": "Sample site",
        "shift": "Night",
        "status": "completed",
        "check_in": utc("21:30"),
        "check_out": utc("09:00", 1),
        "billed_check_in": utc("21:30"),
        "billed_check_out": utc("08:00", 1),
        "arrival": "late",
        "source": "fixture",
    }
    sheet = load_workbook(BytesIO(attendance_workbook([row], ZoneInfo("Asia/Kolkata"), MONTH))).active
    assert [c.value for c in sheet[1]][1:7] == [
        "Entry time",
        "Exit time",
        "Billed in",
        "Billed out",
        "Arrival",
        "Employee ID",
    ]
    assert sheet["E2"].value == at("08:00", 1).replace(tzinfo=None)
    assert sheet["E2"].number_format == "hh:mm"
    assert sheet["F2"].value == "Late"
    on_time = {**row, "arrival": "on_time", "billed_check_in": None, "billed_check_out": None}
    sheet = load_workbook(BytesIO(attendance_workbook([on_time], ZoneInfo("Asia/Kolkata"), MONTH))).active
    assert sheet["D2"].value is None and sheet["F2"].value == "On time"


# ---- API fixtures ----


@pytest.fixture
def site():
    """A new site with a day and a night shift. Removes all its data after the test."""
    headers = auth()
    location_id = "loc-buffer-" + uuid.uuid4().hex[:8]
    created = client.post(
        "/api/settings/locations",
        headers=headers,
        json={
            "id": location_id,
            "name": "Buffer Test Site",
            "area": "Test Area",
            "shifts": [
                {"label": "Day", "shift_start": "08:00", "shift_end": "20:00"},
                {"label": "Night", "shift_start": "20:00", "shift_end": "08:00"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    yield {"id": location_id, "headers": headers}
    with engine.begin() as c:
        c.execute(
            text(
                "DELETE FROM demo_attendance_shifts WHERE attendance_id IN "
                "(SELECT id FROM demo_attendance WHERE location_id=:id)"
            ),
            {"id": location_id},
        )
        c.execute(text("DELETE FROM demo_attendance WHERE location_id=:id"), {"id": location_id})
        c.execute(text("DELETE FROM demo_employees WHERE location_id=:id"), {"id": location_id})
        c.execute(text("DELETE FROM demo_location_shifts WHERE location_id=:id"), {"id": location_id})
        c.execute(text("DELETE FROM demo_locations WHERE id=:id"), {"id": location_id})


@pytest.fixture
def buffers():
    """Set the company buffers for one test. Puts the old values back after."""
    with engine.begin() as c:
        before = (
            c.execute(
                text("SELECT checkin_buffer_minutes,checkout_buffer_minutes FROM demo_companies WHERE id='company-1'")
            )
            .mappings()
            .one()
        )

    def set_buffers(checkin=60, checkout=0):
        with engine.begin() as c:
            c.execute(
                text(
                    "UPDATE demo_companies SET checkin_buffer_minutes=:i,checkout_buffer_minutes=:o "
                    "WHERE id='company-1'"
                ),
                {"i": checkin, "o": checkout},
            )

    yield set_buffers
    set_buffers(before["checkin_buffer_minutes"], before["checkout_buffer_minutes"])


def add_guard(site):
    phone = "+91 90000 5" + uuid.uuid4().hex[:4].translate(str.maketrans("abcdef", "123456"))
    response = client.post(
        "/api/employees",
        headers=site["headers"],
        json={"name": "Buffer Guard", "phone": phone, "location_id": site["id"]},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def check(path, site, employee_id, clock, monkeypatch):
    monkeypatch.setattr(demo_app, "utcnow", lambda: clock.astimezone(timezone.utc))
    return client.post(
        "/api/attendance/" + path,
        headers=site["headers"],
        json={"employee_id": employee_id, "location_id": site["id"]},
    )


def stored(employee_id):
    with engine.connect() as c:
        return (
            c.execute(
                text(
                    "SELECT a.id,s.arrival,s.billed_check_in,s.billed_check_out FROM demo_attendance a "
                    "JOIN demo_attendance_shifts s ON s.attendance_id=a.id WHERE a.employee_id=:e"
                ),
                {"e": employee_id},
            )
            .mappings()
            .one()
        )


def same_time(stamp, hhmm, offset=0):
    return datetime.fromisoformat(stamp) == at(hhmm, offset)


# ---- Check-in and check-out ----


@pytest.mark.parametrize(
    ("clock", "expected", "billed"),
    [("19:00", "on_time", "20:00"), ("21:00", "on_time", "20:00"), ("21:01", "late", "21:01")],
)
def test_check_in_arrival_at_the_limits(site, buffers, monkeypatch, clock, expected, billed):
    buffers(checkin=60)
    guard = add_guard(site)
    response = check("checkin", site, guard, at(clock), monkeypatch)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["shift"]["label"] == "Night"
    assert body["arrival"] == expected and same_time(body["billed_check_in"], billed)
    row = stored(guard)
    assert row["arrival"] == expected and same_time(row["billed_check_in"], billed)
    assert row["billed_check_out"] is None


def test_smaller_check_in_buffer_makes_a_check_in_late(site, buffers, monkeypatch):
    buffers(checkin=15)
    guard = add_guard(site)
    body = check("checkin", site, guard, at("20:30"), monkeypatch).json()
    assert body["arrival"] == "late" and same_time(body["billed_check_in"], "20:30")


def test_billed_check_out_is_capped_and_a_late_check_out_is_not_blocked(site, buffers, monkeypatch):
    buffers(checkin=60, checkout=0)
    early, late = add_guard(site), add_guard(site)
    assert check("checkin", site, early, at("20:10"), monkeypatch).status_code == 200
    assert check("checkin", site, late, at("20:10"), monkeypatch).status_code == 200
    first = check("checkout", site, early, at("07:00", 1), monkeypatch)
    assert first.status_code == 200 and same_time(first.json()["billed_check_out"], "07:00", 1)
    second = check("checkout", site, late, at("09:30", 1), monkeypatch)
    assert second.status_code == 200 and same_time(second.json()["billed_check_out"], "08:00", 1)
    assert same_time(stored(late)["billed_check_out"], "08:00", 1)


def test_a_later_setting_change_does_not_change_history(site, buffers, monkeypatch):
    buffers(checkin=60)
    guard = add_guard(site)
    assert check("checkin", site, guard, at("20:45"), monkeypatch).json()["arrival"] == "on_time"
    admin = auth()
    assert client.patch(RULES, headers=admin, json={"checkin_buffer_minutes": 15}).status_code == 200
    rows = client.get(f"/api/attendance?location_id={site['id']}&day={DAY}&by_shift=1", headers=site["headers"]).json()[
        "rows"
    ]
    mine = next(r for r in rows if r["employee_id"] == guard)
    assert mine["arrival"] == "on_time" and same_time(mine["billed_check_in"], "20:00")


def test_records_without_billing_stay_null(site):
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO demo_employees (id,name,phone,role,location_id,active,company_id) "
                "VALUES (:e,'Old Guard','+91 90000 59999','guard',:l,1,'company-1')"
            ),
            {"e": "EMP-BUF-" + site["id"][-8:], "l": site["id"]},
        )
        c.execute(
            text(
                "INSERT INTO demo_attendance (id,employee_id,location_id,day,status,check_in,check_out,source) "
                "VALUES (:id,:e,:l,:d,'completed',:cin,:cout,'test')"
            ),
            {
                "id": "buf-old-" + uuid.uuid4().hex[:6],
                "e": "EMP-BUF-" + site["id"][-8:],
                "l": site["id"],
                "d": DAY.isoformat(),
                "cin": utc("09:00"),
                "cout": utc("17:00"),
            },
        )
    for by_shift in ("0", "1"):
        body = client.get(
            f"/api/attendance?location_id={site['id']}&day={DAY}&by_shift={by_shift}", headers=site["headers"]
        ).json()
        assert "checkout_buffer_minutes" in body and "checkin_buffer_minutes" in body
        row = next(r for r in body["rows"] if r["name"] == "Old Guard")
        assert (row["arrival"], row["billed_check_in"], row["billed_check_out"]) == (None, None, None)
    monthly = client.get(f"/api/reports/monthly?month={MONTH}&location_id={site['id']}", headers=site["headers"])
    row = next(r for r in monthly.json()["rows"] if r["employee_name"] == "Old Guard")
    assert (row["arrival"], row["billed_check_in"], row["billed_check_out"]) == (None, None, None)


# ---- Reports ----


def test_reports_count_late_and_export_billed_times(site, buffers, monkeypatch):
    buffers(checkin=60)
    on_time, late = add_guard(site), add_guard(site)
    assert check("checkin", site, on_time, at("08:10"), monkeypatch).status_code == 200
    assert check("checkin", site, late, at("09:30"), monkeypatch).status_code == 200
    assert check("checkout", site, late, at("20:30"), monkeypatch).status_code == 200
    headers = site["headers"]
    summary = client.get(f"/api/reports/summary?month={MONTH}&location_id={site['id']}", headers=headers).json()
    assert summary["totals"]["late"] == 1
    assert next(loc for loc in summary["locations"] if loc["id"] == site["id"])["late"] == 1
    day = next(d for d in summary["days"] if d["day"] == DAY.isoformat())
    assert day["late"] == 1
    assert [(s["label"], s["late"]) for s in day["shifts"]] == [("Day", 1)]

    monthly = client.get(f"/api/reports/monthly?month={MONTH}&day={DAY}&location_id={site['id']}", headers=headers)
    rows = {r["employee_id"]: r for r in monthly.json()["rows"]}
    assert rows[late]["arrival"] == "late" and same_time(rows[late]["billed_check_out"], "20:00")
    assert rows[on_time]["arrival"] == "on_time" and same_time(rows[on_time]["billed_check_in"], "08:00")

    csv_text = client.get(
        f"/api/reports/export.csv?month={MONTH}&day={DAY}&location_id={site['id']}", headers=headers
    ).text
    csv_rows = {r["employee_id"]: r for r in csv.DictReader(io.StringIO(csv_text))}
    assert list(csv_rows[late])[-3:] == ["billed_check_in", "billed_check_out", "arrival"]
    assert csv_rows[late]["arrival"] == "late" and same_time(csv_rows[late]["billed_check_out"], "20:00")

    xlsx = client.get(f"/api/reports/export.xlsx?month={MONTH}&day={DAY}&location_id={site['id']}", headers=headers)
    sheet = load_workbook(BytesIO(xlsx.content))["Attendance"]
    by_id = {r[6]: r for r in sheet.iter_rows(min_row=2, values_only=True)}
    assert by_id[late][5] == "Late" and by_id[on_time][5] == "On time"
    assert by_id[late][4] == at("20:00").replace(tzinfo=None)


# ---- Edit times: check-out limit with the check-out buffer ----


def edit(site, guard, record_id, check_in, check_out=None):
    body = {
        "employee_id": guard,
        "location_id": site["id"],
        "record_id": record_id,
        "day": DAY.isoformat(),
        "check_in": check_in,
        "reason": "buffer rule test",
    }
    if check_out:
        body["check_out"] = check_out
    return client.patch("/api/attendance/times", headers=site["headers"], json=body)


def test_edit_check_out_limit_uses_the_check_out_buffer(site, buffers, monkeypatch):
    guard = add_guard(site)
    assert check("checkin", site, guard, at("20:05"), monkeypatch).status_code == 200
    record = stored(guard)["id"]
    buffers(checkin=60, checkout=0)
    off = edit(site, guard, record, "20:05", "08:01")
    assert off.status_code == 400
    assert off.json()["detail"] == "Check-out must be at or before the shift end (8:00 am)."
    buffers(checkin=60, checkout=15)
    assert edit(site, guard, record, "20:05", "08:15").status_code == 200
    late = edit(site, guard, record, "20:05", "08:16")
    assert late.status_code == 400
    assert late.json()["detail"] == "Check-out must be at or before 8:15 am (15 minutes after the shift end)."
    # Error codes of the edit: 401, 403 for a supervisor, 404 for an unknown guard, 422 for a bad time.
    body = {
        "employee_id": guard,
        "location_id": site["id"],
        "day": DAY.isoformat(),
        "check_in": "20:05",
        "reason": "test",
    }
    assert client.patch("/api/attendance/times", json=body).status_code == 401
    assert client.patch("/api/attendance/times", headers=auth("supervisor.demo"), json=body).status_code == 403
    missing = {**body, "employee_id": "EMP-NOPE"}
    assert client.patch("/api/attendance/times", headers=site["headers"], json=missing).status_code == 404
    bad = {**body, "check_out": "25:00"}
    assert client.patch("/api/attendance/times", headers=site["headers"], json=bad).status_code == 422


def test_edit_recomputes_arrival_and_billed_times(site, buffers, monkeypatch):
    buffers(checkin=60, checkout=15)
    guard = add_guard(site)
    assert check("checkin", site, guard, at("20:05"), monkeypatch).status_code == 200
    record = stored(guard)["id"]
    response = edit(site, guard, record, "21:30", "08:10")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["arrival"] == "late" and same_time(body["billed_check_in"], "21:30")
    assert same_time(body["billed_check_out"], "08:00", 1)
    row = stored(guard)
    assert row["arrival"] == "late" and same_time(row["billed_check_out"], "08:00", 1)
    back = edit(site, guard, record, "20:30", "07:00").json()
    assert back["arrival"] == "on_time" and same_time(back["billed_check_in"], "20:00")
    assert same_time(back["billed_check_out"], "07:00", 1)


# ---- Settings ----


def test_buffer_settings_read_and_change(buffers):
    buffers(checkin=60, checkout=0)
    admin, supervisor = auth(), auth("supervisor.demo")
    body = client.get(RULES, headers=supervisor).json()
    assert body["checkin_buffer_minutes"] == 60 and body["checkout_buffer_minutes"] == 0
    usual = body["usual_shift_enabled"]
    changed = client.patch(RULES, headers=admin, json={"checkin_buffer_minutes": 30, "checkout_buffer_minutes": 15})
    assert changed.status_code == 200
    assert changed.json() == {"usual_shift_enabled": usual, "checkin_buffer_minutes": 30, "checkout_buffer_minutes": 15}
    assert client.get(RULES, headers=supervisor).json()["checkin_buffer_minutes"] == 30
    entry = next(
        r
        for r in client.get("/api/audit?limit=5", headers=admin).json()["rows"]
        if r["action"] == "settings.attendance_rules"
    )
    assert entry["details"] == {
        "checkin_buffer_minutes": {"before": 60, "after": 30},
        "checkout_buffer_minutes": {"before": 0, "after": 15},
    }
    # One field alone changes only that field.
    one = client.patch(RULES, headers=admin, json={"checkout_buffer_minutes": 0}).json()
    assert (one["checkin_buffer_minutes"], one["checkout_buffer_minutes"]) == (30, 0)


def test_buffer_settings_error_codes(buffers):
    buffers(checkin=60, checkout=0)
    assert client.get(RULES).status_code == 401
    assert client.patch(RULES, json={"checkin_buffer_minutes": 15}).status_code == 401
    supervisor = auth("supervisor.demo")
    assert client.patch(RULES, headers=supervisor, json={"checkin_buffer_minutes": 15}).status_code == 403
    admin = auth()
    for bad in (
        {"checkin_buffer_minutes": 10},
        {"checkin_buffer_minutes": 61},
        {"checkin_buffer_minutes": -15},
        {"checkin_buffer_minutes": "15"},
        {"checkin_buffer_minutes": 15.0},
        {"checkout_buffer_minutes": True},
        {"checkout_buffer_minutes": 90},
        {"checkin_buffer_minutes": None},
        {},
    ):
        assert client.patch(RULES, headers=admin, json=bad).status_code == 422, bad
    assert client.get(RULES, headers=admin).json()["checkin_buffer_minutes"] == 60


def test_edit_with_an_unreadable_stored_shift_time_stores_null_billing(site, buffers, monkeypatch):
    buffers(checkin=60, checkout=0)
    guard = add_guard(site)
    assert check("checkin", site, guard, at("20:05"), monkeypatch).status_code == 200
    record = stored(guard)["id"]
    with engine.begin() as c:
        c.execute(
            text("UPDATE demo_attendance_shifts SET shift_start='bad',shift_end='x' WHERE attendance_id=:id"),
            {"id": record},
        )
    response = edit(site, guard, record, "20:30", "07:00")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["arrival"], body["billed_check_in"], body["billed_check_out"]) == (None, None, None)
    row = stored(guard)
    assert (row["arrival"], row["billed_check_in"], row["billed_check_out"]) == (None, None, None)


def test_edit_uses_the_saved_shift_of_the_record_not_the_nearest_site_shift(site, buffers, monkeypatch):
    buffers(checkin=60, checkout=0)
    guard = add_guard(site)
    assert check("checkin", site, guard, at("20:05"), monkeypatch).status_code == 200
    record = stored(guard)["id"]
    # The saved copy is now 19:00-23:00. The nearest site shift is still Night (20:00-08:00).
    with engine.begin() as c:
        c.execute(
            text("UPDATE demo_attendance_shifts SET shift_start='19:00',shift_end='23:00' WHERE attendance_id=:id"),
            {"id": record},
        )
    too_late_out = edit(site, guard, record, "20:30", "23:30")
    assert too_late_out.status_code == 400
    assert too_late_out.json()["detail"] == "Check-out must be at or before the shift end (11:00 pm)."
    too_late_in = edit(site, guard, record, "23:30")
    assert too_late_in.status_code == 400
    assert too_late_in.json()["detail"] == "Check-in is after the shift end (11:00 pm). Check the time."
    ok = edit(site, guard, record, "20:30", "22:50")
    assert ok.status_code == 200, ok.text
    # 20:30 is 90 minutes after the saved start (19:00): late. The Night shift would say on time.
    assert ok.json()["arrival"] == "late" and same_time(ok.json()["billed_check_out"], "22:50")
