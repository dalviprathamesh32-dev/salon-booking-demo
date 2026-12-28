"""Login-protected admin API routes: bookings, services CRUD, blocks, weekly off, demo reset."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.auth import (
    SESSION_COOKIE_NAME,
    create_session_token,
    require_admin,
    verify_admin_credentials,
)
from app.db import connect_db, ensure_demo_reset_if_due
from app.limiter import limiter
from app.schemas import (
    AdminAvailabilityResponse,
    AdminBookingsResponse,
    AdminLoginRequest,
    BlockWindowCreate,
    BlockWindowOut,
    BookingAdminOut,
    BookingStatus,
    BookingStatusUpdate,
    ServiceAdminOut,
    ServiceCreate,
    ServiceUpdate,
    WeeklyOffDayOut,
    WeeklyOffUpdate,
)
from app.services.booking_service import (
    BookingDomainError,
    create_block,
    create_service,
    delete_block,
    get_weekly_off,
    list_admin_bookings,
    list_all_services,
    list_blocks,
    trigger_demo_reset,
    update_booking_status,
    update_service,
    update_weekly_off,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])

_configured_login_limit = "5/minute"


def configure_login_rate_limit(value: str) -> None:
    global _configured_login_limit
    _configured_login_limit = value


def _active_login_limit() -> str:
    return _configured_login_limit


@router.post("/login")
@limiter.limit(_active_login_limit)
def admin_login(request: Request, response: Response, payload: AdminLoginRequest) -> dict:
    settings = request.app.state.settings
    if not verify_admin_credentials(settings, payload.username, payload.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    token = create_session_token(settings, settings.admin_username)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=settings.session_ttl_seconds,
        path="/",
    )
    return {"status": "ok", "username": settings.admin_username, "demo_mode": settings.demo_mode}


@router.post("/logout")
def admin_logout(request: Request, response: Response) -> dict:
    settings = request.app.state.settings
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return {"status": "ok"}


@router.get("/me")
def admin_me(request: Request, username: str = Depends(require_admin)) -> dict:
    settings = request.app.state.settings
    return {"authenticated": True, "username": username, "demo_mode": settings.demo_mode}


@router.get("/bookings", response_model=AdminBookingsResponse)
def get_admin_bookings(
    request: Request,
    status_filter: BookingStatus | None = Query(default=None, alias="status"),
    booking_date: date | None = Query(default=None),
    _: str = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_admin_bookings(
            conn,
            settings,
            status_filter=status_filter,
            booking_date_filter=booking_date.isoformat() if booking_date else None,
        )
    finally:
        conn.close()


@router.patch("/bookings/{booking_id}/status", response_model=BookingAdminOut)
def patch_booking_status(
    request: Request,
    booking_id: int,
    payload: BookingStatusUpdate,
    _: str = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return update_booking_status(conn, settings, booking_id, payload.status)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.get("/services", response_model=list[ServiceAdminOut])
def get_admin_services(request: Request, _: str = Depends(require_admin)) -> list[dict]:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_all_services(conn)
    finally:
        conn.close()


@router.post("/services", response_model=ServiceAdminOut, status_code=status.HTTP_201_CREATED)
def post_admin_service(
    request: Request,
    payload: ServiceCreate,
    _: str = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return create_service(conn, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.patch("/services/{service_id}", response_model=ServiceAdminOut)
def patch_admin_service(
    request: Request,
    service_id: int,
    payload: ServiceUpdate,
    _: str = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return update_service(conn, service_id, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.get("/availability", response_model=AdminAvailabilityResponse)
def get_admin_availability(request: Request, _: str = Depends(require_admin)) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return {
            "demo_mode": settings.demo_mode,
            "weekly_off": get_weekly_off(conn),
            "blocks": list_blocks(conn, settings),
        }
    finally:
        conn.close()


@router.post("/blocks", response_model=BlockWindowOut, status_code=status.HTTP_201_CREATED)
def post_admin_block(
    request: Request,
    payload: BlockWindowCreate,
    _: str = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return create_block(conn, settings, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.delete("/blocks/{block_id}")
def delete_admin_block(
    request: Request,
    block_id: int,
    _: str = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        delete_block(conn, block_id)
        return {"status": "ok"}
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.put("/weekly-off", response_model=list[WeeklyOffDayOut])
def put_admin_weekly_off(
    request: Request,
    payload: WeeklyOffUpdate,
    _: str = Depends(require_admin),
) -> list[dict]:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return update_weekly_off(conn, payload.closed_weekdays)
    finally:
        conn.close()


@router.post("/reset-demo")
def post_reset_demo(request: Request, _: str = Depends(require_admin)) -> dict:
    settings = request.app.state.settings
    if not settings.demo_mode:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo reset is disabled outside demo mode.",
        )
    conn = connect_db(settings)
    try:
        reset_at = trigger_demo_reset(conn, settings)
        return {"status": "ok", "last_reset_at": reset_at}
    finally:
        conn.close()
