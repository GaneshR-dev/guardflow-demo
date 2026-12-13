"""The one-time cleanups that run after the import of the sample data."""

import os
import sys
from datetime import datetime, timezone

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import demo_import
from demo_app import engine
from sqlalchemy import text


def add_alert(note_id, shift_id):
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO demo_notifications "
                "(id,user_id,kind,title,body,shift_id,instance_start,action_token,created_at) "
                "VALUES (:i,'admin.demo','auto_checkout','Auto check-out done','3 guards',:s,NULL,NULL,:at)"
            ),
            {"i": note_id, "s": shift_id, "at": datetime.now(timezone.utc).isoformat()},
        )


def alerts():
    with engine.connect() as c:
        return {r[0] for r in c.execute(text("SELECT id FROM demo_notifications"))}


def test_an_alert_of_a_deleted_shift_is_removed_once_and_other_alerts_stay():
    with engine.begin() as c:
        c.execute(
            text("INSERT OR IGNORE INTO demo_reminder_keys (name,value) VALUES (:n,'1')"), {"n": demo_import.FLAG}
        )
        c.execute(text("DELETE FROM demo_reminder_keys WHERE name='orphan_alerts_removed'"))
    add_alert("note-orphan", "shift-that-is-gone")
    add_alert("note-live", "loc-hsr-shift-1")
    add_alert("note-no-shift", None)
    demo_import.remove_orphan_alerts()
    left = alerts()
    assert "note-orphan" not in left
    assert {"note-live", "note-no-shift"} <= left
    # The cleanup runs once: a later alert is left alone.
    add_alert("note-orphan-2", "shift-that-is-gone")
    demo_import.remove_orphan_alerts()
    assert "note-orphan-2" in alerts()
    with engine.begin() as c:
        c.execute(text("DELETE FROM demo_notifications WHERE id LIKE 'note-%'"))
