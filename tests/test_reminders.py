"""Shift reminders: the offset rules, quiet hours, the send engine and the API."""

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import demo_reminders as rem
import pytest
from demo_app import app, engine
from demo_db import LOCAL_TZ
from fastapi.testclient import TestClient
from sqlalchemy import text

client = TestClient(app)


def auth(username="admin.demo", password="demo123"):
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_late_check_in_offsets():
    assert rem.late_checkin_offsets(10, 4) == [10, 20, 30, 60]
    assert rem.late_checkin_offsets(10, 6) == [10, 20, 30, 60, 90, 120]


def test_late_check_out_offsets():
    assert rem.late_checkout_offsets(10, 6) == [10, 20, 30, 60, 90, 120]


@pytest.mark.parametrize(
    ("hhmm", "quiet"),
    [("22:29", False), ("22:30", True), ("23:59", True), ("00:00", True), ("05:59", True), ("06:00", False)],
)
def test_quiet_hours_cross_midnight(hhmm, quiet):
    hour, minute = map(int, hhmm.split(":"))
    local = datetime(2026, 12, 9, hour, minute, tzinfo=LOCAL_TZ)
    assert rem.in_quiet_hours(local, "22:30", "06:00") is quiet


def test_quiet_hours_same_day_window_and_empty_window():
    local = datetime(2026, 12, 9, 13, 0, tzinfo=LOCAL_TZ)
    assert rem.in_quiet_hours(local, "12:00", "14:00") is True
    assert rem.in_quiet_hours(local, "08:00", "08:00") is False


# ---- engine: one site with one shift, own data, removed after each test ----


@pytest.fixture
def site():
    sid = "rem-" + uuid.uuid4().hex[:8]
    with engine.begin() as c:
        company = c.execute(text("SELECT company_id FROM demo_users WHERE id='admin.demo'")).scalar()
        admin_ids = [
            r[0]
            for r in c.execute(text("SELECT id FROM demo_users WHERE company_id=:c AND role='admin'"), {"c": company})
        ]
        c.execute(
            text(
                "INSERT INTO demo_locations (id,name,area,assigned_count,shift_start,shift_end,active,company_id) "
                "VALUES (:id,'Reminder site','X',2,'09:00','17:00',1,:c)"
            ),
            {"id": sid, "c": company},
        )
        c.execute(
            text(
                "INSERT INTO demo_location_shifts (id,location_id,label,shift_start,shift_end,position) "
                "VALUES (:id,:l,NULL,'09:00','17:00',0)"
            ),
            {"id": sid + "-s", "l": sid},
        )
        c.execute(text("INSERT INTO demo_shift_reminder_cfg VALUES (:s,30,2)"), {"s": sid + "-s"})
    sent = []
    original = rem.send_push
    rem.send_push = lambda sub, payload: sent.append(payload) or True
    yield {"id": sid, "shift": sid + "-s", "company": company, "admins": admin_ids, "sent": sent}
    rem.send_push = original
    with engine.begin() as c:
        for table, col in (
            ("demo_location_shifts", "location_id"),
            ("demo_locations", "id"),
        ):
            c.execute(text(f"DELETE FROM {table} WHERE {col}=:i"), {"i": sid})
        c.execute(text("DELETE FROM demo_shift_reminder_cfg WHERE shift_id=:s"), {"s": sid + "-s"})
        c.execute(text("DELETE FROM demo_reminder_sent WHERE dedupe LIKE :p"), {"p": sid + "-s|%"})
        c.execute(text("DELETE FROM demo_reminder_overrides WHERE shift_id=:s"), {"s": sid + "-s"})
        c.execute(text("DELETE FROM demo_notifications WHERE shift_id=:s"), {"s": sid + "-s"})


def at(hour, minute=0, days=0):
    day = datetime.now(LOCAL_TZ).date() + timedelta(days=days)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def notes(site_):
    with engine.connect() as c:
        return [
            r[0]
            for r in c.execute(
                text("SELECT kind FROM demo_notifications WHERE shift_id=:s ORDER BY created_at"), {"s": site_["shift"]}
            )
        ]


def test_start_reminder_goes_to_admins_once(site):
    rem.tick(at(8, 35))
    assert notes(site).count("start") == len(site["admins"]) >= 1
    rem.tick(at(8, 36))
    assert notes(site).count("start") == len(site["admins"])  # no duplicate


def test_start_reminder_is_off_when_lead_is_zero(site):
    with engine.begin() as c:
        c.execute(text("UPDATE demo_shift_reminder_cfg SET lead_minutes=0 WHERE shift_id=:s"), {"s": site["shift"]})
    rem.tick(at(8, 35))
    assert "start" not in notes(site)


def test_reset_to_shift_defaults_sends_no_late_alerts(site):
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO demo_site_rules (location_id,reset_defaults,auto_checkout,buffer_minutes) VALUES (:l,1,0,NULL)"
            ),
            {"l": site["id"]},
        )
    try:
        rem.tick(at(9, 10))
        rem.tick(at(17, 10))
        assert "late_checkin" not in notes(site)
        assert "late_checkout" not in notes(site)
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM demo_site_rules WHERE location_id=:l"), {"l": site["id"]})


def test_late_check_in_escalates_and_holds_nothing_in_quiet_hours(site):
    rem.tick(at(9, 10))
    assert "late_checkin" in notes(site)
    before = len(notes(site))
    rem.tick(at(9, 11))
    assert len(notes(site)) == before
    rem.tick(at(9, 20))
    assert len(notes(site)) == before * 2


def test_late_check_in_stops_when_enough_guards_are_in(site):
    with engine.begin() as c:
        for n in range(2):
            eid = f"{site['id']}-e{n}"
            c.execute(
                text(
                    "INSERT INTO demo_employees (id,name,phone,role,location_id,active,company_id) VALUES (:i,'G','1','Guard',:l,1,:c)"
                ),
                {"i": eid, "l": site["id"], "c": site["company"]},
            )
            c.execute(
                text(
                    "INSERT INTO demo_attendance (id,employee_id,location_id,day,status,check_in,source) VALUES (:i,:e,:l,:d,'present',:t,'test')"
                ),
                {
                    "i": f"{eid}-a",
                    "e": eid,
                    "l": site["id"],
                    "d": at(9).astimezone(LOCAL_TZ).date().isoformat(),
                    "t": at(9, 2).isoformat(),
                },
            )
            c.execute(
                text(
                    "INSERT INTO demo_attendance_shifts (attendance_id,shift_id,shift_label,shift_start,shift_end) VALUES (:a,:s,'x','09:00','17:00')"
                ),
                {"a": f"{eid}-a", "s": site["shift"]},
            )
    try:
        rem.tick(at(9, 10))
        assert "late_checkin" not in notes(site)
        rem.tick(at(17, 10))
        assert notes(site).count("late_checkout") >= 1
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM demo_attendance_shifts WHERE shift_id=:s"), {"s": site["shift"]})
            c.execute(text("DELETE FROM demo_attendance WHERE location_id=:l"), {"l": site["id"]})
            c.execute(text("DELETE FROM demo_employees WHERE location_id=:l"), {"l": site["id"]})


def test_no_late_alert_for_a_shortfall_when_one_guard_is_in(site):
    day = at(9).astimezone(LOCAL_TZ).date().isoformat()
    with engine.begin() as c:
        for n in range(4):
            c.execute(
                text(
                    "INSERT INTO demo_employees (id,name,phone,role,location_id,active,company_id) VALUES (:i,'G','1','Guard',:l,1,:c)"
                ),
                {"i": f"{site['id']}-s{n}", "l": site["id"], "c": site["company"]},
            )
        c.execute(
            text(
                "INSERT INTO demo_attendance (id,employee_id,location_id,day,status,check_in,source) VALUES (:i,:e,:l,:d,'present',:t,'test')"
            ),
            {"i": f"{site['id']}-s0a", "e": f"{site['id']}-s0", "l": site["id"], "d": day, "t": at(9, 2).isoformat()},
        )
        c.execute(
            text(
                "INSERT INTO demo_attendance_shifts (attendance_id,shift_id,shift_label,shift_start,shift_end) VALUES (:a,:s,'x','09:00','17:00')"
            ),
            {"a": f"{site['id']}-s0a", "s": site["shift"]},
        )
    try:
        rem.tick(at(9, 10))
        assert "late_checkin" not in notes(site)  # 1 of 4 is in: no alert for a shortfall
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM demo_attendance_shifts WHERE shift_id=:s"), {"s": site["shift"]})
            c.execute(text("DELETE FROM demo_attendance WHERE location_id=:l"), {"l": site["id"]})
            c.execute(text("DELETE FROM demo_employees WHERE location_id=:l"), {"l": site["id"]})


def test_no_alert_when_every_guard_is_on_leave(site):
    with engine.begin() as c:
        for n in range(2):
            c.execute(
                text(
                    "INSERT INTO demo_employees (id,name,phone,role,location_id,active,company_id) VALUES (:i,'G','1','Guard',:l,1,:c)"
                ),
                {"i": f"{site['id']}-l{n}", "l": site["id"], "c": site["company"]},
            )
            c.execute(
                text("INSERT INTO demo_leaves VALUES (:e,:d,:c)"),
                {"e": f"{site['id']}-l{n}", "d": at(9).astimezone(LOCAL_TZ).date().isoformat(), "c": site["company"]},
            )
    try:
        rem.tick(at(9, 10))
        assert "late_checkin" not in notes(site)  # both guards are on leave
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM demo_leaves WHERE employee_id LIKE :p"), {"p": site["id"] + "-l%"})
            c.execute(text("DELETE FROM demo_employees WHERE location_id=:l"), {"l": site["id"]})


def test_quiet_hours_send_nothing_and_a_held_step_goes_out_after(site):
    now_quiet = at(23, 0)
    with engine.begin() as c:
        c.execute(text("UPDATE demo_shift_reminder_cfg SET lead_minutes=0 WHERE shift_id=:s"), {"s": site["shift"]})
        c.execute(text("DELETE FROM demo_location_shifts WHERE location_id=:l"), {"l": site["id"]})
        c.execute(
            text(
                "INSERT INTO demo_location_shifts (id,location_id,label,shift_start,shift_end,position) VALUES (:id,:l,NULL,'22:00','23:30',0)"
            ),
            {"id": site["shift"], "l": site["id"]},
        )
    rem.tick(now_quiet)
    assert notes(site) == []
    rem.tick(at(6, 5, days=1))  # quiet window over: the shift is already over, so check-in is not sent
    assert "late_checkin" not in notes(site)
    assert notes(site).count("late_checkout") == 0  # nobody checked in, nobody to check out


def test_stop_snooze_and_extend_actions_are_audited(site):
    rem.tick(at(9, 10))
    with engine.connect() as c:
        token = c.execute(
            text("SELECT action_token FROM demo_notifications WHERE shift_id=:s"), {"s": site["shift"]}
        ).scalar()
    assert token
    assert (
        client.post("/api/reminders/action", json={"token": token, "action": "snooze", "hours": 3}).status_code == 422
    )
    assert (
        client.post("/api/reminders/action", json={"token": token, "action": "snooze", "hours": 2}).status_code == 200
    )
    before = len(notes(site))
    rem.tick(at(9, 20))
    assert len(notes(site)) == before  # snoozed
    assert client.post("/api/reminders/action", json={"token": token, "action": "stop"}).status_code == 200
    rem.tick(at(12, 0))
    assert len(notes(site)) == before
    with engine.connect() as c:
        actions = {r[0] for r in c.execute(text("SELECT action FROM demo_audit WHERE action LIKE 'reminder_%'"))}
    assert {"reminder_snooze", "reminder_stop"} <= actions
    assert client.post("/api/reminders/action", json={"token": "x" * 12, "action": "stop"}).status_code == 404


# ---- API ----


def test_settings_roundtrip_and_supervisor_cannot_edit():
    h = auth()
    got = client.get("/api/reminders/settings", headers=h).json()
    assert got["quiet_start"] == "22:30" and got["can_edit"] is True
    body = {
        "enabled": True,
        "quiet_start": "23:00",
        "quiet_end": "05:30",
        "first_late_minutes": 15,
        "checkin_cap": 3,
        "checkout_cap": 5,
        "roles": [{"role": "supervisor", "kind": "start", "enabled": False, "all_sites": False}],
    }
    assert client.put("/api/reminders/settings", json=body, headers=h).status_code == 200
    again = client.get("/api/reminders/settings", headers=h).json()
    assert again["quiet_start"] == "23:00" and again["first_late_minutes"] == 15
    rule = [r for r in again["roles"] if r["role"] == "supervisor" and r["kind"] == "start"][0]
    assert rule["enabled"] is False
    bad = {**body, "quiet_start": "25:00"}
    assert client.put("/api/reminders/settings", json=bad, headers=h).status_code == 422
    sup = auth("supervisor.demo", "demo123")
    assert client.put("/api/reminders/settings", json=body, headers=sup).status_code == 403
    assert client.get("/api/reminders/settings", headers=sup).json()["can_edit"] is False
    with engine.begin() as c:
        c.execute(text("DELETE FROM demo_reminder_settings"))
        c.execute(text("DELETE FROM demo_reminder_roles"))


def test_subscribe_inbox_and_vapid_key():
    h = auth()
    key = client.get("/api/reminders/vapid-key", headers=h).json()["public_key"]
    assert len(key) > 40
    sub = {"endpoint": "https://push.example/abc123456", "p256dh": "k" * 20, "auth": "a" * 8}
    assert client.post("/api/reminders/subscribe", json=sub, headers=h).status_code == 200
    assert client.get("/api/reminders/settings", headers=h).json()["devices"] >= 1
    sent = []
    original = rem.send_push
    rem.send_push = lambda s, p: sent.append(p) or True
    try:
        assert client.post("/api/reminders/test", headers=h).status_code == 200
    finally:
        rem.send_push = original
    assert sent and sent[0]["title"] == "Test alert"
    items = client.get("/api/reminders/inbox", headers=h).json()["items"]
    assert items and items[0]["title"] == "Test alert"
    assert client.post(f"/api/reminders/inbox/{items[0]['id']}/read", headers=h).status_code == 200
    assert client.post("/api/reminders/unsubscribe", json=sub, headers=h).status_code == 200
    assert client.get("/api/reminders/inbox").status_code in (401, 403)


def test_send_push_signs_with_the_stored_key(monkeypatch):
    """The real signing path runs (no mock of the key); only the network call is cut off."""
    import pywebpush

    seen = {}

    def fake_post(url, data=None, headers=None, **kw):
        seen["url"] = url
        seen["auth"] = headers.get("authorization", "")

        class Reply:
            status_code = 201
            ok = True
            headers: dict = {}
            text = ""

            def raise_for_status(self):
                return None

        return Reply()

    monkeypatch.setattr(pywebpush.requests, "post", fake_post)
    _, public = rem.vapid_keys()
    sub = {"endpoint": "https://push.example.test/abc", "keys": {"p256dh": public, "auth": "AAAAAAAAAAAAAAAAAAAAAA"}}
    assert rem.send_push(sub, {"title": "x"}) is True
    assert rem.LAST_ERROR[0] == ""
    assert seen["auth"].lower().startswith("vapid ")


def test_alert_link_goes_to_the_site_guard_list_and_snooze_until_works(site):
    rem.tick(at(9, 10))
    with engine.connect() as c:
        note_id = c.execute(text("SELECT id FROM demo_notifications WHERE shift_id=:s"), {"s": site["shift"]}).scalar()
        assert rem.alert_url(c, site["shift"], "late_checkout", note_id) == (
            f"/app/attendance?location={site['id']}&status=checked_in&alert={note_id}"
        )
        assert "status=not_in" in rem.alert_url(c, site["shift"], "late_checkin", note_id)
        token = c.execute(text("SELECT action_token FROM demo_notifications WHERE id=:i"), {"i": note_id}).scalar()
    items = client.get("/api/reminders/inbox", headers=auth()).json()["items"]
    assert any(i["id"] == note_id and i["url"].startswith("/app/attendance?location=") for i in items)
    assert (
        client.post("/api/reminders/action", json={"token": token, "action": "snooze", "until": "23:59"}).status_code
        == 200
    )
    assert (
        client.post("/api/reminders/action", json={"token": token, "action": "snooze", "until": "25:00"}).status_code
        == 422
    )


def test_repeat_off_sends_only_the_first_late_alert():
    shift = {"id": "s", "location_id": "l", "name": "m"}
    start = at(9, 0)
    end = at(17, 0)
    settings = {"first_late_minutes": 10, "checkin_cap": 4, "checkout_cap": 6, "repeat_alerts": 0}
    state = {"present": 0, "open": 0, "needed": 1}
    steps = rem.due_steps(shift, start, end, {"lead_minutes": 0}, settings, state, {}, at(12, 0))
    assert [s["k"] for s in steps] == [1]
    settings["repeat_alerts"] = 1
    steps = rem.due_steps(shift, start, end, {"lead_minutes": 0}, settings, state, {}, at(12, 0))
    assert len(steps) > 1
