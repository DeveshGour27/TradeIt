/* TradeIt Workstation Controller — Real Backend Data Binding + Interactive ReAct Dock */
(function () {
  const M = window.TradeItMotion;
  const C = window.TradeItCharts;

  const state = {
    symbol: "RELIANCE.NS",
    period: "6mo",
    interval: "1d",
    side: "BUY",
    product: "DELIVERY",
    lastClosePrice: 0,
    btSymbolPrice: null,
    fixedLotQty: 25,
    halted: false,
    swarmRunning: false,
    swarmPollTimer: null,
    liveRefreshTimer: null,
    auditFilter: "ALL",
    auditEntries: [],
    selectedRunId: null,
    selectedSwarmRunId: null,
    lastLiveSignal: null,
    liveSignalPending: false,
    portfolio: null,
    heldSymbols: new Set(),
    lastNetCashImpact: 0,
    haltArmed: false,
    haltArmTimer: null,
    currentBtDetail: null,
    btBenchmarkCache: {},
    activeView: "research",
    activeDeckTab: "live-signal",
    darkMode: false,
    searchResults: [],
    searchFocusIdx: -1,
    searchTimer: null,
    assistantSessionId: "",
    assistantHasMessages: false,
    assistantBusy: false,
    assistantStreamTimer: null,
    pendingDeleteThread: null,
    assistantThreads: [],
    assistantRecentOpen: false,
    totalFeesPaid: 0,
    customStrategySlugs: new Set(),
    customPresetSlugs: new Set(),
    apexCharts: {
      income: null,
      allocation: null,
    },
  };

  const UI_STATE_KEY = "tradeit_workstation_ui_v1";

  function saveUiState() {
    try {
      localStorage.setItem(
        UI_STATE_KEY,
        JSON.stringify({
          symbol: state.symbol,
          period: state.period,
          interval: state.interval,
          activeView: state.activeView,
          activeDeckTab: state.activeDeckTab,
          darkMode: Boolean(state.darkMode),
          assistantSessionId: state.assistantSessionId,
        })
      );
      const url = new URL(window.location.href);
      if (state.symbol) url.searchParams.set("symbol", state.symbol);
      window.history.replaceState(null, "", url.toString());
    } catch {}
  }

  function restoreUiState() {
    try {
      const raw = localStorage.getItem(UI_STATE_KEY);
      const saved = raw ? JSON.parse(raw) : {};
      const params = new URLSearchParams(window.location.search);
      const urlSym = (params.get("symbol") || "").trim().toUpperCase();
      let sym = urlSym || (saved.symbol || "").trim().toUpperCase();
      if (sym === "HDFC" || sym === "HDFC.NS" || sym === "HDFC.BO") {
        sym = "HDFCBANK.NS";
      }
      if (sym) state.symbol = sym;
      if (saved.period) state.period = saved.period;
      if (saved.interval) state.interval = saved.interval;
      const urlView = (params.get("view") || "").trim().toLowerCase();
      const urlDeck = (params.get("deck") || "").trim().toLowerCase();
      if (["trading", "research", "assistant"].includes(urlView)) {
        state.activeView = urlView;
      } else if (["trading", "research", "assistant"].includes(saved.activeView)) {
        state.activeView = saved.activeView;
      }
      if (["live-signal", "backtest", "swarm", "evaluation", "replay"].includes(urlDeck)) {
        state.activeDeckTab = urlDeck;
      } else if (["live-signal", "backtest", "swarm", "evaluation", "replay"].includes(saved.activeDeckTab)) {
        state.activeDeckTab = saved.activeDeckTab;
      }
      const theme = localStorage.getItem("tradeit.studio.theme");
      state.darkMode = theme ? theme === "dark" : Boolean(saved.darkMode);
      applyThemeMode();
      if (saved.assistantSessionId && typeof saved.assistantSessionId === "string") {
        state.assistantSessionId = saved.assistantSessionId;
      }
    } catch {}

    // Sync DOM inputs & labels immediately before initial fetch
    const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
    const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    setVal("ticker-input", state.symbol);
    setVal("order-symbol", state.symbol);
    setVal("bt-symbol", state.symbol);
    setVal("swarm-target", state.symbol);
    setTxt("active-sym-code", state.symbol);
    setTxt("active-sym-exchange", inferExchangeBadge(state.symbol));

    document.querySelectorAll("#period-tabs .period-tab").forEach((t) => {
      t.classList.toggle("active", t.dataset.period === state.period);
    });
  }

  function positionSliderInContainer(containerSel, sliderId, activeSel, padLeft = 0) {
    const wrap = document.querySelector(containerSel);
    const slider = document.getElementById(sliderId);
    if (!wrap || !slider) return;
    const active = wrap.querySelector(activeSel);
    if (!active || active.offsetWidth <= 0) return;
    slider.style.width = `${active.offsetWidth}px`;
    slider.style.height = `${active.offsetHeight}px`;
    slider.style.transform = `translate(${active.offsetLeft - padLeft}px, ${active.offsetTop - padLeft}px)`;
  }

  function positionModeSlider() {
    positionSliderInContainer("#mode-switcher", "mode-pill-slider", ".mode-btn.active", 3);
  }

  function positionPeriodSlider() {
    positionSliderInContainer("#period-tabs", "period-pill-slider", ".period-tab.active", 0);
  }

  function positionAuditSlider() {
    positionSliderInContainer("#audit-filter-tabs", "audit-pill-slider", ".audit-tab.active", 3);
  }

  let deferredTerminal = false;

  function loadTerminalData() {
    return Promise.all([
      loadPortfolio(),
      loadLedger(),
      loadWatchlist(true),
      loadMarket(state.symbol, state.period, state.interval),
    ]);
  }

  function switchDeckTab(tabName, opts = {}) {
    const valid = ["live-signal", "backtest", "swarm", "evaluation", "replay"].includes(tabName) ? tabName : "live-signal";
    const leavingLab = ["evaluation","replay"].includes(state.activeDeckTab) && valid === "live-signal";
    state.activeDeckTab = valid;
    if (deferredTerminal && valid !== "replay") {
      deferredTerminal = false;
      loadTerminalData();
    }
    if (leavingLab && document.getElementById("ls-auto-sync")?.checked) loadLiveSignal(false);
    document.getElementById("view-research").classList.toggle("lab-open", ["evaluation","replay"].includes(valid));
    if (valid === "evaluation") window.analystLab.open();

    document.querySelectorAll(".deck-pane").forEach((pane) => {
      const on = pane.dataset.deckPane === valid;
      pane.classList.remove("active", "entering");
      pane.hidden = !on;
      if (on) {
        void pane.offsetWidth;
        pane.classList.add("active", "entering");
        M.observeReveals(pane);
        if (valid === "backtest" && state.currentBtDetail) {
          requestAnimationFrame(() => renderBacktestEquityWithBenchmark(state.currentBtDetail));
        }
      }
    });

    if (valid === "replay" && state.activeView === "research") window.marketReplay.open();
    else window.marketReplay.hide();
    if (opts.scroll) {
      document.getElementById("analytical-deck")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    syncSidebarActive();
    saveUiState();
  }

  function updateModeTradingDot() {
    const dot = document.getElementById("mode-trading-dot");
    if (!dot) return;
    if (state.halted) {
      dot.textContent = "HALT";
      dot.classList.add("halted");
      dot.title = "Trading Halted";
    } else {
      const cnt = (state.portfolio?.positions || []).length;
      dot.textContent = String(cnt);
      dot.classList.remove("halted");
      dot.title = `${cnt} active position${cnt === 1 ? "" : "s"}`;
    }
    requestAnimationFrame(positionModeSlider);
  }

  function switchView(viewName, opts = {}) {
    const target = ["research", "trading", "assistant"].includes(viewName) ? viewName : "research";
    if (state.activeView === target && !opts.force) return;
    const prev = state.activeView;
    state.activeView = target;
    if (target !== "research") window.marketReplay.hide();

    const views = {
      research: document.getElementById("view-research"),
      trading: document.getElementById("view-trading"),
      assistant: document.getElementById("view-assistant"),
    };
    const modeBtns = {
      research: document.getElementById("mode-btn-research"),
      trading: document.getElementById("mode-btn-trading"),
      assistant: document.getElementById("mode-btn-assistant"),
    };

    Object.entries(modeBtns).forEach(([k, btn]) => {
      if (!btn) return;
      const active = k === target;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    positionModeSlider();

    const enterClass = target === "research" ? "enter-left" : "enter-right";
    const mainTitle = document.getElementById("page-main-title");
    const mainSub = document.getElementById("page-main-subtitle");
    const watchBar = document.getElementById("research-watchlist-bar");
    const askBtn = document.getElementById("btn-ask-symbol");
    if (askBtn) askBtn.classList.toggle("d-none", target === "assistant");
    document.body.classList.toggle("view-assistant-active", target === "assistant");

    Object.entries(views).forEach(([k, el]) => {
      if (!el) return;
      el.classList.remove("enter-left", "enter-right", "active");
      el.hidden = k !== target;
    });

    const activeEl = views[target];
    if (activeEl) {
      void activeEl.offsetWidth;
      activeEl.classList.add("active", enterClass);
      M.observeReveals(activeEl);
    }

    if (target === "research") {
      if (mainTitle) mainTitle.textContent = "Market overview";
      if (mainSub) mainSub.textContent = "Explore price history and track your paper portfolio.";
      if (watchBar) watchBar.classList.remove("d-none");
      requestAnimationFrame(() => positionPeriodSlider());
    } else if (target === "trading") {
      if (mainTitle) mainTitle.textContent = "Paper Portfolio & Execution Ledger";
      if (mainSub) mainSub.textContent = "Review simulated orders, holdings and estimated charges.";
      if (watchBar) watchBar.classList.add("d-none");
      requestAnimationFrame(positionAuditSlider);
      if (prev !== "trading") {
        loadPortfolio();
        loadLedger();
        refreshFeePreview();
      }
    } else {
      if (mainTitle) mainTitle.textContent = "Agentic Workstation Chatbot";
      if (mainSub) mainSub.textContent = "Global tool-calling analyst · Custom strategy drafting, Backtest registration (confirmation-gated), live market & web search.";
      if (watchBar) watchBar.classList.add("d-none");
      if (opts.focusInput !== false) {
        requestAnimationFrame(() => document.getElementById("assistant-input")?.focus());
      }
    }

    if (prev === "assistant" && target !== "assistant") {
      cleanupEmptyAssistantSession();
    }

    if (!opts.skipScroll) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
    syncSidebarActive();
    saveUiState();
  }

  function syncSidebarActive() {
    document.querySelectorAll("#sidebar [data-nav-view]").forEach((el) => el.classList.remove("active"));
    if (state.activeView === "trading") {
      document.getElementById("sidebar-link-ledger")?.classList.add("active");
    } else if (state.activeView === "research") {
      const deckMap = {
        "live-signal": "sidebar-link-terminal",
        backtest: "sidebar-link-backtest",
        swarm: "sidebar-link-swarm",
        evaluation: "sidebar-link-evaluation",
        replay: "sidebar-link-replay",
      };
      const id = deckMap[state.activeDeckTab] || "sidebar-link-terminal";
      document.getElementById(id)?.classList.add("active");
    }
    document.querySelectorAll("#sidebar-recent-list .sidebar-recent-item").forEach((el) => {
      el.classList.toggle("active", el.getAttribute("data-thread-id") === state.assistantSessionId && state.activeView === "assistant");
    });
  }

  function renderSparklineChart(slotKey, containerId, seriesData, colorHex) {
    if (typeof ApexCharts === "undefined") return;
    const container = document.getElementById(containerId);
    if (!container) return;
    const prev = state.apexCharts[slotKey];
    if (prev && typeof prev.destroy === "function") {
      try { prev.destroy(); } catch {}
    }
    container.innerHTML = "";
    state.apexCharts[slotKey] = null;
    if (seriesData.length < 2) return;
    const chart = new ApexCharts(container, {
      series: [{ data: seriesData }],
      chart: {
        type: "area",
        height: 44,
        sparkline: { enabled: true },
        animations: { enabled: true, speed: 350 },
      },
      stroke: { curve: "smooth", width: 2.2 },
      fill: {
        type: "gradient",
        gradient: {
          shadeIntensity: 1,
          opacityFrom: 0.28,
          opacityTo: 0.02,
          stops: [0, 95, 100],
        },
      },
      colors: [colorHex],
      tooltip: { enabled: false },
    });
    state.apexCharts[slotKey] = chart;
    chart.render();
  }

  function renderAllocationDonut(portfolio) {
    if (typeof ApexCharts === "undefined") return;
    const container = document.getElementById("views-chart");
    if (!container || !portfolio) return;
    const cashVal = Math.max(0, Math.round(Number(portfolio.cash || 0)));
    const equityVal = Math.max(0, Math.round(Number(portfolio.positions_value || 0)));
    const totalNav = Math.max(1, Math.round(Number(portfolio.total_nav || cashVal + equityVal)));
    const cashPct = ((cashVal / totalNav) * 100).toFixed(1);
    const eqPct = ((equityVal / totalNav) * 100).toFixed(1);

    const cashEl = document.getElementById("alloc-cash-val");
    const eqEl = document.getElementById("alloc-eq-val");
    if (cashEl) cashEl.textContent = `₹${cashVal.toLocaleString("en-IN")} · ${cashPct}%`;
    if (eqEl) eqEl.textContent = `₹${equityVal.toLocaleString("en-IN")} · ${eqPct}%`;

    const opts = {
      series: equityVal > 0 ? [cashVal, equityVal] : [cashVal || 1],
      labels: equityVal > 0 ? ["Cash Reserve", "Deployed Equity"] : ["Cash Reserve"],
      chart: {
        type: "donut",
        height: 235,
        fontFamily: "Plus Jakarta Sans, sans-serif",
      },
      colors: equityVal > 0 ? ["#B4F105", "#051C12"] : ["#B4F105"],
      dataLabels: { enabled: false },
      legend: { show: false },
      stroke: { width: 0 },
      states: {
        hover: { filter: { type: "none" } },
        active: { filter: { type: "none" } },
      },
      plotOptions: {
        pie: {
          expandOnClick: true,
          customScale: 1.05,
          donut: {
            size: "66%",
            labels: {
              show: true,
              name: { show: true, fontSize: "11px", color: "#6C7E75", offsetY: -4 },
              value: {
                show: true,
                fontSize: "15px",
                fontWeight: 700,
                color: "#0B130F",
                offsetY: 4,
                formatter: (v) => `₹${Math.round(Number(v)).toLocaleString("en-IN")}`,
              },
              total: {
                show: true,
                label: "Total NAV",
                fontSize: "11px",
                color: "#6C7E75",
                formatter: () => `₹${(totalNav / 100000).toFixed(2)}L`,
              },
            },
          },
        },
      },
      tooltip: {
        enabled: false,
      },
    };

    const existing = state.apexCharts.allocation;
    if (existing && typeof existing.updateOptions === "function") {
      try {
        existing.updateOptions(opts, false, true);
        return;
      } catch {}
    }
    container.innerHTML = "";
    const chart = new ApexCharts(container, opts);
    state.apexCharts.allocation = chart;
    chart.render();
  }

  function closeMobileSidebar() {
    document.getElementById("sidebar")?.classList.remove("show");
    document.getElementById("spark-sidebar-overlay")?.classList.remove("show");
  }

  function applyThemeMode() {
    const isDark = Boolean(state.darkMode);
    document.body.classList.toggle("theme-charcoal", isDark);
    const icon = document.getElementById("theme-toggle-icon");
    if (icon) {
      icon.className = isDark ? "bi bi-sun" : "bi bi-moon-stars";
    }
    const btn = document.getElementById("btn-theme-toggle");
    if (btn) {
      btn.setAttribute("aria-pressed", isDark ? "true" : "false");
      btn.title = isDark ? "Switch to Light Mode" : "Toggle Charcoal Dark Mode";
    }
  }

  function toggleThemeMode() {
    state.darkMode = !state.darkMode;
    localStorage.setItem("tradeit.studio.theme",state.darkMode?"dark":"light");
    applyThemeMode();
    saveUiState();
  }

  function initSparkShell() {
    let overlay = document.getElementById("spark-sidebar-overlay");
    if (!overlay) {
      overlay = document.createElement("div");
      overlay.id = "spark-sidebar-overlay";
      overlay.className = "sidebar-overlay";
      document.body.appendChild(overlay);
      overlay.addEventListener("click", closeMobileSidebar);
    }

    document.getElementById("sidebar-toggle")?.addEventListener("click", () => {
      const sb = document.getElementById("sidebar");
      if (!sb) return;
      const open = sb.classList.toggle("show");
      overlay.classList.toggle("show", open);
    });

    const deskToggle = document.getElementById("desktop-sidebar-toggle");
    if (deskToggle) {
      deskToggle.addEventListener("click", () => {
        const min = document.body.classList.toggle("sidebar-minimized");
        const icon = deskToggle.querySelector("i");
        if (icon) {
          icon.className = min ? "bi bi-chevron-bar-right" : "bi bi-chevron-bar-left";
        }
        setTimeout(() => {
          window.dispatchEvent(new Event("resize"));
          positionModeSlider();
          positionPeriodSlider();
          positionAuditSlider();
        }, 280);
      });
    }

    const fsBtn = document.getElementById("btn-fullscreen");
    document.getElementById("btn-theme-toggle")?.addEventListener("click", toggleThemeMode);
    if (fsBtn) {
      fsBtn.addEventListener("click", () => {
        if (!document.fullscreenElement) {
          document.documentElement.requestFullscreen?.().catch(() => {});
          const ic = fsBtn.querySelector("i");
          if (ic) ic.className = "bi bi-fullscreen-exit";
        } else {
          document.exitFullscreen?.().catch(() => {});
          const ic = fsBtn.querySelector("i");
          if (ic) ic.className = "bi bi-arrows-fullscreen";
        }
      });
    }

    document.querySelectorAll(".lab-link").forEach(link => link.addEventListener("click", () => {
      window.analystLab.recorded();
      switchDeckTab("evaluation", { scroll: true });
    }));
    document.querySelectorAll("#sidebar [data-nav-view]").forEach((link) => {
      link.addEventListener("click", (e) => {
        e.preventDefault();
        const view = link.dataset.navView || "research";
        const deck = link.dataset.navDeck;
        closeMobileSidebar();
        switchView(view);
        if (view === "research" && deck) switchDeckTab(deck);
      });
    });

    document.getElementById("sidebar-link-reset")?.addEventListener("click", () => {
      closeMobileSidebar();
      openResetConfirmPage();
    });

    document.getElementById("qa-new-order")?.addEventListener("click", (e) => { e.preventDefault(); switchView("trading"); });
    document.getElementById("qa-new-backtest")?.addEventListener("click", (e) => { e.preventDefault(); switchView("research"); switchDeckTab("backtest", { scroll: true }); });
    document.getElementById("qa-new-swarm")?.addEventListener("click", (e) => { e.preventDefault(); switchView("research"); switchDeckTab("swarm", { scroll: true }); });
    document.getElementById("qa-new-chat")?.addEventListener("click", (e) => { e.preventDefault(); createNewAssistantChat({ focus: true }); });

    document.getElementById("hero-goto-backtest")?.addEventListener("click", (e) => { e.preventDefault(); switchView("research"); switchDeckTab("backtest", { scroll: true }); });
    document.getElementById("btn-res-open-ledger")?.addEventListener("click", () => switchView("trading"));

    document.getElementById("foot-research")?.addEventListener("click", (e) => { e.preventDefault(); switchView("research"); switchDeckTab("live-signal"); });
    document.getElementById("foot-backtest")?.addEventListener("click", (e) => { e.preventDefault(); switchView("research"); switchDeckTab("backtest"); });
    document.getElementById("foot-ledger")?.addEventListener("click", (e) => { e.preventDefault(); switchView("trading"); });
  }

  async function api(url, opts) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      const text = await res.text();
      if (url === "/api/chat/strategy-lab" || url === "/api/chat/send") {
        let detail;
        try { detail = JSON.parse(text).detail; } catch { /* Non-JSON server failure */ }
        if (typeof detail === "string") throw new Error(detail);
        if (Array.isArray(detail)) throw new Error(detail.map(e => e.msg).join(" · "));
      }
      throw new Error(`${res.status}: ${text}`);
    }
    return res.json();
  }

  function isNseLiveSession(now = new Date()) {
    const istParts = new Intl.DateTimeFormat("en-US", {
      timeZone: "Asia/Kolkata",
      weekday: "short",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).formatToParts(now);
    const wd = istParts.find((p) => p.type === "weekday")?.value || "Mon";
    const hh = Number(istParts.find((p) => p.type === "hour")?.value || 0);
    const mm = Number(istParts.find((p) => p.type === "minute")?.value || 0);
    const mins = hh * 60 + mm;
    const isWeekday = !["Sat", "Sun"].includes(wd);
    return isWeekday && mins >= 9 * 60 + 15 && mins <= 15 * 60 + 35;
  }

  function updateIstClock() {
    const clockEl = document.getElementById("ist-clock");
    const sessEl = document.getElementById("session-badge");
    if (!clockEl || !sessEl) return;
    const now = new Date();
    const istStr = now.toLocaleTimeString("en-IN", {
      timeZone: "Asia/Kolkata",
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
    });
    clockEl.textContent = `IST ${istStr}`;
    const open = isNseLiveSession(now);
    document.getElementById("system-pulse-dot").classList.toggle("off-hours", !open);
    if (state.halted) {
      sessEl.textContent = "HALTED";
    } else {
      sessEl.textContent = open ? "NSE HOURS" : "AFTER HOURS";
    }
  }

  function applyHaltUi(halted) {
    state.halted = Boolean(halted);
    document.getElementById("engine-status").textContent = state.halted ? "Halted" : "Active";
    if (state.halted) {
      state.haltArmed = false;
      if (state.haltArmTimer) {
        clearTimeout(state.haltArmTimer);
        state.haltArmTimer = null;
      }
    }
    const btn = document.getElementById("btn-halt-toggle");
    const lbl = document.getElementById("halt-btn-label");
    const dot = document.getElementById("system-pulse-dot");
    const banner = document.getElementById("halt-banner");
    const submitBtn = document.getElementById("btn-submit-order");

    if (btn && lbl) {
      btn.classList.toggle("is-halted", state.halted);
      btn.classList.toggle("is-armed", !state.halted && state.haltArmed);
      btn.setAttribute("aria-pressed", state.halted ? "true" : "false");
      lbl.textContent = state.halted ? "Resume" : state.haltArmed ? "Confirm Halt?" : "Halt";
    }
    if (dot) dot.classList.toggle("halted", state.halted);
    if (banner) banner.classList.toggle("visible", state.halted);
    if (submitBtn) submitBtn.disabled = state.halted;
    updateModeTradingDot();
    updateIstClock();
  }

  async function toggleHalt(forceResume = false) {
    if (!state.halted && !forceResume && !state.haltArmed) {
      state.haltArmed = true;
      applyHaltUi(false);
      if (state.haltArmTimer) clearTimeout(state.haltArmTimer);
      state.haltArmTimer = setTimeout(() => {
        state.haltArmed = false;
        applyHaltUi(state.halted);
      }, 4000);
      return;
    }
    state.haltArmed = false;
    if (state.haltArmTimer) {
      clearTimeout(state.haltArmTimer);
      state.haltArmTimer = null;
    }
    try {
      const endpoint = state.halted || forceResume ? "/resume" : "/halt";
      const data = await api(endpoint, { method: "POST" });
      applyHaltUi(data.status === "halted");
      await Promise.all([loadPortfolio(), loadLedger()]);
    } catch (err) {
      console.error("Halt toggle failed", err);
    }
  }

  // -----------------------------------------------------------------------
  // PORTFOLIO & TELEMETRY RIBBON
  // -----------------------------------------------------------------------
  async function loadPortfolio() {
    try {
      const prevHeld = state.heldSymbols instanceof Set ? state.heldSymbols : new Set();
      const p = await api("/api/portfolio");
      state.portfolio = p;
      updateTicketHoldingContext();
      applyHaltUi(p.halted);
      M.animateValue(document.getElementById("tele-nav"), p.total_nav, { format: "inr" });
      M.animateValue(document.getElementById("tele-cash"), p.cash, { format: "inr" });
      M.animateValue(document.getElementById("tele-pnl"), p.unrealized_pnl, { format: "signed-inr" });
      M.animateValue(document.getElementById("tele-dd"), p.drawdown_pct, { format: "pct" });

      const resNavEl = document.getElementById("res-tele-nav");
      if (resNavEl) M.animateValue(resNavEl, p.total_nav, { format: "inr" });

      const pnlNum = Number(p.unrealized_pnl || 0);
      const resPnlEl = document.getElementById("res-tele-pnl");
      const resPnlWrap = document.getElementById("res-tele-pnl-wrap");
      if (resPnlEl) {
        resPnlEl.textContent = "Unrealized P&L " + M.formatNumber(pnlNum, "signed-inr");
      }
      if (resPnlWrap) {
        resPnlWrap.classList.toggle("trend-up", pnlNum >= 0);
        resPnlWrap.classList.toggle("trend-down", pnlNum < 0);
      }
      const telePnlCell = document.getElementById("tele-pnl-cell");
      if (telePnlCell) {
        telePnlCell.classList.toggle("is-pos", pnlNum >= 0);
        telePnlCell.classList.toggle("is-neg", pnlNum < 0);
      }

      document.getElementById("tele-peak").textContent = `Peak ₹${Math.round(p.peak_nav || 0).toLocaleString("en-IN")}`;
      document.getElementById("tele-pos-val").textContent = `Pos ₹${Math.round(p.positions_value || 0).toLocaleString("en-IN")}`;
      document.getElementById("tele-pos-count").textContent = `${(p.positions || []).length} / ${p.limits?.max_total_positions || 5} pos`;
      document.getElementById("tele-kill").textContent = p.kill_switch ? "TRIPPED" : "Armed";

      // Ledger & Research Drawdown Gauges
      const ddPct = Number(p.drawdown_pct || 0);
      const maxDd = Number(p.limits?.max_drawdown_pct || 15);
      document.getElementById("profile-drawdown").textContent = maxDd.toFixed(1) + "%";
      const ddRatio = Math.min(100, (ddPct / maxDd) * 100);
      const ddFill = document.getElementById("g-dd-fill");
      document.getElementById("g-dd-label").textContent = `${ddPct.toFixed(2)}% / ${maxDd.toFixed(1)}%`;
      ddFill.style.width = `${ddRatio.toFixed(1)}%`;
      ddFill.className = `progress-bar ${ddRatio > 70 ? "bg-danger" : ddRatio > 40 ? "bg-brand-orange" : "bg-success"}`;

      setGauge("dd", ddRatio, ddPct.toFixed(2) + "% / " + maxDd.toFixed(1) + "%");

      const posCount = (p.positions || []).length;
      const maxPos = Number(p.limits?.max_total_positions || 5);
      document.getElementById("g-pos-label").textContent = `${posCount} / ${maxPos} MAX`;
      document.getElementById("g-pos-fill").style.width = `${Math.min(100, (posCount / maxPos) * 100)}%`;

      const deployedPct = p.total_nav ? Math.min(100, (p.positions_value / p.total_nav) * 100) : 0;
      document.getElementById("g-dep-label").textContent = `${deployedPct.toFixed(1)}%`;
      document.getElementById("g-dep-fill").style.width = `${deployedPct.toFixed(1)}%`;

      document.getElementById("summary-invested").textContent = deployedPct.toFixed(1) + "% of NAV";
      document.getElementById("summary-allocation").style.width = deployedPct + "%";
      renderAllocationDonut(p);

      renderPositionsTable(p.positions || []);
      const nextHeld = renderHeldPositionsStrip();
      state.heldSymbols = nextHeld;
      if (prevHeld.has(state.symbol) && !nextHeld.has(state.symbol)) {
        const nextSym = Array.from(nextHeld)[0];
        if (nextSym) {
          selectSymbol(nextSym);
        } else {
          updateTicketHoldingContext();
          refreshFeePreview();
        }
      }
      updateModeTradingDot();
    } catch (err) {
      console.error("Failed loading portfolio", err);
    }
  }

  function updateTicketHoldingContext() {
    const p = state.portfolio;
    const sym = (document.getElementById("order-symbol")?.value || state.symbol || "").trim().toUpperCase();
    const cashEl = document.getElementById("ticket-cash-val");
    const holdEl = document.getElementById("ticket-holding-val");
    const estEl = document.getElementById("ticket-est-val");
    const estLabelEl = document.getElementById("ticket-est-label");

    if (!p) return;
    const cash = Number(p.cash || 0);
    if (cashEl) cashEl.textContent = `₹${cash.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

    const pos = (p.positions || []).find((x) => x.symbol === sym || x.symbol.replace(/\.NS$/, "") === sym.replace(/\.NS$/, ""));
    const holdingQty = pos ? Number(pos.qty || 0) : 0;
    const avgPrice = pos ? Number(pos.avg_price || 0) : 0;

    if (holdEl) {
      if (holdingQty > 0) {
        holdEl.innerHTML = `<strong style="color:var(--green-ink);">${holdingQty} shares</strong> · Avg ₹${avgPrice.toFixed(2)}`;
      } else {
        holdEl.textContent = "0 shares (No position)";
      }
    }

    const impact = Number(state.lastNetCashImpact || 0);
    const isBuy = state.side === "BUY";
    if (estEl && estLabelEl) {
      if (isBuy) {
        estLabelEl.textContent = "EST. CASH AFTER BUY (DEBIT)";
        const estCash = cash - impact;
        estEl.textContent = `₹${Math.max(0, estCash).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        estEl.style.color = estCash < 0 ? "var(--clay-ink)" : "var(--ink-primary)";
      } else {
        estLabelEl.textContent = "EST. CASH AFTER SELL (CREDIT)";
        const estCash = cash + impact;
        estEl.textContent = `₹${estCash.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        estEl.style.color = "var(--green-ink)";
      }
    }

    const submitBtn = document.getElementById("btn-submit-order");
    const submitLabel = document.getElementById("btn-submit-label");
    const qtyInput = document.getElementById("order-qty");
    const orderQty = Math.max(1, Number(qtyInput?.value || 1));

    const chipsBox = document.getElementById("sell-qty-chips");
    if (chipsBox) {
      if (!isBuy && holdingQty > 0) {
        const q25 = Math.max(1, Math.floor(holdingQty * 0.25));
        const q50 = Math.max(1, Math.floor(holdingQty * 0.5));
        const chipVals = Array.from(new Set([
          { label: "25%", qty: q25 },
          { label: "50%", qty: q50 },
          { label: `All (${holdingQty})`, qty: holdingQty },
        ].map((x) => `${x.qty}:${x.label}`))).map((s) => {
          const [q, lbl] = s.split(":");
          return `<button type="button" class="qty-chip-btn" data-qty-fill="${q}">${lbl}</button>`;
        });
        chipsBox.innerHTML = chipVals.join("");
        chipsBox.style.display = "inline-flex";
        chipsBox.querySelectorAll("[data-qty-fill]").forEach((btn) => {
          btn.addEventListener("click", () => {
            if (qtyInput) qtyInput.value = btn.getAttribute("data-qty-fill");
            refreshFeePreview();
          });
        });
      } else {
        chipsBox.style.display = "none";
        chipsBox.innerHTML = "";
      }
    }

    if (submitBtn && submitLabel) {
      if (state.halted) {
        submitBtn.className = "btn-custom btn-custom-light w-100 mt-auto";
        submitLabel.textContent = "Trading Halted (Resume to Trade)";
        submitBtn.disabled = true;
      } else if (isBuy) {
        submitBtn.className = "btn-custom btn-custom-primary w-100 mt-auto";
        submitLabel.textContent = `Buy ${orderQty} ${sym} · Net ₹${M.formatNumber(impact || 0, "plain")}`;
        submitBtn.disabled = false;
      } else {
        if (holdingQty <= 0) {
          const fbOk = document.getElementById("order-feedback")?.classList.contains("ok");
          submitBtn.className = "btn-custom btn-custom-light w-100 mt-auto";
          submitLabel.textContent = fbOk
            ? `Position Closed (0 ${sym} Held)`
            : `No ${sym} Holdings to Sell`;
          submitBtn.disabled = true;
        } else if (orderQty > holdingQty) {
          submitBtn.className = "btn-custom btn-custom-outline-danger w-100 mt-auto";
          submitLabel.textContent = `Max Sell Allowed: ${holdingQty} ${sym} (Entered ${orderQty})`;
          submitBtn.disabled = true;
        } else {
          submitBtn.className = "btn-custom btn-custom-danger w-100 mt-auto";
          submitLabel.textContent = `Sell ${orderQty} ${sym} · Credit +₹${M.formatNumber(impact || 0, "plain")}`;
          submitBtn.disabled = false;
        }
      }
    }
  }

  function renderPositionsTable(positions) {
    const body = document.getElementById("positions-body");
    const meta = document.getElementById("pos-table-meta");
    if (meta) meta.textContent = `${positions.length} active`;
    if (!body) return;
    if (!positions.length) {
      body.innerHTML = '<tr><td colspan="8" class="mono" style="color:var(--ink-muted);">No open positions in SQLite ledger.</td></tr>';
      return;
    }
    body.innerHTML = positions
      .map((pos) => {
        const pnl = Number(pos.unrealized_pnl || 0);
        const cls = pnl >= 0 ? "green" : "clay";
        const sign = pnl >= 0 ? "+" : "";
        return `
          <tr class="row-stagger">
            <td class="mono"><strong>${pos.symbol}</strong><div style="font-size:0.68rem;color:var(--ink-muted);">${pos.product}</div></td>
            <td class="mono">${pos.qty}</td>
            <td class="mono">₹${Number(pos.avg_price).toFixed(2)}</td>
            <td class="mono">₹${Number(pos.ltp).toFixed(2)}</td>
            <td class="mono">₹${Number(pos.market_value).toLocaleString("en-IN", { minimumFractionDigits: 2 })}</td>
            <td class="mono"><span class="tag ${cls}">${sign}₹${pnl.toFixed(2)} (${sign}${Number(pos.unrealized_pnl_pct).toFixed(2)}%)</span></td>
            <td class="mono">${Number(pos.weight_pct).toFixed(1)}%</td>
            <td><button type="button" class="btn-square-off" data-sq-sym="${pos.symbol}" data-sq-qty="${pos.qty}" data-sq-ltp="${Number(pos.ltp).toFixed(2)}" data-sq-prod="${pos.product}">Square Off</button></td>
          </tr>
        `;
      })
      .join("");
    body.querySelectorAll("[data-sq-sym]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sym = btn.getAttribute("data-sq-sym");
        const qty = Number(btn.getAttribute("data-sq-qty") || 1);
        const ltp = Number(btn.getAttribute("data-sq-ltp") || 0);
        const prod = btn.getAttribute("data-sq-prod") || "DELIVERY";
        state.side = "SELL";
        state.product = prod;
        document.querySelectorAll("#side-toggle .seg-btn").forEach((x) => {
          x.classList.remove("active-buy", "active-sell");
          if (x.dataset.side === "SELL") x.classList.add("active-sell");
        });
        document.querySelectorAll("#product-toggle .seg-btn").forEach((x) => {
          x.classList.toggle("active-dark", x.dataset.product === prod);
        });
        document.getElementById("order-symbol").value = sym;
        document.getElementById("order-qty").value = qty;
        if (ltp > 0) document.getElementById("order-price").value = ltp.toFixed(2);
        refreshFeePreview();
        const qtyEl = document.getElementById("order-qty");
        qtyEl?.scrollIntoView({ behavior: "smooth", block: "center" });
        setTimeout(() => qtyEl?.select(), 250);
      });
    });
    M.observeReveals(body);
  }

  // -----------------------------------------------------------------------
  // 01 / TERMINAL: WATCHLIST, CANDLESTICKS, FEE PREVIEW, ORDER EXECUTION
  // -----------------------------------------------------------------------
  async function loadWatchlist(_forceRefresh = false) {
    // Render held positions from the active paper portfolio so the top strip
    // reflects only open positions (quantity > 0).
    renderHeldPositionsStrip();
  }

  function getAggregatedOpenPositions() {
    const positions = (state.portfolio && state.portfolio.positions) || [];
    const bySym = new Map();
    for (const p of positions) {
      const qty = Number(p.qty || 0);
      if (qty <= 0 || !p.symbol) continue;
      const sym = String(p.symbol).toUpperCase();
      const ltp = Number(p.ltp || p.avg_price || 0);
      const avg = Number(p.avg_price || 0);
      const pnl = Number(p.unrealized_pnl || 0);
      const existing = bySym.get(sym);
      if (!existing) {
        bySym.set(sym, {
          symbol: sym,
          qty,
          ltp,
          costBasis: avg * qty,
          unrealizedPnl: pnl,
          unrealizedPnlPct: Number(p.unrealized_pnl_pct || 0),
        });
      } else {
        existing.qty += qty;
        existing.ltp = ltp || existing.ltp;
        existing.costBasis += avg * qty;
        existing.unrealizedPnl += pnl;
        existing.unrealizedPnlPct = existing.costBasis > 0 ? (existing.unrealizedPnl / existing.costBasis) * 100 : 0;
      }
    }
    return Array.from(bySym.values());
  }

  function renderHeldPositionsStrip() {
    const strip = document.getElementById("watchlist-strip");
    const openPositions = getAggregatedOpenPositions();
    const heldSet = new Set(openPositions.map((p) => p.symbol));
    if (!strip) return heldSet;

    if (openPositions.length === 0) {
      strip.innerHTML = '<span class="text-muted-green fs-xs d-block py-2">No held positions yet</span>';
      return heldSet;
    }

    strip.innerHTML = '<small class="holdings-label">Holdings · Unrealized P&amp;L</small>' + openPositions
      .map((p) => {
        const sym = p.symbol;
        const pct = Number(p.unrealizedPnlPct || 0);
        const up = pct >= 0;
        const pxStr = Number(p.ltp || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

        return `
          <button type="button" class="watch-pill ${sym === state.symbol ? "active" : ""}" data-watch-sym="${escapeHtml(sym)}" title="${escapeHtml(sym)} · ₹${pxStr} · ${p.qty} sh">
            <span>${escapeHtml(sym)}</span>
            <span class="watch-pill-price">₹${pxStr}</span>
            <span class="watch-pill-chg ${up ? "up" : "down"}">${up ? "+" : ""}${pct.toFixed(2)}%</span>
          </button>
        `;
      })
      .join("");

    strip.querySelectorAll("[data-watch-sym]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sym = btn.getAttribute("data-watch-sym");
        selectSymbol(sym);
      });
    });
    return heldSet;
  }

  function inferExchangeBadge(sym) {
    const s = String(sym || "").toUpperCase();
    if (s.startsWith("^")) return "INDEX";
    if (s.endsWith(".NS")) return "NSE";
    if (s.endsWith(".BO")) return "BSE";
    if (s.includes("=F")) return "COMMODITY";
    if (s.includes("-USD")) return "CRYPTO";
    return "GLOBAL";
  }

  function showGuidanceBanner(msg, opts = {}) {
    const banner = document.getElementById("symbol-guidance-banner");
    if (!banner) return;
    if (!msg) {
      banner.style.display = "none";
      banner.innerHTML = "";
      return;
    }
    const text = String(msg);
    const isHdfc = opts.isHdfc || /HDFC\.NS|HDFC\.BO|HDFC merger|HDFCBANK\.NS/i.test(text);
    const heading = isHdfc ? "Delisted Symbol Notice:" : "Symbol Data Notice:";
    const actionBtn = isHdfc
      ? '<button type="button" class="btn-custom btn-custom-primary btn-custom-sm" id="btn-switch-hdfcbank">Load HDFCBANK.NS</button>'
      : '<button type="button" class="btn-custom btn-custom-light btn-custom-sm" id="btn-dismiss-guidance">Dismiss</button>';
    banner.style.display = "flex";
    banner.innerHTML = `
      <span><strong>${heading}</strong> ${escapeHtml(text)}</span>
      ${actionBtn}
    `;
    document.getElementById("btn-switch-hdfcbank")?.addEventListener("click", () => {
      showGuidanceBanner(null);
      selectSymbol("HDFCBANK.NS");
    });
    document.getElementById("btn-dismiss-guidance")?.addEventListener("click", () => showGuidanceBanner(null));
  }

  function closeSearchDropdown() {
    const dd = document.getElementById("symbol-search-dropdown");
    if (!dd) return;
    dd.classList.remove("open");
    dd.setAttribute("aria-hidden", "true");
    state.searchFocusIdx = -1;
  }

  function renderSearchDropdown(data) {
    const dd = document.getElementById("symbol-search-dropdown");
    if (!dd) return;
    showGuidanceBanner(data?.guidance || null);
    const items = data?.results || [];
    state.searchResults = items;
    state.searchFocusIdx = -1;
    if (!items.length) {
      dd.innerHTML = '<div class="search-result-item"><span class="search-result-name">No matching symbols found. Press Enter to attempt direct lookup.</span></div>';
      dd.classList.add("open");
      dd.setAttribute("aria-hidden", "false");
      return;
    }
    dd.innerHTML = items
      .map((item, idx) => `
        <button type="button" class="search-result-item" data-search-idx="${idx}" data-search-sym="${escapeHtml(item.symbol)}" role="option">
          <div class="search-result-left">
            <span class="search-result-sym">${escapeHtml(item.symbol)}</span>
            <span class="search-result-name">${escapeHtml(item.name || "")}</span>
          </div>
          <span class="tag">${escapeHtml(item.exchange || inferExchangeBadge(item.symbol))}</span>
        </button>
      `)
      .join("");
    dd.classList.add("open");
    dd.setAttribute("aria-hidden", "false");
    dd.querySelectorAll("[data-search-sym]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sym = btn.getAttribute("data-search-sym");
        closeSearchDropdown();
        selectSymbol(sym);
      });
    });
  }

  async function selectSymbol(sym) {
    const raw = (sym || "").trim().toUpperCase();
    if (!raw) return;
    if (raw === "HDFC" || raw === "HDFC.NS" || raw === "HDFC.BO") {
      showGuidanceBanner("HDFC.NS was delisted following the July 2023 HDFC–HDFC Bank merger. Use HDFCBANK.NS instead.");
      return;
    }
    showGuidanceBanner(null);
    closeSearchDropdown();

    const chartPanel = document.getElementById("terminal-chart-panel");
    if (chartPanel) chartPanel.classList.add("symbol-swapping");

    state.symbol = raw;
    document.getElementById("ticker-input").value = state.symbol;
    document.getElementById("order-symbol").value = state.symbol;
    document.getElementById("bt-symbol").value = state.symbol;
    document.getElementById("swarm-target").value = state.symbol;
    document.getElementById("order-price").value = "";
    renderMarket({symbol: raw, source: "loading", bars: []}, state.interval);
    resetSignal();
    updateTicketHoldingContext();
    document.querySelectorAll(".watch-pill").forEach((c) => {
      c.classList.toggle("active", c.getAttribute("data-watch-sym") === state.symbol);
    });
    saveUiState();
    try {
      await loadMarket(state.symbol, state.period, state.interval, true);
    } finally {
      if (chartPanel) chartPanel.classList.remove("symbol-swapping");
    }
    if (document.getElementById("ls-auto-sync")?.checked) {
      loadLiveSignal(false);
    }
  }

  function formatInrCompact(val) {
    const n = Number(val);
    if (!Number.isFinite(n) || n <= 0) return "--";
    const cr = n / 1e7;
    if (cr >= 100000) return `₹${(cr / 100000).toFixed(2)}L Cr`;
    if (cr >= 1) return `₹${Math.round(cr).toLocaleString("en-IN")} Cr`;
    return M.formatNumber(n, "inr");
  }

  function symbolCurrencyMeta(sym, currency) {
    const indian = /\.(NS|BO)$/.test(sym);
    const usd = /^[A-Z]+$|-USD$/.test(sym);
    const code = sym.startsWith("^") ? "pts" : currency || (indian ? "INR" : usd ? "USD" : "Unit unknown");
    const prefix = { INR: "₹", USD: "$", EUR: "€", GBP: "£", pts: "", "Unit unknown": "" }[code] ?? (code + " ");
    const locale = code === "INR" ? "en-IN" : "en-US";
    const price = value => Number.isFinite(value)
      ? prefix + value.toLocaleString(locale, {minimumFractionDigits: 2, maximumFractionDigits: 2})
      : "—";
    return {code, price, locale};
  }

  function renderFundamentals(f, unit) {
    document.getElementById("fund-sector").textContent = f.sector || "—";
    document.getElementById("fund-mcap").textContent = unit.code === "INR"
      ? formatInrCompact(f.marketCap)
      : f.marketCap > 0 ? unit.code + " " + f.marketCap.toLocaleString(unit.locale, {notation:"compact", maximumFractionDigits:2}) : "—";
    document.getElementById("fund-pe").textContent = Number.isFinite(f.trailingPE) ? f.trailingPE.toFixed(2) : "—";
    document.getElementById("fund-52w").textContent =
      [f.fiftyTwoWeekHigh, f.fiftyTwoWeekLow].every(Number.isFinite)
        ? unit.price(f.fiftyTwoWeekHigh) + " / " + unit.price(f.fiftyTwoWeekLow) : "—";
    document.getElementById("fund-target").textContent = unit.price(f.targetMeanPrice);
  }

  function setGauge(key, value, label) {
    const bar = document.getElementById("prog-" + key + "-bar");
    const width = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;
    bar.style.width = width + "%";
    bar.parentElement.setAttribute("aria-valuenow", width);
    bar.parentElement.setAttribute("aria-valuetext", Number.isFinite(value) ? label : "Unavailable");
    document.getElementById("prog-" + key + "-val").textContent = Number.isFinite(value) ? label : "—";
  }

  function renderMarket(data, requestedInterval) {
    const bars = data.bars || [];
    const s = data.summary || {};
    const fund = data.fundamentals && !data.fundamentals.error ? data.fundamentals : {};
    const unit = symbolCurrencyMeta(data.symbol, fund.currency);
    const interval = data.interval || requestedInterval;
    const el = id => document.getElementById(id);
    const last = bars.at(-1);
    const source = window.analystLab.feedHealth(data, isNseLiveSession(), requestedInterval);
    const listing = data.provider_symbol || data.symbol;
    el("market-source-tag").textContent = el("feed-health").textContent;
    el("active-sym-code").textContent = data.symbol;
    el("active-sym-exchange").textContent = inferExchangeBadge(data.symbol);
    const sourceLabel = listing === data.symbol ? source : source + " via " + listing;
    const timeZone = /[mh]$/.test(interval) ? " IST" : "";
    el("active-hero-meta").textContent = last ? sourceLabel + " · " + formatDateDdMmYyyy(last.date) + timeZone : source;
    el("ro-sym").textContent = listing;
    el("bar-interval").textContent = last ? bars.length + " × " + interval + " bars · " + unit.code : "No prices";
    el("key-20").hidden = bars.length <= 20;
    el("key-50").hidden = bars.length <= 50;
    state.lastClosePrice = s.last_close ?? 0;
    el("hero-live-price").textContent = unit.price(s.last_close) + (last && unit.code === "pts" ? " pts" : "");
    const change = el("hero-day-change");
    change.className = "tag";
    change.textContent = "No comparison";
    if (bars.length > 1 && s.day_change != null && s.day_change_pct != null && s.prev_close) {
      const sign = s.day_change > 0 ? "+" : s.day_change < 0 ? "−" : "";
      if (sign) change.classList.add(s.day_change > 0 ? "green" : "clay");
      change.textContent = sign + unit.price(Math.abs(s.day_change)) + " (" + sign + Math.abs(s.day_change_pct).toFixed(2) + "%) · " + interval;
    }

    const ret = bars.length > 1 && bars[0].close ? s.period_change_pct : null;
    el("stat-ret").textContent = ret == null ? "—" : (ret > 0 ? "+" : "") + ret.toFixed(2) + "%";
    el("stat-ret").style.setProperty("--return-color", ret > 0 ? "var(--green-ink)" : ret < 0 ? "var(--clay-ink)" : "var(--ink-primary)");
    el("return-window").textContent = ret == null ? "Two closes required" :
      formatDateDdMmYyyy(bars[0].date) + " – " + formatDateDdMmYyyy(last.date);
    el("stat-range").textContent = last ? "Low " + unit.price(s.period_low) + " · High " + unit.price(s.period_high) : "Range unavailable";
    renderSparklineChart("income", "income-sparkline", bars.map(b => b.close), ret < 0 ? "#ef6257" : "#16a477");
    renderFundamentals(fund, unit);
    setGauge("rsi", s.latest_rsi14, s.latest_rsi14?.toFixed(1));
    const high = fund.fiftyTwoWeekHigh;
    const low = fund.fiftyTwoWeekLow;
    const position = [high, low, s.last_close].every(Number.isFinite) && high > low
      ? 100 * (s.last_close - low) / (high - low) : NaN;
    setGauge("52w", position, position.toFixed(0) + "% of range");
    const prior = bars.slice(-21, -1);
    const average = prior.length === 20 ? prior.reduce((sum, bar) => sum + bar.volume, 0) / 20 : 0;
    const ratio = average > 0 && last.volume > 0 ? last.volume / average : NaN;
    setGauge("vol", ratio * 50, ratio.toFixed(2) + "×");

    function readBar(bar) {
      el("ro-date").textContent = formatDateDdMmYyyy(bar?.date) || "—";
      for (const key of ["open", "high", "low", "close", "sma20", "sma50"]) {
        el("ro-" + key).textContent = bar?.[key]?.toFixed(2) ?? "—";
      }
      el("ro-vol").textContent = bar?.volume?.toLocaleString(unit.locale) ?? "—";
    }
    if (!last) readBar(null);
    C.renderCandleChart(el("candle-svg"), bars, listing, readBar);
  }

  let marketRequest = 0;
  async function loadMarket(symbol, period, interval = state.interval || "1d", forceRefresh = true) {
    const request = ++marketRequest;
    const meta = document.getElementById("active-hero-meta");
    meta.textContent = "Updating…";
    let data;
    try {
      const refreshQs = forceRefresh ? "&refresh=true" : "";
      data = await api(
        `/api/market?symbol=${encodeURIComponent(symbol)}&period=${encodeURIComponent(period)}&interval=${encodeURIComponent(interval)}${refreshQs}&include_fundamentals=true`
      );
    } catch (err) {
      data = {symbol, interval, source:"unavailable", error:err.message, bars:[]};
    }
    if (request !== marketRequest) return;
    state.symbol = data.symbol || symbol;
    if (data.error && !data.bars?.length) showGuidanceBanner(data.error);
    else showGuidanceBanner(null);
    for (const id of ["ticker-input", "order-symbol", "bt-symbol", "swarm-target"]) {
      const input = document.getElementById(id);
      if (input.value === symbol && document.activeElement !== input) input.value = state.symbol;
    }
    const orderPx = document.getElementById("order-price");
    if (document.getElementById("order-symbol").value === state.symbol && document.activeElement !== orderPx) {
      orderPx.value = data.summary?.last_close?.toFixed(2) ?? "";
    }
    renderMarket(data, interval);
    syncBacktestSizingUi();
    await refreshFeePreview();
  }

  let feeRequest = 0;
  async function refreshFeePreview() {
    const request = ++feeRequest;
    const sym = (document.getElementById("order-symbol")?.value || state.symbol || "").trim().toUpperCase();
    const qty = Math.max(1, Number(document.getElementById("order-qty")?.value || 1));
    const price = Math.max(0, Number(document.getElementById("order-price")?.value || 0));
    try {
      const res = await api("/api/fee-preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          symbol: sym,
          side: state.side,
          qty,
          price,
          product: state.product,
        }),
      });
      if (request !== feeRequest) return;
      const f = res.fees || {};
      const total = Math.max(0.01, Number(f.total || 0));
      state.lastNetCashImpact = Number(res.net_cash_impact || 0);

      const isBuy = state.side === "BUY";
      const totalPrevEl = document.getElementById("fee-total-preview");
      if (totalPrevEl) totalPrevEl.textContent = M.formatNumber(f.total || 0, "inr");

      document.getElementById("f-brok").textContent = M.formatNumber(f.brokerage || 0, "inr");
      document.getElementById("f-stt").textContent = M.formatNumber(f.stt || 0, "inr");
      document.getElementById("f-stamp").textContent = M.formatNumber(f.stamp_duty || 0, "inr");
      document.getElementById("f-dp").textContent = M.formatNumber(f.dp_charge || 0, "inr");
      document.getElementById("f-exch").textContent = M.formatNumber((f.exchange_charge || 0) + (f.sebi_fee || 0), "inr");
      document.getElementById("f-gst").textContent = M.formatNumber(f.gst || 0, "inr");
      document.getElementById("f-slip").textContent = M.formatNumber(f.slippage || 0, "inr");

      const calcTurnover = document.getElementById("calc-turnover");
      if (calcTurnover) {
        calcTurnover.textContent = `₹${Number(res.turnover || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
      }
      const calcResLabel = document.getElementById("calc-result-label");
      if (calcResLabel) {
        calcResLabel.textContent = isBuy ? "Total Cash Required (Debit):" : "Net Cash Added to Portfolio:";
      }
      const calcResVal = document.getElementById("calc-result-val");
      if (calcResVal) {
        calcResVal.textContent = `${isBuy ? "-" : "+"}₹${Number(res.net_cash_impact || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
        calcResVal.style.color = isBuy ? "var(--clay-ink)" : "var(--green-ink)";
      }

      document.getElementById("seg-stt").style.width = `${((f.stt || 0) / total) * 100}%`;
      document.getElementById("seg-slip").style.width = `${((f.slippage || 0) / total) * 100}%`;
      document.getElementById("seg-dp").style.width = `${((f.dp_charge || 0) / total) * 100}%`;
      document.getElementById("seg-stamp").style.width = `${((f.stamp_duty || 0) / total) * 100}%`;
      const other = (f.brokerage || 0) + (f.exchange_charge || 0) + (f.sebi_fee || 0) + (f.gst || 0);
      document.getElementById("seg-other").style.width = `${(other / total) * 100}%`;

      updateTicketHoldingContext();
    } catch {
      if (request === feeRequest) document.getElementById("fee-total-preview").textContent = "--";
    }
  }

  async function submitPaperOrder() {
    const fb = document.getElementById("order-feedback");
    const sym = (document.getElementById("order-symbol")?.value || state.symbol || "").trim().toUpperCase();
    const qty = Math.max(1, Number(document.getElementById("order-qty")?.value || 1));
    const price = Math.max(0, Number(document.getElementById("order-price")?.value || 0));
    const submitBtn = document.getElementById("btn-submit-order");
    if (submitBtn) submitBtn.disabled = true;

    try {
      const res = await api("/api/paper-order", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          symbol: sym,
          side: state.side,
          qty,
          price,
          product: state.product,
        }),
      });
      fb.classList.remove("ok", "err");
      fb.classList.add("visible", res.status === "filled" ? "ok" : "err");

      if (res.status === "filled") {
        const isSell = res.side === "SELL";
        const netCashImpact = res.net_cash_impact;
        const timeStr = new Date().toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });

        fb.innerHTML = `
          <div class="order-receipt">
            <div class="receipt-head">
              <span class="receipt-badge ${isSell ? "sell" : "buy"}">${res.side} FILLED</span>
              <span class="mono">${timeStr} IST</span>
            </div>
            <div class="receipt-body">
              <div class="receipt-main">
                <strong>${res.qty} ${res.symbol}</strong> @ ₹${res.exec_price.toLocaleString("en-IN", { minimumFractionDigits: 2 })} (${res.product})
              </div>
              <div class="receipt-cash-impact">
                <span>${isSell ? "Cash Added to Portfolio:" : "Cash Debited from Portfolio:"}</span>
                <strong style="color:${isSell ? "var(--green-ink)" : "var(--clay-ink)"}; font-size:1.02rem;">
                  ${isSell ? "+" : "-"}₹${netCashImpact.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                </strong>
              </div>
              <div class="receipt-meta">
                <span>New Available Cash: <strong>₹${Number(res.cash).toLocaleString("en-IN", { minimumFractionDigits: 2 })}</strong></span>
                <span>· Fees: ₹${res.total_fees.toFixed(2)}</span>
              </div>
            </div>
          </div>
        `;
        await Promise.all([loadPortfolio(), loadLedger()]);
        updateTicketHoldingContext();
      } else {
        fb.innerHTML = `
          <div class="order-reject">
            <strong>ORDER REJECTED:</strong> ${res.reason || "Order failed risk checks"}
          </div>
        `;
      }
    } catch (err) {
      fb.classList.remove("ok");
      fb.classList.add("visible", "err");
      fb.innerHTML = `<div class="order-reject"><strong>ERROR:</strong> ${err.message}</div>`;
    } finally {
      updateTicketHoldingContext();
    }
  }

  // -----------------------------------------------------------------------
  // 02 / BACKTEST: SANDBOX LAUNCHER & RUN ARTIFACTS
  // -----------------------------------------------------------------------
  function clearBacktestDisplay() {
    state.selectedRunId = null;
    const fb = document.getElementById("bt-feedback");
    if (fb) fb.classList.remove("visible", "ok", "err");
    ["bt-pnl", "bt-ret", "bt-sharpe", "bt-dd", "bt-win", "bt-fees"].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.textContent = "--";
      el.className = id === "bt-dd" ? "kpi-card-val neg" : "kpi-card-val";
    });
    document.getElementById("bt-equity-meta").textContent = "equity.csv";
    benchmarkRequest++;
    document.getElementById("bt-benchmark-notice").textContent = "";
    C.renderEquityChart(document.getElementById("equity-svg"), []);
    document.getElementById("bt-trades-body").innerHTML =
      '<tr><td colspan="4" class="mono" style="color:var(--ink-muted);">Select or execute a run to inspect fills.</td></tr>';
    document.getElementById("bt-code-pane").textContent = "# No strategy.py artifact recorded";
  }

  function formatRunChipTime(runId, ts) {
    if (ts && Number.isFinite(Number(ts))) {
      return new Date(Number(ts) * 1000).toLocaleTimeString("en-IN", {
        timeZone: "Asia/Kolkata",
        hour: "2-digit",
        minute: "2-digit",
        hour12: true,
      });
    }
    const m = String(runId || "").match(/^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})/);
    if (m) {
      const hh = Number(m[4]);
      const mm = m[5];
      const ap = hh >= 12 ? "PM" : "AM";
      const h12 = ((hh + 11) % 12) + 1;
      return `${String(h12).padStart(2, "0")}:${mm} ${ap}`;
    }
    return String(runId || "").slice(0, 10);
  }

  let benchmarkRequest = 0;
  async function renderBacktestEquityWithBenchmark(detail) {
    const request = ++benchmarkRequest;
    const notice = document.getElementById("bt-benchmark-notice");
    notice.textContent = "";
    const svg = document.getElementById("equity-svg");
    const equity = detail?.equity || [];
    const showBench = Boolean(document.getElementById("bt-benchmark-toggle")?.checked);
    const m = detail?.metrics || {};
    if (!showBench || !equity.length || !m.symbol) {
      C.renderEquityChart(svg, equity, null);
      return;
    }
    try {
      const period = m.period || "1y";
      const cacheKey = `${m.symbol}:${period}`;
      let bars = state.btBenchmarkCache[cacheKey];
      if (!bars) {
        const mkt = await api(`/api/market?symbol=${encodeURIComponent(m.symbol)}&period=${encodeURIComponent(period)}&interval=1d`);
        bars = mkt.bars || [];
        state.btBenchmarkCache[cacheKey] = bars;
      }
      if (request !== benchmarkRequest) return;
      if (!bars.length) {
        notice.textContent = "Benchmark prices unavailable";
        C.renderEquityChart(svg, equity, null);
        return;
      }
      const startEq = Number(equity[0].equity || 100000);
      const byDate = {};
      bars.forEach((b) => { byDate[String(b.date || "").slice(0, 10)] = Number(b.close); });
      const matched = equity.map((r) => byDate[String(r.date || "").slice(0, 10)]);
      let series = null;
      if (matched.every((v) => Number.isFinite(v) && v > 0)) {
        const basePx = matched[0];
        series = matched.map((v) => startEq * (v / basePx));
      } else {
        notice.textContent = "Benchmark hidden because trading dates do not match.";
      }
      C.renderEquityChart(svg, equity, series);
    } catch {
      if (request !== benchmarkRequest) return;
      notice.textContent = "Benchmark unavailable";
      C.renderEquityChart(svg, equity, null);
    }
  }

  async function loadBacktestRuns(preferRunId = null) {
    try {
      const data = await api("/api/runs?kind=backtest&limit=12");
      const runs = data.runs || [];
      const strip = document.getElementById("bt-runs-strip");
      if (!runs.length) {
        strip.innerHTML = '<span class="panel-meta">No persisted backtest artifacts yet. Run one above.</span>';
        clearBacktestDisplay();
        return;
      }
      const preferred = runs.find((r) => r.has_equity && r.metrics?.sharpe_ratio !== undefined)
        || runs.find((r) => r.has_equity)
        || runs[0];
      const chosen = preferRunId || state.selectedRunId || preferred.run_id;
      state.selectedRunId = chosen;
      strip.innerHTML = runs
        .map((r) => {
          const sym = r.metrics?.symbol || r.run_id;
          const strat = r.metrics?.strategy ? `${r.metrics.strategy} · ` : "";
          const active = r.run_id === chosen;
          const tLabel = formatRunChipTime(r.run_id, r.timestamp);
          return `
            <button type="button" class="run-chip ${active ? "active" : ""}" data-run-id="${r.run_id}" title="${escapeHtml(r.run_id)}">
              <span>${escapeHtml(strat + sym)}</span>
              <span style="opacity:0.65;">${escapeHtml(tLabel)}</span>
            </button>
          `;
        })
        .join("");

      strip.querySelectorAll("[data-run-id]").forEach((btn) => {
        btn.addEventListener("click", () => inspectBacktestRun(btn.getAttribute("data-run-id")));
      });
      await inspectBacktestRun(chosen);
    } catch (err) {
      console.error("Failed loading runs", err);
    }
  }

  async function inspectBacktestRun(runId) {
    if (!runId) return;
    state.selectedRunId = runId;
    document.querySelectorAll("#bt-runs-strip .run-chip").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-run-id") === runId);
    });
    try {
      const detail = await api(`/api/runs/${encodeURIComponent(runId)}`);
      state.currentBtDetail = detail;
      const m = detail.metrics || {};
      const trades = detail.trades || [];
      const tradeCount = Number(m.total_trades ?? m.num_trades ?? trades.length ?? 0);

      const pnlVal = m.net_pnl ?? m.total_pnl ?? 0;
      const pnlEl = document.getElementById("bt-pnl");
      pnlEl.className = `kpi-card-val ${Number(pnlVal) >= 0 ? "pos" : "neg"}`;
      M.animateValue(pnlEl, pnlVal, { format: "signed-inr" });

      const retVal = m.total_return_pct ?? 0;
      const retEl = document.getElementById("bt-ret");
      retEl.className = `kpi-card-val ${Number(retVal) >= 0 ? "pos" : "neg"}`;
      M.animateValue(retEl, retVal, { format: "pct" });

      const sharpeEl = document.getElementById("bt-sharpe");
      const ddEl = document.getElementById("bt-dd");
      const winEl = document.getElementById("bt-win");
      if (tradeCount < 5) {
        sharpeEl.textContent = "N/A (<5 trades)";
        sharpeEl.style.fontSize = "0.95rem";
        winEl.textContent = "N/A (<5 trades)";
        winEl.style.fontSize = "0.95rem";
        if (tradeCount === 0) {
          ddEl.textContent = "N/A (0 trades)";
          ddEl.style.fontSize = "0.95rem";
        } else {
          ddEl.style.fontSize = "";
          M.animateValue(ddEl, m.max_drawdown_pct ?? 0, { format: "pct" });
        }
      } else {
        sharpeEl.style.fontSize = "";
        winEl.style.fontSize = "";
        ddEl.style.fontSize = "";
        M.animateValue(sharpeEl, m.sharpe_ratio ?? 0, { format: "dec2" });
        M.animateValue(ddEl, m.max_drawdown_pct ?? 0, { format: "pct" });
        M.animateValue(winEl, m.win_rate_pct ?? m.win_rate ?? 0, { format: "pct" });
      }
      M.animateValue(document.getElementById("bt-fees"), m.total_fees_inr ?? 0, { format: "inr" });

      document.getElementById("bt-equity-meta").textContent =
        `${m.symbol || ""} · ${m.data_source || "sandbox"} · ${detail.equity?.length || 0} bars`;
      await renderBacktestEquityWithBenchmark(detail);

      const tbody = document.getElementById("bt-trades-body");
      if (!trades.length) {
        const emptyMsg = m.skip_reason || "No trades triggered in window (check capital vs share lot price or lengthen historical period).";
        tbody.innerHTML = `<tr><td colspan="4" class="mono" style="color:var(--clay-ink); white-space:normal;">${escapeHtml(emptyMsg)}</td></tr>`;
      } else {
        tbody.innerHTML = trades
          .map((t) => {
            const side = t.side || t.action || "--";
            const pnl = Number(t.pnl || 0);
            const cls = pnl > 0 ? "green" : pnl < 0 ? "clay" : "";
            const qtyPrefix = t.qty ? `${t.qty} × ` : "";
            return `
              <tr>
                <td class="mono">${escapeHtml(formatDateDdMmYyyy(t.date || ""))} <span class="tag ${side === "BUY" ? "green" : "clay"}">${side}</span></td>
                <td class="mono">${qtyPrefix}₹${Number(t.price || 0).toFixed(2)}</td>
                <td class="mono">₹${Number(t.fees || 0).toFixed(2)}</td>
                <td class="mono">${t.pnl !== undefined ? `<span class="tag ${cls}">${pnl >= 0 ? "+" : ""}₹${pnl.toFixed(2)}</span>` : "--"}</td>
              </tr>
            `;
          })
          .join("");
      }
      document.getElementById("bt-code-pane").textContent = detail.strategy_code || "# No strategy.py artifact recorded";
    } catch (err) {
      console.error("Failed inspecting backtest run", err);
    }
  }

  function normalizeSymGuess(raw) {
    const s = String(raw || "").trim().toUpperCase();
    if (!s || s.startsWith("^") || s.endsWith(".NS") || s.endsWith(".BO")) return s;
    if (/^\d{6}$/.test(s)) return `${s}.BO`;
    return `${s}.NS`;
  }

  function getBacktestEstimatedPrice() {
    const btSym = normalizeSymGuess(document.getElementById("bt-symbol")?.value || state.symbol);
    if (btSym === state.symbol && state.lastClosePrice > 0) return state.lastClosePrice;
    if (state.btSymbolPrice && state.btSymbolPrice.symbol === btSym && state.btSymbolPrice.close > 0) {
      return state.btSymbolPrice.close;
    }
    return 0;
  }

  async function refreshBacktestSymbolEstimate() {
    const btSym = normalizeSymGuess(document.getElementById("bt-symbol")?.value || "");
    if (!btSym || btSym === state.symbol) {
      syncBacktestSizingUi();
      return;
    }
    try {
      const res = await api(`/api/market?symbol=${encodeURIComponent(btSym)}&period=5d`);
      const close = Number(res.summary?.last_close || 0);
      if (close > 0) {
        state.btSymbolPrice = { symbol: res.symbol || btSym, close };
        syncBacktestSizingUi();
      }
    } catch {
      // ignore invalid symbol preview typing
    }
  }

  function syncBacktestSizingUi() {
    const sizing = document.getElementById("bt-sizing")?.value || "auto";
    const qtyEl = document.getElementById("bt-qty");
    const lblEl = document.getElementById("bt-qty-label");
    if (!qtyEl || !lblEl) return;
    const isAuto = sizing === "auto";
    qtyEl.disabled = isAuto;
    if (isAuto) {
      const cap = Math.max(1000, Number(document.getElementById("bt-capital")?.value || 100000));
      const px = getBacktestEstimatedPrice();
      if (px > 0) {
        const est = Math.max(0, Math.floor((cap * 0.98) / (px * 1.005)));
        qtyEl.value = String(est);
        lblEl.textContent = `Lot Qty (Auto · ~${est} sh)`;
      } else {
        qtyEl.value = "";
        qtyEl.placeholder = "Auto";
        lblEl.textContent = "Lot Qty (Auto)";
      }
    } else {
      qtyEl.placeholder = "";
      qtyEl.value = String(state.fixedLotQty || 25);
      lblEl.textContent = "Lot Qty (Fixed)";
    }
  }

  async function executeSandboxBacktest() {
    const btn = document.getElementById("btn-run-backtest");
    const fb = document.getElementById("bt-feedback");
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.textContent = "Replaying History...";
    if (fb) {
      fb.classList.remove("ok", "err", "visible");
    }
    try {
      const autoSize = (document.getElementById("bt-sizing")?.value || "auto") === "auto";
      const fixedQty = Math.max(1, Number(document.getElementById("bt-qty").value || state.fixedLotQty || 25));
      if (!autoSize) state.fixedLotQty = fixedQty;
      const payload = {
        strategy: document.getElementById("bt-strategy").value,
        symbol: document.getElementById("bt-symbol").value,
        period: document.getElementById("bt-period").value,
        product: document.getElementById("bt-product").value,
        qty: autoSize ? 0 : fixedQty,
        capital: Math.max(1000, Number(document.getElementById("bt-capital")?.value || 100000)),
        auto_size: autoSize,
      };
      const res = await api("/api/backtest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await loadBacktestRuns(res.run_id || null);
      const m = res.run?.metrics || {};
      if (fb) {
        if (res.status !== "ok") {
          fb.classList.add("visible", "err");
          fb.textContent = `BACKTEST FAILED: ${res.stderr || res.status || "Unknown error"}`;
        } else if ((m.total_trades ?? 0) === 0 && m.skip_reason) {
          fb.classList.add("visible", "err");
          fb.textContent = `0 TRADES EXECUTED: ${m.skip_reason}`;
        } else {
          const pnl = Number(m.net_pnl || 0);
          fb.classList.add("visible", "ok");
          fb.textContent =
            `BACKTEST COMPLETE: ${m.symbol || payload.symbol} (${m.period || payload.period} · ${m.strategy || payload.strategy}) ` +
            `· Net ${pnl >= 0 ? "+" : ""}₹${pnl.toFixed(2)} (${m.total_return_pct ?? 0}%) · Sharpe ${m.sharpe_ratio ?? 0} · ` +
            `${m.total_trades ?? 0} fills · Fees ₹${m.total_fees_inr ?? 0}`;
        }
      }
    } catch (err) {
      console.error("Backtest failed", err);
      if (fb) {
        fb.classList.add("visible", "err");
        fb.textContent = `BACKTEST ERROR: ${err.message}`;
      }
    } finally {
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  }

  // -----------------------------------------------------------------------
  // 03 / SWARM COMMITTEE
  // -----------------------------------------------------------------------
  let _presetsDetail = {};

  function clearSwarmDisplay() {
    state.selectedSwarmRunId = null;
    const banner = document.getElementById("verdict-banner");
    if (banner) {
      banner.classList.remove("buy", "sell", "hold");
      banner.classList.add("hold");
    }
    const stamp = document.getElementById("verdict-stamp");
    if (stamp) {
      stamp.className = "verdict-stamp hold";
      stamp.textContent = "HOLD";
    }
    document.getElementById("verdict-meta").textContent = "PM SYNTHESIS · PRESET --";
    document.getElementById("verdict-summary").textContent = "No swarm committee run executed yet.";
    const badge = document.getElementById("verdict-grounding-badge");
    if (badge) {
      badge.className = "tag";
      badge.textContent = "IDLE";
    }
    document.getElementById("verdict-grounding-reason").textContent = "No run selected";
    document.getElementById("swarm-roles-grid").innerHTML = "";
  }

  async function loadSwarmPresetsAndHistory(preferSwarmId = null) {
    try {
      const [pData, hData] = await Promise.all([api("/api/swarm/presets-detail"), api("/api/swarm/history?limit=8")]);
      _presetsDetail = pData.presets || {};
      renderPipelineForPreset(document.getElementById("swarm-preset").value);

      const swarms = hData.swarms || [];
      const strip = document.getElementById("swarm-history-strip");
      if (!swarms.length) {
        strip.innerHTML = '<span class="panel-meta">No persisted swarm runs found.</span>';
        clearSwarmDisplay();
        return;
      }
      const chosen = preferSwarmId || state.selectedSwarmRunId || swarms[0].run_id;
      state.selectedSwarmRunId = chosen;
      strip.innerHTML = swarms
        .map((s) => {
          const m = s.swarm_manifest || {};
          const active = s.run_id === chosen;
          const shortPreset = String(m.preset || "swarm").replace("_committee", "");
          const tLabel = formatRunChipTime(s.run_id, s.timestamp);
          return `
            <button type="button" class="run-chip ${active ? "active" : ""}" data-swarm-id="${s.run_id}" title="${escapeHtml(s.run_id)}">
              <span>${escapeHtml(shortPreset)} · ${escapeHtml(m.target || s.run_id)}</span>
              <span style="opacity:0.65;">${escapeHtml(tLabel)}</span>
            </button>
          `;
        })
        .join("");

      strip.querySelectorAll("[data-swarm-id]").forEach((b) => {
        b.addEventListener("click", () => {
          const rid = b.getAttribute("data-swarm-id");
          const match = swarms.find((x) => x.run_id === rid);
          if (match) renderSwarmRun(match);
        });
      });

      const activeRun = swarms.find((x) => x.run_id === chosen) || swarms[0];
      if (activeRun) renderSwarmRun(activeRun);
    } catch (err) {
      console.error("Swarm load error", err);
    }
  }

  function renderPipelineForPreset(presetName, currentRole = null, completedRoles = []) {
    const pipe = document.getElementById("swarm-pipeline");
    const cfg = _presetsDetail[presetName];
    if (!pipe) return;
    if (presetName === "auto") {
      pipe.textContent = "Chooses a debate, strategy study or public risk review from your question.";
      return;
    }
    if (!cfg || !cfg.roles) {
      pipe.innerHTML = '<span class="panel-meta">Loading preset pipeline...</span>';
      return;
    }
    const nodes = cfg.roles.map((r, idx) => {
      const isRunning = currentRole === r.name;
      const isDone = completedRoles.includes(r.name);
      const cls = isRunning ? "running" : isDone ? "done" : "";
      const arrow = idx < cfg.roles.length - 1 ? '<span class="pipe-arrow">→</span>' : "";
      return `
        <div class="pipe-node ${cls}">
          <span>${idx + 1}. ${escapeHtml(r.name)}</span>
          <span style="color:var(--ink-muted); font-size:0.68rem;">${r.tools.length ? `${r.tools.length} tools` : "handoff only"}</span>
        </div>
        ${arrow}
      `;
    });
    nodes.push('<span class="pipe-arrow">→</span><div class="pipe-node"><span>grounding_gate</span></div>');
    pipe.innerHTML = nodes.join("");
  }

  function formatReportHtml(text) {
    const lines = String(text || "").split(/\r?\n/);
    const blocks = [];
    let tableRows = [];

    const styleInline = (rawLine) => {
      let html = formatInlineMarkdown(rawLine);
      html = html.replace(
        /\b(HOLD|BUY|SELL)\b/g,
        (match) => `<span class="verdict-inline ${match.toLowerCase()}">${match}</span>`
      );
      return html;
    };

    const flushTable = () => {
      if (!tableRows.length) return;
      const [headCells, ...bodyRows] = tableRows;
      const thHtml = headCells.map((c) => `<th>${styleInline(c)}</th>`).join("");
      const trHtml = bodyRows
        .map((row) => `<tr>${row.map((c) => `<td>${styleInline(c)}</td>`).join("")}</tr>`)
        .join("");
      blocks.push(
        `<div class="assistant-table-wrap"><table class="assistant-md-table"><thead><tr>${thHtml}</tr></thead>${trHtml ? `<tbody>${trHtml}</tbody>` : ""}</table></div>`
      );
      tableRows = [];
    };

    for (const raw of lines) {
      const trimmed = raw.trim();
      if (!trimmed) {
        flushTable();
        continue;
      }
      if (/^\|[\s:-]+(?:\|[\s:-]+)*\|?$/.test(trimmed)) {
        continue;
      }
      if (trimmed.startsWith("|")) {
        const inner = trimmed.endsWith("|") ? trimmed.slice(1, -1) : trimmed.slice(1);
        const cells = inner.split("|").map((c) => c.trim());
        if (cells.length >= 2) {
          tableRows.push(cells);
          continue;
        }
      }
      flushTable();
      if (/^#{1,4}\s+/.test(trimmed)) {
        blocks.push(`<div class="report-heading">${styleInline(trimmed.replace(/^#{1,4}\s+/, ""))}</div>`);
        continue;
      }
      if (/^[-*]\s+/.test(trimmed)) {
        blocks.push(`<div class="report-bullet">${styleInline(trimmed.replace(/^[-*]\s+/, ""))}</div>`);
        continue;
      }
      const ordMatch = trimmed.match(/^(\d+\.)\s+(.*)$/);
      if (ordMatch) {
        blocks.push(`<div class="report-ordered"><span class="report-num">${escapeHtml(ordMatch[1])}</span>${styleInline(ordMatch[2])}</div>`);
        continue;
      }
      blocks.push(`<div class="report-line">${styleInline(trimmed)}</div>`);
    }
    flushTable();
    return blocks.join("");
  }

  function formatEditorialReportHtml(text) {
    const rawLines = String(text || "").split(/\r?\n/);
    const styleInline = (rawLine) => {
      let html = formatInlineMarkdown(rawLine);
      html = html.replace(
        /\b(HOLD|BUY|SELL)\b/g,
        (match) => `<span class="verdict-inline ${match.toLowerCase()}">${match}</span>`
      );
      return html;
    };

    const points = [];
    const tables = [];
    let tableIndex = 0;

    for (const raw of rawLines) {
      const trimmed = raw.trim();
      if (!trimmed) {
        tableIndex = 0;
        continue;
      }
      if (/^\|[\s:-]+\|$/.test(trimmed) || /^\|(?:\s*[-:]+\s*\|)+$/.test(trimmed)) continue;
      if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
        const cells = trimmed.slice(1, -1).split("|").map((c) => styleInline(c.trim()));
        const cls = tableIndex === 0 ? "report-table-row is-head" : "report-table-row";
        tableIndex += 1;
        tables.push(`<div class="${cls}">${cells.map((c) => `<span>${c}</span>`).join("")}</div>`);
        continue;
      }
      tableIndex = 0;
      if (/^#{1,4}\s+/.test(trimmed)) continue;
      if (/^(?:[-*]|\d+\.)\s+/.test(trimmed)) {
        points.push(trimmed.replace(/^(?:[-*]|\d+\.)\s+/, ""));
      } else {
        points.push(trimmed);
      }
    }

    if (!points.length && !tables.length) {
      return '<div class="editorial-takeaway">No output recorded.</div>';
    }

    const takeaway = points.length ? points[0] : "";
    const bullets = points.slice(1, 7).map((item) => {
      const m = item.match(/^(\*\*[^*]+\*\*|[^:]{2,32}):\s*(.+)$/);
      if (m) {
        return `<li class="editorial-bullet-item"><span class="editorial-lead">${styleInline(m[1].replace(/\*\*/g, ""))}:</span> ${styleInline(m[2])}</li>`;
      }
      return `<li class="editorial-bullet-item">${styleInline(item)}</li>`;
    });

    let out = "";
    if (takeaway) out += `<div class="editorial-takeaway">${styleInline(takeaway)}</div>`;
    if (bullets.length) out += `<ul class="editorial-bullets">${bullets.join("")}</ul>`;
    if (tables.length) out += `<div class="mt-2">${tables.join("")}</div>`;
    return out;
  }

  function classifySwarmRole(roleName) {
    const lower = String(roleName || "").toLowerCase();
    if (lower.includes("bull")) return { cls: "is-bull", label: "Bullish Case" };
    if (lower.includes("bear")) return { cls: "is-bear", label: "Bearish Risks" };
    return { cls: "is-pm", label: "Analyst Brief" };
  }

  function renderSwarmRun(run) {
    state.selectedSwarmRunId = run.run_id;
    document.querySelectorAll("#swarm-history-strip .run-chip").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-swarm-id") === run.run_id);
    });
    const m = run.swarm_manifest || {};
    const gr = run.grounding_report || {};
    const verdict = String(m.verdict || "hold").toLowerCase();

    const banner = document.getElementById("verdict-banner");
    banner.classList.remove("buy", "sell", "hold");
    banner.classList.add(verdict);
    const stamp = document.getElementById("verdict-stamp");
    if (stamp) {
      stamp.className = `verdict-stamp ${verdict} stamp-pop`;
      stamp.textContent = verdict.toUpperCase();
    }

    document.getElementById("verdict-meta").textContent =
      `${m.preset || "committee"} · ${m.target || "--"} (${run.run_id})`;
    const plan = m.plan || {};
    const details = document.getElementById("research-evidence");
    const lines = [plan.route_reason || "Saved committee", ...Object.entries(plan.permissions || {})
      .map(([role, tools]) => role + " · " + (tools.join(", ") || "Synthesis only"))];
    for (const claim of gr.claims || []) {
      lines.push(String(claim.value) + " → " + (claim.sources.join(", ") || "Unsupported"));
    }
    details.textContent = lines.join("\n");
    const rawReport = (run.answer_md || m.pm_report || "No PM report generated.").trim();
    const cleanedReport = rawReport.replace(/^\*{0,2}recommendation\*{0,2}\s*[:=-]\s*\*{0,2}(?:buy|sell|hold)\b[^\n]*\n*/i, "").trim();
    document.getElementById("verdict-summary").innerHTML = formatEditorialReportHtml(cleanedReport || rawReport);

    const metricsStrip = document.getElementById("verdict-metrics-strip");
    if (metricsStrip) {
      const pills = [];
      const posMatch = rawReport.match(/position\s*size[^₹\n]*(₹\s*[\d,]+(?:\.\d+)?)/i);
      if (posMatch) pills.push(`<span class="verdict-metric-pill">Position: <strong>${escapeHtml(posMatch[1].replace(/\s+/g, ""))}</strong></span>`);
      const retMatch = rawReport.match(/expected\s*return[^%\n]*([+-]?\d+(?:\.\d+)?%)/i);
      if (retMatch) pills.push(`<span class="verdict-metric-pill">Exp Return: <strong>${escapeHtml(retMatch[1])}</strong></span>`);
      metricsStrip.innerHTML = pills.join("");
    }

    const verified = Boolean(gr.verified);
    const noArtifacts = gr.reason === "no_artifacts" || !run.grounding_report;
    const badge = document.getElementById("verdict-grounding-badge");
    if (verified) {
      badge.className = "tag green";
      badge.textContent = `GROUNDING VERIFIED (${gr.matched ?? 0}/${gr.total ?? 0})`;
      document.getElementById("verdict-grounding-reason").textContent = gr.reason || "verified against artifacts";
    } else if (noArtifacts) {
      badge.className = "tag amber";
      badge.textContent = "NO TOOL ARTIFACTS";
      document.getElementById("verdict-grounding-reason").textContent =
        "No tool metrics recorded (mock/un-tooled run) — convene live committee with API keys to ground numbers.";
    } else {
      badge.className = "tag clay";
      badge.textContent = "FAIL-CLOSED UNVERIFIED";
      document.getElementById("verdict-grounding-reason").textContent = gr.reason || "numeric mismatch vs artifacts";
    }

    const roles = m.roles || Object.keys(run.checkpoints || {});
    if (m.preset && _presetsDetail[m.preset]) {
      renderPipelineForPreset(m.preset, null, roles);
    }

    const grid = document.getElementById("swarm-roles-grid");
    grid.innerHTML = roles
      .map((rn) => {
        const cp = (run.checkpoints || {})[rn] || {};
        const tokens = cp.llm_usage?.total_tokens ?? 0;
        const iters = cp.iterations ?? "--";
        const meta = classifySwarmRole(rn);
        return `
          <section class="swarm-role-block ${meta.cls}">
            <div class="swarm-role-inner">
              <div class="swarm-role-head">
                <div class="d-flex align-items-center gap-2 flex-wrap">
                  <span class="swarm-role-dot ${meta.cls}" aria-hidden="true"></span>
                  <strong class="swarm-role-title">${escapeHtml(rn.replace(/_/g, " "))}</strong>
                  <span class="swarm-stance-pill ${meta.cls}">${meta.label}</span>
                </div>
                <span class="tag">${iters} iter · ${tokens} tok</span>
              </div>
              ${formatEditorialReportHtml(cp.content || "No checkpoint output recorded.")}
            </div>
          </section>
        `;
      })
      .join("");
  }

  async function launchSwarm() {
    const preset = document.getElementById("swarm-preset").value;
    const target = (document.getElementById("swarm-target").value || state.symbol || "RELIANCE.NS").trim();
    const btn = document.getElementById("btn-run-swarm");
    btn.disabled = true;
    btn.textContent = "Running Committee...";
    try {
      await api("/swarm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ preset, target, market: "IN",
          include_audit: preset === "risk_audit" && document.getElementById("audit-permission").checked }),
      });
      document.getElementById("audit-permission").checked = false;
      state.selectedSwarmRunId = null;
      state.swarmRunning = true;
      pollSwarmStatus(preset, btn);
    } catch (err) {
      document.getElementById("swarm-pipeline").textContent = err.message || "Committee launch failed";
      btn.disabled = false;
      btn.innerHTML = '<i class="bi bi-people-fill"></i> Convene Swarm';
    }
  }

  function pollSwarmStatus(preset, btn) {
    if (state.swarmPollTimer) clearInterval(state.swarmPollTimer);
    state.swarmPollTimer = setInterval(async () => {
      try {
        const st = await api("/swarm/status");
        renderPipelineForPreset(st.preset || preset, st.current_role, st.completed_roles || []);
        if (!st.running) {
          clearInterval(state.swarmPollTimer);
          state.swarmPollTimer = null;
          state.swarmRunning = false;
          btn.disabled = false;
          btn.innerHTML = '<i class="bi bi-people-fill"></i> Convene Swarm';
          state.selectedSwarmRunId = null;
          await loadSwarmPresetsAndHistory();
        }
      } catch {
        clearInterval(state.swarmPollTimer);
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-people-fill"></i> Convene Swarm';
      }
    }, 1000);
  }

  // -----------------------------------------------------------------------
  // 04 / LEDGER & STATUTORY AUDIT
  // -----------------------------------------------------------------------
  async function loadLedger() {
    try {
      const data = await api("/api/ledger?limit=80");
      const ft = data.fee_totals || {};
      state.totalFeesPaid = Number(ft.total || 0);
      M.animateValue(document.getElementById("tele-fees"), ft.total || 0, { format: "inr" });
      document.getElementById("tele-trades-count").textContent = `${data.trade_count || 0} fills`;

      document.getElementById("ledger-fee-total").textContent = M.formatNumber(ft.total || 0, "inr");
      document.getElementById("lf-stt").textContent = M.formatNumber(ft.stt || 0, "inr");
      document.getElementById("lf-stamp").textContent = M.formatNumber(ft.stamp_duty || 0, "inr");
      document.getElementById("lf-dp").textContent = M.formatNumber(ft.dp_charge || 0, "inr");
      document.getElementById("lf-slip").textContent = M.formatNumber(ft.slippage || 0, "inr");
      document.getElementById("lf-exch").textContent = M.formatNumber((ft.exchange_charge || 0) + (ft.sebi_fee || 0), "inr");
      document.getElementById("lf-gst").textContent = M.formatNumber((ft.gst || 0) + (ft.brokerage || 0), "inr");

      state.auditEntries = data.audit_log || [];
      renderAuditTable();
    } catch (err) {
      console.error("Ledger load error", err);
    }
  }

  function formatHumanAuditDetail(r) {
    const d = r.detail || {};
    if (r.event === "ORDER" && d.qty != null && d.price != null) {
      return `${d.qty} × ₹${Number(d.price).toFixed(2)}`;
    }
    if (r.event === "MIGRATION") {
      const syms = Array.isArray(d.purged_symbols) ? d.purged_symbols.join(", ") : (d.purged_symbols || "legacy ticker");
      const refunded = Number(d.refunded_cash || 0);
      const refundTxt = refunded > 0 ? ` · Refunded ₹${refunded.toLocaleString("en-IN", { minimumFractionDigits: 2 })} cash` : "";
      const guideTxt = d.guidance ? ` (${d.guidance})` : "";
      return `Purged ${syms}${refundTxt}${guideTxt}`;
    }
    if (r.event === "HALT") return "Trading halted via Kill-Switch";
    if (r.event === "RESUME") return "Operations resumed";
    if (typeof d === "string") return escapeHtml(d);
    if (d && typeof d === "object") {
      const pairs = Object.entries(d)
        .filter(([k]) => !["fees", "symbol", "side", "product"].includes(k))
        .slice(0, 3)
        .map(([k, v]) => `${k}: ${v}`);
      return pairs.length ? escapeHtml(pairs.join(" · ")) : "--";
    }
    return "--";
  }

  function renderAuditTable() {
    const body = document.getElementById("audit-log-body");
    if (!body) return;
    const rows = state.auditEntries.filter((e) => {
      if (state.auditFilter === "ORDER") return e.event === "ORDER";
      if (state.auditFilter === "CONTROL") return e.event === "HALT" || e.event === "RESUME" || e.event === "MIGRATION";
      return true;
    });

    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="6" class="mono" style="color:var(--ink-muted);">No matching SQLite audit records.</td></tr>';
      return;
    }

    body.innerHTML = rows
      .map((r, idx) => {
        const d = r.detail || {};
        const fees = d.fees || {};
        const evCls = r.event === "HALT" ? "clay" : r.event === "RESUME" ? "green" : r.event === "MIGRATION" ? "amber" : "";
        const sideCls = d.side === "BUY" ? "green" : d.side === "SELL" ? "clay" : "";
        const summaryTxt = formatHumanAuditDetail(r);
        const hasDetails = d && typeof d === "object" && Object.keys(d).length > 0;
        const detailsBtn = hasDetails
          ? `<button type="button" class="btn-audit-details" data-audit-toggle="${idx}" aria-expanded="false">Details</button>`
          : "";
        const instLabel = d.symbol || (Array.isArray(d.purged_symbols) ? d.purged_symbols[0] : "--");
        const sideCell = d.side
          ? `<span class="tag ${sideCls}">${d.side}</span> ${d.product || "DELIVERY"}`
          : r.event === "MIGRATION"
          ? '<span class="tag amber">SYSTEM</span>'
          : '<span class="tag">CONTROL</span>';
        const feeText = fees.total != null
          ? `<strong>₹${Number(fees.total).toFixed(2)}</strong> <span style="color:var(--ink-muted);font-size:0.72rem;">(STT ₹${fees.stt || 0} · DP ₹${fees.dp_charge || 0} · Slip ₹${fees.slippage || 0})</span>`
          : "--";
        const detailRow = hasDetails
          ? `<tr class="audit-detail-drawer" id="audit-detail-row-${idx}" hidden><td colspan="6"><pre>${escapeHtml(JSON.stringify(d, null, 2))}</pre></td></tr>`
          : "";
        return `
          <tr class="row-stagger">
            <td class="mono" style="font-size:0.74rem; color:var(--ink-muted);">${String(r.ts || "").replace("T", " ").slice(0, 19)}</td>
            <td><span class="tag ${evCls}">${escapeHtml(r.event)}</span></td>
            <td class="mono"><strong>${escapeHtml(instLabel || "--")}</strong></td>
            <td class="mono">${sideCell}</td>
            <td class="mono">${summaryTxt}${detailsBtn}</td>
            <td class="mono">${feeText}</td>
          </tr>
          ${detailRow}
        `;
      })
      .join("");

    body.querySelectorAll("[data-audit-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = btn.getAttribute("data-audit-toggle");
        const drawer = document.getElementById(`audit-detail-row-${idx}`);
        if (!drawer) return;
        const isHidden = drawer.hidden;
        drawer.hidden = !isHidden;
        btn.textContent = isHidden ? "Hide" : "Details";
        btn.setAttribute("aria-expanded", isHidden ? "true" : "false");
      });
    });
    M.observeReveals(body);
  }

  // -----------------------------------------------------------------------
  // SHARED INLINE MARKDOWN FORMATTER
  // -----------------------------------------------------------------------
  function formatDateDdMmYyyy(val) {
    const raw = String(val || "").trim();
    if (!raw) return "";
    const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{2}:\d{2}))?/);
    if (!m) return raw.slice(0, 10);
    const dmy = `${m[3]}/${m[2]}/${m[1]}`;
    return m[4] ? `${dmy} ${m[4]}` : dmy;
  }

  function formatInlineMarkdown(text) {
    let safe = escapeHtml(text);
    safe = safe.replace(/`([^`]+)`/g, '<code class="mono" style="background:#f2f4f2;color:#0d2818;border:1px solid #e2e8e2;padding:1px 5px;border-radius:4px;">$1</code>');
    safe = safe.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    safe = safe.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    return safe;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // -----------------------------------------------------------------------
  // FULL WORKSTATION RESET CONFIRMATION PAGE
  // -----------------------------------------------------------------------
  function setResetModalOpen(open) {
    const overlay = document.getElementById("reset-confirm-page");
    if (!overlay) return;
    overlay.classList.toggle("open", open);
    overlay.setAttribute("aria-hidden", open ? "false" : "true");
    document.body.style.overflow = open ? "hidden" : "";
  }

  async function openResetConfirmPage() {
    const ack = document.getElementById("reset-ack-checkbox");
    const confirmBtn = document.getElementById("btn-reset-confirm");
    const errBox = document.getElementById("reset-modal-error");
    if (ack) ack.checked = false;
    if (confirmBtn) {
      confirmBtn.disabled = true;
      confirmBtn.textContent = "Reset All Data Fully";
    }
    if (errBox) {
      errBox.classList.remove("visible");
      errBox.textContent = "";
    }
    document.getElementById("reset-impact-positions").textContent = "...";
    document.getElementById("reset-impact-trades").textContent = "...";
    document.getElementById("reset-impact-runs").textContent = "...";
    const resCashEl = document.getElementById("reset-impact-restored");
    if (resCashEl) resCashEl.textContent = "...";
    setResetModalOpen(true);

    try {
      const summary = await api("/api/reset/summary");
      document.getElementById("reset-impact-positions").textContent = `${summary.open_positions ?? 0} active`;
      document.getElementById("reset-impact-trades").textContent = `${summary.trade_count ?? 0} fills`;
      document.getElementById("reset-impact-runs").textContent = `${summary.saved_runs ?? 0} dirs`;
      if (resCashEl) resCashEl.textContent = M.formatNumber(summary.restored_capital, "inr");
    } catch {
      document.getElementById("reset-impact-positions").textContent = "--";
      document.getElementById("reset-impact-trades").textContent = "--";
      document.getElementById("reset-impact-runs").textContent = "--";
      if (resCashEl) resCashEl.textContent = "--";
    }
  }

  function closeResetConfirmPage() {
    const ack = document.getElementById("reset-ack-checkbox");
    const confirmBtn = document.getElementById("btn-reset-confirm");
    if (ack) ack.checked = false;
    if (confirmBtn) confirmBtn.disabled = true;
    setResetModalOpen(false);
  }

  async function executeFullReset() {
    const ack = document.getElementById("reset-ack-checkbox");
    const confirmBtn = document.getElementById("btn-reset-confirm");
    const errBox = document.getElementById("reset-modal-error");
    const statusBanner = document.getElementById("reset-status-banner");
    if (!ack || !ack.checked) return;

    confirmBtn.disabled = true;
    confirmBtn.textContent = "Resetting All Data...";
    errBox.classList.remove("visible");

    try {
      const res = await api("/api/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: "RESET_ALL_DATA" }),
      });

      state.auditFilter = "ALL";
      document.querySelectorAll("#audit-filter-tabs .audit-tab").forEach((x) => {
        x.classList.toggle("active", x.dataset.auditFilter === "ALL");
      });
      positionAuditSlider();
      closeResetConfirmPage();

      await Promise.all([
        loadPortfolio(),
        loadLedger(),
        loadBacktestRuns(),
        loadSwarmPresetsAndHistory(),
      ]);

      if (statusBanner) {
        statusBanner.classList.remove("err");
        statusBanner.classList.add("visible", "ok");
        statusBanner.textContent =
          `FULL RESET COMPLETE: Cash restored to ₹10,00,000.00 · ` +
          `${res.cleared_positions ?? 0} positions, ${res.cleared_trades ?? 0} trades, ` +
          `${res.cleared_runs ?? 0} run dirs cleared.`;
      }
    } catch (err) {
      errBox.classList.add("visible");
      errBox.textContent = `Reset blocked: ${err.message}`;
      confirmBtn.disabled = false;
      confirmBtn.textContent = "Reset All Data Fully";
    }
  }

  // -----------------------------------------------------------------------
  // WIRE EVENTS & BOOTSTRAP
  // -----------------------------------------------------------------------
  function bindEvents() {
    document.getElementById("mode-btn-research")?.addEventListener("click", () => switchView("research"));
    document.getElementById("mode-btn-trading")?.addEventListener("click", () => switchView("trading"));
    document.getElementById("mode-btn-assistant")?.addEventListener("click", () => switchView("assistant"));
    document.getElementById("btn-back-to-research")?.addEventListener("click", () => switchView("research"));
    const brandHome = document.getElementById("brand-home-link");
    if (brandHome) {
      const goTerminal = (e) => {
        e.preventDefault();
        closeMobileSidebar();
        switchView("research");
        switchDeckTab("live-signal");
        syncSidebarActive();
      };
      brandHome.addEventListener("click", goTerminal);
      brandHome.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          goTerminal(e);
        }
      });
    }
    window.addEventListener("resize", () => requestAnimationFrame(() => {
      positionModeSlider();
      positionPeriodSlider();
      positionAuditSlider();
    }));

    document.getElementById("btn-halt-toggle").addEventListener("click", () => toggleHalt(false));
    document.getElementById("btn-banner-resume").addEventListener("click", () => toggleHalt(true));

    const tickerEl = document.getElementById("ticker-input");
    document.getElementById("btn-load-symbol").addEventListener("click", () => {
      const val = tickerEl.value;
      if (val) selectSymbol(val);
    });
    tickerEl.addEventListener("input", () => {
      if (state.searchTimer) clearTimeout(state.searchTimer);
      const q = tickerEl.value.trim();
      state.searchTimer = setTimeout(async () => {
        try {
          const data = await api(`/api/symbols/search?q=${encodeURIComponent(q)}&limit=10`);
          renderSearchDropdown(data);
        } catch (err) {
          console.error("Symbol search error", err);
        }
      }, 150);
    });
    tickerEl.addEventListener("focus", async () => {
      if (!state.searchResults.length) {
        try {
          const data = await api(`/api/symbols/search?q=${encodeURIComponent(tickerEl.value.trim())}&limit=10&remote=false`);
          renderSearchDropdown(data);
        } catch {}
      }
    });
    tickerEl.addEventListener("keydown", (e) => {
      const dd = document.getElementById("symbol-search-dropdown");
      const items = dd ? Array.from(dd.querySelectorAll("[data-search-sym]")) : [];
      if (e.key === "ArrowDown" && items.length) {
        e.preventDefault();
        state.searchFocusIdx = (state.searchFocusIdx + 1) % items.length;
        items.forEach((el, i) => el.classList.toggle("focused", i === state.searchFocusIdx));
        items[state.searchFocusIdx]?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "ArrowUp" && items.length) {
        e.preventDefault();
        state.searchFocusIdx = (state.searchFocusIdx - 1 + items.length) % items.length;
        items.forEach((el, i) => el.classList.toggle("focused", i === state.searchFocusIdx));
        items[state.searchFocusIdx]?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Escape") {
        closeSearchDropdown();
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (state.searchFocusIdx >= 0 && items[state.searchFocusIdx]) {
          selectSymbol(items[state.searchFocusIdx].getAttribute("data-search-sym"));
        } else {
          selectSymbol(e.target.value);
        }
      }
    });
    document.addEventListener("click", (e) => {
      const box = document.getElementById("universal-search-box");
      if (box && !box.contains(e.target)) closeSearchDropdown();
    });

    document.querySelectorAll("#period-tabs .period-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        document.querySelectorAll("#period-tabs .period-tab").forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        positionPeriodSlider();
        resetSignal();
        state.period = tab.dataset.period;
        state.interval = tab.dataset.interval || "1d";
        saveUiState();
        loadMarket(state.symbol, state.period, state.interval);
        if (document.getElementById("ls-auto-sync")?.checked) {
          loadLiveSignal(false);
        }
      });
    });

    const refreshMktBtn = document.getElementById("btn-refresh-market");
    if (refreshMktBtn) {
      refreshMktBtn.addEventListener("click", async () => {
        refreshMktBtn.disabled = true;
        refreshMktBtn.style.opacity = "0.5";
        try {
          await refreshLiveTerminal(true);
        } finally {
          refreshMktBtn.disabled = false;
          refreshMktBtn.style.opacity = "";
        }
      });
    }

    document.querySelectorAll("#side-toggle .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        state.side = b.dataset.side;
        document.querySelectorAll("#side-toggle .seg-btn").forEach((x) => {
          x.classList.remove("active-buy", "active-sell");
        });
        b.classList.add(state.side === "BUY" ? "active-buy" : "active-sell");
        refreshFeePreview();
      });
    });

    document.querySelectorAll("#product-toggle .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        state.product = b.dataset.product;
        document.querySelectorAll("#product-toggle .seg-btn").forEach((x) => x.classList.remove("active-dark"));
        b.classList.add("active-dark");
        refreshFeePreview();
      });
    });

    ["order-qty", "order-price"].forEach((id) => {
      document.getElementById(id).addEventListener("input", () => refreshFeePreview());
    });
    let orderSymTimer = null;
    document.getElementById("order-symbol").addEventListener("input", (e) => {
      const sym = (e.target.value || "").trim().toUpperCase();
      document.getElementById("order-price").value = "";
      const pos = (state.portfolio?.positions || []).find(
        (x) => x.symbol === sym || x.symbol.replace(/\.NS$/, "") === sym.replace(/\.NS$/, "")
      );
      if (pos && Number(pos.ltp) > 0) {
        document.getElementById("order-price").value = Number(pos.ltp).toFixed(2);
      } else if (sym.length >= 2) {
        if (orderSymTimer) clearTimeout(orderSymTimer);
        orderSymTimer = setTimeout(async () => {
          try {
            const mkt = await api(`/api/market?symbol=${encodeURIComponent(sym)}&period=5d&interval=1d`);
            const px = mkt?.summary?.last_close;
            if (e.target.value.trim().toUpperCase() === sym && !document.getElementById("order-price").value && Number(px) > 0) {
              document.getElementById("order-price").value = Number(px).toFixed(2);
              refreshFeePreview();
            }
          } catch {}
        }, 300);
      }
      refreshFeePreview();
    });
    document.getElementById("btn-submit-order").addEventListener("click", submitPaperOrder);

    document.getElementById("btn-run-backtest").addEventListener("click", executeSandboxBacktest);
    const sizingEl = document.getElementById("bt-sizing");
    if (sizingEl) {
      sizingEl.addEventListener("change", () => {
        if (sizingEl.value === "auto") refreshBacktestSymbolEstimate();
        else syncBacktestSizingUi();
      });
      syncBacktestSizingUi();
    }
    const btCapEl = document.getElementById("bt-capital");
    if (btCapEl) btCapEl.addEventListener("input", syncBacktestSizingUi);
    const btQtyEl = document.getElementById("bt-qty");
    if (btQtyEl) {
      btQtyEl.addEventListener("input", () => {
        if ((document.getElementById("bt-sizing")?.value || "auto") === "fixed") {
          state.fixedLotQty = Math.max(1, Number(btQtyEl.value || 1));
        }
      });
    }
    const btSymEl = document.getElementById("bt-symbol");
    if (btSymEl) btSymEl.addEventListener("change", refreshBacktestSymbolEstimate);
    const btStratEl = document.getElementById("bt-strategy");
    if (btStratEl) btStratEl.addEventListener("change", updateCustomCatalogDeleteButtons);
    document.getElementById("btn-bt-delete-custom")?.addEventListener("click", () => {
      const slug = document.getElementById("bt-strategy")?.value;
      if (slug) deleteCustomCatalogItem("backtest_strategy", slug);
    });
    document.getElementById("btn-swarm-delete-custom")?.addEventListener("click", () => {
      const slug = document.getElementById("swarm-preset")?.value;
      if (slug) deleteCustomCatalogItem("swarm_preset", slug);
    });
    document.getElementById("btn-tab-trades").addEventListener("click", () => {
      document.getElementById("bt-trades-pane").style.display = "block";
      document.getElementById("bt-code-pane").style.display = "none";
      document.getElementById("btn-tab-trades").className = "btn-custom btn-custom-primary btn-custom-sm";
      document.getElementById("btn-tab-code").className = "btn-custom btn-custom-light btn-custom-sm";
    });
    document.getElementById("btn-tab-code").addEventListener("click", () => {
      document.getElementById("bt-trades-pane").style.display = "none";
      document.getElementById("bt-code-pane").style.display = "block";
      document.getElementById("btn-tab-code").className = "btn-custom btn-custom-primary btn-custom-sm";
      document.getElementById("btn-tab-trades").className = "btn-custom btn-custom-light btn-custom-sm";
    });

    document.getElementById("swarm-preset").addEventListener("change", (e) => {
      document.getElementById("audit-permission").checked = false;
      document.getElementById("audit-access").hidden = e.target.value !== "risk_audit";
      renderPipelineForPreset(e.target.value);
      updateCustomCatalogDeleteButtons();
    });
    document.getElementById("btn-run-swarm").addEventListener("click", launchSwarm);

    document.getElementById("btn-refresh-ledger").addEventListener("click", () => {
      loadPortfolio();
      loadLedger();
    });
    document.querySelectorAll("#audit-filter-tabs .audit-tab").forEach((b) => {
      b.addEventListener("click", () => {
        state.auditFilter = b.dataset.auditFilter;
        document.querySelectorAll("#audit-filter-tabs .audit-tab").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        positionAuditSlider();
        renderAuditTable();
      });
    });

    document.getElementById("sidebar-chat-new")?.addEventListener("click", () => {
      closeMobileSidebar();
      createNewAssistantChat({ focus: true });
    });
    window.addEventListener("pagehide", () => {
      if (state.assistantSessionId && !state.assistantHasMessages) {
        fetch(`/api/chat/threads/${encodeURIComponent(state.assistantSessionId)}`, {
          method: "DELETE",
          keepalive: true,
        }).catch(() => {});
      }
    });
    document.getElementById("sidebar-recent-chats")?.addEventListener("click", () => {
      const btn = document.getElementById("sidebar-recent-chats");
      const drawer = document.getElementById("sidebar-recent-drawer");
      if (!btn || !drawer) return;
      state.assistantRecentOpen = !state.assistantRecentOpen;
      drawer.hidden = !state.assistantRecentOpen;
      btn.setAttribute("aria-expanded", state.assistantRecentOpen ? "true" : "false");
    });
    document.getElementById("btn-assistant-rename")?.addEventListener("click", () => {
      if (!state.assistantSessionId) return;
      const cur = document.getElementById("assistant-thread-title")?.textContent || "";
      renameAssistantThread(state.assistantSessionId, cur);
    });
    document.getElementById("btn-assistant-delete")?.addEventListener("click", () => {
      if (state.assistantSessionId) {
        const curTitle = document.getElementById("assistant-thread-title")?.textContent || "this chat";
        openChatDeleteConfirm(state.assistantSessionId, curTitle);
      }
    });
    document.getElementById("btn-chat-delete-cancel")?.addEventListener("click", closeChatDeleteConfirm);
    document.getElementById("btn-chat-delete-close-x")?.addEventListener("click", closeChatDeleteConfirm);
    document.getElementById("chat-delete-confirm-overlay")?.addEventListener("click", (e) => {
      if (e.target && e.target.id === "chat-delete-confirm-overlay") closeChatDeleteConfirm();
    });
    document.getElementById("btn-chat-delete-confirm")?.addEventListener("click", async () => {
      const target = state.pendingDeleteThread;
      closeChatDeleteConfirm();
      if (target?.sessionId) await deleteAssistantThread(target.sessionId);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && state.pendingDeleteThread) closeChatDeleteConfirm();
    });
    const assistantForm = document.getElementById("assistant-chat-form");
    const assistantInp = document.getElementById("assistant-input");
    const resizeAssistantInput = () => {
      if (!assistantInp) return;
      assistantInp.style.height = "auto";
      assistantInp.style.height = `${Math.min(assistantInp.scrollHeight, 200)}px`;
    };
    assistantInp?.addEventListener("input", resizeAssistantInput);
    assistantInp?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        assistantForm?.requestSubmit();
      }
    });
    assistantForm?.addEventListener("submit", (e) => {
      e.preventDefault();
      const val = assistantInp?.value || "";
      if (val.trim() && !state.assistantBusy) {
        assistantInp.value = "";
        assistantInp.style.height = "auto";
        sendAssistantMessage(val);
      }
    });

    document.getElementById("btn-ask-symbol")?.addEventListener("click", () => {
      switchView("assistant");
    });
    const btnLiveSig = document.getElementById("btn-live-signal");
    if (btnLiveSig) btnLiveSig.addEventListener("click", () => loadLiveSignal(true));
    const btnApplySig = document.getElementById("btn-apply-signal-order");
    if (btnApplySig) btnApplySig.addEventListener("click", applyLiveSignalToOrderTicket);
    const benchToggle = document.getElementById("bt-benchmark-toggle");
    if (benchToggle) {
      benchToggle.addEventListener("change", () => {
        if (state.currentBtDetail) renderBacktestEquityWithBenchmark(state.currentBtDetail);
      });
    }

    document.getElementById("btn-open-reset-page")?.addEventListener("click", openResetConfirmPage);
    document.getElementById("btn-reset-cancel")?.addEventListener("click", closeResetConfirmPage);
    document.getElementById("btn-reset-close-x")?.addEventListener("click", closeResetConfirmPage);
    document.getElementById("reset-confirm-page")?.addEventListener("click", (e) => {
      if (e.target.id === "reset-confirm-page") closeResetConfirmPage();
    });
    document.getElementById("reset-ack-checkbox")?.addEventListener("change", (e) => {
      document.getElementById("btn-reset-confirm").disabled = !e.target.checked;
    });
    document.getElementById("btn-reset-confirm")?.addEventListener("click", executeFullReset);

    window.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        switchView("assistant");
      }
      if (e.key === "Escape") {
        const resetOverlay = document.getElementById("reset-confirm-page");
        if (resetOverlay && resetOverlay.classList.contains("open")) {
          closeResetConfirmPage();
        }
      }
    });
  }

  let signalRequest = 0;
  function resetSignal() {
    signalRequest++;
    state.liveSignalPending = false;
    state.lastLiveSignal = null;
    document.getElementById("btn-apply-signal-order").disabled = true;
    const analyze = document.getElementById("btn-live-signal");
    analyze.disabled = false;
    analyze.textContent = "Analyze";
    document.getElementById("ls-banner").className = "verdict-banner mb-3";
    const stamp = document.getElementById("ls-verdict-stamp");
    stamp.className = "verdict-stamp m-0";
    stamp.textContent = "—";
    for (const id of ["lab-tracking", "ls-mode-tag", "ls-grounding-tag", "ls-confidence-tag", "ls-levels", "ls-risks", "ls-meta", "ls-agents-grid"]) {
      document.getElementById(id).textContent = "";
    }
    document.getElementById("ls-rationale").textContent = "Run analysis for the selected chart.";
  }

  function renderLiveSignal(sig) {
    if (!sig) return;
    state.lastLiveSignal = sig;
    const {price} = symbolCurrencyMeta(sig.symbol || state.symbol, sig.snapshot?.fundamentals?.currency);
    const verdict = String(sig.verdict || "hold").toLowerCase();
    const pm = sig.pm || {};
    const snap = sig.snapshot || {};
    const ci = snap.chart_indicators || {};
    const dt = snap.daily_trend || {};
    const fd = snap.fundamentals || {};
    const pt = snap.portfolio || {};

    const banner = document.getElementById("ls-banner");
    const stamp = document.getElementById("ls-verdict-stamp");
    if (banner) {
      banner.classList.remove("buy", "sell", "hold");
      banner.classList.add(verdict);
    }
    if (stamp) {
      stamp.className = `verdict-stamp ${verdict}`;
      stamp.textContent = verdict.toUpperCase();
    }

    const modeTag = document.getElementById("ls-mode-tag");
    if (modeTag) {
      const isAi = sig.mode === "live_ai";
      modeTag.className = `tag ${isAi ? "green" : "amber"}`;
      modeTag.textContent = isAi ? `AI: ${sig.model || "live"}` : "QUANT FALLBACK";
    }

    const gr = sig.grounding || {};
    const gtag = document.getElementById("ls-grounding-tag");
    if (gtag) {
      const ok = Boolean(gr.verified);
      gtag.className = `tag ${ok ? "green" : "clay"}`;
      gtag.textContent = ok
        ? `grounding: verified (${gr.matched ?? 0}/${gr.total ?? 0})`
        : `grounding: ${gr.reason || "unverified"}`;
    }

    const confTag = document.getElementById("ls-confidence-tag");
    if (confTag) {
      confTag.className = `tag ${verdict === "buy" ? "green" : verdict === "sell" ? "clay" : "amber"}`;
      confTag.textContent = `Confidence: ${sig.confidence ?? 0}%`;
    }

    const ts = sig.generated_at ? new Date(sig.generated_at * 1000).toLocaleString("en-IN", {
      timeZone: "Asia/Kolkata", hour12: false,
    }) + " IST" : "time unknown";
    const interval = snap.interval || sig.interval || state.interval;
    const rsi = interval === "1d" ? ci.rsi14 ?? dt.daily_rsi14 : ci.rsi14;
    const metaEl = document.getElementById("ls-meta");
    if (metaEl) {
      const labels = [sig.symbol || state.symbol, "Last " + price(snap.last_close), interval + " RSI " + (rsi ?? "—")];
      if (interval !== "1d") labels.push("1d RSI " + (dt.daily_rsi14 ?? "—"));
      if (snap.end_date) labels.push("Last bar " + formatDateDdMmYyyy(snap.end_date));
      labels.push("Analyzed " + ts);
      metaEl.textContent = labels.join(" · ");
    }

    const lvlEl = document.getElementById("ls-levels");
    if (lvlEl) {
      lvlEl.textContent = `Entry ${price(pm.entry_price)} · Stop ${price(pm.stop_loss)} · Target ${price(pm.target_price)} · Suggested Qty ${pm.suggested_qty ?? 0}`;
    }

    const ratEl = document.getElementById("ls-rationale");
    if (ratEl) ratEl.textContent = pm.rationale || "No rationale returned.";
    const riskEl = document.getElementById("ls-risks");
    if (riskEl) riskEl.textContent = pm.risks ? `Risk Watch: ${pm.risks}` : "";

    const applyBtn = document.getElementById("btn-apply-signal-order");
    if (applyBtn) applyBtn.disabled = verdict === "hold" || !(pm.entry_price > 0);

    const kvsForRole = (role) => {
      if (role === "technical_analyst") {
        return [
          [`${interval} RSI(14)`, rsi ?? "—"],
          [`${interval} SMA20`, price(ci.sma20)],
          [`${interval} SMA50`, price(ci.sma50)],
          ["Low / High", `${price(snap.period_low)} / ${price(snap.period_high)}`],
        ];
      }
      if (role === "valuation_risk_analyst") {
        const peStr = `${fd.trailingPE ?? "--"} / ${fd.forwardPE ?? "--"}`;
        return [
          ["P/E (T / F)", peStr],
          ["Target Mean", price(fd.targetMeanPrice)],
          ["Held Weight", `${pt.held_weight_pct ?? 0}% (${pt.held_qty ?? 0} sh)`],
          ["Max Buy Cap", `${pt.max_additional_buy_qty ?? 0} sh`],
        ];
      }
      return [
        ["Entry", price(pm.entry_price)],
        ["Stop Loss", price(pm.stop_loss)],
        ["Target", price(pm.target_price)],
        ["Action Qty", `${pm.suggested_qty ?? 0} sh`],
      ];
    };

    const grid = document.getElementById("ls-agents-grid");
    if (grid) {
      grid.innerHTML = (sig.agents || [])
        .map((a) => {
          const st = String(a.stance || "hold").toLowerCase();
          const cls = st === "buy" ? "green" : st === "sell" ? "clay" : "amber";
          const kvs = kvsForRole(a.role)
            .map(([k, v]) => `<div class="ls-kv-item"><span class="ls-kv-k">${escapeHtml(k)}</span><span class="ls-kv-v">${escapeHtml(String(v))}</span></div>`)
            .join("");
          return `
            <article class="role-card">
              <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
                <strong class="role-title">${escapeHtml(a.label || a.role)}</strong>
                <span class="tag ${cls}">${escapeHtml(st.toUpperCase())} (${a.score ?? 0})</span>
              </div>
              <div class="ls-kv-grid">${kvs}</div>
              <div class="role-report">${escapeHtml(a.summary || "")}</div>
              <div class="panel-meta">model: ${escapeHtml(a.model || "quantitative")}</div>
            </article>
          `;
        })
        .join("");
    }
  }

  async function loadLiveSignal(forceRefresh = true) {
    if (state.liveSignalPending || (!forceRefresh && ["evaluation","replay"].includes(state.activeDeckTab))) return;
    const request = ++signalRequest;
    state.liveSignalPending = true;
    const btn = document.getElementById("btn-live-signal");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Analyzing...";
    }
    try {
      const sig = await api("/api/live-signal", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          symbol: state.symbol,
          period: state.period,
          interval: state.interval || "1d",
          refresh: forceRefresh,
        }),
      });
      if (request !== signalRequest) return;
      document.getElementById("lab-tracking").textContent = sig.tracking || "";
      renderLiveSignal(sig);
    } catch (err) {
      if (request !== signalRequest) return;
      console.error("Live signal error", err);
      const ratEl = document.getElementById("ls-rationale");
      if (ratEl) ratEl.textContent = `Live signal error: ${err.message}`;
    } finally {
      if (request === signalRequest) state.liveSignalPending = false;
      if (request === signalRequest && btn) {
        btn.disabled = false;
        btn.textContent = "Analyze";
      }
    }
  }

  function applyLiveSignalToOrderTicket() {
    const sig = state.lastLiveSignal;
    if (!sig || !sig.pm) return;
    const verdict = String(sig.verdict || "hold").toLowerCase();
    if (verdict !== "buy" && verdict !== "sell") return;
    state.side = verdict.toUpperCase();
    document.querySelectorAll("#side-toggle .seg-btn").forEach((x) => {
      x.classList.remove("active-buy", "active-sell");
      if (x.dataset.side === state.side) {
        x.classList.add(state.side === "BUY" ? "active-buy" : "active-sell");
      }
    });
    document.getElementById("order-symbol").value = sig.symbol || state.symbol;
    if (sig.pm.suggested_qty > 0) {
      document.getElementById("order-qty").value = sig.pm.suggested_qty;
    }
    if (sig.pm.entry_price > 0) {
      document.getElementById("order-price").value = Number(sig.pm.entry_price).toFixed(2);
    }
    switchView("trading");
    refreshFeePreview();
  }

  async function refreshLiveTerminal(forceRefresh = false) {
    await Promise.all([
      loadPortfolio(),
      loadWatchlist(forceRefresh),
      loadMarket(state.symbol, state.period, state.interval, forceRefresh),
    ]);
    if (document.getElementById("ls-auto-sync")?.checked) {
      loadLiveSignal(false);
    }
  }

  // -----------------------------------------------------------------------
  // CONVERSATIONAL STRATEGY BUILDER & ANALYST
  // -----------------------------------------------------------------------
  function syncStrategyAndPresetDropdowns(strategiesMap, presetsMap, customStrats = null, customPresets = null) {
    if (customStrats && typeof customStrats === "object") {
      state.customStrategySlugs = new Set(Object.keys(customStrats));
    }
    if (Array.isArray(customPresets)) {
      state.customPresetSlugs = new Set(customPresets);
    }

    const btSel = document.getElementById("bt-strategy");
    if (btSel && strategiesMap && typeof strategiesMap === "object") {
      const prevVal = btSel.value;
      btSel.innerHTML = Object.entries(strategiesMap)
        .map(([k, desc]) => `<option value="${escapeHtml(k)}">${escapeHtml(desc || k)}</option>`)
        .join("");
      if (prevVal && strategiesMap[prevVal]) btSel.value = prevVal;
    }

    const swSel = document.getElementById("swarm-preset");
    if (swSel && presetsMap && typeof presetsMap === "object") {
      const prevSw = swSel.value;
      Object.entries(presetsMap).forEach(([k, v]) => {
        _presetsDetail[k] = v;
      });
      swSel.innerHTML = '<option value="auto">Auto — choose by research question</option>' + Object.entries(presetsMap)
        .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(k)} — ${escapeHtml(v.description || "")}</option>`)
        .join("");
      if (prevSw && presetsMap[prevSw]) swSel.value = prevSw;
    }
    updateCustomCatalogDeleteButtons();
  }

  function updateCustomCatalogDeleteButtons() {
    const btSel = document.getElementById("bt-strategy");
    const btDelBtn = document.getElementById("btn-bt-delete-custom");
    if (btDelBtn && btSel) {
      btDelBtn.classList.toggle("d-none", !state.customStrategySlugs.has(btSel.value));
    }
    const swSel = document.getElementById("swarm-preset");
    const swDelBtn = document.getElementById("btn-swarm-delete-custom");
    if (swDelBtn && swSel) {
      swDelBtn.classList.toggle("d-none", !state.customPresetSlugs.has(swSel.value));
    }
  }

  async function deleteCustomCatalogItem(kind, slug) {
    if (!slug) return;
    try {
      await api(`/api/strategy-builder/catalog/${encodeURIComponent(kind)}/${encodeURIComponent(slug)}`, { method: "DELETE" });
      await loadAssistantCatalog();
    } catch (err) {
      console.error("Failed deleting custom item", err);
    }
  }

  function formatRelativeTime(ts) {
    const sec = Math.max(0, Math.floor(Date.now() / 1000 - Number(ts || 0)));
    if (sec < 60) return "just now";
    if (sec < 3600) return `${Math.floor(sec / 60)}m ago`;
    if (sec < 86400) return `${Math.floor(sec / 3600)}h ago`;
    return `${Math.floor(sec / 86400)}d ago`;
  }

  function renderSidebarRecentThreads(threads) {
    const list = document.getElementById("sidebar-recent-list");
    if (!list) return;
    const arr = Array.isArray(threads) ? threads : [];
    state.assistantThreads = arr;
    if (!arr.length) {
      list.innerHTML = '<div class="sidebar-recent-empty">No saved chats yet</div>';
      return;
    }
    list.innerHTML = arr
      .map((t) => {
        const active = t.session_id === state.assistantSessionId && state.activeView === "assistant";
        return `
          <div class="sidebar-recent-item ${active ? "active" : ""}" data-thread-id="${escapeHtml(t.session_id)}" title="${escapeHtml(t.title || "New Chat")}">
            <div class="sidebar-recent-main">
              <div class="sidebar-recent-title">${escapeHtml(t.title || "New Chat")}</div>
              <div class="sidebar-recent-time">${formatRelativeTime(t.updated_at)} · ${Number(t.message_count || 0)} msgs</div>
            </div>
            <div class="sidebar-recent-ops">
              <button type="button" class="sidebar-recent-op" data-thread-rename="${escapeHtml(t.session_id)}" data-thread-title="${escapeHtml(t.title || "")}" title="Rename chat">
                <i class="bi bi-pencil"></i>
              </button>
              <button type="button" class="sidebar-recent-op" data-thread-delete="${escapeHtml(t.session_id)}" data-thread-title="${escapeHtml(t.title || "New Chat")}" title="Delete chat">
                <i class="bi bi-trash"></i>
              </button>
            </div>
          </div>
        `;
      })
      .join("");

    list.querySelectorAll(".sidebar-recent-item").forEach((item) => {
      item.addEventListener("click", (e) => {
        if (e.target.closest("[data-thread-rename], [data-thread-delete]")) return;
        const sid = item.getAttribute("data-thread-id");
        if (sid) {
          closeMobileSidebar();
          loadAssistantThread(sid, true);
        }
      });
    });

    list.querySelectorAll("[data-thread-rename]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        renameAssistantThread(btn.getAttribute("data-thread-rename"), btn.getAttribute("data-thread-title") || "");
      });
    });

    list.querySelectorAll("[data-thread-delete]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        openChatDeleteConfirm(
          btn.getAttribute("data-thread-delete"),
          btn.getAttribute("data-thread-title") || "New Chat"
        );
      });
    });
  }

  const strategyLab = window.createStrategyLab(escapeHtml, sendAssistantMessage);

  const hypotheses = window.createHypotheses(escapeHtml, strategyLab, () => state.portfolio?.positions || []);
  document.getElementById("ph-ledger").onclick = () => {
    switchView("assistant");
    hypotheses.show(true);
  };

  function renderProposalHtml(msg) {
    if (msg.hypothesis) return hypotheses.card(msg.hypothesis, msg.ts);
    if (msg.lab) return strategyLab.card(msg);
    let html = "";
    const ps = msg.pending_strategy;
    if (ps && !ps.lab && ps.status === "awaiting_confirmation") {
      const rules = ps.parameters || (ps.draft && ps.draft.rules) || ps.rules || {};
      const mode = String(rules.entry_mode || "custom");
      const rsiPeriod = rules.rsi_period ?? 14;
      const rsiOp = String(rules.rsi_buy_op || "le");
      const rsiSym = rsiOp === "gt" ? ">" : rsiOp === "ge" ? "≥" : rsiOp === "lt" ? "<" : "≤";
      const rsiVal = (rsiOp === "gt" || rsiOp === "ge") ? (rules.rsi_buy_above ?? 55) : (rules.rsi_buy_below ?? 40);
      const trendMeta = mode === "keltner_breakout"
        ? `Keltner: <strong>${escapeHtml(String(rules.ema_period ?? 20))} EMA ± ${escapeHtml(String(rules.atr_mult ?? 1.5))}×ATR(${escapeHtml(String(rules.atr_period ?? 14))})</strong>`
        : mode === "volume_breakout"
          ? `Breakout: <strong>${escapeHtml(String(rules.breakout_window ?? 20))}D High</strong>`
          : rules.trend_type === "ema"
            ? `Trend: <strong>${escapeHtml(String(rules.ema_period ?? 20))}-EMA</strong>`
            : `Trend: <strong>${escapeHtml(String(rules.sma_trend ?? 50))}-DMA</strong>`;
      const slMeta = rules.stop_type === "atr"
        ? `${escapeHtml(String(rules.stop_atr_mult ?? 2.0))}×ATR(${escapeHtml(String(rules.atr_period ?? 14))})`
        : `${escapeHtml(String(rules.stop_loss_pct ?? 2.0))}%`;
      const unsupported = Array.isArray(ps.unsupported_indicators) ? ps.unsupported_indicators : [];
      const warnRow = unsupported.length
        ? `<div class="assistant-proposal-meta text-warning">Unsupported indicator(s) approximated: <strong>${escapeHtml(unsupported.join(", "))}</strong></div>`
        : "";
      html += `
        <div class="assistant-proposal-block">
          <div class="assistant-proposal-head">
            <strong>Custom Strategy Proposal: ${escapeHtml(ps.name || ps.slug)}</strong>
            <span class="tag green">${escapeHtml(ps.ast_safe ? "AST CLEAN" : "BLOCKED")} · slug: ${escapeHtml(ps.slug)}</span>
          </div>
          <div class="assistant-proposal-meta">
            Entry: <code>${escapeHtml(mode)}</code> · ${trendMeta} · RSI(${escapeHtml(String(rsiPeriod))}) ${rsiSym} <strong>${escapeHtml(String(rsiVal))}</strong> · Vol ≥ <strong>${escapeHtml(String(rules.vol_spike_mult ?? 1.2))}x</strong> · Stop-Loss: <strong>${slMeta}</strong>
          </div>
          ${warnRow}
          <div class="assistant-proposal-actions">
            <button type="button" class="btn-custom btn-custom-primary btn-custom-sm" data-confirm-action="register_strategy" data-proposal-id="${escapeHtml(ps.proposal_id || "")}">
              <i class="bi bi-plus-circle me-1"></i>Add to Backtest
            </button>
            <button type="button" class="btn-custom btn-custom-light btn-custom-sm" data-confirm-action="dismiss_proposal" data-proposal-id="${escapeHtml(ps.proposal_id || "")}">
              Dismiss
            </button>
          </div>
        </div>
      `;
    }
    const po = msg.pending_order;
    if (po && po.status === "awaiting_confirmation") {
      const feesVal = Number(po.total_fees ?? po.est_fees ?? 0);
      const netVal = Number(po.net_cash_impact ?? po.est_total ?? po.turnover ?? 0);
      html += `
        <div class="assistant-proposal-block">
          <div class="assistant-proposal-head">
            <strong>Paper Order Draft: ${escapeHtml(po.side)} ${escapeHtml(String(po.qty))} × ${escapeHtml(po.symbol)}</strong>
            <span class="tag amber">AWAITING CONFIRMATION</span>
          </div>
          <div class="assistant-proposal-meta">
            Price: ₹${Number(po.price || 0).toFixed(2)} · Product: <strong>${escapeHtml(po.product || "DELIVERY")}</strong> · Est. Fees: ₹${feesVal.toFixed(2)} · Net Cash Impact: ₹${netVal.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
          </div>
          <div class="assistant-proposal-actions">
            <button type="button" class="btn-custom btn-custom-primary btn-custom-sm" data-confirm-action="execute_order" data-proposal-id="${escapeHtml(po.proposal_id || "")}">
              <i class="bi bi-check2-circle me-1"></i>Confirm Paper Order
            </button>
            <button type="button" class="btn-custom btn-custom-light btn-custom-sm" data-confirm-action="dismiss_proposal" data-proposal-id="${escapeHtml(po.proposal_id || "")}">
              Dismiss
            </button>
          </div>
        </div>
      `;
    }
    return html;
  }

  function cancelAssistantStream() {
    if (state.assistantStreamTimer) {
      clearTimeout(state.assistantStreamTimer);
      state.assistantStreamTimer = null;
    }
  }

  function inspector(run) {
    if (!run) return "";
    const steps = run.plan?.steps || [];
    const tools = (run.tools || []).map(t => ({...t, label:t.tool, detail:t.outcome + " · " + t.ms + " ms"}));
    const events = (run.events || []).map(e => ({...e, label:e.event.replaceAll("_"," "), detail:""}));
    const timeline = [...tools,...events].sort((a,b) => a.iter-b.iter);
    const notes = run.memory || [];
    return `<details class="agent-inspector">
      <summary>Execution · ${escapeHtml(run.status)} · ${tools.length} ${tools.length === 1 ? "tool" : "tools"} · ${run.seconds}s</summary>
      <p>${escapeHtml(run.model || "No model")} · ${run.iterations} ${run.iterations === 1 ? "iteration" : "iterations"} · ${run.estimated ? "≈" : ""}${run.tokens} tokens · ${run.retries} retries
        ${run.model_status ? " · Model outcome " + escapeHtml(run.model_status) : ""}</p>
      <strong>${escapeHtml(run.plan?.intent || "direct")} · ${run.total ? run.matched + "/" + run.total + " numeric claims supported" : "No numeric claims"}</strong>
      ${steps.map(s => `<div>${s.done ? "✓" : "○"} ${escapeHtml(s.task)} · ${escapeHtml(s.tool)}</div>`).join("")}
      ${timeline.map(t => `<div class="agent-line"><span>${t.iter} · ${escapeHtml(t.label)}</span><span>${escapeHtml(t.detail)}</span></div>`).join("")}
      ${notes.length ? "<strong>Earlier research in this chat</strong>" : ""}
      ${notes.map(n => `<div>${escapeHtml(n.day)} · ${escapeHtml(n.question)}</div>`).join("")}
    </details>`;
  }

  async function showAgentProgress(id) {
    const target = document.querySelector("#assistant-pending-row span");
    if (!target) return;
    try {
      const p = await api("/api/chat/progress/" + id);
      if (!p.phase) return;
      const labels = {plan:"Planning research", iter_start:"Reviewing evidence", tool_calls:"Running tools",
        tool_result:"Checking tool results", replan:"Filling research gaps", grounding_retry:"Correcting figures",
        plan_progress:"Checking coverage", final_synthesis:"Preparing answer"};
      const total = p.steps?.length || 0;
      const done = total - (p.remaining?.length ?? total);
      target.textContent = [labels[p.phase] || "Checking evidence", total ? done + "/" + total + " steps" : "",
        p.phase === "tool_calls" ? p.tools?.join(", ") : ""].filter(Boolean).join(" · ");
    } catch { /* The final answer carries the complete report. */ }
  }

  function renderSingleAssistantMsg(m, isStreamingTarget = false) {
    if (m.role === "user") {
      return `<div class="assistant-msg user">${escapeHtml(m.content || "")}</div>`;
    }
    const pills = Array.isArray(m.tool_pills) ? m.tool_pills : [];
    const pillsHtml = pills.length
      ? `<div class="assistant-tools-row">${pills.map((p) => `<span class="assistant-tool-pill"><i class="bi bi-check2-circle"></i> ${escapeHtml(p)}</span>`).join("")}</div>`
      : "";
    const proposalHtml = renderProposalHtml(m) + inspector(m.execution);
    if (isStreamingTarget) {
      return `
        <div class="assistant-msg assistant">
          ${pillsHtml}
          <div class="assistant-msg-body is-streaming" data-stream-body="1"></div>
          ${proposalHtml ? `<div class="assistant-proposal-slot" data-stream-proposal="1" hidden>${proposalHtml}</div>` : ""}
        </div>
      `;
    }
    return `
      <div class="assistant-msg assistant">
        ${pillsHtml}
        <div class="assistant-msg-body">${formatReportHtml(m.content || "")}</div>
        ${proposalHtml}
      </div>
    `;
  }

  function streamAssistantReplyLines(list, fullText) {
    return new Promise((resolve) => {
      cancelAssistantStream();
      const bodyEl = list.querySelector('[data-stream-body="1"]');
      const propEl = list.querySelector('[data-stream-proposal="1"]');
      if (!bodyEl) {
        resolve();
        return;
      }
      const lines = String(fullText || "").split("\n");
      const total = lines.length;
      if (total <= 1 && !lines[0]) {
        bodyEl.classList.remove("is-streaming");
        if (propEl) propEl.hidden = false;
        resolve();
        return;
      }
      const stepLines = total > 45 ? Math.ceil(total / 40) : 1;
      const delayMs = total > 24 ? 32 : 48;
      let shown = 0;

      const tick = () => {
        shown = Math.min(total, shown + stepLines);
        while (shown < total && !lines[shown - 1].trim()) {
          shown += 1;
        }
        const wasNearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 90;
        bodyEl.innerHTML = formatReportHtml(lines.slice(0, shown).join("\n"));
        if (wasNearBottom) list.scrollTop = list.scrollHeight;

        if (shown >= total) {
          state.assistantStreamTimer = null;
          bodyEl.classList.remove("is-streaming");
          if (propEl) {
            propEl.hidden = false;
            if (wasNearBottom) list.scrollTop = list.scrollHeight;
          }
          resolve();
          return;
        }
        state.assistantStreamTimer = setTimeout(tick, delayMs);
      };
      tick();
    });
  }

  function setAssistantWorkspaceState(hasMessages) {
    const ws = document.getElementById("assistant-workspace");
    if (!ws) return;
    ws.classList.toggle("is-empty", !hasMessages);
    ws.classList.toggle("is-active", Boolean(hasMessages));
  }

  function renderAssistantMessages(messages, threadTitle = "New Chat", opts = {}) {
    cancelAssistantStream();
    const titleEl = document.getElementById("assistant-thread-title");
    if (titleEl) titleEl.textContent = threadTitle || "New Chat";
    const list = document.getElementById("assistant-messages");
    if (!list) return Promise.resolve();

    const arr = Array.isArray(messages) ? messages : [];
    strategyLab.sync(arr, state.assistantSessionId);
    hypotheses.sync(arr, state.assistantSessionId);
    state.assistantHasMessages = arr.length > 0;
    setAssistantWorkspaceState(state.assistantHasMessages);
    if (!arr.length) {
      list.innerHTML = "";
      return Promise.resolve();
    }

    const animateLast = Boolean(opts.animateLast) && arr[arr.length - 1]?.role === "assistant";
    list.innerHTML = arr
      .map((m, idx) => renderSingleAssistantMsg(m, animateLast && idx === arr.length - 1))
      .join("");

    list.querySelectorAll("[data-confirm-action]").forEach((btn) => {
      btn.addEventListener("click", () => {
        handleAssistantConfirm(btn.getAttribute("data-confirm-action"), btn.getAttribute("data-proposal-id") || "");
      });
    });
    list.scrollTop = list.scrollHeight;

    if (animateLast) {
      return streamAssistantReplyLines(list, arr[arr.length - 1].content || "");
    }
    return Promise.resolve();
  }

  async function loadAssistantCatalog() {
    try {
      const cat = await api("/api/strategy-builder/catalog");
      const fullPresets = {};
      Object.entries(cat.presets || {}).forEach(([k, v]) => {
        fullPresets[k] = {
          description: v.description || "",
          roles: (v.roles || []).map((rn) => (typeof rn === "string" ? { name: rn, tools: [] } : rn)),
        };
      });
      syncStrategyAndPresetDropdowns(cat.strategies, fullPresets, cat.custom_strategies, cat.custom_presets);
    } catch (err) {
      console.error("Failed loading strategy catalog", err);
    }
  }

  async function cleanupEmptyAssistantSession(excludeSid = "") {
    const sid = state.assistantSessionId;
    if (!sid || sid === excludeSid || state.assistantHasMessages) return;
    state.assistantSessionId = "";
    saveUiState();
    try {
      const res = await api(`/api/chat/threads/${encodeURIComponent(sid)}`, { method: "DELETE" });
      if (res.threads) renderSidebarRecentThreads(res.threads);
    } catch {}
  }

  async function loadAssistantThreads() {
    try {
      const res = await api("/api/chat/threads");
      const threads = res.threads || [];
      renderSidebarRecentThreads(threads);
      if (state.assistantSessionId && threads.some((t) => t.session_id === state.assistantSessionId)) {
        await loadAssistantThread(state.assistantSessionId, false);
      } else {
        state.assistantSessionId = "";
        saveUiState();
        renderAssistantMessages([], "New Chat");
      }
    } catch (err) {
      console.error("Failed loading assistant threads", err);
    }
  }

  async function createNewAssistantChat(opts = { focus: true }) {
    try {
      await cleanupEmptyAssistantSession();
      const res = await api("/api/chat/threads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol: "", period: state.period }),
      });
      state.assistantSessionId = res.session_id;
      state.assistantHasMessages = false;
      saveUiState();
      renderAssistantMessages(res.messages || [], res.title || "New Chat");
      const listRes = await api("/api/chat/threads");
      renderSidebarRecentThreads(listRes.threads || []);
      switchView("assistant", { focusInput: opts.focus !== false });
    } catch (err) {
      console.error("Failed creating chat session", err);
    }
  }

  async function loadAssistantThread(sessionId, switchToView = false) {
    if (!sessionId) return;
    try {
      if (sessionId !== state.assistantSessionId) {
        await cleanupEmptyAssistantSession(sessionId);
      }
      const data = await api(`/api/chat/threads/${encodeURIComponent(sessionId)}`);
      state.assistantSessionId = data.session_id;
      state.assistantHasMessages = (data.messages || []).length > 0;
      saveUiState();
      renderAssistantMessages(data.messages || [], data.title || "New Chat");
      renderSidebarRecentThreads(state.assistantThreads);
      if (switchToView) {
        switchView("assistant");
      } else {
        syncSidebarActive();
      }
    } catch (err) {
      console.error("Failed loading assistant thread", err);
    }
  }

  async function renameAssistantThread(sessionId, currentTitle) {
    const nextTitle = window.prompt("Rename chat session:", currentTitle || "");
    if (!sessionId || !nextTitle || !nextTitle.trim()) return;
    try {
      const res = await api(`/api/chat/threads/${encodeURIComponent(sessionId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: nextTitle.trim() }),
      });
      if (res.threads) renderSidebarRecentThreads(res.threads);
      if (sessionId === state.assistantSessionId) {
        const heading = document.getElementById("assistant-thread-title");
        if (heading) heading.textContent = res.title || nextTitle.trim();
      }
    } catch (err) {
      console.error("Failed renaming chat", err);
    }
  }

  function openChatDeleteConfirm(sessionId, title = "New Chat") {
    if (!sessionId) return;
    state.pendingDeleteThread = { sessionId, title: title || "New Chat" };
    const overlay = document.getElementById("chat-delete-confirm-overlay");
    const titleEl = document.getElementById("chat-delete-target-title");
    if (titleEl) titleEl.textContent = title || "New Chat";
    if (overlay) {
      overlay.hidden = false;
      overlay.classList.add("open");
    }
    requestAnimationFrame(() => document.getElementById("btn-chat-delete-cancel")?.focus());
  }

  function closeChatDeleteConfirm() {
    state.pendingDeleteThread = null;
    const overlay = document.getElementById("chat-delete-confirm-overlay");
    if (overlay) {
      overlay.classList.remove("open");
      overlay.hidden = true;
    }
  }

  async function deleteAssistantThread(sessionId) {
    if (!sessionId) return;
    try {
      const res = await api(`/api/chat/threads/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
      const remaining = res.threads || [];
      renderSidebarRecentThreads(remaining);
      if (sessionId === state.assistantSessionId) {
        if (remaining.length) {
          await loadAssistantThread(remaining[0].session_id, state.activeView === "assistant");
        } else {
          state.assistantSessionId = "";
          saveUiState();
          renderAssistantMessages([], "New Chat");
          syncSidebarActive();
        }
      }
    } catch (err) {
      console.error("Failed deleting chat", err);
    }
  }

  async function applyAssistantUiActions(actions) {
    if (!Array.isArray(actions)) return;
    for (const act of actions) {
      if (!act || !act.type) continue;
      if (act.type === "navigate") {
        if (act.symbol && act.symbol !== state.symbol) {
          await selectSymbol(act.symbol);
        }
        if (act.view) {
          switchView(act.view);
          if (act.view === "research" && act.deck) switchDeckTab(act.deck, { scroll: true });
        }
      } else if (act.type === "select_strategy") {
        await loadAssistantCatalog();
        const btSel = document.getElementById("bt-strategy");
        if (btSel && act.slug) btSel.value = act.slug;
      } else if (act.type === "backtest_completed" && act.run_id) {
        await loadBacktestRuns(act.run_id);
      }
    }
  }

  async function sendAssistantMessage(text, test = null) {
    const msg = (text || "").trim();
    if (!msg || state.assistantBusy) return;
    const lab = strategyLab.request(msg, test);
    const portfolioMode = !lab && hypotheses.active();
    const session = state.assistantSessionId;
    state.assistantBusy = true;
    setAssistantWorkspaceState(true);

    const sendBtn = document.getElementById("btn-assistant-send");
    const statusPill = document.getElementById("assistant-status-pill");
    const list = document.getElementById("assistant-messages");
    if (sendBtn) sendBtn.disabled = true;
    if (statusPill) {
      statusPill.className = "badge-table warning";
      statusPill.textContent = "RUNNING TOOLS";
    }

    if (list) {
      const uDiv = document.createElement("div");
      uDiv.className = "assistant-msg user";
      uDiv.textContent = msg;
      const pDiv = document.createElement("div");
      pDiv.className = "assistant-msg assistant";
      pDiv.id = "assistant-pending-row";
      pDiv.innerHTML = '<div class="assistant-thinking"><span>Inspecting tools &amp; grounding response</span><i></i><i></i><i></i></div>';
      list.appendChild(uDiv);
      list.appendChild(pDiv);
      list.scrollTop = list.scrollHeight;
    }

    const progressId = !lab && !portfolioMode && window.crypto?.randomUUID?.();
    const poll = progressId && setInterval(() => showAgentProgress(progressId), 850);
    try {
      const res = await api(lab ? "/api/chat/strategy-lab" : "/api/chat/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: state.assistantSessionId || null,
          message: msg,
          ...(lab || {portfolio_mode: portfolioMode, progress_id: progressId || null, symbol: "", period: state.period}),
        }),
      });
      if (session !== state.assistantSessionId) return;
      state.assistantSessionId = res.session_id || state.assistantSessionId;
      saveUiState();
      if (res.threads) renderSidebarRecentThreads(res.threads);
      if (statusPill) {
        const gr = res.grounding || {};
        statusPill.className = gr.verified === false ? "badge-table danger" : "badge-table success";
        statusPill.textContent = gr.total > 0 ? `${gr.verified ? "GROUNDED" : "UNVERIFIED"} (${gr.matched}/${gr.total})` : "AGENT READY";
      }
      await renderAssistantMessages(res.messages || [], res.title || "New Chat", { animateLast: true });
      await applyAssistantUiActions(res.ui_actions);
      syncSidebarActive();
    } catch (err) {
      if (session !== state.assistantSessionId) return;
      if ((lab || portfolioMode) && !test && !document.getElementById("assistant-input").value) document.getElementById("assistant-input").value = msg;
      document.getElementById("assistant-pending-row")?.remove();
      if (list) {
        const errDiv = document.createElement("div");
        errDiv.className = "assistant-msg assistant";
        errDiv.innerHTML = `<div class="assistant-msg-body text-danger">Assistant error: ${escapeHtml(err.message)}</div>`;
        list.appendChild(errDiv);
        list.scrollTop = list.scrollHeight;
      }
      if (statusPill) {
        statusPill.className = "badge-table danger";
        statusPill.textContent = "ERROR";
      }
    } finally {
      clearInterval(poll);
      state.assistantBusy = false;
      if (sendBtn) sendBtn.disabled = false;
    }
  }

  async function handleAssistantConfirm(actionType, proposalId) {
    if (!state.assistantSessionId || !actionType || state.assistantBusy) return;
    state.assistantBusy = true;
    const statusPill = document.getElementById("assistant-status-pill");
    try {
      const res = await api("/api/chat/confirm-action", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: state.assistantSessionId,
          action_type: actionType,
          proposal_id: proposalId || "",
        }),
      });
      if (res.messages) {
        const titleEl = document.getElementById("assistant-thread-title");
        renderAssistantMessages(res.messages, res.title || titleEl?.textContent || "New Chat");
      }
      if (res.threads) renderSidebarRecentThreads(res.threads);
      if (res.status === "added") {
        if (res.strategies) {
          syncStrategyAndPresetDropdowns(res.strategies, null, res.custom_strategies, null);
        } else {
          await loadAssistantCatalog();
        }
        const btSel = document.getElementById("bt-strategy");
        if (btSel && res.slug) btSel.value = res.slug;
        if (statusPill) {
          statusPill.className = "badge-table success";
          statusPill.textContent = `ADDED: ${res.slug}`;
        }
      } else if (actionType === "execute_order") {
        await Promise.all([loadPortfolio(), loadLedger()]);
        if (statusPill) {
          statusPill.className = res.status === "filled" ? "badge-table success" : "badge-table danger";
          statusPill.textContent = res.status === "filled" ? "ORDER FILLED" : "ORDER REJECTED";
        }
      }
    } catch (err) {
      console.error("Failed confirming assistant action", err);
    } finally {
      state.assistantBusy = false;
    }
  }

  async function init() {
    restoreUiState();
    initSparkShell();
    document.querySelectorAll("[data-studio]").forEach(link => {
      link.addEventListener("click", () => {
        const equity = /\.(NS|BO)$/.test(state.symbol) ? state.symbol : "RELIANCE.NS";
        link.href = "/studio?source=market&symbol=" + encodeURIComponent(equity) + "#" + link.dataset.studio;
      });
    });
    bindEvents();
    switchView(state.activeView, { force: true, skipScroll: true, focusInput: false });
    switchDeckTab(state.activeDeckTab);
    syncSidebarActive();
    positionModeSlider();
    positionPeriodSlider();
    positionAuditSlider();
    M.observeReveals(document);
    updateIstClock();
    setInterval(updateIstClock, 15000);

    deferredTerminal = state.activeView === "research" && state.activeDeckTab === "replay";
    await Promise.all([
      deferredTerminal ? Promise.resolve() : loadTerminalData(),
      loadBacktestRuns(),
      loadSwarmPresetsAndHistory(),
      loadAssistantCatalog(),
      loadAssistantThreads(),
    ]);
    loadLiveSignal(false);

    if (state.liveRefreshTimer) clearInterval(state.liveRefreshTimer);
    state.liveRefreshTimer = setInterval(() => {
      if (document.hidden || state.halted || state.activeDeckTab === "replay" || !isNseLiveSession()) return;
      refreshLiveTerminal(true).catch(() => {});
    }, 20000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
