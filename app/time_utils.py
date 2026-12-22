"""Timezone helpers ensuring Asia/Kolkata accuracy regardless of server UTC clock."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo


def get_utc_now() -> datetime:
    """Return timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def get_local_now(tz_name: str) -> datetime:
    """Return timezone-aware current datetime in configured timezone (e.g. Asia/Kolkata)."""
    return datetime.now(ZoneInfo(tz_name))


def get_local_today(tz_name: str) -> date:
    """Return today's calendar date in configured timezone."""
    return get_local_now(tz_name).date()


def minutes_to_hhmm(minutes: int) -> str:
    """Convert minutes since midnight (e.g. 630) to 'HH:MM' ('10:30')."""
    hrs, mins = divmod(minutes, 60)
    return f"{hrs:02d}:{mins:02d}"


def hhmm_to_minutes(value: str) -> int:
    """Convert strict 'HH:MM' string to minutes since midnight."""
    parts = value.split(":")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        raise ValueError(f"Invalid time format: {value!r}")
    hrs, mins = int(parts[0]), int(parts[1])
    if hrs < 0 or hrs > 23 or mins < 0 or mins > 59:
        raise ValueError(f"Time out of range: {value!r}")
    return hrs * 60 + mins


def format_12h(minutes: int) -> str:
    """Convert minutes since midnight to human-friendly 12-hour format ('10:30 AM')."""
    hrs, mins = divmod(minutes, 60)
    suffix = "AM" if hrs < 12 else "PM"
    display_h = hrs % 12
    if display_h == 0:
        display_h = 12
    return f"{display_h}:{mins:02d} {suffix}"


def is_slot_in_past(booking_date: date, start_minute: int, tz_name: str, now_local: datetime | None = None) -> bool:
    """Return True if the slot start datetime is at or before current time in tz_name."""
    tz = ZoneInfo(tz_name)
    current = now_local.astimezone(tz) if now_local is not None else get_local_now(tz_name)
    hrs, mins = divmod(start_minute, 60)
    slot_dt = datetime.combine(booking_date, time(hour=hrs, minute=mins), tzinfo=tz)
    return slot_dt <= current


def utc_iso(dt: datetime | None = None) -> str:
    """Serialize UTC datetime to ISO-8601 string."""
    target = dt.astimezone(timezone.utc) if dt is not None else get_utc_now()
    return target.isoformat()


def parse_utc_iso(value: str) -> datetime:
    """Parse ISO-8601 timestamp string back to timezone-aware UTC datetime."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
