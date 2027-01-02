"""Environment-driven application configuration with safe validation."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int, *, min_val: int | None = None, max_val: int | None = None) -> int:
    try:
        parsed = int(value) if value is not None and value.strip() != "" else default
    except ValueError as exc:
        raise ValueError(f"Invalid integer env value: {value!r}") from exc
    if min_val is not None and parsed < min_val:
        raise ValueError(f"Config value {parsed} must be >= {min_val}")
    if max_val is not None and parsed > max_val:
        raise ValueError(f"Config value {parsed} must be <= {max_val}")
    return parsed


def _clean_whatsapp_number(raw: str | None) -> str:
    digits = re.sub(r"\D+", "", raw or "910000000000")
    if len(digits) < 10 or len(digits) > 15:
        raise ValueError("DEMO_WHATSAPP_NUMBER must contain 10 to 15 digits.")
    return digits


@dataclass(frozen=True)
class Settings:
    app_name: str
    demo_mode: bool
    app_timezone: str
    demo_reset_minutes: int
    database_path: Path
    session_secret: str
    cookie_secure: bool
    session_ttl_seconds: int
    admin_username: str
    admin_password_hash: str
    admin_password: str
    demo_login_hint_password: str
    demo_manager_username: str
    demo_manager_hint_password: str
    demo_staff_username: str
    demo_staff_hint_password: str
    demo_whatsapp_number: str
    booking_rate_limit: str
    login_rate_limit: str
    track_rate_limit: str
    public_base_url: str
    open_hour: int
    close_hour: int
    slot_interval_minutes: int
    max_advance_days: int
    max_active_bookings_per_phone: int
    max_seats: int
    salon_tagline: str
    salon_address: str
    salon_phone_display: str
    google_review_url: str

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)

    @property
    def open_minute(self) -> int:
        return self.open_hour * 60

    @property
    def close_minute(self) -> int:
        return self.close_hour * 60

    @property
    def show_demo_hint(self) -> bool:
        return self.demo_mode and bool(
            self.demo_login_hint_password
            or self.demo_manager_hint_password
            or self.demo_staff_hint_password
        )

    @property
    def demo_role_hints(self) -> list[dict[str, str]]:
        """Return demo login hints strictly when DEMO_MODE=true and env hint is set."""
        if not self.demo_mode:
            return []
        hints: list[dict[str, str]] = []
        if self.demo_login_hint_password:
            hints.append(
                {
                    "role": "admin",
                    "role_label": "Admin (Owner)",
                    "username": self.admin_username,
                    "password": self.demo_login_hint_password,
                }
            )
        if self.demo_manager_hint_password:
            hints.append(
                {
                    "role": "manager",
                    "role_label": "Manager",
                    "username": self.demo_manager_username,
                    "password": self.demo_manager_hint_password,
                }
            )
        if self.demo_staff_hint_password:
            hints.append(
                {
                    "role": "staff",
                    "role_label": "Staff (Rohan)",
                    "username": self.demo_staff_username,
                    "password": self.demo_staff_hint_password,
                }
            )
        return hints

    def validate_runtime(self) -> None:
        """Fail fast on missing critical secrets instead of using hardcoded defaults."""
        if not self.session_secret or self.session_secret.startswith("replace-with-"):
            raise RuntimeError(
                "SESSION_SECRET must be set to a strong random value in environment / .env."
            )
        if len(self.session_secret) < 16:
            raise RuntimeError("SESSION_SECRET must be at least 16 characters long.")
        if not self.admin_username:
            raise RuntimeError("ADMIN_USERNAME must be configured.")
        if not self.admin_password_hash and not self.admin_password:
            raise RuntimeError(
                "Set ADMIN_PASSWORD_HASH (recommended) or ADMIN_PASSWORD in environment / .env."
            )
        if self.open_hour >= self.close_hour:
            raise RuntimeError("OPEN_HOUR must be earlier than CLOSE_HOUR.")
        # Validate timezone resolves immediately
        _ = self.tzinfo


def load_settings() -> Settings:
    raw_db_path = os.getenv("DATABASE_PATH", "./data/salon_demo.db").strip()
    db_path = Path(raw_db_path)
    if not db_path.is_absolute():
        db_path = (BASE_DIR / db_path).resolve()

    return Settings(
        app_name=os.getenv("APP_NAME", "Kora Hair & Skin (Demo Salon)").strip(),
        demo_mode=_parse_bool(os.getenv("DEMO_MODE"), default=True),
        app_timezone=os.getenv("APP_TIMEZONE", "Asia/Kolkata").strip(),
        demo_reset_minutes=_parse_int(os.getenv("DEMO_RESET_MINUTES"), 180, min_val=1, max_val=10080),
        database_path=db_path,
        session_secret=os.getenv("SESSION_SECRET", "").strip(),
        cookie_secure=_parse_bool(os.getenv("COOKIE_SECURE"), default=False),
        session_ttl_seconds=_parse_int(os.getenv("SESSION_TTL_SECONDS"), 8 * 3600, min_val=300, max_val=7 * 86400),
        admin_username=os.getenv("ADMIN_USERNAME", "admin").strip(),
        admin_password_hash=os.getenv("ADMIN_PASSWORD_HASH", "").strip(),
        admin_password=os.getenv("ADMIN_PASSWORD", ""),
        demo_login_hint_password=os.getenv("DEMO_LOGIN_HINT_PASSWORD", ""),
        demo_manager_username=os.getenv("DEMO_MANAGER_USERNAME", "manager").strip() or "manager",
        demo_manager_hint_password=os.getenv("DEMO_MANAGER_HINT_PASSWORD", ""),
        demo_staff_username=os.getenv("DEMO_STAFF_USERNAME", "rohan").strip() or "rohan",
        demo_staff_hint_password=os.getenv("DEMO_STAFF_HINT_PASSWORD", ""),
        demo_whatsapp_number=_clean_whatsapp_number(os.getenv("DEMO_WHATSAPP_NUMBER")),
        booking_rate_limit=os.getenv("BOOKING_RATE_LIMIT", "5/minute").strip(),
        login_rate_limit=os.getenv("LOGIN_RATE_LIMIT", "5/minute").strip(),
        track_rate_limit=os.getenv("TRACK_RATE_LIMIT", "20/minute").strip(),
        public_base_url=os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/"),
        open_hour=_parse_int(os.getenv("OPEN_HOUR"), 10, min_val=0, max_val=23),
        close_hour=_parse_int(os.getenv("CLOSE_HOUR"), 20, min_val=1, max_val=24),
        slot_interval_minutes=_parse_int(os.getenv("SLOT_INTERVAL_MINUTES"), 30, min_val=15, max_val=120),
        max_advance_days=_parse_int(os.getenv("MAX_ADVANCE_DAYS"), 30, min_val=1, max_val=90),
        max_active_bookings_per_phone=_parse_int(os.getenv("MAX_ACTIVE_BOOKINGS_PER_PHONE"), 2, min_val=1, max_val=20),
        max_seats=_parse_int(os.getenv("MAX_SEATS"), 10, min_val=1, max_val=50),
        salon_tagline=os.getenv(
            "SALON_TAGLINE",
            "Two floors of unhurried care — express grooming, private tattoo pods & luxury suites.",
        ).strip(),
        salon_address=os.getenv(
            "SALON_ADDRESS",
            "Demo Address, Bandra West, Mumbai (Not a real salon)",
        ).strip(),
        salon_phone_display=os.getenv(
            "SALON_PHONE_DISPLAY",
            "+91 00000 00000 (Demo Placeholder)",
        ).strip(),
        google_review_url=os.getenv(
            "GOOGLE_REVIEW_URL",
            "https://maps.google.com/?q=Kora+Hair+and+Skin+Demo",
        ).strip(),
    )
