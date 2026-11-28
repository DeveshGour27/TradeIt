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
    chatHistory: [],
    lastChatRunId: null,
    selectedRunId: null,
    selectedSwarmRunId: null,
    lastLiveSignal: null,
    liveSignalPending: false,
    portfolio: null,
    lastNetCashImpact: 0,
    haltArmed: false,
    haltArmTimer: null,
    dockCollapsed: false,
    currentBtDetail: null,
    btBenchmarkCache: {},
    activeView: "research",
    activeDeckTab: "live-signal",
    searchResults: [],
    searchFocusIdx: -1,
    searchTimer: null,
    builderSessionId: "default",
    builderDraft: null,
    builderRunId: null,
    builderBusy: false,
  };

  function newThreadId() {
    return `thread_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
  }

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
          builderSessionId: state.builderSessionId,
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
      if (saved.activeView === "trading" || saved.activeView === "research") {
        state.activeView = saved.activeView;
      }
      if (["live-signal", "backtest", "swarm", "builder"].includes(saved.activeDeckTab)) {
        state.activeDeckTab = saved.activeDeckTab;
      }
      if (saved.builderSessionId && typeof saved.builderSessionId === "string" && saved.builderSessionId !== "default") {
        state.builderSessionId = saved.builderSessionId;
      } else {
        state.builderSessionId = newThreadId();
      }
    } catch {
      state.builderSessionId = newThreadId();
    }

    // Sync DOM inputs & labels immediately before initial fetch
    const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
    const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    setVal("ticker-input", state.symbol);
    setVal("order-symbol", state.symbol);
    setVal("bt-symbol", state.symbol);
    setVal("swarm-target", state.symbol);
    setTxt("ask-sym-label", state.symbol);
    setTxt("active-sym-code", state.symbol);
    setTxt("active-sym-exchange", inferExchangeBadge(state.symbol));
    setTxt("research-active-sym-pill", `ACTIVE: ${state.symbol}`);
    setTxt("deck-sync-label", `SYNCED TO ${state.symbol}`);
    setTxt("btn-sb-test-draft", `Test on ${state.symbol}`);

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
    slider.style.transform = `translateX(${active.offsetLeft - padLeft}px)`;
  }

  function positionModeSlider() {
    positionSliderInContainer("#mode-switcher", "mode-pill-slider", ".mode-btn.active", 3);
  }

  function positionDeckSlider() {
    positionSliderInContainer("#deck-tabs", "deck-pill-slider", ".deck-tab.active", 0);
  }

  function positionPeriodSlider() {
    positionSliderInContainer("#period-tabs", "period-pill-slider", ".period-tab.active", 0);
  }

  function positionAuditSlider() {
    positionSliderInContainer("#audit-filter-tabs", "audit-pill-slider", ".audit-tab.active", 3);
  }

  function switchDeckTab(tabName, opts = {}) {
    const valid = ["live-signal", "backtest", "swarm", "builder"].includes(tabName) ? tabName : "live-signal";
    state.activeDeckTab = valid;
    document.querySelectorAll("#deck-tabs .deck-tab").forEach((b) => {
      const on = b.dataset.deck === valid;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    positionDeckSlider();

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

    if (opts.scroll) {
      document.getElementById("analytical-deck")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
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
    const target = viewName === "trading" ? "trading" : "research";
    if (state.activeView === target && !opts.force) return;
    const prev = state.activeView;
    state.activeView = target;

    const resView = document.getElementById("view-research");
    const trdView = document.getElementById("view-trading");
    const resBtn = document.getElementById("mode-btn-research");
    const trdBtn = document.getElementById("mode-btn-trading");

    if (resBtn && trdBtn) {
      resBtn.classList.toggle("active", target === "research");
      resBtn.setAttribute("aria-selected", target === "research" ? "true" : "false");
      trdBtn.classList.toggle("active", target === "trading");
      trdBtn.setAttribute("aria-selected", target === "trading" ? "true" : "false");
      positionModeSlider();
    }

    const enterClass = target === "trading" ? "enter-right" : "enter-left";
    if (resView && trdView) {
      resView.classList.remove("enter-left", "enter-right", "active");
      trdView.classList.remove("enter-left", "enter-right", "active");
      if (target === "research") {
        trdView.hidden = true;
        resView.hidden = false;
        void resView.offsetWidth;
        resView.classList.add("active", enterClass);
        M.observeReveals(resView);
        requestAnimationFrame(() => {
          positionDeckSlider();
          positionPeriodSlider();
          if (typeof M.updateNavActiveBar === "function") M.updateNavActiveBar();
        });
      } else {
        resView.hidden = true;
        trdView.hidden = false;
        void trdView.offsetWidth;
        trdView.classList.add("active", enterClass);
        M.observeReveals(trdView);
        requestAnimationFrame(positionAuditSlider);
        if (prev !== "trading") {
          loadPortfolio();
          loadLedger();
          refreshFeePreview();
        }
      }
    }
    if (!opts.skipScroll) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
    saveUiState();
  }

  async function api(url, opts) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      const text = await res.text();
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
    if (state.halted) {
      sessEl.textContent = "HALTED";
    } else {
      sessEl.textContent = open ? "NSE LIVE" : "AFTER-HOURS";
    }
  }

  function applyHaltUi(halted) {
    state.halted = Boolean(halted);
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
      const p = await api("/api/portfolio");
      state.portfolio = p;
      updateTicketHoldingContext();
      applyHaltUi(p.halted);
      M.animateValue(document.getElementById("tele-nav"), p.total_nav, { format: "inr" });
      M.animateValue(document.getElementById("tele-cash"), p.cash, { format: "inr" });
      M.animateValue(document.getElementById("tele-pnl"), p.unrealized_pnl, { format: "signed-inr" });
      M.animateValue(document.getElementById("tele-dd"), p.drawdown_pct, { format: "pct" });

      document.getElementById("tele-peak").textContent = `Peak ₹${Math.round(p.peak_nav || 0).toLocaleString("en-IN")}`;
      document.getElementById("tele-pos-val").textContent = `Pos ₹${Math.round(p.positions_value || 0).toLocaleString("en-IN")}`;
      document.getElementById("tele-pos-count").textContent = `${(p.positions || []).length} / ${p.limits?.max_total_positions || 5} pos`;
      document.getElementById("tele-kill").textContent = p.kill_switch ? "TRIPPED" : "Armed";

      // Ledger gauges
      const ddPct = Number(p.drawdown_pct || 0);
      const maxDd = Number(p.limits?.max_drawdown_pct || 15);
      const ddRatio = Math.min(100, (ddPct / maxDd) * 100);
      const ddFill = document.getElementById("g-dd-fill");
      document.getElementById("g-dd-label").textContent = `${ddPct.toFixed(2)}% / ${maxDd.toFixed(1)}%`;
      ddFill.style.width = `${ddRatio.toFixed(1)}%`;
      ddFill.className = `gauge-fill ${ddRatio > 70 ? "danger" : ddRatio > 40 ? "warn" : ""}`;

      const posCount = (p.positions || []).length;
      const maxPos = Number(p.limits?.max_total_positions || 5);
      document.getElementById("g-pos-label").textContent = `${posCount} / ${maxPos} MAX`;
      document.getElementById("g-pos-fill").style.width = `${Math.min(100, (posCount / maxPos) * 100)}%`;

      const deployedPct = p.total_nav ? Math.min(100, (p.positions_value / p.total_nav) * 100) : 0;
      document.getElementById("g-dep-label").textContent = `${deployedPct.toFixed(1)}%`;
      document.getElementById("g-dep-fill").style.width = `${deployedPct.toFixed(1)}%`;

      renderPositionsTable(p.positions || []);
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
    const pillEl = document.getElementById("ticket-pos-pill");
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
    if (pillEl) {
      pillEl.textContent = holdingQty > 0 ? `Holding: ${holdingQty} shares` : "Holding: 0 shares";
      pillEl.className = holdingQty > 0 ? "tag green" : "tag";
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
        submitBtn.className = "btn";
        submitLabel.textContent = "Trading Halted (Resume to Trade)";
        submitBtn.disabled = true;
      } else if (isBuy) {
        submitBtn.className = "btn btn-primary";
        submitLabel.textContent = `Buy ${orderQty} ${sym} · Net ₹${M.formatNumber(impact || 0, "plain")}`;
        submitBtn.disabled = false;
      } else {
        if (holdingQty <= 0) {
          const fbOk = document.getElementById("order-feedback")?.classList.contains("ok");
          submitBtn.className = "btn";
          submitLabel.textContent = fbOk
            ? `Position Closed (0 ${sym} Held)`
            : `No ${sym} Holdings to Sell`;
          submitBtn.disabled = true;
        } else if (orderQty > holdingQty) {
          submitBtn.className = "btn btn-clay";
          submitLabel.textContent = `Max Sell Allowed: ${holdingQty} ${sym} (Entered ${orderQty})`;
          submitBtn.disabled = true;
        } else {
          submitBtn.className = "btn btn-clay";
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
  async function loadWatchlist(forceRefresh = false) {
    try {
      const qs = forceRefresh ? "?refresh=true" : "";
      const data = await api(`/api/watchlist${qs}`);
      const strip = document.getElementById("watchlist-strip");
      if (!strip) return;
      strip.innerHTML = (data.watchlist || [])
        .map((w) => {
          const up = Number(w.day_change_pct) >= 0;
          const active = w.symbol === state.symbol;
          const shortSym = w.symbol.replace(/\.NS$/, "");
          const pxStr = Number(w.last_close || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
          return `
            <button type="button" class="watch-pill ${active ? "active" : ""}" data-watch-sym="${w.symbol}" title="${w.symbol} · ₹${pxStr}">
              <span>${shortSym}</span>
              <span class="watch-pill-price">₹${pxStr}</span>
              <span class="watch-pill-chg ${up ? "up" : "down"}">${up ? "+" : ""}${Number(w.day_change_pct).toFixed(2)}%</span>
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
    } catch (err) {
      console.error("Watchlist error", err);
    }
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
      ? '<button type="button" class="btn btn-sm btn-primary" id="btn-switch-hdfcbank">Load HDFCBANK.NS</button>'
      : '<button type="button" class="btn btn-sm" id="btn-dismiss-guidance">Dismiss</button>';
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
    document.getElementById("ask-sym-label").textContent = state.symbol;
    const activeBadge = document.getElementById("active-sym-code");
    if (activeBadge) activeBadge.textContent = state.symbol;
    const exchBadge = document.getElementById("active-sym-exchange");
    if (exchBadge) exchBadge.textContent = inferExchangeBadge(state.symbol);
    const pillSym = document.getElementById("research-active-sym-pill");
    if (pillSym) pillSym.textContent = `ACTIVE: ${state.symbol}`;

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

  function renderFundamentals(fund) {
    const f = fund && !fund.error ? fund : {};
    document.getElementById("fund-sector").textContent = f.sector || "--";
    document.getElementById("fund-mcap").textContent = formatInrCompact(f.marketCap);
    document.getElementById("fund-pe").textContent =
      Number.isFinite(Number(f.trailingPE)) ? Number(f.trailingPE).toFixed(2) : "--";
    document.getElementById("fund-52w").textContent =
      f.fiftyTwoWeekHigh != null && f.fiftyTwoWeekLow != null
        ? `₹${Number(f.fiftyTwoWeekHigh).toFixed(0)} / ₹${Number(f.fiftyTwoWeekLow).toFixed(0)}`
        : "--";
    document.getElementById("fund-target").textContent =
      Number.isFinite(Number(f.targetMeanPrice)) ? `₹${Number(f.targetMeanPrice).toFixed(2)}` : "--";
  }

  function symbolCurrencyMeta(sym) {
    const s = String(sym || "").toUpperCase();
    const isIn = s.endsWith(".NS") || s.endsWith(".BO") || ["^NSEI", "^NSEBANK", "^BSESN", "^CNXIT", "^INDIAVIX"].includes(s);
    return isIn ? { format: "inr", prefix: "₹", locale: "en-IN" } : { format: "usd", prefix: "$", locale: "en-US" };
  }

  async function loadMarket(symbol, period, interval = state.interval || "1d", forceRefresh = true) {
    try {
      const refreshQs = forceRefresh ? "&refresh=true" : "";
      const data = await api(
        `/api/market?symbol=${encodeURIComponent(symbol)}&period=${encodeURIComponent(period)}&interval=${encodeURIComponent(interval)}${refreshQs}&include_fundamentals=true`
      );
      state.symbol = data.symbol || symbol;
      if (data.error && (!data.bars || !data.bars.length)) {
        showGuidanceBanner(data.error);
      }
      const activeBadge = document.getElementById("active-sym-code");
      if (activeBadge) activeBadge.textContent = state.symbol;
      const exchBadge = document.getElementById("active-sym-exchange");
      if (exchBadge) exchBadge.textContent = inferExchangeBadge(state.symbol);
      const pillSym = document.getElementById("research-active-sym-pill");
      if (pillSym) pillSym.textContent = `ACTIVE: ${state.symbol}`;
      const deckSync = document.getElementById("deck-sync-label");
      if (deckSync) deckSync.textContent = `SYNCED TO ${state.symbol}`;
      const sbTestBtn = document.getElementById("btn-sb-test-draft");
      if (sbTestBtn) sbTestBtn.textContent = `Test on ${state.symbol}`;
      const tsStr = new Date().toLocaleTimeString("en-IN", {
        timeZone: "Asia/Kolkata",
        hour12: false,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      });
      document.getElementById("market-source-tag").textContent = `source: ${data.source || "--"} · ${tsStr}`;
      document.getElementById("ro-sym").textContent = state.symbol;
      document.getElementById("ask-sym-label").textContent = state.symbol;

      const s = data.summary || {};
      const cur = symbolCurrencyMeta(state.symbol);
      const heroPxEl = document.getElementById("hero-live-price");
      const heroChgEl = document.getElementById("hero-day-change");
      const heroMetaEl = document.getElementById("active-hero-meta");
      if (heroMetaEl) {
        const srcLabel = data.source === "yfinance" ? "LIVE MARKET" : String(data.source || "CACHE").toUpperCase().replace(/_/g, " ");
        heroMetaEl.textContent = `${srcLabel} · ${tsStr} IST`;
      }
      if (s.last_close != null) {
        state.lastClosePrice = Number(s.last_close);
        M.animateValue(document.getElementById("stat-close"), s.last_close, { format: cur.format });
        if (heroPxEl) M.animateValue(heroPxEl, s.last_close, { format: cur.format });
        if (heroChgEl && s.day_change != null && s.day_change_pct != null) {
          const dChg = Number(s.day_change);
          const dPct = Number(s.day_change_pct);
          const dUp = dChg >= 0;
          heroChgEl.className = `tag ${dUp ? "green" : "clay"}`;
          heroChgEl.textContent = `${dUp ? "+" : "-"}${cur.prefix}${Math.abs(dChg).toFixed(2)} (${dUp ? "+" : ""}${dPct.toFixed(2)}%) 1D`;
        }
        const orderPx = document.getElementById("order-price");
        if (orderPx && document.activeElement !== orderPx) orderPx.value = Number(s.last_close).toFixed(2);
      } else {
        state.lastClosePrice = 0;
        document.getElementById("stat-close").textContent = "--";
        if (heroPxEl) heroPxEl.textContent = "--";
        if (heroChgEl) {
          heroChgEl.className = "tag";
          heroChgEl.textContent = "-- (--%)";
        }
      }
      renderFundamentals(data.fundamentals);
      syncBacktestSizingUi();

      const retEl = document.getElementById("stat-ret");
      if (s.period_change_pct != null) {
        const up = s.period_change_pct >= 0;
        retEl.textContent = `${up ? "+" : ""}${s.period_change_pct.toFixed(2)}%`;
        retEl.style.color = up ? "var(--green-ink)" : "var(--clay-ink)";
      } else {
        retEl.textContent = "--";
      }

      document.getElementById("stat-range").textContent =
        s.period_high != null ? `₹${s.period_high} / ₹${s.period_low}` : "--";
      document.getElementById("stat-rsi").textContent = s.latest_rsi14 != null ? `${s.latest_rsi14}` : "--";

      C.renderCandleChart(document.getElementById("candle-svg"), data.bars || [], state.symbol, (bar) => {
        document.getElementById("ro-date").textContent = bar.date || "--";
        document.getElementById("ro-open").textContent = bar.open ?? "--";
        document.getElementById("ro-high").textContent = bar.high ?? "--";
        document.getElementById("ro-low").textContent = bar.low ?? "--";
        document.getElementById("ro-close").textContent = bar.close ?? "--";
        document.getElementById("ro-vol").textContent = bar.volume != null ? Number(bar.volume).toLocaleString("en-IN") : "--";
        document.getElementById("ro-sma20").textContent = bar.sma20 ?? "--";
      });

      await refreshFeePreview();
    } catch (err) {
      console.error("Market fetch error", err);
    }
  }

  async function refreshFeePreview() {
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
      const f = res.fees || {};
      const total = Math.max(0.01, Number(f.total || 0));
      state.lastNetCashImpact = Number(res.net_cash_impact || 0);

      const isBuy = state.side === "BUY";
      const turnoverEl = document.getElementById("fee-turnover");
      if (turnoverEl) turnoverEl.textContent = M.formatNumber(res.turnover, "inr");
      const totalPrevEl = document.getElementById("fee-total-preview");
      if (totalPrevEl) totalPrevEl.textContent = M.formatNumber(f.total || 0, "inr");

      document.getElementById("f-brok").textContent = M.formatNumber(f.brokerage || 0, "inr");
      document.getElementById("f-stt").textContent = M.formatNumber(f.stt || 0, "inr");
      document.getElementById("f-stamp").textContent = M.formatNumber(f.stamp_duty || 0, "inr");
      document.getElementById("f-dp").textContent = M.formatNumber(f.dp_charge || 0, "inr");
      document.getElementById("f-exch").textContent = M.formatNumber((f.exchange_charge || 0) + (f.sebi_fee || 0), "inr");
      document.getElementById("f-gst").textContent = M.formatNumber(f.gst || 0, "inr");
      document.getElementById("f-slip").textContent = M.formatNumber(f.slippage || 0, "inr");

      const impactLabel = document.getElementById("f-impact-label");
      if (impactLabel) {
        impactLabel.textContent = isBuy ? "Net Cash Impact (Debited)" : "Net Cash Added to Portfolio";
      }
      const impactEl = document.getElementById("f-impact");
      if (impactEl) {
        impactEl.textContent = `${isBuy ? "-" : "+"}₹${M.formatNumber(res.net_cash_impact || 0, "plain")}`;
        impactEl.style.color = isBuy ? "var(--clay-ink)" : "var(--green-ink)";
      }

      // Explicit Cash Flow Calculation Box
      const calcTurnover = document.getElementById("calc-turnover");
      if (calcTurnover) {
        calcTurnover.textContent = `₹${Number(res.turnover || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
      }
      const calcSlipLabel = document.getElementById("calc-slip-label");
      if (calcSlipLabel) {
        calcSlipLabel.textContent = isBuy ? "+ Slippage (5 bps):" : "- Slippage (5 bps):";
      }
      const calcSlip = document.getElementById("calc-slip");
      if (calcSlip) {
        calcSlip.textContent = `${isBuy ? "+" : "-"}₹${Number(f.slippage || 0).toFixed(2)}`;
      }
      const calcFees = document.getElementById("calc-fees");
      if (calcFees) {
        calcFees.textContent = `${isBuy ? "+" : "-"}₹${Number(f.total || 0).toFixed(2)}`;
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
      document.getElementById("fee-total-preview").textContent = "--";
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
        const netCashImpact = isSell
          ? res.qty * res.exec_price - res.total_fees
          : res.qty * res.exec_price + res.total_fees;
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
    document.getElementById("bt-run-id-tag").textContent = "run: --";
    const fb = document.getElementById("bt-feedback");
    if (fb) fb.classList.remove("visible", "ok", "err");
    ["bt-pnl", "bt-ret", "bt-sharpe", "bt-dd", "bt-win", "bt-fees"].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.textContent = "--";
      el.className = id === "bt-dd" ? "kpi-card-val neg" : "kpi-card-val";
    });
    document.getElementById("bt-equity-meta").textContent = "equity.csv";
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

  async function renderBacktestEquityWithBenchmark(detail) {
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
      if (!bars.length) {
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
        const slice = bars.slice(-equity.length);
        if (slice.length === equity.length && Number(slice[0].close) > 0) {
          const basePx = Number(slice[0].close);
          series = slice.map((b) => startEq * (Number(b.close) / basePx));
        }
      }
      C.renderEquityChart(svg, equity, series);
    } catch {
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
      document.getElementById("bt-run-id-tag").textContent = `run: ${runId}`;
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
                <td class="mono">${String(t.date || "").slice(0, 10)} <span class="tag ${side === "BUY" ? "green" : "clay"}">${side}</span></td>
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
    const orig = btn.textContent;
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
            `TIME-MACHINE COMPLETE: ${m.symbol || payload.symbol} (${m.period || payload.period} · ${m.strategy || payload.strategy}) ` +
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
      btn.textContent = orig;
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
    const gtag = document.getElementById("swarm-grounding-tag");
    if (gtag) {
      gtag.className = "tag";
      gtag.textContent = "grounding: --";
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
          <span>${idx + 1}. ${r.name}</span>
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
    let tableIndex = 0;

    const styleInline = (rawLine) => {
      let html = formatInlineMarkdown(rawLine);
      html = html.replace(
        /\b(HOLD|BUY|SELL)\b/g,
        (match) => `<span class="verdict-inline ${match.toLowerCase()}">${match}</span>`
      );
      return html;
    };

    for (const raw of lines) {
      const trimmed = raw.trim();
      if (!trimmed) {
        tableIndex = 0;
        continue;
      }
      if (/^\|[\s:-]+\|$/.test(trimmed) || /^\|(?:\s*[-:]+\s*\|)+$/.test(trimmed)) {
        continue;
      }
      if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
        const cells = trimmed
          .slice(1, -1)
          .split("|")
          .map((c) => styleInline(c.trim()));
        const cls = tableIndex === 0 ? "report-table-row is-head" : "report-table-row";
        tableIndex += 1;
        blocks.push(`<div class="${cls}">${cells.map((c) => `<span>${c}</span>`).join("")}</div>`);
        continue;
      }
      tableIndex = 0;
      if (/^#{1,4}\s+/.test(trimmed)) {
        blocks.push(`<div class="report-heading">${styleInline(trimmed.replace(/^#{1,4}\s+/, ""))}</div>`);
        continue;
      }
      if (/^[-*]\s+/.test(trimmed)) {
        blocks.push(`<div class="report-bullet">${styleInline(trimmed.replace(/^[-*]\s+/, ""))}</div>`);
        continue;
      }
      blocks.push(`<div class="report-line">${styleInline(trimmed)}</div>`);
    }
    return blocks.join("");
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
      `PM SYNTHESIS · ${m.preset || "committee"} · ${m.target || "--"} (${run.run_id})`;
    const rawReport = (run.answer_md || m.pm_report || "No PM report generated.").trim();
    const cleanedReport = rawReport.replace(/^\*{0,2}recommendation\*{0,2}\s*[:=-]\s*\*{0,2}(?:buy|sell|hold)\b[^\n]*\n*/i, "").trim();
    document.getElementById("verdict-summary").innerHTML = formatReportHtml(cleanedReport || rawReport);

    const metricsStrip = document.getElementById("verdict-metrics-strip");
    if (metricsStrip) {
      const pills = [];
      const posMatch = rawReport.match(/position\s*size[^₹\n]*(₹\s*[\d,]+(?:\.\d+)?)/i);
      if (posMatch) pills.push(`<span class="verdict-metric-pill">Position: <strong>${escapeHtml(posMatch[1].replace(/\s+/g, ""))}</strong></span>`);
      const retMatch = rawReport.match(/expected\s*return[^%\n]*([+-]?\d+(?:\.\d+)?%)/i);
      if (retMatch) pills.push(`<span class="verdict-metric-pill">Exp Return: <strong>${escapeHtml(retMatch[1])}</strong></span>`);
      if (gr && gr.total !== undefined) {
        pills.push(`<span class="verdict-metric-pill">Grounding: <strong>${gr.matched ?? 0}/${gr.total ?? 0}</strong></span>`);
      }
      metricsStrip.innerHTML = pills.join("");
    }

    const verified = Boolean(gr.verified);
    const noArtifacts = gr.reason === "no_artifacts" || !run.grounding_report;
    const badge = document.getElementById("verdict-grounding-badge");
    const gtag = document.getElementById("swarm-grounding-tag");
    if (verified) {
      badge.className = "tag green";
      badge.textContent = "GROUNDING VERIFIED";
      gtag.className = "tag green";
      gtag.textContent = `grounding: verified (${gr.matched ?? 0}/${gr.total ?? 0})`;
      document.getElementById("verdict-grounding-reason").textContent = gr.reason || "verified against artifacts";
    } else if (noArtifacts) {
      badge.className = "tag amber";
      badge.textContent = "NO TOOL ARTIFACTS";
      gtag.className = "tag amber";
      gtag.textContent = "grounding: no_artifacts";
      document.getElementById("verdict-grounding-reason").textContent =
        "No tool metrics recorded (mock/un-tooled run) — convene live committee with API keys to ground numbers.";
    } else {
      badge.className = "tag clay";
      badge.textContent = "FAIL-CLOSED UNVERIFIED";
      gtag.className = "tag clay";
      gtag.textContent = "grounding: mismatch";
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
        return `
          <article class="role-card">
            <div style="display:flex; justify-content:space-between; align-items:center;">
              <strong class="role-title">${escapeHtml(rn)}</strong>
              <span class="tag">${iters} iter · ${tokens} tok</span>
            </div>
            <div class="role-report">${formatReportHtml(cp.content || "No checkpoint output recorded.")}</div>
          </article>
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
        body: JSON.stringify({ preset, target, market: "IN" }),
      });
      state.selectedSwarmRunId = null;
      state.swarmRunning = true;
      pollSwarmStatus(preset, btn);
    } catch (err) {
      console.error("Swarm launch error", err);
      btn.disabled = false;
      btn.textContent = "Convene Swarm Committee";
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
          btn.textContent = "Convene Swarm Committee";
          state.selectedSwarmRunId = null;
          await loadSwarmPresetsAndHistory();
        }
      } catch {
        clearInterval(state.swarmPollTimer);
        btn.disabled = false;
        btn.textContent = "Convene Swarm Committee";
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
  // INTERACTIVE REACT COMMAND DOCK & RESEARCH SHEET
  // -----------------------------------------------------------------------
  function setSheetOpen(open) {
    const sheet = document.getElementById("react-sheet");
    if (!sheet) return;
    sheet.classList.toggle("open", open);
    sheet.setAttribute("aria-hidden", open ? "false" : "true");
  }

  function formatInlineMarkdown(text) {
    let safe = escapeHtml(text);
    safe = safe.replace(/`([^`]+)`/g, '<code class="mono" style="background:var(--bg-code);padding:1px 4px;border-radius:2px;">$1</code>');
    safe = safe.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    return safe;
  }

  function appendChatMessage(role, text, metaRight = "", isPending = false) {
    const list = document.getElementById("react-messages");
    if (!list) return null;
    const div = document.createElement("div");
    div.className = `react-msg ${role}`;
    if (isPending) {
      div.innerHTML = `
        <div class="react-msg-role">
          <span>REACT AGENTLOOP</span>
          <span>EXECUTING</span>
        </div>
        <div class="react-thinking">
          <span>Dispatching tools &amp; grounding check</span>
          <i></i><i></i><i></i>
        </div>
      `;
    } else {
      div.innerHTML = `
        <div class="react-msg-role">
          <span>${role === "user" ? "QUANT ANALYST" : "REACT AGENTLOOP"}</span>
          <span>${escapeHtml(metaRight)}</span>
        </div>
        <div style="white-space:pre-wrap;">${formatInlineMarkdown(text)}</div>
      `;
    }
    list.appendChild(div);
    list.scrollTop = list.scrollHeight;
    return div;
  }

  function renderTraceSteps(trace) {
    const col = document.getElementById("react-trace-col");
    if (!col) return;
    if (!trace || !trace.length) {
      col.innerHTML = '<div class="panel-meta">EXECUTION TRACE</div><div class="trace-step"><strong>No tool calls emitted</strong><span>Direct synthesis response.</span></div>';
      return;
    }
    col.innerHTML =
      '<div class="panel-meta">EXECUTION TRACE (trace.jsonl)</div>' +
      trace
        .map((step) => {
          const ev = step.event || step.msg_type || "step";
          const detail = step.tools
            ? `tools: ${step.tools.join(", ")}`
            : step.tool
            ? `blocked: ${step.tool}`
            : step.reason
            ? step.reason
            : step.verified !== undefined
            ? `verified: ${step.verified}`
            : step.final_content_len
            ? `chars: ${step.final_content_len}`
            : "";
          return `
            <div class="trace-step">
              <div style="display:flex; justify-content:space-between;">
                <strong>iter ${step.iter ?? "-"} · ${escapeHtml(ev)}</strong>
                <span style="color:var(--ink-muted);">${escapeHtml(step.model || "")}</span>
              </div>
              <span style="color:var(--ink-secondary);">${escapeHtml(detail)}</span>
            </div>
          `;
        })
        .join("");
  }

  async function runReactQuery(promptText) {
    const msg = (promptText || "").trim();
    if (!msg) return;
    setSheetOpen(true);
    appendChatMessage("user", msg, new Date().toLocaleTimeString("en-IN", { hour12: false }));
    const pendingEl = appendChatMessage("assistant", "", "", true);

    const input = document.getElementById("react-input");
    const sendBtn = document.getElementById("btn-send-react");
    const pill = document.getElementById("chat-grounding-pill");
    input.value = "";
    sendBtn.disabled = true;
    sendBtn.textContent = "Running...";
    pill.className = "tag amber";
    pill.textContent = "loop active";

    try {
      const res = await api("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: msg,
          history: state.chatHistory.slice(-6),
        }),
      });
      if (pendingEl && pendingEl.parentNode) pendingEl.parentNode.removeChild(pendingEl);

      state.chatHistory.push({ role: "user", content: msg });
      state.chatHistory.push({ role: "assistant", content: res.content || "" });

      const tok = Number(res.llm_usage?.total_tokens ?? 0);
      document.getElementById("chat-usage-meta").textContent = `${tok} / 6000 tok · ${res.iterations || 1} iter`;
      const fill = document.getElementById("ctx-meter-fill");
      if (fill) fill.style.width = `${Math.min(100, (tok / 6000) * 100)}%`;

      const gr = res.grounding || {};
      if (res.status === "halted") {
        pill.className = "tag clay";
        pill.textContent = "halted";
      } else if (gr.reason === "no_artifacts" || gr.reason === "no_run_dir") {
        pill.className = "tag";
        pill.textContent = "no numeric artifacts";
      } else if (gr.verified) {
        pill.className = "tag green";
        pill.textContent = "grounding verified";
      } else {
        pill.className = "tag clay";
        pill.textContent = "unverified";
      }

      appendChatMessage("assistant", res.content || "(empty response)", `${res.iterations || 1} iter · ${tok} tok`);
      renderTraceSteps(res.trace || []);

      const jumpBtn = document.getElementById("btn-jump-run");
      if (res.run_dir) {
        const rid = String(res.run_dir).split(/[\\/]/).pop();
        state.lastChatRunId = rid;
        jumpBtn.style.display = "inline-flex";
      } else {
        jumpBtn.style.display = "none";
      }

      await Promise.all([loadPortfolio(), loadLedger()]);
    } catch (err) {
      if (pendingEl && pendingEl.parentNode) pendingEl.parentNode.removeChild(pendingEl);
      pill.className = "tag clay";
      pill.textContent = "error";
      appendChatMessage("assistant", `Execution failed: ${err.message}`, "error");
    } finally {
      sendBtn.disabled = false;
      sendBtn.textContent = "Run Loop";
    }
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
    setResetModalOpen(true);

    try {
      const summary = await api("/api/reset/summary");
      document.getElementById("reset-impact-positions").textContent = `${summary.open_positions ?? 0} active`;
      document.getElementById("reset-impact-trades").textContent = `${summary.trade_count ?? 0} fills`;
      document.getElementById("reset-impact-runs").textContent = `${summary.saved_runs ?? 0} dirs`;
    } catch {
      document.getElementById("reset-impact-positions").textContent = "--";
      document.getElementById("reset-impact-trades").textContent = "--";
      document.getElementById("reset-impact-runs").textContent = "--";
    }
  }

  function closeResetConfirmPage() {
    const ack = document.getElementById("reset-ack-checkbox");
    const confirmBtn = document.getElementById("btn-reset-confirm");
    if (ack) ack.checked = false;
    if (confirmBtn) confirmBtn.disabled = true;
    setResetModalOpen(false);
  }

  function resetReactSheet(notice = "Thread cleared. Ready for next ReAct query.") {
    state.chatHistory = [];
    state.lastChatRunId = null;
    document.getElementById("btn-jump-run").style.display = "none";
    document.getElementById("chat-usage-meta").textContent = "0 / 6000 tok";
    const fill = document.getElementById("ctx-meter-fill");
    if (fill) fill.style.width = "0%";
    document.getElementById("chat-grounding-pill").className = "tag";
    document.getElementById("chat-grounding-pill").textContent = "idle";
    document.getElementById("react-messages").innerHTML = "";
    appendChatMessage("assistant", notice, "READY");
    document.getElementById("react-trace-col").innerHTML =
      '<div class="panel-meta">EXECUTION TRACE (trace.jsonl)</div><div class="trace-step"><strong>Waiting for command</strong><span style="color:var(--ink-muted);">Pre-loaded: market_data, backtest, paper_trade, paper_audit_log, stock_fundamentals</span></div>';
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
      document.querySelectorAll("#audit-filter-tabs button").forEach((x) => {
        x.classList.toggle("btn-ink", x.dataset.auditFilter === "ALL");
      });
      resetReactSheet("Workstation data was reset. Ready for fresh research & paper trades.");
      setSheetOpen(false);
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
    document.getElementById("btn-back-to-research")?.addEventListener("click", () => switchView("research"));
    document.getElementById("brand-home-link")?.addEventListener("click", (e) => {
      e.preventDefault();
      switchView("research");
    });
    window.addEventListener("resize", () => requestAnimationFrame(() => {
      positionModeSlider();
      positionDeckSlider();
      positionPeriodSlider();
      positionAuditSlider();
    }));

    document.querySelectorAll("#deck-tabs .deck-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchDeckTab(btn.dataset.deck));
    });

    document.querySelectorAll("#top-nav .nav-link").forEach((link) => {
      link.addEventListener("click", (e) => {
        e.preventDefault();
        const sec = link.dataset.section;
        if (sec === "backtest") {
          switchDeckTab("backtest", { scroll: true });
        } else if (sec === "swarm") {
          switchDeckTab("swarm", { scroll: true });
        } else if (sec === "builder") {
          switchDeckTab("builder", { scroll: true });
        } else {
          document.getElementById("terminal")?.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      });
    });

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
        refreshMktBtn.textContent = "Syncing...";
        try {
          await refreshLiveTerminal(true);
        } finally {
          refreshMktBtn.disabled = false;
          refreshMktBtn.textContent = "Refresh";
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
            if (px && Number(px) > 0) {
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

    document.querySelectorAll("#bt-quick-presets [data-bt-strategy]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        document.getElementById("bt-strategy").value = btn.dataset.btStrategy;
        document.getElementById("bt-symbol").value = btn.dataset.btSymbol;
        document.getElementById("bt-period").value = btn.dataset.btPeriod || "1y";
        const sEl = document.getElementById("bt-sizing");
        if (sEl) sEl.value = "auto";
        await refreshBacktestSymbolEstimate();
        executeSandboxBacktest();
      });
    });
    document.getElementById("btn-tab-trades").addEventListener("click", () => {
      document.getElementById("bt-trades-pane").style.display = "block";
      document.getElementById("bt-code-pane").style.display = "none";
    });
    document.getElementById("btn-tab-code").addEventListener("click", () => {
      document.getElementById("bt-trades-pane").style.display = "none";
      document.getElementById("bt-code-pane").style.display = "block";
    });

    document.getElementById("swarm-preset").addEventListener("change", (e) => {
      renderPipelineForPreset(e.target.value);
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

    document.getElementById("sb-chat-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = document.getElementById("sb-input");
      const val = inp?.value || "";
      if (val.trim()) {
        inp.value = "";
        sendBuilderMessage(val);
      }
    });
    document.querySelectorAll("#sb-quick-chips [data-sb-prompt]").forEach((btn) => {
      btn.addEventListener("click", () => {
        sendBuilderMessage(btn.getAttribute("data-sb-prompt") || "");
      });
    });
    document.getElementById("btn-sb-reset")?.addEventListener("click", resetBuilderThread);
    document.getElementById("btn-sb-test-draft")?.addEventListener("click", testBuilderDraft);
    document.getElementById("btn-sb-save-draft")?.addEventListener("click", saveBuilderDraft);
    document.getElementById("btn-sb-tab-rules")?.addEventListener("click", () => {
      document.getElementById("btn-sb-tab-rules")?.classList.add("btn-ink");
      document.getElementById("btn-sb-tab-code")?.classList.remove("btn-ink");
      document.getElementById("sb-rules-view").style.display = "flex";
      document.getElementById("sb-code-view").style.display = "none";
    });
    document.getElementById("btn-sb-tab-code")?.addEventListener("click", () => {
      document.getElementById("btn-sb-tab-code")?.classList.add("btn-ink");
      document.getElementById("btn-sb-tab-rules")?.classList.remove("btn-ink");
      document.getElementById("sb-rules-view").style.display = "none";
      document.getElementById("sb-code-view").style.display = "block";
    });

    document.getElementById("btn-ask-symbol").addEventListener("click", () => {
      setDockCollapsed(false);
      runReactQuery(`Analyze ${state.symbol} technicals, fundamentals, and key risks.`);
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
    const collapseDockBtn = document.getElementById("btn-collapse-dock");
    if (collapseDockBtn) collapseDockBtn.addEventListener("click", () => setDockCollapsed(true));
    const expandDockBtn = document.getElementById("btn-expand-dock");
    if (expandDockBtn) {
      expandDockBtn.addEventListener("click", () => {
        setDockCollapsed(false);
        document.getElementById("react-input")?.focus();
      });
    }
    document.getElementById("react-command-form").addEventListener("submit", (e) => {
      e.preventDefault();
      runReactQuery(document.getElementById("react-input").value);
    });
    document.querySelectorAll(".prompt-chip").forEach((chip) => {
      chip.addEventListener("click", () => runReactQuery(chip.dataset.prompt));
    });
    document.getElementById("btn-toggle-sheet").addEventListener("click", () => {
      const sheet = document.getElementById("react-sheet");
      setSheetOpen(!sheet.classList.contains("open"));
    });
    document.getElementById("btn-close-sheet").addEventListener("click", () => setSheetOpen(false));
    document.getElementById("btn-clear-sheet").addEventListener("click", () => {
      resetReactSheet("Thread cleared. Ready for next ReAct query.");
    });

    document.getElementById("btn-open-reset-page").addEventListener("click", openResetConfirmPage);
    document.getElementById("btn-reset-cancel").addEventListener("click", closeResetConfirmPage);
    document.getElementById("btn-reset-close-x").addEventListener("click", closeResetConfirmPage);
    document.getElementById("reset-confirm-page").addEventListener("click", (e) => {
      if (e.target.id === "reset-confirm-page") closeResetConfirmPage();
    });
    document.getElementById("reset-ack-checkbox").addEventListener("change", (e) => {
      document.getElementById("btn-reset-confirm").disabled = !e.target.checked;
    });
    document.getElementById("btn-reset-confirm").addEventListener("click", executeFullReset);
    document.getElementById("btn-jump-run").addEventListener("click", async () => {
      if (!state.lastChatRunId) return;
      setSheetOpen(false);
      await loadBacktestRuns(state.lastChatRunId);
      document.getElementById("backtest").scrollIntoView({ behavior: "smooth" });
    });

    window.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setDockCollapsed(false);
        document.getElementById("react-input").focus();
      }
      if (e.key === "Escape") {
        const resetOverlay = document.getElementById("reset-confirm-page");
        if (resetOverlay && resetOverlay.classList.contains("open")) {
          closeResetConfirmPage();
        } else {
          setSheetOpen(false);
        }
      }
    });
  }

  function setDockCollapsed(collapsed) {
    state.dockCollapsed = Boolean(collapsed);
    const wrap = document.querySelector(".react-dock-wrap");
    if (wrap) wrap.classList.toggle("collapsed", state.dockCollapsed);
  }

  function renderLiveSignal(sig) {
    if (!sig) return;
    state.lastLiveSignal = sig;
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

    const ts = new Date().toLocaleTimeString("en-IN", {
      timeZone: "Asia/Kolkata", hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
    const tfLabel = snap.is_intraday ? `${sig.interval || "5m"} RSI ${ci.rsi14 ?? "--"} · 1D RSI ${dt.daily_rsi14 ?? "--"}` : `1D RSI ${dt.daily_rsi14 ?? snap.rsi14 ?? "--"}`;
    const metaEl = document.getElementById("ls-meta");
    if (metaEl) {
      metaEl.textContent = `${sig.symbol || state.symbol} · ${String(sig.period || state.period).toUpperCase()} (${sig.interval || state.interval}) · Last ₹${snap.last_close ?? "--"} · ${tfLabel} · IST ${ts}`;
    }

    const lvlEl = document.getElementById("ls-levels");
    if (lvlEl) {
      lvlEl.textContent = `Entry ₹${pm.entry_price ?? "--"} · Stop ₹${pm.stop_loss ?? "--"} · Target ₹${pm.target_price ?? "--"} · Suggested Qty ${pm.suggested_qty ?? 0}`;
    }

    const ratEl = document.getElementById("ls-rationale");
    if (ratEl) ratEl.textContent = pm.rationale || "No rationale returned.";
    const riskEl = document.getElementById("ls-risks");
    if (riskEl) riskEl.textContent = pm.risks ? `Risk Watch: ${pm.risks}` : "";

    const applyBtn = document.getElementById("btn-apply-signal-order");
    if (applyBtn) applyBtn.disabled = verdict === "hold" || !(pm.entry_price > 0);

    const kvsForRole = (role) => {
      if (role === "technical_analyst") {
        const iv = sig.interval || "5m";
        return [
          [`${iv} RSI(14)`, ci.rsi14 ?? "--"],
          ["1D RSI(14)", dt.daily_rsi14 ?? "--"],
          [`${iv} SMA20`, ci.sma20 != null ? `₹${ci.sma20}` : "--"],
          ["Supp / Res", `₹${snap.period_low ?? "--"} / ₹${snap.period_high ?? "--"}`],
        ];
      }
      if (role === "valuation_risk_analyst") {
        const peStr = `${fd.trailingPE ?? "--"} / ${fd.forwardPE ?? "--"}`;
        return [
          ["P/E (T / F)", peStr],
          ["Target Mean", fd.targetMeanPrice != null ? `₹${fd.targetMeanPrice}` : "--"],
          ["Held Weight", `${pt.held_weight_pct ?? 0}% (${pt.held_qty ?? 0} sh)`],
          ["Max Buy Cap", `${pt.max_additional_buy_qty ?? 0} sh`],
        ];
      }
      return [
        ["Entry", pm.entry_price != null ? `₹${pm.entry_price}` : "--"],
        ["Stop Loss", pm.stop_loss != null ? `₹${pm.stop_loss}` : "--"],
        ["Target", pm.target_price != null ? `₹${pm.target_price}` : "--"],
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
              <div class="role-report" style="max-height:110px;">${escapeHtml(a.summary || "")}</div>
              <div class="panel-meta">model: ${escapeHtml(a.model || "quantitative")}</div>
            </article>
          `;
        })
        .join("");
    }
  }

  async function loadLiveSignal(forceRefresh = true) {
    if (state.liveSignalPending) return;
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
      renderLiveSignal(sig);
    } catch (err) {
      console.error("Live signal error", err);
      const ratEl = document.getElementById("ls-rationale");
      if (ratEl) ratEl.textContent = `Live signal error: ${err.message}`;
    } finally {
      state.liveSignalPending = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Analyze Live Signal";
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
      loadWatchlist(forceRefresh),
      loadMarket(state.symbol, state.period, state.interval, forceRefresh),
      loadPortfolio(),
    ]);
    if (document.getElementById("ls-auto-sync")?.checked) {
      loadLiveSignal(false);
    }
  }

  // -----------------------------------------------------------------------
  // CONVERSATIONAL STRATEGY BUILDER & ANALYST
  // -----------------------------------------------------------------------
  function syncStrategyAndPresetDropdowns(strategiesMap, presetsMap) {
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
      swSel.innerHTML = Object.entries(presetsMap)
        .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(k)} — ${escapeHtml(v.description || "")}</option>`)
        .join("");
      if (prevSw && presetsMap[prevSw]) swSel.value = prevSw;
    }
  }

  function renderBuilderThreads(threads) {
    const strip = document.getElementById("sb-threads-strip");
    if (!strip) return;
    const arr = Array.isArray(threads) ? threads : [];
    if (!arr.length) {
      strip.innerHTML = '<span class="panel-meta" style="color:var(--ink-muted);">Current thread auto-saves on first message.</span>';
      return;
    }
    strip.innerHTML = arr
      .map((t) => {
        const active = t.session_id === state.builderSessionId;
        const cnt = Number(t.message_count || 0);
        return `
          <div class="sb-thread-pill ${active ? "active" : ""}" data-sb-thread="${escapeHtml(t.session_id)}" title="${escapeHtml(t.title || t.session_id)} (${cnt} msgs)">
            <span>${escapeHtml(t.title || t.session_id)}</span>
            <span style="color:var(--ink-muted); font-size:0.65rem;">(${cnt})</span>
            <button type="button" class="sb-thread-del" data-sb-del-thread="${escapeHtml(t.session_id)}" title="Delete thread">×</button>
          </div>
        `;
      })
      .join("");

    strip.querySelectorAll("[data-sb-thread]").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-sb-del-thread]")) return;
        const sid = el.getAttribute("data-sb-thread");
        if (sid) switchBuilderThread(sid);
      });
    });

    strip.querySelectorAll("[data-sb-del-thread]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const sid = btn.getAttribute("data-sb-del-thread");
        if (!sid) return;
        try {
          const res = await api(`/api/strategy-builder/threads/${encodeURIComponent(sid)}`, { method: "DELETE" });
          const remaining = res.threads || [];
          renderBuilderThreads(remaining);
          if (sid === state.builderSessionId) {
            if (remaining.length) await switchBuilderThread(remaining[0].session_id);
            else startNewBuilderThread();
          }
        } catch (err) {
          console.error("Failed deleting thread", err);
        }
      });
    });
  }

  async function switchBuilderThread(sessionId) {
    if (!sessionId) return;
    try {
      const data = await api(`/api/strategy-builder/threads/${encodeURIComponent(sessionId)}`);
      state.builderSessionId = data.session_id;
      state.builderDraft = data.draft || null;
      state.builderRunId = data.last_run_id || null;
      saveUiState();

      const list = document.getElementById("sb-messages");
      if (list) {
        list.innerHTML = "";
        const msgs = data.messages || [];
        if (!msgs.length) {
          list.innerHTML = `
            <div class="sb-msg assistant">
              <div class="sb-msg-head"><span class="tag green">AI ARCHITECT</span><span class="panel-meta">READY</span></div>
              <div class="sb-msg-body">Restored empty thread. Send a message to start designing rules or committees.</div>
            </div>
          `;
        } else {
          msgs.forEach((m) => {
            if (m.role === "user") {
              appendBuilderMessage("user", m.content || "");
            } else {
              appendBuilderMessage("assistant", m.content || "", {
                isDeterministic: m.intent === "run_test" || m.intent === "analyze",
                grounding: m.grounding,
                runId: m.run_id,
              });
            }
          });
        }
      }
      renderBuilderDraft(data.draft || null);
      renderBuilderSteps(data.steps || []);
      document.getElementById("sb-save-feedback")?.classList.remove("visible");

      const listRes = await api("/api/strategy-builder/threads");
      renderBuilderThreads(listRes.threads || []);
    } catch (err) {
      console.error("Failed switching thread", err);
    }
  }

  function startNewBuilderThread() {
    state.builderSessionId = newThreadId();
    state.builderDraft = null;
    state.builderRunId = null;
    saveUiState();
    renderBuilderDraft(null);
    renderBuilderSteps([]);
    const list = document.getElementById("sb-messages");
    if (list) {
      list.innerHTML = `
        <div class="sb-msg assistant">
          <div class="sb-msg-head"><span class="tag green">AI ARCHITECT</span><span class="panel-meta">NEW THREAD</span></div>
          <div class="sb-msg-body">Started a fresh Strategy Builder thread (previous threads remain saved above). Describe a rule-based strategy or Bull/Bear committee to begin.</div>
        </div>
      `;
    }
    document.getElementById("sb-save-feedback")?.classList.remove("visible");
    api("/api/strategy-builder/threads")
      .then((res) => renderBuilderThreads(res.threads || []))
      .catch(() => {});
  }

  async function loadBuilderCatalog() {
    try {
      const [cat, thRes] = await Promise.all([
        api("/api/strategy-builder/catalog"),
        api("/api/strategy-builder/threads"),
      ]);
      const fullPresets = {};
      Object.entries(cat.presets || {}).forEach(([k, v]) => {
        fullPresets[k] = {
          description: v.description || "",
          roles: (v.roles || []).map((rn) =>
            typeof rn === "string" ? { name: rn, tools: [] } : rn
          ),
        };
      });
      syncStrategyAndPresetDropdowns(cat.strategies, fullPresets);
      const threads = thRes.threads || [];
      renderBuilderThreads(threads);
      // Automatically revisit saved thread context if active sessionId is stored in SQLite
      const match = threads.find((t) => t.session_id === state.builderSessionId);
      if (match) {
        await switchBuilderThread(match.session_id);
      } else if (!threads.some((t) => t.session_id === state.builderSessionId) && threads.length && !state.builderDraft) {
        // Keep fresh thread if user didn't pick one, or let pills sit ready above
      }
    } catch (err) {
      console.error("Failed loading builder catalog", err);
    }
  }

  function renderBuilderSteps(steps) {
    const list = document.getElementById("sb-steps-list");
    const cnt = document.getElementById("sb-steps-count");
    if (!list) return;
    const arr = Array.isArray(steps) ? steps : [];
    if (cnt) cnt.textContent = `${arr.length} step${arr.length === 1 ? "" : "s"}`;
    if (!arr.length) {
      list.innerHTML = '<span class="panel-meta" style="color:var(--ink-muted);">Waiting for prompt...</span>';
      return;
    }
    list.innerHTML = arr
      .map((s) => `<span class="sb-step-pill ${s.status === "done" ? "done" : ""}"><strong>${escapeHtml(s.step)}</strong> · ${escapeHtml(s.detail || "")}</span>`)
      .join("");
  }

  function renderBuilderDraft(draft) {
    state.builderDraft = draft || null;
    const slugEl = document.getElementById("sb-draft-slug");
    const kindEl = document.getElementById("sb-draft-kind");
    const astEl = document.getElementById("sb-ast-tag");
    const nameEl = document.getElementById("sb-draft-name");
    const descEl = document.getElementById("sb-draft-desc");
    const rulesEl = document.getElementById("sb-rules-view");
    const codeEl = document.getElementById("sb-code-view");
    const testBtn = document.getElementById("btn-sb-test-draft");
    const saveBtn = document.getElementById("btn-sb-save-draft");

    if (!draft) {
      if (slugEl) slugEl.textContent = "NO DRAFT ACTIVE";
      if (kindEl) { kindEl.textContent = "--"; kindEl.className = "tag"; }
      if (astEl) astEl.style.display = "none";
      if (nameEl) nameEl.textContent = "Start chatting to compose a blueprint";
      if (descEl) descEl.textContent = "Rules, committee roles, and AST-safe Python code update live as you refine.";
      if (rulesEl) rulesEl.innerHTML = '<div class="panel-meta" style="color:var(--ink-muted);">No rules drafted yet.</div>';
      if (codeEl) codeEl.textContent = "# Strategy code / committee YAML appears here once drafted.";
      if (testBtn) testBtn.disabled = true;
      if (saveBtn) saveBtn.disabled = true;
      return;
    }

    if (slugEl) slugEl.textContent = `SLUG: ${draft.slug}`;
    if (kindEl) {
      kindEl.textContent = String(draft.kind || "rule").toUpperCase();
      kindEl.className = "tag green";
    }
    if (astEl) {
      astEl.style.display = "inline-flex";
      astEl.className = `tag ${draft.ast_safe ? "green" : "clay"}`;
      astEl.textContent = draft.ast_safe ? "AST CLEAN" : "AST BLOCKED";
    }
    if (nameEl) nameEl.textContent = draft.name || draft.slug;
    if (descEl) descEl.textContent = draft.description || "";
    if (testBtn) testBtn.disabled = !draft.ast_safe || draft.kind === "swarm_preset";
    if (saveBtn) saveBtn.disabled = !draft.ast_safe;

    if (rulesEl) {
      const r = draft.rules || {};
      const rows = [
        ["Entry Mode", r.entry_mode],
        ["Trend Filter", `${r.sma_trend}-DMA`],
        ["RSI Buy <=", r.rsi_buy_below],
        ["Vol Spike >=", `${r.vol_spike_mult}x`],
        ["Breakout Win", `${r.breakout_window}D`],
        ["Stop-Loss", `${r.stop_loss_pct}%`],
      ];
      const kvHtml = `<div class="sb-kv-grid">${rows.map(([k, v]) => `<div class="sb-kv-row"><span style="color:var(--ink-muted);">${escapeHtml(k)}</span><strong>${escapeHtml(String(v ?? "--"))}</strong></div>`).join("")}</div>`;
      const rolesHtml = (draft.roles || [])
        .map((role) => `<div class="sb-role-mini"><strong>${escapeHtml(role.name)}</strong>: ${escapeHtml(String(role.system_prompt || "").slice(0, 140))}...</div>`)
        .join("");
      rulesEl.innerHTML = kvHtml + rolesHtml;
    }

    if (codeEl) {
      codeEl.textContent = draft.generated_code || draft.generated_yaml || "# No preview available";
    }
  }

  function appendBuilderMessage(role, htmlOrText, meta = {}) {
    const list = document.getElementById("sb-messages");
    if (!list) return;
    const div = document.createElement("div");
    div.className = `sb-msg ${role}`;
    if (role === "user") {
      div.innerHTML = `
        <div class="sb-msg-head"><span class="tag">USER</span></div>
        <div class="sb-msg-body">${escapeHtml(htmlOrText)}</div>
      `;
    } else {
      const gr = meta.grounding;
      const badgeTxt = meta.isDeterministic ? "DETERMINISTIC SANDBOX MATH" : "AI ARCHITECT";
      const badgeCls = meta.isDeterministic ? "green" : "amber";
      const grPill = gr && gr.total > 0
        ? `<span class="tag ${gr.verified ? "green" : "clay"}">${gr.verified ? `VERIFIED (${gr.matched}/${gr.total})` : "UNVERIFIED"}</span>`
        : "";
      div.innerHTML = `
        <div class="sb-msg-head">
          <div style="display:flex; gap:6px; align-items:center;">
            <span class="tag ${badgeCls}">${badgeTxt}</span>
            ${grPill}
          </div>
          <span class="panel-meta mono">${escapeHtml(meta.runId ? `run:${meta.runId}` : "")}</span>
        </div>
        <div class="sb-msg-body role-report" style="border:none; background:transparent; padding:0; max-height:none;">${formatReportHtml(htmlOrText)}</div>
      `;
    }
    list.appendChild(div);
    list.scrollTop = list.scrollHeight;
  }

  async function sendBuilderMessage(text) {
    const msg = (text || "").trim();
    if (!msg || state.builderBusy) return;
    state.builderBusy = true;
    const sendBtn = document.getElementById("btn-sb-send");
    if (sendBtn) { sendBtn.disabled = true; sendBtn.textContent = "Thinking..."; }
    appendBuilderMessage("user", msg);
    document.getElementById("sb-save-feedback")?.classList.remove("visible");

    try {
      const res = await api("/api/strategy-builder/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: state.builderSessionId,
          message: msg,
          symbol: state.symbol,
          period: ["1d", "5d"].includes(state.period) ? "1y" : state.period,
          active_run_id: state.builderRunId || state.selectedRunId,
          draft_override: state.builderDraft,
        }),
      });
      state.builderSessionId = res.session_id || state.builderSessionId;
      saveUiState();
      if (res.draft) renderBuilderDraft(res.draft);
      if (res.steps) renderBuilderSteps(res.steps);
      if (res.threads) renderBuilderThreads(res.threads);
      if (res.run_id) {
        state.builderRunId = res.run_id;
        await loadBacktestRuns(res.run_id);
      }

      const grTag = document.getElementById("sb-grounding-tag");
      const gr = res.grounding || {};
      if (grTag) {
        grTag.className = `tag ${gr.verified ? "green" : "clay"}`;
        grTag.textContent = gr.total > 0 ? `grounding: ${gr.matched}/${gr.total}` : "grounding: verified";
      }
      appendBuilderMessage("assistant", res.reply || "", {
        isDeterministic: res.intent === "run_test" || res.intent === "analyze",
        grounding: res.grounding,
        runId: res.run_id,
      });
    } catch (err) {
      appendBuilderMessage("assistant", `Builder error: ${err.message}`, { isDeterministic: false });
    } finally {
      state.builderBusy = false;
      if (sendBtn) { sendBtn.disabled = false; sendBtn.textContent = "Send"; }
    }
  }

  async function testBuilderDraft() {
    if (!state.builderDraft || state.builderBusy) return;
    state.builderBusy = true;
    const btn = document.getElementById("btn-sb-test-draft");
    if (btn) { btn.disabled = true; btn.textContent = "Running Sandbox..."; }
    try {
      const testPeriod = ["1d", "5d"].includes(state.period) ? "1y" : state.period;
      const res = await api("/api/strategy-builder/run-draft", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: state.builderSessionId,
          draft: state.builderDraft,
          symbol: state.symbol,
          period: testPeriod,
          product: "DELIVERY",
          capital: 100000,
        }),
      });
      state.builderRunId = res.run_id;
      await loadBacktestRuns(res.run_id);
      if (res.threads) renderBuilderThreads(res.threads);
      appendBuilderMessage("assistant", res.analysis || "Sandbox run complete.", {
        isDeterministic: true,
        grounding: res.grounding,
        runId: res.run_id,
      });
      renderBuilderSteps([
        { step: "ast_scrub", status: "done", detail: "0 violations" },
        { step: "run_backtest", status: "done", detail: `${state.symbol} · ${testPeriod}` },
        { step: "grounding_check", status: "done", detail: `${res.grounding?.matched || 0}/${res.grounding?.total || 0} verified` },
      ]);
    } catch (err) {
      appendBuilderMessage("assistant", `Sandbox execution failed: ${err.message}`, { isDeterministic: true });
    } finally {
      state.builderBusy = false;
      if (btn) { btn.disabled = false; btn.textContent = `Test on ${state.symbol}`; }
    }
  }

  async function saveBuilderDraft() {
    if (!state.builderDraft || state.builderBusy) return;
    const btn = document.getElementById("btn-sb-save-draft");
    const fb = document.getElementById("sb-save-feedback");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/strategy-builder/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: state.builderSessionId,
          draft: state.builderDraft,
        }),
      });
      syncStrategyAndPresetDropdowns(res.strategies, res.presets);
      if (res.threads) renderBuilderThreads(res.threads);
      const btSel = document.getElementById("bt-strategy");
      if (btSel && res.strategies?.[res.slug]) btSel.value = res.slug;
      const swSel = document.getElementById("swarm-preset");
      if (swSel && res.presets?.[res.slug]) {
        swSel.value = res.slug;
        renderPipelineForPreset(res.slug);
      }
      if (fb) {
        fb.classList.remove("err");
        fb.classList.add("visible", "ok");
        fb.innerHTML = `<strong>SAVED TO WORKSTATION:</strong> <code>${escapeHtml(res.slug)}</code> registered (${escapeHtml((res.saved_paths || []).join(", "))}). Now selectable in Time-Machine / Swarm.`;
      }
    } catch (err) {
      if (fb) {
        fb.classList.remove("ok");
        fb.classList.add("visible", "err");
        fb.textContent = `Save failed: ${err.message}`;
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function resetBuilderThread() {
    startNewBuilderThread();
  }

  async function init() {
    restoreUiState();
    bindEvents();
    switchView(state.activeView, { force: true, skipScroll: true });
    switchDeckTab(state.activeDeckTab);
    positionModeSlider();
    positionDeckSlider();
    positionPeriodSlider();
    positionAuditSlider();
    M.initScrollChoreography();
    updateIstClock();
    setInterval(updateIstClock, 15000);

    await Promise.all([
      loadPortfolio(),
      loadLedger(),
      loadWatchlist(true),
      loadMarket(state.symbol, state.period, state.interval),
      loadBacktestRuns(),
      loadSwarmPresetsAndHistory(),
      loadBuilderCatalog(),
    ]);
    loadLiveSignal(false);

    if (state.liveRefreshTimer) clearInterval(state.liveRefreshTimer);
    state.liveRefreshTimer = setInterval(() => {
      if (document.hidden || state.halted || !isNseLiveSession()) return;
      refreshLiveTerminal(true).catch(() => {});
    }, 20000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
