"""Public API routes: health, services, seats, staff, 3D floor availability, slots, and bookings."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.db import connect_db, ensure_demo_reset_if_due
from app.limiter import limiter
from app.schemas import (
    BookingCreate,
    BookingCreateResponse,
    BookingLookupRequest,
    BookingSelfCancelRequest,
    BookingTrackOut,
    FloorAvailabilityResponse,
    SeatPublicOut,
    ServiceOut,
    SlotsResponse,
    StaffPublicOut,
)
from app.services.booking_service import (
    BookingDomainError,
    cancel_booking_by_customer,
    create_booking,
    get_booking_by_token,
    get_floor_availability,
    get_slots_for_date,
    list_active_seats,
    list_active_services,
    list_public_staff,
    lookup_booking_by_phone,
)

router = APIRouter(prefix="/api", tags=["public"])


@router.get("/health")
def health_check(request: Request) -> dict:
    settings = request.app.state.settings
    return {
        "status": "ok",
        "app_name": settings.app_name,
        "demo_mode": settings.demo_mode,
        "timezone": settings.app_timezone,
    }


@router.get("/services", response_model=list[ServiceOut])
def get_services(request: Request) -> list[dict]:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_active_services(conn)
    finally:
        conn.close()


@router.get("/seats", response_model=list[SeatPublicOut])
def get_seats(request: Request) -> list[dict]:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_active_seats(conn)
    finally:
        conn.close()


@router.get("/staff", response_model=list[StaffPublicOut])
def get_staff(request: Request) -> list[dict]:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_public_staff(conn)
    finally:
        conn.close()


@router.get("/slots", response_model=SlotsResponse)
def get_slots(
    request: Request,
    booking_date: date = Query(..., description="Date in YYYY-MM-DD format"),
    service_id: int | None = Query(default=None, gt=0),
    seat_id: int | None = Query(default=None, gt=0),
    staff_id: int | None = Query(default=None, gt=0),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return get_slots_for_date(
            conn,
            settings,
            booking_date,
            service_id=service_id,
            seat_id=seat_id,
            staff_id=staff_id,
        )
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.get("/floor-availability", response_model=FloorAvailabilityResponse)
def get_floor_map_availability(
    request: Request,
    booking_date: date = Query(...),
    slot_time: str = Query(..., min_length=5, max_length=5),
    service_id: int = Query(..., gt=0),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return get_floor_availability(conn, settings, booking_date, slot_time, service_id)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        conn.close()


@router.post("/bookings", response_model=BookingCreateResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(lambda: _active_limit_placeholder())
def post_booking(request: Request, payload: BookingCreate) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return create_booking(conn, settings, payload, base_url=str(request.base_url))
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.get("/bookings/track", response_model=BookingTrackOut)
@limiter.limit(lambda: _active_track_limit())
def track_booking(
    request: Request,
    ref: str = Query(..., min_length=4, max_length=24),
    token: str = Query(..., min_length=16, max_length=128),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return get_booking_by_token(conn, settings, ref, token)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.post("/bookings/lookup", response_model=BookingTrackOut)
@limiter.limit(lambda: _active_track_limit())
def lookup_booking(request: Request, payload: BookingLookupRequest) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return lookup_booking_by_phone(conn, settings, payload.reference_code, payload.customer_phone)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.post("/bookings/cancel", response_model=BookingTrackOut)
@limiter.limit(lambda: _active_track_limit())
def customer_cancel_booking(request: Request, payload: BookingSelfCancelRequest) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return cancel_booking_by_customer(
            conn,
            settings,
            reference_code=payload.reference_code,
            token=payload.token,
            customer_phone=payload.customer_phone,
        )
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


def _active_limit_placeholder() -> str:
    return _configured_booking_limit


def _active_track_limit() -> str:
    return _configured_track_limit


_configured_booking_limit = "5/minute"
_configured_track_limit = "20/minute"


def configure_booking_rate_limit(value: str) -> None:
    global _configured_booking_limit
    _configured_booking_limit = value


def configure_track_rate_limit(value: str) -> None:
    global _configured_track_limit
    _configured_track_limit = value
