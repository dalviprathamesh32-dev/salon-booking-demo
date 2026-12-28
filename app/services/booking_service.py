"""Core salon booking logic: overlap guard, phone limits, blocks, snapshots, demo-safe links."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import string
from datetime import date, timedelta
from urllib.parse import quote

from app.config import Settings
from app.db import immediate_transaction, reset_demo_bookings_in_tx
from app.schemas import (
    BlockWindowCreate,
    BookingCreate,
    BookingStatus,
    ServiceCreate,
    ServiceUpdate,
)
from app.time_utils import (
    format_12h,
    get_local_now,
    get_local_today,
    hhmm_to_minutes,
    is_slot_in_past,
    minutes_to_hhmm,
    parse_utc_iso,
    utc_iso,
)

_REF_ALPHABET = string.ascii_uppercase + string.digits
WEEKDAY_NAMES = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]


class BookingDomainError(Exception):
    """Base error with explicit HTTP status code mapping."""

    status_code: int = 400


class ServiceNotFoundError(BookingDomainError):
    status_code = 404


class BookingNotFoundError(BookingDomainError):
    status_code = 404


class BlockNotFoundError(BookingDomainError):
    status_code = 404


class SlotConflictError(BookingDomainError):
    status_code = 409


class ServiceConflictError(BookingDomainError):
    status_code = 409


class PhoneBookingLimitError(BookingDomainError):
    status_code = 409


class InvalidBookingTimeError(BookingDomainError):
    status_code = 422


def generate_reference_code(prefix: str = "KRA") -> str:
    token = "".join(secrets.choice(_REF_ALPHABET) for _ in range(6))
    return f"{prefix}-{token}"


def generate_track_token() -> str:
    return secrets.token_urlsafe(24)


def hash_track_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _phones_match(stored_digits: str, candidate_digits: str) -> bool:
    """Compare normalized phones safely (supports matching 10-digit local suffix)."""
    if hmac.compare_digest(stored_digits, candidate_digits):
        return True
    if len(stored_digits) >= 10 and len(candidate_digits) >= 10:
        return hmac.compare_digest(stored_digits[-10:], candidate_digits[-10:])
    return False


def _count_active_bookings_for_phone(
    conn: sqlite3.Connection,
    candidate_phone: str,
    *,
    exclude_booking_id: int | None = None,
) -> int:
    """Count pending/confirmed bookings matching the normalized phone number."""
    if exclude_booking_id is not None:
        rows = conn.execute(
            """
            SELECT customer_phone FROM bookings
            WHERE status IN ('pending', 'confirmed') AND id != ?
            """,
            (exclude_booking_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT customer_phone FROM bookings
            WHERE status IN ('pending', 'confirmed')
            """
        ).fetchall()
    return sum(1 for row in rows if _phones_match(str(row["customer_phone"]), candidate_phone))


def mask_phone(phone: str) -> str:
    """Mask phone number for public demo privacy, keeping only trailing digits."""
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) <= 4:
        return "*" * max(len(digits) - 2, 0) + digits[-2:]
    return "*" * (len(digits) - 4) + digits[-4:]


def _build_admin_contact_urls(settings: Settings, row: sqlite3.Row) -> dict[str, str]:
    """Build Call / WhatsApp / Cancel-WhatsApp URLs.

    STRICT DEMO PRIVACY RULE: When DEMO_MODE=true, always use DEMO_WHATSAPP_NUMBER
    placeholder — never expose the customer's real phone number in link targets.
    """
    raw_phone = str(row["customer_phone"])
    target_digits = settings.demo_whatsapp_number if settings.demo_mode else "".join(
        ch for ch in raw_phone if ch.isdigit()
    )
    prefix = "[DEMO] " if settings.demo_mode else ""
    ref = str(row["reference_code"])
    svc_name = str(row["service_name"])
    b_date = str(row["booking_date"])
    slot_label = format_12h(int(row["start_minute"]))
    end_label = format_12h(int(row["end_minute"]))
    cust_name = str(row["customer_name"])

    update_msg = "\n".join(
        [
            f"{prefix}Hi {cust_name},",
            f"This is {settings.app_name} regarding your booking {ref}.",
            f"Service: {svc_name}",
            f"Schedule: {b_date}, {slot_label} - {end_label}",
            f"Status: {str(row['status']).upper()}",
        ]
    )
    cancel_msg = "\n".join(
        [
            f"{prefix}Hi {cust_name},",
            f"Sorry, your booking {ref} at {settings.app_name} has been cancelled.",
            f"Service: {svc_name}",
            f"Original slot: {b_date}, {slot_label} - {end_label}",
            "Please reply or book another slot anytime — sorry for the inconvenience!",
        ]
    )

    return {
        "call_url": f"tel:+{target_digits}",
        "whatsapp_url": f"https://wa.me/{target_digits}?text={quote(update_msg, safe='')}",
        "cancel_whatsapp_url": f"https://wa.me/{target_digits}?text={quote(cancel_msg, safe='')}",
    }


def _format_track_out(row: sqlite3.Row, settings: Settings) -> dict:
    status_val = str(row["status"])
    return {
        "reference_code": str(row["reference_code"]),
        "service_name": str(row["service_name"]),
        "price_inr": int(row["price_inr"]),
        "duration_min": int(row["duration_min"]),
        "booking_date": str(row["booking_date"]),
        "slot_time": str(row["slot_time"]),
        "slot_label": format_12h(int(row["start_minute"])),
        "end_label": format_12h(int(row["end_minute"])),
        "customer_name": str(row["customer_name"]),
        "customer_phone_masked": mask_phone(str(row["customer_phone"])),
        "notes": str(row["notes"]),
        "status": status_val,
        "can_cancel": status_val in {"pending", "confirmed"},
        "updated_at": str(row["updated_at"]),
        "timezone": settings.app_timezone,
        "demo_mode": settings.demo_mode,
    }


def _format_admin_booking(row: sqlite3.Row, settings: Settings) -> dict:
    phone = mask_phone(str(row["customer_phone"])) if settings.demo_mode else str(row["customer_phone"])
    links = _build_admin_contact_urls(settings, row)
    return {
        "id": int(row["id"]),
        "reference_code": str(row["reference_code"]),
        "service_id": int(row["service_id"]),
        "service_name": str(row["service_name"]),
        "price_inr": int(row["price_inr"]),
        "duration_min": int(row["duration_min"]),
        "customer_name": str(row["customer_name"]),
        "customer_phone": phone,
        "booking_date": str(row["booking_date"]),
        "slot_time": str(row["slot_time"]),
        "slot_label": format_12h(int(row["start_minute"])),
        "end_label": format_12h(int(row["end_minute"])),
        "notes": str(row["notes"]),
        "status": str(row["status"]),
        "call_url": links["call_url"],
        "whatsapp_url": links["whatsapp_url"],
        "cancel_whatsapp_url": links["cancel_whatsapp_url"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _format_block_row(row: sqlite3.Row, overlapping_bookings: int = 0) -> dict:
    is_full = bool(row["is_full_day"])
    start_min = int(row["start_minute"]) if row["start_minute"] is not None else None
    end_min = int(row["end_minute"]) if row["end_minute"] is not None else None
    label = "Full Day Closed" if is_full or start_min is None or end_min is None else (
        f"{format_12h(start_min)} – {format_12h(end_min)}"
    )
    return {
        "id": int(row["id"]),
        "block_date": str(row["block_date"]),
        "is_full_day": is_full,
        "start_time": minutes_to_hhmm(start_min) if start_min is not None else None,
        "end_time": minutes_to_hhmm(end_min) if end_min is not None else None,
        "label": label,
        "reason": str(row["reason"]),
        "created_at": str(row["created_at"]),
        "overlapping_bookings": overlapping_bookings,
    }


def generate_slot_minutes(settings: Settings) -> list[int]:
    return list(range(settings.open_minute, settings.close_minute, settings.slot_interval_minutes))


def validate_booking_date_window(booking_date: date, settings: Settings) -> date:
    today = get_local_today(settings.app_timezone)
    if booking_date < today:
        raise InvalidBookingTimeError("Cannot book a date in the past.")
    max_date = today + timedelta(days=settings.max_advance_days)
    if booking_date > max_date:
        raise InvalidBookingTimeError(f"Bookings can be made up to {settings.max_advance_days} days in advance.")
    return today


def list_active_services(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, name, category, duration_min, price_inr, description
        FROM services
        WHERE is_active = 1
        ORDER BY id ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def list_all_services(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, name, category, duration_min, price_inr, description, is_active
        FROM services
        ORDER BY is_active DESC, id ASC
        """
    ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "category": str(row["category"]),
            "duration_min": int(row["duration_min"]),
            "price_inr": int(row["price_inr"]),
            "description": str(row["description"]),
            "is_active": bool(row["is_active"]),
        }
        for row in rows
    ]


def create_service(conn: sqlite3.Connection, payload: ServiceCreate) -> dict:
    with immediate_transaction(conn):
        try:
            cur = conn.execute(
                """
                INSERT INTO services (name, category, duration_min, price_inr, description, is_active)
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (
                    payload.name,
                    payload.category,
                    payload.duration_min,
                    payload.price_inr,
                    payload.description,
                ),
            )
            svc_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ServiceConflictError("A service with this name already exists.") from exc
        row = conn.execute(
            "SELECT id, name, category, duration_min, price_inr, description, is_active FROM services WHERE id = ?",
            (svc_id,),
        ).fetchone()
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "category": str(row["category"]),
        "duration_min": int(row["duration_min"]),
        "price_inr": int(row["price_inr"]),
        "description": str(row["description"]),
        "is_active": bool(row["is_active"]),
    }


def update_service(conn: sqlite3.Connection, service_id: int, payload: ServiceUpdate) -> dict:
    with immediate_transaction(conn):
        existing = conn.execute("SELECT * FROM services WHERE id = ?", (service_id,)).fetchone()
        if existing is None:
            raise ServiceNotFoundError("Service not found.")

        updates: list[str] = []
        params: list[object] = []
        if payload.name is not None:
            updates.append("name = ?")
            params.append(payload.name)
        if payload.category is not None:
            updates.append("category = ?")
            params.append(payload.category)
        if payload.duration_min is not None:
            updates.append("duration_min = ?")
            params.append(payload.duration_min)
        if payload.price_inr is not None:
            updates.append("price_inr = ?")
            params.append(payload.price_inr)
        if payload.description is not None:
            updates.append("description = ?")
            params.append(payload.description)
        if payload.is_active is not None:
            updates.append("is_active = ?")
            params.append(1 if payload.is_active else 0)

        if updates:
            params.append(service_id)
            try:
                conn.execute(f"UPDATE services SET {', '.join(updates)} WHERE id = ?", params)
            except sqlite3.IntegrityError as exc:
                raise ServiceConflictError("Another service already uses that name.") from exc

        row = conn.execute(
            "SELECT id, name, category, duration_min, price_inr, description, is_active FROM services WHERE id = ?",
            (service_id,),
        ).fetchone()
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "category": str(row["category"]),
        "duration_min": int(row["duration_min"]),
        "price_inr": int(row["price_inr"]),
        "description": str(row["description"]),
        "is_active": bool(row["is_active"]),
    }


def _get_service_row(conn: sqlite3.Connection, service_id: int) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT id, name, category, duration_min, price_inr, description
        FROM services
        WHERE id = ? AND is_active = 1
        """,
        (service_id,),
    ).fetchone()
    if row is None:
        raise ServiceNotFoundError("Selected service was not found or is currently unavailable.")
    return row


def _get_date_availability_rules(
    conn: sqlite3.Connection,
    booking_date: date,
) -> tuple[bool, bool, str | None, list[tuple[int, int, str]]]:
    """Return (is_weekly_off, is_full_day_blocked, closed_reason, partial_blocks)."""
    weekday = booking_date.weekday()
    off_row = conn.execute("SELECT is_closed FROM weekly_off WHERE weekday = ?", (weekday,)).fetchone()
    is_weekly_off = bool(off_row and int(off_row["is_closed"]) == 1)

    rows = conn.execute(
        """
        SELECT start_minute, end_minute, is_full_day, reason
        FROM blocked_windows
        WHERE block_date = ?
        ORDER BY is_full_day DESC, start_minute ASC
        """,
        (booking_date.isoformat(),),
    ).fetchall()

    is_full_day = False
    full_reason = ""
    partials: list[tuple[int, int, str]] = []
    for row in rows:
        reason = str(row["reason"]).strip()
        if int(row["is_full_day"]) == 1:
            is_full_day = True
            if reason and not full_reason:
                full_reason = reason
        elif row["start_minute"] is not None and row["end_minute"] is not None:
            partials.append((int(row["start_minute"]), int(row["end_minute"]), reason))

    closed_reason = None
    if is_weekly_off:
        closed_reason = f"Salon is closed on {WEEKDAY_NAMES[weekday]}s (Weekly Off)."
    elif is_full_day:
        closed_reason = f"Closed on this date: {full_reason}" if full_reason else "Salon is closed on this date."

    return is_weekly_off, is_full_day, closed_reason, partials


def _find_overlap(
    conn: sqlite3.Connection,
    booking_date_str: str,
    start_minute: int,
    end_minute: int,
    *,
    exclude_booking_id: int | None = None,
) -> sqlite3.Row | None:
    if exclude_booking_id is not None:
        return conn.execute(
            """
            SELECT id, reference_code, slot_time, start_minute, end_minute
            FROM bookings
            WHERE booking_date = ?
              AND status != 'cancelled'
              AND id != ?
              AND start_minute < ?
              AND end_minute > ?
            LIMIT 1
            """,
            (booking_date_str, exclude_booking_id, end_minute, start_minute),
        ).fetchone()
    return conn.execute(
        """
        SELECT id, reference_code, slot_time, start_minute, end_minute
        FROM bookings
        WHERE booking_date = ?
          AND status != 'cancelled'
          AND start_minute < ?
          AND end_minute > ?
        LIMIT 1
        """,
        (booking_date_str, end_minute, start_minute),
    ).fetchone()


def get_slots_for_date(
    conn: sqlite3.Connection,
    settings: Settings,
    booking_date: date,
    service_id: int | None = None,
) -> dict:
    validate_booking_date_window(booking_date, settings)
    duration_min = settings.slot_interval_minutes
    if service_id is not None:
        svc = _get_service_row(conn, service_id)
        duration_min = int(svc["duration_min"])

    is_weekly_off, is_full_day, closed_reason, partial_blocks = _get_date_availability_rules(
        conn, booking_date
    )

    date_str = booking_date.isoformat()
    active_rows = conn.execute(
        """
        SELECT start_minute, end_minute
        FROM bookings
        WHERE booking_date = ? AND status != 'cancelled'
        ORDER BY start_minute ASC
        """,
        (date_str,),
    ).fetchall()
    occupied = [(int(row["start_minute"]), int(row["end_minute"])) for row in active_rows]
    now_local = get_local_now(settings.app_timezone)

    slots: list[dict] = []
    for start_min in generate_slot_minutes(settings):
        end_min = start_min + duration_min
        if is_weekly_off:
            available = False
            reason = "weekly_off"
        elif is_full_day:
            available = False
            reason = "blocked"
        elif is_slot_in_past(booking_date, start_min, settings.app_timezone, now_local=now_local):
            available = False
            reason = "past"
        elif end_min > settings.close_minute:
            available = False
            reason = "too_late"
        elif any(blk_start < end_min and blk_end > start_min for blk_start, blk_end, _ in partial_blocks):
            available = False
            reason = "blocked"
        elif any(occ_start < end_min and occ_end > start_min for occ_start, occ_end in occupied):
            available = False
            reason = "booked"
        else:
            available = True
            reason = "available"

        slots.append(
            {
                "time": minutes_to_hhmm(start_min),
                "label": format_12h(start_min),
                "available": available,
                "reason": reason,
            }
        )

    return {
        "booking_date": booking_date,
        "timezone": settings.app_timezone,
        "service_id": service_id,
        "duration_min": duration_min,
        "closed_reason": closed_reason,
        "slots": slots,
    }


def get_weekly_off(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT weekday, is_closed FROM weekly_off ORDER BY weekday ASC").fetchall()
    closed_map = {int(row["weekday"]): bool(row["is_closed"]) for row in rows}
    return [
        {"weekday": day, "name": WEEKDAY_NAMES[day], "is_closed": closed_map.get(day, False)}
        for day in range(7)
    ]


def update_weekly_off(conn: sqlite3.Connection, closed_weekdays: list[int]) -> list[dict]:
    closed_set = set(closed_weekdays)
    now_iso = utc_iso()
    with immediate_transaction(conn):
        for day in range(7):
            conn.execute(
                """
                INSERT INTO weekly_off (weekday, is_closed, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(weekday) DO UPDATE SET
                    is_closed = excluded.is_closed,
                    updated_at = excluded.updated_at
                """,
                (day, 1 if day in closed_set else 0, now_iso),
            )
    return get_weekly_off(conn)


def list_blocks(conn: sqlite3.Connection, settings: Settings) -> list[dict]:
    today_str = get_local_today(settings.app_timezone).isoformat()
    rows = conn.execute(
        """
        SELECT id, block_date, start_minute, end_minute, is_full_day, reason, created_at
        FROM blocked_windows
        WHERE block_date >= ?
        ORDER BY block_date ASC, is_full_day DESC, start_minute ASC
        """,
        (today_str,),
    ).fetchall()
    return [_format_block_row(row) for row in rows]


def create_block(conn: sqlite3.Connection, settings: Settings, payload: BlockWindowCreate) -> dict:
    start_min = hhmm_to_minutes(payload.start_time) if (not payload.is_full_day and payload.start_time) else None
    end_min = hhmm_to_minutes(payload.end_time) if (not payload.is_full_day and payload.end_time) else None
    date_str = payload.block_date.isoformat()
    now_iso = utc_iso()

    with immediate_transaction(conn):
        if payload.is_full_day:
            overlap_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM bookings
                WHERE booking_date = ? AND status IN ('pending', 'confirmed')
                """,
                (date_str,),
            ).fetchone()
        else:
            overlap_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM bookings
                WHERE booking_date = ?
                  AND status IN ('pending', 'confirmed')
                  AND start_minute < ?
                  AND end_minute > ?
                """,
                (date_str, end_min, start_min),
            ).fetchone()
        overlapping_count = int(overlap_row["cnt"] or 0)

        cur = conn.execute(
            """
            INSERT INTO blocked_windows (block_date, start_minute, end_minute, is_full_day, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                date_str,
                start_min,
                end_min,
                1 if payload.is_full_day else 0,
                payload.reason,
                now_iso,
            ),
        )
        block_id = int(cur.lastrowid)
        row = conn.execute(
            "SELECT id, block_date, start_minute, end_minute, is_full_day, reason, created_at FROM blocked_windows WHERE id = ?",
            (block_id,),
        ).fetchone()
    return _format_block_row(row, overlapping_bookings=overlapping_count)


def delete_block(conn: sqlite3.Connection, block_id: int) -> None:
    with immediate_transaction(conn):
        cur = conn.execute("DELETE FROM blocked_windows WHERE id = ?", (block_id,))
        if cur.rowcount == 0:
            raise BlockNotFoundError("Blocked window not found.")


def build_whatsapp_url(
    settings: Settings,
    *,
    reference_code: str,
    service_name: str,
    price_inr: int,
    duration_min: int,
    booking_date_str: str,
    slot_label: str,
    end_label: str,
    customer_name: str,
    track_url: str = "",
) -> str:
    tag = "[DEMO BOOKING] " if settings.demo_mode else ""
    lines = [
        f"{tag}Hi {settings.app_name}!",
        f"Booking Ref: {reference_code}",
        f"Service: {service_name} ({duration_min} min - Rs.{price_inr})",
        f"Date: {booking_date_str}",
        f"Time: {slot_label} - {end_label}",
        f"Name: {customer_name}",
    ]
    if track_url:
        lines.append(f"Track status: {track_url}")
    if settings.demo_mode:
        lines.append("Note: Demo test only — no real booking placed.")
    encoded_text = quote("\n".join(lines), safe="")
    return f"https://wa.me/{settings.demo_whatsapp_number}?text={encoded_text}"


def create_booking(
    conn: sqlite3.Connection,
    settings: Settings,
    payload: BookingCreate,
    *,
    base_url: str = "",
) -> dict:
    validate_booking_date_window(payload.booking_date, settings)
    valid_starts = set(generate_slot_minutes(settings))
    start_minute = hhmm_to_minutes(payload.slot_time)
    if start_minute not in valid_starts:
        raise InvalidBookingTimeError("Selected time slot is not on the salon schedule.")
    if is_slot_in_past(payload.booking_date, start_minute, settings.app_timezone):
        raise InvalidBookingTimeError("Selected time slot has already passed.")

    date_str = payload.booking_date.isoformat()
    now_iso = utc_iso()

    with immediate_transaction(conn):
        service = _get_service_row(conn, payload.service_id)
        service_name = str(service["name"])
        price_inr = int(service["price_inr"])
        duration_min = int(service["duration_min"])
        end_minute = start_minute + duration_min
        if end_minute > settings.close_minute:
            close_label = format_12h(settings.close_minute)
            raise InvalidBookingTimeError(
                f"This {duration_min}-minute service would end after closing time ({close_label}). Pick an earlier slot."
            )

        is_weekly_off, is_full_day, closed_reason, partial_blocks = _get_date_availability_rules(
            conn, payload.booking_date
        )
        if is_weekly_off or is_full_day:
            raise SlotConflictError(closed_reason or "Salon is closed on this date.")
        for blk_start, blk_end, blk_reason in partial_blocks:
            if blk_start < end_minute and blk_end > start_minute:
                suffix = f" ({blk_reason})" if blk_reason else ""
                raise SlotConflictError(f"This time slot is blocked by the salon{suffix}.")

        active_count = _count_active_bookings_for_phone(conn, payload.customer_phone)
        if active_count >= settings.max_active_bookings_per_phone:
            raise PhoneBookingLimitError(
                f"Maximum {settings.max_active_bookings_per_phone} active bookings allowed per phone number. "
                "Please cancel or complete an existing booking first."
            )

        conflict = _find_overlap(conn, date_str, start_minute, end_minute)
        if conflict is not None:
            raise SlotConflictError(
                "This time slot overlaps an existing booking. Please choose another available time."
            )

        # Generate unique readable reference code
        reference_code = generate_reference_code()
        for _ in range(5):
            exists = conn.execute(
                "SELECT 1 FROM bookings WHERE reference_code = ?", (reference_code,)
            ).fetchone()
            if exists is None:
                break
            reference_code = generate_reference_code()

        track_token = generate_track_token()
        track_token_hash = hash_track_token(track_token)

        try:
            conn.execute(
                """
                INSERT INTO bookings (
                    reference_code, service_id, service_name_snapshot, price_inr_snapshot,
                    customer_name, customer_phone, booking_date, slot_time,
                    start_minute, end_minute, duration_min, notes, status,
                    track_token_hash, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    reference_code,
                    int(service["id"]),
                    service_name,
                    price_inr,
                    payload.customer_name,
                    payload.customer_phone,
                    date_str,
                    payload.slot_time,
                    start_minute,
                    end_minute,
                    duration_min,
                    payload.notes,
                    track_token_hash,
                    now_iso,
                    now_iso,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise SlotConflictError(
                "This time slot was just booked by someone else. Please pick another slot."
            ) from exc

    slot_label = format_12h(start_minute)
    end_label = format_12h(end_minute)
    track_path = f"/track?ref={quote(reference_code, safe='')}&t={quote(track_token, safe='')}"
    origin = settings.public_base_url or base_url.rstrip("/")
    track_url = f"{origin}{track_path}" if origin else track_path
    whatsapp_url = build_whatsapp_url(
        settings,
        reference_code=reference_code,
        service_name=service_name,
        price_inr=price_inr,
        duration_min=duration_min,
        booking_date_str=date_str,
        slot_label=slot_label,
        end_label=end_label,
        customer_name=payload.customer_name,
        track_url=track_url,
    )

    return {
        "reference_code": reference_code,
        "service_name": service_name,
        "price_inr": price_inr,
        "duration_min": duration_min,
        "booking_date": date_str,
        "slot_time": payload.slot_time,
        "slot_label": slot_label,
        "end_label": end_label,
        "customer_name": payload.customer_name,
        "status": "pending",
        "track_token": track_token,
        "track_url": track_url,
        "whatsapp_url": whatsapp_url,
        "whatsapp_note": "Opens WhatsApp with a pre-filled message & tracking link. Please press Send manually.",
        "demo_mode": settings.demo_mode,
    }


def _fetch_trackable_booking(conn: sqlite3.Connection, reference_code: str) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT
            b.id, b.reference_code, b.service_id,
            COALESCE(b.service_name_snapshot, s.name) AS service_name,
            COALESCE(b.price_inr_snapshot, s.price_inr) AS price_inr,
            b.duration_min, b.customer_name, b.customer_phone,
            b.booking_date, b.slot_time, b.start_minute, b.end_minute,
            b.notes, b.status, b.track_token_hash, b.updated_at
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        WHERE UPPER(b.reference_code) = ?
        """,
        (reference_code.upper().strip(),),
    ).fetchone()


def get_booking_by_token(conn: sqlite3.Connection, settings: Settings, reference_code: str, token: str) -> dict:
    row = _fetch_trackable_booking(conn, reference_code)
    stored_hash = str(row["track_token_hash"]) if row is not None and row["track_token_hash"] else ""
    if row is None or not stored_hash or not hmac.compare_digest(hash_track_token(token), stored_hash):
        raise BookingNotFoundError("Booking not found or tracking link is invalid.")
    return _format_track_out(row, settings)


def lookup_booking_by_phone(
    conn: sqlite3.Connection,
    settings: Settings,
    reference_code: str,
    customer_phone: str,
) -> dict:
    row = _fetch_trackable_booking(conn, reference_code)
    if row is None or not _phones_match(str(row["customer_phone"]), customer_phone):
        raise BookingNotFoundError("No booking matched that reference code and phone number.")
    return _format_track_out(row, settings)


def cancel_booking_by_customer(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    reference_code: str,
    token: str | None = None,
    customer_phone: str | None = None,
) -> dict:
    if not token and not customer_phone:
        raise BookingNotFoundError("Provide a valid tracking link or phone number to cancel.")

    with immediate_transaction(conn):
        row = _fetch_trackable_booking(conn, reference_code)
        authorized = False
        if row is not None:
            if token:
                stored_hash = str(row["track_token_hash"]) if row["track_token_hash"] else ""
                if stored_hash and hmac.compare_digest(hash_track_token(token), stored_hash):
                    authorized = True
            if not authorized and customer_phone:
                if _phones_match(str(row["customer_phone"]), customer_phone):
                    authorized = True

        if row is None or not authorized:
            raise BookingNotFoundError("Booking not found or verification failed.")

        current_status = str(row["status"])
        if current_status == "completed":
            raise SlotConflictError("Completed bookings cannot be cancelled.")
        if current_status != "cancelled":
            now_iso = utc_iso()
            conn.execute(
                "UPDATE bookings SET status = 'cancelled', updated_at = ? WHERE id = ?",
                (now_iso, int(row["id"])),
            )
            row = _fetch_trackable_booking(conn, reference_code)

    return _format_track_out(row, settings)


def list_admin_bookings(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    status_filter: str | None = None,
    booking_date_filter: str | None = None,
) -> dict:
    where_clauses: list[str] = []
    params: list[str] = []
    if status_filter:
        where_clauses.append("b.status = ?")
        params.append(status_filter)
    if booking_date_filter:
        where_clauses.append("b.booking_date = ?")
        params.append(booking_date_filter)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    rows = conn.execute(
        f"""
        SELECT
            b.id, b.reference_code, b.service_id,
            COALESCE(b.service_name_snapshot, s.name) AS service_name,
            COALESCE(b.price_inr_snapshot, s.price_inr) AS price_inr,
            b.duration_min, b.customer_name, b.customer_phone,
            b.booking_date, b.slot_time, b.start_minute, b.end_minute,
            b.notes, b.status, b.created_at, b.updated_at
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        {where_sql}
        ORDER BY b.booking_date ASC, b.start_minute ASC, b.id ASC
        """,
        params,
    ).fetchall()

    today_str = get_local_today(settings.app_timezone).isoformat()
    counts = conn.execute(
        """
        SELECT
            SUM(CASE WHEN booking_date = ? AND status != 'cancelled' THEN 1 ELSE 0 END) AS total_today,
            SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending,
            SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmed,
            SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
            SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled
        FROM bookings
        """,
        (today_str,),
    ).fetchone()

    meta_row = conn.execute("SELECT value FROM app_meta WHERE key = 'last_reset_at'").fetchone()
    last_reset_at = str(meta_row["value"]) if meta_row else None
    next_reset_at = None
    if settings.demo_mode and last_reset_at:
        try:
            next_reset_at = (parse_utc_iso(last_reset_at) + timedelta(minutes=settings.demo_reset_minutes)).isoformat()
        except ValueError:
            next_reset_at = None

    return {
        "demo_mode": settings.demo_mode,
        "timezone": settings.app_timezone,
        "today": today_str,
        "last_reset_at": last_reset_at,
        "next_reset_at": next_reset_at,
        "summary": {
            "total_today": int(counts["total_today"] or 0),
            "pending": int(counts["pending"] or 0),
            "confirmed": int(counts["confirmed"] or 0),
            "completed": int(counts["completed"] or 0),
            "cancelled": int(counts["cancelled"] or 0),
        },
        "bookings": [_format_admin_booking(row, settings) for row in rows],
    }


def update_booking_status(
    conn: sqlite3.Connection,
    settings: Settings,
    booking_id: int,
    new_status: BookingStatus,
) -> dict:
    with immediate_transaction(conn):
        existing = conn.execute(
            """
            SELECT id, booking_date, start_minute, end_minute, customer_phone, status
            FROM bookings
            WHERE id = ?
            """,
            (booking_id,),
        ).fetchone()
        if existing is None:
            raise BookingNotFoundError("Booking not found.")

        old_status = str(existing["status"])
        # Re-activating a cancelled booking must respect blocks, weekly off, and overlap
        if old_status == "cancelled" and new_status != "cancelled":
            b_date = date.fromisoformat(str(existing["booking_date"]))
            is_weekly_off, is_full_day, closed_reason, partial_blocks = _get_date_availability_rules(
                conn, b_date
            )
            if is_weekly_off or is_full_day:
                raise SlotConflictError(closed_reason or "Cannot re-open booking on a closed day.")
            for blk_start, blk_end, blk_reason in partial_blocks:
                if blk_start < int(existing["end_minute"]) and blk_end > int(existing["start_minute"]):
                    suffix = f" ({blk_reason})" if blk_reason else ""
                    raise SlotConflictError(f"Cannot re-open booking because this time slot is blocked{suffix}.")

            conflict = _find_overlap(
                conn,
                str(existing["booking_date"]),
                int(existing["start_minute"]),
                int(existing["end_minute"]),
                exclude_booking_id=booking_id,
            )
            if conflict is not None:
                raise SlotConflictError(
                    "Cannot re-open this booking because another booking now occupies part of this time range."
                )

        # Moving from inactive (cancelled/completed) to active (pending/confirmed) must respect max per phone
        if old_status in {"cancelled", "completed"} and new_status in {"pending", "confirmed"}:
            active_count = _count_active_bookings_for_phone(
                conn,
                str(existing["customer_phone"]),
                exclude_booking_id=booking_id,
            )
            if active_count >= settings.max_active_bookings_per_phone:
                raise PhoneBookingLimitError(
                    f"Cannot re-open: this phone number already has {settings.max_active_bookings_per_phone} active bookings."
                )

        now_iso = utc_iso()
        try:
            conn.execute(
                "UPDATE bookings SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, now_iso, booking_id),
            )
        except sqlite3.IntegrityError as exc:
            raise SlotConflictError(
                "Cannot change status due to an overlapping active booking."
            ) from exc

        row = conn.execute(
            """
            SELECT
                b.id, b.reference_code, b.service_id,
                COALESCE(b.service_name_snapshot, s.name) AS service_name,
                COALESCE(b.price_inr_snapshot, s.price_inr) AS price_inr,
                b.duration_min, b.customer_name, b.customer_phone,
                b.booking_date, b.slot_time, b.start_minute, b.end_minute,
                b.notes, b.status, b.created_at, b.updated_at
            FROM bookings b
            JOIN services s ON s.id = b.service_id
            WHERE b.id = ?
            """,
            (booking_id,),
        ).fetchone()

    return _format_admin_booking(row, settings)


def trigger_demo_reset(conn: sqlite3.Connection, settings: Settings) -> str:
    with immediate_transaction(conn):
        return reset_demo_bookings_in_tx(conn, settings)
