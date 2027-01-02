"""Comprehensive v3 test suite: 2-floor zones, seat+staff conflicts, MAX_SEATS, RBAC, leave & privacy."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.db import connect_db, init_database
from app.limiter import limiter
from app.main import create_app
from app.schemas import BookingCreate
from app.services.booking_service import SlotConflictError, create_booking
from app.time_utils import get_local_today


def _empty_date(settings, offset_days: int = 5) -> date:
    return get_local_today(settings.app_timezone) + timedelta(days=offset_days)


def _service_by_keyword(tc: TestClient, keyword: str) -> dict:
    for svc in tc.get("/api/services").json():
        if keyword.lower() in svc["name"].lower():
            return svc
    raise AssertionError(f"Service matching {keyword!r} not found")


def _seat_by_name(tc: TestClient, name: str) -> dict:
    for seat in tc.get("/api/seats").json():
        if seat["name"].lower() == name.lower():
            return seat
    raise AssertionError(f"Seat {name!r} not found")


def _staff_by_name(tc: TestClient, keyword: str) -> dict:
    for st in tc.get("/api/staff").json():
        if keyword.lower() in st["name"].lower():
            return st
    raise AssertionError(f"Staff matching {keyword!r} not found")


def _login(tc: TestClient, username: str, password: str):
    return tc.post("/api/admin/login", json={"username": username, "password": password})


def test_health_and_security_headers(client):
    tc, _ = client
    res = tc.get("/api/health")
    assert res.status_code == 200
    assert res.json()["demo_mode"] is True
    assert res.json()["timezone"] == "Asia/Kolkata"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    csp = res.headers["content-security-policy"]
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp


def test_pages_render_demo_banner_and_staff_directory(client, test_password, manager_password, staff_password):
    tc, _ = client
    home = tc.get("/")
    assert home.status_code == 200
    assert "DEMO ONLY" in home.text
    assert "floor-map.js?v=13" in home.text
    assert "Our Team" in home.text

    staff_page = tc.get("/staff")
    assert staff_page.status_code == 200
    for name in ("Rohan Mehta", "Kabir Shaikh", "Vikram Joshi", "Priya Nair", "Ananya Deshmukh"):
        assert name in staff_page.text

    portal = tc.get("/admin")
    assert portal.status_code == 200
    assert "DEMO PORTAL" in portal.text
    assert test_password in portal.text
    assert manager_password in portal.text
    assert staff_password in portal.text


def test_zone_routing_enforced(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    tattoo = _service_by_keyword(tc, "Fine-Line Tattoo")
    bridal = _service_by_keyword(tc, "Bridal")

    chair1 = _seat_by_name(tc, "Chair 1")
    studio_a = _seat_by_name(tc, "Studio A")
    suite4 = _seat_by_name(tc, "Suite 4")

    # Quick service on tattoo pod -> 422
    r1 = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": studio_a["id"],
        "customer_name": "Wrong Zone", "customer_phone": "9000100001",
        "booking_date": b_date, "slot_time": "10:00",
    })
    assert r1.status_code == 422

    # Tattoo service on quick chair -> 422
    r2 = tc.post("/api/bookings", json={
        "service_id": tattoo["id"], "seat_id": chair1["id"],
        "customer_name": "Wrong Zone Two", "customer_phone": "9000100002",
        "booking_date": b_date, "slot_time": "10:00",
    })
    assert r2.status_code == 422

    # 3-hr bridal makeup on quick chair -> 422
    r3 = tc.post("/api/bookings", json={
        "service_id": bridal["id"], "seat_id": chair1["id"],
        "customer_name": "Wrong Zone Three", "customer_phone": "9000100003",
        "booking_date": b_date, "slot_time": "10:00",
    })
    assert r3.status_code == 422

    # Correct zone succeeds
    ok = tc.post("/api/bookings", json={
        "service_id": bridal["id"], "seat_id": suite4["id"],
        "customer_name": "Right Suite", "customer_phone": "9000100004",
        "booking_date": b_date, "slot_time": "10:00",
    })
    assert ok.status_code == 201
    assert ok.json()["seat_name"] == "Suite 4"


def test_simultaneous_multi_floor_bookings_succeed(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    tattoo = _service_by_keyword(tc, "Fine-Line Tattoo")
    bridal = _service_by_keyword(tc, "Bridal")

    chair1 = _seat_by_name(tc, "Chair 1")
    studio_a = _seat_by_name(tc, "Studio A")
    suite4 = _seat_by_name(tc, "Suite 4")

    rohan = _staff_by_name(tc, "Rohan")
    vikram = _staff_by_name(tc, "Vikram")
    priya = _staff_by_name(tc, "Priya")

    for svc, seat, st, phone in (
        (haircut, chair1, rohan, "9000200001"),
        (tattoo, studio_a, vikram, "9000200002"),
        (bridal, suite4, priya, "9000200003"),
    ):
        res = tc.post("/api/bookings", json={
            "service_id": svc["id"], "seat_id": seat["id"], "staff_id": st["id"],
            "customer_name": f"Guest {seat['name']}", "customer_phone": phone,
            "booking_date": b_date, "slot_time": "11:00",
        })
        assert res.status_code == 201, res.text


def test_same_seat_overlap_blocked_even_with_different_staff(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    beard = _service_by_keyword(tc, "Beard")
    chair1 = _seat_by_name(tc, "Chair 1")
    rohan = _staff_by_name(tc, "Rohan")
    kabir = _staff_by_name(tc, "Kabir")

    r1 = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": chair1["id"], "staff_id": rohan["id"],
        "customer_name": "First", "customer_phone": "9000300001",
        "booking_date": b_date, "slot_time": "12:00",
    })
    assert r1.status_code == 201

    # Different staff on same chair during overlap [12:00, 12:45) must fail
    r2 = tc.post("/api/bookings", json={
        "service_id": beard["id"], "seat_id": chair1["id"], "staff_id": kabir["id"],
        "customer_name": "Second", "customer_phone": "9000300002",
        "booking_date": b_date, "slot_time": "12:30",
    })
    assert r2.status_code == 409


def test_strict_service_staff_specialization(client):
    tc, _ = client
    staff_all = tc.get("/api/staff").json()
    haircut = _service_by_keyword(tc, "Haircut")
    tattoo = _service_by_keyword(tc, "Fine-Line Tattoo")
    bridal = _service_by_keyword(tc, "Bridal")
    nails = _service_by_keyword(tc, "Nail Extensions")

    hair_staff = {s["name"] for s in staff_all if haircut["id"] in s["service_ids"]}
    tattoo_staff = {s["name"] for s in staff_all if tattoo["id"] in s["service_ids"]}
    bridal_staff = {s["name"] for s in staff_all if bridal["id"] in s["service_ids"]}
    nail_staff = {s["name"] for s in staff_all if nails["id"] in s["service_ids"]}

    assert hair_staff == {"Rohan Mehta", "Kabir Shaikh"}
    assert tattoo_staff == {"Vikram Joshi"}
    assert bridal_staff == {"Priya Nair"}
    assert nail_staff == {"Ananya Deshmukh"}


def test_same_staff_double_chair_overlap_blocked(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    rohan = _staff_by_name(tc, "Rohan")
    chair1 = _seat_by_name(tc, "Chair 1")
    chair2 = _seat_by_name(tc, "Chair 2")

    r1 = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": chair1["id"], "staff_id": rohan["id"],
        "customer_name": "Chair 1 Guest", "customer_phone": "9000400001",
        "booking_date": b_date, "slot_time": "13:00",
    })
    assert r1.status_code == 201

    # Rohan cannot handle Chair 2 during overlapping [13:00, 13:45)
    r2 = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": chair2["id"], "staff_id": rohan["id"],
        "customer_name": "Chair 2 Guest", "customer_phone": "9000400002",
        "booking_date": b_date, "slot_time": "13:30",
    })
    assert r2.status_code == 409

    # Back-to-back at 14:00 succeeds
    r3 = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": chair2["id"], "staff_id": rohan["id"],
        "customer_name": "After Cut", "customer_phone": "9000400003",
        "booking_date": b_date, "slot_time": "14:00",
    })
    assert r3.status_code == 201


def test_concurrent_same_staff_two_chairs_only_one_wins(client):
    tc, settings = client
    b_date = _empty_date(settings)
    tattoo = _service_by_keyword(tc, "Fine-Line Tattoo")
    studio_a = _seat_by_name(tc, "Studio A")
    studio_b = _seat_by_name(tc, "Studio B")
    vikram = _staff_by_name(tc, "Vikram")

    payloads = [
        BookingCreate(
            service_id=tattoo["id"], seat_id=studio_a["id"], staff_id=vikram["id"],
            customer_name="Race A", customer_phone="9000500001", booking_date=b_date, slot_time="11:00",
        ),
        BookingCreate(
            service_id=tattoo["id"], seat_id=studio_b["id"], staff_id=vikram["id"],
            customer_name="Race B", customer_phone="9000500002", booking_date=b_date, slot_time="11:30",
        ),
    ]

    def _run(pl: BookingCreate) -> str:
        conn = connect_db(settings)
        try:
            create_booking(conn, settings, pl)
            return "ok"
        except SlotConflictError:
            return "conflict"
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(_run, payloads))
    assert results == ["conflict", "ok"]


def test_unqualified_staff_rejected(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    bridal = _service_by_keyword(tc, "Bridal")
    vikram = _staff_by_name(tc, "Vikram")  # Tattoo specialist only

    res = tc.post("/api/bookings", json={
        "service_id": bridal["id"], "staff_id": vikram["id"],
        "customer_name": "Invalid Staff", "customer_phone": "9000600001",
        "booking_date": b_date, "slot_time": "10:00",
    })
    assert res.status_code == 422


def test_floor_availability_api_returns_live_states(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    chair1 = _seat_by_name(tc, "Chair 1")

    tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": chair1["id"],
        "customer_name": "Chair1 Holder", "customer_phone": "9000700001",
        "booking_date": b_date, "slot_time": "12:00",
    })

    res = tc.get("/api/floor-availability", params={
        "booking_date": b_date, "slot_time": "12:00", "service_id": haircut["id"],
    })
    assert res.status_code == 200
    seats = {s["name"]: s for s in res.json()["seats"]}
    assert len(seats) == 10
    assert seats["Chair 1"]["status"] == "booked"
    assert seats["Chair 2"]["status"] == "available"
    assert seats["Studio A"]["status"] == "wrong_zone"
    assert seats["Suite 4"]["status"] == "wrong_zone"


def test_booking_past_closing_time_rejected(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    bridal = _service_by_keyword(tc, "Bridal")  # 180 min; closing is 20:00
    res = tc.post("/api/bookings", json={
        "service_id": bridal["id"], "customer_name": "Late Bridal",
        "customer_phone": "9000800001", "booking_date": b_date, "slot_time": "18:00",
    })
    assert res.status_code == 422


def test_asia_kolkata_timezone_handles_utc_server_clock(make_settings, monkeypatch):
    fake_ist_now = datetime(2026, 12, 26, 10, 45, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    monkeypatch.setattr("app.services.booking_service.get_local_now", lambda _: fake_ist_now)
    monkeypatch.setattr("app.time_utils.get_local_now", lambda _: fake_ist_now)

    settings = make_settings(demo_mode=False)
    limiter._storage.reset()
    with TestClient(create_app(settings)) as tc:
        haircut = _service_by_keyword(tc, "Haircut")
        res = tc.get("/api/slots", params={"booking_date": "2026-12-26", "service_id": haircut["id"]})
        assert res.status_code == 200
        slot_map = {s["time"]: s for s in res.json()["slots"]}
        assert slot_map["10:30"]["available"] is False
        assert slot_map["10:30"]["reason"] == "past"
        assert slot_map["11:00"]["available"] is True


def test_seat_specific_and_staff_specific_blocks(client, test_password):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    chair1 = _seat_by_name(tc, "Chair 1")
    chair2 = _seat_by_name(tc, "Chair 2")
    rohan = _staff_by_name(tc, "Rohan")
    kabir = _staff_by_name(tc, "Kabir")

    assert _login(tc, "admin", test_password).status_code == 200

    # Block Chair 1 only
    b1 = tc.post("/api/admin/blocks", json={
        "scope_type": "seat", "seat_id": chair1["id"],
        "block_date": b_date, "start_time": "11:00", "end_time": "13:00", "reason": "Repair",
    })
    assert b1.status_code == 201

    # Block Rohan only
    b2 = tc.post("/api/admin/blocks", json={
        "scope_type": "staff", "staff_id": rohan["id"],
        "block_date": b_date, "is_full_day": True, "reason": "Training",
    })
    assert b2.status_code == 201

    # Chair 1 blocked
    assert tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": chair1["id"], "staff_id": kabir["id"],
        "customer_name": "Blocked Chair", "customer_phone": "9000900001",
        "booking_date": b_date, "slot_time": "11:30",
    }).status_code == 409

    # Rohan blocked everywhere
    assert tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": chair2["id"], "staff_id": rohan["id"],
        "customer_name": "Blocked Staff", "customer_phone": "9000900002",
        "booking_date": b_date, "slot_time": "11:30",
    }).status_code == 409

    # Chair 2 + Kabir still succeeds!
    assert tc.post("/api/bookings", json={
        "service_id": haircut["id"], "seat_id": chair2["id"], "staff_id": kabir["id"],
        "customer_name": "Open Combo", "customer_phone": "9000900003",
        "booking_date": b_date, "slot_time": "11:30",
    }).status_code == 201


def test_max_seats_hard_cap_enforced_by_env(client, test_password):
    tc, _ = client
    assert _login(tc, "admin", test_password).status_code == 200
    seats_resp = tc.get("/api/admin/seats").json()
    assert seats_resp["max_seats"] == 10
    assert seats_resp["total_count"] == 10

    over_cap = tc.post("/api/admin/seats", json={
        "name": "Chair 11", "floor_number": 1, "seat_zone": "quick",
        "zone_label": "Extra", "spot_label": "Overflow",
    })
    assert over_cap.status_code == 403
    assert "Seat limit reached" in over_cap.json()["detail"]


def test_rbac_manager_restrictions_and_permission_revoke(client, test_password, manager_password):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    bk = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "customer_name": "Mgr Test",
        "customer_phone": "9001000001", "booking_date": b_date, "slot_time": "10:00",
    }).json()

    # Log in as manager
    assert _login(tc, "manager", manager_password).status_code == 200
    mgr_me = tc.get("/api/admin/me").json()
    assert mgr_me["role"] == "manager"

    # Admin-only endpoints strictly blocked for manager (including blocks, weekly-off & analytics!)
    assert tc.get("/api/admin/analytics").status_code == 403
    assert tc.post("/api/admin/services", json={
        "name": "Mgr Hack", "category": "Hair", "seat_zone": "quick",
        "duration_min": 30, "price_inr": 100,
    }).status_code == 403
    assert tc.post("/api/admin/seats", json={
        "name": "Illegal Chair", "floor_number": 1, "seat_zone": "quick",
    }).status_code == 403
    assert tc.post("/api/admin/blocks", json={
        "scope_type": "salon", "block_date": b_date, "is_full_day": True, "reason": "Mgr Try",
    }).status_code == 403
    assert tc.put("/api/admin/weekly-off", json={"closed_weekdays": [0]}).status_code == 403
    assert tc.get("/api/admin/users").status_code == 403
    assert tc.post("/api/admin/reset-demo").status_code == 403

    # Manager can confirm booking initially
    all_b = tc.get("/api/admin/bookings").json()["bookings"]
    target = next(x for x in all_b if x["reference_code"] == bk["reference_code"])
    assert tc.patch(f"/api/admin/bookings/{target['id']}/status", json={"status": "confirmed"}).status_code == 200

    # Admin revokes manager's can_cancel_bookings
    tc.post("/api/admin/logout")
    _login(tc, "admin", test_password)
    users = tc.get("/api/admin/users").json()
    mgr_user = next(u for u in users if u["username"] == "manager")
    rev = tc.patch(f"/api/admin/users/{mgr_user['id']}", json={
        "permissions": {"can_cancel_bookings": False},
    })
    assert rev.status_code == 200

    # Switch back to manager -> revoked permission immediately returns 403
    tc.post("/api/admin/logout")
    _login(tc, "manager", manager_password)
    assert tc.patch(f"/api/admin/bookings/{target['id']}/status", json={"status": "cancelled"}).status_code == 403


def test_rbac_staff_isolation_and_completion_rules(client, test_password, staff_password):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    rohan = _staff_by_name(tc, "Rohan")
    kabir = _staff_by_name(tc, "Kabir")

    r_rohan = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "staff_id": rohan["id"],
        "customer_name": "Rohan Client", "customer_phone": "9001100001",
        "booking_date": b_date, "slot_time": "10:00",
    }).json()
    r_kabir = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "staff_id": kabir["id"],
        "customer_name": "Kabir Client", "customer_phone": "9001100002",
        "booking_date": b_date, "slot_time": "10:00",
    }).json()

    # Admin confirms Rohan's booking so staff can mark it completed
    _login(tc, "admin", test_password)
    all_b = tc.get("/api/admin/bookings").json()["bookings"]
    rohan_bk = next(x for x in all_b if x["reference_code"] == r_rohan["reference_code"])
    kabir_bk = next(x for x in all_b if x["reference_code"] == r_kabir["reference_code"])
    tc.patch(f"/api/admin/bookings/{rohan_bk['id']}/status", json={"status": "confirmed"})
    tc.post("/api/admin/logout")

    # Log in as Rohan (staff)
    assert _login(tc, "rohan", staff_password).status_code == 200
    staff_list = tc.get("/api/admin/bookings").json()["bookings"]
    refs = {x["reference_code"] for x in staff_list}
    assert r_rohan["reference_code"] in refs
    assert r_kabir["reference_code"] not in refs

    # Staff cannot touch Kabir's booking
    assert tc.patch(f"/api/admin/bookings/{kabir_bk['id']}/status", json={"status": "completed"}).status_code == 404
    # Staff cannot cancel or confirm
    assert tc.patch(f"/api/admin/bookings/{rohan_bk['id']}/status", json={"status": "cancelled"}).status_code == 403
    # Staff can mark own confirmed booking completed
    assert tc.patch(f"/api/admin/bookings/{rohan_bk['id']}/status", json={"status": "completed"}).status_code == 200


def test_firing_staff_revokes_login_and_hides_from_booking(client, test_password, staff_password):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    rohan = _staff_by_name(tc, "Rohan")
    haircut = _service_by_keyword(tc, "Haircut")

    _login(tc, "admin", test_password)
    with TestClient(tc.app) as staff_tc:
        assert _login(staff_tc, "rohan", staff_password).status_code == 200
        assert staff_tc.get("/api/admin/me").status_code == 200

        # Admin removes/fires Rohan -> hides from public API AND revokes active cookie immediately!
        rem = tc.patch(f"/api/admin/staff/{rohan['id']}", json={"is_active": False})
        assert rem.status_code == 200
        assert staff_tc.get("/api/admin/me").status_code == 401

    public_names = {s["name"] for s in tc.get("/api/staff").json()}
    assert "Rohan Mehta" not in public_names
    book_fired = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "staff_id": rohan["id"],
        "customer_name": "Fired Try", "customer_phone": "9001900001",
        "booking_date": b_date, "slot_time": "10:00",
    })
    assert book_fired.status_code == 404


def test_demo_role_password_sync_on_startup(make_settings):
    s1 = make_settings(demo_manager_hint_password="OldMgrPass!1", demo_staff_hint_password="OldStaffPass!1")
    limiter._storage.reset()
    with TestClient(create_app(s1)) as tc1:
        assert _login(tc1, "manager", "OldMgrPass!1").status_code == 200
        assert _login(tc1, "rohan", "OldStaffPass!1").status_code == 200

    # Restarting with new env passwords immediately updates demo user hashes
    s2 = make_settings(demo_manager_hint_password="NewMgrPass!2", demo_staff_hint_password="NewStaffPass!2")
    limiter._storage.reset()
    with TestClient(create_app(s2)) as tc2:
        assert _login(tc2, "manager", "OldMgrPass!1").status_code == 401
        assert _login(tc2, "manager", "NewMgrPass!2").status_code == 200
        assert _login(tc2, "rohan", "NewStaffPass!2").status_code == 200


def test_user_disable_and_admin_self_lockout_guard(client, test_password, staff_password):
    tc, _ = client
    _login(tc, "admin", test_password)
    me = tc.get("/api/admin/me").json()
    # Admin cannot disable themselves
    assert tc.patch(f"/api/admin/users/{me['id']}", json={"is_active": False}).status_code == 400

    users = tc.get("/api/admin/users").json()
    rohan_user = next(u for u in users if u["username"] == "rohan")

    # Create a separate staff client session
    with TestClient(tc.app) as staff_tc:
        assert _login(staff_tc, "rohan", staff_password).status_code == 200
        assert staff_tc.get("/api/admin/me").status_code == 200

        # Admin disables rohan -> existing cookie revoked immediately!
        assert tc.patch(f"/api/admin/users/{rohan_user['id']}", json={"is_active": False}).status_code == 200
        assert staff_tc.get("/api/admin/me").status_code == 401


def test_leave_request_approval_blocks_staff_and_is_idempotent(client, manager_password, staff_password):
    tc, settings = client
    b_date = _empty_date(settings, offset_days=7).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    rohan = _staff_by_name(tc, "Rohan")
    kabir = _staff_by_name(tc, "Kabir")

    # Staff submits leave request
    assert _login(tc, "rohan", staff_password).status_code == 200
    lr = tc.post("/api/admin/leave-requests", json={
        "leave_date": b_date, "is_full_day": True, "reason": "Medical checkup",
    })
    assert lr.status_code == 201
    leave_id = lr.json()["id"]
    tc.post("/api/admin/logout")

    # Manager approves leave
    assert _login(tc, "manager", manager_password).status_code == 200
    app_res = tc.patch(f"/api/admin/leave-requests/{leave_id}", json={
        "status": "approved", "manager_response": "Take care!",
    })
    assert app_res.status_code == 200
    assert app_res.json()["created_block_id"] is not None

    # Second review must fail with 409 (idempotent!)
    dup = tc.patch(f"/api/admin/leave-requests/{leave_id}", json={
        "status": "rejected", "manager_response": "Oops",
    })
    assert dup.status_code == 409

    # Rohan is blocked that day; Kabir stays bookable
    assert tc.post("/api/bookings", json={
        "service_id": haircut["id"], "staff_id": rohan["id"],
        "customer_name": "Blocked Rohan", "customer_phone": "9001200001",
        "booking_date": b_date, "slot_time": "10:00",
    }).status_code == 409
    assert tc.post("/api/bookings", json={
        "service_id": haircut["id"], "staff_id": kabir["id"],
        "customer_name": "Open Kabir", "customer_phone": "9001200002",
        "booking_date": b_date, "slot_time": "10:00",
    }).status_code == 201


def test_manager_note_hidden_from_public_tracking_and_lookup(client, manager_password):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    created = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "customer_name": "Secret Note Guest",
        "customer_phone": "9001300001", "booking_date": b_date, "slot_time": "15:00",
    }).json()

    _login(tc, "manager", manager_password)
    row = next(x for x in tc.get("/api/admin/bookings").json()["bookings"] if x["reference_code"] == created["reference_code"])
    upd = tc.patch(f"/api/admin/bookings/{row['id']}/assign", json={"manager_note": "INTERNAL VIP CHECK"})
    assert upd.status_code == 200
    assert upd.json()["manager_note"] == "INTERNAL VIP CHECK"

    track_res = tc.get("/api/bookings/track", params={"ref": created["reference_code"], "token": created["track_token"]})
    assert track_res.status_code == 200
    assert "manager_note" not in track_res.json()
    assert "INTERNAL VIP CHECK" not in track_res.text

    lookup_res = tc.post("/api/bookings/lookup", json={"reference_code": created["reference_code"], "customer_phone": "9001300001"})
    assert lookup_res.status_code == 200
    assert "INTERNAL VIP CHECK" not in lookup_res.text


def test_demo_privacy_masked_and_placeholder_across_all_three_roles(client, test_password, manager_password, staff_password):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    rohan = _staff_by_name(tc, "Rohan")
    real_phone = "9876543210"
    created = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "staff_id": rohan["id"],
        "customer_name": "Privacy Guest", "customer_phone": real_phone,
        "booking_date": b_date, "slot_time": "10:30",
    }).json()

    for user, pw in (("admin", test_password), ("manager", manager_password), ("rohan", staff_password)):
        tc.post("/api/admin/logout")
        assert _login(tc, user, pw).status_code == 200
        rows = tc.get("/api/admin/bookings").json()["bookings"]
        row = next(x for x in rows if x["reference_code"] == created["reference_code"])
        assert row["customer_phone"] == "******3210"
        assert row["call_url"] == "tel:+910000000000"
        assert row["whatsapp_url"].startswith("https://wa.me/910000000000?")
        assert real_phone not in row["whatsapp_url"]
        assert real_phone not in row["cancel_whatsapp_url"]


def test_max_two_active_bookings_per_phone_and_normalization(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")

    r1 = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "customer_name": "Cap 1",
        "customer_phone": "9812345678", "booking_date": b_date, "slot_time": "10:00",
    })
    r2 = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "customer_name": "Cap 2",
        "customer_phone": "+91 98123-45678", "booking_date": b_date, "slot_time": "11:00",
    })
    r3 = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "customer_name": "Cap 3",
        "customer_phone": "+919812345678", "booking_date": b_date, "slot_time": "12:00",
    })
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r3.status_code == 409


def test_full_demo_reset_restores_v3_defaults(client, test_password):
    tc, _ = client
    assert _login(tc, "admin", test_password).status_code == 200
    tc.post("/api/admin/services", json={
        "name": "Temp Custom", "category": "Hair", "seat_zone": "quick",
        "duration_min": 30, "price_inr": 999,
    })
    res = tc.post("/api/admin/reset-demo")
    assert res.status_code == 200

    assert len(tc.get("/api/services").json()) == 9
    assert len(tc.get("/api/seats").json()) == 10
    assert len(tc.get("/api/staff").json()) == 5
    avail = tc.get("/api/admin/availability").json()
    assert all(not d["is_closed"] for d in avail["weekly_off"])
    assert avail["blocks"] == []
    assert len(tc.get("/api/admin/users").json()) == 3


def test_admin_service_crud_and_snapshot_immutability(client, test_password):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    old_price = haircut["price_inr"]

    created = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "customer_name": "Snapshot Guest",
        "customer_phone": "9001400001", "booking_date": b_date, "slot_time": "16:00",
    }).json()

    _login(tc, "admin", test_password)
    upd = tc.patch(f"/api/admin/services/{haircut['id']}", json={"price_inr": old_price + 500})
    assert upd.status_code == 200

    track = tc.get("/api/bookings/track", params={"ref": created["reference_code"], "token": created["track_token"]}).json()
    assert track["price_inr"] == old_price


def test_legacy_v2_db_migration_preserves_bookings_and_drops_old_index(make_settings):
    settings = make_settings(demo_mode=False)
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    raw_conn = sqlite3.connect(str(settings.database_path))
    raw_conn.executescript(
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
        CREATE UNIQUE INDEX idx_unique_active_slot ON bookings(booking_date, slot_time) WHERE status != 'cancelled';
        CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO services (name, category, duration_min, price_inr, description, is_active)
        VALUES ('Signature Haircut & Styling', 'Hair', 45, 650, 'Old cut', 1);
        INSERT INTO bookings (reference_code, service_id, customer_name, customer_phone, booking_date, slot_time, start_minute, end_minute, duration_min, status, created_at, updated_at)
        VALUES ('KRA-LEGACY1', 1, 'Legacy Guest', '9800000001', '2027-02-10', '11:00', 660, 705, 45, 'confirmed', '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00');
        INSERT INTO app_meta (key, value) VALUES ('last_reset_at', '2026-12-01T00:00:00+00:00');
        """
    )
    raw_conn.commit()
    raw_conn.close()

    init_database(settings)
    conn = connect_db(settings)
    try:
        indexes = {row["name"] for row in conn.execute("PRAGMA index_list(bookings)").fetchall()}
        assert "idx_unique_active_slot" not in indexes
        assert "idx_unique_active_seat_slot" in indexes
        assert "idx_unique_active_staff_slot" in indexes
        row = conn.execute("SELECT seat_id, staff_id, price_inr_snapshot FROM bookings WHERE reference_code = 'KRA-LEGACY1'").fetchone()
        assert row["seat_id"] is not None
        assert row["staff_id"] is not None
        assert row["price_inr_snapshot"] == 650
    finally:
        conn.close()


def test_production_mode_hides_all_hints_and_seeds_only_admin(make_settings, test_password):
    settings = make_settings(
        demo_mode=False,
        demo_login_hint_password="",
        demo_manager_hint_password="",
        demo_staff_hint_password="",
    )
    limiter._storage.reset()
    with TestClient(create_app(settings)) as tc:
        portal = tc.get("/admin")
        assert "Demo Login Accounts" not in portal.text
        assert test_password not in portal.text
        assert _login(tc, "admin", test_password).status_code == 200
        assert len(tc.get("/api/admin/users").json()) == 1
        assert tc.post("/api/admin/reset-demo").status_code == 403


def test_magic_tracking_link_phone_lookup_and_self_cancel(client):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    created = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "customer_name": "Track Guest",
        "customer_phone": "9001500001", "booking_date": b_date, "slot_time": "13:00",
    }).json()
    assert "seat_name" in created
    assert "floor" in created
    assert "staff_name" in created

    track = tc.get("/api/bookings/track", params={"ref": created["reference_code"], "token": created["track_token"]})
    assert track.status_code == 200
    assert track.json()["seat_name"] == created["seat_name"]

    cancel = tc.post("/api/bookings/cancel", json={
        "reference_code": created["reference_code"], "token": created["track_token"],
    })
    assert cancel.status_code == 200
    assert cancel.json()["status"] == "cancelled"


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"customer_name": "A", "customer_phone": "9001600001", "slot_time": "10:00"},
        {"customer_name": "Valid", "customer_phone": "12345", "slot_time": "10:00"},
        {"customer_name": "Valid", "customer_phone": "9001600001", "slot_time": "25:00"},
    ],
)
def test_invalid_inputs_rejected(client, bad_payload):
    tc, settings = client
    haircut = _service_by_keyword(tc, "Haircut")
    payload = {
        "service_id": haircut["id"],
        "booking_date": _empty_date(settings).isoformat(),
        **bad_payload,
    }
    res = tc.post("/api/bookings", json=payload)
    assert res.status_code == 422


def test_session_cookie_has_no_max_age(client, test_password):
    tc, _ = client
    res = _login(tc, "admin", test_password)
    assert res.status_code == 200
    set_cookie = res.headers.get("set-cookie", "").lower()
    assert "kora_admin_session=" in set_cookie
    assert "httponly" in set_cookie
    assert "max-age=" not in set_cookie
    assert "expires=" not in set_cookie


def test_admin_analytics_completed_clients_and_revenue(client, test_password, manager_password):
    tc, settings = client
    today_str = get_local_today(settings.app_timezone).isoformat()
    beard = _service_by_keyword(tc, "Beard")
    piercing = _service_by_keyword(tc, "Piercing")

    # Complete 2 bookings on tomorrow/today using admin status update on existing demo rows
    _login(tc, "admin", test_password)
    demo_rows = tc.get("/api/admin/bookings").json()["bookings"]
    demo_today = [b for b in demo_rows if b["booking_date"] == today_str and b["status"] != "cancelled"][:2]
    expected_rev = 0
    for row in demo_today:
        assert tc.patch(f"/api/admin/bookings/{row['id']}/status", json={"status": "completed"}).status_code == 200
        expected_rev += int(row["price_inr"])

    analytics = tc.get("/api/admin/analytics")
    assert analytics.status_code == 200
    data = analytics.json()
    assert data["today_completed_clients"] == len(demo_today)
    assert data["today_revenue_inr"] == expected_rev
    assert data["monthly_completed_clients"] >= len(demo_today)
    assert data["monthly_revenue_inr"] >= expected_rev
    assert {z["seat_zone"] for z in data["zone_breakdown"]} == {"quick", "tattoo", "lounge"}
    assert len(data["staff_performance"]) == 5

    # Manager cannot read owner analytics
    tc.post("/api/admin/logout")
    _login(tc, "manager", manager_password)
    assert tc.get("/api/admin/analytics").status_code == 403


def test_google_review_url_returned_only_when_completed(client, test_password):
    tc, settings = client
    b_date = _empty_date(settings).isoformat()
    haircut = _service_by_keyword(tc, "Haircut")
    created = tc.post("/api/bookings", json={
        "service_id": haircut["id"], "customer_name": "Review Guest",
        "customer_phone": "9001800001", "booking_date": b_date, "slot_time": "14:00",
    }).json()

    # Pending -> no review URL yet
    t1 = tc.get("/api/bookings/track", params={"ref": created["reference_code"], "token": created["track_token"]}).json()
    assert t1["google_review_url"] is None

    # Complete -> review URL appears + demo-safe WhatsApp review link exists
    _login(tc, "admin", test_password)
    row = next(x for x in tc.get("/api/admin/bookings").json()["bookings"] if x["reference_code"] == created["reference_code"])
    upd = tc.patch(f"/api/admin/bookings/{row['id']}/status", json={"status": "completed"})
    assert upd.status_code == 200
    assert upd.json()["review_whatsapp_url"].startswith("https://wa.me/910000000000?")

    t2 = tc.get("/api/bookings/track", params={"ref": created["reference_code"], "token": created["track_token"]}).json()
    assert t2["google_review_url"] == "https://maps.google.com/?q=Kora+Demo+Review"


def test_booking_rate_limit_enforced(make_settings):
    settings = make_settings(booking_rate_limit="2/minute")
    limiter._storage.reset()
    with TestClient(create_app(settings)) as tc:
        haircut = _service_by_keyword(tc, "Haircut")
        b_date = _empty_date(settings).isoformat()
        statuses = []
        for idx, slot in enumerate(("10:00", "11:00", "12:00")):
            r = tc.post("/api/bookings", json={
                "service_id": haircut["id"], "customer_name": f"RL {idx}",
                "customer_phone": f"900170000{idx}", "booking_date": b_date, "slot_time": slot,
            })
            statuses.append(r.status_code)
        assert 429 in statuses
