"""SQLite schema, atomic transactions, multi-floor seeding, migrations, and demo auto-reset."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

from app.auth import DEFAULT_MANAGER_PERMISSIONS, DEFAULT_STAFF_PERMISSIONS, hash_password
from app.config import Settings
from app.time_utils import get_local_today, get_utc_now, hhmm_to_minutes, parse_utc_iso, utc_iso

# (name, category, seat_zone, duration_min, price_inr, description)
SEED_SERVICES: list[tuple[str, str, str, int, int, str]] = [
    (
        "Signature Haircut & Styling",
        "Hair",
        "quick",
        45,
        650,
        "Consultation, wash, precision cut, and blow-dry finish on Floor 1.",
    ),
    (
        "Beard Sculpt & Hot Towel",
        "Grooming",
        "quick",
        30,
        350,
        "Clean line-up, razor finish, and soothing hot towel care.",
    ),
    (
        "Express Shampoo & Head Massage",
        "Hair",
        "quick",
        30,
        450,
        "Refreshing scalp cleanse with relaxing 15-minute pressure-point massage.",
    ),
    (
        "Quick Facial Cleanup & Steam",
        "Skin",
        "quick",
        60,
        1200,
        "Gentle exfoliation, blackhead care, steam, and hydrating glow mask.",
    ),
    (
        "Minimal / Fine-Line Tattoo",
        "Tattoo",
        "tattoo",
        90,
        2800,
        "Custom minimalist fine-line ink in our private sterile Floor 1 pods.",
    ),
    (
        "Ear / Nose Precision Piercing",
        "Tattoo",
        "tattoo",
        30,
        900,
        "Single-use sterile needle piercing with surgical-grade starter stud.",
    ),
    (
        "Gel Manicure & Nail Extensions",
        "Nails",
        "lounge",
        120,
        1950,
        "Cuticle care, sculpted gel extensions, and long-wear glossy finish upstairs.",
    ),
    (
        "Deep Repair Hair Spa Ritual",
        "Hair",
        "lounge",
        120,
        2100,
        "Intensive bond-repair mask, steam infusion, and lounge blow-dry.",
    ),
    (
        "Bridal / Event Makeup Session",
        "Makeup",
        "lounge",
        180,
        4500,
        "Full-glam session with skin prep, lashes, and ring-light finish in Suite lounge.",
    ),
]

# (name, floor, floor_number, seat_zone, zone_label, spot_label, layout_x, layout_y, sort_order)
SEED_SEATS: list[tuple[str, str, int, str, str, str, int, int, int]] = [
    ("Chair 1", "1st Floor — Express & Tattoo", 1, "quick", "Quick Styling", "Near Glass Entry · Mirror 1", 35, 58, 1),
    ("Chair 2", "1st Floor — Express & Tattoo", 1, "quick", "Quick Styling", "Center Left · Mirror 2", 42, 50, 2),
    ("Chair 3", "1st Floor — Express & Tattoo", 1, "quick", "Quick Styling", "Center Right · Mirror 3", 48, 43, 3),
    ("Chair 4", "1st Floor — Express & Tattoo", 1, "quick", "Quick Styling", "Window Side · Mirror 4", 55, 36, 4),
    ("Studio A", "1st Floor — Express & Tattoo", 1, "tattoo", "Private Tattoo Pod", "Upper Private Pod · Fluted Glass", 76, 46, 5),
    ("Studio B", "1st Floor — Express & Tattoo", 1, "tattoo", "Private Tattoo Pod", "Lower Private Pod · Corner Lamp", 65, 65, 6),
    ("Suite 1", "2nd Floor — Makeup & Nails Lounge", 2, "lounge", "Nail Bar", "Front-Left · Manicure Table", 28, 72, 7),
    ("Suite 2", "2nd Floor — Makeup & Nails Lounge", 2, "lounge", "Nails & Pedi Lounge", "Window Side · Pedicure Lounge", 36, 47, 8),
    ("Suite 3", "2nd Floor — Makeup & Nails Lounge", 2, "lounge", "Makeup Vanity", "Backlit Round Mirror Vanity", 56, 45, 9),
    ("Suite 4", "2nd Floor — Makeup & Nails Lounge", 2, "lounge", "Bridal VIP Suite", "Curtained Bridal VIP Suite", 77, 66, 10),
]

# (name, role_title, specialty_tag, experience_years, bio, accent_color, home_floor)
SEED_STAFF: list[tuple[str, str, str, int, str, str, int]] = [
    (
        "Rohan Mehta",
        "Senior Hair & Grooming Stylist",
        "Hair & Beard",
        6,
        "Precision fades, layered cuts, and relaxed hot-towel grooming on Floor 1.",
        "#9c3d22",
        1,
    ),
    (
        "Kabir Shaikh",
        "Express Grooming & Skin Artist",
        "Quick Care & Facials",
        4,
        "Fast weekday cuts, soothing head massages, and glow facial cleanups.",
        "#1d5b54",
        1,
    ),
    (
        "Vikram Joshi",
        "Lead Tattoo & Piercing Artist",
        "Tattoo & Piercing",
        7,
        "Fine-line custom ink, micro-minimal designs, and sterile precision piercing in private pods.",
        "#312e81",
        1,
    ),
    (
        "Priya Nair",
        "Bridal Makeup & Hair Spa Lead",
        "Bridal & Hair Spa",
        6,
        "Soft-glam bridal looks, event prep, and restorative 2-hour hair spa rituals upstairs.",
        "#9d174d",
        2,
    ),
    (
        "Ananya Deshmukh",
        "Nails & Extensions Specialist",
        "Nails & Nail Art",
        5,
        "Long-wear gel extensions, sculpted nail art, and glossy luxury manicures upstairs.",
        "#b45309",
        2,
    ),
]

SEED_STAFF_SERVICES: dict[str, list[str]] = {
    "Rohan Mehta": [
        "Signature Haircut & Styling",
        "Beard Sculpt & Hot Towel",
        "Express Shampoo & Head Massage",
        "Quick Facial Cleanup & Steam",
    ],
    "Kabir Shaikh": [
        "Signature Haircut & Styling",
        "Beard Sculpt & Hot Towel",
        "Express Shampoo & Head Massage",
        "Quick Facial Cleanup & Steam",
    ],
    "Vikram Joshi": [
        "Minimal / Fine-Line Tattoo",
        "Ear / Nose Precision Piercing",
    ],
    "Priya Nair": [
        "Bridal / Event Makeup Session",
        "Deep Repair Hair Spa Ritual",
    ],
    "Ananya Deshmukh": [
        "Gel Manicure & Nail Extensions",
    ],
}


def _infer_zone_from_service(name: str, category: str, duration_min: int) -> str:
    lower = f"{name} {category}".lower()
    if "tattoo" in lower or "pierc" in lower:
        return "tattoo"
    if "bridal" in lower or "makeup" in lower or "nail" in lower or "spa" in lower or duration_min > 60:
        return "lounge"
    return "quick"


def _admin_password_hash_from_settings(settings: Settings) -> str:
    if settings.admin_password_hash:
        return settings.admin_password_hash
    if settings.admin_password:
        return hash_password(settings.admin_password)
    return hash_password(secrets.token_urlsafe(24))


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
    """Create v3 tables, apply safe legacy v2 migrations, and enforce seat/staff unique indexes."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL,
            seat_zone TEXT NOT NULL DEFAULT 'quick'
                CHECK (seat_zone IN ('quick', 'tattoo', 'lounge')),
            duration_min INTEGER NOT NULL CHECK (duration_min > 0),
            price_inr INTEGER NOT NULL CHECK (price_inr >= 0),
            description TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS seats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            floor TEXT NOT NULL DEFAULT '1st Floor — Express & Tattoo',
            floor_number INTEGER NOT NULL DEFAULT 1 CHECK (floor_number IN (1, 2)),
            seat_zone TEXT NOT NULL DEFAULT 'quick'
                CHECK (seat_zone IN ('quick', 'tattoo', 'lounge')),
            zone_label TEXT NOT NULL DEFAULT 'Quick Styling',
            spot_label TEXT NOT NULL DEFAULT 'Main Studio',
            layout_x INTEGER NOT NULL DEFAULT 50 CHECK (layout_x BETWEEN 5 AND 95),
            layout_y INTEGER NOT NULL DEFAULT 50 CHECK (layout_y BETWEEN 5 AND 95),
            is_active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS staff (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            role_title TEXT NOT NULL,
            specialty_tag TEXT NOT NULL DEFAULT '',
            experience_years INTEGER NOT NULL DEFAULT 2,
            bio TEXT NOT NULL DEFAULT '',
            accent_color TEXT NOT NULL DEFAULT '#9c3d22',
            home_floor INTEGER NOT NULL DEFAULT 1 CHECK (home_floor IN (1, 2)),
            is_active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS staff_services (
            staff_id INTEGER NOT NULL,
            service_id INTEGER NOT NULL,
            PRIMARY KEY (staff_id, service_id),
            FOREIGN KEY (staff_id) REFERENCES staff(id) ON DELETE CASCADE,
            FOREIGN KEY (service_id) REFERENCES services(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'manager', 'staff')),
            staff_id INTEGER,
            is_active INTEGER NOT NULL DEFAULT 1,
            permissions_json TEXT NOT NULL DEFAULT '{}',
            token_version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (staff_id) REFERENCES staff(id)
        );

        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference_code TEXT NOT NULL UNIQUE,
            service_id INTEGER NOT NULL,
            service_name_snapshot TEXT,
            price_inr_snapshot INTEGER,
            seat_id INTEGER,
            staff_id INTEGER,
            seat_name_snapshot TEXT,
            staff_name_snapshot TEXT,
            floor_snapshot TEXT,
            customer_name TEXT NOT NULL,
            customer_phone TEXT NOT NULL,
            booking_date TEXT NOT NULL,
            slot_time TEXT NOT NULL,
            start_minute INTEGER NOT NULL,
            end_minute INTEGER NOT NULL,
            duration_min INTEGER NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            manager_note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'confirmed', 'completed', 'cancelled')),
            track_token_hash TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (service_id) REFERENCES services(id),
            FOREIGN KEY (seat_id) REFERENCES seats(id),
            FOREIGN KEY (staff_id) REFERENCES staff(id)
        );

        CREATE INDEX IF NOT EXISTS idx_bookings_date_status
        ON bookings(booking_date, status, start_minute);

        CREATE TABLE IF NOT EXISTS blocked_windows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            block_date TEXT NOT NULL,
            start_minute INTEGER,
            end_minute INTEGER,
            is_full_day INTEGER NOT NULL DEFAULT 0 CHECK (is_full_day IN (0, 1)),
            scope_type TEXT NOT NULL DEFAULT 'salon'
                CHECK (scope_type IN ('salon', 'seat', 'staff')),
            seat_id INTEGER,
            staff_id INTEGER,
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (seat_id) REFERENCES seats(id),
            FOREIGN KEY (staff_id) REFERENCES staff(id)
        );

        CREATE INDEX IF NOT EXISTS idx_blocked_windows_date
        ON blocked_windows(block_date);

        CREATE TABLE IF NOT EXISTS weekly_off (
            weekday INTEGER PRIMARY KEY CHECK (weekday BETWEEN 0 AND 6),
            is_closed INTEGER NOT NULL DEFAULT 0 CHECK (is_closed IN (0, 1)),
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS leave_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            staff_id INTEGER NOT NULL,
            requested_by_user_id INTEGER NOT NULL,
            leave_date TEXT NOT NULL,
            is_full_day INTEGER NOT NULL DEFAULT 1 CHECK (is_full_day IN (0, 1)),
            start_minute INTEGER,
            end_minute INTEGER,
            reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected')),
            manager_response TEXT NOT NULL DEFAULT '',
            reviewed_by_user_id INTEGER,
            created_block_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (staff_id) REFERENCES staff(id),
            FOREIGN KEY (requested_by_user_id) REFERENCES users(id),
            FOREIGN KEY (reviewed_by_user_id) REFERENCES users(id)
        );

        CREATE INDEX IF NOT EXISTS idx_leave_requests_status_date
        ON leave_requests(status, leave_date);

        CREATE TABLE IF NOT EXISTS app_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )

    # --- Safe additive migrations for older v1 / v2 SQLite files ---
    svc_cols = {row["name"] for row in conn.execute("PRAGMA table_info(services)").fetchall()}
    if "seat_zone" not in svc_cols:
        conn.execute("ALTER TABLE services ADD COLUMN seat_zone TEXT NOT NULL DEFAULT 'quick';")
        for row in conn.execute("SELECT id, name, category, duration_min FROM services").fetchall():
            inferred = _infer_zone_from_service(str(row["name"]), str(row["category"]), int(row["duration_min"]))
            conn.execute("UPDATE services SET seat_zone = ? WHERE id = ?", (inferred, int(row["id"])))

    booking_cols = {row["name"] for row in conn.execute("PRAGMA table_info(bookings)").fetchall()}
    for col_name, col_ddl in (
        ("track_token_hash", "TEXT"),
        ("service_name_snapshot", "TEXT"),
        ("price_inr_snapshot", "INTEGER"),
        ("seat_id", "INTEGER"),
        ("staff_id", "INTEGER"),
        ("seat_name_snapshot", "TEXT"),
        ("staff_name_snapshot", "TEXT"),
        ("floor_snapshot", "TEXT"),
        ("manager_note", "TEXT NOT NULL DEFAULT ''"),
    ):
        if col_name not in booking_cols:
            conn.execute(f"ALTER TABLE bookings ADD COLUMN {col_name} {col_ddl};")

    blk_cols = {row["name"] for row in conn.execute("PRAGMA table_info(blocked_windows)").fetchall()}
    for col_name, col_ddl in (
        ("scope_type", "TEXT NOT NULL DEFAULT 'salon'"),
        ("seat_id", "INTEGER"),
        ("staff_id", "INTEGER"),
    ):
        if col_name not in blk_cols:
            conn.execute(f"ALTER TABLE blocked_windows ADD COLUMN {col_name} {col_ddl};")

    # Drop legacy single-chair unique index so multi-chair simultaneous bookings work
    conn.execute("DROP INDEX IF EXISTS idx_unique_active_slot;")

    # Defense-in-depth multi-seat + multi-staff partial unique indexes
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_seat_slot
        ON bookings(booking_date, seat_id, slot_time)
        WHERE status != 'cancelled' AND seat_id IS NOT NULL;
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_staff_slot
        ON bookings(booking_date, staff_id, slot_time)
        WHERE status != 'cancelled' AND staff_id IS NOT NULL;
        """
    )

    # Backfill service/price snapshots for legacy rows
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


def _seed_services(conn: sqlite3.Connection) -> dict[str, tuple[int, str, int, int]]:
    for name, category, seat_zone, duration_min, price_inr, description in SEED_SERVICES:
        conn.execute(
            """
            INSERT OR IGNORE INTO services (name, category, seat_zone, duration_min, price_inr, description, is_active)
            VALUES (?, ?, ?, ?, ?, ?, 1)
            """,
            (name, category, seat_zone, duration_min, price_inr, description),
        )
    rows = conn.execute("SELECT id, name, seat_zone, duration_min, price_inr FROM services").fetchall()
    return {
        str(row["name"]): (
            int(row["id"]),
            str(row["seat_zone"]),
            int(row["duration_min"]),
            int(row["price_inr"]),
        )
        for row in rows
    }


def _seed_seats(conn: sqlite3.Connection, max_seats: int = 10) -> dict[str, tuple[int, str, str]]:
    existing_count = int(conn.execute("SELECT COUNT(*) AS cnt FROM seats").fetchone()["cnt"])
    if existing_count == 0:
        for seat in SEED_SEATS[: max(1, max_seats)]:
            conn.execute(
                """
                INSERT OR IGNORE INTO seats (
                    name, floor, floor_number, seat_zone, zone_label,
                    spot_label, layout_x, layout_y, is_active, sort_order
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                seat,
            )
    rows = conn.execute("SELECT id, name, floor, seat_zone FROM seats").fetchall()
    return {str(row["name"]): (int(row["id"]), str(row["floor"]), str(row["seat_zone"])) for row in rows}


def _seed_staff_and_skills(
    conn: sqlite3.Connection,
    service_map: dict[str, tuple[int, str, int, int]],
) -> dict[str, int]:
    existing_count = int(conn.execute("SELECT COUNT(*) AS cnt FROM staff").fetchone()["cnt"])
    if existing_count == 0:
        for row in SEED_STAFF:
            conn.execute(
                """
                INSERT INTO staff (name, role_title, specialty_tag, experience_years, bio, accent_color, home_floor, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                """,
                row,
            )
    staff_rows = conn.execute("SELECT id, name FROM staff").fetchall()
    staff_map = {str(r["name"]): int(r["id"]) for r in staff_rows}

    skill_count = int(conn.execute("SELECT COUNT(*) AS cnt FROM staff_services").fetchone()["cnt"])
    if skill_count == 0:
        for staff_name, svc_names in SEED_STAFF_SERVICES.items():
            sid = staff_map.get(staff_name)
            if sid is None:
                continue
            for svc_name in svc_names:
                svc = service_map.get(svc_name)
                if svc is not None:
                    conn.execute(
                        "INSERT OR IGNORE INTO staff_services (staff_id, service_id) VALUES (?, ?)",
                        (sid, svc[0]),
                    )
    return staff_map


def _sync_admin_user(conn: sqlite3.Connection, settings: Settings) -> None:
    """Ensure the primary env-configured admin account always exists and matches env credentials."""
    now_iso = utc_iso()
    admin_hash = _admin_password_hash_from_settings(settings)
    existing = conn.execute(
        "SELECT id FROM users WHERE username = ?", (settings.admin_username,)
    ).fetchone()
    if existing is None:
        conn.execute(
            """
            INSERT INTO users (
                username, password_hash, display_name, role, staff_id,
                is_active, permissions_json, token_version, created_at, updated_at
            )
            VALUES (?, ?, ?, 'admin', NULL, 1, '{}', 1, ?, ?)
            """,
            (settings.admin_username, admin_hash, "Salon Owner (Admin)", now_iso, now_iso),
        )
    else:
        conn.execute(
            """
            UPDATE users
            SET role = 'admin', is_active = 1, password_hash = ?, updated_at = ?
            WHERE id = ?
            """,
            (admin_hash, now_iso, int(existing["id"])),
        )


def _seed_demo_role_users(
    conn: sqlite3.Connection,
    settings: Settings,
    staff_map: dict[str, int],
) -> None:
    """Seed demo manager and staff accounts strictly when DEMO_MODE=true."""
    if not settings.demo_mode:
        return
    now_iso = utc_iso()

    # Manager demo user (never hardcode secrets — sync password hash when env hint is configured)
    existing_mgr = conn.execute(
        "SELECT id FROM users WHERE username = ?", (settings.demo_manager_username,)
    ).fetchone()
    if existing_mgr is None:
        mgr_pw = settings.demo_manager_hint_password or secrets.token_urlsafe(20)
        conn.execute(
            """
            INSERT INTO users (
                username, password_hash, display_name, role, staff_id,
                is_active, permissions_json, token_version, created_at, updated_at
            )
            VALUES (?, ?, 'Maya Verma (Manager)', 'manager', NULL, 1, ?, 1, ?, ?)
            """,
            (
                settings.demo_manager_username,
                hash_password(mgr_pw),
                json.dumps(DEFAULT_MANAGER_PERMISSIONS, sort_keys=True),
                now_iso,
                now_iso,
            ),
        )
    elif settings.demo_manager_hint_password:
        conn.execute(
            "UPDATE users SET password_hash = ?, is_active = 1, updated_at = ? WHERE id = ?",
            (hash_password(settings.demo_manager_hint_password), now_iso, int(existing_mgr["id"])),
        )

    # Staff demo user linked to Rohan Mehta (sync password hash when env hint is configured)
    rohan_id = staff_map.get("Rohan Mehta")
    if rohan_id is not None:
        existing_staff = conn.execute(
            "SELECT id FROM users WHERE username = ?", (settings.demo_staff_username,)
        ).fetchone()
        if existing_staff is None:
            staff_pw = settings.demo_staff_hint_password or secrets.token_urlsafe(20)
            conn.execute(
                """
                INSERT INTO users (
                    username, password_hash, display_name, role, staff_id,
                    is_active, permissions_json, token_version, created_at, updated_at
                )
                VALUES (?, ?, 'Rohan Mehta (Staff)', 'staff', ?, 1, ?, 1, ?, ?)
                """,
                (
                    settings.demo_staff_username,
                    hash_password(staff_pw),
                    rohan_id,
                    json.dumps(DEFAULT_STAFF_PERMISSIONS, sort_keys=True),
                    now_iso,
                    now_iso,
                ),
            )
        elif settings.demo_staff_hint_password:
            conn.execute(
                "UPDATE users SET password_hash = ?, staff_id = ?, is_active = 1, updated_at = ? WHERE id = ?",
                (hash_password(settings.demo_staff_hint_password), rohan_id, now_iso, int(existing_staff["id"])),
            )


def _backfill_legacy_bookings(conn: sqlite3.Connection) -> None:
    """Assign valid seat/staff snapshots to any pre-v3 bookings missing them."""
    legacy_rows = conn.execute(
        """
        SELECT b.id, b.service_id, b.booking_date, b.start_minute, b.end_minute, s.seat_zone
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        WHERE b.seat_id IS NULL OR b.staff_id IS NULL
        ORDER BY b.id ASC
        """
    ).fetchall()
    if not legacy_rows:
        return

    all_seats = conn.execute("SELECT id, name, floor, seat_zone FROM seats ORDER BY sort_order ASC, id ASC").fetchall()
    all_staff = conn.execute("SELECT id, name FROM staff ORDER BY id ASC").fetchall()
    if not all_seats or not all_staff:
        return

    for row in legacy_rows:
        target_zone = str(row["seat_zone"])
        seat = next((st for st in all_seats if str(st["seat_zone"]) == target_zone), all_seats[0])
        skilled = conn.execute(
            """
            SELECT st.id, st.name FROM staff st
            JOIN staff_services ss ON ss.staff_id = st.id
            WHERE ss.service_id = ?
            ORDER BY st.id ASC
            LIMIT 1
            """,
            (int(row["service_id"]),),
        ).fetchone()
        staff_row = skilled if skilled is not None else all_staff[0]
        conn.execute(
            """
            UPDATE bookings
            SET
                seat_id = COALESCE(seat_id, ?),
                staff_id = COALESCE(staff_id, ?),
                seat_name_snapshot = COALESCE(seat_name_snapshot, ?),
                staff_name_snapshot = COALESCE(staff_name_snapshot, ?),
                floor_snapshot = COALESCE(floor_snapshot, ?)
            WHERE id = ?
            """,
            (
                int(seat["id"]),
                int(staff_row["id"]),
                str(seat["name"]),
                str(staff_row["name"]),
                str(seat["floor"]),
                int(row["id"]),
            ),
        )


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
    service_map: dict[str, tuple[int, str, int, int]],
    seat_map: dict[str, tuple[int, str, str]],
    staff_map: dict[str, int],
) -> None:
    today = get_local_today(settings.app_timezone)
    tomorrow = today + timedelta(days=1)
    now_iso = utc_iso()

    # Showcase simultaneous multi-floor bookings at 11:00 AM across all 3 zones!
    samples = [
        ("KRA-DEMO01", "Signature Haircut & Styling", "Chair 1", "Rohan Mehta", "Aarav Demo", "9000000001", today, "11:00", "confirmed", "Prefers textured crop", "Use matte clay finish"),
        ("KRA-DEMO02", "Minimal / Fine-Line Tattoo", "Studio A", "Vikram Joshi", "Dev Sample", "9000000002", today, "11:00", "confirmed", "Small wrist compass", "Prep stencil 10 mins early"),
        ("KRA-DEMO03", "Bridal / Event Makeup Session", "Suite 4", "Priya Nair", "Meera Demo", "9000000003", today, "11:00", "pending", "Soft rose-gold glam", "Confirm lash style with client"),
        ("KRA-DEMO04", "Beard Sculpt & Hot Towel", "Chair 2", "Kabir Shaikh", "Rohan Test", "9000000004", today, "16:30", "confirmed", "", ""),
        ("KRA-DEMO05", "Quick Facial Cleanup & Steam", "Chair 3", "Kabir Shaikh", "Diya Demo", "9000000005", tomorrow, "10:30", "confirmed", "Sensitive skin sample", "Use gentle aloe mask"),
        ("KRA-DEMO06", "Gel Manicure & Nail Extensions", "Suite 1", "Ananya Deshmukh", "Naina Sample", "9000000006", tomorrow, "14:00", "pending", "Almond nude shade", ""),
        ("KRA-DEMO07", "Signature Haircut & Styling", "Chair 4", "Rohan Mehta", "Kabir Test", "9000000007", tomorrow, "17:00", "cancelled", "Cancelled sample frees Chair 4", ""),
    ]

    for ref, svc_name, seat_name, staff_name, cust_name, phone, b_date, slot_time, status, notes, mgr_note in samples:
        svc = service_map.get(svc_name)
        seat = seat_map.get(seat_name)
        staff_id = staff_map.get(staff_name)
        if svc is None or seat is None or staff_id is None:
            continue
        svc_id, _, duration_min, price_inr = svc
        seat_id, floor_name, _ = seat
        start_min = hhmm_to_minutes(slot_time)
        end_min = start_min + duration_min
        if start_min < settings.open_minute or end_min > settings.close_minute:
            continue
        conn.execute(
            """
            INSERT INTO bookings (
                reference_code, service_id, service_name_snapshot, price_inr_snapshot,
                seat_id, staff_id, seat_name_snapshot, staff_name_snapshot, floor_snapshot,
                customer_name, customer_phone, booking_date, slot_time,
                start_minute, end_minute, duration_min, notes, manager_note, status,
                track_token_hash, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ref,
                svc_id,
                svc_name,
                price_inr,
                seat_id,
                staff_id,
                seat_name,
                staff_name,
                floor_name,
                cust_name,
                phone,
                b_date.isoformat(),
                slot_time,
                start_min,
                end_min,
                duration_min,
                notes,
                mgr_note,
                status,
                hashlib.sha256(f"demo-track-{ref}".encode("utf-8")).hexdigest(),
                now_iso,
                now_iso,
            ),
        )

    # Seed 1 pending leave request so Manager / Admin can test approvals immediately
    rohan_id = staff_map.get("Rohan Mehta")
    staff_user = conn.execute(
        "SELECT id FROM users WHERE username = ?", (settings.demo_staff_username,)
    ).fetchone()
    if rohan_id is not None and staff_user is not None:
        leave_date = (today + timedelta(days=3)).isoformat()
        conn.execute(
            """
            INSERT INTO leave_requests (
                staff_id, requested_by_user_id, leave_date, is_full_day,
                start_minute, end_minute, reason, status, manager_response,
                reviewed_by_user_id, created_block_id, created_at, updated_at
            )
            VALUES (?, ?, ?, 0, ?, ?, 'Personal appointment (demo sample)', 'pending', '', NULL, NULL, ?, ?)
            """,
            (
                rohan_id,
                int(staff_user["id"]),
                leave_date,
                hhmm_to_minutes("14:00"),
                hhmm_to_minutes("17:00"),
                now_iso,
                now_iso,
            ),
        )


def reset_demo_bookings_in_tx(conn: sqlite3.Connection, settings: Settings) -> str:
    """Reset all salon entities and bookings back to clean v3 defaults inside a transaction."""
    conn.execute("DELETE FROM leave_requests;")
    conn.execute("DELETE FROM bookings;")
    conn.execute("DELETE FROM blocked_windows;")
    conn.execute("DELETE FROM weekly_off;")
    conn.execute("DELETE FROM users;")
    conn.execute("DELETE FROM staff_services;")
    conn.execute("DELETE FROM staff;")
    conn.execute("DELETE FROM seats;")
    conn.execute("DELETE FROM services;")

    service_map = _seed_services(conn)
    seat_map = _seed_seats(conn, max_seats=settings.max_seats)
    staff_map = _seed_staff_and_skills(conn, service_map)
    _seed_weekly_off(conn)
    _sync_admin_user(conn, settings)
    if settings.demo_mode:
        _seed_demo_role_users(conn, settings, staff_map)
        _seed_demo_bookings(conn, settings, service_map, seat_map, staff_map)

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
    """Initialize schema, run safe migrations, sync env admin, and ensure seed data exists."""
    conn = connect_db(settings)
    try:
        init_schema(conn)
        with immediate_transaction(conn):
            meta = conn.execute("SELECT value FROM app_meta WHERE key = 'last_reset_at'").fetchone()
            if meta is None:
                reset_demo_bookings_in_tx(conn, settings)
            else:
                service_map = _seed_services(conn)
                _seed_seats(conn, max_seats=settings.max_seats)
                staff_map = _seed_staff_and_skills(conn, service_map)
                _seed_weekly_off(conn)
                _sync_admin_user(conn, settings)
                if settings.demo_mode:
                    _seed_demo_role_users(conn, settings, staff_map)
                _backfill_legacy_bookings(conn)
    finally:
        conn.close()


def ensure_demo_reset_if_due(conn: sqlite3.Connection, settings: Settings) -> bool:
    """If DEMO_MODE is active and DEMO_RESET_MINUTES elapsed, reset demo state atomically."""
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
