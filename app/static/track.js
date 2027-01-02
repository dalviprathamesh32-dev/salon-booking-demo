(() => {
  "use strict";

  const state = {
    mode: "lookup", // "token" | "phone"
    ref: "",
    token: "",
    phone: "",
    currentBooking: null,
  };

  const el = {
    header: document.getElementById("site-header"),
    lookupView: document.getElementById("lookup-view"),
    lookupForm: document.getElementById("lookup-form"),
    lookupRef: document.getElementById("lookup-ref"),
    lookupPhone: document.getElementById("lookup-phone"),
    lookupError: document.getElementById("lookup-error"),
    lookupBtn: document.getElementById("lookup-btn"),
    lookupBtnText: document.getElementById("lookup-btn-text"),
    lookupSpinner: document.getElementById("lookup-spinner"),
    statusView: document.getElementById("status-view"),
    serviceName: document.getElementById("track-service-name"),
    refLine: document.getElementById("track-ref-line"),
    statusBadge: document.getElementById("track-status-badge"),
    stepper: document.getElementById("track-stepper"),
    cancelledBanner: document.getElementById("cancelled-banner"),
    details: document.getElementById("track-details"),
    updated: document.getElementById("track-updated"),
    feedback: document.getElementById("track-feedback"),
    cancelConfirmBox: document.getElementById("cancel-confirm-box"),
    confirmCancelBtn: document.getElementById("confirm-cancel-btn"),
    abortCancelBtn: document.getElementById("abort-cancel-btn"),
    refreshBtn: document.getElementById("refresh-status-btn"),
    openCancelBtn: document.getElementById("open-cancel-btn"),
    reviewCtaBox: document.getElementById("review-cta-box"),
    googleReviewLink: document.getElementById("google-review-link"),
    checkAnotherBtn: document.getElementById("check-another-btn"),
    toast: document.getElementById("track-toast"),
  };

  let toastTimer = null;

  function showToast(message, isError = false) {
    if (!el.toast) return;
    clearTimeout(toastTimer);
    el.toast.textContent = message;
    el.toast.className = "toast" + (isError ? " toast-error" : "");
    toastTimer = setTimeout(() => el.toast.classList.add("hidden"), 2600);
  }

  function showLookupError(message) {
    el.lookupError.textContent = message;
    el.lookupError.classList.remove("hidden");
  }

  function clearLookupError() {
    el.lookupError.textContent = "";
    el.lookupError.classList.add("hidden");
  }

  function showFeedback(message, isError = false) {
    el.feedback.textContent = message;
    el.feedback.className = "alert " + (isError ? "alert-error" : "alert-ok");
    el.feedback.classList.remove("hidden");
    showToast(message, isError);
  }

  function clearFeedback() {
    el.feedback.textContent = "";
    el.feedback.classList.add("hidden");
  }

  function formatDisplayDate(isoDate) {
    const parts = isoDate.split("-").map(Number);
    if (parts.length !== 3) return isoDate;
    const d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
    return d.toLocaleDateString("en-IN", {
      weekday: "short",
      day: "numeric",
      month: "short",
      year: "numeric",
      timeZone: "UTC",
    });
  }

  function formatUpdated(iso) {
    if (!iso) return "";
    const parsed = new Date(iso);
    if (Number.isNaN(parsed.getTime())) return iso;
    return parsed.toLocaleString("en-IN", {
      timeZone: document.body.dataset.timezone || "Asia/Kolkata",
    });
  }

  function updateLifecycle(status) {
    const steps = el.stepper.querySelectorAll(".lc-step");
    const order = ["pending", "confirmed", "completed"];

    if (status === "cancelled") {
      el.stepper.classList.add("hidden");
      el.cancelledBanner.classList.remove("hidden");
      return;
    }

    el.cancelledBanner.classList.add("hidden");
    el.stepper.classList.remove("hidden");
    const activeIdx = order.indexOf(status);

    steps.forEach((stepEl, idx) => {
      stepEl.classList.remove("done", "active");
      if (idx < activeIdx) {
        stepEl.classList.add("done");
      } else if (idx === activeIdx) {
        stepEl.classList.add("active");
      }
    });
  }

  function renderBooking(booking) {
    state.currentBooking = booking;
    el.serviceName.textContent = booking.service_name;
    el.refLine.textContent = `Ref: ${booking.reference_code}`;
    el.statusBadge.textContent = booking.status;
    el.statusBadge.className = `status-badge status-${booking.status}`;

    updateLifecycle(booking.status);

    el.details.replaceChildren();
    const rows = [
      ["Floor", booking.floor || "1st Floor"],
      ["Chair / Suite", booking.seat_name || "Assigned Chair"],
      ["Specialist", booking.staff_name || "Assigned Specialist"],
      ["Date", formatDisplayDate(booking.booking_date)],
      ["Time", `${booking.slot_label} – ${booking.end_label}`],
      ["Duration", `${booking.duration_min} min`],
      ["Price", `₹${booking.price_inr}`],
      ["Name", booking.customer_name],
      ["Phone", booking.customer_phone_masked],
    ];
    if (booking.notes) {
      rows.push(["Notes", booking.notes]);
    }

    rows.forEach(([label, val]) => {
      const row = document.createElement("div");
      row.className = "summary-row";
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = val;
      row.append(dt, dd);
      el.details.appendChild(row);
    });

    el.updated.textContent = `Last updated: ${formatUpdated(booking.updated_at)} (${booking.timezone})`;
    el.cancelConfirmBox.classList.add("hidden");
    el.openCancelBtn.classList.toggle("hidden", !booking.can_cancel);
    if (el.reviewCtaBox && el.googleReviewLink) {
      const showReview = booking.status === "completed" && Boolean(booking.google_review_url);
      el.reviewCtaBox.classList.toggle("hidden", !showReview);
      if (showReview) el.googleReviewLink.href = booking.google_review_url;
    }

    el.lookupView.classList.add("hidden");
    el.statusView.classList.remove("hidden");
  }

  async function fetchByToken(ref, token) {
    const params = new URLSearchParams({ ref, token });
    const res = await fetch(`/api/bookings/track?${params.toString()}`);
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Invalid or expired tracking link.");
    }
    return data;
  }

  async function fetchByPhone(ref, phone) {
    const res = await fetch("/api/bookings/lookup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reference_code: ref, customer_phone: phone }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(
        typeof data.detail === "string"
          ? data.detail
          : "Please check your reference code and phone number."
      );
    }
    return data;
  }

  async function refreshCurrent() {
    clearFeedback();
    el.refreshBtn.disabled = true;
    try {
      const data =
        state.mode === "token"
          ? await fetchByToken(state.ref, state.token)
          : await fetchByPhone(state.ref, state.phone);
      renderBooking(data);
      showToast("Status refreshed.");
    } catch (err) {
      showFeedback(err.message || "Could not refresh status.", true);
    } finally {
      el.refreshBtn.disabled = false;
    }
  }

  el.lookupForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearLookupError();
    const ref = el.lookupRef.value.trim().toUpperCase();
    const phone = el.lookupPhone.value.trim();

    if (ref.length < 4) {
      showLookupError("Please enter your booking reference (e.g. KRA-DEMO01).");
      return;
    }
    if (phone.replace(/\D+/g, "").length < 10) {
      showLookupError("Please enter the 10-digit phone number used for booking.");
      return;
    }

    el.lookupBtn.disabled = true;
    el.lookupBtnText.textContent = "Checking…";
    el.lookupSpinner.classList.remove("hidden");

    try {
      const data = await fetchByPhone(ref, phone);
      state.mode = "phone";
      state.ref = data.reference_code;
      state.phone = phone;
      state.token = "";
      clearFeedback();
      renderBooking(data);
    } catch (err) {
      showLookupError(err.message || "Booking not found.");
    } finally {
      el.lookupBtn.disabled = false;
      el.lookupBtnText.textContent = "Check Status";
      el.lookupSpinner.classList.add("hidden");
    }
  });

  el.refreshBtn.addEventListener("click", refreshCurrent);

  el.openCancelBtn.addEventListener("click", () => {
    clearFeedback();
    el.cancelConfirmBox.classList.remove("hidden");
  });

  el.abortCancelBtn.addEventListener("click", () => {
    el.cancelConfirmBox.classList.add("hidden");
  });

  el.confirmCancelBtn.addEventListener("click", async () => {
    clearFeedback();
    el.confirmCancelBtn.disabled = true;
    try {
      const body = { reference_code: state.ref };
      if (state.mode === "token") body.token = state.token;
      else body.customer_phone = state.phone;

      const res = await fetch("/api/bookings/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) {
        showFeedback(data.detail || "Could not cancel booking.", true);
        return;
      }
      renderBooking(data);
      showFeedback("Booking cancelled. The slot is now free.");
    } catch {
      showFeedback("Network error while cancelling booking.", true);
    } finally {
      el.confirmCancelBtn.disabled = false;
    }
  });

  el.checkAnotherBtn.addEventListener("click", () => {
    clearFeedback();
    clearLookupError();
    el.statusView.classList.add("hidden");
    el.lookupView.classList.remove("hidden");
    if (window.location.search) {
      window.history.replaceState({}, "", "/track");
    }
  });

  window.addEventListener(
    "scroll",
    () => el.header.classList.toggle("scrolled", window.scrollY > 12),
    { passive: true }
  );

  // Auto-load when opened via private magic link: /track?ref=...&t=...
  async function init() {
    const params = new URLSearchParams(window.location.search);
    const ref = params.get("ref");
    const token = params.get("t");
    if (ref && token) {
      state.mode = "token";
      state.ref = ref.trim().toUpperCase();
      state.token = token.trim();
      el.lookupRef.value = state.ref;
      try {
        const data = await fetchByToken(state.ref, state.token);
        renderBooking(data);
      } catch (err) {
        showLookupError(err.message || "Tracking link is invalid or expired. Try Ref + Phone below.");
      }
    }
  }

  init();
})();
