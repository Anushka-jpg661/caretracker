import sqlite3
from contextlib import contextmanager
from datetime import datetime
from clock import local_now

DB_PATH = "caretracker.db"
DEFAULT_STOCK = 30
DEFAULT_THRESHOLD = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS residents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    room TEXT,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS medications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resident_id INTEGER NOT NULL REFERENCES residents(id),
    name TEXT NOT NULL,
    dosage TEXT,
    times TEXT NOT NULL,
    start_date TEXT
);
CREATE TABLE IF NOT EXISTS dose_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    medication_id INTEGER NOT NULL REFERENCES medications(id),
    log_date TEXT NOT NULL,
    scheduled_time TEXT NOT NULL,
    status TEXT NOT NULL,
    caregiver TEXT NOT NULL,
    logged_at TEXT NOT NULL,
    UNIQUE (medication_id, log_date, scheduled_time)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    caregiver TEXT,
    action TEXT NOT NULL,
    details TEXT
);
CREATE TABLE IF NOT EXISTS inventory (
    medication_id INTEGER PRIMARY KEY REFERENCES medications(id),
    stock INTEGER NOT NULL DEFAULT 30,
    low_threshold INTEGER NOT NULL DEFAULT 7
);
CREATE TRIGGER IF NOT EXISTS medication_stock_init
AFTER INSERT ON medications
BEGIN
    INSERT OR IGNORE INTO inventory (medication_id, stock, low_threshold)
    VALUES (NEW.id, 30, 7);
END;
"""


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db():
    with conn() as c:
        c.executescript(SCHEMA)
        # Upgrade databases created before start_date existed
        cols = [r["name"] for r in c.execute("PRAGMA table_info(medications)")]
        if "start_date" not in cols:
            c.execute("ALTER TABLE medications ADD COLUMN start_date TEXT")
            c.execute("UPDATE medications SET start_date = '2000-01-01' WHERE start_date IS NULL")
        # Give stock records to medications created before the inventory module
        c.execute("""INSERT OR IGNORE INTO inventory (medication_id, stock, low_threshold)
                     SELECT id, ?, ? FROM medications""", (DEFAULT_STOCK, DEFAULT_THRESHOLD))


def query(sql, params=()):
    with conn() as c:
        return c.execute(sql, params).fetchall()


def execute(sql, params=()):
    with conn() as c:
        c.execute(sql, params)


def record_dose(medication_id, day, time, status, caregiver):
    """Save a dose and keep the stock count in step with it.
    Stock goes down when a dose becomes Administered and goes back up when it stops being one."""
    with conn() as c:
        prev = c.execute(
            """SELECT status FROM dose_logs
               WHERE medication_id = ? AND log_date = ? AND scheduled_time = ?""",
            (medication_id, day.isoformat(), time),
        ).fetchone()
        old_status = prev["status"] if prev else None

        c.execute(
            """INSERT OR REPLACE INTO dose_logs
               (medication_id, log_date, scheduled_time, status, caregiver, logged_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (medication_id, day.isoformat(), time, status, caregiver,
             datetime.now().isoformat(timespec="seconds")),
        )

        change = int(status == "Administered") - int(old_status == "Administered")
        if change:
            c.execute(
                "UPDATE inventory SET stock = MAX(0, stock - ?) WHERE medication_id = ?",
                (change, medication_id),
            )


def add_audit(caregiver, action, details):
    execute(
        "INSERT INTO audit_log (at, caregiver, action, details) VALUES (?, ?, ?, ?)",
        (datetime.now().isoformat(timespec="seconds"), caregiver, action, details),
    )