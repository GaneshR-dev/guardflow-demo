"""Billing set-up: company details, staff types, site prices, guard types."""

import os
import sys
import uuid

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from demo_app import app, engine
from fastapi.testclient import TestClient
from sqlalchemy import text

client = TestClient(app)


def auth(user="admin.demo"):
    r = client.post("/api/login", json={"username": user, "password": "demo123"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


def clean():
    with engine.begin() as c:
        for t in (
            "demo_staff_types",
            "demo_site_prices",
            "demo_employee_type",
            "demo_site_billing",
            "demo_company_billing",
        ):
            c.execute(text(f"DELETE FROM {t}"))


def test_company_details_validate_and_save():
    clean()
    h = auth()
    assert client.put("/api/billing/company", json={"gstin": "bad"}, headers=h).status_code == 422
    ok = {
        "gstin": "29abcde1234f1z5",
        "pan": "abcde1234f",
        "bank_name": "Test Bank",
        "account_number": "1234 5678 9012",
        "ifsc": "abcd0123456",
    }
    r = client.put("/api/billing/company", json=ok, headers=h)
    assert r.status_code == 200, r.text
    got = client.get("/api/billing/overview", headers=h).json()["company"]
    assert (
        got["gstin"] == "29ABCDE1234F1Z5" and got["account_number"] == "123456789012" and got["ifsc"] == "ABCD0123456"
    )


def test_staff_types_first_is_default_and_names_are_unique():
    clean()
    h = auth()
    a = client.post("/api/billing/staff-types", json={"name": "Security guard"}, headers=h).json()["id"]
    b = client.post("/api/billing/staff-types", json={"name": "Housekeeping"}, headers=h).json()["id"]
    assert client.post("/api/billing/staff-types", json={"name": "security GUARD"}, headers=h).status_code == 409
    types = {t["id"]: t for t in client.get("/api/billing/staff-types", headers=h).json()["staff_types"]}
    assert types[a]["is_default"] and not types[b]["is_default"]
    assert client.patch(f"/api/billing/staff-types/{a}", json={"active": False}, headers=h).status_code == 409
    assert client.patch(f"/api/billing/staff-types/{b}", json={"is_default": True}, headers=h).status_code == 200
    assert client.patch(f"/api/billing/staff-types/{a}", json={"active": False}, headers=h).status_code == 200


def test_site_prices_and_guard_type():
    clean()
    h = auth()
    t = client.post("/api/billing/staff-types", json={"name": "Supervisor"}, headers=h).json()["id"]
    site = client.get("/api/billing/overview", headers=h).json()["sites"][0]["id"]
    r = client.put(
        f"/api/billing/sites/{site}",
        json={"billing_address": "1 Test Road", "gst_enabled": True, "gstin": "29ABCDE1234F1Z5", "prices": {t: 650.5}},
        headers=h,
    )
    assert r.status_code == 200, r.text
    got = [s for s in client.get("/api/billing/overview", headers=h).json()["sites"] if s["id"] == site][0]
    assert got["prices"] == {t: 650.5} and got["gst_enabled"] is True
    bad = client.put(f"/api/billing/sites/{site}", json={"prices": {"nope": 1}}, headers=h)
    assert bad.status_code == 422
    emp = client.get("/api/employees", headers=h).json()[0]["id"]
    assert client.put(f"/api/billing/employees/{emp}/type", json={"staff_type_id": t}, headers=h).status_code == 200
    assert client.get("/api/billing/staff-types", headers=h).json()["employee_types"][emp] == t
    assert client.put(f"/api/billing/employees/{emp}/type", json={"staff_type_id": None}, headers=h).status_code == 200


def test_supervisor_cannot_write_or_read_prices_but_reads_types():
    clean()
    h = auth()
    client.post("/api/billing/staff-types", json={"name": "Guard"}, headers=h)
    s = auth("supervisor.demo")
    assert client.get("/api/billing/staff-types", headers=s).status_code == 200
    assert client.get("/api/billing/overview", headers=s).status_code == 403
    assert (
        client.post("/api/billing/staff-types", json={"name": "X" + uuid.uuid4().hex[:4]}, headers=s).status_code == 403
    )
    assert client.put("/api/billing/company", json={}, headers=s).status_code == 403
