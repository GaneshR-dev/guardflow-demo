"""Database engine, configuration and schema for the Guardian attendance demo API."""

from __future__ import annotations

import os
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from demo_shifts import as_local, nearest_shift
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
LOCAL_TZ = ZoneInfo(os.environ.get("APP_TIMEZONE", "Asia/Kolkata"))
DB_URL = os.environ.get("DATABASE_URL", "sqlite:///./guardflow-demo.db")
if DB_URL.startswith("postgres://"):
    DB_URL = DB_URL.replace("postgres://", "postgresql+psycopg://", 1)
engine_kwargs = {"connect_args": {"check_same_thread": False}} if DB_URL.startswith("sqlite") else {}
if DB_URL.startswith("sqlite") and ":memory:" in DB_URL:
    engine_kwargs["poolclass"] = StaticPool
engine = create_engine(DB_URL, **engine_kwargs)
DEMO_MODE = os.environ.get("DEMO_MODE", "true" if DB_URL.startswith("sqlite") else "false").lower() == "true"


def init_db() -> None:
    statements = [
        "CREATE TABLE IF NOT EXISTS demo_users (id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, salt TEXT NOT NULL, password TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS demo_user_locations (user_id TEXT NOT NULL, location_id TEXT NOT NULL, PRIMARY KEY (user_id, location_id))",
        "CREATE TABLE IF NOT EXISTS demo_sessions (token TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS demo_locations (id TEXT PRIMARY KEY, name TEXT NOT NULL, area TEXT NOT NULL, assigned_count INTEGER NOT NULL, shift_start TEXT, shift_end TEXT, active INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE IF NOT EXISTS demo_employees (id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL, role TEXT NOT NULL, location_id TEXT, active INTEGER NOT NULL)",
        "CREATE TABLE IF NOT EXISTS demo_attendance (id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, location_id TEXT NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL, check_in TEXT, check_out TEXT, source TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS demo_audit (id TEXT PRIMARY KEY, at TEXT NOT NULL, user_id TEXT NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS demo_login_attempts (id TEXT PRIMARY KEY, at TEXT NOT NULL, username TEXT NOT NULL)",
        # NOTE: demo_location_shifts is deliberately NOT created in this list - see
        # _ensure_location_shifts, called from _migrate_schema below.
    ]
    if engine.dialect.name == "sqlite":
        with engine.begin() as c:
            _acquire_sqlite_startup_lock(c)
            for statement in statements:
                c.execute(text(statement))
            _migrate_schema(c)
        return
    with engine.begin() as c:
        _acquire_pg_startup_lock(c)
        for statement in statements:
            c.execute(text(statement))
        _migrate_schema(c)


def _columns(c, table: str) -> dict:
    """Column name -> nullable flag for one table, on either supported database."""
    if engine.dialect.name == "sqlite":
        return {row[1]: not row[3] for row in c.execute(text(f"PRAGMA table_info({table})"))}
    rows = c.execute(
        text(
            "SELECT column_name, is_nullable FROM information_schema.columns "
            "WHERE table_name=:table AND table_schema=current_schema()"
        ),
        {"table": table},
    )
    return {row[0]: row[1] == "YES" for row in rows}


MIGRATION_LOCK_KEY = 84520131  # advisory-lock key serializing concurrent startup migrations


def _acquire_sqlite_startup_lock(c) -> None:
    """Serialize concurrent starters on SQLite: the write takes the DB write lock immediately."""
    c.execute(text("CREATE TABLE IF NOT EXISTS demo_migration_lock (id INTEGER PRIMARY KEY, started TEXT)"))
    c.execute(text("INSERT OR REPLACE INTO demo_migration_lock (id, started) VALUES (1, 'startup')"))


def _acquire_pg_startup_lock(c) -> None:
    """Serialize concurrent starters on PostgreSQL with a bounded wait and a loud, safe failure.

    Transaction-scoped advisory lock: released automatically by commit or rollback, so a failed
    startup can never strand a lock on a pooled connection. Also bounds the DDL wait on
    ordinary readers/writers via lock_timeout, so a blocked startup cannot queue-stall the app.
    """
    acquired = False
    for _ in range(30):  # bounded: about 15 seconds
        if c.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK_KEY}).scalar():
            acquired = True
            break
        time.sleep(0.5)
    if not acquired:
        raise RuntimeError(
            "Could not acquire the database migration lock within about 15 seconds. "
            "Another instance may still be migrating; retry startup. No schema changes were made."
        )
    c.execute(text("SET LOCAL lock_timeout = '10s'"))
    c.execute(text("SET LOCAL statement_timeout = '60s'"))


LOCATION_SHIFTS_COLUMNS = ("id", "location_id", "label", "shift_start", "shift_end", "position")

# The exact PostgreSQL shape the app creates and is willing to reuse: column -> (udt, is_nullable).
_LOCATION_SHIFTS_PG_SHAPE = {
    "id": ("text", "NO"),
    "location_id": ("text", "NO"),
    "label": ("text", "YES"),
    "shift_start": ("text", "NO"),
    "shift_end": ("text", "NO"),
    "position": ("int4", "NO"),
}


def _location_shifts_shape_problems(c) -> list:
    """PostgreSQL only: every way a pre-existing shift table deviates from the contract.

    Checking names is not validation. A reusable table has exactly the expected columns
    with the expected types and nullability, a primary key on id, and no extra NOT NULL
    column without a default (an insert from this app would fail on one). Returns the
    list of problems found; empty means the table is safe to use.
    """
    rows = c.execute(
        text(
            "SELECT column_name, udt_name, is_nullable, column_default "
            "FROM information_schema.columns "
            "WHERE table_schema=current_schema() AND table_name='demo_location_shifts'"
        )
    ).mappings()
    cols = {r["column_name"]: r for r in rows}
    problems = []
    for name, (udt, nullable) in _LOCATION_SHIFTS_PG_SHAPE.items():
        col = cols.get(name)
        if col is None:
            problems.append(f"missing column {name}")
        elif col["udt_name"] != udt:
            problems.append(f"column {name} has type {col['udt_name']}, expected {udt}")
        elif col["is_nullable"] != nullable:
            problems.append(f"column {name} nullability is {col['is_nullable']}, expected {nullable}")
    for name in sorted(set(cols) - set(_LOCATION_SHIFTS_PG_SHAPE)):
        col = cols[name]
        if col["is_nullable"] == "NO" and col["column_default"] is None:
            problems.append(f"extra column {name} is NOT NULL without a default")
    pk = [
        r[0]
        for r in c.execute(
            text(
                "SELECT a.attname FROM pg_constraint con "
                "JOIN pg_class t ON t.oid = con.conrelid "
                "JOIN pg_namespace n ON n.oid = t.relnamespace "
                "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(con.conkey) "
                "WHERE n.nspname=current_schema() AND t.relname='demo_location_shifts' "
                "AND con.contype='p' ORDER BY array_position(con.conkey, a.attnum)"
            )
        )
    ]
    if pk != ["id"]:
        problems.append(f"primary key is ({', '.join(pk)})" if pk else "no primary key")
    return problems


def _location_shifts_index_problem(c):
    """PostgreSQL only: (problem, enforced) for the (location_id, position) guarantee.

    A same-name index proves nothing: only a valid, non-partial UNIQUE index on exactly
    (location_id, position) of demo_location_shifts counts (any name is fine - an
    equivalent index under another name already enforces the rule). A same-name index
    with any other definition, or the name taken by an index on another table, is a
    conflict the boot must report instead of stepping around.
    """
    rows = (
        c.execute(
            text(
                "SELECT cls.relname AS index_name, idx.indisunique AS unique, idx.indisvalid AS valid, "
                "idx.indpred IS NOT NULL AS partial, "
                "(SELECT array_agg(a.attname ORDER BY k.n) "
                "FROM unnest(idx.indkey) WITH ORDINALITY AS k(attnum, n) "
                "LEFT JOIN pg_attribute a ON a.attrelid=idx.indrelid AND a.attnum=k.attnum) AS cols "
                "FROM pg_index idx "
                "JOIN pg_class cls ON cls.oid=idx.indexrelid "
                "JOIN pg_class t ON t.oid=idx.indrelid "
                "JOIN pg_namespace n ON n.oid=t.relnamespace "
                "WHERE n.nspname=current_schema() AND t.relname='demo_location_shifts'"
            )
        )
        .mappings()
        .all()
    )

    def equivalent(r) -> bool:
        return bool(r["unique"] and r["valid"] and not r["partial"] and list(r["cols"]) == ["location_id", "position"])

    for r in rows:
        if r["index_name"] == "demo_location_shifts_loc_pos" and not equivalent(r):
            return (
                "index demo_location_shifts_loc_pos exists but is not a valid non-partial "
                "unique index on (location_id, position)",
                True,
            )
    if any(equivalent(r) for r in rows):
        return (None, True)
    collision = c.execute(
        text(
            "SELECT t.relname FROM pg_class cls "
            "JOIN pg_namespace n ON n.oid=cls.relnamespace "
            "JOIN pg_index idx ON idx.indexrelid=cls.oid "
            "JOIN pg_class t ON t.oid=idx.indrelid "
            "WHERE n.nspname=current_schema() AND cls.relname='demo_location_shifts_loc_pos' "
            "AND t.relname <> 'demo_location_shifts'"
        )
    ).first()
    if collision:
        return (
            f"an index named demo_location_shifts_loc_pos already exists on table {collision[0]}",
            False,
        )
    return (None, False)


def _ensure_location_shifts(c) -> None:
    """Create the shift-window table and its position index exactly once; validate shape.

    CREATE TABLE/INDEX IF NOT EXISTS takes a table-level lock (ShareLock for the index)
    on PostgreSQL even when the object already exists, and that lock can deadlock
    against an in-flight shift replacement holding the parent row lock. So existing
    objects are found through the catalog (no locks) and only actually created when
    missing. A pre-existing table or index that does not exactly match the contract
    stops the boot loudly and the whole boot transaction rolls back - foreign objects
    are never silently reused. (The deep shape check is PostgreSQL-only: SQLite demo
    databases are created by this app itself, so the column-name check suffices there.)
    """
    if engine.dialect.name == "sqlite":
        existing = _columns(c, "demo_location_shifts")
        if existing:
            missing = set(LOCATION_SHIFTS_COLUMNS) - set(existing)
            if missing:
                raise RuntimeError(
                    "demo_location_shifts exists with an incompatible shape "
                    f"(missing: {', '.join(sorted(missing))}); refusing to boot until it is reconciled. "
                    "No schema changes were made."
                )
        else:
            c.execute(
                text(
                    "CREATE TABLE demo_location_shifts (id TEXT PRIMARY KEY, location_id TEXT NOT NULL, label TEXT, shift_start TEXT NOT NULL, shift_end TEXT NOT NULL, position INTEGER NOT NULL)"
                )
            )
        have_index = c.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='index' AND name='demo_location_shifts_loc_pos'")
        ).first()
        if not have_index:
            c.execute(
                text("CREATE UNIQUE INDEX demo_location_shifts_loc_pos ON demo_location_shifts (location_id, position)")
            )
        return
    # PostgreSQL: fail closed on any deviation, then create only what is missing.
    have_table = c.execute(
        text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema=current_schema() AND table_name='demo_location_shifts'"
        )
    ).first()
    if have_table:
        problems = _location_shifts_shape_problems(c)
        if problems:
            raise RuntimeError(
                "demo_location_shifts exists with an incompatible shape "
                f"({'; '.join(problems)}); refusing to boot until it is reconciled. "
                "No schema changes were made."
            )
    else:
        c.execute(
            text(
                "CREATE TABLE demo_location_shifts (id TEXT PRIMARY KEY, location_id TEXT NOT NULL, label TEXT, shift_start TEXT NOT NULL, shift_end TEXT NOT NULL, position INTEGER NOT NULL)"
            )
        )
    problem, enforced = _location_shifts_index_problem(c)
    if problem:
        raise RuntimeError(f"{problem}; refusing to boot until it is reconciled. No schema changes were made.")
    if not enforced:
        c.execute(
            text("CREATE UNIQUE INDEX demo_location_shifts_loc_pos ON demo_location_shifts (location_id, position)")
        )


def _migrate_schema(c) -> None:
    """The actual schema steps; each is a no-op once applied. Runs inside one transaction."""
    location_columns = _columns(c, "demo_locations")
    for column in ("shift_start", "shift_end"):
        if column not in location_columns:
            c.execute(text(f"ALTER TABLE demo_locations ADD COLUMN {column} TEXT"))
    if "active" not in location_columns:
        c.execute(text("ALTER TABLE demo_locations ADD COLUMN active INTEGER NOT NULL DEFAULT 1"))
    # Supervisor logins become soft-disableable via a separate marker table instead of a
    # column on demo_users: a rolled-back deploy never touches it, so the schema itself
    # needs no undo. NOTE: a code rollback silently drops disable enforcement (old code
    # ignores the marker and previously disabled accounts can sign in again) - once the
    # control has been used, recover by forward-fixing, not by rolling back.
    c.execute(
        text(
            "CREATE TABLE IF NOT EXISTS demo_disabled_users (user_id TEXT PRIMARY KEY, disabled_at TEXT NOT NULL, disabled_by TEXT NOT NULL)"
        )
    )
    employee_columns = _columns(c, "demo_employees")
    if employee_columns.get("location_id") is False:
        # location_id became optional: unassigned employees are added first and placed later.
        if engine.dialect.name == "sqlite":
            # SQLite cannot relax a NOT NULL column in place, so rebuild the table.
            c.execute(
                text(
                    "CREATE TABLE demo_employees_new (id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL, role TEXT NOT NULL, location_id TEXT, active INTEGER NOT NULL)"
                )
            )
            c.execute(
                text("INSERT INTO demo_employees_new SELECT id,name,phone,role,location_id,active FROM demo_employees")
            )
            c.execute(text("DROP TABLE demo_employees"))
            c.execute(text("ALTER TABLE demo_employees_new RENAME TO demo_employees"))
        else:
            c.execute(text("ALTER TABLE demo_employees ALTER COLUMN location_id DROP NOT NULL"))
    # Multiple shift timings per branch: copy the original single pair into the new table
    # for locations that predate it. Idempotent: a location that already has rows keeps them,
    # so repeat boots and concurrent starters (under the startup lock) apply this at most once.
    _allow_sequential_attendance(c)
    _ensure_location_shifts(c)
    # The usual shift of a guard (issue #48). Added before the company column on a new
    # database, so company_id stays the last column there.
    if "default_shift_id" not in _columns(c, "demo_employees") and _columns(c, "demo_employees"):
        c.execute(text("ALTER TABLE demo_employees ADD COLUMN default_shift_id TEXT"))
    _ensure_companies(c)
    if engine.dialect.name != "sqlite":
        # Serialize the backfill against in-flight API replacements: PUT /shifts locks the
        # parent location row first, so this waits for any open replacement and the
        # NOT EXISTS check below then reads its committed rows. (SQLite serializes the
        # whole write transaction instead.)
        c.execute(
            text("SELECT id FROM demo_locations WHERE shift_start IS NOT NULL AND shift_end IS NOT NULL FOR UPDATE")
        )
    c.execute(
        text(
            "INSERT INTO demo_location_shifts (id, location_id, label, shift_start, shift_end, position) "
            "SELECT l.id || '-shift-1', l.id, NULL, l.shift_start, l.shift_end, 0 FROM demo_locations l "
            "WHERE l.shift_start IS NOT NULL AND l.shift_end IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM demo_location_shifts s WHERE s.location_id = l.id)"
        )
    )
    _ensure_shift_links(c)
    _ensure_buffer_time(c)


def _ensure_buffer_time(c) -> None:
    """Buffer time (issue #46). Additive and safe to repeat, on SQLite and PostgreSQL.

    The company has a check-in and a check-out buffer in minutes. The shift side table keeps
    the arrival ('on_time', 'late' or NULL) and the billed times of each record, worked out
    with the setting at that moment, so a later setting change does not change history.
    Old records keep NULL.
    """
    companies = _columns(c, "demo_companies")
    if "checkin_buffer_minutes" not in companies:
        c.execute(text("ALTER TABLE demo_companies ADD COLUMN checkin_buffer_minutes INTEGER NOT NULL DEFAULT 60"))
    if "checkout_buffer_minutes" not in companies:
        c.execute(text("ALTER TABLE demo_companies ADD COLUMN checkout_buffer_minutes INTEGER NOT NULL DEFAULT 0"))
    shifts = _columns(c, "demo_attendance_shifts")
    for column in ("arrival", "billed_check_in", "billed_check_out"):
        if column not in shifts:
            c.execute(text(f"ALTER TABLE demo_attendance_shifts ADD COLUMN {column} TEXT"))


def _ensure_shift_links(c) -> None:
    """Day and night shift separation (issue #48). Every step is additive and safe to repeat.

    Rollback safety: the shift of each attendance record is in a side table, not in new
    demo_attendance columns, because older code inserts attendance rows by position. The
    new columns on the other tables are nullable or have a default, and older code names
    its columns in every INSERT into those tables.
    """
    if "active" not in _columns(c, "demo_location_shifts"):
        c.execute(text("ALTER TABLE demo_location_shifts ADD COLUMN active INTEGER NOT NULL DEFAULT 1"))
    if "usual_shift_enabled" not in _columns(c, "demo_companies"):
        c.execute(text("ALTER TABLE demo_companies ADD COLUMN usual_shift_enabled INTEGER NOT NULL DEFAULT 0"))
    if not _columns(c, "demo_attendance_shifts"):
        # One row for each attendance record that has a shift, with a copy of the shift name
        # and times at check-in. A record with no row here has no shift ("No shift").
        c.execute(
            text(
                "CREATE TABLE IF NOT EXISTS demo_attendance_shifts (attendance_id TEXT PRIMARY KEY, "
                "shift_id TEXT NOT NULL, shift_label TEXT, shift_start TEXT NOT NULL, shift_end TEXT NOT NULL)"
            )
        )
        c.execute(text("CREATE INDEX IF NOT EXISTS demo_attendance_shifts_shift ON demo_attendance_shifts (shift_id)"))
        # Only when the table is new: a later boot must not give old records a shift that
        # an admin added afterwards.
        backfill_attendance_shifts(c)


def backfill_attendance_shifts(c) -> int:
    """Give each record with a check-in and no shift the nearest shift of its site, as
    shift_window() does. A site with no shifts gives no shift. Returns the rows added."""
    if not _columns(c, "demo_attendance"):
        return 0
    by_location: dict = {}
    for row in c.execute(
        text(
            "SELECT id,location_id,label,shift_start,shift_end FROM demo_location_shifts "
            "WHERE active=1 ORDER BY location_id,position"
        )
    ).mappings():
        by_location.setdefault(row["location_id"], []).append(dict(row))
    if not by_location:
        return 0
    params = []
    for row in c.execute(
        text(
            "SELECT a.id,a.location_id,a.check_in FROM demo_attendance a WHERE a.check_in IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM demo_attendance_shifts s WHERE s.attendance_id=a.id)"
        )
    ).mappings():
        shifts = by_location.get(row["location_id"])
        if not shifts:
            continue
        try:
            at = as_local(row["check_in"], LOCAL_TZ)
        except (ValueError, TypeError):
            continue  # an unreadable stored time gets no shift; the record itself is not changed
        shift = nearest_shift(shifts, at)[0]
        params.append(
            {
                "id": row["id"],
                "shift": shift["id"],
                "label": shift["label"],
                "start": shift["shift_start"],
                "end": shift["shift_end"],
            }
        )
    if params:
        c.execute(
            text(
                "INSERT INTO demo_attendance_shifts (attendance_id,shift_id,shift_label,shift_start,shift_end) "
                "VALUES (:id,:shift,:label,:start,:end)"
            ),
            params,
        )
    return len(params)


def _allow_sequential_attendance(c) -> None:
    """Keep every shift while removing the old one-record-per-day constraint."""
    if not _columns(c, "demo_attendance"):
        return
    if engine.dialect.name == "sqlite":
        old_unique = False
        for index in c.execute(text("PRAGMA index_list(demo_attendance)")):
            if index[2]:
                name = index[1].replace('"', '""')
                columns = [r[2] for r in c.execute(text(f'PRAGMA index_info("{name}")'))]
                old_unique |= columns == ["employee_id", "day"]
        if old_unique:
            indexes = list(
                c.execute(
                    text(
                        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='demo_attendance' AND sql IS NOT NULL"
                    )
                ).scalars()
            )
            c.execute(
                text(
                    "CREATE TABLE demo_attendance_next (id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, "
                    "location_id TEXT NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL, "
                    "check_in TEXT, check_out TEXT, source TEXT NOT NULL)"
                )
            )
            c.execute(
                text(
                    "INSERT INTO demo_attendance_next SELECT id,employee_id,location_id,day,status,check_in,check_out,source FROM demo_attendance"
                )
            )
            c.execute(text("DROP TABLE demo_attendance"))
            c.execute(text("ALTER TABLE demo_attendance_next RENAME TO demo_attendance"))
            for statement in indexes:
                c.execute(text(statement))
    else:
        constraints = (
            c.execute(
                text(
                    "SELECT con.conname FROM pg_constraint con "
                    "WHERE con.conrelid='demo_attendance'::regclass AND con.contype='u' "
                    "AND (SELECT array_agg(a.attname::text ORDER BY k.ord) "
                    "FROM unnest(con.conkey) WITH ORDINALITY k(num,ord) "
                    "JOIN pg_attribute a ON a.attrelid=con.conrelid AND a.attnum=k.num) "
                    "= ARRAY['employee_id','day']::text[]"
                )
            )
            .scalars()
            .all()
        )
        for name in constraints:
            quoted = name.replace('"', '""')
            c.execute(text(f'ALTER TABLE demo_attendance DROP CONSTRAINT "{quoted}"'))
    c.execute(text("CREATE INDEX IF NOT EXISTS demo_attendance_employee_day ON demo_attendance (employee_id, day)"))


DEFAULT_COMPANY_ID = "company-1"
DEFAULT_COMPANY_NAME = os.environ.get("DEFAULT_COMPANY_NAME", "Professional Manpower Services")


def _ensure_companies(c) -> None:
    """Add the company boundary. Every step is additive and safe to repeat.

    Rollback safety: only new tables, new nullable columns and indexes are added. Old code
    names its columns in every INSERT into these tables, so a rollback keeps working. The
    audit scope lives in a side table because old code inserts audit rows by position.
    """
    c.execute(
        text(
            "CREATE TABLE IF NOT EXISTS demo_companies (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
            "active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, created_by TEXT)"
        )
    )
    # Optional owner-entered company details. Additive and idempotent: nullable text columns only.
    company_columns = _columns(c, "demo_companies")
    for column in ("address", "contact_person", "contact_phone"):
        if column not in company_columns:
            c.execute(text(f"ALTER TABLE demo_companies ADD COLUMN {column} TEXT"))
    c.execute(text("CREATE TABLE IF NOT EXISTS demo_audit_scope (audit_id TEXT PRIMARY KEY, company_id TEXT NOT NULL)"))
    if _columns(c, "demo_users"):
        # At most one owner, enforced by the database so two simultaneous setups cannot both win.
        c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS demo_one_owner ON demo_users (role) WHERE role='owner'"))
    for table in ("demo_users", "demo_locations", "demo_employees"):
        columns = _columns(c, table)
        if not columns:
            continue  # table not created yet on this database (only partial test fixtures)
        if "company_id" not in columns:
            c.execute(text(f"ALTER TABLE {table} ADD COLUMN company_id TEXT"))
        c.execute(text(f"CREATE INDEX IF NOT EXISTS {table}_company ON {table} (company_id)"))
    c.execute(text("CREATE INDEX IF NOT EXISTS demo_audit_scope_company ON demo_audit_scope (company_id)"))
    assign_orphans_to_default_company(c)


def assign_orphans_to_default_company(c) -> int:
    """Put every row that has no company into the first company. Nothing is deleted or changed otherwise.

    The first company is created only when such rows exist. Owner accounts are never assigned.
    Returns the number of rows that were assigned.
    """
    orphans = {
        "demo_users": "company_id IS NULL AND role<>'owner'",
        "demo_locations": "company_id IS NULL",
        "demo_employees": "company_id IS NULL",
    }
    orphans = {t: w for t, w in orphans.items() if _columns(c, t)}
    has_audit = bool(_columns(c, "demo_audit"))
    audit_orphans = (
        (
            c.execute(
                text(
                    "SELECT COUNT(*) FROM demo_audit a WHERE NOT EXISTS "
                    "(SELECT 1 FROM demo_audit_scope s WHERE s.audit_id=a.id)"
                )
            ).scalar()
            or 0
        )
        if has_audit
        else 0
    )
    counts = {t: c.execute(text(f"SELECT COUNT(*) FROM {t} WHERE {w}")).scalar() or 0 for t, w in orphans.items()}
    total = sum(counts.values()) + audit_orphans
    if not total:
        return 0
    c.execute(
        text(
            "INSERT INTO demo_companies (id,name,active,created_at,created_by) "
            "SELECT :id,:name,1,:at,'migration' WHERE NOT EXISTS (SELECT 1 FROM demo_companies WHERE id=:id)"
        ),
        {"id": DEFAULT_COMPANY_ID, "name": DEFAULT_COMPANY_NAME, "at": time_iso()},
    )
    for table, where in orphans.items():
        c.execute(text(f"UPDATE {table} SET company_id=:cid WHERE {where}"), {"cid": DEFAULT_COMPANY_ID})
    if has_audit:
        c.execute(
            text(
                "INSERT INTO demo_audit_scope (audit_id,company_id) "
                "SELECT a.id,:cid FROM demo_audit a WHERE NOT EXISTS (SELECT 1 FROM demo_audit_scope s WHERE s.audit_id=a.id)"
            ),
            {"cid": DEFAULT_COMPANY_ID},
        )
    return total


def time_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def unscoped_row_counts(c) -> dict:
    """Migration check: how many tenant rows have no company, or a company that does not exist."""
    result = {}
    for table, extra in (("demo_users", " AND role<>'owner'"), ("demo_locations", ""), ("demo_employees", "")):
        result[table] = (
            c.execute(
                text(
                    f"SELECT COUNT(*) FROM {table} t WHERE (company_id IS NULL OR NOT EXISTS "
                    f"(SELECT 1 FROM demo_companies k WHERE k.id=t.company_id)){extra.replace('role', 't.role')}"
                )
            ).scalar()
            or 0
        )
    result["demo_audit"] = (
        c.execute(
            text(
                "SELECT COUNT(*) FROM demo_audit a WHERE NOT EXISTS (SELECT 1 FROM demo_audit_scope s WHERE s.audit_id=a.id)"
            )
        ).scalar()
        or 0
    )
    result["cross_company_grants"] = (
        c.execute(
            text(
                "SELECT COUNT(*) FROM demo_user_locations g JOIN demo_users u ON u.id=g.user_id "
                "JOIN demo_locations l ON l.id=g.location_id WHERE (u.company_id IS NULL OR l.company_id IS NULL OR u.company_id<>l.company_id)"
            )
        ).scalar()
        or 0
    )
    result["cross_company_employee_sites"] = (
        c.execute(
            text(
                "SELECT COUNT(*) FROM demo_employees e JOIN demo_locations l ON l.id=e.location_id "
                "WHERE (e.company_id IS NULL OR l.company_id IS NULL OR e.company_id<>l.company_id)"
            )
        ).scalar()
        or 0
    )
    return result


def run_company_backfill() -> int:
    """Re-run the orphan assignment after seeding. Safe to repeat."""
    with engine.begin() as c:
        return assign_orphans_to_default_company(c)


def migrate_db() -> None:
    """Bring pre-feature databases forward: location shifts/soft delete and optional employee location.

    Standalone entry (used by tests); startup goes through init_db, which holds the same guard
    around the CREATE TABLE statements as well, so the whole boot sequence is serialized.
    """
    if engine.dialect.name == "sqlite":
        with engine.begin() as c:
            _acquire_sqlite_startup_lock(c)
            _migrate_schema(c)
        return
    with engine.begin() as c:
        _acquire_pg_startup_lock(c)
        _migrate_schema(c)
