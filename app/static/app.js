(() => {
  "use strict";

  const state = {
    services: [],
    selectedCategory: "All",
    selectedService: null,
    selectedSlot: null,
    bookingDate: document.body.dataset.minDate || "",
    minDate: document.body.dataset.minDate || "",
    maxDate: document.body.dataset.maxDate || "",
    lastRefCode: "",
  };

  const el = {
    header: document.getElementById("site-header"),
    heroSection: document.getElementById("hero-section"),
    bookingIntro: document.getElementById("booking-intro"),
    stepper: document.getElementById("booking-stepper"),
    fill1: document.getElementById("stepper-fill-1"),
    fill2: document.getElementById("stepper-fill-2"),
    categoryFilters: document.getElementById("category-filters"),
    servicesList: document.getElementById("services-list"),
    quickDates: document.getElementById("quick-dates"),
    bookingDate: document.getElementById("booking-date"),
    slotsContainer: document.getElementById("slots-container"),
    slotHelper: document.getElementById("slot-helper"),
    stepDatetime: document.getElementById("step-datetime"),
    stepDetails: document.getElementById("step-details"),
    selectionSummary: document.getElementById("selection-summary"),
    ticketService: document.getElementById("ticket-service"),
    ticketDatetime: document.getElementById("ticket-datetime"),
    ticketPrice: document.getElementById("ticket-price"),
    bookingForm: document.getElementById("booking-form"),
    customerName: document.getElementById("customer-name"),
    customerPhone: document.getElementById("customer-phone"),
    customerNotes: document.getElementById("customer-notes"),
    formError: document.getElementById("form-error"),
    submitBtn: document.getElementById("submit-btn"),
    submitBtnText: document.getElementById("submit-btn-text"),
    submitSpinner: document.getElementById("submit-spinner"),
    bookingSteps: document.getElementById("booking-steps"),
    confirmationCard: document.getElementById("confirmation-card"),
    confirmRefCode: document.getElementById("confirm-ref-code"),
    copyRefBtn: document.getElementById("copy-ref-btn"),
    confirmDetails: document.getElementById("confirm-details"),
    whatsappLink: document.getElementById("whatsapp-link"),
    whatsappNote: document.getElementById("whatsapp-note"),
    trackLink: document.getElementById("track-link"),
    bookAnotherBtn: document.getElementById("book-another-btn"),
    stickyBar: document.getElementById("sticky-bar"),
    stickyService: document.getElementById("sticky-service"),
    stickySlot: document.getElementById("sticky-slot"),
    stickyCta: document.getElementById("sticky-cta"),
    toast: document.getElementById("toast"),
  };

  let toastTimer = null;

  function showToast(message, isError = false) {
    if (!el.toast) return;
    clearTimeout(toastTimer);
    el.toast.textContent = message;
    el.toast.className = "toast" + (isError ? " toast-error" : "");
    toastTimer = setTimeout(() => el.toast.classList.add("hidden"), 2600);
  }

  function showError(message) {
    el.formError.textContent = message;
    el.formError.classList.remove("hidden");
  }

  function clearError() {
    el.formError.textContent = "";
    el.formError.classList.add("hidden");
  }

  function initScrollEffects() {
    window.addEventListener(
      "scroll",
      () => {
        el.header.classList.toggle("scrolled", window.scrollY > 12);
      },
      { passive: true }
    );

    const nodes = document.querySelectorAll(".reveal");
    if (!("IntersectionObserver" in window)) {
      nodes.forEach((n) => n.classList.add("is-visible"));
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.08 }
    );
    nodes.forEach((n) => observer.observe(n));
  }

  function updateStepper() {
    const items = el.stepper.querySelectorAll(".stepper-item");
    const hasSvc = Boolean(state.selectedService);
    const hasSlot = Boolean(state.selectedSlot);

    items.forEach((item) => {
      const step = Number(item.dataset.step);
      item.classList.remove("active", "done");
      if (step === 1) {
        item.classList.add(hasSvc ? "done" : "active");
      } else if (step === 2) {
        if (hasSlot) item.classList.add("done");
        else if (hasSvc) item.classList.add("active");
      } else if (step === 3 && hasSlot) {
        item.classList.add("active");
      }
    });

    el.fill1.classList.toggle("filled", hasSvc);
    el.fill2.classList.toggle("filled", hasSlot);
  }

  function formatDisplayDate(isoDate) {
    const parts = isoDate.split("-").map(Number);
    if (parts.length !== 3) return isoDate;
    const d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
    return d.toLocaleDateString("en-IN", {
      weekday: "short",
      day: "numeric",
      month: "short",
      timeZone: "UTC",
    });
  }

  function renderQuickDates() {
    if (!state.minDate) return;
    const [y, m, d] = state.minDate.split("-").map(Number);
    el.quickDates.replaceChildren();

    for (let offset = 0; offset < 7; offset += 1) {
      const dt = new Date(Date.UTC(y, m - 1, d + offset));
      const iso = dt.toISOString().slice(0, 10);
      if (state.maxDate && iso > state.maxDate) break;

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "date-chip" + (state.bookingDate === iso ? " active" : "");

      const daySpan = document.createElement("span");
      daySpan.className = "dc-day";
      daySpan.textContent =
        offset === 0
          ? "Today"
          : offset === 1
          ? "Tmrw"
          : dt.toLocaleDateString("en-IN", { weekday: "short", timeZone: "UTC" });

      const numSpan = document.createElement("span");
      numSpan.className = "dc-num";
      numSpan.textContent = dt.toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });

      btn.append(daySpan, numSpan);
      btn.addEventListener("click", () => {
        state.bookingDate = iso;
        el.bookingDate.value = iso;
        state.selectedSlot = null;
        clearError();
        renderQuickDates();
        updateSummaryUI();
        loadSlots();
      });
      el.quickDates.appendChild(btn);
    }
  }

  function updateSummaryUI() {
    updateStepper();
    if (!state.selectedService) {
      el.selectionSummary.classList.add("hidden");
      el.stickyBar.classList.remove("visible");
      return;
    }

    if (!state.selectedSlot) {
      el.selectionSummary.classList.add("hidden");
      el.stickyService.textContent = `${state.selectedService.name} • ₹${state.selectedService.price_inr}`;
      el.stickySlot.textContent = "Now pick a time slot";
      el.stickyCta.href = "#step-datetime";
      el.stickyCta.textContent = "Pick Slot →";
      el.stickyBar.classList.add("visible");
      return;
    }

    el.ticketService.textContent = `${state.selectedService.name} (${state.selectedService.duration_min} min)`;
    el.ticketDatetime.textContent = `${formatDisplayDate(state.bookingDate)} at ${state.selectedSlot.label}`;
    el.ticketPrice.textContent = `₹${state.selectedService.price_inr}`;
    el.selectionSummary.classList.remove("hidden");

    el.stickyService.textContent = `${state.selectedService.name} • ₹${state.selectedService.price_inr}`;
    el.stickySlot.textContent = `${formatDisplayDate(state.bookingDate)} • ${state.selectedSlot.label}`;
    el.stickyCta.href = "#step-details";
    el.stickyCta.textContent = "Continue →";
    el.stickyBar.classList.add("visible");
  }

  function renderCategories() {
    const categories = ["All", ...new Set(state.services.map((s) => s.category))];
    el.categoryFilters.replaceChildren();
    categories.forEach((cat) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip" + (state.selectedCategory === cat ? " active" : "");
      btn.textContent = cat;
      btn.addEventListener("click", () => {
        state.selectedCategory = cat;
        renderCategories();
        renderServices();
      });
      el.categoryFilters.appendChild(btn);
    });
  }

  function renderServices() {
    const filtered =
      state.selectedCategory === "All"
        ? state.services
        : state.services.filter((s) => s.category === state.selectedCategory);

    el.servicesList.replaceChildren();
    filtered.forEach((svc) => {
      const isSelected = state.selectedService && state.selectedService.id === svc.id;
      const card = document.createElement("button");
      card.type = "button";
      card.className = "service-card" + (isSelected ? " selected" : "");

      const top = document.createElement("div");
      top.className = "service-top";

      const name = document.createElement("span");
      name.className = "service-name";
      name.textContent = svc.name;

      const price = document.createElement("span");
      price.className = "service-price";
      price.textContent = `₹${svc.price_inr}`;
      top.append(name, price);

      const meta = document.createElement("div");
      meta.className = "service-meta";

      const catBadge = document.createElement("span");
      catBadge.className = "service-badge";
      catBadge.textContent = svc.category;

      const dur = document.createElement("span");
      dur.textContent = `${svc.duration_min} min`;

      const selPill = document.createElement("span");
      selPill.className = "service-selected-pill";
      selPill.textContent = "✓ Selected";
      meta.append(catBadge, dur, selPill);

      const desc = document.createElement("p");
      desc.className = "service-desc";
      desc.textContent = svc.description;

      card.append(top, meta, desc);
      card.addEventListener("click", () => {
        state.selectedService = svc;
        state.selectedSlot = null;
        clearError();
        renderServices();
        updateSummaryUI();
        loadSlots();
        el.stepDatetime.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
      el.servicesList.appendChild(card);
    });
  }

  function renderSlotSkeletons() {
    el.slotsContainer.replaceChildren();
    const grid = document.createElement("div");
    grid.className = "slots-skeleton-grid";
    for (let i = 0; i < 10; i += 1) {
      const box = document.createElement("div");
      box.className = "skeleton-slot";
      grid.appendChild(box);
    }
    el.slotsContainer.appendChild(grid);
  }

  function slotPeriod(hhmm) {
    const hour = Number(hhmm.split(":")[0]);
    if (hour < 12) return "Morning";
    if (hour < 17) return "Afternoon";
    return "Evening";
  }

  function renderGroupedSlots(slots, closedReason = null) {
    el.slotsContainer.replaceChildren();
    if (closedReason) {
      const notice = document.createElement("div");
      notice.className = "closed-day-banner";
      notice.textContent = closedReason;
      el.slotsContainer.appendChild(notice);
      return;
    }
    const groups = { Morning: [], Afternoon: [], Evening: [] };
    slots.forEach((slot) => {
      groups[slotPeriod(slot.time)].push(slot);
    });

    let totalOpen = 0;
    Object.entries(groups).forEach(([period, list]) => {
      if (!list.length) return;
      const openInGroup = list.filter((s) => s.available).length;
      totalOpen += openInGroup;

      const section = document.createElement("div");
      section.className = "slot-group";

      const head = document.createElement("div");
      head.className = "slot-group-head";

      const label = document.createElement("span");
      label.textContent = period;

      const count = document.createElement("span");
      count.className = "slot-group-count";
      count.textContent = openInGroup > 0 ? `${openInGroup} open` : "Full";
      head.append(label, count);

      const grid = document.createElement("div");
      grid.className = "slots-grid";

      list.forEach((slot) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "slot-btn";
        btn.textContent = slot.label;
        if (!slot.available) {
          btn.disabled = true;
          if (slot.reason === "past") btn.title = "Already passed (IST)";
          else if (slot.reason === "too_late") btn.title = "Service would end after closing time";
          else if (slot.reason === "weekly_off") btn.title = "Salon weekly off";
          else if (slot.reason === "blocked") btn.title = "Blocked by salon";
          else btn.title = "Overlaps an existing booking";
        } else {
          if (state.selectedSlot && state.selectedSlot.time === slot.time) {
            btn.classList.add("selected");
          }
          btn.addEventListener("click", () => {
            state.selectedSlot = slot;
            clearError();
            el.slotsContainer.querySelectorAll(".slot-btn.selected").forEach((n) => n.classList.remove("selected"));
            btn.classList.add("selected");
            updateSummaryUI();
            if (window.innerWidth < 720) {
              setTimeout(() => el.stepDetails.scrollIntoView({ behavior: "smooth", block: "start" }), 180);
            }
          });
        }
        grid.appendChild(btn);
      });

      section.append(head, grid);
      el.slotsContainer.appendChild(section);
    });

    if (totalOpen === 0) {
      const empty = document.createElement("p");
      empty.className = "muted-text";
      empty.textContent = "No slots left for this service on this day. Tap tomorrow or another quick date above.";
      el.slotsContainer.appendChild(empty);
    }
  }

  async function loadServices() {
    try {
      const res = await fetch("/api/services");
      if (!res.ok) throw new Error("Unable to load services right now.");
      state.services = await res.json();
      renderCategories();
      if (state.services.length > 0 && !state.selectedService) {
        state.selectedService = state.services[0];
      }
      renderServices();
      updateSummaryUI();
      await loadSlots();
    } catch (err) {
      el.servicesList.textContent = err.message || "Could not load services.";
    }
  }

  async function loadSlots() {
    if (!state.selectedService || !state.bookingDate) return;
    el.slotHelper.textContent =
      `Showing ${state.selectedService.duration_min}-min slots for ${state.selectedService.name} (${document.body.dataset.timezone}).`;
    renderSlotSkeletons();

    const params = new URLSearchParams({
      booking_date: state.bookingDate,
      service_id: String(state.selectedService.id),
    });

    try {
      const res = await fetch(`/api/slots?${params.toString()}`);
      const data = await res.json();
      if (!res.ok) {
        el.slotsContainer.textContent = data.detail || "Unable to load slots.";
        return;
      }
      renderGroupedSlots(data.slots, data.closed_reason || null);
      updateSummaryUI();
    } catch {
      el.slotsContainer.textContent = "Network error while checking slots. Please refresh.";
    }
  }

  function formatApiError(data) {
    if (!data) return "Something went wrong. Please try again.";
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail) && data.detail.length > 0) {
      return data.detail[0].msg || "Please check your booking details.";
    }
    return "Could not complete booking.";
  }

  function showConfirmation(result) {
    state.lastRefCode = result.reference_code;
    el.confirmRefCode.textContent = result.reference_code;
    el.confirmDetails.replaceChildren();

    const rows = [
      ["Service", `${result.service_name} (${result.duration_min} min)`],
      ["Price", `₹${result.price_inr}`],
      ["Date", formatDisplayDate(result.booking_date)],
      ["Time", `${result.slot_label} – ${result.end_label}`],
      ["Name", result.customer_name],
      ["Status", result.status.toUpperCase()],
    ];

    rows.forEach(([label, value]) => {
      const row = document.createElement("div");
      row.className = "summary-row";
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = value;
      row.append(dt, dd);
      el.confirmDetails.appendChild(row);
    });

    el.whatsappLink.href = result.whatsapp_url;
    el.whatsappNote.textContent = result.whatsapp_note;
    if (el.trackLink && result.track_url) {
      el.trackLink.href = result.track_url;
    }

    el.bookingSteps.classList.add("hidden");
    el.stepper.classList.add("hidden");
    if (el.heroSection) el.heroSection.classList.add("hidden");
    if (el.bookingIntro) el.bookingIntro.classList.add("hidden");
    el.stickyBar.classList.remove("visible");
    el.confirmationCard.classList.remove("hidden");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  el.copyRefBtn.addEventListener("click", async () => {
    if (!state.lastRefCode) return;
    try {
      await navigator.clipboard.writeText(state.lastRefCode);
      el.copyRefBtn.textContent = "Copied!";
      showToast("Booking reference copied.");
      setTimeout(() => {
        el.copyRefBtn.textContent = "Copy";
      }, 1800);
    } catch {
      showToast("Could not copy automatically.", true);
    }
  });

  el.bookingDate.addEventListener("change", () => {
    state.bookingDate = el.bookingDate.value;
    state.selectedSlot = null;
    clearError();
    renderQuickDates();
    updateSummaryUI();
    loadSlots();
  });

  el.bookingForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearError();

    if (!state.selectedService) {
      showError("Please choose a service first.");
      return;
    }
    if (!state.selectedSlot) {
      showError("Please pick an available time slot.");
      el.stepDatetime.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }

    const name = el.customerName.value.trim();
    const phone = el.customerPhone.value.trim();
    if (name.length < 2) {
      showError("Please enter your name (at least 2 characters).");
      el.customerName.focus();
      return;
    }
    if (phone.replace(/\D+/g, "").length < 10) {
      showError("Please enter a valid 10-digit phone number (fake numbers allowed for demo).");
      el.customerPhone.focus();
      return;
    }

    el.submitBtn.disabled = true;
    el.submitBtnText.textContent = "Reserving Slot…";
    el.submitSpinner.classList.remove("hidden");

    try {
      const res = await fetch("/api/bookings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          service_id: state.selectedService.id,
          customer_name: name,
          customer_phone: phone,
          booking_date: state.bookingDate,
          slot_time: state.selectedSlot.time,
          notes: el.customerNotes.value.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        showError(formatApiError(data));
        if (res.status === 409) {
          state.selectedSlot = null;
          await loadSlots();
        }
        return;
      }
      el.bookingForm.reset();
      showConfirmation(data);
    } catch {
      showError("Network error while confirming booking. Please try again.");
    } finally {
      el.submitBtn.disabled = false;
      el.submitBtnText.textContent = "Confirm Slot Booking";
      el.submitSpinner.classList.add("hidden");
    }
  });

  el.bookAnotherBtn.addEventListener("click", async () => {
    state.selectedSlot = null;
    el.confirmationCard.classList.add("hidden");
    if (el.heroSection) el.heroSection.classList.remove("hidden");
    if (el.bookingIntro) el.bookingIntro.classList.remove("hidden");
    el.bookingSteps.classList.remove("hidden");
    el.stepper.classList.remove("hidden");
    updateSummaryUI();
    await loadSlots();
    el.bookingSteps.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  initScrollEffects();
  renderQuickDates();
  loadServices();
})();
