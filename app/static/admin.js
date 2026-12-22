(() => {
  "use strict";

  const state = {
    statusFilter: "",
    dateFilter: "",
    searchQuery: "",
    allBookings: [],
  };

  const el = {
    header: document.getElementById("site-header"),
    loginView: document.getElementById("login-view"),
    dashboardView: document.getElementById("dashboard-view"),
    logoutBtn: document.getElementById("logout-btn"),
    loginForm: document.getElementById("login-form"),
    loginUsername: document.getElementById("login-username"),
    loginPassword: document.getElementById("login-password"),
    togglePwBtn: document.getElementById("toggle-pw-btn"),
    loginError: document.getElementById("login-error"),
    loginBtn: document.getElementById("login-btn"),
    loginBtnText: document.getElementById("login-btn-text"),
    loginSpinner: document.getElementById("login-spinner"),
    refreshBtn: document.getElementById("refresh-btn"),
    resetDemoBtn: document.getElementById("reset-demo-btn"),
    resetMeta: document.getElementById("reset-meta"),
    kpiToday: document.getElementById("kpi-today"),
    kpiPending: document.getElementById("kpi-pending"),
    kpiConfirmed: document.getElementById("kpi-confirmed"),
    kpiCancelled: document.getElementById("kpi-cancelled"),
    statusFilters: document.getElementById("status-filters"),
    searchInput: document.getElementById("search-input"),
    filterDate: document.getElementById("filter-date"),
    clearDateBtn: document.getElementById("clear-date-btn"),
    adminFeedback: document.getElementById("admin-feedback"),
    bookingsContainer: document.getElementById("bookings-container"),
    toast: document.getElementById("admin-toast"),
  };

  let toastTimer = null;

  function showToast(message, isError = false) {
    if (!el.toast) return;
    clearTimeout(toastTimer);
    el.toast.textContent = message;
    el.toast.className = "toast" + (isError ? " toast-error" : "");
    toastTimer = setTimeout(() => el.toast.classList.add("hidden"), 2800);
  }

  function showFeedback(message, isError = false) {
    el.adminFeedback.textContent = message;
    el.adminFeedback.className = "alert " + (isError ? "alert-error" : "alert-ok");
    el.adminFeedback.classList.remove("hidden");
    showToast(message, isError);
  }

  function clearFeedback() {
    el.adminFeedback.classList.add("hidden");
    el.adminFeedback.textContent = "";
  }

  function showLoginView() {
    el.dashboardView.classList.add("hidden");
    el.logoutBtn.classList.add("hidden");
    el.loginView.classList.remove("hidden");
  }

  function showDashboardView() {
    el.loginView.classList.add("hidden");
    el.logoutBtn.classList.remove("hidden");
    el.dashboardView.classList.remove("hidden");
  }

  function formatResetTime(iso) {
    if (!iso) return "";
    const parsed = new Date(iso);
    if (Number.isNaN(parsed.getTime())) return iso;
    return parsed.toLocaleString("en-IN", { timeZone: document.body.dataset.timezone || "Asia/Kolkata" });
  }

  function filteredBookings() {
    const q = state.searchQuery.trim().toLowerCase();
    if (!q) return state.allBookings;
    return state.allBookings.filter(
      (b) =>
        b.customer_name.toLowerCase().includes(q) ||
        b.reference_code.toLowerCase().includes(q) ||
        b.customer_phone.toLowerCase().includes(q) ||
        b.service_name.toLowerCase().includes(q)
    );
  }

  async function updateBookingStatus(bookingId, newStatus) {
    clearFeedback();
    try {
      const res = await fetch(`/api/admin/bookings/${bookingId}/status`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: newStatus }),
      });
      const data = await res.json();
      if (res.status === 401) {
        showLoginView();
        return;
      }
      if (!res.ok) {
        showFeedback(data.detail || "Could not update booking status.", true);
        return;
      }
      showFeedback(`Booking ${data.reference_code} marked ${data.status.toUpperCase()}.`);
      await loadBookings();
    } catch {
      showFeedback("Network error while updating status.", true);
    }
  }

  function renderBookings() {
    const bookings = filteredBookings();
    el.bookingsContainer.replaceChildren();
    if (!bookings.length) {
      const empty = document.createElement("div");
      empty.className = "card";
      empty.textContent = state.searchQuery
        ? "No bookings match your search query."
        : "No bookings match the current filter.";
      el.bookingsContainer.appendChild(empty);
      return;
    }

    bookings.forEach((b) => {
      const card = document.createElement("article");
      card.className = `booking-row-card border-${b.status}`;

      const top = document.createElement("div");
      top.className = "b-top";

      const ref = document.createElement("span");
      ref.className = "b-ref";
      ref.textContent = `${b.reference_code} • ${b.booking_date} • ${b.slot_label} – ${b.end_label}`;

      const badge = document.createElement("span");
      badge.className = `status-badge status-${b.status}`;
      badge.textContent = b.status;
      top.append(ref, badge);

      const main = document.createElement("div");
      main.className = "b-main";

      const custWrap = document.createElement("div");
      const custName = document.createElement("div");
      custName.className = "b-customer";
      custName.textContent = b.customer_name;
      const custPhone = document.createElement("div");
      custPhone.className = "b-detail";
      custPhone.textContent = `Phone: ${b.customer_phone}`;
      custWrap.append(custName, custPhone);

      const svcWrap = document.createElement("div");
      svcWrap.className = "b-detail";
      svcWrap.textContent = `${b.service_name} (${b.duration_min} min • ₹${b.price_inr})`;

      const timeWrap = document.createElement("div");
      timeWrap.className = "b-detail";
      timeWrap.textContent = `Slot: ${b.slot_label} – ${b.end_label}`;
      main.append(custWrap, svcWrap, timeWrap);

      card.append(top, main);

      if (b.notes) {
        const note = document.createElement("div");
        note.className = "b-note";
        note.textContent = `Note: ${b.notes}`;
        card.appendChild(note);
      }

      const actions = document.createElement("div");
      actions.className = "b-actions";

      const statusOptions = [
        ["confirmed", "Confirm"],
        ["completed", "Complete"],
        ["pending", "Set Pending"],
        ["cancelled", "Cancel"],
      ];

      statusOptions.forEach(([target, label]) => {
        if (b.status === target) return;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className =
          "btn btn-sm " +
          (target === "cancelled" ? "btn-danger-outline" : target === "confirmed" ? "btn-primary" : "btn-secondary");
        btn.textContent = label;
        btn.addEventListener("click", () => updateBookingStatus(b.id, target));
        actions.appendChild(btn);
      });

      card.appendChild(actions);
      el.bookingsContainer.appendChild(card);
    });
  }

  async function loadBookings() {
    const params = new URLSearchParams();
    if (state.statusFilter) params.set("status", state.statusFilter);
    if (state.dateFilter) params.set("booking_date", state.dateFilter);

    try {
      const res = await fetch(`/api/admin/bookings?${params.toString()}`);
      if (res.status === 401) {
        showLoginView();
        return;
      }
      const data = await res.json();
      if (!res.ok) {
        showFeedback(data.detail || "Unable to fetch bookings.", true);
        return;
      }
      state.allBookings = data.bookings;
      el.kpiToday.textContent = String(data.summary.total_today);
      el.kpiPending.textContent = String(data.summary.pending);
      el.kpiConfirmed.textContent = String(data.summary.confirmed);
      el.kpiCancelled.textContent = String(data.summary.cancelled);

      if (data.demo_mode && data.next_reset_at) {
        el.resetMeta.textContent = `Demo auto-reset scheduled near: ${formatResetTime(data.next_reset_at)}`;
      } else {
        el.resetMeta.textContent = `Today: ${data.today}`;
      }
      renderBookings();
    } catch {
      showFeedback("Network error while loading bookings.", true);
    }
  }

  async function checkSession() {
    try {
      const res = await fetch("/api/admin/me");
      if (res.ok) {
        showDashboardView();
        await loadBookings();
      } else {
        showLoginView();
      }
    } catch {
      showLoginView();
    }
  }

  window.addEventListener(
    "scroll",
    () => {
      el.header.classList.toggle("scrolled", window.scrollY > 12);
    },
    { passive: true }
  );

  if (el.togglePwBtn) {
    el.togglePwBtn.addEventListener("click", () => {
      const isHidden = el.loginPassword.type === "password";
      el.loginPassword.type = isHidden ? "text" : "password";
      el.togglePwBtn.textContent = isHidden ? "Hide" : "Show";
      el.togglePwBtn.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
    });
  }

  el.loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    el.loginError.classList.add("hidden");
    el.loginBtn.disabled = true;
    el.loginBtnText.textContent = "Signing in…";
    el.loginSpinner.classList.remove("hidden");

    try {
      const res = await fetch("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: el.loginUsername.value.trim(),
          password: el.loginPassword.value,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        el.loginError.textContent = data.detail || "Invalid credentials.";
        el.loginError.classList.remove("hidden");
        return;
      }
      el.loginPassword.value = "";
      clearFeedback();
      showDashboardView();
      await loadBookings();
    } catch {
      el.loginError.textContent = "Network error during login.";
      el.loginError.classList.remove("hidden");
    } finally {
      el.loginBtn.disabled = false;
      el.loginBtnText.textContent = "Sign In";
      el.loginSpinner.classList.add("hidden");
    }
  });

  el.logoutBtn.addEventListener("click", async () => {
    await fetch("/api/admin/logout", { method: "POST" });
    showLoginView();
    showToast("Signed out.");
  });

  el.refreshBtn.addEventListener("click", () => {
    clearFeedback();
    loadBookings();
    showToast("Bookings refreshed.");
  });

  if (el.resetDemoBtn) {
    el.resetDemoBtn.addEventListener("click", async () => {
      clearFeedback();
      el.resetDemoBtn.disabled = true;
      try {
        const res = await fetch("/api/admin/reset-demo", { method: "POST" });
        const data = await res.json();
        if (!res.ok) {
          showFeedback(data.detail || "Reset failed.", true);
          return;
        }
        showFeedback("Demo bookings reset to clean sample data.");
        await loadBookings();
      } catch {
        showFeedback("Network error during reset.", true);
      } finally {
        el.resetDemoBtn.disabled = false;
      }
    });
  }

  el.statusFilters.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      el.statusFilters.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.statusFilter = chip.dataset.status || "";
      loadBookings();
    });
  });

  el.searchInput.addEventListener("input", () => {
    state.searchQuery = el.searchInput.value;
    renderBookings();
  });

  el.filterDate.addEventListener("change", () => {
    state.dateFilter = el.filterDate.value;
    loadBookings();
  });

  el.clearDateBtn.addEventListener("click", () => {
    state.dateFilter = "";
    el.filterDate.value = "";
    loadBookings();
  });

  checkSession();
})();
