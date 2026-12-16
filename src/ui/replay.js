/* Historical replay is intentionally independent of the live workstation state. */
(() => {
  const el = id => document.getElementById("tm-" + id);
  const key = "tradeit.replay.v1";
  const accounts = {you:"You", model:"ML trader", passive:"Buy & hold"};
  const colors = {you:"#148450", model:"#7564cb", passive:"#bb710e"};
  const money = n => "₹" + n.toLocaleString("en-IN", {minimumFractionDigits:2,maximumFractionDigits:2});
  const pct = n => (n > 0 ? "+" : "") + n.toFixed(2) + "%";
  const dateLabel = d => new Date(d + "T00:00:00Z").toLocaleDateString("en-GB", {day:"numeric",month:"short", year:"numeric",timeZone:"UTC"});
  const text = (id,v) => { el(id).textContent = v; };
  let run, busy = false, playing = false, timer, question="trend";

  function message(value, error=false) {
    text("message",value);
    el("message").classList.toggle("tm-error",error);
  }

  async function api(path, payload) {
    const response = await fetch("/api/replay" + path, payload === undefined ? {} : {
      method:"POST", headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)
    });
    const body = await response.json();
    if (!response.ok) {
      const error = new Error(typeof body.detail === "string" ? body.detail : "Check the date, ticker and order quantity.");
      error.status = response.status;
      throw error;
    }
    return body;
  }

  function controls() {
    const unavailable = busy || !run || run.finished;
    el("restart").disabled = busy || !run || playing;
    el("change").disabled = busy || playing;
    el("setup").querySelector("button").disabled = busy;
    el("play").disabled = !playing && unavailable;
    el("play").innerHTML = playing ? '<i class="bi bi-pause-fill"></i> Pause' : '<i class="bi bi-play-fill"></i> Play';
    for (const id of ["next","skip","finish","buy","sell","hold","qty","note"]) el(id).disabled = unavailable || playing;
    if (run && !unavailable && !playing) estimate();
  }

  function stop() {
    playing = false;
    clearTimeout(timer);
    controls();
  }

  async function update(load, notice) {
    if (busy) return;
    busy = true;
    controls();
    message(notice);
    try {
      const next = await load();
      const changed = run?.id !== next.id;
      run = next;
      try { localStorage.setItem(key, run.id); } catch { /* Replay remains usable for this page. */ }
      el("board").hidden = false;
      el("setup").hidden = true;
      el("note").value = "";
      if (changed) {
        el("qty").value = 10;
        el("start").value = run.curve[0].date;
        el("length").value = run.sessions;
        el("mode").value = run.symbol === "DEMO" ? "demo" : "history";
        if (run.symbol !== "DEMO") el("symbol").value = run.symbol;
        el("symbol").disabled = run.symbol === "DEMO";
      }
      if (run.finished) stop();
      render();
      const last = run.journal.at(-1);
      const receipt = last?.status === "filled" ? last.action.toUpperCase() + " · " + last.qty + " shares at " + money(last.price) + " · Fees " + money(last.fee) :
        last?.status === "rejected" ? "Order rejected at the open. Insufficient cash including fees." : "";
      message(receipt || (run.symbol === "DEMO" ? "Synthetic demo · Generated prices. Choose New replay for real historical data." : ""), last?.status === "rejected");
    } catch (error) {
      stop();
      if (error.status === 409 && run) {
        try { run = await api("/" + run.id); render(); } catch { /* Preserve last view. */ }
      }
      if (!run || error.status === 404) el("setup").hidden = false;
      message(error.message,true);
    } finally {
      busy = false;
      controls();
    }
  }

  function estimate() {
    const shares = el("qty").valueAsNumber;
    const valid = el("qty").checkValidity() && Number.isInteger(shares);
    el("buy").disabled = !valid;
    el("sell").disabled = !valid || shares > run.accounts.you.qty;
    text("estimate", valid ? "At this close ≈ " + money(run.bars.at(-1).close*shares) + " before fees" : "Enter a positive whole number.");
  }

  function brief() {
    const r = run.research, price = run.bars.at(-1).close;
    const decision = r.signal === "buy" ? "Long" : "Cash";
    text("bias",run.finished ? "Replay complete" : "ML target · " + decision);
    const answers = {
      trend: `The close is ${price >= r.sma20 ? "above" : "below"} the 20-session average of ${money(r.sma20)} and ${price >= r.sma50 ? "above" : "below"} the 50-session average of ${money(r.sma50)}. The last 20 sessions returned ${pct(r.momentum)}. RSI (14) is ${r.rsi.toFixed(1)}.`,
      risk: `The 20-session range is ${money(r.low)} to ${money(r.high)}. A move back to that low would change your current holdings by ${money((r.low-price)*run.accounts.you.qty)} before fees. The range is historical and losses can be larger.`,
      model: `The model uses 1, 5 and 20-session returns to predict the next open-to-close direction. ${run.finished ? "There are no more decisions." : decision === "Long" ? "It expects a rise and will buy at the next open if it holds no shares." : "It expects a flat or lower close and will sell any shares at the next open."} It trains only on completed sessions.`
    };
    text("brief", answers[question]);
    document.querySelectorAll("[data-brief]").forEach(b => b.setAttribute("aria-pressed",String(b.dataset.brief === question)));
  }

  function chart() {
    if (!run || !el("candles").clientWidth) return;
    window.TradeItCharts.renderCandleChart(el("candles"),run.bars,run.symbol,b => {
      text("ohlc", `${dateLabel(b.date)} · O ${b.open.toFixed(2)}   H ${b.high.toFixed(2)}   L ${b.low.toFixed(2)}   C ${b.close.toFixed(2)}`);
    });
  }

  function race() {
    const last = run.curve.at(-1);
    const capital = run.curve[0].you;
    const returns = value => (value / capital - 1)*100;
    const names = Object.keys(accounts);
    el("scores").innerHTML = names.map(name => {
      const account = run.accounts[name];
      return `<div style="--series:${colors[name]}"><b>${accounts[name]}</b>
        <strong>${pct(returns(last[name]))}</strong><span>${money(last[name])}</span>
        <small>Max drawdown ${pct(account.drawdown)} · ${account.fills} fills</small></div>`;
    }).join("");
    const values = run.curve.flatMap(row => names.map(n => returns(row[n])));
    const lo = Math.min(-.1,...values), hi = Math.max(.1,...values);
    const y = v => 146-132*(v-lo)/(hi-lo);
    el("race").innerHTML = [lo,0,hi].map(v => `<line x1="73" x2="795" y1="${y(v)}" y2="${y(v)}" stroke="currentColor" opacity=".14"/>
      <text x="0" y="${y(v)+4}" fill="currentColor" font-size="13">${pct(v)}</text>`).join("") +
      names.reverse().map(n => {
        const points = run.curve.map((row,i) => [73+720*i/Math.max(1,run.version),y(returns(row[n]))]);
        const [x,end] = points.at(-1);
        return `<polyline fill="none" stroke="${colors[n]}" stroke-width="2.7" stroke-linejoin="round" points="${points.join(" ")}"/><circle fill="${colors[n]}" r="4" cx="${x}" cy="${end}"/>`;
      }).join("");
    text("axis",run.version ? dateLabel(run.curve[0].date) + " → " + dateLabel(last.date) + " · Net returns at the close" : "Advance one session to begin tracking returns.");
    el("final").hidden = !run.finished;
    if (run.finished) {
      const gap = returns(last.you)-returns(last.model);
      text("final",`Replay complete · Your return ${pct(returns(last.you))} · ${Math.abs(gap).toFixed(2)} percentage points ${gap >= 0 ? "ahead of" : "behind"} ML · Total fees ${money(run.accounts.you.fees)}`);
    }
  }

  function journal() {
    el("log").replaceChildren();
    for (const entry of [...run.journal].reverse()) {
      if (el("trades").checked && entry.action === "hold") continue;
      const row = el("log").insertRow();
      for (const value of [entry.decided,entry.action.toUpperCase() + (entry.qty ? " " + entry.qty : ""), entry.date,
        money(entry.price), money(entry.fee),entry.status,entry.model === "buy" ? "Long" : "Cash",entry.note || "—"]) {
        row.insertCell().textContent = value;
      }
    }
    if (!el("log").rows.length) {
      const cell = el("log").insertRow().insertCell();
      cell.colSpan = 8;
      cell.textContent = "No matching decisions yet.";
    }
  }

  function render() {
    const last = run.bars.at(-1), a = run.accounts.you;
    text("date",dateLabel(last.date));
    text("source", run.symbol + " · " + run.source + " · Virtual portfolio");
    text("counter",run.version + " / " + run.sessions + " sessions");
    el("progress").max = run.sessions;
    el("progress").value = run.version;
    text("ticker",run.symbol);
    text("quote",money(last.close));
    text("day",pct(run.research.change));
    el("day").style.color = run.research.change >= 0 ? "var(--green-ink)" : "var(--clay-ink)";
    text("nav",money(run.curve.at(-1).you));
    text("funds",money(a.cash) + " cash · " + a.qty + " shares");
    if (run.finished) text("estimate","Positions valued at the final close.");
    chart();
    brief();
    race();
    journal();
  }

  function advance(action, steps=1) {
    return update(() => api("/"+run.id+"/step", {action,steps,version:run.version,
      qty:action === "hold" ? 0 : el("qty").valueAsNumber,note:el("note").value}), "Advancing replay…");
  }

  async function tick() {
    if (!playing) return;
    await advance("hold");
    if (playing) timer = setTimeout(tick, 1300);
  }

  function open() {
    document.body.classList.add("replaying");
    if (busy) return;
    update(async () => {
      let saved = run?.id;
      try { saved ||= localStorage.getItem(key); } catch { /* No storage. */ }
      if (saved) {
        try { return await api("/"+saved); } catch (e) { if (e.status !== 404) throw e; }
      }
      const start = {symbol:"RELIANCE.NS",start:"2025-06-02",sessions:60};
      try { return await api("",{...start,source:"cached"}); }
      catch (e) { if (e.status !== 422) throw e; }
      return api("",{...start,source:"demo"});
    },"Opening replay…");
  }

  el("setup").onsubmit = event => {
    event.preventDefault();
    const source = el("mode").value;
    const body = {source,start:el("start").value,sessions:Number(el("length").value),
      symbol:source === "demo" ? "DEMO" : el("symbol").value.trim().toUpperCase()};
    update(() => api("",body),"Loading historical window…");
  };
  el("mode").onchange = () => { el("symbol").disabled = el("mode").value === "demo"; };
  el("change").onclick = () => { el("setup").hidden = !el("setup").hidden; };
  el("restart").onclick = () => update(() => api("/"+run.id+"/restart",{}),"Resetting replay account…");
  el("play").onclick = () => { if (playing) stop(); else { playing = true; tick(); } };
  el("next").onclick = () => advance("hold");
  el("skip").onclick = () => advance("hold",5);
  el("finish").onclick = () => advance("hold",run.sessions);
  el("qty").oninput = estimate;
  el("trades").onchange = journal;
  for (const action of ["buy","sell","hold"]) el(action).onclick = () => advance(action);
  document.querySelectorAll("[data-brief]").forEach(btn => {
    btn.onclick = () => { question = btn.dataset.brief; brief(); };
  });
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); });
  new ResizeObserver(chart).observe(el("candles"));
  window.marketReplay = {open,hide() { stop(); document.body.classList.remove("replaying"); }};
})();
