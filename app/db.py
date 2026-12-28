"""SQLite schema, atomic transaction helper, seeding, and periodic demo auto-reset."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

from app.config import Settings
from app.time_utils import get_local_today, get_utc_now, hhmm_to_minutes, parse_utc_iso, utc_iso

SEED_SERVICES: list[tuple[str, str, int, int, str]] = [
    ("Signature Haircut & Styling", "Hair", 45, 650, "Consultation, wash, precision cut, and blow-dry finish."),
    ("Beard Sculpt & Hot Towel", "Grooming", 30, 350, "Clean line-up, razor finish, and soothing hot towel care."),
    ("Deep Repair Hair Spa", "Hair", 90, 1450, "Nourishing scalp ritual, steam therapy, and repair mask."),
    ("Hydra Glow Facial Cleanup", "Skin", 60, 1200, "Gentle exfoliation, blackhead care, and hydrating mask."),
    ("Gel Manicure & Nail Care", "Nails", 45, 900, "Cuticle care, shaping, and long-wear gel polish."),
    ("Bridal / Event Makeup Trial", "Makeup", 90, 2500, "Full-face look trial tailored to skin tone and lighting."),
]


def connect_db(settings: Settings) -> sqlite3.Connection:
    """Open SQLite connection with explicit transaction control and WAL mode."""
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(settings.database_path),
        timeout=10.0,
        isolation_level=None,  # Explicit BEGIN IMMEDIATE / COMMIT / ROLLBACK
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def immediate_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Acquire SQLite write lock immediately to keep overlap checks atomic."""
    conn.execute("BEGIN IMMEDIATE;")
    try:
        yield conn
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise


def init_schema(conn: sqlite3.Connection) -> None:
    """Create tables and defense-in-depth partial unique index."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL,
            duration_min INTEGER NOT NULL CHECK (duration_min > 0),
            price_inr INTEGER NOT NULL CHECK (price_inr >= 0),
            description TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference_code TEXT NOT NULL UNIQUE,
            service_id INTEGER NOT NULL,
            service_name_snapshot TEXT,
            price_inr_snapshot INTEGER,
            customer_name TEXT NOT NULL,
            customer_phone TEXT NOT NULL,
            booking_date TEXT NOT NULL,
            slot_time TEXT NOT NULL,
            start_minute INTEGER NOT NULL,
            end_minute INTEGER NOT NULL,
            duration_min INTEGER NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'confirmed', 'completed', 'cancelled')),
            track_token_hash TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (service_id) REFERENCES services(id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_slot
        ON bookings(booking_date, slot_time)
        WHERE status != 'cancelled';

        CREATE INDEX IF NOT EXISTS idx_bookings_date_status
        ON bookings(booking_date, status, start_minute);

        CREATE TABLE IF NOT EXISTS blocked_windows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            block_date TEXT NOT NULL,
            start_minute INTEGER,
            end_minute INTEGER,
            is_full_day INTEGER NOT NULL DEFAULT 0 CHECK (is_full_day IN (0, 1)),
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_blocked_windows_date
        ON blocked_windows(block_date);

        CREATE TABLE IF NOT EXISTS weekly_off (
            weekday INTEGER PRIMARY KEY CHECK (weekday BETWEEN 0 AND 6),
            is_closed INTEGER NOT NULL DEFAULT 0 CHECK (is_closed IN (0, 1)),
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS app_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    # Safe additive migrations for existing SQLite files created before newer features
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(bookings)").fetchall()}
    if "track_token_hash" not in cols:
        conn.execute("ALTER TABLE bookings ADD COLUMN track_token_hash TEXT;")
    if "service_name_snapshot" not in cols:
        conn.execute("ALTER TABLE bookings ADD COLUMN service_name_snapshot TEXT;")
    if "price_inr_snapshot" not in cols:
        conn.execute("ALTER TABLE bookings ADD COLUMN price_inr_snapshot INTEGER;")

    # Backfill snapshot columns for any legacy rows so historical bookings remain immutable
    conn.execute(
        """
        UPDATE bookings
        SET
            service_name_snapshot = COALESCE(
                service_name_snapshot,
                (SELECT name FROM services WHERE services.id = bookings.service_id)
            ),
            price_inr_snapshot = COALESCE(
                price_inr_snapshot,
                (SELECT price_inr FROM services WHERE services.id = bookings.service_id)
            )
        WHERE service_name_snapshot IS NULL OR price_inr_snapshot IS NULL;
        """
    )


def _seed_services(conn: sqlite3.Connection) -> dict[str, tuple[int, int, int]]:
    for name, category, duration_min, price_inr, description in SEED_SERVICES:
        conn.execute(
            """
            INSERT OR IGNORE INTO services (name, category, duration_min, price_inr, description, is_active)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (name, category, duration_min, price_inr, description),
        )
    rows = conn.execute("SELECT id, name, duration_min, price_inr FROM services").fetchall()
    return {
        row["name"]: (int(row["id"]), int(row["duration_min"]), int(row["price_inr"]))
        for row in rows
    }


def _seed_weekly_off(conn: sqlite3.Connection) -> None:
    """Ensure all 7 weekdays (0=Mon..6=Sun) exist, defaulting to Open."""
    now_iso = utc_iso()
    for weekday in range(7):
        conn.execute(
            """
            INSERT OR IGNORE INTO weekly_off (weekday, is_closed, updated_at)
            VALUES (?, 0, ?)
            """,
            (weekday, now_iso),
        )


def _seed_demo_bookings(
    conn: sqlite3.Connection,
    settings: Settings,
    service_map: dict[str, tuple[int, int, int]],
) -> None:
    today = get_local_today(settings.app_timezone)
    tomorrow = today + timedelta(days=1)
    now_iso = utc_iso()

    # Non-overlapping fake demo bookings (clearly marked fake data)
    samples = [
        ("KRA-DEMO01", "Signature Haircut & Styling", "Aarav Demo", "9000000001", today, "11:00", "confirmed", "Demo booking — fake entry"),
        ("KRA-DEMO02", "Deep Repair Hair Spa", "Meera Sample", "9000000002", today, "13:00", "pending", "Prefers mild fragrance"),
        ("KRA-DEMO03", "Beard Sculpt & Hot Towel", "Rohan Test", "9000000003", today, "16:30", "confirmed", ""),
        ("KRA-DEMO04", "Hydra Glow Facial Cleanup", "Diya Demo", "9000000004", tomorrow, "10:30", "confirmed", "First visit sample"),
        ("KRA-DEMO05", "Gel Manicure & Nail Care", "Naina Sample", "9000000005", tomorrow, "14:00", "pending", ""),
        ("KRA-DEMO06", "Signature Haircut & Styling", "Kabir Test", "9000000006", tomorrow, "17:00", "cancelled", "Cancelled sample frees slot"),
    ]

    for ref, svc_name, cust_name, phone, b_date, slot_time, status, notes in samples:
        if svc_name not in service_map:
            continue
        svc_id, duration_min, price_inr = service_map[svc_name]
        start_min = hhmm_to_minutes(slot_time)
        end_min = start_min + duration_min
        if start_min < settings.open_minute or end_min > settings.close_minute:
            continue
        conn.execute(
            """
            INSERT INTO bookings (
                reference_code, service_id, service_name_snapshot, price_inr_snapshot,
                customer_name, customer_phone, booking_date, slot_time,
                start_minute, end_minute, duration_min, notes, status,
                track_token_hash, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ref,
                svc_id,
                svc_name,
                price_inr,
                cust_name,
                phone,
                b_date.isoformat(),
                slot_time,
                start_min,
                end_min,
                duration_min,
                notes,
                status,
                hashlib.sha256(f"demo-track-{ref}".encode("utf-8")).hexdigest(),
                now_iso,
                now_iso,
            ),
        )


def reset_demo_bookings_in_tx(conn: sqlite3.Connection, settings: Settings) -> str:
    """Reset bookings, blocks, weekly off, and services to clean defaults inside a transaction."""
    conn.execute("DELETE FROM bookings;")
    conn.execute("DELETE FROM blocked_windows;")
    conn.execute("DELETE FROM weekly_off;")
    conn.execute("DELETE FROM services;")
    service_map = _seed_services(conn)
    _seed_weekly_off(conn)
    if settings.demo_mode:
        _seed_demo_bookings(conn, settings, service_map)
    now_iso = utc_iso()
    conn.execute(
        """
        INSERT INTO app_meta (key, value) VALUES ('last_reset_at', ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (now_iso,),
    )
    return now_iso


def init_database(settings: Settings) -> None:
    """Initialize schema and ensure seed data exists."""
    conn = connect_db(settings)
    try:
        init_schema(conn)
        with immediate_transaction(conn):
            _seed_services(conn)
            _seed_weekly_off(conn)
            meta = conn.execute("SELECT value FROM app_meta WHERE key = 'last_reset_at'").fetchone()
            if meta is None:
                reset_demo_bookings_in_tx(conn, settings)
    finally:
        conn.close()


def ensure_demo_reset_if_due(conn: sqlite3.Connection, settings: Settings) -> bool:
    """If DEMO_MODE is active and DEMO_RESET_MINUTES elapsed, reset bookings atomically."""
    if not settings.demo_mode:
        return False

    row = conn.execute("SELECT value FROM app_meta WHERE key = 'last_reset_at'").fetchone()
    now_utc = get_utc_now()
    if row is not None:
        try:
            last_reset = parse_utc_iso(row["value"])
            if (now_utc - last_reset).total_seconds() < settings.demo_reset_minutes * 60:
                return False
        except ValueError:
            pass

    with immediate_transaction(conn):
        # Re-check inside write lock to avoid redundant double reset under concurrency
        row = conn.execute("SELECT value FROM app_meta WHERE key = 'last_reset_at'").fetchone()
        now_utc = get_utc_now()
        if row is not None:
            try:
                last_reset = parse_utc_iso(row["value"])
                if (now_utc - last_reset).total_seconds() < settings.demo_reset_minutes * 60:
                    return False
            except ValueError:
                pass
        reset_demo_bookings_in_tx(conn, settings)
        return True
