"""HTML page routes served via Jinja2 templates."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.db import connect_db, ensure_demo_reset_if_due
from app.services.booking_service import FLOOR_LABELS, list_public_staff
from app.time_utils import format_12h, get_local_today

router = APIRouter(include_in_schema=False)


@router.get("/", response_class=HTMLResponse)
def customer_page(request: Request) -> HTMLResponse:
    settings = request.app.state.settings
    templates = request.app.state.templates
    today = get_local_today(settings.app_timezone)
    max_date = today + timedelta(days=settings.max_advance_days)

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "app_name": settings.app_name,
            "demo_mode": settings.demo_mode,
            "salon_tagline": settings.salon_tagline,
            "salon_address": settings.salon_address,
            "salon_phone_display": settings.salon_phone_display,
            "hours_label": f"{format_12h(settings.open_minute)} – {format_12h(settings.close_minute)}",
            "min_date": today.isoformat(),
            "max_date": max_date.isoformat(),
            "timezone": settings.app_timezone,
            "reset_hours": round(settings.demo_reset_minutes / 60, 1),
        },
    )


@router.get("/staff", response_class=HTMLResponse)
def staff_page(request: Request) -> HTMLResponse:
    settings = request.app.state.settings
    templates = request.app.state.templates
    conn = connect_db(settings)
    try:
        ensure_demo_reset_if_due(conn, settings)
        staff_members = list_public_staff(conn)
    finally:
        conn.close()

    floor1_staff = [s for s in staff_members if int(s["home_floor"]) == 1]
    floor2_staff = [s for s in staff_members if int(s["home_floor"]) == 2]

    return templates.TemplateResponse(
        request=request,
        name="staff.html",
        context={
            "app_name": settings.app_name,
            "demo_mode": settings.demo_mode,
            "timezone": settings.app_timezone,
            "floor1_label": FLOOR_LABELS[1],
            "floor2_label": FLOOR_LABELS[2],
            "floor1_staff": floor1_staff,
            "floor2_staff": floor2_staff,
            "total_staff": len(staff_members),
        },
    )


@router.get("/track", response_class=HTMLResponse)
def track_page(request: Request) -> HTMLResponse:
    settings = request.app.state.settings
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request=request,
        name="track.html",
        context={
            "app_name": settings.app_name,
            "demo_mode": settings.demo_mode,
            "timezone": settings.app_timezone,
            "reset_minutes": settings.demo_reset_minutes,
        },
    )


@router.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request) -> HTMLResponse:
    settings = request.app.state.settings
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "app_name": settings.app_name,
            "demo_mode": settings.demo_mode,
            "timezone": settings.app_timezone,
            "show_demo_hint": settings.show_demo_hint,
            "demo_role_hints": settings.demo_role_hints,
            "reset_minutes": settings.demo_reset_minutes,
            "max_seats": settings.max_seats,
        },
    )
