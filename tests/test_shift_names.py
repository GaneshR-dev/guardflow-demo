"""Clear shift names (issue #52).

Unit tests cover the suggested name and the number rule in demo_shifts. API tests use their own
site on a fixed past date and remove all their data after each test.
"""

import csv
import io
import os
import sys
import uuid
from datetime import date, datetime, timezone
from io import BytesIO

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import demo_app
import pytest
from demo_app import app, engine
from demo_db import LOCAL_TZ
from demo_shifts import display_names, shift_name, suggest_shift_name
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import text

client = TestClient(app)
DAY = date(2026, 2, 17)  # a fixed past date: no other test writes records on it
MONTH = DAY.isoformat()[:7]


def auth(username="admin.demo", password="demo123"):
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["token"]}


# ---- Unit tests: the name rule ----


@pytest.mark.parametrize(
    ("start", "name"),
    [
        ("03:59", "Night shift"),
        ("04:00", "Morning shift"),
        ("10:59", "Morning shift"),
        ("11:00", "Afternoon shift"),
        ("15:59", "Afternoon shift"),
        ("16:00", "Evening shift"),
        ("19:59", "Evening shift"),
        ("20:00", "Night shift"),
        ("00:00", "Night shift"),
        ("23:59", "Night shift"),
    ],
)
def test_suggested_name_edges(start, name):
    assert suggest_shift_name(start) == name


def test_suggested_name_without_a_start_is_empty():
    assert suggest_shift_name(None) == "" and suggest_shift_name("") == ""
    assert shift_name(None, None) == ""


def test_shift_name_uses_the_trimmed_label_first():
    assert shift_name("  Gate team ", "08:00") == "Gate team"
    assert shift_name("   ", "08:00") == "Morning shift"


def test_display_names_add_numbers_to_the_later_duplicates():
    shifts = [
        {"label": None, "shift_start": "06:00"},
        {"label": None, "shift_start": "20:00"},
        {"label": None, "shift_start": "09:00"},
        {"label": "Morning shift", "shift_start": "12:00"},
        {"label": "Gate", "shift_start": "07:00"},
    ]
    assert display_names(shifts) == ["Morning shift", "Night shift", "Morning shift 2", "Morning shift 3", "Gate"]
    assert display_names([]) == []


# ---- API tests ----


@pytest.fixture
def site():
    """A new site with two morning shifts with no label. Removes all its data after the test."""
    headers = auth()
    location_id = "loc-names-" + uuid.uuid4().hex[:8]
    created = client.post(
        "/api/settings/locations",
        headers=headers,
        json={
            "id": location_id,
            "name": "Shift Name Site",
            "area": "Test Area",
            "shifts": [
                {"shift_start": "06:00", "shift_end": "14:00"},
                {"label": "", "shift_start": "09:00", "shift_end": "17:00"},
                {"label": "  Night team  ", "shift_start": "20:00", "shift_end": "06:00"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    yield {"id": location_id, "headers": headers, "created": created.json()}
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


def listed_shifts(site):
    rows = client.get("/api/locations", headers=site["headers"]).json()
    return next(loc for loc in rows if loc["id"] == site["id"])["shifts"]


def test_create_site_response_and_list_give_names(site):
    expected = [
        (None, "Morning shift"),
        (None, "Morning shift 2"),
        ("Night team", "Night team"),
    ]
    created = site["created"]["shifts"]
    assert [(s["label"], s["name"]) for s in created] == expected
    assert all(s["id"] for s in created)
    assert listed_shifts(site) == created


def test_attendance_shifts_list_gives_names(site):
    response = client.get(f"/api/attendance?location_id={site['id']}&day={DAY}&by_shift=1", headers=site["headers"])
    assert response.status_code == 200, response.text
    assert [s["name"] for s in response.json()["shifts"]] == ["Morning shift", "Morning shift 2", "Night team"]


def test_rename_keeps_the_id_and_empty_label_is_null(site):
    url = f"/api/settings/locations/{site['id']}/shifts"
    first, second, third = listed_shifts(site)
    saved = client.put(
        url,
        headers=site["headers"],
        json={
            "shifts": [
                {"id": first["id"], "label": " Gate ", "shift_start": "06:00", "shift_end": "14:00"},
                {**second, "label": "   "},
                {**third, "label": ""},
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    shifts = saved.json()["shifts"]
    assert [s["id"] for s in shifts] == [first["id"], second["id"], third["id"]]
    assert [(s["label"], s["name"]) for s in shifts] == [
        ("Gate", "Gate"),
        (None, "Morning shift"),
        (None, "Night shift"),
    ]
    assert listed_shifts(site) == shifts


def test_label_over_20_characters_is_refused(site):
    url = f"/api/settings/locations/{site['id']}/shifts"
    before = listed_shifts(site)
    too_long = {"shifts": [{"label": "A" * 21, "shift_start": "06:00", "shift_end": "14:00"}]}
    assert client.put(url, headers=site["headers"], json=too_long).status_code == 422
    # Twenty characters after the trim is allowed; the spaces do not count.
    exact = {"shifts": [{**before[0], "label": "  " + "B" * 20 + "  "}]}
    saved = client.put(url, headers=site["headers"], json=exact)
    assert saved.status_code == 200, saved.text
    assert saved.json()["shifts"][0]["label"] == "B" * 20
    create = {
        "name": "Long Label Site",
        "area": "Test Area",
        "shifts": [{"label": "C" * 21, "shift_start": "06:00", "shift_end": "14:00"}],
    }
    assert client.post("/api/settings/locations", headers=site["headers"], json=create).status_code == 422


def test_shift_save_error_codes(site):
    url = f"/api/settings/locations/{site['id']}/shifts"
    body = {"shifts": [{"label": "Gate", "shift_start": "06:00", "shift_end": "14:00"}]}
    assert client.put(url, json=body).status_code == 401
    assert client.put(url, headers=auth("supervisor.demo"), json=body).status_code == 403
    missing = client.put("/api/settings/locations/loc-missing/shifts", headers=site["headers"], json=body)
    assert missing.status_code == 404
    assert client.put(url, headers=site["headers"], json={"shifts": [{"label": 5}]}).status_code == 422


def check_in(site, guard, clock, monkeypatch):
    monkeypatch.setattr(demo_app, "checkin_now", lambda: clock.astimezone(timezone.utc))
    return client.post(
        "/api/attendance/checkin",
        headers=site["headers"],
        json={"employee_id": guard, "location_id": site["id"], "confirm_second_shift": True},
    )


def add_guard(site):
    digits = uuid.uuid4().hex[:4].translate(str.maketrans("abcdef", "123456"))
    body = {"name": "Name Test Guard", "phone": "+91 90000 5" + digits, "location_id": site["id"]}
    response = client.post("/api/employees", headers=site["headers"], json=body)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def stored_label(guard):
    with engine.connect() as c:
        return c.execute(
            text(
                "SELECT s.shift_label FROM demo_attendance a JOIN demo_attendance_shifts s ON s.attendance_id=a.id "
                "WHERE a.employee_id=:e"
            ),
            {"e": guard},
        ).scalar_one()


def test_check_in_stores_the_display_name(site, monkeypatch):
    guard = add_guard(site)
    response = check_in(site, guard, datetime(2026, 2, 17, 9, 30, tzinfo=LOCAL_TZ), monkeypatch)
    assert response.status_code == 200, response.text
    # 09:30 fits both morning shifts; the nearest start is the second one (09:00).
    assert response.json()["shift"]["name"] == "Morning shift 2"
    assert stored_label(guard) == "Morning shift 2"


def test_old_record_with_no_label_gets_the_suggested_name(site, monkeypatch):
    guard = add_guard(site)
    assert check_in(site, guard, datetime(2026, 2, 17, 21, 0, tzinfo=LOCAL_TZ), monkeypatch).status_code == 200
    # An old record: the shift copy has no name.
    with engine.begin() as c:
        c.execute(
            text(
                "UPDATE demo_attendance_shifts SET shift_label=NULL WHERE attendance_id IN "
                "(SELECT id FROM demo_attendance WHERE employee_id=:e)"
            ),
            {"e": guard},
        )
    assert stored_label(guard) is None
    headers, query = site["headers"], f"month={MONTH}&day={DAY}&location_id={site['id']}"

    monthly = client.get(f"/api/reports/monthly?{query}", headers=headers).json()["rows"]
    assert [r["shift_label"] for r in monthly if r["employee_id"] == guard] == ["Night shift"]

    attendance = client.get(f"/api/attendance?location_id={site['id']}&day={DAY}&by_shift=1", headers=headers).json()
    assert [r["shift_label"] for r in attendance["rows"] if r["employee_id"] == guard] == ["Night shift"]

    summary = client.get(f"/api/reports/summary?month={MONTH}&location_id={site['id']}", headers=headers).json()
    day = next(d for d in summary["days"] if d["day"] == DAY.isoformat())
    assert [s["label"] for s in day["shifts"]] == ["Night shift"]

    csv_rows = list(csv.DictReader(io.StringIO(client.get(f"/api/reports/export.csv?{query}", headers=headers).text)))
    assert [r["shift"] for r in csv_rows if r["employee_id"] == guard] == ["Night shift"]

    sheet = load_workbook(BytesIO(client.get(f"/api/reports/export.xlsx?{query}", headers=headers).content))[
        "Attendance"
    ]
    header = [c.value for c in sheet[1]]
    shift_col, id_col = header.index("Shift"), header.index("Employee ID")
    values = [r[shift_col] for r in sheet.iter_rows(min_row=2, values_only=True) if r[id_col] == guard]
    assert values == ["Night shift"]


def test_formula_like_shift_name_is_plain_text_in_exports(site, monkeypatch):
    first, second, third = listed_shifts(site)
    saved = client.put(
        f"/api/settings/locations/{site['id']}/shifts",
        headers=site["headers"],
        json={"shifts": [{**first, "label": "=1+1"}, second, third]},
    )
    assert saved.status_code == 200, saved.text
    guard = add_guard(site)
    assert check_in(site, guard, datetime(2026, 2, 17, 6, 10, tzinfo=LOCAL_TZ), monkeypatch).status_code == 200
    assert stored_label(guard) == "=1+1"
    headers, query = site["headers"], f"month={MONTH}&day={DAY}&location_id={site['id']}"

    csv_rows = list(csv.DictReader(io.StringIO(client.get(f"/api/reports/export.csv?{query}", headers=headers).text)))
    assert [r["shift"] for r in csv_rows if r["employee_id"] == guard] == ["'=1+1"]

    sheet = load_workbook(BytesIO(client.get(f"/api/reports/export.xlsx?{query}", headers=headers).content))[
        "Attendance"
    ]
    header = [c.value for c in sheet[1]]
    shift_col, id_col = header.index("Shift"), header.index("Employee ID")
    cells = [r[shift_col] for r in sheet.iter_rows(min_row=2) if r[id_col].value == guard]
    assert [(c.value, c.data_type) for c in cells] == [("=1+1", "s")]
