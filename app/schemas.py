"""Pydantic V2 request and response validation schemas."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

BookingStatus = Literal["pending", "confirmed", "completed", "cancelled"]
SlotReason = Literal["available", "booked", "past", "too_late"]

_TIME_RE = re.compile(r"^\d{2}:\d{2}$")
_PHONE_ALLOWED_RE = re.compile(r"^[\d\s+\-()]+$")


class ServiceOut(BaseModel):
    id: int
    name: str
    category: str
    duration_min: int
    price_inr: int
    description: str


class SlotOut(BaseModel):
    time: str
    label: str
    available: bool
    reason: SlotReason


class SlotsResponse(BaseModel):
    booking_date: date
    timezone: str
    service_id: int | None = None
    duration_min: int
    slots: list[SlotOut]


class BookingCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    service_id: int = Field(gt=0)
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
        if not _PHONE_ALLOWED_RE.match(value):
            raise ValueError("Phone number can contain only digits, spaces, +, -, or brackets.")
        digits = re.sub(r"\D+", "", value)
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError("Phone number must contain 10 to 15 digits.")
        return digits

    @field_validator("slot_time")
    @classmethod
    def validate_slot_time(cls, value: str) -> str:
        if not _TIME_RE.match(value):
            raise ValueError("Slot time must be in HH:MM format.")
        hrs, mins = int(value[:2]), int(value[3:])
        if hrs > 23 or mins > 59:
            raise ValueError("Slot time is out of range.")
        return value


class BookingCreateResponse(BaseModel):
    reference_code: str
    service_name: str
    price_inr: int
    duration_min: int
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
    booking_date: str
    slot_time: str
    slot_label: str
    end_label: str
    customer_name: str
    customer_phone_masked: str
    notes: str
    status: BookingStatus
    can_cancel: bool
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
        if not _PHONE_ALLOWED_RE.match(value):
            raise ValueError("Phone number can contain only digits, spaces, +, -, or brackets.")
        digits = re.sub(r"\D+", "", value)
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError("Phone number must contain 10 to 15 digits.")
        return digits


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
        if not _PHONE_ALLOWED_RE.match(value):
            raise ValueError("Phone number can contain only digits, spaces, +, -, or brackets.")
        digits = re.sub(r"\D+", "", value)
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError("Phone number must contain 10 to 15 digits.")
        return digits


class BookingAdminOut(BaseModel):
    id: int
    reference_code: str
    service_id: int
    service_name: str
    price_inr: int
    duration_min: int
    customer_name: str
    customer_phone: str
    booking_date: str
    slot_time: str
    slot_label: str
    end_label: str
    notes: str
    status: BookingStatus
    created_at: str
    updated_at: str


class AdminBookingsSummary(BaseModel):
    total_today: int
    pending: int
    confirmed: int
    completed: int
    cancelled: int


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


class AdminLoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
