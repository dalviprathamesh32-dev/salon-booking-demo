"""Comprehensive tests: overlap locking, IST timezone, auth, masking, auto-reset, rate limit."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.db import connect_db, immediate_transaction
from app.limiter import limiter
from app.main import create_app
from app.schemas import BookingCreate
from app.services.booking_service import SlotConflictError, create_booking
from app.time_utils import get_local_today


def _pick_empty_date(settings) -> date:
    """Use day +3 so seeded demo bookings (today/+1) never interfere."""
    return get_local_today(settings.app_timezone) + timedelta(days=3)


def _service_id_by_name(tc: TestClient, keyword: str) -> int:
    services = tc.get("/api/services").json()
    for svc in services:
        if keyword.lower() in svc["name"].lower():
            return svc["id"]
    raise AssertionError(f"Service matching {keyword!r} not found")


def _login_admin(tc: TestClient, password: str, username: str = "admin"):
    return tc.post("/api/admin/login", json={"username": username, "password": password})


def test_health_and_security_headers(client):
    tc, _ = client
    res = tc.get("/api/health")
    assert res.status_code == 200
    assert res.json()["demo_mode"] is True
    assert res.json()["timezone"] == "Asia/Kolkata"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in res.headers


def test_pages_render_demo_banner_and_honest_wording(client):
    tc, settings = client
    home = tc.get("/")
    assert home.status_code == 200
    assert "Kora Hair &amp; Skin" in home.text or "Kora Hair & Skin" in home.text
    assert "DEMO ONLY" in home.text
    assert "press Send manually" in home.text

    admin_page = tc.get("/admin")
    assert admin_page.status_code == 200
    assert "DEMO ADMIN" in admin_page.text
    assert settings.demo_login_hint_password in admin_page.text


def test_exact_double_booking_blocked(client):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    haircut_id = _service_id_by_name(tc, "Haircut")

    payload = {
        "service_id": haircut_id,
        "customer_name": "First Customer",
        "customer_phone": "9000011111",
        "booking_date": b_date,
        "slot_time": "10:00",
    }
    first = tc.post("/api/bookings", json=payload)
    assert first.status_code == 201

    second = tc.post("/api/bookings", json={**payload, "customer_name": "Second Customer"})
    assert second.status_code == 409


def test_duration_overlap_blocks_middle_and_prior_slots(client):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    spa_90_id = _service_id_by_name(tc, "Hair Spa")     # 90 min
    beard_30_id = _service_id_by_name(tc, "Beard Sculpt") # 30 min
    facial_60_id = _service_id_by_name(tc, "Facial")      # 60 min

    # Book 90-min Hair Spa at 10:00 -> occupies [10:00, 11:30)
    r1 = tc.post(
        "/api/bookings",
        json={
            "service_id": spa_90_id,
            "customer_name": "Spa Guest",
            "customer_phone": "9000022222",
            "booking_date": b_date,
            "slot_time": "10:00",
        },
    )
    assert r1.status_code == 201
    assert r1.json()["end_label"] == "11:30 AM"

    # Middle slots 10:30 and 11:00 must be blocked
    for blocked_time in ("10:30", "11:00"):
        resp = tc.post(
            "/api/bookings",
            json={
                "service_id": beard_30_id,
                "customer_name": "Overlap Guest",
                "customer_phone": "9000022223",
                "booking_date": b_date,
                "slot_time": blocked_time,
            },
        )
        assert resp.status_code == 409, f"{blocked_time} should overlap 10:00-11:30"

    # Back-to-back 11:30 must succeed
    r_after = tc.post(
        "/api/bookings",
        json={
            "service_id": beard_30_id,
            "customer_name": "Exact Next",
            "customer_phone": "9000022224",
            "booking_date": b_date,
            "slot_time": "11:30",
        },
    )
    assert r_after.status_code == 201

    # Slots API reflects duration overlap for 60-min facial (09:30 N/A; 11:00 would overlap 11:30)
    slots_res = tc.get("/api/slots", params={"booking_date": b_date, "service_id": facial_60_id})
    assert slots_res.status_code == 200
    slot_map = {s["time"]: s for s in slots_res.json()["slots"]}
    assert slot_map["10:00"]["available"] is False
    assert slot_map["10:30"]["available"] is False
    assert slot_map["11:00"]["available"] is False
    assert slot_map["11:30"]["available"] is False
    assert slot_map["12:00"]["available"] is True

    # Earlier 60-min booking overlapping into 11:30-12:00 must be rejected via API too
    r_prior = tc.post(
        "/api/bookings",
        json={
            "service_id": facial_60_id,
            "customer_name": "Prior Overlap",
            "customer_phone": "9000022225",
            "booking_date": b_date,
            "slot_time": "11:00",
        },
    )
    assert r_prior.status_code == 409


def test_booking_past_closing_time_rejected(client):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    spa_90_id = _service_id_by_name(tc, "Hair Spa")  # 90 min; closing is 20:00

    res = tc.post(
        "/api/bookings",
        json={
            "service_id": spa_90_id,
            "customer_name": "Late Guest",
            "customer_phone": "9000033333",
            "booking_date": b_date,
            "slot_time": "19:00",
        },
    )
    assert res.status_code == 422

    # Slots API marks 19:00 as too_late for 90-min service
    slots_res = tc.get("/api/slots", params={"booking_date": b_date, "service_id": spa_90_id})
    slot_map = {s["time"]: s for s in slots_res.json()["slots"]}
    assert slot_map["18:30"]["available"] is True
    assert slot_map["19:00"]["available"] is False
    assert slot_map["19:00"]["reason"] == "too_late"


def test_concurrent_overlapping_bookings_only_one_wins(make_settings):
    settings = make_settings(booking_rate_limit="100/minute")
    limiter._storage.reset()
    app = create_app(settings)
    with TestClient(app) as tc:
        b_date = _pick_empty_date(settings)
        spa_90_id = _service_id_by_name(tc, "Hair Spa")
        beard_30_id = _service_id_by_name(tc, "Beard Sculpt")

        def attempt(service_id: int, slot_time: str, phone: str) -> str:
            conn = connect_db(settings)
            try:
                payload = BookingCreate(
                    service_id=service_id,
                    customer_name="Concurrent User",
                    customer_phone=phone,
                    booking_date=b_date,
                    slot_time=slot_time,
                )
                create_booking(conn, settings, payload)
                return "created"
            except SlotConflictError:
                return "conflict"
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(attempt, spa_90_id, "10:00", "9000044441")
            f2 = pool.submit(attempt, beard_30_id, "10:30", "9000044442")
            results = sorted([f1.result(), f2.result()])

        assert results == ["conflict", "created"]


def test_cancel_frees_duration_and_uncancel_checks_overlap(client, test_password):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    spa_90_id = _service_id_by_name(tc, "Hair Spa")
    beard_30_id = _service_id_by_name(tc, "Beard Sculpt")

    created = tc.post(
        "/api/bookings",
        json={
            "service_id": spa_90_id,
            "customer_name": "Cancel Test",
            "customer_phone": "9000055551",
            "booking_date": b_date,
            "slot_time": "14:00",
        },
    )
    assert created.status_code == 201
    ref_code = created.json()["reference_code"]

    # Login admin & cancel
    assert _login_admin(tc, test_password).status_code == 200
    all_bookings = tc.get("/api/admin/bookings", params={"booking_date": b_date}).json()["bookings"]
    spa_booking_id = next(b["id"] for b in all_bookings if b["reference_code"] == ref_code)

    cancel_res = tc.patch(f"/api/admin/bookings/{spa_booking_id}/status", json={"status": "cancelled"})
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    # Now middle slot 14:30 is free and can be booked
    rebook = tc.post(
        "/api/bookings",
        json={
            "service_id": beard_30_id,
            "customer_name": "New Slot Owner",
            "customer_phone": "9000055552",
            "booking_date": b_date,
            "slot_time": "14:30",
        },
    )
    assert rebook.status_code == 201

    # Re-opening the cancelled 90-min booking must fail with 409 Conflict
    uncancel = tc.patch(f"/api/admin/bookings/{spa_booking_id}/status", json={"status": "confirmed"})
    assert uncancel.status_code == 409


def test_asia_kolkata_timezone_handles_utc_server_clock(make_settings, monkeypatch):
    import app.services.booking_service as bs
    import app.time_utils as tu

    settings = make_settings(demo_mode=False, booking_rate_limit="50/minute")
    limiter._storage.reset()

    # Freeze UTC time to 2026-12-25 19:30 UTC == 2026-12-26 01:00 IST (next day in Mumbai!)
    frozen_utc = datetime(2026, 12, 25, 19, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(bs, "get_local_today", lambda tz: frozen_utc.astimezone(settings.tzinfo).date())
    monkeypatch.setattr(bs, "get_local_now", lambda tz: frozen_utc.astimezone(settings.tzinfo))
    monkeypatch.setattr(tu, "get_local_now", lambda tz: frozen_utc.astimezone(settings.tzinfo))

    app = create_app(settings)
    with TestClient(app) as tc:
        # 2026-12-25 is already "yesterday" in Asia/Kolkata even though UTC is still 2026-12-25!
        res_yesterday = tc.get("/api/slots", params={"booking_date": "2026-12-25"})
        assert res_yesterday.status_code == 422

        # 2026-12-26 is "today" in Asia/Kolkata and 10:00 AM IST is still available
        res_today = tc.get("/api/slots", params={"booking_date": "2026-12-26"})
        assert res_today.status_code == 200
        assert res_today.json()["slots"][0]["time"] == "10:00"
        assert res_today.json()["slots"][0]["available"] is True

        # Now freeze to 2026-12-26 05:15 UTC == 2026-12-26 10:45 IST -> 10:00 & 10:30 past, 11:00 open
        frozen_midday = datetime(2026, 12, 26, 5, 15, tzinfo=timezone.utc)
        monkeypatch.setattr(bs, "get_local_today", lambda tz: frozen_midday.astimezone(settings.tzinfo).date())
        monkeypatch.setattr(bs, "get_local_now", lambda tz: frozen_midday.astimezone(settings.tzinfo))
        monkeypatch.setattr(tu, "get_local_now", lambda tz: frozen_midday.astimezone(settings.tzinfo))

        res_mid = tc.get("/api/slots", params={"booking_date": "2026-12-26"})
        slot_map = {s["time"]: s for s in res_mid.json()["slots"]}
        assert slot_map["10:00"]["available"] is False
        assert slot_map["10:00"]["reason"] == "past"
        assert slot_map["10:30"]["available"] is False
        assert slot_map["10:30"]["reason"] == "past"
        assert slot_map["11:00"]["available"] is True


def test_admin_auth_protection_login_logout_and_phone_masking(client, test_password):
    tc, _ = client

    # Unauthenticated access rejected
    assert tc.get("/api/admin/bookings").status_code == 401
    assert tc.patch("/api/admin/bookings/1/status", json={"status": "confirmed"}).status_code == 401
    assert tc.post("/api/admin/reset-demo").status_code == 401

    # Wrong password rejected
    bad_login = _login_admin(tc, "wrong-password")
    assert bad_login.status_code == 401

    # Valid login sets HttpOnly cookie
    ok_login = _login_admin(tc, test_password)
    assert ok_login.status_code == 200
    assert "kora_admin_session" in ok_login.cookies
    assert "httponly" in ok_login.headers.get("set-cookie", "").lower()

    # Admin bookings return masked phone numbers in DEMO_MODE
    data = tc.get("/api/admin/bookings").json()
    assert data["demo_mode"] is True
    assert len(data["bookings"]) >= 1
    for b in data["bookings"]:
        assert b["customer_phone"].startswith("******")
        assert len(b["customer_phone"]) == 10

    # Logout invalidates session
    assert tc.post("/api/admin/logout").status_code == 200
    assert tc.get("/api/admin/bookings").status_code == 401


def test_production_mode_hides_hint_unmasks_phone_and_disables_reset(make_settings, test_password):
    settings = make_settings(demo_mode=False, demo_login_hint_password="ShouldNeverAppear")
    limiter._storage.reset()
    app = create_app(settings)
    with TestClient(app) as tc:
        admin_html = tc.get("/admin").text
        assert "ShouldNeverAppear" not in admin_html
        assert "DEMO ADMIN" not in admin_html

        b_date = _pick_empty_date(settings).isoformat()
        svc_id = _service_id_by_name(tc, "Beard")
        tc.post(
            "/api/bookings",
            json={
                "service_id": svc_id,
                "customer_name": "Real Client",
                "customer_phone": "9876543210",
                "booking_date": b_date,
                "slot_time": "12:00",
            },
        )
        assert _login_admin(tc, test_password).status_code == 200
        bookings = tc.get("/api/admin/bookings").json()["bookings"]
        assert bookings[0]["customer_phone"] == "9876543210"
        assert tc.post("/api/admin/reset-demo").status_code == 403


def test_periodic_auto_reset_triggers_when_stale(client, test_password):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    svc_id = _service_id_by_name(tc, "Beard")

    # Add a custom booking
    res = tc.post(
        "/api/bookings",
        json={
            "service_id": svc_id,
            "customer_name": "Temporary Visitor",
            "customer_phone": "9000099999",
            "booking_date": b_date,
            "slot_time": "15:00",
        },
    )
    assert res.status_code == 201
    temp_ref = res.json()["reference_code"]

    # Backdate app_meta.last_reset_at beyond DEMO_RESET_MINUTES
    stale_iso = (datetime.now(timezone.utc) - timedelta(minutes=settings.demo_reset_minutes + 10)).isoformat()
    conn = connect_db(settings)
    try:
        with immediate_transaction(conn):
            conn.execute("UPDATE app_meta SET value = ? WHERE key = 'last_reset_at'", (stale_iso,))
    finally:
        conn.close()

    # Next API call automatically resets DB back to seed data
    assert _login_admin(tc, test_password).status_code == 200
    refs = [b["reference_code"] for b in tc.get("/api/admin/bookings").json()["bookings"]]
    assert temp_ref not in refs
    assert "KRA-DEMO01" in refs


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"service_id": 1, "customer_name": "A", "customer_phone": "9000011111", "slot_time": "10:00"},
        {"service_id": 1, "customer_name": "Valid Name", "customer_phone": "123", "slot_time": "10:00"},
        {"service_id": 1, "customer_name": "Valid Name", "customer_phone": "abc9000011", "slot_time": "10:00"},
        {"service_id": 1, "customer_name": "Valid Name", "customer_phone": "9000011111", "slot_time": "25:00"},
        {"service_id": 1, "customer_name": "Valid Name", "customer_phone": "9000011111", "slot_time": "10:15"},
        {"service_id": 1, "customer_name": "Valid Name", "customer_phone": "9000011111", "slot_time": "10:00", "notes": "x" * 260},
    ],
)
def test_invalid_inputs_rejected(client, bad_payload):
    tc, settings = client
    payload = {**bad_payload, "booking_date": _pick_empty_date(settings).isoformat()}
    res = tc.post("/api/bookings", json=payload)
    assert res.status_code == 422


def test_whatsapp_link_uses_placeholder_and_prefilled_text(client):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    svc_id = _service_id_by_name(tc, "Haircut")

    res = tc.post(
        "/api/bookings",
        json={
            "service_id": svc_id,
            "customer_name": "Priya Demo",
            "customer_phone": "9000088888",
            "booking_date": b_date,
            "slot_time": "12:00",
        },
    )
    assert res.status_code == 201
    data = res.json()
    parsed = urlparse(data["whatsapp_url"])
    assert parsed.scheme == "https"
    assert parsed.netloc == "wa.me"
    assert parsed.path == f"/{settings.demo_whatsapp_number}"
    msg = parse_qs(parsed.query)["text"][0]
    assert "[DEMO BOOKING]" in msg
    assert data["reference_code"] in msg
    assert "Priya Demo" in msg
    assert "Haircut" in msg
    assert "press Send manually" in data["whatsapp_note"]


def test_booking_rate_limit_enforced(make_settings):
    settings = make_settings(booking_rate_limit="3/minute")
    limiter._storage.reset()
    app = create_app(settings)
    with TestClient(app) as tc:
        b_date = _pick_empty_date(settings).isoformat()
        svc_id = _service_id_by_name(tc, "Beard")
        statuses = []
        for idx, slot_time in enumerate(("10:00", "10:30", "11:00", "11:30")):
            res = tc.post(
                "/api/bookings",
                json={
                    "service_id": svc_id,
                    "customer_name": f"Rate User {idx}",
                    "customer_phone": f"900007777{idx}",
                    "booking_date": b_date,
                    "slot_time": slot_time,
                },
            )
            statuses.append(res.status_code)
        assert statuses == [201, 201, 201, 429]


def test_magic_tracking_link_phone_lookup_and_live_status(client, test_password):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    svc_id = _service_id_by_name(tc, "Haircut")

    # Track page renders cleanly
    track_html = tc.get("/track")
    assert track_html.status_code == 200
    assert "Track Your Booking" in track_html.text

    created = tc.post(
        "/api/bookings",
        json={
            "service_id": svc_id,
            "customer_name": "Track Guest",
            "customer_phone": "9811122233",
            "booking_date": b_date,
            "slot_time": "12:00",
        },
    )
    assert created.status_code == 201
    c_data = created.json()
    ref_code = c_data["reference_code"]
    token = c_data["track_token"]
    assert "/track?ref=" in c_data["track_url"]

    # WhatsApp prefilled message includes the private tracking link
    wa_text = parse_qs(urlparse(c_data["whatsapp_url"]).query)["text"][0]
    assert c_data["track_url"] in wa_text

    # Valid token returns booking with masked phone
    tr_ok = tc.get("/api/bookings/track", params={"ref": ref_code, "token": token})
    assert tr_ok.status_code == 200
    assert tr_ok.json()["status"] == "pending"
    assert tr_ok.json()["customer_phone_masked"] == "******2233"
    assert tr_ok.json()["can_cancel"] is True

    # Wrong token rejected with 404
    assert tc.get("/api/bookings/track", params={"ref": ref_code, "token": "wrong-token-12345678"}).status_code == 404

    # Lookup by Ref + Phone succeeds; wrong phone fails
    lk_ok = tc.post("/api/bookings/lookup", json={"reference_code": ref_code.lower(), "customer_phone": "9811122233"})
    assert lk_ok.status_code == 200
    assert lk_ok.json()["reference_code"] == ref_code
    assert tc.post("/api/bookings/lookup", json={"reference_code": ref_code, "customer_phone": "9999999999"}).status_code == 404

    # Admin updates status to confirmed -> tracking immediately reflects it
    assert _login_admin(tc, test_password).status_code == 200
    rows = tc.get("/api/admin/bookings", params={"booking_date": b_date}).json()["bookings"]
    bid = next(r["id"] for r in rows if r["reference_code"] == ref_code)
    assert tc.patch(f"/api/admin/bookings/{bid}/status", json={"status": "confirmed"}).status_code == 200

    tr_confirmed = tc.get("/api/bookings/track", params={"ref": ref_code, "token": token})
    assert tr_confirmed.json()["status"] == "confirmed"

    # Completed booking cannot be self-cancelled
    assert tc.patch(f"/api/admin/bookings/{bid}/status", json={"status": "completed"}).status_code == 200
    tr_done = tc.get("/api/bookings/track", params={"ref": ref_code, "token": token})
    assert tr_done.json()["can_cancel"] is False
    cancel_done = tc.post("/api/bookings/cancel", json={"reference_code": ref_code, "token": token})
    assert cancel_done.status_code == 409


def test_customer_self_cancel_frees_slot_and_requires_proof(client):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    beard_id = _service_id_by_name(tc, "Beard")

    created = tc.post(
        "/api/bookings",
        json={
            "service_id": beard_id,
            "customer_name": "Cancel Guest",
            "customer_phone": "9822233344",
            "booking_date": b_date,
            "slot_time": "16:00",
        },
    )
    assert created.status_code == 201
    ref_code = created.json()["reference_code"]
    token = created.json()["track_token"]

    # Wrong token/phone cannot cancel
    assert tc.post("/api/bookings/cancel", json={"reference_code": ref_code, "token": "bad-token-1234567890"}).status_code == 404
    assert tc.post("/api/bookings/cancel", json={"reference_code": ref_code, "customer_phone": "9000000000"}).status_code == 404

    # Valid token cancels and frees 16:00 slot
    cancelled = tc.post("/api/bookings/cancel", json={"reference_code": ref_code, "token": token})
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["can_cancel"] is False

    rebook = tc.post(
        "/api/bookings",
        json={
            "service_id": beard_id,
            "customer_name": "Next Guest",
            "customer_phone": "9822233355",
            "booking_date": b_date,
            "slot_time": "16:00",
        },
    )
    assert rebook.status_code == 201


def test_existing_db_migration_adds_track_token_hash(tmp_path):
    import sqlite3
    from app.db import init_schema

    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL,
            duration_min INTEGER NOT NULL,
            price_inr INTEGER NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference_code TEXT NOT NULL UNIQUE,
            service_id INTEGER NOT NULL,
            customer_name TEXT NOT NULL,
            customer_phone TEXT NOT NULL,
            booking_date TEXT NOT NULL,
            slot_time TEXT NOT NULL,
            start_minute INTEGER NOT NULL,
            end_minute INTEGER NOT NULL,
            duration_min INTEGER NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    init_schema(conn)
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(bookings)").fetchall()}
    conn.close()
    assert "track_token_hash" in cols
    assert "service_name_snapshot" in cols
    assert "price_inr_snapshot" in cols


def test_max_two_active_bookings_per_phone_and_normalization(make_settings, test_password):
    settings = make_settings(booking_rate_limit="50/minute", max_active_bookings_per_phone=2)
    limiter._storage.reset()
    app = create_app(settings)
    with TestClient(app) as tc:
        b_date = _pick_empty_date(settings).isoformat()
        beard_id = _service_id_by_name(tc, "Beard")

        r1 = tc.post(
            "/api/bookings",
            json={
                "service_id": beard_id,
                "customer_name": "Limit User",
                "customer_phone": "9812345678",
                "booking_date": b_date,
                "slot_time": "10:00",
            },
        )
        assert r1.status_code == 201

        # Formatted +91 variant counts as the same phone
        r2 = tc.post(
            "/api/bookings",
            json={
                "service_id": beard_id,
                "customer_name": "Limit User",
                "customer_phone": "+91 98123-45678",
                "booking_date": b_date,
                "slot_time": "11:00",
            },
        )
        assert r2.status_code == 201

        # 3rd active booking blocked with 409
        r3 = tc.post(
            "/api/bookings",
            json={
                "service_id": beard_id,
                "customer_name": "Limit User",
                "customer_phone": "9812345678",
                "booking_date": b_date,
                "slot_time": "12:00",
            },
        )
        assert r3.status_code == 409
        assert "2 active bookings" in r3.json()["detail"]

        # Completing 1st booking frees quota so 3rd succeeds
        assert _login_admin(tc, test_password).status_code == 200
        rows = tc.get("/api/admin/bookings", params={"booking_date": b_date}).json()["bookings"]
        first_id = next(r["id"] for r in rows if r["reference_code"] == r1.json()["reference_code"])
        assert tc.patch(f"/api/admin/bookings/{first_id}/status", json={"status": "completed"}).status_code == 200

        r3_retry = tc.post(
            "/api/bookings",
            json={
                "service_id": beard_id,
                "customer_name": "Limit User",
                "customer_phone": "9812345678",
                "booking_date": b_date,
                "slot_time": "12:00",
            },
        )
        assert r3_retry.status_code == 201

        # Admin re-opening completed booking to confirmed must be blocked (already 2 active!)
        reopen = tc.patch(f"/api/admin/bookings/{first_id}/status", json={"status": "confirmed"})
        assert reopen.status_code == 409


def test_concurrent_phone_limit_enforced_atomically(make_settings):
    from app.services.booking_service import PhoneBookingLimitError

    settings = make_settings(booking_rate_limit="100/minute", max_active_bookings_per_phone=2)
    limiter._storage.reset()
    app = create_app(settings)
    with TestClient(app) as tc:
        b_date = _pick_empty_date(settings)
        beard_id = _service_id_by_name(tc, "Beard")

        def attempt(slot_time: str) -> str:
            conn = connect_db(settings)
            try:
                payload = BookingCreate(
                    service_id=beard_id,
                    customer_name="Race Phone",
                    customer_phone="9876500001",
                    booking_date=b_date,
                    slot_time=slot_time,
                )
                create_booking(conn, settings, payload)
                return "created"
            except PhoneBookingLimitError:
                return "limit"
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(attempt, ("10:00", "11:00", "12:00")))

        assert sorted(results) == ["created", "created", "limit"]


def test_admin_slot_block_full_day_block_and_weekly_off(make_settings, test_password):
    settings = make_settings(booking_rate_limit="50/minute")
    limiter._storage.reset()
    app = create_app(settings)
    with TestClient(app) as tc:
        b_date = _pick_empty_date(settings)
        b_date_str = b_date.isoformat()
        beard_id = _service_id_by_name(tc, "Beard")

        # Existing booking at 13:00 to verify overlap warning
        assert tc.post(
            "/api/bookings",
            json={
                "service_id": beard_id,
                "customer_name": "Booked Early",
                "customer_phone": "9833344455",
                "booking_date": b_date_str,
                "slot_time": "13:00",
            },
        ).status_code == 201

        assert _login_admin(tc, test_password).status_code == 200

        # Partial block overlapping 13:00 reports overlapping_bookings=1
        blk = tc.post(
            "/api/admin/blocks",
            json={
                "block_date": b_date_str,
                "is_full_day": False,
                "start_time": "12:30",
                "end_time": "14:00",
                "reason": "Lunch break",
            },
        )
        assert blk.status_code == 201
        assert blk.json()["overlapping_bookings"] == 1
        blk_id = blk.json()["id"]

        # Blocked slot unavailable in GET /api/slots and rejected on POST /api/bookings
        slots_res = tc.get("/api/slots", params={"booking_date": b_date_str, "service_id": beard_id}).json()
        s_map = {s["time"]: s for s in slots_res["slots"]}
        assert s_map["12:30"]["available"] is False
        assert s_map["12:30"]["reason"] == "blocked"
        assert tc.post(
            "/api/bookings",
            json={
                "service_id": beard_id,
                "customer_name": "Blocked Try",
                "customer_phone": "9833344466",
                "booking_date": b_date_str,
                "slot_time": "12:30",
            },
        ).status_code == 409

        # Remove partial block -> 12:30 opens again
        assert tc.delete(f"/api/admin/blocks/{blk_id}").status_code == 200
        s_after = {
            s["time"]: s
            for s in tc.get("/api/slots", params={"booking_date": b_date_str, "service_id": beard_id}).json()["slots"]
        }
        assert s_after["12:30"]["available"] is True

        # Full-day block closes entire day
        full_blk = tc.post(
            "/api/admin/blocks",
            json={"block_date": b_date_str, "is_full_day": True, "reason": "Festival holiday"},
        )
        assert full_blk.status_code == 201
        full_slots = tc.get("/api/slots", params={"booking_date": b_date_str, "service_id": beard_id}).json()
        assert "Festival holiday" in full_slots["closed_reason"]
        assert all(not s["available"] and s["reason"] == "blocked" for s in full_slots["slots"])
        assert tc.delete(f"/api/admin/blocks/{full_blk.json()['id']}").status_code == 200

        # Weekly off on b_date's weekday closes all slots on that weekday
        off_day = b_date.weekday()
        assert tc.put("/api/admin/weekly-off", json={"closed_weekdays": [off_day]}).status_code == 200
        off_slots = tc.get("/api/slots", params={"booking_date": b_date_str, "service_id": beard_id}).json()
        assert "Weekly Off" in off_slots["closed_reason"]
        assert all(not s["available"] and s["reason"] == "weekly_off" for s in off_slots["slots"])
        assert tc.post(
            "/api/bookings",
            json={
                "service_id": beard_id,
                "customer_name": "Weekly Off Try",
                "customer_phone": "9833344477",
                "booking_date": b_date_str,
                "slot_time": "10:00",
            },
        ).status_code == 409


def test_admin_service_crud_and_snapshot_immutability(client, test_password):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    haircut_id = _service_id_by_name(tc, "Haircut")

    # Book Haircut at original price (₹650)
    created = tc.post(
        "/api/bookings",
        json={
            "service_id": haircut_id,
            "customer_name": "Snapshot Guest",
            "customer_phone": "9844455566",
            "booking_date": b_date,
            "slot_time": "10:00",
        },
    )
    assert created.status_code == 201
    orig_price = created.json()["price_inr"]
    orig_name = created.json()["service_name"]
    ref_code = created.json()["reference_code"]
    token = created.json()["track_token"]

    # Login admin & edit service price/name/duration
    assert _login_admin(tc, test_password).status_code == 200
    edited = tc.patch(
        f"/api/admin/services/{haircut_id}",
        json={"name": "Luxury Cut v2", "price_inr": 1999, "duration_min": 60},
    )
    assert edited.status_code == 200
    assert edited.json()["price_inr"] == 1999

    # Historical booking keeps ORIGINAL name & price in both admin & track views!
    adm_rows = tc.get("/api/admin/bookings", params={"booking_date": b_date}).json()["bookings"]
    hist = next(r for r in adm_rows if r["reference_code"] == ref_code)
    assert hist["service_name"] == orig_name
    assert hist["price_inr"] == orig_price
    assert hist["duration_min"] == 45

    tr = tc.get("/api/bookings/track", params={"ref": ref_code, "token": token}).json()
    assert tr["service_name"] == orig_name
    assert tr["price_inr"] == orig_price

    # Add new custom service & verify duplicate name blocked
    added = tc.post(
        "/api/admin/services",
        json={
            "name": "Scalp Detox Therapy",
            "category": "Hair",
            "duration_min": 45,
            "price_inr": 1100,
            "description": "Deep clean scalp treatment.",
        },
    )
    assert added.status_code == 201
    new_id = added.json()["id"]
    dup = tc.post(
        "/api/admin/services",
        json={
            "name": "Scalp Detox Therapy",
            "category": "Hair",
            "duration_min": 30,
            "price_inr": 500,
        },
    )
    assert dup.status_code == 409

    # Disable service -> hidden from public /api/services and cannot be booked
    assert tc.patch(f"/api/admin/services/{new_id}", json={"is_active": False}).status_code == 200
    public_ids = [s["id"] for s in tc.get("/api/services").json()]
    assert new_id not in public_ids
    assert tc.post(
        "/api/bookings",
        json={
            "service_id": new_id,
            "customer_name": "Disabled Try",
            "customer_phone": "9844455577",
            "booking_date": b_date,
            "slot_time": "15:00",
        },
    ).status_code == 404


def test_demo_reset_restores_services_blocks_and_weekly_off(client, test_password):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    assert _login_admin(tc, test_password).status_code == 200

    # Mutate services, add a block, set weekly off
    tc.post(
        "/api/admin/services",
        json={"name": "Temporary Service", "category": "Spa", "duration_min": 30, "price_inr": 777},
    )
    tc.post(
        "/api/admin/blocks",
        json={"block_date": b_date, "is_full_day": True, "reason": "Temp Holiday"},
    )
    tc.put("/api/admin/weekly-off", json={"closed_weekdays": [0, 6]})

    # Reset demo
    assert tc.post("/api/admin/reset-demo").status_code == 200

    # Everything back to clean defaults
    services = tc.get("/api/admin/services").json()
    assert len(services) == 6
    assert all(s["name"] != "Temporary Service" and s["is_active"] for s in services)

    avail = tc.get("/api/admin/availability").json()
    assert avail["blocks"] == []
    assert all(not d["is_closed"] for d in avail["weekly_off"])

    refs = [b["reference_code"] for b in tc.get("/api/admin/bookings").json()["bookings"]]
    assert "KRA-DEMO01" in refs


def test_admin_contact_urls_strictly_use_placeholder_in_demo_mode(client, test_password):
    tc, settings = client
    b_date = _pick_empty_date(settings).isoformat()
    beard_id = _service_id_by_name(tc, "Beard")
    real_phone = "9876543299"

    created = tc.post(
        "/api/bookings",
        json={
            "service_id": beard_id,
            "customer_name": "Privacy Check",
            "customer_phone": real_phone,
            "booking_date": b_date,
            "slot_time": "14:00",
        },
    )
    assert created.status_code == 201
    ref_code = created.json()["reference_code"]

    assert _login_admin(tc, test_password).status_code == 200
    rows = tc.get("/api/admin/bookings", params={"booking_date": b_date}).json()["bookings"]
    row = next(r for r in rows if r["reference_code"] == ref_code)

    # In DEMO_MODE, NEVER leak real customer phone in call/whatsapp/cancel URLs
    assert real_phone not in row["call_url"]
    assert real_phone not in row["whatsapp_url"]
    assert real_phone not in row["cancel_whatsapp_url"]
    assert row["call_url"] == f"tel:+{settings.demo_whatsapp_number}"
    assert row["whatsapp_url"].startswith(f"https://wa.me/{settings.demo_whatsapp_number}?text=")
    assert row["cancel_whatsapp_url"].startswith(f"https://wa.me/{settings.demo_whatsapp_number}?text=")

    cancel_res = tc.patch(f"/api/admin/bookings/{row['id']}/status", json={"status": "cancelled"}).json()
    assert real_phone not in cancel_res["cancel_whatsapp_url"]
    cancel_msg = parse_qs(urlparse(cancel_res["cancel_whatsapp_url"]).query)["text"][0]
    assert "cancelled" in cancel_msg.lower()
    assert ref_code in cancel_msg


def test_admin_contact_urls_use_real_phone_in_production_mode(make_settings, test_password):
    settings = make_settings(demo_mode=False)
    limiter._storage.reset()
    app = create_app(settings)
    with TestClient(app) as tc:
        b_date = _pick_empty_date(settings).isoformat()
        beard_id = _service_id_by_name(tc, "Beard")
        real_phone = "9876543288"
        tc.post(
            "/api/bookings",
            json={
                "service_id": beard_id,
                "customer_name": "Prod Client",
                "customer_phone": real_phone,
                "booking_date": b_date,
                "slot_time": "14:00",
            },
        )
        assert _login_admin(tc, test_password).status_code == 200
        row = tc.get("/api/admin/bookings", params={"booking_date": b_date}).json()["bookings"][0]
        assert row["call_url"] == f"tel:+{real_phone}"
        assert row["whatsapp_url"].startswith(f"https://wa.me/{real_phone}?text=")
        assert row["cancel_whatsapp_url"].startswith(f"https://wa.me/{real_phone}?text=")


def test_legacy_db_migration_backfills_price_and_name_snapshots(tmp_path):
    import sqlite3
    from app.db import init_schema

    legacy_db = tmp_path / "legacy_snap.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL,
            duration_min INTEGER NOT NULL,
            price_inr INTEGER NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1
        );
        INSERT INTO services (id, name, category, duration_min, price_inr)
        VALUES (1, 'Legacy Cut', 'Hair', 30, 450);

        CREATE TABLE bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference_code TEXT NOT NULL UNIQUE,
            service_id INTEGER NOT NULL,
            customer_name TEXT NOT NULL,
            customer_phone TEXT NOT NULL,
            booking_date TEXT NOT NULL,
            slot_time TEXT NOT NULL,
            start_minute INTEGER NOT NULL,
            end_minute INTEGER NOT NULL,
            duration_min INTEGER NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO bookings (
            reference_code, service_id, customer_name, customer_phone,
            booking_date, slot_time, start_minute, end_minute, duration_min,
            notes, status, created_at, updated_at
        )
        VALUES (
            'KRA-OLD001', 1, 'Old Guest', '9000001234',
            '2026-12-30', '10:00', 600, 630, 30,
            '', 'confirmed', '2026-12-20T00:00:00+00:00', '2026-12-20T00:00:00+00:00'
        );
        """
    )
    init_schema(conn)
    row = conn.execute(
        "SELECT service_name_snapshot, price_inr_snapshot FROM bookings WHERE reference_code = 'KRA-OLD001'"
    ).fetchone()
    conn.close()
    assert row["service_name_snapshot"] == "Legacy Cut"
    assert row["price_inr_snapshot"] == 450
