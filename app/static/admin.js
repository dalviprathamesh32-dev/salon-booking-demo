(() => {
  "use strict";

  const POLL_INTERVAL_MS = 30000;
  const SOUND_PREF_KEY = "kora_admin_sound_enabled";
  const TAB_SESSION_KEY = "kora_portal_tab_active";

  const PERM_LABELS = {
    can_approve_leave: "Approve Leave",
    can_reassign_bookings: "Reassign Chair / Staff",
    can_cancel_bookings: "Cancel Bookings",
    can_complete_own_booking: "Complete Own Bookings",
    can_request_leave: "Request Leave",
  };

  const state = {
    currentUser: null,
    activeTab: "bookings",
    statusFilter: "",
    dateFilter: "",
    floorFilter: "",
    staffFilter: "",
    searchQuery: "",
    bookings: [],
    services: [],
    seats: [],
    maxSeats: 10,
    staff: [],
    leaveRequests: [],
    users: [],
    weeklyOff: [],
    blocks: [],
    editingServiceId: null,
    editingStaffId: null,
    seenBookingIds: new Set(),
    newBookingIds: new Set(),
    initialBookingsLoaded: false,
    soundEnabled: false,
    pollTimer: null,
  };

  try {
    state.soundEnabled = window.localStorage.getItem(SOUND_PREF_KEY) === "1";
  } catch {
    state.soundEnabled = false;
  }

  const el = {
    header: document.getElementById("site-header"),
    loginView: document.getElementById("login-view"),
    loginForm: document.getElementById("login-form"),
    loginUsername: document.getElementById("login-username"),
    loginPassword: document.getElementById("login-password"),
    togglePwBtn: document.getElementById("toggle-pw-btn"),
    loginError: document.getElementById("login-error"),
    loginBtn: document.getElementById("login-btn"),
    loginBtnText: document.getElementById("login-btn-text"),
    loginSpinner: document.getElementById("login-spinner"),
    dashboardView: document.getElementById("dashboard-view"),
    roleBadgeHead: document.getElementById("role-badge-head"),
    dashTitle: document.getElementById("dash-title"),
    logoutBtn: document.getElementById("logout-btn"),
    soundToggleBtn: document.getElementById("sound-toggle-btn"),
    refreshBtn: document.getElementById("refresh-btn"),
    resetDemoBtn: document.getElementById("reset-demo-btn"),
    syncMeta: document.getElementById("sync-meta"),
    resetMeta: document.getElementById("reset-meta"),
    adminFeedback: document.getElementById("admin-feedback"),
    cancelWaBanner: document.getElementById("cancel-wa-banner"),
    cancelWaTitle: document.getElementById("cancel-wa-title"),
    cancelWaLink: document.getElementById("cancel-wa-link"),
    dismissCancelWaBtn: document.getElementById("dismiss-cancel-wa-btn"),
    tabs: Array.from(document.querySelectorAll(".admin-tab")),
    tabBtnOverview: document.getElementById("tab-btn-overview"),
    tabBtnBookings: document.getElementById("tab-btn-bookings"),
    tabBtnLeave: document.getElementById("tab-btn-leave"),
    tabBtnAvailability: document.getElementById("tab-btn-availability"),
    tabBtnServices: document.getElementById("tab-btn-services"),
    tabBtnSeats: document.getElementById("tab-btn-seats"),
    tabBtnTeam: document.getElementById("tab-btn-team"),
    leavePendingBadge: document.getElementById("leave-pending-badge"),
    panels: {
      overview: document.getElementById("tab-overview"),
      bookings: document.getElementById("tab-bookings"),
      leave: document.getElementById("tab-leave"),
      availability: document.getElementById("tab-availability"),
      services: document.getElementById("tab-services"),
      seats: document.getElementById("tab-seats"),
      team: document.getElementById("tab-team"),
    },
    ovTodayCompleted: document.getElementById("ov-today-completed"),
    ovTodayRevenue: document.getElementById("ov-today-revenue"),
    ovMonthClientsLabel: document.getElementById("ov-month-clients-label"),
    ovMonthCompleted: document.getElementById("ov-month-completed"),
    ovMonthRevLabel: document.getElementById("ov-month-rev-label"),
    ovMonthRevenue: document.getElementById("ov-month-revenue"),
    ovZoneSub: document.getElementById("ov-zone-sub"),
    ovZoneList: document.getElementById("ov-zone-list"),
    ovStaffList: document.getElementById("ov-staff-list"),
    ovLiveActive: document.getElementById("ov-live-active"),
    ovLivePending: document.getElementById("ov-live-pending"),
    kpiToday: document.getElementById("kpi-today"),
    kpiPending: document.getElementById("kpi-pending"),
    kpiConfirmed: document.getElementById("kpi-confirmed"),
    kpiCancelled: document.getElementById("kpi-cancelled"),
    statusFilters: document.getElementById("status-filters"),
    filterFloor: document.getElementById("filter-floor"),
    filterStaff: document.getElementById("filter-staff"),
    searchInput: document.getElementById("search-input"),
    filterDate: document.getElementById("filter-date"),
    clearDateBtn: document.getElementById("clear-date-btn"),
    bookingsContainer: document.getElementById("bookings-container"),
    // Leave
    leaveFormCard: document.getElementById("leave-form-card"),
    leaveForm: document.getElementById("leave-form"),
    leaveStaffField: document.getElementById("leave-staff-field"),
    leaveStaffSelect: document.getElementById("leave-staff-select"),
    leaveDate: document.getElementById("leave-date"),
    leaveFullDay: document.getElementById("leave-full-day"),
    leaveTimeRow: document.getElementById("leave-time-row"),
    leaveStart: document.getElementById("leave-start"),
    leaveEnd: document.getElementById("leave-end"),
    leaveReason: document.getElementById("leave-reason"),
    leaveList: document.getElementById("leave-list"),
    // Availability
    weeklyOffGrid: document.getElementById("weekly-off-grid"),
    saveWeeklyOffBtn: document.getElementById("save-weekly-off-btn"),
    blockForm: document.getElementById("block-form"),
    blockScope: document.getElementById("block-scope"),
    blockSeatField: document.getElementById("block-seat-field"),
    blockSeatSelect: document.getElementById("block-seat-select"),
    blockDate: document.getElementById("block-date"),
    blockFullDay: document.getElementById("block-full-day"),
    blockTimeRow: document.getElementById("block-time-row"),
    blockStart: document.getElementById("block-start"),
    blockEnd: document.getElementById("block-end"),
    blockReason: document.getElementById("block-reason"),
    blocksList: document.getElementById("blocks-list"),
    // Services
    serviceFormTitle: document.getElementById("service-form-title"),
    cancelEditSvcBtn: document.getElementById("cancel-edit-svc-btn"),
    serviceForm: document.getElementById("service-form"),
    svcEditId: document.getElementById("svc-edit-id"),
    svcName: document.getElementById("svc-name"),
    svcCategory: document.getElementById("svc-category"),
    svcZone: document.getElementById("svc-zone"),
    svcDuration: document.getElementById("svc-duration"),
    svcPrice: document.getElementById("svc-price"),
    svcDescription: document.getElementById("svc-description"),
    saveSvcBtn: document.getElementById("save-svc-btn"),
    adminServicesList: document.getElementById("admin-services-list"),
    // Seats
    seatQuotaPill: document.getElementById("seat-quota-pill"),
    seatQuotaFill: document.getElementById("seat-quota-fill"),
    seatForm: document.getElementById("seat-form"),
    seatName: document.getElementById("seat-name"),
    seatFloor: document.getElementById("seat-floor"),
    seatZone: document.getElementById("seat-zone"),
    seatSpot: document.getElementById("seat-spot"),
    addSeatBtn: document.getElementById("add-seat-btn"),
    seatLimitMsg: document.getElementById("seat-limit-msg"),
    adminSeatsList: document.getElementById("admin-seats-list"),
    // Staff CRUD
    staffFormTitle: document.getElementById("staff-form-title"),
    cancelEditStaffBtn: document.getElementById("cancel-edit-staff-btn"),
    staffForm: document.getElementById("staff-form"),
    staffEditId: document.getElementById("staff-edit-id"),
    staffNameInput: document.getElementById("staff-name-input"),
    staffRoleInput: document.getElementById("staff-role-input"),
    staffTagInput: document.getElementById("staff-tag-input"),
    staffExpInput: document.getElementById("staff-exp-input"),
    staffFloorInput: document.getElementById("staff-floor-input"),
    staffBioInput: document.getElementById("staff-bio-input"),
    staffSkillsGrid: document.getElementById("staff-skills-grid"),
    saveStaffBtn: document.getElementById("save-staff-btn"),
    adminStaffList: document.getElementById("admin-staff-list"),
    // Users
    userForm: document.getElementById("user-form"),
    userUsername: document.getElementById("user-username"),
    userDisplay: document.getElementById("user-display"),
    userRole: document.getElementById("user-role"),
    userStaffLinkField: document.getElementById("user-staff-link-field"),
    userStaffLink: document.getElementById("user-staff-link"),
    userPassword: document.getElementById("user-password"),
    adminUsersList: document.getElementById("admin-users-list"),
    toast: document.getElementById("admin-toast"),
  };

  let toastTimer = null;
  let audioCtx = null;

  function roleIs(role) {
    return state.currentUser && state.currentUser.role === role;
  }

  function hasPerm(perm) {
    if (!state.currentUser) return false;
    if (state.currentUser.role === "admin") return true;
    return Boolean(state.currentUser.permissions && state.currentUser.permissions[perm]);
  }

  function makeEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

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
    el.adminFeedback.textContent = "";
    el.adminFeedback.classList.add("hidden");
  }

  function showLoginError(message) {
    el.loginError.textContent = message;
    el.loginError.classList.remove("hidden");
  }

  function updateSoundButton() {
    el.soundToggleBtn.textContent = state.soundEnabled ? "Sound: On" : "Sound: Off";
    el.soundToggleBtn.setAttribute("aria-pressed", String(state.soundEnabled));
    el.soundToggleBtn.classList.toggle("is-sound-on", state.soundEnabled);
  }

  function playNewBookingChime() {
    if (!state.soundEnabled) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!audioCtx) audioCtx = new Ctx();
      if (audioCtx.state === "suspended") audioCtx.resume();
      const now = audioCtx.currentTime;
      [659.25, 880].forEach((freq, idx) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + idx * 0.14);
        gain.gain.setValueAtTime(0.001, now + idx * 0.14);
        gain.gain.exponentialRampToValueAtTime(0.12, now + idx * 0.14 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.14 + 0.25);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(now + idx * 0.14);
        osc.stop(now + idx * 0.14 + 0.26);
      });
    } catch {
      /* ignore audio block */
    }
  }

  function applyRoleChrome() {
    const user = state.currentUser;
    if (!user) return;
    const isAdmin = user.role === "admin";
    const isManager = user.role === "manager";
    const isStaff = user.role === "staff";

    el.roleBadgeHead.textContent = isAdmin ? "Admin (Owner)" : isManager ? "Manager" : "Staff";
    el.roleBadgeHead.className = `role-badge role-${user.role}`;
    el.dashTitle.textContent = isAdmin
      ? "Owner Dashboard"
      : isManager
      ? `Manager Desk — ${user.display_name}`
      : `My Bookings — ${user.display_name}`;

    if (el.resetDemoBtn) el.resetDemoBtn.classList.toggle("hidden", !isAdmin);

    // Admin = Owner business view + Blocks + Services + Chairs + Team (NO daily bookings/leaves queue)
    // Manager = Bookings + Leave Requests ONLY (NO Blocks/Services/Chairs/Team)
    // Staff = Own Bookings (All + Completed chips ONLY) + Leave Requests
    el.tabBtnOverview.classList.toggle("hidden", !isAdmin);
    el.tabBtnBookings.classList.toggle("hidden", isAdmin);
    el.tabBtnLeave.classList.toggle("hidden", isAdmin);
    el.tabBtnAvailability.classList.toggle("hidden", !isAdmin);
    el.tabBtnServices.classList.toggle("hidden", !isAdmin);
    el.tabBtnSeats.classList.toggle("hidden", !isAdmin);
    el.tabBtnTeam.classList.toggle("hidden", !isAdmin);

    el.soundToggleBtn.classList.toggle("hidden", isAdmin);
    el.filterFloor.classList.toggle("hidden", isStaff);
    el.filterStaff.classList.toggle("hidden", isStaff);
    el.leaveStaffField.classList.toggle("hidden", isStaff);
    el.leaveFormCard.classList.toggle("hidden", isStaff && !hasPerm("can_request_leave"));

    // Restrict Staff status filter chips to ONLY "All" and "Completed"
    el.statusFilters.querySelectorAll(".chip").forEach((chip) => {
      const st = chip.dataset.status || "";
      const allowForStaff = st === "" || st === "completed";
      chip.classList.toggle("hidden", isStaff && !allowForStaff);
    });
    if (isStaff && state.statusFilter !== "" && state.statusFilter !== "completed") {
      state.statusFilter = "";
      el.statusFilters.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", (c.dataset.status || "") === ""));
    }
  }

  function showLoginView() {
    stopPolling();
    try {
      window.sessionStorage.removeItem(TAB_SESSION_KEY);
    } catch {
      /* ignore */
    }
    state.currentUser = null;
    state.seenBookingIds.clear();
    state.newBookingIds.clear();
    state.initialBookingsLoaded = false;
    el.dashboardView.classList.add("hidden");
    el.logoutBtn.classList.add("hidden");
    el.cancelWaBanner.classList.add("hidden");
    el.loginView.classList.remove("hidden");
  }

  function showDashboardView(user) {
    state.currentUser = user;
    state.maxSeats = user.max_seats || 10;
    el.loginView.classList.add("hidden");
    el.dashboardView.classList.remove("hidden");
    el.logoutBtn.classList.remove("hidden");
    applyRoleChrome();
    switchTab(user.role === "admin" ? "overview" : "bookings");
    startPolling();
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    el.tabs.forEach((btn) => btn.classList.toggle("active", btn.dataset.tab === tabName));
    Object.entries(el.panels).forEach(([key, panel]) => {
      if (panel) panel.classList.toggle("hidden", key !== tabName);
    });
    if (tabName === "overview") loadAnalytics();
    else if (tabName === "leave") loadLeaveRequests();
    else if (tabName === "availability") loadAvailability();
    else if (tabName === "services") loadServicesAdmin();
    else if (tabName === "seats") loadSeatsAdmin();
    else if (tabName === "team") loadUsersAdmin();
  }

  async function loadAnalytics() {
    if (!roleIs("admin")) return;
    try {
      const res = await fetch("/api/admin/analytics");
      if (res.status === 401) return showLoginView();
      if (!res.ok) return;
      const data = await res.json();

      el.ovTodayCompleted.textContent = String(data.today_completed_clients);
      el.ovTodayRevenue.textContent = `₹${Number(data.today_revenue_inr || 0).toLocaleString("en-IN")}`;
      el.ovMonthClientsLabel.textContent = `${data.month_label} Completed`;
      el.ovMonthCompleted.textContent = String(data.monthly_completed_clients);
      el.ovMonthRevLabel.textContent = `${data.month_label} Revenue`;
      el.ovMonthRevenue.textContent = `₹${Number(data.monthly_revenue_inr || 0).toLocaleString("en-IN")}`;
      el.ovZoneSub.textContent = `Completed services in ${data.month_label}`;
      el.ovLiveActive.textContent = `${data.today_active_bookings} active booking${data.today_active_bookings === 1 ? "" : "s"} today`;
      el.ovLivePending.textContent = `${data.today_pending_bookings} pending confirmation · ${data.pending_leave_requests} pending leave request${data.pending_leave_requests === 1 ? "" : "s"}`;

      el.ovZoneList.replaceChildren();
      (data.zone_breakdown || []).forEach((z) => {
        const row = makeEl("div", "admin-item-row");
        const left = makeEl("div", "");
        left.append(
          makeEl("strong", "", z.label),
          makeEl("p", "muted-small", `${z.completed_count} completed`)
        );
        row.append(left, makeEl("strong", "ov-money", `₹${Number(z.revenue_inr || 0).toLocaleString("en-IN")}`));
        el.ovZoneList.appendChild(row);
      });

      el.ovStaffList.replaceChildren();
      (data.staff_performance || []).forEach((st) => {
        const row = makeEl("div", "admin-item-row");
        const left = makeEl("div", "");
        left.append(
          makeEl("strong", "", st.staff_name),
          makeEl("p", "muted-small", `${st.completed_count} client${st.completed_count === 1 ? "" : "s"} completed`)
        );
        row.append(left, makeEl("strong", "ov-money", `₹${Number(st.revenue_inr || 0).toLocaleString("en-IN")}`));
        el.ovStaffList.appendChild(row);
      });

      el.syncMeta.textContent = `Auto-refresh: every 30s · Last synced ${new Date().toLocaleTimeString("en-IN", { timeZone: data.timezone })}`;
    } catch {
      /* ignore transient error */
    }
  }

  function formatApiError(data, fallback) {
    if (!data) return fallback;
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail) && data.detail.length > 0) return data.detail[0].msg || fallback;
    return fallback;
  }

  function formatTimestamp(iso) {
    if (!iso) return "N/A";
    const parsed = new Date(iso);
    if (Number.isNaN(parsed.getTime())) return iso;
    return parsed.toLocaleString("en-IN", { timeZone: document.body.dataset.timezone || "Asia/Kolkata" });
  }

  function showCancelBanner(booking) {
    el.cancelWaTitle.textContent = `Booking ${booking.reference_code} cancelled`;
    el.cancelWaLink.href = booking.cancel_whatsapp_url;
    el.cancelWaBanner.classList.remove("hidden");
  }

  function populateDropdowns() {
    // Staff filter dropdown
    const prevStaff = el.filterStaff.value;
    el.filterStaff.replaceChildren(new Option("All Staff", ""));
    state.staff.forEach((st) => {
      el.filterStaff.appendChild(new Option(st.name, String(st.id)));
    });
    el.filterStaff.value = prevStaff;

    // Leave staff dropdown
    el.leaveStaffSelect.replaceChildren();
    state.staff.filter((st) => st.is_active).forEach((st) => {
      el.leaveStaffSelect.appendChild(new Option(st.name, String(st.id)));
    });

    // Block seat select
    el.blockSeatSelect.replaceChildren();
    state.seats.filter((s) => s.is_active).forEach((s) => {
      el.blockSeatSelect.appendChild(new Option(`${s.name} (Floor ${s.floor_number})`, String(s.id)));
    });

    // User link dropdown
    el.userStaffLink.replaceChildren();
    state.staff.filter((st) => st.is_active).forEach((st) => {
      el.userStaffLink.appendChild(new Option(st.name, String(st.id)));
    });
  }

  async function loadReferenceData() {
    try {
      const promises = [fetch("/api/admin/seats"), fetch("/api/admin/services")];
      const canSeeStaff = roleIs("admin") || roleIs("manager");
      if (canSeeStaff) promises.push(fetch("/api/admin/staff"));
      const responses = await Promise.all(promises);
      if (responses[0].ok) {
        const seatData = await responses[0].json();
        state.seats = seatData.seats || [];
        state.maxSeats = seatData.max_seats || state.maxSeats;
      }
      if (responses[1].ok) state.services = await responses[1].json();
      if (canSeeStaff && responses[2] && responses[2].ok) state.staff = await responses[2].json();
      populateDropdowns();
    } catch {
      /* non-fatal */
    }
  }

  // -------------------------------------------------------------------------
  // Bookings Tab
  // -------------------------------------------------------------------------
  function renderBookings() {
    const q = state.searchQuery.trim().toLowerCase();
    const filtered = q
      ? state.bookings.filter(
          (b) =>
            b.customer_name.toLowerCase().includes(q) ||
            b.reference_code.toLowerCase().includes(q) ||
            b.service_name.toLowerCase().includes(q) ||
            b.seat_name.toLowerCase().includes(q) ||
            b.staff_name.toLowerCase().includes(q)
        )
      : state.bookings;

    el.bookingsContainer.replaceChildren();
    if (filtered.length === 0) {
      el.bookingsContainer.appendChild(makeEl("p", "muted-text", "No bookings match the current filter."));
      return;
    }

    const canAssign = roleIs("admin") || roleIs("manager");
    const canReassign = hasPerm("can_reassign_bookings");
    const canCancel = roleIs("admin") || hasPerm("can_cancel_bookings");
    const isStaff = roleIs("staff");

    filtered.forEach((b) => {
      const isNew = state.newBookingIds.has(b.id);
      const card = makeEl("article", `booking-row-card status-border-${b.status}` + (isNew ? " is-new" : ""));

      const main = makeEl("div", "b-main");
      const col1 = makeEl("div", "b-col");
      const refWrap = makeEl("div", "b-ref-wrap");
      refWrap.appendChild(makeEl("span", "b-ref", b.reference_code));
      if (isNew) refWrap.appendChild(makeEl("span", "new-badge", "NEW"));
      col1.append(
        refWrap,
        makeEl("strong", "b-customer", b.customer_name),
        makeEl("span", "b-meta", b.customer_phone)
      );

      const col2 = makeEl("div", "b-col");
      col2.append(
        makeEl("strong", "", `${b.service_name} (₹${b.price_inr})`),
        makeEl("span", "b-meta", `${b.booking_date} · ${b.slot_label} – ${b.end_label}`),
        makeEl("span", "b-assign-pill", `${b.seat_name} · ${b.staff_name} (${b.floor.includes("2nd") ? "F2" : "F1"})`)
      );
      if (b.notes) col2.appendChild(makeEl("span", "b-notes", `Customer note: ${b.notes}`));
      if (b.manager_note) col2.appendChild(makeEl("div", "manager-note-box", `Manager instruction: ${b.manager_note}`));

      const col3 = makeEl("div", "b-col b-status-col");
      col3.appendChild(makeEl("span", `status-badge status-${b.status}`, b.status));

      main.append(col1, col2, col3);

      // Action bar
      const actions = makeEl("div", "b-actions");
      if (isStaff) {
        if (b.status === "confirmed" && hasPerm("can_complete_own_booking")) {
          const doneBtn = makeEl("button", "btn btn-primary btn-sm", "Mark Completed");
          doneBtn.type = "button";
          doneBtn.addEventListener("click", () => updateBookingStatus(b.id, "completed", doneBtn));
          actions.appendChild(doneBtn);
        }
      } else {
        if (b.status !== "confirmed" && b.status !== "completed") {
          const confirmBtn = makeEl("button", "btn btn-primary btn-sm", "Confirm");
          confirmBtn.type = "button";
          confirmBtn.addEventListener("click", () => updateBookingStatus(b.id, "confirmed", confirmBtn));
          actions.appendChild(confirmBtn);
        }
        if (b.status !== "completed" && b.status !== "cancelled") {
          const completeBtn = makeEl("button", "btn btn-secondary btn-sm", "Complete");
          completeBtn.type = "button";
          completeBtn.addEventListener("click", () => updateBookingStatus(b.id, "completed", completeBtn));
          actions.appendChild(completeBtn);
        }
        if (b.status !== "cancelled" && canCancel) {
          const cancelBtn = makeEl("button", "btn btn-danger-outline btn-sm", "Cancel");
          cancelBtn.type = "button";
          cancelBtn.addEventListener("click", () => updateBookingStatus(b.id, "cancelled", cancelBtn));
          actions.appendChild(cancelBtn);
        }
        if (b.status === "cancelled") {
          const reopenBtn = makeEl("button", "btn btn-secondary btn-sm", "Re-open");
          reopenBtn.type = "button";
          reopenBtn.addEventListener("click", () => updateBookingStatus(b.id, "pending", reopenBtn));
          actions.appendChild(reopenBtn);
        }
      }

      const contactWrap = makeEl("div", "b-contact-actions");
      const callLink = makeEl("a", "btn btn-secondary btn-sm", "Call");
      callLink.href = b.call_url;
      const waLink = makeEl("a", "btn btn-whatsapp btn-sm", "WhatsApp");
      waLink.href = b.whatsapp_url;
      waLink.target = "_blank";
      waLink.rel = "noopener noreferrer";
      contactWrap.append(callLink, waLink);
      if (b.status === "cancelled") {
        const notifyBtn = makeEl("a", "btn btn-secondary btn-sm", "Notify Cancelled");
        notifyBtn.href = b.cancel_whatsapp_url;
        notifyBtn.target = "_blank";
        notifyBtn.rel = "noopener noreferrer";
        contactWrap.appendChild(notifyBtn);
      } else if (b.status === "completed" && b.review_whatsapp_url) {
        const revBtn = makeEl("a", "btn btn-review btn-sm", "Ask for Review ★");
        revBtn.href = b.review_whatsapp_url;
        revBtn.target = "_blank";
        revBtn.rel = "noopener noreferrer";
        contactWrap.appendChild(revBtn);
      }
      actions.appendChild(contactWrap);

      card.append(main, actions);

      // Manager / Admin assignment & internal instruction drawer
      if (canAssign) {
        const assignRow = makeEl("div", "b-assign-bar");
        const seatSel = makeEl("select", "input input-sm");
        seatSel.disabled = !canReassign || b.status === "cancelled";
        state.seats
          .filter((s) => s.is_active && s.seat_zone === b.seat_zone)
          .forEach((s) => seatSel.appendChild(new Option(`${s.name} (F${s.floor_number})`, String(s.id))));
        if (b.seat_id) seatSel.value = String(b.seat_id);

        const staffSel = makeEl("select", "input input-sm");
        staffSel.disabled = !canReassign || b.status === "cancelled";
        state.staff
          .filter((st) => st.is_active && st.service_ids.includes(b.service_id))
          .forEach((st) => staffSel.appendChild(new Option(st.name, String(st.id))));
        if (b.staff_id) staffSel.value = String(b.staff_id);

        const noteInput = makeEl("input", "input input-sm assign-note-input");
        noteInput.type = "text";
        noteInput.maxLength = 300;
        noteInput.placeholder = "Manager instruction for staff (hidden from customer)…";
        noteInput.value = b.manager_note || "";

        const saveAssignBtn = makeEl("button", "btn btn-secondary btn-sm", "Save");
        saveAssignBtn.type = "button";
        saveAssignBtn.addEventListener("click", async () => {
          saveAssignBtn.disabled = true;
          try {
            const payload = { manager_note: noteInput.value.trim() };
            if (canReassign && b.status !== "cancelled") {
              if (seatSel.value) payload.seat_id = Number(seatSel.value);
              if (staffSel.value) payload.staff_id = Number(staffSel.value);
            }
            const res = await fetch(`/api/admin/bookings/${b.id}/assign`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            });
            const data = await res.json();
            if (!res.ok) return showFeedback(formatApiError(data, "Could not update assignment."), true);
            showFeedback(`Updated ${data.reference_code} (${data.seat_name} · ${data.staff_name}).`);
            await loadBookings(false);
          } catch {
            showFeedback("Network error while updating assignment.", true);
          } finally {
            saveAssignBtn.disabled = false;
          }
        });

        assignRow.append(seatSel, staffSel, noteInput, saveAssignBtn);
        card.appendChild(assignRow);
      }

      el.bookingsContainer.appendChild(card);
    });
  }

  async function updateBookingStatus(bookingId, newStatus, btn) {
    clearFeedback();
    if (btn) btn.disabled = true;
    try {
      const res = await fetch(`/api/admin/bookings/${bookingId}/status`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: newStatus }),
      });
      if (res.status === 401) return showLoginView();
      const data = await res.json();
      if (!res.ok) return showFeedback(formatApiError(data, "Could not update status."), true);
      if (newStatus === "cancelled") {
        showCancelBanner(data);
        showFeedback(`Cancelled ${data.reference_code}. Chair & staff slot freed.`);
      } else {
        showFeedback(`Updated ${data.reference_code} → ${newStatus.toUpperCase()}.`);
      }
      await loadBookings(false);
    } catch {
      showFeedback("Network error while updating booking.", true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function loadBookings(isAutoPoll = false) {
    const params = new URLSearchParams();
    if (state.statusFilter) params.set("status", state.statusFilter);
    if (state.dateFilter) params.set("booking_date", state.dateFilter);
    if (!roleIs("staff") && state.floorFilter) params.set("floor_number", state.floorFilter);
    if (!roleIs("staff") && state.staffFilter) params.set("staff_id", state.staffFilter);

    try {
      const res = await fetch(`/api/admin/bookings?${params.toString()}`);
      if (res.status === 401) return showLoginView();
      if (!res.ok) throw new Error("Failed to load bookings.");
      const data = await res.json();

      el.kpiToday.textContent = data.summary.total_today;
      el.kpiPending.textContent = data.summary.pending;
      el.kpiConfirmed.textContent = data.summary.confirmed;
      el.kpiCancelled.textContent = data.summary.cancelled;

      const pendingLeaves = data.summary.pending_leave_requests || 0;
      el.leavePendingBadge.textContent = String(pendingLeaves);
      el.leavePendingBadge.classList.toggle("hidden", pendingLeaves === 0);

      el.syncMeta.textContent = `Auto-refresh: every 30s · Last synced ${new Date().toLocaleTimeString("en-IN", { timeZone: data.timezone })}`;
      if (data.today) {
        if (el.blockDate && !el.blockDate.value) el.blockDate.value = data.today;
        if (el.leaveDate && !el.leaveDate.value) el.leaveDate.value = data.today;
      }
      if (data.demo_mode && data.next_reset_at) {
        el.resetMeta.textContent = `Next auto-reset: ${formatTimestamp(data.next_reset_at)}`;
      } else {
        el.resetMeta.textContent = "";
      }

      const incomingNew = [];
      if (isAutoPoll && state.initialBookingsLoaded) {
        data.bookings.forEach((b) => {
          if (!state.seenBookingIds.has(b.id)) {
            incomingNew.push(b.id);
            state.newBookingIds.add(b.id);
          }
        });
      }
      data.bookings.forEach((b) => state.seenBookingIds.add(b.id));
      state.initialBookingsLoaded = true;
      state.bookings = data.bookings;
      renderBookings();

      if (incomingNew.length > 0) {
        showToast(`${incomingNew.length} new booking${incomingNew.length > 1 ? "s" : ""} arrived!`);
        playNewBookingChime();
      }
    } catch (err) {
      if (!isAutoPoll) showFeedback(err.message || "Error loading bookings.", true);
    }
  }

  // -------------------------------------------------------------------------
  // Leave Requests Tab
  // -------------------------------------------------------------------------
  function renderLeaveRequests() {
    el.leaveList.replaceChildren();
    if (!state.leaveRequests.length) {
      el.leaveList.appendChild(makeEl("p", "muted-text", "No leave requests found."));
      return;
    }
    const canApprove = (roleIs("admin") || roleIs("manager")) && hasPerm("can_approve_leave");

    state.leaveRequests.forEach((lr) => {
      const row = makeEl("div", "admin-item-row");
      const info = makeEl("div", "leave-info");
      const titleLine = makeEl("div", "svc-admin-title");
      titleLine.append(
        makeEl("strong", "", lr.staff_name),
        makeEl("span", `status-badge status-${lr.status === "approved" ? "confirmed" : lr.status === "rejected" ? "cancelled" : "pending"}`, lr.status)
      );
      info.append(
        titleLine,
        makeEl("p", "muted-small", `${lr.leave_date} · ${lr.label}`),
        makeEl("p", "muted-small", `Reason: ${lr.reason}`)
      );
      if (lr.manager_response) {
        info.appendChild(makeEl("p", "muted-small", `Response: ${lr.manager_response}`));
      }

      const actions = makeEl("div", "svc-admin-actions");
      if (canApprove && lr.status === "pending") {
        const approveBtn = makeEl("button", "btn btn-primary btn-sm", "Approve & Block");
        approveBtn.type = "button";
        approveBtn.addEventListener("click", () => reviewLeave(lr.id, "approved", "Approved", approveBtn));

        const rejectBtn = makeEl("button", "btn btn-danger-outline btn-sm", "Reject");
        rejectBtn.type = "button";
        rejectBtn.addEventListener("click", () => reviewLeave(lr.id, "rejected", "Cannot approve for this window", rejectBtn));
        actions.append(approveBtn, rejectBtn);
      }

      row.append(info, actions);
      el.leaveList.appendChild(row);
    });
  }

  async function reviewLeave(leaveId, statusVal, defaultMsg, btn) {
    btn.disabled = true;
    try {
      const res = await fetch(`/api/admin/leave-requests/${leaveId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: statusVal, manager_response: defaultMsg }),
      });
      const data = await res.json();
      if (!res.ok) return showFeedback(formatApiError(data, "Could not review leave request."), true);
      const warn = data.overlapping_bookings > 0 ? ` (${data.overlapping_bookings} active booking(s) overlap — please reassign!)` : "";
      showFeedback(`Leave ${statusVal} for ${data.staff_name}${warn}`);
      await Promise.all([loadLeaveRequests(), loadBookings(false)]);
    } catch {
      showFeedback("Network error while reviewing leave.", true);
    } finally {
      btn.disabled = false;
    }
  }

  async function loadLeaveRequests() {
    try {
      const res = await fetch("/api/admin/leave-requests");
      if (res.status === 401) return showLoginView();
      if (!res.ok) return;
      state.leaveRequests = await res.json();
      renderLeaveRequests();
    } catch {
      /* ignore */
    }
  }

  // -------------------------------------------------------------------------
  // Availability (Scoped Blocks & Weekly Off)
  // -------------------------------------------------------------------------
  function renderWeeklyOff() {
    el.weeklyOffGrid.replaceChildren();
    state.weeklyOff.forEach((day) => {
      const btn = makeEl("button", "weekday-btn" + (day.is_closed ? " is-closed" : ""));
      btn.type = "button";
      btn.append(
        makeEl("span", "wd-name", day.name.slice(0, 3)),
        makeEl("span", "wd-state", day.is_closed ? "Closed" : "Open")
      );
      btn.addEventListener("click", () => {
        day.is_closed = !day.is_closed;
        renderWeeklyOff();
      });
      el.weeklyOffGrid.appendChild(btn);
    });
  }

  function renderBlocks() {
    el.blocksList.replaceChildren();
    if (!state.blocks.length) {
      el.blocksList.appendChild(makeEl("p", "muted-text", "No upcoming blocks."));
      return;
    }
    state.blocks.forEach((blk) => {
      const row = makeEl("div", "admin-item-row");
      const target = blk.scope_type === "seat"
        ? `Chair: ${blk.seat_name}`
        : blk.scope_type === "staff"
        ? `Staff: ${blk.staff_name}`
        : "Entire Salon";
      const info = makeEl("div", "");
      info.append(
        makeEl("strong", "", `${blk.block_date} · ${blk.label} (${target})`),
        makeEl("p", "muted-small", blk.reason || "No reason specified")
      );
      const delBtn = makeEl("button", "btn btn-danger-outline btn-sm", "Remove");
      delBtn.type = "button";
      delBtn.addEventListener("click", async () => {
        delBtn.disabled = true;
        try {
          const res = await fetch(`/api/admin/blocks/${blk.id}`, { method: "DELETE" });
          if (!res.ok) return showFeedback("Could not remove block.", true);
          showFeedback("Block removed.");
          await loadAvailability();
        } finally {
          delBtn.disabled = false;
        }
      });
      row.append(info, delBtn);
      el.blocksList.appendChild(row);
    });
  }

  async function loadAvailability() {
    try {
      const res = await fetch("/api/admin/availability");
      if (res.status === 401) return showLoginView();
      if (!res.ok) return;
      const data = await res.json();
      state.weeklyOff = data.weekly_off || [];
      state.blocks = data.blocks || [];
      renderWeeklyOff();
      renderBlocks();
    } catch {
      /* ignore */
    }
  }

  // -------------------------------------------------------------------------
  // Services Tab (Admin Only)
  // -------------------------------------------------------------------------
  function renderServicesAdmin() {
    el.adminServicesList.replaceChildren();
    state.services.forEach((svc) => {
      const row = makeEl("div", "admin-item-row" + (svc.is_active ? "" : " is-disabled"));
      const info = makeEl("div", "");
      const titleLine = makeEl("div", "svc-admin-title");
      titleLine.append(
        makeEl("strong", "", svc.name),
        makeEl("span", `zone-mini zone-mini-${svc.seat_zone}`, svc.seat_zone),
        makeEl("span", "service-badge", svc.is_active ? "Active" : "Disabled")
      );
      info.append(titleLine, makeEl("p", "muted-small", `${svc.category} · ${svc.duration_min} min · ₹${svc.price_inr}`));

      const actions = makeEl("div", "svc-admin-actions");
      const editBtn = makeEl("button", "btn btn-secondary btn-sm", "Edit");
      editBtn.type = "button";
      editBtn.addEventListener("click", () => {
        state.editingServiceId = svc.id;
        el.svcEditId.value = String(svc.id);
        el.svcName.value = svc.name;
        el.svcCategory.value = svc.category;
        el.svcZone.value = svc.seat_zone;
        el.svcDuration.value = String(svc.duration_min);
        el.svcPrice.value = String(svc.price_inr);
        el.svcDescription.value = svc.description || "";
        el.serviceFormTitle.textContent = `Edit Service: ${svc.name}`;
        el.saveSvcBtn.textContent = "Update Service";
        el.cancelEditSvcBtn.classList.remove("hidden");
        el.serviceForm.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });

      const toggleBtn = makeEl("button", svc.is_active ? "btn btn-danger-outline btn-sm" : "btn btn-primary btn-sm", svc.is_active ? "Disable" : "Enable");
      toggleBtn.type = "button";
      toggleBtn.addEventListener("click", async () => {
        const res = await fetch(`/api/admin/services/${svc.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_active: !svc.is_active }),
        });
        if (!res.ok) return showFeedback("Could not toggle service.", true);
        showFeedback(`${svc.name} ${svc.is_active ? "disabled" : "enabled"}.`);
        await loadServicesAdmin();
      });

      actions.append(editBtn, toggleBtn);
      row.append(info, actions);
      el.adminServicesList.appendChild(row);
    });
  }

  function resetServiceForm() {
    state.editingServiceId = null;
    el.svcEditId.value = "";
    el.serviceForm.reset();
    el.svcDuration.value = "30";
    el.svcPrice.value = "500";
    el.serviceFormTitle.textContent = "Add New Service (Admin Only)";
    el.saveSvcBtn.textContent = "Add Service";
    el.cancelEditSvcBtn.classList.add("hidden");
  }

  async function loadServicesAdmin() {
    const res = await fetch("/api/admin/services");
    if (res.status === 401) return showLoginView();
    if (!res.ok) return;
    state.services = await res.json();
    renderServicesAdmin();
  }

  // -------------------------------------------------------------------------
  // Seats / Chairs Tab (Admin Only + MAX_SEATS Quota)
  // -------------------------------------------------------------------------
  function renderSeatsAdmin() {
    const used = state.seats.length;
    const cap = state.maxSeats || 10;
    const pct = Math.min(100, Math.round((used / cap) * 100));
    el.seatQuotaPill.textContent = `${used} / ${cap} Seats`;
    el.seatQuotaFill.style.width = `${pct}%`;
    const atCap = used >= cap;
    el.addSeatBtn.disabled = atCap;
    el.seatLimitMsg.classList.toggle("hidden", !atCap);

    el.adminSeatsList.replaceChildren();
    state.seats.forEach((s) => {
      const row = makeEl("div", "admin-item-row" + (s.is_active ? "" : " is-disabled"));
      const info = makeEl("div", "");
      const title = makeEl("div", "svc-admin-title");
      title.append(
        makeEl("strong", "", s.name),
        makeEl("span", `zone-mini zone-mini-${s.seat_zone}`, `Floor ${s.floor_number} · ${s.seat_zone}`),
        makeEl("span", "service-badge", s.is_active ? "Active" : "Disabled")
      );
      info.append(title, makeEl("p", "muted-small", `${s.zone_label} · ${s.spot_label}`));

      const toggleBtn = makeEl("button", s.is_active ? "btn btn-danger-outline btn-sm" : "btn btn-primary btn-sm", s.is_active ? "Disable" : "Enable");
      toggleBtn.type = "button";
      toggleBtn.addEventListener("click", async () => {
        const res = await fetch(`/api/admin/seats/${s.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_active: !s.is_active }),
        });
        if (!res.ok) return showFeedback("Could not update chair.", true);
        showFeedback(`${s.name} ${s.is_active ? "disabled" : "enabled"}.`);
        await loadSeatsAdmin();
      });

      row.append(info, toggleBtn);
      el.adminSeatsList.appendChild(row);
    });
  }

  async function loadSeatsAdmin() {
    const res = await fetch("/api/admin/seats");
    if (res.status === 401) return showLoginView();
    if (!res.ok) return;
    const data = await res.json();
    state.seats = data.seats || [];
    state.maxSeats = data.max_seats || 10;
    populateDropdowns();
    renderSeatsAdmin();
  }

  // -------------------------------------------------------------------------
  // Staff CRUD & Team & Roles Tab (Admin Only — Add / Fire / Grant / Revoke)
  // -------------------------------------------------------------------------
  function renderStaffSkillCheckboxes(selectedIds = []) {
    if (!el.staffSkillsGrid) return;
    const selSet = new Set(selectedIds);
    el.staffSkillsGrid.replaceChildren();
    state.services.forEach((svc) => {
      const lbl = makeEl("label", "perm-toggle");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.value = String(svc.id);
      cb.checked = selSet.has(svc.id);
      lbl.append(cb, document.createTextNode(`${svc.name} (${svc.seat_zone})`));
      el.staffSkillsGrid.appendChild(lbl);
    });
  }

  function resetStaffForm() {
    state.editingStaffId = null;
    if (el.staffEditId) el.staffEditId.value = "";
    if (el.staffForm) el.staffForm.reset();
    if (el.staffExpInput) el.staffExpInput.value = "3";
    if (el.staffFormTitle) el.staffFormTitle.textContent = "Add Staff Member (Admin Only)";
    if (el.saveStaffBtn) el.saveStaffBtn.textContent = "Add Staff Member";
    if (el.cancelEditStaffBtn) el.cancelEditStaffBtn.classList.add("hidden");
    renderStaffSkillCheckboxes([]);
  }

  function renderStaffAdmin() {
    if (!el.adminStaffList) return;
    el.adminStaffList.replaceChildren();
    const svcNameMap = new Map(state.services.map((s) => [s.id, s.name]));

    state.staff.forEach((st) => {
      const row = makeEl("div", "admin-item-row" + (st.is_active ? "" : " is-disabled"));
      const info = makeEl("div", "");
      const titleLine = makeEl("div", "svc-admin-title");
      titleLine.append(
        makeEl("strong", "", st.name),
        makeEl("span", "zone-mini", `Floor ${st.home_floor}`),
        makeEl("span", "service-badge", st.is_active ? "Active" : "Removed / Inactive")
      );
      const skillNames = (st.service_ids || []).map((id) => svcNameMap.get(id)).filter(Boolean).join(", ");
      info.append(
        titleLine,
        makeEl("p", "muted-small", `${st.role_title} · ${st.experience_years}y exp · ${skillNames || "No services assigned"}`)
      );

      const actions = makeEl("div", "svc-admin-actions");
      const editBtn = makeEl("button", "btn btn-secondary btn-sm", "Edit");
      editBtn.type = "button";
      editBtn.addEventListener("click", () => {
        state.editingStaffId = st.id;
        el.staffEditId.value = String(st.id);
        el.staffNameInput.value = st.name;
        el.staffRoleInput.value = st.role_title;
        el.staffTagInput.value = st.specialty_tag || "";
        el.staffExpInput.value = String(st.experience_years);
        el.staffFloorInput.value = String(st.home_floor);
        el.staffBioInput.value = st.bio || "";
        el.staffFormTitle.textContent = `Edit Staff: ${st.name}`;
        el.saveStaffBtn.textContent = "Update Staff";
        el.cancelEditStaffBtn.classList.remove("hidden");
        renderStaffSkillCheckboxes(st.service_ids || []);
        el.staffForm.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });

      const toggleBtn = makeEl(
        "button",
        st.is_active ? "btn btn-danger-outline btn-sm" : "btn btn-primary btn-sm",
        st.is_active ? "Remove Staff" : "Rehire / Enable"
      );
      toggleBtn.type = "button";
      toggleBtn.addEventListener("click", async () => {
        toggleBtn.disabled = true;
        try {
          const res = await fetch(`/api/admin/staff/${st.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ is_active: !st.is_active }),
          });
          const data = await res.json();
          if (!res.ok) return showFeedback(formatApiError(data, "Could not update staff."), true);
          showFeedback(
            st.is_active
              ? `${st.name} removed — hidden from bookings and linked login revoked.`
              : `${st.name} re-enabled for bookings.`
          );
          await loadReferenceData();
          await loadUsersAdmin();
        } finally {
          toggleBtn.disabled = false;
        }
      });

      actions.append(editBtn, toggleBtn);
      row.append(info, actions);
      el.adminStaffList.appendChild(row);
    });
  }

  function renderUsersAdmin() {
    el.adminUsersList.replaceChildren();
    state.users.forEach((u) => {
      const card = makeEl("div", "user-rbac-card" + (u.is_active ? "" : " is-disabled"));
      const top = makeEl("div", "user-rbac-top");
      const meta = makeEl("div", "");
      const titleLine = makeEl("div", "svc-admin-title");
      titleLine.append(
        makeEl("strong", "", u.display_name),
        makeEl("span", `role-badge role-${u.role}`, u.role),
        makeEl("span", "service-badge", u.is_active ? "Active" : "Disabled")
      );
      meta.append(
        titleLine,
        makeEl("p", "muted-small", `@${u.username}` + (u.staff_name ? ` · Linked to ${u.staff_name}` : ""))
      );
      top.appendChild(meta);

      if (u.role !== "admin") {
        const activeBtn = makeEl("button", u.is_active ? "btn btn-danger-outline btn-sm" : "btn btn-primary btn-sm", u.is_active ? "Disable Account" : "Enable Account");
        activeBtn.type = "button";
        activeBtn.addEventListener("click", async () => {
          const res = await fetch(`/api/admin/users/${u.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ is_active: !u.is_active }),
          });
          const data = await res.json();
          if (!res.ok) return showFeedback(formatApiError(data, "Could not update account."), true);
          showFeedback(`${u.username} ${u.is_active ? "disabled (session revoked)" : "enabled"}.`);
          await loadUsersAdmin();
        });
        top.appendChild(activeBtn);
      }

      card.appendChild(top);

      if (u.role !== "admin") {
        const permGrid = makeEl("div", "perm-grid");
        Object.entries(u.permissions || {}).forEach(([permKey, enabled]) => {
          const lbl = makeEl("label", "perm-toggle");
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = Boolean(enabled);
          cb.addEventListener("change", async () => {
            const res = await fetch(`/api/admin/users/${u.id}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ permissions: { [permKey]: cb.checked } }),
            });
            const data = await res.json();
            if (!res.ok) {
              cb.checked = !cb.checked;
              return showFeedback(formatApiError(data, "Could not update permission."), true);
            }
            showFeedback(`${u.username}: ${PERM_LABELS[permKey] || permKey} ${cb.checked ? "granted" : "revoked"}.`);
          });
          lbl.append(cb, document.createTextNode(PERM_LABELS[permKey] || permKey));
          permGrid.appendChild(lbl);
        });
        card.appendChild(permGrid);
      } else {
        card.appendChild(makeEl("p", "muted-small", "Full owner access (Services, Chairs, Users & Demo Reset are Admin-only)."));
      }

      el.adminUsersList.appendChild(card);
    });
  }

  async function loadUsersAdmin() {
    renderStaffAdmin();
    renderStaffSkillCheckboxes(
      state.editingStaffId
        ? ((state.staff.find((s) => s.id === state.editingStaffId) || {}).service_ids || [])
        : []
    );
    const res = await fetch("/api/admin/users");
    if (res.status === 401) return showLoginView();
    if (!res.ok) return;
    state.users = await res.json();
    renderUsersAdmin();
  }

  // -------------------------------------------------------------------------
  // Polling & Event Listeners
  // -------------------------------------------------------------------------
  function startPolling() {
    stopPolling();
    state.pollTimer = setInterval(() => {
      if (document.visibilityState === "visible" && state.currentUser) {
        if (roleIs("admin")) loadAnalytics();
        else loadBookings(true);
      }
    }, POLL_INTERVAL_MS);
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  document.querySelectorAll(".demo-fill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      el.loginUsername.value = btn.dataset.user || "";
      el.loginPassword.value = btn.dataset.pass || "";
    });
  });

  el.togglePwBtn.addEventListener("click", () => {
    const show = el.loginPassword.type === "password";
    el.loginPassword.type = show ? "text" : "password";
    el.togglePwBtn.textContent = show ? "Hide" : "Show";
  });

  el.loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    el.loginError.classList.add("hidden");
    el.loginBtn.disabled = true;
    el.loginBtnText.textContent = "Signing In…";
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
      if (!res.ok) return showLoginError(formatApiError(data, "Invalid credentials."));
      el.loginForm.reset();
      try {
        window.sessionStorage.setItem(TAB_SESSION_KEY, "1");
      } catch {
        /* ignore */
      }
      showDashboardView(data);
      await loadReferenceData();
      if (data.role === "admin") await loadAnalytics();
      else await loadBookings(false);
    } catch {
      showLoginError("Network error while signing in.");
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

  el.soundToggleBtn.addEventListener("click", () => {
    state.soundEnabled = !state.soundEnabled;
    try {
      window.localStorage.setItem(SOUND_PREF_KEY, state.soundEnabled ? "1" : "0");
    } catch {
      /* ignore */
    }
    updateSoundButton();
    if (state.soundEnabled) playNewBookingChime();
  });

  el.refreshBtn.addEventListener("click", () => {
    loadReferenceData();
    if (roleIs("admin")) {
      loadAnalytics();
    } else {
      loadBookings(false);
    }
    if (state.activeTab === "leave") loadLeaveRequests();
    else if (state.activeTab === "availability") loadAvailability();
    else if (state.activeTab === "services") loadServicesAdmin();
    else if (state.activeTab === "seats") loadSeatsAdmin();
    else if (state.activeTab === "team") loadUsersAdmin();
    showToast("Refreshed.");
  });

  if (el.resetDemoBtn) {
    el.resetDemoBtn.addEventListener("click", async () => {
      el.resetDemoBtn.disabled = true;
      try {
        const res = await fetch("/api/admin/reset-demo", { method: "POST" });
        const data = await res.json();
        if (!res.ok) return showFeedback(formatApiError(data, "Demo reset failed."), true);
        state.newBookingIds.clear();
        state.seenBookingIds.clear();
        state.initialBookingsLoaded = false;
        resetServiceForm();
        resetStaffForm();
        showFeedback("Demo reset complete — 9 services, 10 chairs across 2 floors, 5 staff, and sample bookings restored.");
        await loadReferenceData();
        await Promise.all([loadAnalytics(), loadAvailability(), loadServicesAdmin(), loadSeatsAdmin(), loadUsersAdmin()]);
      } finally {
        el.resetDemoBtn.disabled = false;
      }
    });
  }

  el.dismissCancelWaBtn.addEventListener("click", () => el.cancelWaBanner.classList.add("hidden"));

  el.tabs.forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  el.statusFilters.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      el.statusFilters.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.statusFilter = chip.dataset.status || "";
      loadBookings(false);
    });
  });

  el.filterFloor.addEventListener("change", () => {
    state.floorFilter = el.filterFloor.value;
    loadBookings(false);
  });
  el.filterStaff.addEventListener("change", () => {
    state.staffFilter = el.filterStaff.value;
    loadBookings(false);
  });
  el.searchInput.addEventListener("input", () => {
    state.searchQuery = el.searchInput.value;
    renderBookings();
  });
  el.filterDate.addEventListener("change", () => {
    state.dateFilter = el.filterDate.value;
    loadBookings(false);
  });
  el.clearDateBtn.addEventListener("click", () => {
    state.dateFilter = "";
    el.filterDate.value = "";
    loadBookings(false);
  });

  el.leaveFullDay.addEventListener("change", () => {
    el.leaveTimeRow.classList.toggle("hidden", el.leaveFullDay.checked);
  });

  el.leaveForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      leave_date: el.leaveDate.value,
      is_full_day: el.leaveFullDay.checked,
      reason: el.leaveReason.value.trim(),
    };
    if (!roleIs("staff") && el.leaveStaffSelect.value) payload.staff_id = Number(el.leaveStaffSelect.value);
    if (!el.leaveFullDay.checked) {
      payload.start_time = el.leaveStart.value;
      payload.end_time = el.leaveEnd.value;
    }
    const res = await fetch("/api/admin/leave-requests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) return showFeedback(formatApiError(data, "Could not submit leave request."), true);
    const prevLeaveDate = el.leaveDate.value;
    el.leaveForm.reset();
    el.leaveDate.value = prevLeaveDate;
    el.leaveFullDay.checked = true;
    el.leaveTimeRow.classList.add("hidden");
    showFeedback("Leave request submitted for Manager/Admin approval.");
    await Promise.all([loadLeaveRequests(), loadBookings(false)]);
  });

  el.blockScope.addEventListener("change", () => {
    el.blockSeatField.classList.toggle("hidden", el.blockScope.value !== "seat");
  });
  el.blockFullDay.addEventListener("change", () => {
    el.blockTimeRow.classList.toggle("hidden", el.blockFullDay.checked);
  });
  el.saveWeeklyOffBtn.addEventListener("click", async () => {
    const closed = state.weeklyOff.filter((d) => d.is_closed).map((d) => d.weekday);
    const res = await fetch("/api/admin/weekly-off", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ closed_weekdays: closed }),
    });
    if (!res.ok) return showFeedback("Could not save weekly off.", true);
    showFeedback("Weekly off schedule updated.");
    await loadAvailability();
  });
  el.blockForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      scope_type: el.blockScope.value,
      block_date: el.blockDate.value,
      is_full_day: el.blockFullDay.checked,
      reason: el.blockReason.value.trim(),
    };
    if (payload.scope_type === "seat") payload.seat_id = Number(el.blockSeatSelect.value);
    if (!payload.is_full_day) {
      payload.start_time = el.blockStart.value;
      payload.end_time = el.blockEnd.value;
    }
    const res = await fetch("/api/admin/blocks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) return showFeedback(formatApiError(data, "Could not add block."), true);
    const warn = data.overlapping_bookings > 0 ? ` (${data.overlapping_bookings} active booking(s) overlap)` : "";
    showFeedback(`Block added${warn}.`);
    el.blockReason.value = "";
    await loadAvailability();
  });

  el.cancelEditSvcBtn.addEventListener("click", resetServiceForm);
  el.serviceForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      name: el.svcName.value.trim(),
      category: el.svcCategory.value.trim(),
      seat_zone: el.svcZone.value,
      duration_min: Number(el.svcDuration.value),
      price_inr: Number(el.svcPrice.value),
      description: el.svcDescription.value.trim(),
    };
    const isEdit = state.editingServiceId !== null;
    const url = isEdit ? `/api/admin/services/${state.editingServiceId}` : "/api/admin/services";
    const res = await fetch(url, {
      method: isEdit ? "PATCH" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) return showFeedback(formatApiError(data, "Could not save service."), true);
    showFeedback(isEdit ? `Updated ${data.name}.` : `Added ${data.name}.`);
    resetServiceForm();
    await loadServicesAdmin();
  });

  el.seatForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await fetch("/api/admin/seats", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: el.seatName.value.trim(),
        floor_number: Number(el.seatFloor.value),
        seat_zone: el.seatZone.value,
        spot_label: el.seatSpot.value.trim(),
        zone_label: el.seatZone.options[el.seatZone.selectedIndex].text,
      }),
    });
    const data = await res.json();
    if (!res.ok) return showFeedback(formatApiError(data, "Could not add chair."), true);
    el.seatForm.reset();
    showFeedback(`Added ${data.name}.`);
    await loadSeatsAdmin();
  });

  if (el.cancelEditStaffBtn) {
    el.cancelEditStaffBtn.addEventListener("click", resetStaffForm);
  }
  if (el.staffForm) {
    el.staffForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const checkedSkills = Array.from(el.staffSkillsGrid.querySelectorAll("input:checked")).map((cb) => Number(cb.value));
      const payload = {
        name: el.staffNameInput.value.trim(),
        role_title: el.staffRoleInput.value.trim(),
        specialty_tag: el.staffTagInput.value.trim() || "Specialist",
        experience_years: Number(el.staffExpInput.value || 0),
        home_floor: Number(el.staffFloorInput.value),
        bio: el.staffBioInput.value.trim(),
        service_ids: checkedSkills,
      };
      const isEdit = state.editingStaffId !== null;
      const url = isEdit ? `/api/admin/staff/${state.editingStaffId}` : "/api/admin/staff";
      const res = await fetch(url, {
        method: isEdit ? "PATCH" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) return showFeedback(formatApiError(data, "Could not save staff member."), true);
      showFeedback(isEdit ? `Updated ${data.name}.` : `Added ${data.name} to team.`);
      resetStaffForm();
      await loadReferenceData();
      await loadUsersAdmin();
    });
  }

  el.userRole.addEventListener("change", () => {
    el.userStaffLinkField.classList.toggle("hidden", el.userRole.value !== "staff");
  });
  el.userForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      username: el.userUsername.value.trim(),
      display_name: el.userDisplay.value.trim(),
      role: el.userRole.value,
      password: el.userPassword.value,
    };
    if (payload.role === "staff") {
      if (!el.userStaffLink.value) {
        return showFeedback("Please add an active staff member before creating a staff login.", true);
      }
      payload.staff_id = Number(el.userStaffLink.value);
    }
    const res = await fetch("/api/admin/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) return showFeedback(formatApiError(data, "Could not create user."), true);
    el.userForm.reset();
    el.userStaffLinkField.classList.add("hidden");
    showFeedback(`Created ${data.role} account @${data.username}.`);
    await loadUsersAdmin();
  });

  window.addEventListener("scroll", () => el.header.classList.toggle("scrolled", window.scrollY > 12), { passive: true });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.currentUser) {
      if (roleIs("admin")) loadAnalytics();
      else loadBookings(true);
    }
  });

  async function init() {
    updateSoundButton();
    // Strict tab-close auto-logout: sessionStorage clears the instant this tab closes
    let tabActive = false;
    try {
      tabActive = window.sessionStorage.getItem(TAB_SESSION_KEY) === "1";
    } catch {
      tabActive = false;
    }
    if (!tabActive) {
      try {
        await fetch("/api/admin/logout", { method: "POST" });
      } catch {
        /* ignore */
      }
      showLoginView();
      return;
    }
    try {
      const res = await fetch("/api/admin/me");
      if (res.ok) {
        const user = await res.json();
        showDashboardView(user);
        await loadReferenceData();
        if (user.role === "admin") await loadAnalytics();
        else await loadBookings(false);
      } else {
        showLoginView();
      }
    } catch {
      showLoginView();
    }
  }

  init();
})();
