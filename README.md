# Kora Hair & Skin (Demo Salon)

Mobile-first salon appointment booking demo built with **FastAPI + SQLite + Jinja2** for showcasing reliable, clean booking systems on `salon.buildwithpaddy.dev`.

## Features Included (v1)
- **Mobile-first customer page (`/`)**: services by category, duration-aware time slots, minimal form, and post-booking **`wa.me` pre-filled link** (user presses Send manually — *not* claimed as automatic WhatsApp).
- **Single-chair atomic overlap protection**: SQLite `BEGIN IMMEDIATE` write transactions block overlapping intervals (e.g. a 90-min service at `10:00` blocks `10:30` and `11:00`) and bookings ending past closing time. Cancelling frees the full duration automatically.
- **`Asia/Kolkata` timezone accuracy**: `ZoneInfo("Asia/Kolkata")` + `tzdata` ensures "today" and past-slot cutoffs stay accurate even when hosted on a UTC server.
- **Login-protected admin dashboard (`/admin`)**: stdlib `scrypt` password hashing, HMAC-signed `HttpOnly` cookie session, booking filters, status transitions, un-cancel overlap guard.
- **Public demo safety guardrails**:
  - Permanent demo disclaimer banner on both `/` and `/admin`
  - Env-driven login hint shown **only** when `DEMO_MODE=true` and `DEMO_LOGIN_HINT_PASSWORD` is set
  - Customer phone numbers **masked** (`******0001`) in admin responses when `DEMO_MODE=true`
  - Periodic automatic DB reset (`DEMO_RESET_MINUTES`) + manual reset button in demo mode
  - `DEMO_WHATSAPP_NUMBER` defaults to non-real placeholder `910000000000`
- **Security basics**: Pydantic V2 validation, SlowAPI rate limiting, strict CSP and security headers, zero hardcoded secrets.

## Quick Local Setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Generate strong secrets for `.env`:
```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
python -m app.auth "ChooseAStrongDemoPassword"
```

Paste the values into `.env` (`SESSION_SECRET`, `ADMIN_PASSWORD_HASH`, and optionally `DEMO_LOGIN_HINT_PASSWORD` for demo mode), then run:
```powershell
uvicorn app.main:app --reload
```

Open:
- Customer page: `http://127.0.0.1:8000/`
- Admin panel: `http://127.0.0.1:8000/admin`
- Swagger API docs (demo mode only): `http://127.0.0.1:8000/api/docs`

## Run Automated Tests

```powershell
python -m pytest -v
```

## Live Demo & Deployment Notes
- Start command on hosts (Render/Railway/Fly/VPS):
  ```text
  uvicorn app.main:get_app --factory --host 0.0.0.0 --port $PORT
  ```
- Set `COOKIE_SECURE=true` once HTTPS is active on `salon.buildwithpaddy.dev`.
- Keep `DEMO_WHATSAPP_NUMBER=910000000000` on the public demo to prevent spam; swap to a client's real business number in `.env` when deploying for a paying client (and set `DEMO_MODE=false` so phone numbers are unmasked and auto-reset/login hint are disabled).
- Check hosting provider terms for commercial use, and open the link once before walking into a shop if using a free tier that sleeps when idle.
