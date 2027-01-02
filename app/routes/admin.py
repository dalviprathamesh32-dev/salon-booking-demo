"""RBAC-protected Team Portal API routes (Admin, Manager, Staff)."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.auth import (
    SESSION_COOKIE_NAME,
    authenticate_user,
    create_session_token,
    has_permission,
    require_admin,
    require_auth,
    require_permission,
    require_roles,
)
from app.db import connect_db, ensure_demo_reset_if_due
from app.limiter import limiter
from app.schemas import (
    AdminAnalyticsResponse,
    AdminAvailabilityResponse,
    AdminBookingsResponse,
    AdminLoginRequest,
    BlockWindowCreate,
    BlockWindowOut,
    BookingAdminOut,
    BookingAssignUpdate,
    BookingStatus,
    BookingStatusUpdate,
    CurrentUserOut,
    LeaveRequestCreate,
    LeaveRequestOut,
    LeaveRequestReview,
    SeatAdminOut,
    SeatCreate,
    SeatsListAdminResponse,
    SeatUpdate,
    ServiceAdminOut,
    ServiceCreate,
    ServiceUpdate,
    StaffAdminOut,
    StaffCreate,
    StaffUpdate,
    UserAdminOut,
    UserCreate,
    UserUpdate,
    WeeklyOffDayOut,
    WeeklyOffUpdate,
)
from app.services.booking_service import (
    BookingDomainError,
    create_block,
    create_leave_request,
    create_seat,
    create_service,
    create_staff,
    create_user_admin,
    delete_block,
    get_admin_analytics,
    get_weekly_off,
    list_admin_bookings,
    list_all_seats_admin,
    list_all_services,
    list_all_staff_admin,
    list_blocks,
    list_leave_requests,
    list_users_admin,
    review_leave_request,
    trigger_demo_reset,
    update_booking_assignment,
    update_booking_status,
    update_seat,
    update_service,
    update_staff,
    update_user_admin,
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
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        user = authenticate_user(conn, payload.username, payload.password)
    finally:
        conn.close()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    token = create_session_token(
        settings,
        user_id=int(user["id"]),
        username=str(user["username"]),
        role=str(user["role"]),
        token_version=int(user["token_version"]),
    )
    # Browser session cookie only (no max_age) — forces fresh login on browser/tab restart
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return {
        "status": "ok",
        "username": user["username"],
        "display_name": user["display_name"],
        "role": user["role"],
        "staff_id": user["staff_id"],
        "permissions": user["permissions"],
        "demo_mode": settings.demo_mode,
        "max_seats": settings.max_seats,
    }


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


@router.get("/me", response_model=CurrentUserOut)
def admin_me(request: Request, user: dict[str, Any] = Depends(require_auth)) -> dict:
    settings = request.app.state.settings
    return {
        "id": int(user["id"]),
        "username": str(user["username"]),
        "display_name": str(user["display_name"]),
        "role": str(user["role"]),
        "staff_id": user["staff_id"],
        "permissions": user["permissions"],
        "demo_mode": settings.demo_mode,
        "max_seats": settings.max_seats,
    }


@router.get("/analytics", response_model=AdminAnalyticsResponse)
def get_owner_analytics(
    request: Request,
    _: dict[str, Any] = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return get_admin_analytics(conn, settings)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Bookings (Role-Scoped)
# ---------------------------------------------------------------------------
@router.get("/bookings", response_model=AdminBookingsResponse)
def get_admin_bookings(
    request: Request,
    status_filter: BookingStatus | None = Query(default=None, alias="status"),
    booking_date: date | None = Query(default=None),
    seat_id: int | None = Query(default=None, gt=0),
    staff_id: int | None = Query(default=None, gt=0),
    floor_number: int | None = Query(default=None, ge=1, le=2),
    user: dict[str, Any] = Depends(require_auth),
) -> dict:
    settings = request.app.state.settings
    effective_staff_id = int(user["staff_id"] or -1) if user["role"] == "staff" else staff_id
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_admin_bookings(
            conn,
            settings,
            status_filter=status_filter,
            booking_date_filter=booking_date.isoformat() if booking_date else None,
            seat_id_filter=seat_id,
            staff_id_filter=effective_staff_id,
            floor_number_filter=floor_number,
        )
    finally:
        conn.close()


@router.patch("/bookings/{booking_id}/status", response_model=BookingAdminOut)
def patch_booking_status(
    request: Request,
    booking_id: int,
    payload: BookingStatusUpdate,
    user: dict[str, Any] = Depends(require_auth),
) -> dict:
    settings = request.app.state.settings
    only_staff_id: int | None = None

    if user["role"] == "staff":
        require_permission(user, "can_complete_own_booking", "Permission to mark bookings completed has been revoked.")
        if payload.status != "completed":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Staff can only mark their own confirmed bookings as completed.",
            )
        only_staff_id = int(user["staff_id"] or -1)
    elif user["role"] == "manager" and payload.status == "cancelled":
        require_permission(user, "can_cancel_bookings", "Permission to cancel bookings has been revoked.")

    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        if user["role"] == "staff":
            row = conn.execute("SELECT status, staff_id FROM bookings WHERE id = ?", (booking_id,)).fetchone()
            if row is None or int(row["staff_id"] or -1) != only_staff_id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking not found.")
            if str(row["status"]) != "confirmed":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Only confirmed bookings can be marked completed by staff.",
                )
        return update_booking_status(conn, settings, booking_id, payload.status, only_staff_id=only_staff_id)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.patch("/bookings/{booking_id}/assign", response_model=BookingAdminOut)
def patch_booking_assignment(
    request: Request,
    booking_id: int,
    payload: BookingAssignUpdate,
    user: dict[str, Any] = Depends(require_roles("admin", "manager")),
) -> dict:
    settings = request.app.state.settings
    can_reassign = has_permission(user, "can_reassign_bookings")
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return update_booking_assignment(conn, settings, booking_id, payload, can_reassign=can_reassign)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Services (Admin write only; read for all portal roles)
# ---------------------------------------------------------------------------
@router.get("/services", response_model=list[ServiceAdminOut])
def get_admin_services(request: Request, _: dict[str, Any] = Depends(require_auth)) -> list[dict]:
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
    _: dict[str, Any] = Depends(require_admin),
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
    _: dict[str, Any] = Depends(require_admin),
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


# ---------------------------------------------------------------------------
# Seats / Chairs (Admin write only with MAX_SEATS cap; read for portal filters)
# ---------------------------------------------------------------------------
@router.get("/seats", response_model=SeatsListAdminResponse)
def get_admin_seats(request: Request, _: dict[str, Any] = Depends(require_auth)) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_all_seats_admin(conn, settings)
    finally:
        conn.close()


@router.post("/seats", response_model=SeatAdminOut, status_code=status.HTTP_201_CREATED)
def post_admin_seat(
    request: Request,
    payload: SeatCreate,
    _: dict[str, Any] = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return create_seat(conn, settings, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.patch("/seats/{seat_id}", response_model=SeatAdminOut)
def patch_admin_seat(
    request: Request,
    seat_id: int,
    payload: SeatUpdate,
    _: dict[str, Any] = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return update_seat(conn, seat_id, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Staff Management (Admin write; Admin + Manager read)
# ---------------------------------------------------------------------------
@router.get("/staff", response_model=list[StaffAdminOut])
def get_admin_staff(
    request: Request,
    _: dict[str, Any] = Depends(require_roles("admin", "manager")),
) -> list[dict]:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_all_staff_admin(conn)
    finally:
        conn.close()


@router.post("/staff", response_model=StaffAdminOut, status_code=status.HTTP_201_CREATED)
def post_admin_staff(
    request: Request,
    payload: StaffCreate,
    _: dict[str, Any] = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return create_staff(conn, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.patch("/staff/{staff_id}", response_model=StaffAdminOut)
def patch_admin_staff(
    request: Request,
    staff_id: int,
    payload: StaffUpdate,
    _: dict[str, Any] = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return update_staff(conn, staff_id, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Availability, Scoped Blocks & Weekly Off
# ---------------------------------------------------------------------------
@router.get("/availability", response_model=AdminAvailabilityResponse)
def get_admin_availability(request: Request, user: dict[str, Any] = Depends(require_auth)) -> dict:
    settings = request.app.state.settings
    only_staff_id = int(user["staff_id"] or -1) if user["role"] == "staff" else None
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return {
            "demo_mode": settings.demo_mode,
            "weekly_off": get_weekly_off(conn),
            "blocks": list_blocks(conn, settings, only_staff_id=only_staff_id),
        }
    finally:
        conn.close()


@router.post("/blocks", response_model=BlockWindowOut, status_code=status.HTTP_201_CREATED)
def post_admin_block(
    request: Request,
    payload: BlockWindowCreate,
    _: dict[str, Any] = Depends(require_admin),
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
    _: dict[str, Any] = Depends(require_admin),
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
    _: dict[str, Any] = Depends(require_admin),
) -> list[dict]:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return update_weekly_off(conn, payload.closed_weekdays)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Leave Requests (Staff submit -> Manager / Admin review)
# ---------------------------------------------------------------------------
@router.get("/leave-requests", response_model=list[LeaveRequestOut])
def get_leave_requests(request: Request, user: dict[str, Any] = Depends(require_auth)) -> list[dict]:
    settings = request.app.state.settings
    only_staff_id = int(user["staff_id"] or -1) if user["role"] == "staff" else None
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_leave_requests(conn, staff_id=only_staff_id)
    finally:
        conn.close()


@router.post("/leave-requests", response_model=LeaveRequestOut, status_code=status.HTTP_201_CREATED)
def post_leave_request(
    request: Request,
    payload: LeaveRequestCreate,
    user: dict[str, Any] = Depends(require_auth),
) -> dict:
    if user["role"] == "staff":
        require_permission(user, "can_request_leave", "Permission to submit leave requests has been revoked.")
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return create_leave_request(conn, settings, user, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.patch("/leave-requests/{leave_id}", response_model=LeaveRequestOut)
def patch_leave_request(
    request: Request,
    leave_id: int,
    payload: LeaveRequestReview,
    user: dict[str, Any] = Depends(require_roles("admin", "manager")),
) -> dict:
    require_permission(user, "can_approve_leave", "Permission to review leave requests has been revoked.")
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return review_leave_request(conn, int(user["id"]), leave_id, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Users & Grant / Revoke Permissions (Admin-only)
# ---------------------------------------------------------------------------
@router.get("/users", response_model=list[UserAdminOut])
def get_admin_users(request: Request, _: dict[str, Any] = Depends(require_admin)) -> list[dict]:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return list_users_admin(conn)
    finally:
        conn.close()


@router.post("/users", response_model=UserAdminOut, status_code=status.HTTP_201_CREATED)
def post_admin_user(
    request: Request,
    payload: UserCreate,
    _: dict[str, Any] = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return create_user_admin(conn, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


@router.patch("/users/{user_id}", response_model=UserAdminOut)
def patch_admin_user(
    request: Request,
    user_id: int,
    payload: UserUpdate,
    admin_user: dict[str, Any] = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        return update_user_admin(conn, int(admin_user["id"]), user_id, payload)
    except BookingDomainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Demo Reset (Admin-only & DEMO_MODE=true only)
# ---------------------------------------------------------------------------
@router.post("/reset-demo")
def post_reset_demo(
    request: Request,
    response: Response,
    _: dict[str, Any] = Depends(require_admin),
) -> dict:
    settings = request.app.state.settings
    if not settings.demo_mode:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo reset is disabled outside demo mode.",
        )
    conn = connect_db(settings)
    try:
        reset_at = trigger_demo_reset(conn, settings)
        admin_row = conn.execute(
            "SELECT id, username, role, token_version FROM users WHERE username = ? AND role = 'admin'",
            (settings.admin_username,),
        ).fetchone()
    finally:
        conn.close()

    # Re-issue cookie for the freshly re-seeded admin row so owner stays signed in seamlessly
    if admin_row is not None:
        token = create_session_token(
            settings,
            user_id=int(admin_row["id"]),
            username=str(admin_row["username"]),
            role=str(admin_row["role"]),
            token_version=int(admin_row["token_version"]),
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=settings.cookie_secure,
            path="/",
        )
    return {"status": "ok", "last_reset_at": reset_at}
