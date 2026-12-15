/* Strategy Lab shares the Assistant composer, transcript and confirmation flow. */
window.createStrategyLab = (escape, send) => {
  const byId = id => document.getElementById(id);
  const input = byId("assistant-input");
  const placeholder = input.placeholder;
  const toggle = byId("sl-toggle");
  const examples = [
    "Buy when RSI(14) falls below 30. Sell when RSI rises above 65. Use a 2% stop and 6% target.",
    "Buy when the 10-day SMA is above the 40-day SMA. Sell when it falls below. Use a 3% stop.",
    "Buy a breakout above the 20-day high with 1.5x volume. Use a 3% stop and 8% target."
  ];
  let active = false, fresh = false, pending, session;
  const money = value => "₹" + value.toLocaleString("en-IN", {maximumFractionDigits:2});
  const text = value => escape(String(value));

  function show(on) {
    active = on;
    toggle.setAttribute("aria-expanded", String(on));
    byId("sl-options").hidden = !on;
    const editing = pending && !fresh;
    byId("sl-new").hidden = !editing;
    byId("sl-mode").textContent = editing ? "Editing v" + pending.version : "Start with";
    input.placeholder = !on ? placeholder : editing ? "Try “change the stop to 3%” or “remove the target”" : "Describe daily entry, exit and risk rules…";
    byId("btn-assistant-send").querySelector("span").textContent = !on ? "Send" : editing ? "Revise" : "Draft";
  }
  toggle.onclick = () => { show(!active); input.focus(); };
  byId("sl-new").onclick = () => { fresh = true; show(true); input.focus(); };
  document.querySelectorAll("[data-sl-example]").forEach(btn => {
    btn.onclick = () => {
      fresh = true;
      show(true);
      input.value = examples[btn.dataset.slExample];
      input.dispatchEvent(new Event("input"));
      input.focus();
    };
  });

  function sync(messages, sid) {
    const last = messages.at(-1);
    const proposal = messages.findLast(m => m.role === "assistant" && !m.hypothesis)?.pending_strategy;
    pending = proposal?.lab && proposal.status === "awaiting_confirmation" ? proposal : null;
    if (sid !== session || last?.lab || !pending) {
      fresh = false;
      show(Boolean(pending && last?.lab));
    }
    session = sid;
  }

  function request(msg, test) {
    if (test) return test;
    if (!active) return null;
    if (pending && !fresh) {
      const command = msg.match(/^(?:please )?(?:run (?:a |the )?)?(?:test|backtest)(?: it| this strategy)?(?: on ([a-z0-9&.-]+))?(?: (?:for|over) (?:the last )?(6mo|[125]y|6 months|[125] years?))?[.!]?$/i);
      const form = document.querySelector(".sl-test");
      if (command && form) {
        const settings = Object.fromEntries(new FormData(form));
        if (command[1]) settings.symbol = command[1].replace(/\.$/, "").toUpperCase();
        if (command[2]) settings.period = command[2][0] === "6" ? "6mo" : command[2][0]+"y";
        return {...settings, action:"test", proposal_id:pending.proposal_id};
      }
    }
    return pending && !fresh ? {action:"refine", proposal_id:pending.proposal_id} : {action:"draft"};
  }

  function results(r) {
    const lo = Math.min(...r.curve), hi = Math.max(...r.curve);
    const points = r.curve.map((v,i) => [
      (i * 600 / Math.max(1,r.curve.length-1)).toFixed(1),
      hi === lo ? 35 : (67 - 64 * (v-lo)/(hi-lo)).toFixed(1)
    ].join(",")).join(" ");
    const stats = [["Net return",r.total_return_pct+"%"],["Buy & hold",r.buy_hold_return_pct+"%"],
      ["Max drawdown",r.max_drawdown_pct+"%"],["Fills",r.total_trades],["Costs",money(r.total_fees_inr)]];
    return `<div class="sl-stats">${stats.map(([k,v])=>`<div>${k}<strong>${text(v)}</strong></div>`).join("")}</div>
      <div class="sl-caption"><b>${text(r.symbol)} · ${text(r.period)}</b> Account equity · ${money(r.initial_capital)} → ${money(r.final_equity)}</div>
      <svg viewBox="0 0 600 70" preserveAspectRatio="none" role="img" aria-label="Account equity over the test period">
        <polyline stroke="currentColor" fill="none" stroke-width="2" vector-effect="non-scaling-stroke" points="${points}"/>
      </svg>
      <div class="sl-caption">${text(r.dates.join(" → "))} · ${text(r.data_source)}
      ${r.change == null ? "" : `<b>${r.change>0?"+":""}${text(r.change)} pp vs previous matching test</b>`}</div>
      ${r.skip_reason ? `<p>${text(r.skip_reason)}</p>`:""}`;
  }

  function card({lab, pending_strategy: ps}) {
    const r = lab.result;
    const id = ps && ps.proposal_id === pending?.proposal_id && text(ps.proposal_id);
    const fields = lab.settings || {};
    return `<section class="sl-card">
      <header><span>STRATEGY LAB &nbsp; / &nbsp; V${text(lab.version)}</span><strong>${text(lab.name)}</strong></header>
      <dl>${Object.entries(lab.rules).map(([label,value])=>`<dt>${text(label)}</dt><dd>${text(value)}</dd>`).join("")}</dl>
      ${r ? results(r) : ""}
      ${id ? `<form class="sl-test" data-id="${id}">
        <label>Stock<input required name="symbol" maxlength="28" pattern="[a-zA-Z0-9&amp;.\\-]+" value="${text(fields.symbol || "RELIANCE.NS")}"></label>
        <label>Window<select name="period">${["6mo","1y","2y","5y"].map(p=>`<option ${p===(fields.period||"1y")?"selected":""}>${p}</option>`).join("")}</select></label>
        <label>Capital ₹<input name="capital" type="number" required min="1000" max="100000000" value="${text(fields.capital||100000)}"></label>
        <button class="sl-primary">Run backtest</button></form>
        <small>Long only · Daily close fills · Auto-sized delivery with fees · Buy &amp; hold before costs</small>
        <footer><button data-sl-edit>Revise rules</button>
          <button data-confirm-action="register_strategy" data-proposal-id="${id}">Save to Backtest</button>
          <button data-confirm-action="dismiss_proposal" data-proposal-id="${id}">Dismiss</button></footer>` : ""}
    </section>`;
  }
  byId("assistant-messages").addEventListener("submit", event => {
    const form = event.target;
    if (!form.matches(".sl-test")) return;
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(form));
    send(`Test ${fields.symbol} over ${fields.period} with ${money(Number(fields.capital))}`, {
      ...fields, action:"test", proposal_id:form.dataset.id
    });
  });
  byId("assistant-messages").addEventListener("click", event => {
    if (event.target.closest("[data-sl-edit]")) { fresh = false; show(true); input.focus(); }
  });
  return {card, sync, request, close: () => show(false)};
};
