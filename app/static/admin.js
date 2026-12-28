(() => {
  "use strict";

  const POLL_INTERVAL_MS = 30000;
  const IS_DEMO_MODE = document.body.dataset.demoMode === "true";

  const state = {
    activeTab: "bookings",
    statusFilter: "",
    dateFilter: "",
    searchQuery: "",
    allBookings: [],
    seenBookingIds: new Set(),
    highlightedIds: new Set(),
    initialBookingsLoaded: false,
    soundEnabled: false,
    pollTimer: null,
    weeklyOffClosed: new Set(),
    services: [],
    audioCtx: null,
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
    soundToggleBtn: document.getElementById("sound-toggle-btn"),
    refreshBtn: document.getElementById("refresh-btn"),
    resetDemoBtn: document.getElementById("reset-demo-btn"),
    syncMeta: document.getElementById("sync-meta"),
    resetMeta: document.getElementById("reset-meta"),
    adminFeedback: document.getElementById("admin-feedback"),
    cancelWaBanner: document.getElementById("cancel-wa-banner"),
    cancelWaTitle: document.getElementById("cancel-wa-title"),
    cancelWaNote: document.getElementById("cancel-wa-note"),
    cancelWaLink: document.getElementById("cancel-wa-link"),
    dismissCancelWaBtn: document.getElementById("dismiss-cancel-wa-btn"),
    kpiToday: document.getElementById("kpi-today"),
    kpiPending: document.getElementById("kpi-pending"),
    kpiConfirmed: document.getElementById("kpi-confirmed"),
    kpiCancelled: document.getElementById("kpi-cancelled"),
    statusFilters: document.getElementById("status-filters"),
    searchInput: document.getElementById("search-input"),
    filterDate: document.getElementById("filter-date"),
    clearDateBtn: document.getElementById("clear-date-btn"),
    bookingsContainer: document.getElementById("bookings-container"),
    toast: document.getElementById("admin-toast"),
    // Availability tab
    weeklyOffGrid: document.getElementById("weekly-off-grid"),
    saveWeeklyOffBtn: document.getElementById("save-weekly-off-btn"),
    blockForm: document.getElementById("block-form"),
    blockDate: document.getElementById("block-date"),
    blockFullDay: document.getElementById("block-full-day"),
    blockTimeRow: document.getElementById("block-time-row"),
    blockStart: document.getElementById("block-start"),
    blockEnd: document.getElementById("block-end"),
    blockReason: document.getElementById("block-reason"),
    addBlockBtn: document.getElementById("add-block-btn"),
    blocksList: document.getElementById("blocks-list"),
    // Services tab
    serviceFormTitle: document.getElementById("service-form-title"),
    cancelEditSvcBtn: document.getElementById("cancel-edit-svc-btn"),
    serviceForm: document.getElementById("service-form"),
    svcEditId: document.getElementById("svc-edit-id"),
    svcName: document.getElementById("svc-name"),
    svcCategory: document.getElementById("svc-category"),
    svcDuration: document.getElementById("svc-duration"),
    svcPrice: document.getElementById("svc-price"),
    svcDescription: document.getElementById("svc-description"),
    saveSvcBtn: document.getElementById("save-svc-btn"),
    adminServicesList: document.getElementById("admin-services-list"),
  };

  let toastTimer = null;

  function showToast(message, isError = false) {
    if (!el.toast) return;
    clearTimeout(toastTimer);
    el.toast.textContent = message;
    el.toast.className = "toast" + (isError ? " toast-error" : "");
    toastTimer = setTimeout(() => el.toast.classList.add("hidden"), 3000);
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

  function hideCancelWaBanner() {
    el.cancelWaBanner.classList.add("hidden");
  }

  function showCancelWaBanner(booking) {
    el.cancelWaTitle.textContent = `Booking ${booking.reference_code} cancelled — slot is now free.`;
    el.cancelWaNote.textContent = IS_DEMO_MODE
      ? "Opens WhatsApp with a pre-filled cancellation message using the demo placeholder number. Press Send manually."
      : "Opens WhatsApp with a pre-filled cancellation message. Press Send manually.";
    el.cancelWaLink.href = booking.cancel_whatsapp_url;
    el.cancelWaBanner.classList.remove("hidden");
  }

  function playNotificationChime() {
    if (!state.soundEnabled) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      if (!state.audioCtx) state.audioCtx = new AudioCtx();
      if (state.audioCtx.state === "suspended") {
        state.audioCtx.resume().catch(() => {});
      }
      const now = state.audioCtx.currentTime;
      [660, 880].forEach((freq, idx) => {
        const osc = state.audioCtx.createOscillator();
        const gain = state.audioCtx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + idx * 0.14);
        gain.gain.setValueAtTime(0.001, now + idx * 0.14);
        gain.gain.exponentialRampToValueAtTime(0.14, now + idx * 0.14 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.14 + 0.24);
        osc.connect(gain);
        gain.connect(state.audioCtx.destination);
        osc.start(now + idx * 0.14);
        osc.stop(now + idx * 0.14 + 0.26);
      });
    } catch {
      // Audio playback is best-effort only
    }
  }

  function startPolling() {
    stopPolling();
    state.pollTimer = setInterval(() => {
      if (document.visibilityState === "visible" && !el.dashboardView.classList.contains("hidden")) {
        loadBookings({ isAutoPoll: true });
      }
    }, POLL_INTERVAL_MS);
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function showLoginView() {
    stopPolling();
    state.initialBookingsLoaded = false;
    state.seenBookingIds.clear();
    state.highlightedIds.clear();
    hideCancelWaBanner();
    el.dashboardView.classList.add("hidden");
    el.logoutBtn.classList.add("hidden");
    el.loginView.classList.remove("hidden");
  }

  function showDashboardView() {
    el.loginView.classList.add("hidden");
    el.logoutBtn.classList.remove("hidden");
    el.dashboardView.classList.remove("hidden");
    startPolling();
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".admin-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    });
    document.getElementById("tab-bookings").classList.toggle("hidden", tabName !== "bookings");
    document.getElementById("tab-availability").classList.toggle("hidden", tabName !== "availability");
    document.getElementById("tab-services").classList.toggle("hidden", tabName !== "services");
    clearFeedback();
    if (tabName === "availability") loadAvailability();
    else if (tabName === "services") loadAdminServices();
    else loadBookings();
  }

  function formatResetTime(iso) {
    if (!iso) return "";
    const parsed = new Date(iso);
    if (Number.isNaN(parsed.getTime())) return iso;
    return parsed.toLocaleString("en-IN", { timeZone: document.body.dataset.timezone || "Asia/Kolkata" });
  }

  function updateSyncTimestamp() {
    const nowText = new Date().toLocaleTimeString("en-IN", {
      timeZone: document.body.dataset.timezone || "Asia/Kolkata",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    el.syncMeta.textContent = `Last synced: ${nowText} • Auto-refresh every 30s`;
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
    state.highlightedIds.delete(bookingId);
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
      if (newStatus === "cancelled" && data.cancel_whatsapp_url) {
        showCancelWaBanner(data);
      } else {
        hideCancelWaBanner();
      }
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
      const isNew = state.highlightedIds.has(b.id);
      const card = document.createElement("article");
      card.className = `booking-row-card border-${b.status}` + (isNew ? " is-new" : "");

      const top = document.createElement("div");
      top.className = "b-top";

      const refWrap = document.createElement("div");
      refWrap.className = "b-ref-wrap";
      const ref = document.createElement("span");
      ref.className = "b-ref";
      ref.textContent = `${b.reference_code} • ${b.booking_date} • ${b.slot_label} – ${b.end_label}`;
      refWrap.appendChild(ref);

      if (isNew) {
        const newBadge = document.createElement("span");
        newBadge.className = "new-badge";
        newBadge.textContent = "NEW";
        refWrap.appendChild(newBadge);
      }

      const badge = document.createElement("span");
      badge.className = `status-badge status-${b.status}`;
      badge.textContent = b.status;
      top.append(refWrap, badge);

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

      const contactWrap = document.createElement("div");
      contactWrap.className = "b-contact-actions";

      const callLink = document.createElement("a");
      callLink.href = b.call_url;
      callLink.className = "btn btn-secondary btn-sm";
      callLink.textContent = "Call";
      if (IS_DEMO_MODE) callLink.title = "Uses placeholder number in demo mode";

      const waLink = document.createElement("a");
      waLink.href = b.status === "cancelled" ? b.cancel_whatsapp_url : b.whatsapp_url;
      waLink.target = "_blank";
      waLink.rel = "noopener noreferrer";
      waLink.className = "btn btn-whatsapp btn-sm";
      waLink.textContent = b.status === "cancelled" ? "Notify Customer on WhatsApp" : "WhatsApp";
      if (IS_DEMO_MODE) waLink.title = "Uses placeholder number in demo mode";

      contactWrap.append(callLink, waLink);
      actions.appendChild(contactWrap);

      card.appendChild(actions);
      el.bookingsContainer.appendChild(card);
    });
  }

  async function loadBookings({ isAutoPoll = false } = {}) {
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
        if (!isAutoPoll) showFeedback(data.detail || "Unable to fetch bookings.", true);
        return;
      }

      // Detect newly arrived bookings only during background auto-polling (never on filter switches)
      const incomingNew = [];
      if (isAutoPoll && state.initialBookingsLoaded) {
        data.bookings.forEach((b) => {
          if (!state.seenBookingIds.has(b.id)) {
            state.highlightedIds.add(b.id);
            incomingNew.push(b);
          }
        });
      }
      data.bookings.forEach((b) => state.seenBookingIds.add(b.id));
      state.initialBookingsLoaded = true;

      state.allBookings = data.bookings;
      if (!el.blockDate.value) {
        el.blockDate.value = data.today;
        el.blockDate.min = data.today;
      }

      el.kpiToday.textContent = String(data.summary.total_today);
      el.kpiPending.textContent = String(data.summary.pending);
      el.kpiConfirmed.textContent = String(data.summary.confirmed);
      el.kpiCancelled.textContent = String(data.summary.cancelled);

      updateSyncTimestamp();
      if (data.demo_mode && data.next_reset_at) {
        el.resetMeta.textContent = `Demo auto-reset scheduled near: ${formatResetTime(data.next_reset_at)}`;
      } else {
        el.resetMeta.textContent = `Today: ${data.today}`;
      }

      renderBookings();

      if (incomingNew.length > 0) {
        showToast(`${incomingNew.length} new booking${incomingNew.length > 1 ? "s" : ""} arrived!`);
        playNotificationChime();
      }
    } catch {
      if (!isAutoPoll) showFeedback("Network error while loading bookings.", true);
    }
  }

  // ---------------- TAB 2: AVAILABILITY (WEEKLY OFF + BLOCKS) ----------------
  function renderWeeklyOff(days) {
    state.weeklyOffClosed = new Set(days.filter((d) => d.is_closed).map((d) => d.weekday));
    el.weeklyOffGrid.replaceChildren();
    days.forEach((d) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "weekday-btn" + (state.weeklyOffClosed.has(d.weekday) ? " is-closed" : "");
      btn.setAttribute("aria-pressed", state.weeklyOffClosed.has(d.weekday) ? "true" : "false");

      const name = document.createElement("span");
      name.className = "wd-name";
      name.textContent = d.name.slice(0, 3);

      const status = document.createElement("span");
      status.className = "wd-state";
      status.textContent = state.weeklyOffClosed.has(d.weekday) ? "Off" : "Open";

      btn.append(name, status);
      btn.addEventListener("click", () => {
        if (state.weeklyOffClosed.has(d.weekday)) state.weeklyOffClosed.delete(d.weekday);
        else state.weeklyOffClosed.add(d.weekday);
        const closed = state.weeklyOffClosed.has(d.weekday);
        btn.classList.toggle("is-closed", closed);
        btn.setAttribute("aria-pressed", closed ? "true" : "false");
        status.textContent = closed ? "Off" : "Open";
      });
      el.weeklyOffGrid.appendChild(btn);
    });
  }

  function renderBlocks(blocks) {
    el.blocksList.replaceChildren();
    if (!blocks.length) {
      const empty = document.createElement("p");
      empty.className = "muted-text";
      empty.textContent = "No upcoming blocked slots or dates.";
      el.blocksList.appendChild(empty);
      return;
    }

    blocks.forEach((blk) => {
      const item = document.createElement("div");
      item.className = "admin-item-row";

      const info = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = `${blk.block_date} • ${blk.label}`;
      const sub = document.createElement("div");
      sub.className = "muted-small";
      sub.textContent = blk.reason ? `Reason: ${blk.reason}` : "Blocked by admin";
      info.append(title, sub);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-danger-outline btn-sm";
      delBtn.textContent = "Remove";
      delBtn.addEventListener("click", async () => {
        clearFeedback();
        const res = await fetch(`/api/admin/blocks/${blk.id}`, { method: "DELETE" });
        if (res.status === 401) {
          showLoginView();
          return;
        }
        if (!res.ok) {
          showFeedback("Could not remove block.", true);
          return;
        }
        showFeedback("Block removed — slots are available again.");
        await loadAvailability();
      });

      item.append(info, delBtn);
      el.blocksList.appendChild(item);
    });
  }

  async function loadAvailability() {
    try {
      const res = await fetch("/api/admin/availability");
      if (res.status === 401) {
        showLoginView();
        return;
      }
      const data = await res.json();
      if (!res.ok) {
        showFeedback(data.detail || "Unable to load availability settings.", true);
        return;
      }
      renderWeeklyOff(data.weekly_off);
      renderBlocks(data.blocks);
    } catch {
      showFeedback("Network error while loading availability.", true);
    }
  }

  // ---------------- TAB 3: SERVICES CRUD ----------------
  function resetServiceForm() {
    el.svcEditId.value = "";
    el.serviceFormTitle.textContent = "Add New Service";
    el.saveSvcBtn.textContent = "Add Service";
    el.cancelEditSvcBtn.classList.add("hidden");
    el.serviceForm.reset();
    el.svcDuration.value = "30";
    el.svcPrice.value = "500";
  }

  function startEditService(svc) {
    el.svcEditId.value = String(svc.id);
    el.svcName.value = svc.name;
    el.svcCategory.value = svc.category;
    el.svcDuration.value = String(svc.duration_min);
    el.svcPrice.value = String(svc.price_inr);
    el.svcDescription.value = svc.description;
    el.serviceFormTitle.textContent = `Edit Service: ${svc.name}`;
    el.saveSvcBtn.textContent = "Save Changes";
    el.cancelEditSvcBtn.classList.remove("hidden");
    el.serviceForm.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function renderAdminServices(services) {
    state.services = services;
    el.adminServicesList.replaceChildren();
    if (!services.length) {
      const empty = document.createElement("p");
      empty.className = "muted-text";
      empty.textContent = "No services configured.";
      el.adminServicesList.appendChild(empty);
      return;
    }

    services.forEach((svc) => {
      const row = document.createElement("div");
      row.className = "admin-item-row" + (svc.is_active ? "" : " is-disabled");

      const info = document.createElement("div");
      const titleLine = document.createElement("div");
      titleLine.className = "svc-admin-title";
      const name = document.createElement("strong");
      name.textContent = svc.name;
      const badge = document.createElement("span");
      badge.className = `status-badge ${svc.is_active ? "status-confirmed" : "status-cancelled"}`;
      badge.textContent = svc.is_active ? "Active" : "Disabled";
      titleLine.append(name, badge);

      const meta = document.createElement("div");
      meta.className = "muted-small";
      meta.textContent = `${svc.category} • ${svc.duration_min} min • ₹${svc.price_inr}`;
      info.append(titleLine, meta);
      if (svc.description) {
        const desc = document.createElement("div");
        desc.className = "muted-small";
        desc.textContent = svc.description;
        info.appendChild(desc);
      }

      const actions = document.createElement("div");
      actions.className = "svc-admin-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-secondary btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => startEditService(svc));

      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "btn btn-sm " + (svc.is_active ? "btn-danger-outline" : "btn-primary");
      toggleBtn.textContent = svc.is_active ? "Disable" : "Enable";
      toggleBtn.addEventListener("click", async () => {
        clearFeedback();
        const res = await fetch(`/api/admin/services/${svc.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_active: !svc.is_active }),
        });
        const data = await res.json();
        if (res.status === 401) {
          showLoginView();
          return;
        }
        if (!res.ok) {
          showFeedback(data.detail || "Could not update service.", true);
          return;
        }
        showFeedback(`Service "${data.name}" ${data.is_active ? "enabled" : "disabled"}.`);
        await loadAdminServices();
      });

      actions.append(editBtn, toggleBtn);
      row.append(info, actions);
      el.adminServicesList.appendChild(row);
    });
  }

  async function loadAdminServices() {
    try {
      const res = await fetch("/api/admin/services");
      if (res.status === 401) {
        showLoginView();
        return;
      }
      const data = await res.json();
      if (!res.ok) {
        showFeedback(data.detail || "Could not load services.", true);
        return;
      }
      renderAdminServices(data);
    } catch {
      showFeedback("Network error while loading services.", true);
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

  // Event bindings
  window.addEventListener(
    "scroll",
    () => el.header.classList.toggle("scrolled", window.scrollY > 12),
    { passive: true }
  );

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !el.dashboardView.classList.contains("hidden")) {
      if (state.activeTab === "bookings") loadBookings({ isAutoPoll: true });
    }
  });

  document.querySelectorAll(".admin-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  el.soundToggleBtn.addEventListener("click", () => {
    state.soundEnabled = !state.soundEnabled;
    el.soundToggleBtn.textContent = state.soundEnabled ? "Sound: On" : "Sound: Off";
    el.soundToggleBtn.setAttribute("aria-pressed", state.soundEnabled ? "true" : "false");
    el.soundToggleBtn.classList.toggle("is-sound-on", state.soundEnabled);
    if (state.soundEnabled) {
      playNotificationChime();
      showToast("New-booking alert sound enabled.");
    }
  });

  el.dismissCancelWaBtn.addEventListener("click", hideCancelWaBanner);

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
    if (state.activeTab === "availability") loadAvailability();
    else if (state.activeTab === "services") loadAdminServices();
    else loadBookings();
    showToast("Refreshed.");
  });

  if (el.resetDemoBtn) {
    el.resetDemoBtn.addEventListener("click", async () => {
      clearFeedback();
      hideCancelWaBanner();
      el.resetDemoBtn.disabled = true;
      try {
        const res = await fetch("/api/admin/reset-demo", { method: "POST" });
        const data = await res.json();
        if (!res.ok) {
          showFeedback(data.detail || "Reset failed.", true);
          return;
        }
        state.seenBookingIds.clear();
        state.highlightedIds.clear();
        state.initialBookingsLoaded = false;
        resetServiceForm();
        showFeedback("Demo bookings, services, blocks, and weekly off reset to defaults.");
        await loadBookings();
        if (state.activeTab === "availability") await loadAvailability();
        if (state.activeTab === "services") await loadAdminServices();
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

  // Availability events
  el.saveWeeklyOffBtn.addEventListener("click", async () => {
    clearFeedback();
    el.saveWeeklyOffBtn.disabled = true;
    try {
      const res = await fetch("/api/admin/weekly-off", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ closed_weekdays: Array.from(state.weeklyOffClosed) }),
      });
      const data = await res.json();
      if (res.status === 401) {
        showLoginView();
        return;
      }
      if (!res.ok) {
        showFeedback(data.detail || "Could not save weekly off.", true);
        return;
      }
      renderWeeklyOff(data);
      showFeedback("Weekly off schedule updated.");
    } catch {
      showFeedback("Network error saving weekly off.", true);
    } finally {
      el.saveWeeklyOffBtn.disabled = false;
    }
  });

  el.blockFullDay.addEventListener("change", () => {
    el.blockTimeRow.classList.toggle("hidden", el.blockFullDay.checked);
  });

  el.blockForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearFeedback();
    const isFull = el.blockFullDay.checked;
    const payload = {
      block_date: el.blockDate.value,
      is_full_day: isFull,
      start_time: isFull ? null : el.blockStart.value,
      end_time: isFull ? null : el.blockEnd.value,
      reason: el.blockReason.value.trim(),
    };

    el.addBlockBtn.disabled = true;
    try {
      const res = await fetch("/api/admin/blocks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (res.status === 401) {
        showLoginView();
        return;
      }
      if (!res.ok) {
        const msg = Array.isArray(data.detail) ? data.detail[0].msg : data.detail;
        showFeedback(msg || "Could not add block.", true);
        return;
      }
      el.blockReason.value = "";
      if (data.overlapping_bookings > 0) {
        showFeedback(
          `Block added — warning: ${data.overlapping_bookings} active booking(s) overlap this time. Cancel and notify them from Bookings tab.`,
          true
        );
      } else {
        showFeedback(`Blocked ${data.block_date} (${data.label}).`);
      }
      await loadAvailability();
    } catch {
      showFeedback("Network error while adding block.", true);
    } finally {
      el.addBlockBtn.disabled = false;
    }
  });

  // Service form events
  el.cancelEditSvcBtn.addEventListener("click", resetServiceForm);

  el.serviceForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearFeedback();
    const editId = el.svcEditId.value.trim();
    const payload = {
      name: el.svcName.value.trim(),
      category: el.svcCategory.value.trim(),
      duration_min: Number(el.svcDuration.value),
      price_inr: Number(el.svcPrice.value),
      description: el.svcDescription.value.trim(),
    };

    el.saveSvcBtn.disabled = true;
    try {
      const url = editId ? `/api/admin/services/${editId}` : "/api/admin/services";
      const method = editId ? "PATCH" : "POST";
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (res.status === 401) {
        showLoginView();
        return;
      }
      if (!res.ok) {
        const msg = Array.isArray(data.detail) ? data.detail[0].msg : data.detail;
        showFeedback(msg || "Could not save service.", true);
        return;
      }
      showFeedback(editId ? `Updated "${data.name}". Past bookings unchanged.` : `Added "${data.name}".`);
      resetServiceForm();
      await loadAdminServices();
    } catch {
      showFeedback("Network error saving service.", true);
    } finally {
      el.saveSvcBtn.disabled = false;
    }
  });

  checkSession();
})();
