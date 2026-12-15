(() => {
  const el = id => document.getElementById("lab-" + id);
  const escape = value => String(value ?? "—").replace(/[&<>]/g, c => ({"&":"&amp;", "<":"&lt;", ">":"&gt;"})[c]);
  const pct = x => x == null ? "—" : (100*x).toFixed(1) + "%";
  const move = (x, unit="%") => x == null ? "—" : (x > 0 ? "+" : "") + x.toFixed(2) + unit;
  const date = seconds => new Date(seconds*1000).toLocaleString("en-IN", {timeZone:"Asia/Kolkata", hour12:false});
  const stat = (name, value) => `<div><small>${name}</small><strong>${value}</strong></div>`;
  const analyst = a => `<b>${escape(a.analyst)}</b><small>${escape(a.model)}</small>`;
  const bar = x => `<div class="lab-bar"><span><i style="width:${100*x}%"></i></span>${pct(x)}</div>`;
  const pair = (label, count, first, second) => `<div class="lab-pair">${label} · n=${count}${bar(first)}${bar(second)}</div>`;
  let data, limit, request = 0, lastUpdate = 0;

  function cost() {
    const rate = el("rate").valueAsNumber;
    el("cost").textContent = data && rate >= 0 ? " ≈ ₹" + (rate * data.tokens / 1e6).toFixed(4) : "Rate required";
  }

  function result(c) {
    if (c.call === "hold") return "hold";
    if (!c.outcome) return "pending";
    return c.hit ? "hit" : "miss";
  }

  function history() {
    const filter = el("filter").value;
    const rows = data.calls.filter(c => filter === "all" || result(c) === filter);
    el("history").innerHTML = rows.slice(0,limit).map(c => {
      const o = c.outcome;
      const status = result(c);
      return `<tr><td>${c.issued ? date(c.issued) : escape(c.day)}<small>${escape(c.symbol)}</small></td><td>${analyst(c)}</td>
        <td>${escape(c.call.toUpperCase())}${c.confidence == null ? "" : " · " + c.confidence + "%"}</td>
        <td>${escape(c.source)}<small>${escape(c.as_of)}</small></td>
        <td>${o ? `${escape(o.entry)} → ${escape(o.exit)}<small>₹${o.open.toFixed(2)} → ₹${o.close.toFixed(2)}</small>` : "—"}</td>
        <td>${move(o?.move)}</td><td>${move(o?.nifty)}</td><td>${escape(o?.ml?.toUpperCase())}</td>
        <td><b class="lab-${status}">${status.toUpperCase()}</b></td></tr>`;
    }).join("") || '<tr><td colspan="9">No matching calls.</td></tr>';
    el("more").hidden = rows.length <= limit;
  }

  function render(d) {
    data = d;
    const count = status => d.calls.filter(c => result(c) === status).length;
    const scored = count("hit") + count("miss");
    el("stats").innerHTML = stat("Calls", d.calls.length) + stat("Scored", scored) +
      stat("Awaiting prices", count("pending")) + stat("HOLD", count("hold"));
    el("leaders").innerHTML = d.leaders.map(a => `<tr><td>${analyst(a)}</td><td>${a.scored} / ${a.count}</td>
      <td>${a.scored ? bar(a.accuracy) : "—"}</td><td>${move(a.signed)}</td><td>${move(a.excess," pp")}</td></tr>`).join("");
    el("ml").innerHTML = d.leaders.filter(a => a.paired).map(a =>
      pair(analyst(a), a.paired, a.paired_accuracy, a.ml_accuracy)).join("") || "Waiting for outcomes and sufficient training history.";
    el("confidence").innerHTML = d.calibration.map(c =>
      pair(c.low + "–" + (c.low === 80 ? 100 : c.low+19) + "%", c.count, c.expected/100, c.actual)).join("") ||
      "No scored PM calls with confidence yet.";
    el("quality").innerHTML = stat("Runs", d.runs) + stat("Claims supported", d.total ? pct(d.matched/d.total) + ` <small>${d.matched} / ${d.total}</small>` : "—") +
      stat("Mean latency", (d.seconds/d.runs).toFixed(2) + " s") + stat("Tokens (est.)", d.tokens.toLocaleString("en-IN"));
    const updated = d.calls.reduce((t,c) => Math.max(t,c.outcome?.updated || 0),0);
    el("source").textContent = d.demo ? "Synthetic calls and prices · for illustration only" :
      "Yahoo Finance · adjusted daily prices · " + (updated ? "Latest score saved " + date(updated) + " IST" : "No settled prices yet");
    limit = 12;
    cost();
    history();
  }

  async function load(refresh = false) {
    const id = ++request;
    const demo = el("mode").value === "demo";
    el("update").hidden = demo;
    el("update").disabled = refresh;
    el("report").hidden = true;
    el("status").textContent = refresh ? "Checking completed sessions…" : "Loading calls…";
    try {
      const res = await fetch("/api/evaluation" + (refresh ? "/refresh" : "") + "?horizon=" + el("period").value +
        (demo ? "&demo=true" : ""), {method:refresh ? "POST" : "GET"});
      if (!res.ok) throw new Error("Evaluation unavailable");
      const d = await res.json();
      if (id !== request) return;
      el("status").textContent = demo ? "ILLUSTRATION ONLY  ·  Synthetic prices, calls and usage. Switch to Recorded calls for your results." :
        (d.runs ? "Recorded calls · Yahoo Finance closes checked on opening and on demand. " :
          "No calls yet. Analyze an Indian stock in Terminal or run a single-ticker Swarm. ") + d.warnings.join(" ");
      if (d.runs) render(d);
      el("report").hidden = !d.runs;
      if (refresh) lastUpdate = Date.now();
    } catch (error) {
      if (id === request) el("status").textContent = "Could not load evaluation. Retry by selecting a dataset.";
      console.error(error);
    } finally {
      if (id === request) el("update").disabled = false;
    }
  }

  async function executions() {
    try {
      const res = await fetch("/api/evaluation/agent");
      if (!res.ok) throw new Error();
      const m = await res.json();
      el("executions").innerHTML = stat("Model completion", pct(m.completion)) +
        stat("Numeric coverage", pct(m.grounding)) + stat("Recovery", pct(m.recovery)) +
        stat("Mean latency", m.mean_ms == null ? "—" : Math.round(m.mean_ms) + " ms");
      el("execution-detail").textContent = m.runs ?
        `${m.runs} ${m.runs === 1 ? "turn" : "turns"} · ${m.completed} successful · ${m.fallback} fallback · ${m.local} local · ${m.unsupported}/${m.claims} numbers unsupported · ${m.recovery_attempts} recovery cases · ${m.tokens_per_success == null ? "—" : Math.round(m.tokens_per_success)} tokens per success · ${m.tools} ${m.tools === 1 ? "tool request" : "tool requests"} (${m.invalid} invalid, ${m.blocked} blocked, ${m.errors} errors)` :
        "Send a research question in Assistant to start collecting data.";
    } catch {
      el("executions").textContent = "Execution records unavailable.";
      el("execution-detail").textContent = "";
    }
  }

  el("agent-check").onclick = async () => {
    el("agent-check").disabled = true;
    try {
      const res = await fetch("/api/evaluation/agent/benchmark", {method:"POST"});
      if (!res.ok) throw new Error();
      const b = await res.json();
      el("agent-results").innerHTML = `<p>${b.cases.filter(c => c.passed).length}/${b.cases.length} execution checks ·
        ${b.cases.filter(c => c.selection).length}/${b.cases.length} expected tool sequences · ${b.cases.filter(c => c.arguments).length}/${b.cases.length} argument checks · ${b.confirmed}/${b.confirmations} confirmation checks · ₹0 model charges</p>
        <div class="lab-scroll"><table><thead><tr><th>Scenario</th><th>Run outcome</th><th>Time</th><th>Check</th></tr></thead>
        <tbody>${b.cases.map(c => `<tr><td>${escape(c.label)}</td><td>${escape(c.status)}</td><td>${c.ms} ms</td>
        <td class="${c.passed ? "lab-hit" : "lab-miss"}">${c.passed ? "Pass" : "Fail"}</td></tr>`).join("")}</tbody></table></div>`;
    } catch {
      el("agent-results").textContent = "Agent checks unavailable. Try again.";
    } finally {
      el("agent-check").disabled = false;
    }
  };

  function open() {
    executions();
    load(el("mode").value === "real" && Date.now() - lastUpdate > 300000);
  }
  el("mode").onchange = open;
  el("period").onchange = () => load();
  el("update").onclick = () => load(true);
  el("filter").onchange = () => { limit = 12; history(); };
  el("more").onclick = () => { limit += 25; history(); };
  el("rate").oninput = cost;

  el("benchmark").onclick = async () => {
    el("benchmark").disabled = true;
    try {
      const res = await fetch("/api/evaluation/benchmark");
      if (!res.ok) throw new Error();
      const {correct, cases, milliseconds} = await res.json();
      el("results").innerHTML = `<p>${correct} / ${cases.length} correct classifications · ${milliseconds} ms total · ₹0 model cost</p>
        <div class="lab-scroll"><table><thead><tr><th>Test statement</th><th>Expected</th><th>Observed</th><th>Numbers matched</th></tr></thead>
        <tbody>${cases.map(c => `<tr><td>${escape(c.text)}</td><td>${c.expected ? "Pass" : "Reject"}</td>
        <td>${c.actual ? "Pass" : "Reject"}</td><td>${c.matched} / ${c.total}</td></tr>`).join("")}</tbody></table></div>`;
    } catch {
      el("results").textContent = "Evidence checks unavailable. Try again.";
    } finally {
      el("benchmark").disabled = false;
    }
  };

  function feedHealth(data, marketOpen, requestedInterval) {
    const feed = document.getElementById("feed-health");
    const warnings = [];
    const source = {yfinance:"Yahoo Finance", disk_cache:"Cached", disk_cache_sliced:"Cached subset",
      unavailable:"Unavailable", loading:"Updating…"}[data.source] || data.source || "Source unknown";
    if (data.source === "loading") {
      feed.textContent = source;
      feed.classList.remove("lab-warning");
      return source;
    }
    if (data.interval && requestedInterval && data.interval !== requestedInterval) {
      warnings.push(requestedInterval + " unavailable · Showing " + data.interval + " bars");
    }
    const latest = data.bars?.at(-1)?.date;
    const intraday = /[mh]$/.test(data.interval);
    const age = Date.now() - Date.parse(intraday ? String(latest).replace(" ","T") + ":00+05:30" : latest + "T15:30:00+05:30");
    if (!latest) warnings.push("Prices missing");
    else if (!Number.isFinite(age)) warnings.push("Freshness unknown");
    else if (age > (data.interval === "1wk" ? 10 : 4) * 86400000 || (marketOpen && intraday && age > Math.max(30, parseInt(data.interval)*(data.interval.endsWith("h") ? 120 : 2))*60000)) warnings.push("Potentially stale prices");
    if (latest && !data.fetched_at) warnings.push("Fetch time unknown");
    if (data.dropped_bars) warnings.push(data.dropped_bars + " incomplete bars removed");
    if (data.fundamentals?.error || !data.fundamentals) warnings.push("Fundamentals unavailable");
    if (data.provider_symbol && data.provider_symbol !== data.symbol) warnings.push("Alternate listing " + data.provider_symbol);
    const details = [source];
    if (latest) details.push("Last bar " + latest + (intraday ? " IST" : ""));
    if (data.fetched_at) details.push("Fetched " + date(data.fetched_at) + " IST");
    feed.textContent = [...details, ...warnings].join(" · ");
    feed.classList.toggle("lab-warning", Boolean(warnings.length));
    return source;
  }
  window.analystLab = {open, feedHealth, recorded() { el("mode").value = "real"; }};
})();
