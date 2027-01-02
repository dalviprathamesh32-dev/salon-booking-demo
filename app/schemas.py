"""Pydantic V2 request and response validation schemas for v3 multi-floor salon & RBAC."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

BookingStatus = Literal["pending", "confirmed", "completed", "cancelled"]
SeatZone = Literal["quick", "tattoo", "lounge"]
UserRole = Literal["admin", "manager", "staff"]
BlockScope = Literal["salon", "seat", "staff"]
LeaveStatus = Literal["pending", "approved", "rejected"]
SlotReason = Literal[
    "available",
    "booked",
    "past",
    "too_late",
    "blocked",
    "weekly_off",
    "staff_unavailable",
    "no_qualified_staff",
    "wrong_zone",
]
SeatMapStatus = Literal["available", "booked", "blocked", "weekly_off", "past", "too_late", "wrong_zone", "no_staff"]

_TIME_RE = re.compile(r"^\d{2}:\d{2}$")
_PHONE_ALLOWED_RE = re.compile(r"^[\d\s+\-()]+$")
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _normalize_phone(value: str) -> str:
    if not _PHONE_ALLOWED_RE.match(value):
        raise ValueError("Phone number can contain only digits, spaces, +, -, or brackets.")
    digits = re.sub(r"\D+", "", value)
    if len(digits) < 10 or len(digits) > 15:
        raise ValueError("Phone number must contain 10 to 15 digits.")
    return digits


def _validate_hhmm(value: str, label: str = "Time") -> str:
    if not _TIME_RE.match(value):
        raise ValueError(f"{label} must be in HH:MM format.")
    hrs, mins = int(value[:2]), int(value[3:])
    if hrs > 23 or mins > 59:
        raise ValueError(f"{label} is out of range.")
    return value


class ServiceOut(BaseModel):
    id: int
    name: str
    category: str
    seat_zone: SeatZone
    duration_min: int
    price_inr: int
    description: str


class SeatPublicOut(BaseModel):
    id: int
    name: str
    floor: str
    floor_number: int
    seat_zone: SeatZone
    zone_label: str
    spot_label: str
    layout_x: int
    layout_y: int
    sort_order: int


class StaffServiceRef(BaseModel):
    id: int
    name: str
    seat_zone: SeatZone


class StaffPublicOut(BaseModel):
    id: int
    name: str
    role_title: str
    specialty_tag: str
    experience_years: int
    bio: str
    accent_color: str
    home_floor: int
    service_ids: list[int]
    services: list[StaffServiceRef]


class SlotOut(BaseModel):
    time: str
    label: str
    available: bool
    reason: SlotReason
    available_seat_count: int = 0
    available_staff_count: int = 0


class SlotsResponse(BaseModel):
    booking_date: date
    timezone: str
    service_id: int | None = None
    seat_zone: SeatZone | None = None
    duration_min: int
    closed_reason: str | None = None
    slots: list[SlotOut]


class SeatAvailabilityOut(BaseModel):
    id: int
    name: str
    floor: str
    floor_number: int
    seat_zone: SeatZone
    zone_label: str
    spot_label: str
    layout_x: int
    layout_y: int
    status: SeatMapStatus
    message: str


class FloorAvailabilityResponse(BaseModel):
    booking_date: date
    slot_time: str
    service_id: int
    service_zone: SeatZone
    seats: list[SeatAvailabilityOut]
    available_staff_ids: list[int]


class BookingCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    service_id: int = Field(gt=0)
    seat_id: int | None = Field(default=None, gt=0)
    staff_id: int | None = Field(default=None, gt=0)
    customer_name: str = Field(min_length=2, max_length=80)
    customer_phone: str = Field(min_length=10, max_length=20)
    booking_date: date
    slot_time: str = Field(min_length=5, max_length=5)
    notes: str = Field(default="", max_length=250)

    @field_validator("customer_name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        collapsed = " ".join(value.split())
        if len(collapsed) < 2:
            raise ValueError("Please enter a valid name (at least 2 characters).")
        return collapsed

    @field_validator("customer_phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return _normalize_phone(value)

    @field_validator("slot_time")
    @classmethod
    def validate_slot_time(cls, value: str) -> str:
        return _validate_hhmm(value, "Slot time")


class BookingCreateResponse(BaseModel):
    reference_code: str
    service_name: str
    seat_zone: SeatZone
    price_inr: int
    duration_min: int
    seat_id: int
    seat_name: str
    floor: str
    staff_id: int
    staff_name: str
    booking_date: str
    slot_time: str
    slot_label: str
    end_label: str
    customer_name: str
    status: BookingStatus
    track_token: str
    track_url: str
    whatsapp_url: str
    whatsapp_note: str
    demo_mode: bool


class BookingTrackOut(BaseModel):
    reference_code: str
    service_name: str
    price_inr: int
    duration_min: int
    seat_name: str
    floor: str
    staff_name: str
    booking_date: str
    slot_time: str
    slot_label: str
    end_label: str
    customer_name: str
    customer_phone_masked: str
    notes: str
    status: BookingStatus
    can_cancel: bool
    google_review_url: str | None = None
    updated_at: str
    timezone: str
    demo_mode: bool


class BookingLookupRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    reference_code: str = Field(min_length=4, max_length=24)
    customer_phone: str = Field(min_length=10, max_length=20)

    @field_validator("reference_code")
    @classmethod
    def normalize_ref(cls, value: str) -> str:
        return value.upper().strip()

    @field_validator("customer_phone")
    @classmethod
    def validate_lookup_phone(cls, value: str) -> str:
        return _normalize_phone(value)


class BookingSelfCancelRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    reference_code: str = Field(min_length=4, max_length=24)
    token: str | None = Field(default=None, max_length=128)
    customer_phone: str | None = Field(default=None, max_length=20)

    @field_validator("reference_code")
    @classmethod
    def normalize_ref(cls, value: str) -> str:
        return value.upper().strip()

    @field_validator("customer_phone")
    @classmethod
    def validate_cancel_phone(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        return _normalize_phone(value)


class BookingAdminOut(BaseModel):
    id: int
    reference_code: str
    service_id: int
    service_name: str
    seat_zone: SeatZone
    price_inr: int
    duration_min: int
    seat_id: int | None
    seat_name: str
    floor: str
    staff_id: int | None
    staff_name: str
    customer_name: str
    customer_phone: str
    booking_date: str
    slot_time: str
    slot_label: str
    end_label: str
    notes: str
    manager_note: str
    status: BookingStatus
    call_url: str
    whatsapp_url: str
    cancel_whatsapp_url: str
    review_whatsapp_url: str
    created_at: str
    updated_at: str


class AdminBookingsSummary(BaseModel):
    total_today: int
    pending: int
    confirmed: int
    completed: int
    cancelled: int
    pending_leave_requests: int = 0


class AdminBookingsResponse(BaseModel):
    demo_mode: bool
    timezone: str
    today: str
    last_reset_at: str | None
    next_reset_at: str | None
    summary: AdminBookingsSummary
    bookings: list[BookingAdminOut]


class BookingStatusUpdate(BaseModel):
    status: BookingStatus


class BookingAssignUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    seat_id: int | None = Field(default=None, gt=0)
    staff_id: int | None = Field(default=None, gt=0)
    manager_note: str | None = Field(default=None, max_length=300)


class AdminLoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class CurrentUserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: UserRole
    staff_id: int | None
    permissions: dict[str, bool]
    demo_mode: bool
    max_seats: int


class ServiceAdminOut(BaseModel):
    id: int
    name: str
    category: str
    seat_zone: SeatZone
    duration_min: int
    price_inr: int
    description: str
    is_active: bool


class ServiceCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=80)
    category: str = Field(min_length=2, max_length=40)
    seat_zone: SeatZone = "quick"
    duration_min: int = Field(ge=15, le=240)
    price_inr: int = Field(ge=0, le=500000)
    description: str = Field(default="", max_length=250)

    @field_validator("duration_min")
    @classmethod
    def validate_duration_step(cls, value: int) -> int:
        if value % 15 != 0:
            raise ValueError("Duration must be a multiple of 15 minutes.")
        return value


class ServiceUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=2, max_length=80)
    category: str | None = Field(default=None, min_length=2, max_length=40)
    seat_zone: SeatZone | None = None
    duration_min: int | None = Field(default=None, ge=15, le=240)
    price_inr: int | None = Field(default=None, ge=0, le=500000)
    description: str | None = Field(default=None, max_length=250)
    is_active: bool | None = None

    @field_validator("duration_min")
    @classmethod
    def validate_duration_step(cls, value: int | None) -> int | None:
        if value is not None and value % 15 != 0:
            raise ValueError("Duration must be a multiple of 15 minutes.")
        return value


class SeatAdminOut(BaseModel):
    id: int
    name: str
    floor: str
    floor_number: int
    seat_zone: SeatZone
    zone_label: str
    spot_label: str
    layout_x: int
    layout_y: int
    is_active: bool
    sort_order: int


class SeatsListAdminResponse(BaseModel):
    max_seats: int
    total_count: int
    active_count: int
    seats: list[SeatAdminOut]


class SeatCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=40)
    floor_number: int = Field(ge=1, le=2)
    seat_zone: SeatZone = "quick"
    zone_label: str = Field(default="Styling Station", min_length=2, max_length=50)
    spot_label: str = Field(default="Main Area", min_length=2, max_length=80)
    layout_x: int = Field(default=50, ge=8, le=92)
    layout_y: int = Field(default=50, ge=12, le=88)


class SeatUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=2, max_length=40)
    floor_number: int | None = Field(default=None, ge=1, le=2)
    seat_zone: SeatZone | None = None
    zone_label: str | None = Field(default=None, min_length=2, max_length=50)
    spot_label: str | None = Field(default=None, min_length=2, max_length=80)
    layout_x: int | None = Field(default=None, ge=8, le=92)
    layout_y: int | None = Field(default=None, ge=12, le=88)
    is_active: bool | None = None


class StaffAdminOut(BaseModel):
    id: int
    name: str
    role_title: str
    specialty_tag: str
    experience_years: int
    bio: str
    accent_color: str
    home_floor: int
    is_active: bool
    service_ids: list[int]


class StaffCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=60)
    role_title: str = Field(min_length=2, max_length=60)
    specialty_tag: str = Field(default="Multi-Service", max_length=50)
    experience_years: int = Field(default=2, ge=0, le=50)
    bio: str = Field(default="", max_length=250)
    accent_color: str = Field(default="#9c3d22")
    home_floor: int = Field(default=1, ge=1, le=2)
    service_ids: list[int] = Field(default_factory=list)

    @field_validator("accent_color")
    @classmethod
    def validate_color(cls, value: str) -> str:
        return value if _HEX_COLOR_RE.match(value) else "#9c3d22"


class StaffUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=2, max_length=60)
    role_title: str | None = Field(default=None, min_length=2, max_length=60)
    specialty_tag: str | None = Field(default=None, max_length=50)
    experience_years: int | None = Field(default=None, ge=0, le=50)
    bio: str | None = Field(default=None, max_length=250)
    accent_color: str | None = None
    home_floor: int | None = Field(default=None, ge=1, le=2)
    is_active: bool | None = None
    service_ids: list[int] | None = None

    @field_validator("accent_color")
    @classmethod
    def validate_color(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value if _HEX_COLOR_RE.match(value) else "#9c3d22"


class UserAdminOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: UserRole
    staff_id: int | None
    staff_name: str | None
    is_active: bool
    permissions: dict[str, bool]
    created_at: str


class UserCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(min_length=2, max_length=80)
    role: UserRole
    staff_id: int | None = Field(default=None, gt=0)
    permissions: dict[str, bool] = Field(default_factory=dict)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        lower = value.lower()
        if not _USERNAME_RE.match(lower):
            raise ValueError("Username must be 3–32 chars (letters, digits, ., _, -).")
        return lower

    @model_validator(mode="after")
    def validate_staff_link(self) -> "UserCreate":
        if self.role == "staff" and self.staff_id is None:
            raise ValueError("Staff accounts must be linked to a staff member.")
        return self


class UserUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    display_name: str | None = Field(default=None, min_length=2, max_length=80)
    password: str | None = Field(default=None, min_length=6, max_length=128)
    staff_id: int | None = Field(default=None, gt=0)
    is_active: bool | None = None
    permissions: dict[str, bool] | None = None


class BlockWindowCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    block_date: date
    is_full_day: bool = False
    scope_type: BlockScope = "salon"
    seat_id: int | None = Field(default=None, gt=0)
    staff_id: int | None = Field(default=None, gt=0)
    start_time: str | None = Field(default=None, min_length=5, max_length=5)
    end_time: str | None = Field(default=None, min_length=5, max_length=5)
    reason: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def validate_window(self) -> "BlockWindowCreate":
        if self.scope_type == "seat" and self.seat_id is None:
            raise ValueError("Select a chair/seat when blocking a seat.")
        if self.scope_type == "staff" and self.staff_id is None:
            raise ValueError("Select a staff member when blocking a staff schedule.")
        if self.scope_type == "salon":
            self.seat_id = None
            self.staff_id = None
        elif self.scope_type == "seat":
            self.staff_id = None
        else:
            self.seat_id = None

        if self.is_full_day:
            self.start_time = None
            self.end_time = None
            return self
        if not self.start_time or not self.end_time:
            raise ValueError("Start time and end time are required for partial slot blocks.")
        _validate_hhmm(self.start_time, "Start time")
        _validate_hhmm(self.end_time, "End time")
        sh, sm = int(self.start_time[:2]), int(self.start_time[3:])
        eh, em = int(self.end_time[:2]), int(self.end_time[3:])
        if (sh * 60 + sm) >= (eh * 60 + em):
            raise ValueError("End time must be after start time.")
        return self


class BlockWindowOut(BaseModel):
    id: int
    block_date: str
    is_full_day: bool
    scope_type: BlockScope
    seat_id: int | None
    seat_name: str | None
    staff_id: int | None
    staff_name: str | None
    start_time: str | None
    end_time: str | None
    label: str
    reason: str
    created_at: str
    overlapping_bookings: int = 0


class WeeklyOffDayOut(BaseModel):
    weekday: int
    name: str
    is_closed: bool


class WeeklyOffUpdate(BaseModel):
    closed_weekdays: list[int] = Field(default_factory=list)

    @field_validator("closed_weekdays")
    @classmethod
    def validate_weekdays(cls, values: list[int]) -> list[int]:
        deduped = sorted(set(values))
        for day in deduped:
            if day < 0 or day > 6:
                raise ValueError("Weekday must be between 0 (Monday) and 6 (Sunday).")
        return deduped


class AdminAvailabilityResponse(BaseModel):
    demo_mode: bool
    weekly_off: list[WeeklyOffDayOut]
    blocks: list[BlockWindowOut]


class ZoneRevenueOut(BaseModel):
    seat_zone: SeatZone
    label: str
    completed_count: int
    revenue_inr: int


class StaffPerformanceOut(BaseModel):
    staff_id: int
    staff_name: str
    completed_count: int
    revenue_inr: int


class AdminAnalyticsResponse(BaseModel):
    timezone: str
    today: str
    month_label: str
    today_completed_clients: int
    today_revenue_inr: int
    monthly_completed_clients: int
    monthly_revenue_inr: int
    today_active_bookings: int
    today_pending_bookings: int
    pending_leave_requests: int
    zone_breakdown: list[ZoneRevenueOut]
    staff_performance: list[StaffPerformanceOut]


class LeaveRequestCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    staff_id: int | None = Field(default=None, gt=0)
    leave_date: date
    is_full_day: bool = True
    start_time: str | None = Field(default=None, min_length=5, max_length=5)
    end_time: str | None = Field(default=None, min_length=5, max_length=5)
    reason: str = Field(min_length=2, max_length=200)

    @model_validator(mode="after")
    def validate_leave_window(self) -> "LeaveRequestCreate":
        if self.is_full_day:
            self.start_time = None
            self.end_time = None
            return self
        if not self.start_time or not self.end_time:
            raise ValueError("Start and end time are required for partial-day leave.")
        _validate_hhmm(self.start_time, "Start time")
        _validate_hhmm(self.end_time, "End time")
        sh, sm = int(self.start_time[:2]), int(self.start_time[3:])
        eh, em = int(self.end_time[:2]), int(self.end_time[3:])
        if (sh * 60 + sm) >= (eh * 60 + em):
            raise ValueError("End time must be after start time.")
        return self


class LeaveRequestReview(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    status: Literal["approved", "rejected"]
    manager_response: str = Field(default="", max_length=200)


class LeaveRequestOut(BaseModel):
    id: int
    staff_id: int
    staff_name: str
    leave_date: str
    is_full_day: bool
    start_time: str | None
    end_time: str | None
    label: str
    reason: str
    status: LeaveStatus
    manager_response: str
    created_block_id: int | None
    overlapping_bookings: int = 0
    created_at: str
    updated_at: str
