(() => {
  "use strict";

  const FLOOR_IMAGES = {
    1: {
      src: "/static/floor1-iso.jpg",
      alt: "3D cutaway view of 1st floor express styling chairs and private tattoo pods",
    },
    2: {
      src: "/static/floor2-iso.jpg",
      alt: "3D cutaway view of 2nd floor nail lounge and bridal makeup suites",
    },
  };

  // Pure CSS classes (100% strict CSP safe — zero inline style attributes!)
  const SEAT_PIN_CLASSES = {
    "Chair 1": { cls: "pin-chair-1", code: "1" },
    "Chair 2": { cls: "pin-chair-2", code: "2" },
    "Chair 3": { cls: "pin-chair-3", code: "3" },
    "Chair 4": { cls: "pin-chair-4", code: "4" },
    "Studio A": { cls: "pin-studio-a", code: "A" },
    "Studio B": { cls: "pin-studio-b", code: "B" },
    "Suite 1": { cls: "pin-suite-1", code: "S1" },
    "Suite 2": { cls: "pin-suite-2", code: "S2" },
    "Suite 3": { cls: "pin-suite-3", code: "S3" },
    "Suite 4": { cls: "pin-suite-4", code: "S4" },
  };

  function makeEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function statusLabel(status) {
    switch (status) {
      case "available": return "Available";
      case "booked": return "Booked";
      case "blocked": return "Blocked";
      case "weekly_off": return "Closed";
      case "wrong_zone": return "Other Zone";
      case "no_staff": return "No Staff Free";
      case "past": return "Passed";
      case "too_late": return "Past Close";
      default: return "Free";
    }
  }

  function createFloorMapController(options) {
    const { mountEl, inspectorEl, onSelectSeat, onClearSeat } = options;

    let seats = [];
    let seatStatuses = new Map();
    let activeFloor = 1;
    let selectedSeatId = null;
    let inspectedSeatId = null;
    let activeServiceZone = "quick";
    let hasSlotSelected = false;
    let closeUp = true; // Steady close-up zoom by default
    let viewMode = "map"; // "map" (3D cutaway) | "list" (Quick List)

    const shell = makeEl("div", "iso-shell");

    // Clean top bar: 3D Map / Quick List toggle + Floor tabs + Close-Up/Full + Any Free Chair
    const topBar = makeEl("div", "iso-topbar");
    const leftGroup = makeEl("div", "iso-top-group");

    const modeTabs = makeEl("div", "iso-tabs");
    const mapModeBtn = makeEl("button", "iso-tab active", "3D Map");
    mapModeBtn.type = "button";
    const listModeBtn = makeEl("button", "iso-tab", "Quick List");
    listModeBtn.type = "button";
    modeTabs.append(mapModeBtn, listModeBtn);

    const tabs = makeEl("div", "iso-tabs");
    const floorBtn1 = makeEl("button", "iso-tab active", "1st Floor");
    floorBtn1.type = "button";
    const floorBtn2 = makeEl("button", "iso-tab", "2nd Floor");
    floorBtn2.type = "button";
    tabs.append(floorBtn1, floorBtn2);

    const zoomToggle = makeEl("div", "iso-tabs");
    const closeBtn = makeEl("button", "iso-tab active", "Close-Up");
    closeBtn.type = "button";
    const fullBtn = makeEl("button", "iso-tab", "Full");
    fullBtn.type = "button";
    zoomToggle.append(closeBtn, fullBtn);

    leftGroup.append(modeTabs, tabs, zoomToggle);

    const anyBtn = makeEl("button", "iso-any-btn active", "Any Free Chair");
    anyBtn.type = "button";
    topBar.append(leftGroup, anyBtn);

    // Compact legend
    const legend = makeEl("div", "iso-legend");
    [
      ["dot-free", "Free"],
      ["dot-sel", "Selected"],
      ["dot-booked", "Booked"],
      ["dot-blocked", "Blocked"],
    ].forEach(([cls, label]) => {
      const item = makeEl("span", "iso-legend-item");
      item.append(makeEl("span", `iso-dot ${cls}`), document.createTextNode(label));
      legend.appendChild(item);
    });

    // Steady, crisp 3D cutaway viewport (no wobble / no drag drift!)
    const stageWrap = makeEl("div", "iso-stage");
    const cameraLayer = makeEl("div", "iso-camera is-closeup");
    const floorImg = document.createElement("img");
    floorImg.className = "iso-img";
    floorImg.draggable = false;
    const pinLayer = makeEl("div", "iso-pins");
    cameraLayer.append(floorImg, pinLayer);
    stageWrap.appendChild(cameraLayer);

    // Overflow tray only if custom seats beyond the 10 mapped positions exist
    const extraWrap = makeEl("div", "iso-extra hidden");

    // Quick List view (fast 30-second mobile/desktop chair picker)
    const quickListWrap = makeEl("div", "quick-chair-grid hidden");

    shell.append(topBar, legend, stageWrap, extraWrap, quickListWrap);
    mountEl.replaceChildren(shell);

    function getSeatStatus(seat) {
      const obj = seatStatuses.get(seat.id);
      if (hasSlotSelected && obj) return { status: obj.status, message: obj.message };
      if (seat.seat_zone !== activeServiceZone) {
        return { status: "wrong_zone", message: "Switch service to book this zone" };
      }
      return { status: "available", message: seat.spot_label };
    }

    function renderInspector(seat) {
      if (!inspectorEl) return;
      inspectorEl.replaceChildren();
      if (!seat) return;

      const { status, message } = getSeatStatus(seat);
      const isSelected = selectedSeatId === seat.id;
      const canBook = status === "available" && seat.seat_zone === activeServiceZone;

      const bar = makeEl("div", "iso-inspector-bar");
      const meta = makeEl("div", "iso-inspector-meta");
      const titleRow = makeEl("div", "iso-inspector-title-row");
      titleRow.append(
        makeEl("strong", "", seat.name),
        makeEl("span", `fm-status-chip st-${status}`, isSelected ? "Selected" : statusLabel(status))
      );
      meta.append(titleRow, makeEl("span", "muted-small", `${seat.spot_label} · ${message}`));

      bar.appendChild(meta);
      if (canBook && !isSelected) {
        const pickBtn = makeEl("button", "btn btn-primary btn-sm", "Select Chair");
        pickBtn.type = "button";
        pickBtn.addEventListener("click", () => {
          selectedSeatId = seat.id;
          onSelectSeat(seat);
          renderScene();
        });
        bar.appendChild(pickBtn);
      } else if (isSelected) {
        const clearBtn = makeEl("button", "btn btn-secondary btn-sm", "Clear");
        clearBtn.type = "button";
        clearBtn.addEventListener("click", () => {
          selectedSeatId = null;
          inspectedSeatId = null;
          onClearSeat();
          renderScene();
        });
        bar.appendChild(clearBtn);
      }
      inspectorEl.appendChild(bar);
    }

    function makePin(seat, pinMeta, isExtra) {
      const { status } = getSeatStatus(seat);
      const isSelected = selectedSeatId === seat.id;
      const canBook = status === "available" && seat.seat_zone === activeServiceZone;

      const btn = makeEl(
        "button",
        (isExtra ? "iso-extra-chip" : `iso-pin ${pinMeta.cls}`) +
          ` st-${status}` +
          (isSelected ? " is-selected" : "")
      );
      btn.type = "button";
      btn.textContent = isExtra ? seat.name : pinMeta.code;
      btn.setAttribute("aria-label", `${seat.name} — ${statusLabel(status)}`);
      btn.title = `${seat.name} · ${statusLabel(status)}`;

      btn.addEventListener("click", () => {
        inspectedSeatId = seat.id;
        if (canBook) {
          selectedSeatId = seat.id;
          onSelectSeat(seat);
        }
        renderScene();
      });
      return btn;
    }

    function renderQuickList() {
      quickListWrap.replaceChildren();
      const zoneSeats = seats.filter((s) => s.seat_zone === activeServiceZone);
      const listSeats = zoneSeats.length ? zoneSeats : seats;
      listSeats.forEach((seat) => {
        const { status } = getSeatStatus(seat);
        const isSelected = selectedSeatId === seat.id;
        const canBook = status === "available" && seat.seat_zone === activeServiceZone;

        const card = makeEl(
          "button",
          `quick-chair-card st-${status}` + (isSelected ? " is-selected" : "")
        );
        card.type = "button";
        card.disabled = !canBook;

        const top = makeEl("div", "quick-chair-top");
        top.append(
          makeEl("strong", "", seat.name),
          makeEl("span", `fm-status-chip st-${status}`, isSelected ? "Selected" : statusLabel(status))
        );
        const sub = makeEl("span", "muted-small", `Floor ${seat.floor_number} · ${seat.spot_label}`);
        card.append(top, sub);

        card.addEventListener("click", () => {
          inspectedSeatId = seat.id;
          if (canBook) {
            selectedSeatId = seat.id;
            onSelectSeat(seat);
          }
          renderScene();
        });
        quickListWrap.appendChild(card);
      });
    }

    function renderScene() {
      const isList = viewMode === "list";
      mapModeBtn.classList.toggle("active", !isList);
      listModeBtn.classList.toggle("active", isList);
      tabs.classList.toggle("hidden", isList);
      zoomToggle.classList.toggle("hidden", isList);
      stageWrap.classList.toggle("hidden", isList);
      quickListWrap.classList.toggle("hidden", !isList);

      floorBtn1.classList.toggle("active", activeFloor === 1);
      floorBtn2.classList.toggle("active", activeFloor === 2);
      closeBtn.classList.toggle("active", closeUp);
      fullBtn.classList.toggle("active", !closeUp);
      anyBtn.classList.toggle("active", selectedSeatId === null);
      cameraLayer.classList.toggle("is-closeup", closeUp);
      cameraLayer.classList.toggle("floor-2-cam", activeFloor === 2);

      if (isList) {
        extraWrap.classList.add("hidden");
        renderQuickList();
      } else {
        const media = FLOOR_IMAGES[activeFloor] || FLOOR_IMAGES[1];
        if (!floorImg.getAttribute("src") || !floorImg.getAttribute("src").endsWith(media.src)) {
          floorImg.src = media.src;
        }
        floorImg.alt = media.alt;

        pinLayer.replaceChildren();
        extraWrap.replaceChildren();

        const floorSeats = seats.filter((s) => Number(s.floor_number) === activeFloor);
        let extraCount = 0;

        floorSeats.forEach((seat) => {
          const meta = SEAT_PIN_CLASSES[seat.name];
          if (meta) {
            pinLayer.appendChild(makePin(seat, meta, false));
          } else {
            extraCount += 1;
            extraWrap.appendChild(makePin(seat, null, true));
          }
        });
        extraWrap.classList.toggle("hidden", extraCount === 0);
      }

      const activeSeat = inspectedSeatId !== null ? seats.find((s) => s.id === inspectedSeatId) : null;
      renderInspector(activeSeat || null);
    }

    mapModeBtn.addEventListener("click", () => {
      viewMode = "map";
      renderScene();
    });
    listModeBtn.addEventListener("click", () => {
      viewMode = "list";
      renderScene();
    });

    floorBtn1.addEventListener("click", () => {
      activeFloor = 1;
      renderScene();
    });
    floorBtn2.addEventListener("click", () => {
      activeFloor = 2;
      renderScene();
    });
    closeBtn.addEventListener("click", () => {
      closeUp = true;
      renderScene();
    });
    fullBtn.addEventListener("click", () => {
      closeUp = false;
      renderScene();
    });
    anyBtn.addEventListener("click", () => {
      selectedSeatId = null;
      inspectedSeatId = null;
      onClearSeat();
      renderScene();
    });

    return {
      setSeats(newSeats) {
        seats = newSeats || [];
        renderScene();
      },
      setServiceZone(zone) {
        activeServiceZone = zone || "quick";
        activeFloor = activeServiceZone === "lounge" ? 2 : 1;
        selectedSeatId = null;
        inspectedSeatId = null;
        renderScene();
      },
      setAvailability(availabilitySeats, slotActive) {
        hasSlotSelected = Boolean(slotActive);
        seatStatuses = new Map();
        (availabilitySeats || []).forEach((st) => seatStatuses.set(st.id, st));
        if (selectedSeatId !== null) {
          const st = seatStatuses.get(selectedSeatId);
          if (!st || st.status !== "available") {
            selectedSeatId = null;
            onClearSeat();
          }
        }
        renderScene();
      },
      setSelectedSeat(seatId) {
        selectedSeatId = seatId;
        inspectedSeatId = seatId;
        renderScene();
      },
      resetSelection() {
        selectedSeatId = null;
        inspectedSeatId = null;
        renderScene();
      },
    };
  }

  window.KoraFloorMap = { createFloorMapController };
})();
