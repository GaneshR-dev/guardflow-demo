"""Day and night shift separation (issue #48).

Unit tests cover the shift pick rule in demo_shifts. API tests use their own site with a
day shift (08:00-20:00) and a night shift (20:00-08:00) on a fixed past date, and remove
all their data after each test. The check-in clock is set with demo_app.checkin_now.
"""

import csv
import io
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from io import BytesIO

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import demo_app
import pytest
from demo_app import app, engine
from demo_db import LOCAL_TZ
from demo_shifts import DEFAULT_CHECKIN_BUFFER_MINUTES, pick_shift, shift_name
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine, text

client = TestClient(app)
DAY = date(2026, 3, 10)  # a fixed past date: no other test writes records on it
MONTH = DAY.isoformat()[:7]
NOT_AT_SITE = "This shift is not at this site."


def auth(username="admin.demo", password="demo123"):
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["token"]}


def at(hhmm, offset=0):
    hour, minute = (int(p) for p in hhmm.split(":"))
    return datetime.combine(DAY + timedelta(days=offset), datetime.min.time(), tzinfo=LOCAL_TZ).replace(
        hour=hour, minute=minute
    )


# ---- Unit tests: the shift pick rule ----

DAY_SHIFT = {"id": "d", "shift_start": "08:00", "shift_end": "20:00"}
NIGHT_SHIFT = {"id": "n", "shift_start": "20:00", "shift_end": "08:00"}


def test_default_check_in_buffer_is_one_named_constant():
    assert DEFAULT_CHECKIN_BUFFER_MINUTES == 60


def test_pick_shift_without_shifts_gives_none():
    assert pick_shift([], at("10:00")) is None


def test_pick_shift_inside_one_shift():
    shift, start, end = pick_shift([DAY_SHIFT, NIGHT_SHIFT], at("12:00"))
    assert shift["id"] == "d" and start == at("08:00") and end == at("20:00")


def test_pick_shift_overnight_after_midnight_belongs_to_the_evening_start():
    shift, start, end = pick_shift([DAY_SHIFT, NIGHT_SHIFT], at("02:00", 1))
    assert shift["id"] == "n" and start == at("20:00") and end == at("08:00", 1)


def test_pick_shift_overlap_takes_the_nearest_start_or_the_usual_shift():
    # 19:30 fits the day shift (until 20:00) and the night shift (60 minutes early).
    assert pick_shift([DAY_SHIFT, NIGHT_SHIFT], at("19:30"))[0]["id"] == "n"
    assert pick_shift([DAY_SHIFT, NIGHT_SHIFT], at("19:30"), "d")[0]["id"] == "d"
    # A usual shift that does not fit is not used.
    assert pick_shift([DAY_SHIFT, NIGHT_SHIFT], at("12:00"), "n")[0]["id"] == "d"


def test_pick_shift_early_limit_and_outside_all_windows():
    morning = {"id": "m", "shift_start": "09:00", "shift_end": "13:00"}
    evening = {"id": "e", "shift_start": "17:00", "shift_end": "21:00"}
    assert pick_shift([morning, evening], at("08:00"))[1] == at("09:00")  # exactly 60 minutes early
    # 14:30 fits no shift: the nearest start wins (17:00 is 2.5 h away, 09:00 is 5.5 h away).
    assert pick_shift([morning, evening], at("14:30"))[0]["id"] == "e"
    # A tie goes to the earlier start: 13:00 is 4 h after 09:00 and 4 h before 17:00.
    short_morning = {"id": "m", "shift_start": "09:00", "shift_end": "11:00"}
    assert pick_shift([short_morning, evening], at("13:00"))[0]["id"] == "m"


def test_shift_name_for_excel():
    assert shift_name("Night", "20:00", "08:00") == "Night"
    # No label: the suggested name from the start time (issue #52), not the times.
    assert shift_name(None, "20:00", "08:00") == "Night shift"
    assert shift_name(None, None, None) == ""


# ---- API fixtures ----


@pytest.fixture
def site():
    """A new site with a day and a night shift. Removes all its data after the test."""
    headers = auth()
    location_id = "loc-shiftsep-" + uuid.uuid4().hex[:8]
    created = client.post(
        "/api/settings/locations",
        headers=headers,
        json={
            "id": location_id,
            "name": "Shift Test Site",
            "area": "Test Area",
            "shifts": [
                {"label": "Day", "shift_start": "08:00", "shift_end": "20:00"},
                {"label": "Night", "shift_start": "20:00", "shift_end": "08:00"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    shifts = next(loc for loc in client.get("/api/locations", headers=headers).json() if loc["id"] == location_id)[
        "shifts"
    ]
    yield {"id": location_id, "day": shifts[0], "night": shifts[1], "headers": headers}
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
def usual_shift_on():
    with engine.begin() as c:
        before = c.execute(text("SELECT usual_shift_enabled FROM demo_companies WHERE id='company-1'")).scalar()
        c.execute(text("UPDATE demo_companies SET usual_shift_enabled=1 WHERE id='company-1'"))
    yield
    with engine.begin() as c:
        c.execute(text("UPDATE demo_companies SET usual_shift_enabled=:v WHERE id='company-1'"), {"v": before})


def add_guard(site, name="Shift Guard", default_shift_id=None):
    body = {"name": name, "phone": "+91 90000 4" + uuid.uuid4().hex[:4].translate(str.maketrans("abcdef", "123456"))}
    body["location_id"] = site["id"]
    if default_shift_id:
        body["default_shift_id"] = default_shift_id
    response = client.post("/api/employees", headers=site["headers"], json=body)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def check(path, site, employee_id, clock=None, monkeypatch=None, **extra):
    if clock is not None:
        monkeypatch.setattr(demo_app, "checkin_now", lambda: clock.astimezone(timezone.utc))
    return client.post(
        "/api/attendance/" + path,
        headers=site["headers"],
        json={"employee_id": employee_id, "location_id": site["id"], **extra},
    )


# ---- Check-in records the running shift ----


def test_check_in_records_the_running_shift_with_a_copy(site, monkeypatch):
    guard = add_guard(site)
    response = check("checkin", site, guard, at("19:40"), monkeypatch)
    assert response.status_code == 200, response.text
    night = site["night"]
    assert response.json()["shift"] == night
    with engine.connect() as c:
        row = (
            c.execute(
                text(
                    "SELECT a.day,s.* FROM demo_attendance a JOIN demo_attendance_shifts s ON s.attendance_id=a.id "
                    "WHERE a.employee_id=:e"
                ),
                {"e": guard},
            )
            .mappings()
            .one()
        )
    assert row["day"] == DAY.isoformat()
    assert (row["shift_id"], row["shift_label"], row["shift_start"], row["shift_end"]) == (
        night["id"],
        "Night",
        "20:00",
        "08:00",
    )


def test_second_check_in_to_the_same_shift_is_refused(site, monkeypatch):
    guard = add_guard(site)
    assert check("checkin", site, guard, at("20:05"), monkeypatch).status_code == 200
    assert check("checkout", site, guard).status_code == 200
    again = check("checkin", site, guard, at("23:30"), monkeypatch, confirm_second_shift=True)
    assert again.status_code == 409
    assert again.json()["detail"] == "Already checked in to this shift today."
    # The next shift is a different shift: the second-shift flow stays.
    warning = check("checkin", site, guard, at("08:05", 1), monkeypatch)
    assert warning.json()["requires_confirmation"] is True
    second = check("checkin", site, guard, at("08:05", 1), monkeypatch, confirm_second_shift=True)
    assert second.status_code == 200 and second.json()["shift"]["id"] == site["day"]["id"]


def test_site_without_shifts_records_no_shift(monkeypatch):
    headers = auth()
    employee = client.get("/api/employees?location_id=loc-mysuru", headers=headers).json()[0]["id"]
    body = {"employee_id": employee, "location_id": "loc-mysuru", "confirm_second_shift": True}
    monkeypatch.setattr(demo_app, "checkin_now", lambda: at("10:00").astimezone(timezone.utc))
    response = client.post("/api/attendance/checkin", headers=headers, json=body)
    try:
        assert response.status_code == 200, response.text
        assert response.json()["shift"] is None
    finally:
        with engine.begin() as c:
            c.execute(
                text("DELETE FROM demo_attendance WHERE employee_id=:e AND day=:d"),
                {"e": employee, "d": DAY.isoformat()},
            )


def test_usual_shift_wins_an_overlap_only_when_the_setting_is_on(site, usual_shift_on, monkeypatch):
    guard = add_guard(site, default_shift_id=site["day"]["id"])
    response = check("checkin", site, guard, at("19:30"), monkeypatch)
    assert response.json()["shift"]["id"] == site["day"]["id"]
    with engine.begin() as c:
        c.execute(text("UPDATE demo_companies SET usual_shift_enabled=0 WHERE id='company-1'"))
    other = add_guard(site, name="Other Guard", default_shift_id=None)
    with engine.begin() as c:
        c.execute(
            text("UPDATE demo_employees SET default_shift_id=:s WHERE id=:e"), {"s": site["day"]["id"], "e": other}
        )
    assert check("checkin", site, other, at("19:30"), monkeypatch).json()["shift"]["id"] == site["night"]["id"]


# ---- GET /api/attendance ----


def test_attendance_lists_each_record_with_its_shift(site, usual_shift_on, monkeypatch):
    guard = add_guard(site, default_shift_id=site["night"]["id"])
    waiting = add_guard(site, name="Waiting Guard")
    assert check("checkin", site, guard, at("09:00"), monkeypatch).status_code == 200
    assert check("checkout", site, guard).status_code == 200
    assert check("checkin", site, guard, at("20:10"), monkeypatch, confirm_second_shift=True).status_code == 200
    url = f"/api/attendance?location_id={site['id']}&day={DAY}"
    # Default (old app): one row for each guard, the latest record.
    old_shape = client.get(url, headers=site["headers"]).json()
    latest = [r for r in old_shape["rows"] if r["employee_id"] == guard]
    assert [(r["shift_id"], r["status"]) for r in latest] == [(site["night"]["id"], "checked_in")]
    assert len([r for r in old_shape["rows"] if r["employee_id"] == waiting]) == 1
    assert [x["id"] for x in old_shape["shifts"]] == [site["day"]["id"], site["night"]["id"]]
    # by_shift=1 (React app): one row for each record.
    body = client.get(url + "&by_shift=1", headers=site["headers"]).json()
    assert [x["id"] for x in body["shifts"]] == [site["day"]["id"], site["night"]["id"]]
    assert body["usual_shift_enabled"] is True
    mine = [r for r in body["rows"] if r["employee_id"] == guard]
    assert [(r["shift_id"], r["shift_label"], r["status"]) for r in mine] == [
        (site["day"]["id"], "Day", "completed"),
        (site["night"]["id"], "Night", "checked_in"),
    ]
    assert all(r["default_shift_id"] == site["night"]["id"] for r in mine)
    empty = [r for r in body["rows"] if r["employee_id"] == waiting]
    assert len(empty) == 1 and empty[0]["status"] == "not_in"
    assert (empty[0]["shift_id"], empty[0]["shift_label"], empty[0]["default_shift_id"]) == (None, None, None)
    # Each guard counts one time, by the latest status.
    assert body["summary"] == {"checked_in": 1, "completed": 0, "not_in": 1}


def test_attendance_error_codes(site):
    assert client.get(f"/api/attendance?location_id={site['id']}").status_code == 401
    assert client.get("/api/attendance?location_id=loc-missing", headers=site["headers"]).status_code == 404
    # supervisor.demo has no grant for the new site.
    assert client.get(f"/api/attendance?location_id={site['id']}", headers=auth("supervisor.demo")).status_code == 403
    assert (
        client.get(f"/api/attendance?location_id={site['id']}&day=10-03-2026", headers=site["headers"]).status_code
        == 422
    )
    assert (
        client.get(f"/api/attendance?location_id={site['id']}&by_shift=maybe", headers=site["headers"]).status_code
        == 422
    )


# ---- Reports ----


def test_reports_split_the_day_by_shift(site, usual_shift_on, monkeypatch):
    first = add_guard(site, name="Day Guard One", default_shift_id=site["day"]["id"])
    add_guard(site, name="Day Guard Two", default_shift_id=site["day"]["id"])
    night = add_guard(site, name="Night Guard", default_shift_id=site["night"]["id"])
    assert check("checkin", site, first, at("09:00"), monkeypatch).status_code == 200
    assert check("checkin", site, night, at("20:00"), monkeypatch).status_code == 200
    assert check("checkout", site, night).status_code == 200
    # An old record with no shift.
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO demo_attendance (id,employee_id,location_id,day,status,check_in,check_out,source) "
                "VALUES (:id,:e,:l,:d,'completed',:cin,:cout,'test')"
            ),
            {
                "id": "shiftsep-old-" + uuid.uuid4().hex[:6],
                "e": night,
                "l": site["id"],
                "d": DAY.isoformat(),
                "cin": at("06:00").astimezone(timezone.utc).isoformat(),
                "cout": at("07:00").astimezone(timezone.utc).isoformat(),
            },
        )
    headers = site["headers"]
    summary = client.get(f"/api/reports/summary?month={MONTH}&location_id={site['id']}", headers=headers).json()
    assert summary["usual_shift_enabled"] is True
    shifts = next(d for d in summary["days"] if d["day"] == DAY.isoformat())["shifts"]
    assert shifts == [
        {
            "shift_id": site["day"]["id"],
            "label": "Day",
            "shift_start": "08:00",
            "shift_end": "20:00",
            "records": 1,
            "completed": 0,
            "checked_in": 1,
            "late": 0,
            "not_in": 1,
            "expected": 2,
        },
        {
            "shift_id": site["night"]["id"],
            "label": "Night",
            "shift_start": "20:00",
            "shift_end": "08:00",
            "records": 1,
            "completed": 1,
            "checked_in": 0,
            "late": 0,
            "not_in": 0,
            "expected": 1,
        },
        {
            "shift_id": None,
            "label": None,
            "shift_start": None,
            "shift_end": None,
            "records": 1,
            "completed": 1,
            "checked_in": 0,
            "late": 0,
            "not_in": 0,
            "expected": None,
        },
    ]
    with engine.begin() as c:
        c.execute(text("UPDATE demo_companies SET usual_shift_enabled=0 WHERE id='company-1'"))
    off = client.get(f"/api/reports/summary?month={MONTH}&location_id={site['id']}", headers=headers).json()
    assert off["usual_shift_enabled"] is False
    assert all(s["expected"] is None for s in off["days"][0]["shifts"])

    monthly = client.get(
        f"/api/reports/monthly?month={MONTH}&day={DAY}&location_id={site['id']}", headers=headers
    ).json()["rows"]
    assert sorted((r["shift_label"] or "") for r in monthly) == ["", "Day", "Night"]
    assert {"shift_id", "shift_start", "shift_end"} <= set(monthly[0])

    csv_text = client.get(
        f"/api/reports/export.csv?month={MONTH}&day={DAY}&location_id={site['id']}", headers=headers
    ).text
    csv_rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert list(csv_rows[0])[8:] == ["shift", "billed_check_in", "billed_check_out", "arrival"]
    assert sorted(r["shift"] for r in csv_rows) == ["", "Day", "Night"]

    xlsx = client.get(f"/api/reports/export.xlsx?month={MONTH}&day={DAY}&location_id={site['id']}", headers=headers)
    sheet = load_workbook(BytesIO(xlsx.content))["Attendance"]
    header = [c.value for c in sheet[1]]
    assert header[header.index("Location") + 1] == "Shift"
    assert sorted((r[9] or "") for r in sheet.iter_rows(min_row=2, values_only=True)) == ["", "Day", "Night"]


def test_excel_shift_column_uses_the_suggested_name_without_a_label():
    from zoneinfo import ZoneInfo

    from demo_reports import attendance_workbook

    row = {
        "day": "2026-03-10",
        "employee_id": "TEST",
        "name": "Sample",
        "location": "Sample site",
        "shift": shift_name(None, "20:00", "08:00"),
        "status": "completed",
        "check_in": None,
        "check_out": None,
        "source": "fixture",
    }
    sheet = load_workbook(BytesIO(attendance_workbook([row], ZoneInfo("Asia/Kolkata"), "2026-03"))).active
    assert sheet["J1"].value == "Shift" and sheet["J2"].value == "Night shift"


# ---- Stable shift IDs ----


def test_shift_save_keeps_ids_and_retires_linked_shifts(site, monkeypatch):
    headers = site["headers"]
    url = f"/api/settings/locations/{site['id']}/shifts"
    guard = add_guard(site, default_shift_id=site["night"]["id"])
    assert check("checkin", site, guard, at("21:00"), monkeypatch).status_code == 200
    # Rename the day shift in place, drop the night shift (it has links), add an evening shift.
    saved = client.put(
        url,
        headers=headers,
        json={
            "shifts": [
                {"id": site["day"]["id"], "label": "Morning", "shift_start": "07:00", "shift_end": "15:00"},
                {"label": "Evening", "shift_start": "15:00", "shift_end": "23:00"},
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    shifts = saved.json()["shifts"]
    assert shifts[0] == {
        "id": site["day"]["id"],
        "label": "Morning",
        "shift_start": "07:00",
        "shift_end": "15:00",
        "name": "Morning",
    }
    assert shifts[1]["id"] not in (site["day"]["id"], site["night"]["id"]) and shifts[1]["label"] == "Evening"
    listed = next(loc for loc in client.get("/api/locations", headers=headers).json() if loc["id"] == site["id"])
    assert listed["shifts"] == shifts
    assert (listed["shift_start"], listed["shift_end"]) == ("07:00", "15:00")
    with engine.connect() as c:
        night = c.execute(
            text("SELECT active FROM demo_location_shifts WHERE id=:id"), {"id": site["night"]["id"]}
        ).scalar()
        default = c.execute(text("SELECT default_shift_id FROM demo_employees WHERE id=:id"), {"id": guard}).scalar()
    assert night == 0 and default is None
    # The old record keeps the shift name of its check-in.
    rows = client.get(f"/api/attendance?location_id={site['id']}&day={DAY}", headers=headers).json()["rows"]
    assert next(r for r in rows if r["employee_id"] == guard)["shift_label"] == "Night"
    # A shift with no links is deleted when it is not sent.
    evening = shifts[1]["id"]
    assert client.put(url, headers=headers, json={"shifts": [shifts[0]]}).status_code == 200
    with engine.connect() as c:
        assert c.execute(text("SELECT 1 FROM demo_location_shifts WHERE id=:id"), {"id": evening}).first() is None
    # An inactive shift, a shift of another site and an unknown ID are not at this site.
    for bad_id in (site["night"]["id"], "loc-hsr-shift-1", "no-such-shift"):
        bad = client.put(url, headers=headers, json={"shifts": [{**shifts[0], "id": bad_id}]})
        assert bad.status_code == 400 and bad.json()["detail"] == NOT_AT_SITE


def test_shift_save_error_codes(site):
    url = f"/api/settings/locations/{site['id']}/shifts"
    body = {"shifts": [site["day"]]}
    assert client.put(url, json=body).status_code == 401
    assert client.put(url, headers=auth("supervisor.demo"), json=body).status_code == 403
    assert client.put("/api/settings/locations/loc-missing/shifts", headers=site["headers"], json=body).status_code == (
        404
    )
    twice = {"shifts": [site["day"], {**site["night"], "id": site["day"]["id"]}]}
    assert client.put(url, headers=site["headers"], json=twice).status_code == 422


# ---- Usual shift on guards ----


def test_guard_usual_shift_create_edit_and_move(site):
    headers = site["headers"]
    guard = add_guard(site, default_shift_id=site["night"]["id"])
    listed = client.get(f"/api/employees?location_id={site['id']}", headers=headers).json()
    assert next(e for e in listed if e["id"] == guard)["default_shift_id"] == site["night"]["id"]
    new_guard = add_guard(site, name="No Fixed Guard")
    assert (
        next(
            e
            for e in client.get(f"/api/employees?location_id={site['id']}", headers=headers).json()
            if e["id"] == new_guard
        )["default_shift_id"]
        is None
    )

    url = f"/api/employees/{guard}"
    base = {"name": "Shift Guard", "phone": "+91 90000 45555", "location_id": site["id"]}
    kept = client.patch(url, headers=headers, json=base)
    assert kept.status_code == 200 and kept.json()["default_shift_id"] == site["night"]["id"]
    changed = client.patch(url, headers=headers, json={**base, "default_shift_id": site["day"]["id"]})
    assert changed.json()["default_shift_id"] == site["day"]["id"]
    other_site = client.patch(url, headers=headers, json={**base, "default_shift_id": "loc-hsr-shift-1"})
    assert other_site.status_code == 400 and other_site.json()["detail"] == NOT_AT_SITE
    cleared = client.patch(url, headers=headers, json={**base, "default_shift_id": None})
    assert cleared.json()["default_shift_id"] is None
    assert client.patch(url, headers=headers, json={**base, "default_shift_id": site["day"]["id"]}).status_code == 200
    # A move to another site without a usual shift clears it.
    moved = client.patch(url, headers=headers, json={**base, "location_id": "loc-mysuru"})
    assert moved.status_code == 200 and moved.json()["default_shift_id"] is None
    # Put the guard back, so the site fixture removes it.
    assert client.patch(url, headers=headers, json=base).status_code == 200


def test_guard_usual_shift_error_codes(site):
    headers = site["headers"]
    body = {"name": "Bad Shift Guard", "phone": "+91 90000 46666", "location_id": site["id"]}
    other = client.post("/api/employees", headers=headers, json={**body, "default_shift_id": "loc-hsr-shift-1"})
    assert other.status_code == 400 and other.json()["detail"] == NOT_AT_SITE
    no_site = {"name": "Bad Shift Guard", "phone": "+91 90000 46666", "default_shift_id": site["day"]["id"]}
    assert client.post("/api/employees", headers=headers, json=no_site).status_code == 400
    assert client.post("/api/employees", headers=headers, json={**body, "default_shift_id": ""}).status_code == 422
    assert client.post("/api/employees", json=body).status_code == 401
    assert client.post("/api/employees", headers=auth("supervisor.demo"), json=body).status_code == 403
    edit = {**body, "default_shift_id": site["day"]["id"]}
    assert client.patch("/api/employees/EMP-MISSING", headers=headers, json=edit).status_code == 404
    assert client.patch("/api/employees/EMP-MISSING", json=edit).status_code == 401
    assert client.patch("/api/employees/EMP-MISSING", headers=auth("supervisor.demo"), json=edit).status_code == 403
    guard = add_guard(site)
    assert client.patch(
        f"/api/employees/{guard}", headers=headers, json={**body, "default_shift_id": 5}
    ).status_code == (422)


# ---- Attendance rules setting ----


def test_attendance_rules_read_and_change():
    admin, supervisor = auth(), auth("supervisor.demo")
    url = "/api/settings/attendance-rules"
    start = client.get(url, headers=admin).json()["usual_shift_enabled"]
    assert client.get(url, headers=supervisor).json()["usual_shift_enabled"] == start
    try:
        changed = client.patch(url, headers=admin, json={"usual_shift_enabled": not start})
        assert changed.status_code == 200 and changed.json()["usual_shift_enabled"] == (not start)
        assert client.get(url, headers=supervisor).json()["usual_shift_enabled"] == (not start)
        audit = client.get("/api/audit?limit=5", headers=admin).json()["rows"]
        entry = next(r for r in audit if r["action"] == "settings.attendance_rules")
        assert entry["details"]["usual_shift_enabled"] == {"before": start, "after": not start}
    finally:
        client.patch(url, headers=admin, json={"usual_shift_enabled": start})


def test_attendance_rules_error_codes():
    url = "/api/settings/attendance-rules"
    assert client.get(url).status_code == 401
    assert client.patch(url, json={"usual_shift_enabled": True}).status_code == 401
    assert client.patch(url, headers=auth("supervisor.demo"), json={"usual_shift_enabled": True}).status_code == 403
    admin = auth()
    for bad in ({}, {"usual_shift_enabled": "yes"}, {"usual_shift_enabled": 1}):
        assert client.patch(url, headers=admin, json=bad).status_code == 422


# ---- Migration: backfill ----


def test_migration_backfills_old_records_once(monkeypatch):
    import demo_db

    legacy = create_engine("sqlite:///:memory:")
    monkeypatch.setattr(demo_db, "engine", legacy)
    with legacy.begin() as c:
        c.execute(
            text(
                "CREATE TABLE demo_locations (id TEXT PRIMARY KEY, name TEXT NOT NULL, area TEXT NOT NULL, "
                "assigned_count INTEGER NOT NULL, shift_start TEXT, shift_end TEXT, active INTEGER NOT NULL DEFAULT 1)"
            )
        )
        c.execute(
            text(
                "CREATE TABLE demo_attendance (id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, location_id TEXT NOT NULL, "
                "day TEXT NOT NULL, status TEXT NOT NULL, check_in TEXT, check_out TEXT, source TEXT NOT NULL)"
            )
        )
        c.execute(text("INSERT INTO demo_locations VALUES ('site-a','A','Area',0,'20:00','08:00',1)"))
        c.execute(text("INSERT INTO demo_locations VALUES ('site-b','B','Area',0,NULL,NULL,1)"))
        cin = at("21:00").astimezone(timezone.utc).isoformat()
        for record, location in (("rec-a", "site-a"), ("rec-b", "site-b")):
            c.execute(
                text("INSERT INTO demo_attendance VALUES (:id,'E1',:loc,'2026-03-10','completed',:cin,NULL,'test')"),
                {"id": record, "loc": location, "cin": cin},
            )
        c.execute(
            text("INSERT INTO demo_attendance VALUES ('rec-c','E1','site-a','2026-03-10','not_in',NULL,NULL,'t')")
        )
        before = c.execute(text("SELECT * FROM demo_attendance ORDER BY id")).all()
    demo_db.migrate_db()
    with legacy.begin() as c:
        rows = c.execute(text("SELECT attendance_id,shift_id,shift_start,shift_end FROM demo_attendance_shifts")).all()
        assert [tuple(r) for r in rows] == [("rec-a", "site-a-shift-1", "20:00", "08:00")]
        assert c.execute(text("SELECT * FROM demo_attendance ORDER BY id")).all() == before
        # A shift added later does not change old records on the next boot.
        c.execute(
            text(
                "INSERT INTO demo_location_shifts (id,location_id,label,shift_start,shift_end,position) "
                "VALUES ('site-b-new','site-b',NULL,'09:00','17:00',0)"
            )
        )
    demo_db.migrate_db()
    with legacy.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM demo_attendance_shifts")).scalar() == 1
        columns = demo_db._columns(c, "demo_location_shifts")
        assert "active" in columns


def test_day_report_rows_carry_the_usual_shift(site, monkeypatch):
    on_shift = add_guard(site, name="Usual Day Guard", default_shift_id=site["day"]["id"])
    assert check("checkin", site, on_shift, at("09:00"), monkeypatch).status_code == 200
    rows = client.get(
        f"/api/reports/monthly?month={MONTH}&day={DAY}&location_id={site['id']}", headers=site["headers"]
    ).json()["rows"]
    assert [r["default_shift_id"] for r in rows if r["employee_id"] == on_shift] == [site["day"]["id"]]
    # Today: a guard with no record is a not_in row with the usual shift too.
    today = demo_app.local_today().isoformat()
    waiting = add_guard(site, name="Usual Night Guard", default_shift_id=site["night"]["id"])
    today_rows = client.get(
        f"/api/reports/monthly?month={today[:7]}&day={today}&location_id={site['id']}", headers=site["headers"]
    ).json()["rows"]
    row = next(r for r in today_rows if r["employee_id"] == waiting)
    assert (row["status"], row["default_shift_id"], row["shift_id"]) == ("not_in", site["night"]["id"], None)
