"""Pytest fixtures with isolated temporary SQLite DB, 3 role passwords, and reset rate limiter."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import hash_password
from app.config import Settings
from app.limiter import limiter
from app.main import create_app


@pytest.fixture()
def test_password() -> str:
    return "TestAdminPass!987"


@pytest.fixture()
def manager_password() -> str:
    return "TestMgrPass!654"


@pytest.fixture()
def staff_password() -> str:
    return "TestStaffPass!321"


@pytest.fixture()
def make_settings(tmp_path: Path, test_password: str, manager_password: str, staff_password: str):
    def _factory(**overrides) -> Settings:
        defaults = dict(
            app_name="Kora Hair & Skin (Demo Salon)",
            demo_mode=True,
            app_timezone="Asia/Kolkata",
            demo_reset_minutes=180,
            database_path=tmp_path / "test_salon.db",
            session_secret="test-session-secret-key-at-least-32-bytes",
            cookie_secure=False,
            session_ttl_seconds=3600,
            admin_username="admin",
            admin_password_hash=hash_password(test_password),
            admin_password="",
            demo_login_hint_password=test_password,
            demo_manager_username="manager",
            demo_manager_hint_password=manager_password,
            demo_staff_username="rohan",
            demo_staff_hint_password=staff_password,
            demo_whatsapp_number="910000000000",
            booking_rate_limit="5/minute",
            login_rate_limit="10/minute",
            track_rate_limit="30/minute",
            public_base_url="",
            open_hour=10,
            close_hour=20,
            slot_interval_minutes=30,
            max_advance_days=30,
            max_active_bookings_per_phone=2,
            max_seats=10,
            salon_tagline="Demo tagline",
            salon_address="Demo address",
            salon_phone_display="+91 00000 00000",
            google_review_url="https://maps.google.com/?q=Kora+Demo+Review",
        )
        defaults.update(overrides)
        return Settings(**defaults)

    return _factory


@pytest.fixture()
def client(make_settings):
    limiter._storage.reset()
    settings = make_settings()
    app = create_app(settings)
    with TestClient(app) as tc:
        yield tc, settings
    limiter._storage.reset()
