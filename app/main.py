"""FastAPI application factory with security headers, rate limiting, and clean routing."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from slowapi.errors import RateLimitExceeded

from app.config import Settings, load_settings
from app.db import init_database
from app.limiter import limiter
from app.routes import admin, pages, public

APP_DIR = Path(__file__).resolve().parent


def create_app(settings: Settings | None = None) -> FastAPI:
    active_settings = settings if settings is not None else load_settings()
    active_settings.validate_runtime()

    public.configure_booking_rate_limit(active_settings.booking_rate_limit)
    public.configure_track_rate_limit(active_settings.track_rate_limit)
    admin.configure_login_rate_limit(active_settings.login_rate_limit)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        init_database(active_settings)
        yield

    app = FastAPI(
        title=active_settings.app_name,
        version="1.0.0",
        docs_url="/api/docs" if active_settings.demo_mode else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
    app.state.limiter = limiter

    @app.exception_handler(RateLimitExceeded)
    async def rate_limit_handler(_: Request, __: RateLimitExceeded) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many requests. Please wait a moment and try again."},
        )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "img-src 'self' data:; "
            "font-src 'self'; "
            "connect-src 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'",
        )
        return response

    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    app.include_router(pages.router)
    app.include_router(public.router)
    app.include_router(admin.router)
    return app


_default_app: FastAPI | None = None


def get_app() -> FastAPI:
    """Factory entrypoint for uvicorn: uvicorn app.main:get_app --factory"""
    return create_app()


def __getattr__(name: str):
    """Lazily create `app` for `uvicorn app.main:app` without breaking test imports."""
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_app()
        return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
