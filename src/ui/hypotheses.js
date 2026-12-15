window.createHypotheses = (escape, strategyLab, positions) => {
  const byId = id => document.getElementById(id);
  const toggle = byId("ph-toggle");
  const input = byId("assistant-input");
  const placeholder = input.placeholder;
  const send = byId("btn-assistant-send").querySelector("span");
  const active = () => toggle.getAttribute("aria-expanded") === "true";
  let session;
  function show(on, focus = true) {
    if (on) strategyLab.close();
    toggle.setAttribute("aria-expanded", String(on));
    byId("ph-options").hidden = !on;
    const count = positions().length;
    document.querySelector("[data-ph=mix]").hidden = count < 2;
    document.querySelector("[data-ph=largest]").hidden = !count;
    input.placeholder = on ? "What if all holdings fall 10%? Simulate without placing orders…" : placeholder;
    send.textContent = on ? "Simulate" : "Send";
    if (focus) input.focus();
  }
  toggle.onclick = () => show(!active());
  byId("sl-toggle").addEventListener("click", () => {
    if (active()) show(false, false);
  }, true);
  function sync(messages, sid) {
    if (active()) show((!session || session === sid) && Boolean(messages.at(-1)?.hypothesis), false);
    session = sid;
  }
  function fill(question) {
    show(true);
    input.value = question;
    input.dispatchEvent(new Event("input"));
  }
  byId("ph-options").onclick = event => {
    const key = event.target.dataset.ph;
    if (!key) return;
    const [a,b] = positions();
    fill({
      all: "What if all my holdings fall 10%?",
      largest: "What if my largest holding drops 15%?",
      mix: `What if ${a?.symbol || "TCS.NS"} falls 5% and ${b?.symbol || (a?.symbol === "INFY.NS" ? "TCS.NS" : "INFY.NS")} rises 3%?`,
      buy: `What if I buy 10 shares of ${a?.symbol || "RELIANCE.NS"}?`
    }[key]);
  };
  const money = n => n.toLocaleString("en-IN", {style:"currency",currency:"INR"});
  const signed = n => (n > 0 ? "+" : "") + money(n);
  function card(h, ts) {
    const date = new Date(ts*1000).toLocaleString("en-IN", {dateStyle:"medium",timeStyle:"short"});
    const rows = h.rows.map(r => `<div class="ph-row">
        <div><b>${escape(r.symbol)}</b><small>${r.qty} → ${r.after_qty} shares</small></div>
        <div>${money(r.price)} → ${money(r.after_price)}<small>${r.fallback ? "Average cost fallback" : "Reference → scenario price"}</small></div>
        <div>${r.weight}% → ${r.after_weight}%<small>Portfolio weight</small></div>
        <div><b>${money(r.after)}</b><small>${signed(r.after-r.before)} in holdings</small></div>
      </div>`).join("");
    const comparison = (label,nav,cash) => {
      const exposure = nav ? Math.min(100,Math.max(0,(nav-cash)/nav*100)) : 0;
      return `<div class="ph-allocation"><span>${label}</span><strong>${money(nav)}</strong>
        <div><i style="width:${exposure}%"></i></div>
        <small>Invested ${money(nav-cash)} · Cash ${money(cash)}</small></div>`;
    };
    return `<section class="sl-card ph-card">
      <header><span>PORTFOLIO WHAT-IF · SIMULATION ONLY</span><small>${date}</small></header>
      <div class="ph-heading"><b>${escape(h.title)}</b><strong class="${h.delta<0?"ph-loss":"ph-gain"}">${signed(h.delta)} ${h.pct==null?"":'('+h.pct+'%)'}</strong></div>
      <div class="ph-compare">${comparison("Before",h.before,h.cash)}${comparison("Scenario",h.after,h.after_cash)}</div>
      ${rows}
      <p>${h.trade ? `Estimated costs including slippage ${money(h.fees)}. Order limits are not checked.` : "Price changes apply to the selected shares only. Cash stays fixed."}
      Prices may be cached. No orders placed.</p>
      <footer><button data-ph-retry="What if all holdings drop 5%?">All −5%</button>
        <button data-ph-retry="What if all holdings rise 5%?">All +5%</button>
        <button data-ph-retry="What if I buy 10 shares of ${escape(h.rows[0]?.symbol || "RELIANCE.NS")}?">Try a purchase</button></footer>
    </section>`;
  }
  byId("assistant-messages").addEventListener("click", event => {
    if (event.target.dataset.phRetry) fill(event.target.dataset.phRetry);
    if (event.target.closest("[data-sl-edit]") && active()) show(false, false);
  },true);
  return {show,sync,active,card};
};
