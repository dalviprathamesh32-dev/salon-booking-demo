"""HTML page routes served via Jinja2 templates."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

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
            "demo_hint_username": settings.admin_username if settings.show_demo_hint else "",
            "demo_hint_password": settings.demo_login_hint_password if settings.show_demo_hint else "",
            "reset_minutes": settings.demo_reset_minutes,
        },
    )
