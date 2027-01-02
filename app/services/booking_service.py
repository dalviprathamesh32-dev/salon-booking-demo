"""Core v3 salon service: multi-floor seats, zone routing, staff overlap, RBAC CRUD, leave & links."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import string
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote

from app.auth import hash_password, parse_permissions
from app.config import Settings
from app.db import immediate_transaction, reset_demo_bookings_in_tx
from app.schemas import (
    BlockWindowCreate,
    BookingAssignUpdate,
    BookingCreate,
    BookingStatus,
    LeaveRequestCreate,
    LeaveRequestReview,
    SeatCreate,
    SeatUpdate,
    ServiceCreate,
    ServiceUpdate,
    StaffCreate,
    StaffUpdate,
    UserCreate,
    UserUpdate,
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
FLOOR_LABELS = {
    1: "1st Floor — Express & Tattoo",
    2: "2nd Floor — Makeup & Nails Lounge",
}
ZONE_LABELS = {
    "quick": "Quick Chairs (Floor 1)",
    "tattoo": "Private Tattoo Pods (Floor 1)",
    "lounge": "Luxury Lounge Suites (Floor 2)",
}


class BookingDomainError(Exception):
    """Base error with explicit HTTP status code mapping."""

    status_code: int = 400


class ServiceNotFoundError(BookingDomainError):
    status_code = 404


class SeatNotFoundError(BookingDomainError):
    status_code = 404


class StaffNotFoundError(BookingDomainError):
    status_code = 404


class UserNotFoundError(BookingDomainError):
    status_code = 404


class BookingNotFoundError(BookingDomainError):
    status_code = 404


class BlockNotFoundError(BookingDomainError):
    status_code = 404


class LeaveNotFoundError(BookingDomainError):
    status_code = 404


class SlotConflictError(BookingDomainError):
    status_code = 409


class ServiceConflictError(BookingDomainError):
    status_code = 409


class SeatConflictError(BookingDomainError):
    status_code = 409


class UserConflictError(BookingDomainError):
    status_code = 409


class LeaveConflictError(BookingDomainError):
    status_code = 409


class PhoneBookingLimitError(BookingDomainError):
    status_code = 409


class SeatLimitError(BookingDomainError):
    status_code = 403


class InvalidBookingTimeError(BookingDomainError):
    status_code = 422


class InvalidAssignmentError(BookingDomainError):
    status_code = 422


class PermissionGuardError(BookingDomainError):
    status_code = 400


def floor_name_for_number(floor_number: int) -> str:
    return FLOOR_LABELS.get(floor_number, f"Floor {floor_number}")


def generate_reference_code(prefix: str = "KRA") -> str:
    token = "".join(secrets.choice(_REF_ALPHABET) for _ in range(6))
    return f"{prefix}-{token}"


def generate_track_token() -> str:
    return secrets.token_urlsafe(24)


def hash_track_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _phones_match(stored_digits: str, candidate_digits: str) -> bool:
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
    if exclude_booking_id is not None:
        rows = conn.execute(
            "SELECT customer_phone FROM bookings WHERE status IN ('pending', 'confirmed') AND id != ?",
            (exclude_booking_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT customer_phone FROM bookings WHERE status IN ('pending', 'confirmed')"
        ).fetchall()
    return sum(1 for row in rows if _phones_match(str(row["customer_phone"]), candidate_phone))


def mask_phone(phone: str) -> str:
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) <= 4:
        return "*" * max(len(digits) - 2, 0) + digits[-2:]
    return "*" * (len(digits) - 4) + digits[-4:]


def _build_admin_contact_urls(settings: Settings, row: sqlite3.Row) -> dict[str, str]:
    """STRICT DEMO PRIVACY: Use DEMO_WHATSAPP_NUMBER across all roles when DEMO_MODE=true."""
    raw_phone = str(row["customer_phone"])
    target_digits = (
        settings.demo_whatsapp_number
        if settings.demo_mode
        else "".join(ch for ch in raw_phone if ch.isdigit())
    )
    prefix = "[DEMO] " if settings.demo_mode else ""
    ref = str(row["reference_code"])
    svc_name = str(row["service_name"])
    seat_name = str(row["seat_name"] or "Chair")
    staff_name = str(row["staff_name"] or "Stylist")
    b_date = str(row["booking_date"])
    slot_label = format_12h(int(row["start_minute"]))
    end_label = format_12h(int(row["end_minute"]))
    cust_name = str(row["customer_name"])

    update_msg = "\n".join(
        [
            f"{prefix}Hi {cust_name},",
            f"This is {settings.app_name} regarding your booking {ref}.",
            f"Service: {svc_name}",
            f"Seat & Specialist: {seat_name} with {staff_name}",
            f"Schedule: {b_date}, {slot_label} - {end_label}",
            f"Status: {str(row['status']).upper()}",
        ]
    )
    cancel_msg = "\n".join(
        [
            f"{prefix}Hi {cust_name},",
            f"Sorry, your booking {ref} at {settings.app_name} has been cancelled.",
            f"Service: {svc_name}",
            f"Original slot: {b_date}, {slot_label} - {end_label} ({seat_name})",
            "Please reply or book another slot anytime — sorry for the inconvenience!",
        ]
    )
    review_msg = "\n".join(
        [
            f"{prefix}Hi {cust_name}, thank you for visiting {settings.app_name}!",
            f"We hope you loved your {svc_name} with {staff_name}.",
            f"If you have 30 seconds, we'd love a Google review: {settings.google_review_url}",
        ]
    )

    return {
        "call_url": f"tel:+{target_digits}",
        "whatsapp_url": f"https://wa.me/{target_digits}?text={quote(update_msg, safe='')}",
        "cancel_whatsapp_url": f"https://wa.me/{target_digits}?text={quote(cancel_msg, safe='')}",
        "review_whatsapp_url": f"https://wa.me/{target_digits}?text={quote(review_msg, safe='')}",
    }


def _format_track_out(row: sqlite3.Row, settings: Settings) -> dict:
    """Public tracking payload — NEVER exposes manager_note or raw phone."""
    status_val = str(row["status"])
    return {
        "reference_code": str(row["reference_code"]),
        "service_name": str(row["service_name"]),
        "price_inr": int(row["price_inr"]),
        "duration_min": int(row["duration_min"]),
        "seat_name": str(row["seat_name"] or "Assigned Chair"),
        "floor": str(row["floor"] or "1st Floor — Express & Tattoo"),
        "staff_name": str(row["staff_name"] or "Assigned Specialist"),
        "booking_date": str(row["booking_date"]),
        "slot_time": str(row["slot_time"]),
        "slot_label": format_12h(int(row["start_minute"])),
        "end_label": format_12h(int(row["end_minute"])),
        "customer_name": str(row["customer_name"]),
        "customer_phone_masked": mask_phone(str(row["customer_phone"])),
        "notes": str(row["notes"]),
        "status": status_val,
        "can_cancel": status_val in {"pending", "confirmed"},
        "google_review_url": settings.google_review_url if status_val == "completed" else None,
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
        "seat_zone": str(row["seat_zone"]),
        "price_inr": int(row["price_inr"]),
        "duration_min": int(row["duration_min"]),
        "seat_id": int(row["seat_id"]) if row["seat_id"] is not None else None,
        "seat_name": str(row["seat_name"] or "Unassigned"),
        "floor": str(row["floor"] or ""),
        "staff_id": int(row["staff_id"]) if row["staff_id"] is not None else None,
        "staff_name": str(row["staff_name"] or "Unassigned"),
        "customer_name": str(row["customer_name"]),
        "customer_phone": phone,
        "booking_date": str(row["booking_date"]),
        "slot_time": str(row["slot_time"]),
        "slot_label": format_12h(int(row["start_minute"])),
        "end_label": format_12h(int(row["end_minute"])),
        "notes": str(row["notes"]),
        "manager_note": str(row["manager_note"] or ""),
        "status": str(row["status"]),
        "call_url": links["call_url"],
        "whatsapp_url": links["whatsapp_url"],
        "cancel_whatsapp_url": links["cancel_whatsapp_url"],
        "review_whatsapp_url": links["review_whatsapp_url"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _format_block_row(row: sqlite3.Row, overlapping_bookings: int = 0) -> dict:
    is_full = bool(row["is_full_day"])
    start_min = int(row["start_minute"]) if row["start_minute"] is not None else None
    end_min = int(row["end_minute"]) if row["end_minute"] is not None else None
    label = (
        "Full Day Closed"
        if is_full or start_min is None or end_min is None
        else f"{format_12h(start_min)} – {format_12h(end_min)}"
    )
    return {
        "id": int(row["id"]),
        "block_date": str(row["block_date"]),
        "is_full_day": is_full,
        "scope_type": str(row["scope_type"]),
        "seat_id": int(row["seat_id"]) if row["seat_id"] is not None else None,
        "seat_name": str(row["seat_name"]) if row["seat_name"] else None,
        "staff_id": int(row["staff_id"]) if row["staff_id"] is not None else None,
        "staff_name": str(row["staff_name"]) if row["staff_name"] else None,
        "start_time": minutes_to_hhmm(start_min) if start_min is not None else None,
        "end_time": minutes_to_hhmm(end_min) if end_min is not None else None,
        "label": label,
        "reason": str(row["reason"]),
        "created_at": str(row["created_at"]),
        "overlapping_bookings": overlapping_bookings,
    }


def _format_leave_row(row: sqlite3.Row, overlapping_bookings: int = 0) -> dict:
    is_full = bool(row["is_full_day"])
    start_min = int(row["start_minute"]) if row["start_minute"] is not None else None
    end_min = int(row["end_minute"]) if row["end_minute"] is not None else None
    label = (
        "Full Day Leave"
        if is_full or start_min is None or end_min is None
        else f"{format_12h(start_min)} – {format_12h(end_min)}"
    )
    return {
        "id": int(row["id"]),
        "staff_id": int(row["staff_id"]),
        "staff_name": str(row["staff_name"]),
        "leave_date": str(row["leave_date"]),
        "is_full_day": is_full,
        "start_time": minutes_to_hhmm(start_min) if start_min is not None else None,
        "end_time": minutes_to_hhmm(end_min) if end_min is not None else None,
        "label": label,
        "reason": str(row["reason"]),
        "status": str(row["status"]),
        "manager_response": str(row["manager_response"] or ""),
        "created_block_id": int(row["created_block_id"]) if row["created_block_id"] is not None else None,
        "overlapping_bookings": overlapping_bookings,
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def generate_slot_minutes(settings: Settings) -> list[int]:
    return list(range(settings.open_minute, settings.close_minute, settings.slot_interval_minutes))


def validate_booking_date_window(booking_date: date, settings: Settings) -> date:
    today = get_local_today(settings.app_timezone)
    if booking_date < today:
        raise InvalidBookingTimeError("Cannot book a date in the past.")
    max_date = today + timedelta(days=settings.max_advance_days)
    if booking_date > max_date:
        raise InvalidBookingTimeError(
            f"Bookings can be made up to {settings.max_advance_days} days in advance."
        )
    return today


# ---------------------------------------------------------------------------
# Services CRUD
# ---------------------------------------------------------------------------
def list_active_services(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, name, category, seat_zone, duration_min, price_inr, description
        FROM services
        WHERE is_active = 1
        ORDER BY id ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def list_all_services(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, name, category, seat_zone, duration_min, price_inr, description, is_active
        FROM services
        ORDER BY is_active DESC, id ASC
        """
    ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "category": str(row["category"]),
            "seat_zone": str(row["seat_zone"]),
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
                INSERT INTO services (name, category, seat_zone, duration_min, price_inr, description, is_active)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    payload.name,
                    payload.category,
                    payload.seat_zone,
                    payload.duration_min,
                    payload.price_inr,
                    payload.description,
                ),
            )
            svc_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ServiceConflictError("A service with this name already exists.") from exc
        row = conn.execute(
            "SELECT id, name, category, seat_zone, duration_min, price_inr, description, is_active FROM services WHERE id = ?",
            (svc_id,),
        ).fetchone()
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "category": str(row["category"]),
        "seat_zone": str(row["seat_zone"]),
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
        for field in ("name", "category", "seat_zone", "duration_min", "price_inr", "description"):
            val = getattr(payload, field)
            if val is not None:
                updates.append(f"{field} = ?")
                params.append(val)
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
            "SELECT id, name, category, seat_zone, duration_min, price_inr, description, is_active FROM services WHERE id = ?",
            (service_id,),
        ).fetchone()
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "category": str(row["category"]),
        "seat_zone": str(row["seat_zone"]),
        "duration_min": int(row["duration_min"]),
        "price_inr": int(row["price_inr"]),
        "description": str(row["description"]),
        "is_active": bool(row["is_active"]),
    }


# ---------------------------------------------------------------------------
# Seats CRUD (developer-enforced MAX_SEATS cap)
# ---------------------------------------------------------------------------
def list_active_seats(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, name, floor, floor_number, seat_zone, zone_label,
               spot_label, layout_x, layout_y, sort_order
        FROM seats
        WHERE is_active = 1
        ORDER BY floor_number ASC, sort_order ASC, id ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def list_all_seats_admin(conn: sqlite3.Connection, settings: Settings) -> dict:
    rows = conn.execute(
        """
        SELECT id, name, floor, floor_number, seat_zone, zone_label,
               spot_label, layout_x, layout_y, is_active, sort_order
        FROM seats
        ORDER BY floor_number ASC, sort_order ASC, id ASC
        """
    ).fetchall()
    seats = [
        {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "floor": str(row["floor"]),
            "floor_number": int(row["floor_number"]),
            "seat_zone": str(row["seat_zone"]),
            "zone_label": str(row["zone_label"]),
            "spot_label": str(row["spot_label"]),
            "layout_x": int(row["layout_x"]),
            "layout_y": int(row["layout_y"]),
            "is_active": bool(row["is_active"]),
            "sort_order": int(row["sort_order"]),
        }
        for row in rows
    ]
    return {
        "max_seats": settings.max_seats,
        "total_count": len(seats),
        "active_count": sum(1 for s in seats if s["is_active"]),
        "seats": seats,
    }


def create_seat(conn: sqlite3.Connection, settings: Settings, payload: SeatCreate) -> dict:
    with immediate_transaction(conn):
        count = int(conn.execute("SELECT COUNT(*) AS cnt FROM seats").fetchone()["cnt"])
        if count >= settings.max_seats:
            raise SeatLimitError(
                f"Seat limit reached ({count}/{settings.max_seats}). "
                "Contact support to upgrade your plan for more chairs or floors."
            )
        next_sort = int(conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS mx FROM seats").fetchone()["mx"]) + 1
        try:
            cur = conn.execute(
                """
                INSERT INTO seats (
                    name, floor, floor_number, seat_zone, zone_label,
                    spot_label, layout_x, layout_y, is_active, sort_order
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    payload.name,
                    floor_name_for_number(payload.floor_number),
                    payload.floor_number,
                    payload.seat_zone,
                    payload.zone_label,
                    payload.spot_label,
                    payload.layout_x,
                    payload.layout_y,
                    next_sort,
                ),
            )
            seat_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise SeatConflictError("A chair/seat with this name already exists.") from exc
        row = conn.execute("SELECT * FROM seats WHERE id = ?", (seat_id,)).fetchone()
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "floor": str(row["floor"]),
        "floor_number": int(row["floor_number"]),
        "seat_zone": str(row["seat_zone"]),
        "zone_label": str(row["zone_label"]),
        "spot_label": str(row["spot_label"]),
        "layout_x": int(row["layout_x"]),
        "layout_y": int(row["layout_y"]),
        "is_active": bool(row["is_active"]),
        "sort_order": int(row["sort_order"]),
    }


def update_seat(conn: sqlite3.Connection, seat_id: int, payload: SeatUpdate) -> dict:
    with immediate_transaction(conn):
        existing = conn.execute("SELECT * FROM seats WHERE id = ?", (seat_id,)).fetchone()
        if existing is None:
            raise SeatNotFoundError("Seat not found.")
        updates: list[str] = []
        params: list[object] = []
        if payload.name is not None:
            updates.append("name = ?")
            params.append(payload.name)
        if payload.floor_number is not None:
            updates.append("floor_number = ?")
            params.append(payload.floor_number)
            updates.append("floor = ?")
            params.append(floor_name_for_number(payload.floor_number))
        for field in ("seat_zone", "zone_label", "spot_label", "layout_x", "layout_y"):
            val = getattr(payload, field)
            if val is not None:
                updates.append(f"{field} = ?")
                params.append(val)
        if payload.is_active is not None:
            updates.append("is_active = ?")
            params.append(1 if payload.is_active else 0)
        if updates:
            params.append(seat_id)
            try:
                conn.execute(f"UPDATE seats SET {', '.join(updates)} WHERE id = ?", params)
            except sqlite3.IntegrityError as exc:
                raise SeatConflictError("Another chair/seat already uses that name.") from exc
        row = conn.execute("SELECT * FROM seats WHERE id = ?", (seat_id,)).fetchone()
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "floor": str(row["floor"]),
        "floor_number": int(row["floor_number"]),
        "seat_zone": str(row["seat_zone"]),
        "zone_label": str(row["zone_label"]),
        "spot_label": str(row["spot_label"]),
        "layout_x": int(row["layout_x"]),
        "layout_y": int(row["layout_y"]),
        "is_active": bool(row["is_active"]),
        "sort_order": int(row["sort_order"]),
    }


# ---------------------------------------------------------------------------
# Staff CRUD & Skills
# ---------------------------------------------------------------------------
def _staff_services_map(conn: sqlite3.Connection) -> dict[int, list[dict]]:
    rows = conn.execute(
        """
        SELECT ss.staff_id, s.id, s.name, s.seat_zone
        FROM staff_services ss
        JOIN services s ON s.id = ss.service_id
        WHERE s.is_active = 1
        ORDER BY s.id ASC
        """
    ).fetchall()
    mapping: dict[int, list[dict]] = {}
    for row in rows:
        sid = int(row["staff_id"])
        mapping.setdefault(sid, []).append(
            {"id": int(row["id"]), "name": str(row["name"]), "seat_zone": str(row["seat_zone"])}
        )
    return mapping


def list_public_staff(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, name, role_title, specialty_tag, experience_years, bio, accent_color, home_floor
        FROM staff
        WHERE is_active = 1
        ORDER BY home_floor ASC, id ASC
        """
    ).fetchall()
    skills = _staff_services_map(conn)
    return [
        {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "role_title": str(row["role_title"]),
            "specialty_tag": str(row["specialty_tag"]),
            "experience_years": int(row["experience_years"]),
            "bio": str(row["bio"]),
            "accent_color": str(row["accent_color"]),
            "home_floor": int(row["home_floor"]),
            "service_ids": [s["id"] for s in skills.get(int(row["id"]), [])],
            "services": skills.get(int(row["id"]), []),
        }
        for row in rows
    ]


def list_all_staff_admin(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM staff ORDER BY is_active DESC, home_floor ASC, id ASC").fetchall()
    all_skills: dict[int, list[int]] = {}
    for sr in conn.execute("SELECT staff_id, service_id FROM staff_services ORDER BY service_id ASC").fetchall():
        all_skills.setdefault(int(sr["staff_id"]), []).append(int(sr["service_id"]))
    return [
        {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "role_title": str(row["role_title"]),
            "specialty_tag": str(row["specialty_tag"]),
            "experience_years": int(row["experience_years"]),
            "bio": str(row["bio"]),
            "accent_color": str(row["accent_color"]),
            "home_floor": int(row["home_floor"]),
            "is_active": bool(row["is_active"]),
            "service_ids": all_skills.get(int(row["id"]), []),
        }
        for row in rows
    ]


def _replace_staff_services(conn: sqlite3.Connection, staff_id: int, service_ids: list[int]) -> None:
    conn.execute("DELETE FROM staff_services WHERE staff_id = ?", (staff_id,))
    unique_ids = sorted(set(service_ids))
    if not unique_ids:
        return
    placeholders = ",".join("?" for _ in unique_ids)
    valid_rows = conn.execute(
        f"SELECT id FROM services WHERE id IN ({placeholders})", unique_ids
    ).fetchall()
    for vr in valid_rows:
        conn.execute(
            "INSERT OR IGNORE INTO staff_services (staff_id, service_id) VALUES (?, ?)",
            (staff_id, int(vr["id"])),
        )


def create_staff(conn: sqlite3.Connection, payload: StaffCreate) -> dict:
    with immediate_transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO staff (name, role_title, specialty_tag, experience_years, bio, accent_color, home_floor, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                payload.name,
                payload.role_title,
                payload.specialty_tag,
                payload.experience_years,
                payload.bio,
                payload.accent_color,
                payload.home_floor,
            ),
        )
        staff_id = int(cur.lastrowid)
        _replace_staff_services(conn, staff_id, payload.service_ids)
        row = conn.execute("SELECT * FROM staff WHERE id = ?", (staff_id,)).fetchone()
        skill_ids = [
            int(r["service_id"])
            for r in conn.execute("SELECT service_id FROM staff_services WHERE staff_id = ?", (staff_id,)).fetchall()
        ]
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "role_title": str(row["role_title"]),
        "specialty_tag": str(row["specialty_tag"]),
        "experience_years": int(row["experience_years"]),
        "bio": str(row["bio"]),
        "accent_color": str(row["accent_color"]),
        "home_floor": int(row["home_floor"]),
        "is_active": bool(row["is_active"]),
        "service_ids": skill_ids,
    }


def update_staff(conn: sqlite3.Connection, staff_id: int, payload: StaffUpdate) -> dict:
    with immediate_transaction(conn):
        existing = conn.execute("SELECT * FROM staff WHERE id = ?", (staff_id,)).fetchone()
        if existing is None:
            raise StaffNotFoundError("Staff member not found.")
        updates: list[str] = []
        params: list[object] = []
        for field in ("name", "role_title", "specialty_tag", "experience_years", "bio", "accent_color", "home_floor"):
            val = getattr(payload, field)
            if val is not None:
                updates.append(f"{field} = ?")
                params.append(val)
        if payload.is_active is not None:
            updates.append("is_active = ?")
            params.append(1 if payload.is_active else 0)
        if updates:
            params.append(staff_id)
            conn.execute(f"UPDATE staff SET {', '.join(updates)} WHERE id = ?", params)
        # Firing / disabling a staff member immediately revokes their linked portal login
        if payload.is_active is False:
            conn.execute(
                """
                UPDATE users
                SET is_active = 0, token_version = token_version + 1, updated_at = ?
                WHERE staff_id = ?
                """,
                (utc_iso(), staff_id),
            )
        if payload.service_ids is not None:
            _replace_staff_services(conn, staff_id, payload.service_ids)
        row = conn.execute("SELECT * FROM staff WHERE id = ?", (staff_id,)).fetchone()
        skill_ids = [
            int(r["service_id"])
            for r in conn.execute("SELECT service_id FROM staff_services WHERE staff_id = ?", (staff_id,)).fetchall()
        ]
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "role_title": str(row["role_title"]),
        "specialty_tag": str(row["specialty_tag"]),
        "experience_years": int(row["experience_years"]),
        "bio": str(row["bio"]),
        "accent_color": str(row["accent_color"]),
        "home_floor": int(row["home_floor"]),
        "is_active": bool(row["is_active"]),
        "service_ids": skill_ids,
    }


# ---------------------------------------------------------------------------
# Users & RBAC Management (Admin-only)
# ---------------------------------------------------------------------------
def _format_user_admin(row: sqlite3.Row) -> dict:
    role = str(row["role"])
    return {
        "id": int(row["id"]),
        "username": str(row["username"]),
        "display_name": str(row["display_name"]),
        "role": role,
        "staff_id": int(row["staff_id"]) if row["staff_id"] is not None else None,
        "staff_name": str(row["staff_name"]) if row["staff_name"] else None,
        "is_active": bool(row["is_active"]),
        "permissions": parse_permissions(role, row["permissions_json"]),
        "created_at": str(row["created_at"]),
    }


def list_users_admin(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT u.id, u.username, u.display_name, u.role, u.staff_id,
               st.name AS staff_name, u.is_active, u.permissions_json, u.created_at
        FROM users u
        LEFT JOIN staff st ON st.id = u.staff_id
        ORDER BY CASE u.role WHEN 'admin' THEN 1 WHEN 'manager' THEN 2 ELSE 3 END, u.id ASC
        """
    ).fetchall()
    return [_format_user_admin(row) for row in rows]


def create_user_admin(conn: sqlite3.Connection, payload: UserCreate) -> dict:
    now_iso = utc_iso()
    perms = parse_permissions(payload.role, payload.permissions)
    with immediate_transaction(conn):
        if payload.staff_id is not None:
            st = conn.execute("SELECT id FROM staff WHERE id = ?", (payload.staff_id,)).fetchone()
            if st is None:
                raise StaffNotFoundError("Selected staff member was not found.")
        try:
            cur = conn.execute(
                """
                INSERT INTO users (
                    username, password_hash, display_name, role, staff_id,
                    is_active, permissions_json, token_version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 1, ?, 1, ?, ?)
                """,
                (
                    payload.username,
                    hash_password(payload.password),
                    payload.display_name,
                    payload.role,
                    payload.staff_id if payload.role == "staff" else None,
                    json.dumps(perms, sort_keys=True),
                    now_iso,
                    now_iso,
                ),
            )
            uid = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise UserConflictError("A user account with this username already exists.") from exc
        row = conn.execute(
            """
            SELECT u.id, u.username, u.display_name, u.role, u.staff_id,
                   st.name AS staff_name, u.is_active, u.permissions_json, u.created_at
            FROM users u
            LEFT JOIN staff st ON st.id = u.staff_id
            WHERE u.id = ?
            """,
            (uid,),
        ).fetchone()
    return _format_user_admin(row)


def update_user_admin(
    conn: sqlite3.Connection,
    acting_user_id: int,
    target_user_id: int,
    payload: UserUpdate,
) -> dict:
    now_iso = utc_iso()
    with immediate_transaction(conn):
        existing = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if existing is None:
            raise UserNotFoundError("User account not found.")

        if target_user_id == acting_user_id and payload.is_active is False:
            raise PermissionGuardError("You cannot disable your own active admin account.")

        role = str(existing["role"])
        updates: list[str] = ["updated_at = ?"]
        params: list[object] = [now_iso]
        bump_token = False

        if payload.display_name is not None:
            updates.append("display_name = ?")
            params.append(payload.display_name)
        if payload.password is not None:
            updates.append("password_hash = ?")
            params.append(hash_password(payload.password))
            bump_token = True
        if payload.staff_id is not None and role == "staff":
            st = conn.execute("SELECT id FROM staff WHERE id = ?", (payload.staff_id,)).fetchone()
            if st is None:
                raise StaffNotFoundError("Selected staff member was not found.")
            updates.append("staff_id = ?")
            params.append(payload.staff_id)
            bump_token = True
        if payload.is_active is not None:
            updates.append("is_active = ?")
            params.append(1 if payload.is_active else 0)
            bump_token = True
        if payload.permissions is not None and role != "admin":
            merged = parse_permissions(role, {**parse_permissions(role, existing["permissions_json"]), **payload.permissions})
            updates.append("permissions_json = ?")
            params.append(json.dumps(merged, sort_keys=True))
            # Changing permissions stays live from DB immediately, no need to kick out unless desired;
            # keep active check instant via DB read in require_auth().

        if bump_token:
            updates.append("token_version = token_version + 1")

        params.append(target_user_id)
        conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)

        row = conn.execute(
            """
            SELECT u.id, u.username, u.display_name, u.role, u.staff_id,
                   st.name AS staff_name, u.is_active, u.permissions_json, u.created_at
            FROM users u
            LEFT JOIN staff st ON st.id = u.staff_id
            WHERE u.id = ?
            """,
            (target_user_id,),
        ).fetchone()
    return _format_user_admin(row)


# ---------------------------------------------------------------------------
# Availability & Conflict Helpers (Seat + Staff + Zone + Blocks)
# ---------------------------------------------------------------------------
def _get_service_row(conn: sqlite3.Connection, service_id: int) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT id, name, category, seat_zone, duration_min, price_inr, description
        FROM services
        WHERE id = ? AND is_active = 1
        """,
        (service_id,),
    ).fetchone()
    if row is None:
        raise ServiceNotFoundError("Selected service was not found or is currently unavailable.")
    return row


def _get_date_rules(
    conn: sqlite3.Connection,
    booking_date: date,
) -> tuple[bool, bool, str | None, list[dict]]:
    """Return (is_weekly_off, is_salon_full_day, closed_reason, scoped_blocks)."""
    weekday = booking_date.weekday()
    off_row = conn.execute("SELECT is_closed FROM weekly_off WHERE weekday = ?", (weekday,)).fetchone()
    is_weekly_off = bool(off_row and int(off_row["is_closed"]) == 1)

    rows = conn.execute(
        """
        SELECT scope_type, seat_id, staff_id, start_minute, end_minute, is_full_day, reason
        FROM blocked_windows
        WHERE block_date = ?
        ORDER BY is_full_day DESC, start_minute ASC
        """,
        (booking_date.isoformat(),),
    ).fetchall()

    is_salon_full_day = False
    full_reason = ""
    scoped_blocks: list[dict] = []
    for row in rows:
        scope = str(row["scope_type"] or "salon")
        is_full = bool(row["is_full_day"])
        reason = str(row["reason"]).strip()
        if scope == "salon" and is_full:
            is_salon_full_day = True
            if reason and not full_reason:
                full_reason = reason
        else:
            scoped_blocks.append(
                {
                    "scope_type": scope,
                    "seat_id": int(row["seat_id"]) if row["seat_id"] is not None else None,
                    "staff_id": int(row["staff_id"]) if row["staff_id"] is not None else None,
                    "is_full_day": is_full,
                    "start_minute": int(row["start_minute"]) if row["start_minute"] is not None else None,
                    "end_minute": int(row["end_minute"]) if row["end_minute"] is not None else None,
                    "reason": reason,
                }
            )

    closed_reason = None
    if is_weekly_off:
        closed_reason = f"Salon is closed on {WEEKDAY_NAMES[weekday]}s (Weekly Off)."
    elif is_salon_full_day:
        closed_reason = f"Closed on this date: {full_reason}" if full_reason else "Salon is closed on this date."
    return is_weekly_off, is_salon_full_day, closed_reason, scoped_blocks


def _block_hits_window(block: dict, start_min: int, end_min: int) -> bool:
    if block["is_full_day"]:
        return True
    b_start, b_end = block["start_minute"], block["end_minute"]
    if b_start is None or b_end is None:
        return True
    return b_start < end_min and b_end > start_min


def _salon_partial_block_reason(scoped_blocks: list[dict], start_min: int, end_min: int) -> str | None:
    for blk in scoped_blocks:
        if blk["scope_type"] == "salon" and _block_hits_window(blk, start_min, end_min):
            return blk["reason"] or "Blocked by salon"
    return None


def _seat_block_reason(scoped_blocks: list[dict], seat_id: int, start_min: int, end_min: int) -> str | None:
    for blk in scoped_blocks:
        if blk["scope_type"] == "seat" and blk["seat_id"] == seat_id and _block_hits_window(blk, start_min, end_min):
            return blk["reason"] or "Chair blocked / maintenance"
    return None


def _staff_block_reason(scoped_blocks: list[dict], staff_id: int, start_min: int, end_min: int) -> str | None:
    for blk in scoped_blocks:
        if blk["scope_type"] == "staff" and blk["staff_id"] == staff_id and _block_hits_window(blk, start_min, end_min):
            return blk["reason"] or "Staff unavailable / on leave"
    return None


def _load_active_bookings_for_date(conn: sqlite3.Connection, date_str: str, *, exclude_booking_id: int | None = None) -> list[dict]:
    if exclude_booking_id is not None:
        rows = conn.execute(
            """
            SELECT id, seat_id, staff_id, start_minute, end_minute
            FROM bookings
            WHERE booking_date = ? AND status != 'cancelled' AND id != ?
            """,
            (date_str, exclude_booking_id),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, seat_id, staff_id, start_minute, end_minute
            FROM bookings
            WHERE booking_date = ? AND status != 'cancelled'
            """,
            (date_str,),
        ).fetchall()
    return [
        {
            "seat_id": int(r["seat_id"]) if r["seat_id"] is not None else None,
            "staff_id": int(r["staff_id"]) if r["staff_id"] is not None else None,
            "start_minute": int(r["start_minute"]),
            "end_minute": int(r["end_minute"]),
        }
        for r in rows
    ]


def _load_qualified_staff_rows(conn: sqlite3.Connection, service_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT st.id, st.name, st.home_floor
        FROM staff st
        JOIN staff_services ss ON ss.staff_id = st.id
        WHERE ss.service_id = ? AND st.is_active = 1
        ORDER BY st.home_floor ASC, st.id ASC
        """,
        (service_id,),
    ).fetchall()


def _seat_is_booked(occupied: list[dict], seat_id: int, start_min: int, end_min: int) -> bool:
    return any(
        occ["seat_id"] == seat_id and occ["start_minute"] < end_min and occ["end_minute"] > start_min
        for occ in occupied
    )


def _staff_is_booked(occupied: list[dict], staff_id: int, start_min: int, end_min: int) -> bool:
    return any(
        occ["staff_id"] == staff_id and occ["start_minute"] < end_min and occ["end_minute"] > start_min
        for occ in occupied
    )


def _choose_seat_and_staff(
    conn: sqlite3.Connection,
    *,
    date_str: str,
    service_row: sqlite3.Row,
    start_min: int,
    end_min: int,
    scoped_blocks: list[dict],
    requested_seat_id: int | None,
    requested_staff_id: int | None,
    exclude_booking_id: int | None = None,
) -> tuple[sqlite3.Row, sqlite3.Row]:
    """Validate zone match + dual seat & cross-floor staff conflicts atomically."""
    service_id = int(service_row["id"])
    service_zone = str(service_row["seat_zone"])
    occupied = _load_active_bookings_for_date(conn, date_str, exclude_booking_id=exclude_booking_id)

    salon_blk = _salon_partial_block_reason(scoped_blocks, start_min, end_min)
    if salon_blk:
        raise SlotConflictError(f"This time slot is blocked salon-wide ({salon_blk}).")

    # --- Seat validation / auto-selection ---
    all_seats = conn.execute(
        "SELECT * FROM seats WHERE is_active = 1 ORDER BY floor_number ASC, sort_order ASC, id ASC"
    ).fetchall()
    if requested_seat_id is not None:
        target_seat = next((s for s in all_seats if int(s["id"]) == requested_seat_id), None)
        if target_seat is None:
            raise SeatNotFoundError("Selected chair/seat was not found or is currently disabled.")
        if str(target_seat["seat_zone"]) != service_zone:
            raise InvalidAssignmentError(
                f"{target_seat['name']} is for {ZONE_LABELS.get(str(target_seat['seat_zone']), str(target_seat['seat_zone']))}. "
                f"Please pick a {ZONE_LABELS.get(service_zone, service_zone)} seat."
            )
        blk_reason = _seat_block_reason(scoped_blocks, requested_seat_id, start_min, end_min)
        if blk_reason:
            raise SlotConflictError(f"{target_seat['name']} is unavailable ({blk_reason}).")
        if _seat_is_booked(occupied, requested_seat_id, start_min, end_min):
            raise SlotConflictError(f"{target_seat['name']} is already booked during this time slot. Pick another chair or time.")
        chosen_seat = target_seat
    else:
        zone_seats = [s for s in all_seats if str(s["seat_zone"]) == service_zone]
        chosen_seat = None
        for seat in zone_seats:
            sid = int(seat["id"])
            if _seat_block_reason(scoped_blocks, sid, start_min, end_min):
                continue
            if _seat_is_booked(occupied, sid, start_min, end_min):
                continue
            chosen_seat = seat
            break
        if chosen_seat is None:
            raise SlotConflictError(
                f"All {ZONE_LABELS.get(service_zone, service_zone)} seats are booked or blocked for this time slot."
            )

    # --- Staff validation / auto-selection (prevents 1 staff on 2 chairs!) ---
    qualified_staff = _load_qualified_staff_rows(conn, service_id)
    if not qualified_staff:
        raise SlotConflictError("No active specialist is assigned to this service yet.")

    if requested_staff_id is not None:
        target_staff = next((st for st in qualified_staff if int(st["id"]) == requested_staff_id), None)
        if target_staff is None:
            exists = conn.execute("SELECT id, name FROM staff WHERE id = ? AND is_active = 1", (requested_staff_id,)).fetchone()
            if exists is None:
                raise StaffNotFoundError("Selected staff member was not found or is currently inactive.")
            raise InvalidAssignmentError(
                f"{exists['name']} does not perform {service_row['name']}. Please pick a qualified specialist."
            )
        s_blk = _staff_block_reason(scoped_blocks, requested_staff_id, start_min, end_min)
        if s_blk:
            raise SlotConflictError(f"{target_staff['name']} is unavailable ({s_blk}).")
        if _staff_is_booked(occupied, requested_staff_id, start_min, end_min):
            raise SlotConflictError(
                f"{target_staff['name']} is already assigned to another chair during this time slot. "
                "Pick another specialist or time."
            )
        chosen_staff = target_staff
    else:
        chosen_staff = None
        for st in qualified_staff:
            stid = int(st["id"])
            if _staff_block_reason(scoped_blocks, stid, start_min, end_min):
                continue
            if _staff_is_booked(occupied, stid, start_min, end_min):
                continue
            chosen_staff = st
            break
        if chosen_staff is None:
            raise SlotConflictError("All qualified specialists are busy or on leave during this time slot.")

    return chosen_seat, chosen_staff


def get_slots_for_date(
    conn: sqlite3.Connection,
    settings: Settings,
    booking_date: date,
    service_id: int | None = None,
    seat_id: int | None = None,
    staff_id: int | None = None,
) -> dict:
    validate_booking_date_window(booking_date, settings)
    duration_min = settings.slot_interval_minutes
    service_zone: str | None = None
    qualified_staff: list[sqlite3.Row] = []

    if service_id is not None:
        svc = _get_service_row(conn, service_id)
        duration_min = int(svc["duration_min"])
        service_zone = str(svc["seat_zone"])
        qualified_staff = _load_qualified_staff_rows(conn, service_id)

    is_weekly_off, is_salon_full_day, closed_reason, scoped_blocks = _get_date_rules(conn, booking_date)
    date_str = booking_date.isoformat()
    occupied = _load_active_bookings_for_date(conn, date_str)
    all_seats = conn.execute(
        "SELECT id, seat_zone FROM seats WHERE is_active = 1 ORDER BY floor_number ASC, sort_order ASC, id ASC"
    ).fetchall()
    matching_seats = [s for s in all_seats if service_zone is None or str(s["seat_zone"]) == service_zone]

    if seat_id is not None:
        seat_match = [s for s in matching_seats if int(s["id"]) == seat_id]
        candidate_seats = seat_match
    else:
        candidate_seats = matching_seats

    if staff_id is not None:
        candidate_staff = [st for st in qualified_staff if int(st["id"]) == staff_id]
    else:
        candidate_staff = qualified_staff

    now_local = get_local_now(settings.app_timezone)
    slots: list[dict] = []

    for start_min in generate_slot_minutes(settings):
        end_min = start_min + duration_min
        avail_seat_count = 0
        avail_staff_count = 0

        if is_weekly_off:
            available = False
            reason = "weekly_off"
        elif is_salon_full_day:
            available = False
            reason = "blocked"
        elif is_slot_in_past(booking_date, start_min, settings.app_timezone, now_local=now_local):
            available = False
            reason = "past"
        elif end_min > settings.close_minute:
            available = False
            reason = "too_late"
        elif _salon_partial_block_reason(scoped_blocks, start_min, end_min):
            available = False
            reason = "blocked"
        elif seat_id is not None and not candidate_seats:
            available = False
            reason = "wrong_zone"
        elif service_id is not None and not qualified_staff:
            available = False
            reason = "no_qualified_staff"
        elif staff_id is not None and not candidate_staff:
            available = False
            reason = "no_qualified_staff"
        else:
            free_seats = [
                s for s in candidate_seats
                if not _seat_block_reason(scoped_blocks, int(s["id"]), start_min, end_min)
                and not _seat_is_booked(occupied, int(s["id"]), start_min, end_min)
            ]
            free_staff = [
                st for st in candidate_staff
                if not _staff_block_reason(scoped_blocks, int(st["id"]), start_min, end_min)
                and not _staff_is_booked(occupied, int(st["id"]), start_min, end_min)
            ]
            avail_seat_count = len(free_seats)
            avail_staff_count = len(free_staff)

            if service_id is None:
                available = avail_seat_count > 0
                reason = "available" if available else "booked"
            elif avail_seat_count > 0 and avail_staff_count > 0:
                available = True
                reason = "available"
            elif avail_seat_count == 0:
                all_seat_blocked = bool(candidate_seats) and all(
                    _seat_block_reason(scoped_blocks, int(s["id"]), start_min, end_min)
                    for s in candidate_seats
                )
                available = False
                reason = "blocked" if all_seat_blocked else "booked"
            else:
                all_staff_blocked = bool(candidate_staff) and all(
                    _staff_block_reason(scoped_blocks, int(st["id"]), start_min, end_min)
                    for st in candidate_staff
                )
                available = False
                reason = "staff_unavailable" if all_staff_blocked else "booked"

        slots.append(
            {
                "time": minutes_to_hhmm(start_min),
                "label": format_12h(start_min),
                "available": available,
                "reason": reason,
                "available_seat_count": avail_seat_count,
                "available_staff_count": avail_staff_count,
            }
        )

    return {
        "booking_date": booking_date,
        "timezone": settings.app_timezone,
        "service_id": service_id,
        "seat_zone": service_zone,
        "duration_min": duration_min,
        "closed_reason": closed_reason,
        "slots": slots,
    }


def get_floor_availability(
    conn: sqlite3.Connection,
    settings: Settings,
    booking_date: date,
    slot_time: str,
    service_id: int,
) -> dict:
    """Return live per-seat statuses + available staff IDs for the interactive 3D floor map."""
    validate_booking_date_window(booking_date, settings)
    start_min = hhmm_to_minutes(slot_time)
    svc = _get_service_row(conn, service_id)
    service_zone = str(svc["seat_zone"])
    duration_min = int(svc["duration_min"])
    end_min = start_min + duration_min

    is_weekly_off, is_salon_full_day, closed_reason, scoped_blocks = _get_date_rules(conn, booking_date)
    date_str = booking_date.isoformat()
    occupied = _load_active_bookings_for_date(conn, date_str)
    now_local = get_local_now(settings.app_timezone)
    in_past = is_slot_in_past(booking_date, start_min, settings.app_timezone, now_local=now_local)
    past_close = end_min > settings.close_minute
    salon_blk = _salon_partial_block_reason(scoped_blocks, start_min, end_min)

    qualified_staff = _load_qualified_staff_rows(conn, service_id)
    available_staff_ids = [
        int(st["id"])
        for st in qualified_staff
        if not is_weekly_off
        and not is_salon_full_day
        and not in_past
        and not past_close
        and not salon_blk
        and not _staff_block_reason(scoped_blocks, int(st["id"]), start_min, end_min)
        and not _staff_is_booked(occupied, int(st["id"]), start_min, end_min)
    ]

    seats = conn.execute(
        "SELECT * FROM seats WHERE is_active = 1 ORDER BY floor_number ASC, sort_order ASC, id ASC"
    ).fetchall()
    seat_states: list[dict] = []

    for seat in seats:
        sid = int(seat["id"])
        s_zone = str(seat["seat_zone"])
        if s_zone != service_zone:
            status_val = "wrong_zone"
            msg = f"Reserved for {ZONE_LABELS.get(s_zone, s_zone)}"
        elif is_weekly_off:
            status_val = "weekly_off"
            msg = closed_reason or "Weekly off"
        elif is_salon_full_day:
            status_val = "blocked"
            msg = closed_reason or "Salon closed"
        elif in_past:
            status_val = "past"
            msg = "This time has already passed"
        elif past_close:
            status_val = "too_late"
            msg = "Service would finish after closing time"
        elif salon_blk:
            status_val = "blocked"
            msg = salon_blk
        else:
            s_blk = _seat_block_reason(scoped_blocks, sid, start_min, end_min)
            if s_blk:
                status_val = "blocked"
                msg = s_blk
            elif _seat_is_booked(occupied, sid, start_min, end_min):
                status_val = "booked"
                msg = "Booked for this time slot"
            elif not available_staff_ids:
                status_val = "no_staff"
                msg = "No qualified specialist free at this time"
            else:
                status_val = "available"
                msg = f"Free · {seat['spot_label']}"

        seat_states.append(
            {
                "id": sid,
                "name": str(seat["name"]),
                "floor": str(seat["floor"]),
                "floor_number": int(seat["floor_number"]),
                "seat_zone": s_zone,
                "zone_label": str(seat["zone_label"]),
                "spot_label": str(seat["spot_label"]),
                "layout_x": int(seat["layout_x"]),
                "layout_y": int(seat["layout_y"]),
                "status": status_val,
                "message": msg,
            }
        )

    return {
        "booking_date": booking_date,
        "slot_time": slot_time,
        "service_id": service_id,
        "service_zone": service_zone,
        "seats": seat_states,
        "available_staff_ids": available_staff_ids,
    }


# ---------------------------------------------------------------------------
# Weekly Off & Scoped Blocks (Salon / Seat / Staff)
# ---------------------------------------------------------------------------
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


def list_blocks(conn: sqlite3.Connection, settings: Settings, *, only_staff_id: int | None = None) -> list[dict]:
    today_str = get_local_today(settings.app_timezone).isoformat()
    if only_staff_id is not None:
        rows = conn.execute(
            """
            SELECT b.*, s.name AS seat_name, st.name AS staff_name
            FROM blocked_windows b
            LEFT JOIN seats s ON s.id = b.seat_id
            LEFT JOIN staff st ON st.id = b.staff_id
            WHERE b.block_date >= ? AND (b.scope_type = 'salon' OR (b.scope_type = 'staff' AND b.staff_id = ?))
            ORDER BY b.block_date ASC, b.is_full_day DESC, b.start_minute ASC
            """,
            (today_str, only_staff_id),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT b.*, s.name AS seat_name, st.name AS staff_name
            FROM blocked_windows b
            LEFT JOIN seats s ON s.id = b.seat_id
            LEFT JOIN staff st ON st.id = b.staff_id
            WHERE b.block_date >= ?
            ORDER BY b.block_date ASC, b.is_full_day DESC, b.start_minute ASC
            """,
            (today_str,),
        ).fetchall()
    return [_format_block_row(row) for row in rows]


def _count_overlapping_bookings_for_window(
    conn: sqlite3.Connection,
    *,
    date_str: str,
    is_full_day: bool,
    start_min: int | None,
    end_min: int | None,
    scope_type: str,
    seat_id: int | None = None,
    staff_id: int | None = None,
) -> int:
    clauses = ["booking_date = ?", "status IN ('pending', 'confirmed')"]
    params: list[object] = [date_str]
    if scope_type == "seat" and seat_id is not None:
        clauses.append("seat_id = ?")
        params.append(seat_id)
    elif scope_type == "staff" and staff_id is not None:
        clauses.append("staff_id = ?")
        params.append(staff_id)
    if not is_full_day and start_min is not None and end_min is not None:
        clauses.append("start_minute < ? AND end_minute > ?")
        params.extend([end_min, start_min])
    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM bookings WHERE {' AND '.join(clauses)}", params).fetchone()
    return int(row["cnt"] or 0)


def create_block(conn: sqlite3.Connection, settings: Settings, payload: BlockWindowCreate) -> dict:
    start_min = hhmm_to_minutes(payload.start_time) if (not payload.is_full_day and payload.start_time) else None
    end_min = hhmm_to_minutes(payload.end_time) if (not payload.is_full_day and payload.end_time) else None
    date_str = payload.block_date.isoformat()
    now_iso = utc_iso()

    with immediate_transaction(conn):
        if payload.scope_type == "seat" and payload.seat_id is not None:
            if conn.execute("SELECT 1 FROM seats WHERE id = ?", (payload.seat_id,)).fetchone() is None:
                raise SeatNotFoundError("Selected chair/seat not found.")
        if payload.scope_type == "staff" and payload.staff_id is not None:
            if conn.execute("SELECT 1 FROM staff WHERE id = ?", (payload.staff_id,)).fetchone() is None:
                raise StaffNotFoundError("Selected staff member not found.")

        overlapping_count = _count_overlapping_bookings_for_window(
            conn,
            date_str=date_str,
            is_full_day=payload.is_full_day,
            start_min=start_min,
            end_min=end_min,
            scope_type=payload.scope_type,
            seat_id=payload.seat_id,
            staff_id=payload.staff_id,
        )

        cur = conn.execute(
            """
            INSERT INTO blocked_windows (
                block_date, start_minute, end_minute, is_full_day,
                scope_type, seat_id, staff_id, reason, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                date_str,
                start_min,
                end_min,
                1 if payload.is_full_day else 0,
                payload.scope_type,
                payload.seat_id,
                payload.staff_id,
                payload.reason,
                now_iso,
            ),
        )
        block_id = int(cur.lastrowid)
        row = conn.execute(
            """
            SELECT b.*, s.name AS seat_name, st.name AS staff_name
            FROM blocked_windows b
            LEFT JOIN seats s ON s.id = b.seat_id
            LEFT JOIN staff st ON st.id = b.staff_id
            WHERE b.id = ?
            """,
            (block_id,),
        ).fetchone()
    return _format_block_row(row, overlapping_bookings=overlapping_count)


def delete_block(conn: sqlite3.Connection, block_id: int) -> None:
    with immediate_transaction(conn):
        cur = conn.execute("DELETE FROM blocked_windows WHERE id = ?", (block_id,))
        if cur.rowcount == 0:
            raise BlockNotFoundError("Blocked window not found.")


# ---------------------------------------------------------------------------
# Leave Requests (Staff -> Manager / Admin Approval)
# ---------------------------------------------------------------------------
def list_leave_requests(conn: sqlite3.Connection, *, staff_id: int | None = None) -> list[dict]:
    if staff_id is not None:
        rows = conn.execute(
            """
            SELECT lr.*, st.name AS staff_name
            FROM leave_requests lr
            JOIN staff st ON st.id = lr.staff_id
            WHERE lr.staff_id = ?
            ORDER BY CASE lr.status WHEN 'pending' THEN 1 ELSE 2 END, lr.leave_date ASC, lr.id DESC
            """,
            (staff_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT lr.*, st.name AS staff_name
            FROM leave_requests lr
            JOIN staff st ON st.id = lr.staff_id
            ORDER BY CASE lr.status WHEN 'pending' THEN 1 ELSE 2 END, lr.leave_date ASC, lr.id DESC
            """
        ).fetchall()
    return [_format_leave_row(r) for r in rows]


def create_leave_request(
    conn: sqlite3.Connection,
    settings: Settings,
    current_user: dict[str, Any],
    payload: LeaveRequestCreate,
) -> dict:
    validate_booking_date_window(payload.leave_date, settings)
    if current_user["role"] == "staff":
        target_staff_id = current_user.get("staff_id")
        if target_staff_id is None:
            raise StaffNotFoundError("No staff profile is linked to this login account.")
    else:
        target_staff_id = payload.staff_id
        if target_staff_id is None:
            raise InvalidAssignmentError("Please choose a staff member for this leave request.")

    start_min = hhmm_to_minutes(payload.start_time) if (not payload.is_full_day and payload.start_time) else None
    end_min = hhmm_to_minutes(payload.end_time) if (not payload.is_full_day and payload.end_time) else None
    date_str = payload.leave_date.isoformat()
    now_iso = utc_iso()

    with immediate_transaction(conn):
        if conn.execute("SELECT 1 FROM staff WHERE id = ?", (target_staff_id,)).fetchone() is None:
            raise StaffNotFoundError("Staff member not found.")
        overlapping = _count_overlapping_bookings_for_window(
            conn,
            date_str=date_str,
            is_full_day=payload.is_full_day,
            start_min=start_min,
            end_min=end_min,
            scope_type="staff",
            staff_id=target_staff_id,
        )
        cur = conn.execute(
            """
            INSERT INTO leave_requests (
                staff_id, requested_by_user_id, leave_date, is_full_day,
                start_minute, end_minute, reason, status, manager_response,
                reviewed_by_user_id, created_block_id, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', '', NULL, NULL, ?, ?)
            """,
            (
                target_staff_id,
                int(current_user["id"]),
                date_str,
                1 if payload.is_full_day else 0,
                start_min,
                end_min,
                payload.reason,
                now_iso,
                now_iso,
            ),
        )
        req_id = int(cur.lastrowid)
        row = conn.execute(
            """
            SELECT lr.*, st.name AS staff_name
            FROM leave_requests lr
            JOIN staff st ON st.id = lr.staff_id
            WHERE lr.id = ?
            """,
            (req_id,),
        ).fetchone()
    return _format_leave_row(row, overlapping_bookings=overlapping)


def review_leave_request(
    conn: sqlite3.Connection,
    reviewer_user_id: int,
    leave_id: int,
    payload: LeaveRequestReview,
) -> dict:
    now_iso = utc_iso()
    with immediate_transaction(conn):
        existing = conn.execute("SELECT * FROM leave_requests WHERE id = ?", (leave_id,)).fetchone()
        if existing is None:
            raise LeaveNotFoundError("Leave request not found.")
        if str(existing["status"]) != "pending":
            raise LeaveConflictError(f"Leave request was already {existing['status']}.")

        created_block_id: int | None = None
        overlapping = 0
        if payload.status == "approved":
            overlapping = _count_overlapping_bookings_for_window(
                conn,
                date_str=str(existing["leave_date"]),
                is_full_day=bool(existing["is_full_day"]),
                start_min=int(existing["start_minute"]) if existing["start_minute"] is not None else None,
                end_min=int(existing["end_minute"]) if existing["end_minute"] is not None else None,
                scope_type="staff",
                staff_id=int(existing["staff_id"]),
            )
            blk_cur = conn.execute(
                """
                INSERT INTO blocked_windows (
                    block_date, start_minute, end_minute, is_full_day,
                    scope_type, seat_id, staff_id, reason, created_at
                )
                VALUES (?, ?, ?, ?, 'staff', NULL, ?, ?, ?)
                """,
                (
                    str(existing["leave_date"]),
                    existing["start_minute"],
                    existing["end_minute"],
                    int(existing["is_full_day"]),
                    int(existing["staff_id"]),
                    f"Approved leave: {existing['reason']}",
                    now_iso,
                ),
            )
            created_block_id = int(blk_cur.lastrowid)

        conn.execute(
            """
            UPDATE leave_requests
            SET status = ?, manager_response = ?, reviewed_by_user_id = ?,
                created_block_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                payload.status,
                payload.manager_response,
                reviewer_user_id,
                created_block_id,
                now_iso,
                leave_id,
            ),
        )
        row = conn.execute(
            """
            SELECT lr.*, st.name AS staff_name
            FROM leave_requests lr
            JOIN staff st ON st.id = lr.staff_id
            WHERE lr.id = ?
            """,
            (leave_id,),
        ).fetchone()
    return _format_leave_row(row, overlapping_bookings=overlapping)


# ---------------------------------------------------------------------------
# Customer Bookings, Tracking & Admin Actions
# ---------------------------------------------------------------------------
def build_whatsapp_url(
    settings: Settings,
    *,
    reference_code: str,
    service_name: str,
    price_inr: int,
    duration_min: int,
    seat_name: str,
    floor: str,
    staff_name: str,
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
        f"Seat: {seat_name} ({floor})",
        f"Specialist: {staff_name}",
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
        service_zone = str(service["seat_zone"])
        price_inr = int(service["price_inr"])
        duration_min = int(service["duration_min"])
        end_minute = start_minute + duration_min
        if end_minute > settings.close_minute:
            close_label = format_12h(settings.close_minute)
            raise InvalidBookingTimeError(
                f"This {duration_min}-minute service would end after closing time ({close_label}). Pick an earlier slot."
            )

        is_weekly_off, is_salon_full_day, closed_reason, scoped_blocks = _get_date_rules(
            conn, payload.booking_date
        )
        if is_weekly_off or is_salon_full_day:
            raise SlotConflictError(closed_reason or "Salon is closed on this date.")

        active_count = _count_active_bookings_for_phone(conn, payload.customer_phone)
        if active_count >= settings.max_active_bookings_per_phone:
            raise PhoneBookingLimitError(
                f"Maximum {settings.max_active_bookings_per_phone} active bookings allowed per phone number. "
                "Please cancel or complete an existing booking first."
            )

        seat_row, staff_row = _choose_seat_and_staff(
            conn,
            date_str=date_str,
            service_row=service,
            start_min=start_minute,
            end_min=end_minute,
            scoped_blocks=scoped_blocks,
            requested_seat_id=payload.seat_id,
            requested_staff_id=payload.staff_id,
        )
        seat_id = int(seat_row["id"])
        seat_name = str(seat_row["name"])
        floor_name = str(seat_row["floor"])
        staff_id = int(staff_row["id"])
        staff_name = str(staff_row["name"])

        reference_code = generate_reference_code()
        for _ in range(5):
            if conn.execute("SELECT 1 FROM bookings WHERE reference_code = ?", (reference_code,)).fetchone() is None:
                break
            reference_code = generate_reference_code()

        track_token = generate_track_token()
        track_token_hash = hash_track_token(track_token)

        try:
            conn.execute(
                """
                INSERT INTO bookings (
                    reference_code, service_id, service_name_snapshot, price_inr_snapshot,
                    seat_id, staff_id, seat_name_snapshot, staff_name_snapshot, floor_snapshot,
                    customer_name, customer_phone, booking_date, slot_time,
                    start_minute, end_minute, duration_min, notes, manager_note, status,
                    track_token_hash, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'pending', ?, ?, ?)
                """,
                (
                    reference_code,
                    int(service["id"]),
                    service_name,
                    price_inr,
                    seat_id,
                    staff_id,
                    seat_name,
                    staff_name,
                    floor_name,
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
                "This chair or specialist was just booked by someone else. Please pick another slot."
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
        seat_name=seat_name,
        floor=floor_name,
        staff_name=staff_name,
        booking_date_str=date_str,
        slot_label=slot_label,
        end_label=end_label,
        customer_name=payload.customer_name,
        track_url=track_url,
    )

    return {
        "reference_code": reference_code,
        "service_name": service_name,
        "seat_zone": service_zone,
        "price_inr": price_inr,
        "duration_min": duration_min,
        "seat_id": seat_id,
        "seat_name": seat_name,
        "floor": floor_name,
        "staff_id": staff_id,
        "staff_name": staff_name,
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


def _fetch_booking_joined(conn: sqlite3.Connection, where_sql: str, params: tuple) -> sqlite3.Row | None:
    return conn.execute(
        f"""
        SELECT
            b.id, b.reference_code, b.service_id,
            COALESCE(b.service_name_snapshot, s.name) AS service_name,
            COALESCE(b.price_inr_snapshot, s.price_inr) AS price_inr,
            s.seat_zone,
            b.seat_id, b.staff_id,
            COALESCE(b.seat_name_snapshot, se.name) AS seat_name,
            COALESCE(b.floor_snapshot, se.floor) AS floor,
            COALESCE(b.staff_name_snapshot, st.name) AS staff_name,
            b.duration_min, b.customer_name, b.customer_phone,
            b.booking_date, b.slot_time, b.start_minute, b.end_minute,
            b.notes, b.manager_note, b.status, b.track_token_hash,
            b.created_at, b.updated_at
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        LEFT JOIN seats se ON se.id = b.seat_id
        LEFT JOIN staff st ON st.id = b.staff_id
        WHERE {where_sql}
        """,
        params,
    ).fetchone()


def get_booking_by_token(conn: sqlite3.Connection, settings: Settings, reference_code: str, token: str) -> dict:
    row = _fetch_booking_joined(conn, "UPPER(b.reference_code) = ?", (reference_code.upper().strip(),))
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
    row = _fetch_booking_joined(conn, "UPPER(b.reference_code) = ?", (reference_code.upper().strip(),))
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
        row = _fetch_booking_joined(conn, "UPPER(b.reference_code) = ?", (reference_code.upper().strip(),))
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
            conn.execute(
                "UPDATE bookings SET status = 'cancelled', updated_at = ? WHERE id = ?",
                (utc_iso(), int(row["id"])),
            )
            row = _fetch_booking_joined(conn, "b.id = ?", (int(row["id"]),))
    return _format_track_out(row, settings)


def list_admin_bookings(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    status_filter: str | None = None,
    booking_date_filter: str | None = None,
    seat_id_filter: int | None = None,
    staff_id_filter: int | None = None,
    floor_number_filter: int | None = None,
) -> dict:
    where_clauses: list[str] = []
    params: list[object] = []
    if status_filter:
        where_clauses.append("b.status = ?")
        params.append(status_filter)
    if booking_date_filter:
        where_clauses.append("b.booking_date = ?")
        params.append(booking_date_filter)
    if seat_id_filter is not None:
        where_clauses.append("b.seat_id = ?")
        params.append(seat_id_filter)
    if staff_id_filter is not None:
        where_clauses.append("b.staff_id = ?")
        params.append(staff_id_filter)
    if floor_number_filter is not None:
        where_clauses.append("se.floor_number = ?")
        params.append(floor_number_filter)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    rows = conn.execute(
        f"""
        SELECT
            b.id, b.reference_code, b.service_id,
            COALESCE(b.service_name_snapshot, s.name) AS service_name,
            COALESCE(b.price_inr_snapshot, s.price_inr) AS price_inr,
            s.seat_zone,
            b.seat_id, b.staff_id,
            COALESCE(b.seat_name_snapshot, se.name) AS seat_name,
            COALESCE(b.floor_snapshot, se.floor) AS floor,
            COALESCE(b.staff_name_snapshot, st.name) AS staff_name,
            b.duration_min, b.customer_name, b.customer_phone,
            b.booking_date, b.slot_time, b.start_minute, b.end_minute,
            b.notes, b.manager_note, b.status, b.created_at, b.updated_at
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        LEFT JOIN seats se ON se.id = b.seat_id
        LEFT JOIN staff st ON st.id = b.staff_id
        {where_sql}
        ORDER BY b.booking_date ASC, b.start_minute ASC, b.id ASC
        """,
        params,
    ).fetchall()

    today_str = get_local_today(settings.app_timezone).isoformat()
    if staff_id_filter is not None:
        counts = conn.execute(
            """
            SELECT
                SUM(CASE WHEN booking_date = ? AND status != 'cancelled' THEN 1 ELSE 0 END) AS total_today,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmed,
                SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled
            FROM bookings
            WHERE staff_id = ?
            """,
            (today_str, staff_id_filter),
        ).fetchone()
        pending_leaves = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM leave_requests WHERE status = 'pending' AND staff_id = ?",
                (staff_id_filter,),
            ).fetchone()["cnt"]
        )
    else:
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
        pending_leaves = int(
            conn.execute("SELECT COUNT(*) AS cnt FROM leave_requests WHERE status = 'pending'").fetchone()["cnt"]
        )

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
            "pending_leave_requests": pending_leaves,
        },
        "bookings": [_format_admin_booking(row, settings) for row in rows],
    }


def update_booking_status(
    conn: sqlite3.Connection,
    settings: Settings,
    booking_id: int,
    new_status: BookingStatus,
    *,
    only_staff_id: int | None = None,
) -> dict:
    with immediate_transaction(conn):
        existing = conn.execute(
            """
            SELECT b.id, b.service_id, b.seat_id, b.staff_id, b.booking_date,
                   b.start_minute, b.end_minute, b.customer_phone, b.status
            FROM bookings b
            WHERE b.id = ?
            """,
            (booking_id,),
        ).fetchone()
        if existing is None:
            raise BookingNotFoundError("Booking not found.")
        if only_staff_id is not None and int(existing["staff_id"] or -1) != only_staff_id:
            raise BookingNotFoundError("Booking not found.")

        old_status = str(existing["status"])
        if old_status == "cancelled" and new_status != "cancelled":
            b_date = date.fromisoformat(str(existing["booking_date"]))
            is_weekly_off, is_salon_full_day, closed_reason, scoped_blocks = _get_date_rules(conn, b_date)
            if is_weekly_off or is_salon_full_day:
                raise SlotConflictError(closed_reason or "Cannot re-open booking on a closed day.")
            service = conn.execute("SELECT * FROM services WHERE id = ?", (int(existing["service_id"]),)).fetchone()
            _choose_seat_and_staff(
                conn,
                date_str=str(existing["booking_date"]),
                service_row=service,
                start_min=int(existing["start_minute"]),
                end_min=int(existing["end_minute"]),
                scoped_blocks=scoped_blocks,
                requested_seat_id=int(existing["seat_id"]) if existing["seat_id"] is not None else None,
                requested_staff_id=int(existing["staff_id"]) if existing["staff_id"] is not None else None,
                exclude_booking_id=booking_id,
            )

        if old_status in {"cancelled", "completed"} and new_status in {"pending", "confirmed"}:
            active_count = _count_active_bookings_for_phone(
                conn, str(existing["customer_phone"]), exclude_booking_id=booking_id
            )
            if active_count >= settings.max_active_bookings_per_phone:
                raise PhoneBookingLimitError(
                    f"Cannot re-open: this phone number already has {settings.max_active_bookings_per_phone} active bookings."
                )

        try:
            conn.execute(
                "UPDATE bookings SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, utc_iso(), booking_id),
            )
        except sqlite3.IntegrityError as exc:
            raise SlotConflictError("Cannot change status due to an overlapping chair or staff booking.") from exc

        row = _fetch_booking_joined(conn, "b.id = ?", (booking_id,))
    return _format_admin_booking(row, settings)


def update_booking_assignment(
    conn: sqlite3.Connection,
    settings: Settings,
    booking_id: int,
    payload: BookingAssignUpdate,
    *,
    can_reassign: bool,
) -> dict:
    with immediate_transaction(conn):
        existing = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        if existing is None:
            raise BookingNotFoundError("Booking not found.")

        updates: list[str] = ["updated_at = ?"]
        params: list[object] = [utc_iso()]

        wants_reassign = (
            (payload.seat_id is not None and payload.seat_id != existing["seat_id"])
            or (payload.staff_id is not None and payload.staff_id != existing["staff_id"])
        )
        if wants_reassign:
            if not can_reassign:
                raise SeatLimitError("Missing permission to reassign chairs or specialists.")
            if str(existing["status"]) != "cancelled":
                b_date = date.fromisoformat(str(existing["booking_date"]))
                _, _, _, scoped_blocks = _get_date_rules(conn, b_date)
                service = conn.execute("SELECT * FROM services WHERE id = ?", (int(existing["service_id"]),)).fetchone()
                seat_row, staff_row = _choose_seat_and_staff(
                    conn,
                    date_str=str(existing["booking_date"]),
                    service_row=service,
                    start_min=int(existing["start_minute"]),
                    end_min=int(existing["end_minute"]),
                    scoped_blocks=scoped_blocks,
                    requested_seat_id=payload.seat_id if payload.seat_id is not None else existing["seat_id"],
                    requested_staff_id=payload.staff_id if payload.staff_id is not None else existing["staff_id"],
                    exclude_booking_id=booking_id,
                )
            else:
                seat_id_target = payload.seat_id if payload.seat_id is not None else existing["seat_id"]
                staff_id_target = payload.staff_id if payload.staff_id is not None else existing["staff_id"]
                seat_row = conn.execute("SELECT * FROM seats WHERE id = ?", (seat_id_target,)).fetchone()
                staff_row = conn.execute("SELECT * FROM staff WHERE id = ?", (staff_id_target,)).fetchone()
                if seat_row is None:
                    raise SeatNotFoundError("Seat not found.")
                if staff_row is None:
                    raise StaffNotFoundError("Staff member not found.")

            updates.extend(
                [
                    "seat_id = ?",
                    "seat_name_snapshot = ?",
                    "floor_snapshot = ?",
                    "staff_id = ?",
                    "staff_name_snapshot = ?",
                ]
            )
            params.extend(
                [
                    int(seat_row["id"]),
                    str(seat_row["name"]),
                    str(seat_row["floor"]),
                    int(staff_row["id"]),
                    str(staff_row["name"]),
                ]
            )

        if payload.manager_note is not None:
            updates.append("manager_note = ?")
            params.append(payload.manager_note)

        params.append(booking_id)
        try:
            conn.execute(f"UPDATE bookings SET {', '.join(updates)} WHERE id = ?", params)
        except sqlite3.IntegrityError as exc:
            raise SlotConflictError("Reassignment conflicts with another booking on that chair or specialist.") from exc

        row = _fetch_booking_joined(conn, "b.id = ?", (booking_id,))
    return _format_admin_booking(row, settings)


def get_admin_analytics(conn: sqlite3.Connection, settings: Settings) -> dict:
    """Owner business dashboard: today/monthly completed clients, revenue, zone & staff totals."""
    today_dt = get_local_today(settings.app_timezone)
    today_str = today_dt.isoformat()
    month_prefix = f"{today_dt.strftime('%Y-%m')}%"
    month_label = today_dt.strftime("%B %Y")

    summary_row = conn.execute(
        """
        SELECT
            SUM(CASE WHEN b.booking_date = ? AND b.status = 'completed' THEN 1 ELSE 0 END) AS today_completed,
            SUM(CASE WHEN b.booking_date = ? AND b.status = 'completed' THEN COALESCE(b.price_inr_snapshot, s.price_inr) ELSE 0 END) AS today_revenue,
            SUM(CASE WHEN b.booking_date LIKE ? AND b.status = 'completed' THEN 1 ELSE 0 END) AS monthly_completed,
            SUM(CASE WHEN b.booking_date LIKE ? AND b.status = 'completed' THEN COALESCE(b.price_inr_snapshot, s.price_inr) ELSE 0 END) AS monthly_revenue,
            SUM(CASE WHEN b.booking_date = ? AND b.status IN ('pending', 'confirmed') THEN 1 ELSE 0 END) AS today_active,
            SUM(CASE WHEN b.booking_date = ? AND b.status = 'pending' THEN 1 ELSE 0 END) AS today_pending
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        """,
        (today_str, today_str, month_prefix, month_prefix, today_str, today_str),
    ).fetchone()

    pending_leaves = int(
        conn.execute("SELECT COUNT(*) AS cnt FROM leave_requests WHERE status = 'pending'").fetchone()["cnt"]
    )

    zone_rows = conn.execute(
        """
        SELECT
            s.seat_zone,
            COUNT(*) AS completed_count,
            SUM(COALESCE(b.price_inr_snapshot, s.price_inr)) AS revenue_inr
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        WHERE b.booking_date LIKE ? AND b.status = 'completed'
        GROUP BY s.seat_zone
        """,
        (month_prefix,),
    ).fetchall()
    zone_map = {
        str(r["seat_zone"]): (int(r["completed_count"] or 0), int(r["revenue_inr"] or 0))
        for r in zone_rows
    }
    zone_breakdown = [
        {
            "seat_zone": zone_key,
            "label": ZONE_LABELS[zone_key],
            "completed_count": zone_map.get(zone_key, (0, 0))[0],
            "revenue_inr": zone_map.get(zone_key, (0, 0))[1],
        }
        for zone_key in ("quick", "tattoo", "lounge")
    ]

    staff_rows = conn.execute(
        """
        SELECT
            st.id AS staff_id,
            st.name AS staff_name,
            SUM(CASE WHEN b.booking_date LIKE ? AND b.status = 'completed' THEN 1 ELSE 0 END) AS completed_count,
            SUM(CASE WHEN b.booking_date LIKE ? AND b.status = 'completed' THEN COALESCE(b.price_inr_snapshot, s.price_inr) ELSE 0 END) AS revenue_inr
        FROM staff st
        LEFT JOIN bookings b ON b.staff_id = st.id
        LEFT JOIN services s ON s.id = b.service_id
        WHERE st.is_active = 1
        GROUP BY st.id, st.name
        ORDER BY revenue_inr DESC, completed_count DESC, st.id ASC
        """,
        (month_prefix, month_prefix),
    ).fetchall()
    staff_performance = [
        {
            "staff_id": int(r["staff_id"]),
            "staff_name": str(r["staff_name"]),
            "completed_count": int(r["completed_count"] or 0),
            "revenue_inr": int(r["revenue_inr"] or 0),
        }
        for r in staff_rows
    ]

    return {
        "timezone": settings.app_timezone,
        "today": today_str,
        "month_label": month_label,
        "today_completed_clients": int(summary_row["today_completed"] or 0),
        "today_revenue_inr": int(summary_row["today_revenue"] or 0),
        "monthly_completed_clients": int(summary_row["monthly_completed"] or 0),
        "monthly_revenue_inr": int(summary_row["monthly_revenue"] or 0),
        "today_active_bookings": int(summary_row["today_active"] or 0),
        "today_pending_bookings": int(summary_row["today_pending"] or 0),
        "pending_leave_requests": pending_leaves,
        "zone_breakdown": zone_breakdown,
        "staff_performance": staff_performance,
    }


def trigger_demo_reset(conn: sqlite3.Connection, settings: Settings) -> str:
    with immediate_transaction(conn):
        return reset_demo_bookings_in_tx(conn, settings)
