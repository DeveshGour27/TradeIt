/* TradeIt Charts — Crisp Matte Institutional SVG Candlestick & Equity/Drawdown Renderers */
(function () {
  const NS = "http://www.w3.org/2000/svg";

  function svgEl(tag, attrs = {}) {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, String(v));
    }
    return el;
  }

  function renderSparkline(svg, values, positive = true) {
    if (!svg) return;
    svg.innerHTML = "";
    if (!values || values.length < 2) return;
    const w = 260;
    const h = 28;
    const min = Math.min(...values);
    const max = Math.max(...values);
    const span = max - min || 1;
    const yFor = (v) => h - 3 - ((v - min) / span) * (h - 6);
    const pts = values
      .map((v, i) => {
        const x = (i / (values.length - 1)) * w;
        const y = yFor(v);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    svg.setAttribute("preserveAspectRatio", "none");
    const baseY = yFor(values[0]);
    svg.appendChild(
      svgEl("line", {
        x1: "0",
        y1: baseY.toFixed(1),
        x2: String(w),
        y2: baseY.toFixed(1),
        stroke: "#c9d2cb",
        "stroke-width": "1",
        "stroke-dasharray": "3 3",
      })
    );
    svg.appendChild(
      svgEl("polyline", {
        points: pts,
        fill: "none",
        stroke: positive ? "#165e39" : "#92322b",
        "stroke-width": "1.7",
        "vector-effect": "non-scaling-stroke",
        "data-draw-path": "1",
      })
    );
    if (window.TradeItMotion) window.TradeItMotion.animateSvgPaths(svg);
  }

  function renderCandleChart(svg, bars, symbol, onHoverBar) {
    if (!svg) return;
    svg.innerHTML = "";
    const W = Math.max(460, Math.round(svg.clientWidth || 820));
    const H = Math.max(260, Math.round(svg.clientHeight || 340));
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.removeAttribute("preserveAspectRatio");

    if (!bars || !bars.length) {
      const txt = svgEl("text", {
        x: W / 2,
        y: H / 2,
        "text-anchor": "middle",
        fill: "#6c7870",
        "font-family": "IBM Plex Mono, monospace",
        "font-size": "13",
      });
      txt.textContent = `No OHLCV bars available for ${symbol || "symbol"}`;
      svg.appendChild(txt);
      return;
    }

    const padL = 16;
    const padR = 68;
    const padT = 16;
    const padB = 28;
    const priceH = Math.round(H * 0.66);
    const volTop = padT + priceH + 14;
    const volH = H - padB - volTop;
    const plotW = W - padL - padR;

    const highs = bars.map((b) => Number(b.high));
    const lows = bars.map((b) => Number(b.low));
    const vols = bars.map((b) => Number(b.volume || 0));
    const pMin = Math.min(...lows);
    const pMax = Math.max(...highs);
    const pSpan = pMax - pMin || 1;
    const maxVol = Math.max(...vols, 1);

    const yForPrice = (p) => padT + ((pMax - p) / pSpan) * priceH;
    const stepX = plotW / bars.length;
    const candleW = Math.max(2, Math.min(11, stepX * 0.62));

    // Horizontal grid + axis labels
    for (let i = 0; i <= 4; i++) {
      const frac = i / 4;
      const y = padT + frac * priceH;
      const val = pMax - frac * pSpan;
      svg.appendChild(
        svgEl("line", {
          x1: padL,
          y1: y.toFixed(1),
          x2: W - padR,
          y2: y.toFixed(1),
          stroke: "#ecefe9",
          "stroke-width": "1",
        })
      );
      const lbl = svgEl("text", {
        x: W - padR + 8,
        y: (y + 3).toFixed(1),
        fill: "#6c7870",
        "font-family": "IBM Plex Mono, monospace",
        "font-size": "10",
      });
      lbl.textContent = val.toFixed(1);
      svg.appendChild(lbl);
    }

    // Volume baseline
    svg.appendChild(
      svgEl("line", {
        x1: padL,
        y1: volTop,
        x2: W - padR,
        y2: volTop,
        stroke: "#d9e0d9",
        "stroke-width": "1",
      })
    );

    // Candles + Volume bars
    const sma20Pts = [];
    const sma50Pts = [];
    bars.forEach((b, i) => {
      const cx = padL + i * stepX + stepX * 0.5;
      const up = Number(b.close) >= Number(b.open);
      const color = up ? "#165e39" : "#92322b";
      const yHi = yForPrice(Number(b.high));
      const yLo = yForPrice(Number(b.low));
      const yOp = yForPrice(Number(b.open));
      const yCl = yForPrice(Number(b.close));
      const bodyTop = Math.min(yOp, yCl);
      const bodyH = Math.max(1.5, Math.abs(yCl - yOp));

      const delayMs = Math.min(180, Math.round((i / Math.max(1, bars.length)) * 180));

      // Volume bar
      const vh = (Number(b.volume || 0) / maxVol) * Math.max(8, volH - 4);
      svg.appendChild(
        svgEl("rect", {
          x: (cx - candleW * 0.45).toFixed(1),
          y: (volTop + volH - vh).toFixed(1),
          width: Math.max(1.5, candleW * 0.9).toFixed(1),
          height: vh.toFixed(1),
          fill: up ? "rgba(22, 94, 57, 0.25)" : "rgba(146, 50, 43, 0.25)",
          class: "candle-anim",
          style: `animation-delay:${delayMs}ms`,
        })
      );

      // Wick
      svg.appendChild(
        svgEl("line", {
          x1: cx.toFixed(1),
          y1: yHi.toFixed(1),
          x2: cx.toFixed(1),
          y2: yLo.toFixed(1),
          stroke: color,
          "stroke-width": "1.1",
          class: "candle-anim",
          style: `animation-delay:${delayMs}ms`,
        })
      );

      // Body
      svg.appendChild(
        svgEl("rect", {
          x: (cx - candleW * 0.5).toFixed(1),
          y: bodyTop.toFixed(1),
          width: candleW.toFixed(1),
          height: bodyH.toFixed(1),
          fill: color,
          stroke: color,
          "stroke-width": "1.2",
          class: "candle-anim",
          style: `animation-delay:${delayMs}ms`,
        })
      );

      if (b.sma20 != null) sma20Pts.push(`${cx.toFixed(1)},${yForPrice(Number(b.sma20)).toFixed(1)}`);
      if (b.sma50 != null) sma50Pts.push(`${cx.toFixed(1)},${yForPrice(Number(b.sma50)).toFixed(1)}`);
    });

    // SMA overlays with draw-in animation
    if (sma50Pts.length > 1) {
      svg.appendChild(
        svgEl("polyline", {
          points: sma50Pts.join(" "),
          fill: "none",
          stroke: "#6c7870",
          "stroke-width": "1.3",
          "stroke-dasharray": "4 3",
        })
      );
    }
    if (sma20Pts.length > 1) {
      svg.appendChild(
        svgEl("polyline", {
          points: sma20Pts.join(" "),
          fill: "none",
          stroke: "#165e39",
          "stroke-width": "1.8",
          "data-draw-path": "1",
        })
      );
    }

    // X-axis date ticks (start, mid, end)
    const tickIdxs = [0, Math.floor((bars.length - 1) / 2), bars.length - 1];
    tickIdxs.forEach((idx) => {
      if (!bars[idx]) return;
      const tx = padL + idx * stepX + stepX * 0.5;
      const t = svgEl("text", {
        x: tx.toFixed(1),
        y: H - 8,
        "text-anchor": idx === 0 ? "start" : idx === bars.length - 1 ? "end" : "middle",
        fill: "#6c7870",
        "font-family": "IBM Plex Mono, monospace",
        "font-size": "10",
      });
      const dt = String(bars[idx].date || "");
      t.textContent = dt.length > 10 ? dt.slice(5, 16) : dt.slice(0, 10);
      svg.appendChild(t);
    });

    // Crosshair overlay
    const crossV = svgEl("line", {
      x1: 0,
      y1: padT,
      x2: 0,
      y2: H - padB,
      stroke: "#101714",
      "stroke-width": "1",
      "stroke-dasharray": "3 3",
      visibility: "hidden",
    });
    const crossH = svgEl("line", {
      x1: padL,
      y1: 0,
      x2: W - padR,
      y2: 0,
      stroke: "#101714",
      "stroke-width": "1",
      "stroke-dasharray": "3 3",
      visibility: "hidden",
    });
    svg.appendChild(crossV);
    svg.appendChild(crossH);

    const hitRect = svgEl("rect", {
      x: padL,
      y: padT,
      width: plotW,
      height: H - padT - padB,
      fill: "transparent",
      style: "cursor:crosshair;",
    });
    hitRect.addEventListener("mousemove", (evt) => {
      const rect = svg.getBoundingClientRect();
      const relX = ((evt.clientX - rect.left) / rect.width) * W;
      const idx = Math.max(0, Math.min(bars.length - 1, Math.floor((relX - padL) / stepX)));
      const bar = bars[idx];
      if (!bar) return;
      const cx = padL + idx * stepX + stepX * 0.5;
      const cy = yForPrice(Number(bar.close));
      crossV.setAttribute("x1", cx.toFixed(1));
      crossV.setAttribute("x2", cx.toFixed(1));
      crossV.setAttribute("visibility", "visible");
      crossH.setAttribute("y1", cy.toFixed(1));
      crossH.setAttribute("y2", cy.toFixed(1));
      crossH.setAttribute("visibility", "visible");
      if (onHoverBar) onHoverBar(bar);
    });
    hitRect.addEventListener("mouseleave", () => {
      crossV.setAttribute("visibility", "hidden");
      crossH.setAttribute("visibility", "hidden");
      if (onHoverBar && bars.length) onHoverBar(bars[bars.length - 1]);
    });
    svg.appendChild(hitRect);

    if (onHoverBar && bars.length) onHoverBar(bars[bars.length - 1]);
    if (window.TradeItMotion) window.TradeItMotion.animateSvgPaths(svg);
  }

  function renderEquityChart(svg, equityRows, benchmarkEquities = null) {
    if (!svg) return;
    svg.innerHTML = "";
    const W = Math.max(420, Math.round(svg.clientWidth || 700));
    const H = Math.max(240, Math.round(svg.clientHeight || 290));
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.removeAttribute("preserveAspectRatio");

    const cleanRows = (equityRows || []).filter(
      (r) => r && r.equity !== "" && r.equity != null && Number.isFinite(Number(r.equity))
    );
    if (!cleanRows.length) {
      const txt = svgEl("text", {
        x: W / 2,
        y: H / 2,
        "text-anchor": "middle",
        fill: "#6c7870",
        "font-family": "IBM Plex Mono, monospace",
        "font-size": "12",
      });
      txt.textContent = "No equity.csv curve recorded for this run.";
      svg.appendChild(txt);
      return;
    }

    const padL = 16;
    const padR = 72;
    const padT = 18;
    const padB = 28;
    const eqH = Math.round(H * 0.58);
    const ddTop = padT + eqH + 18;
    const ddH = H - padB - ddTop;
    const plotW = W - padL - padR;

    const equities = cleanRows.map((r) => Number(r.equity));
    const drawdowns = cleanRows.map((r) => (Number.isFinite(Number(r.drawdown_pct)) ? Number(r.drawdown_pct) : 0));
    const bench = Array.isArray(benchmarkEquities) && benchmarkEquities.length === equities.length
      ? benchmarkEquities.map(Number).filter(Number.isFinite)
      : null;
    const allVals = bench && bench.length === equities.length ? [...equities, ...bench] : equities;
    const eMin = Math.min(...allVals);
    const eMax = Math.max(...allVals);
    const eSpan = eMax - eMin || 1;
    const ddMax = Math.max(...drawdowns, 1);

    const xFor = (i) => padL + (cleanRows.length === 1 ? plotW / 2 : (i / (cleanRows.length - 1)) * plotW);
    const yEq = (v) => padT + ((eMax - v) / eSpan) * eqH;
    const yDd = (v) => ddTop + (v / ddMax) * ddH;

    // Gridlines
    for (let i = 0; i <= 3; i++) {
      const frac = i / 3;
      const y = padT + frac * eqH;
      const val = eMax - frac * eSpan;
      svg.appendChild(svgEl("line", { x1: padL, y1: y.toFixed(1), x2: W - padR, y2: y.toFixed(1), stroke: "#ecefe9" }));
      const lbl = svgEl("text", {
        x: W - padR + 8,
        y: (y + 3).toFixed(1),
        fill: "#6c7870",
        "font-family": "IBM Plex Mono, monospace",
        "font-size": "10",
      });
      lbl.textContent = "₹" + Math.round(val).toLocaleString("en-IN");
      svg.appendChild(lbl);
    }

    // Baseline capital dotted line
    const baseY = yEq(equities[0]);
    svg.appendChild(
      svgEl("line", {
        x1: padL,
        y1: baseY.toFixed(1),
        x2: W - padR,
        y2: baseY.toFixed(1),
        stroke: "#b6c2b8",
        "stroke-dasharray": "3 3",
      })
    );

    const eqPts = equities.map((v, i) => `${xFor(i).toFixed(1)},${yEq(v).toFixed(1)}`);
    const areaPts = [`${xFor(0).toFixed(1)},${(padT + eqH).toFixed(1)}`, ...eqPts, `${xFor(equities.length - 1).toFixed(1)},${(padT + eqH).toFixed(1)}`];
    svg.appendChild(
      svgEl("polygon", {
        points: areaPts.join(" "),
        fill: "rgba(22, 94, 57, 0.08)",
      })
    );
    svg.appendChild(
      svgEl("polyline", {
        points: eqPts.join(" "),
        fill: "none",
        stroke: "#165e39",
        "stroke-width": "2.1",
        "data-draw-path": "1",
      })
    );

    if (bench && bench.length === equities.length) {
      const benchPts = bench.map((v, i) => `${xFor(i).toFixed(1)},${yEq(v).toFixed(1)}`);
      svg.appendChild(
        svgEl("polyline", {
          points: benchPts.join(" "),
          fill: "none",
          stroke: "#7d5616",
          "stroke-width": "1.6",
          "stroke-dasharray": "5 4",
        })
      );
      const bRet = bench[0] ? ((bench[bench.length - 1] / bench[0] - 1) * 100).toFixed(2) : "0.00";
      const legend = svgEl("text", {
        x: padL + 6,
        y: padT + 12,
        fill: "#7d5616",
        "font-family": "IBM Plex Mono, monospace",
        "font-size": "10",
      });
      legend.textContent = `--- Buy & Hold (${Number(bRet) >= 0 ? "+" : ""}${bRet}%)`;
      svg.appendChild(legend);
    }

    // Drawdown trough subplot
    svg.appendChild(svgEl("line", { x1: padL, y1: ddTop, x2: W - padR, y2: ddTop, stroke: "#d9e0d9" }));
    const ddPts = drawdowns.map((v, i) => `${xFor(i).toFixed(1)},${yDd(v).toFixed(1)}`);
    const ddPoly = [`${xFor(0).toFixed(1)},${ddTop}`, ...ddPts, `${xFor(drawdowns.length - 1).toFixed(1)},${ddTop}`];
    svg.appendChild(svgEl("polygon", { points: ddPoly.join(" "), fill: "rgba(146, 50, 43, 0.14)" }));
    svg.appendChild(
      svgEl("polyline", {
        points: ddPts.join(" "),
        fill: "none",
        stroke: "#92322b",
        "stroke-width": "1.5",
        "data-draw-path": "1",
      })
    );

    const ddLbl = svgEl("text", {
      x: W - padR + 8,
      y: ddTop + ddH - 2,
      fill: "#92322b",
      "font-family": "IBM Plex Mono, monospace",
      "font-size": "10",
    });
    ddLbl.textContent = `-${ddMax.toFixed(1)}% DD`;
    svg.appendChild(ddLbl);

    // Dates
    [0, cleanRows.length - 1].forEach((idx, k) => {
      const r = cleanRows[idx];
      if (!r) return;
      const t = svgEl("text", {
        x: xFor(idx).toFixed(1),
        y: H - 8,
        "text-anchor": k === 0 ? "start" : "end",
        fill: "#6c7870",
        "font-family": "IBM Plex Mono, monospace",
        "font-size": "10",
      });
      t.textContent = String(r.date || r.day || `Bar ${idx + 1}`).slice(0, 10);
      svg.appendChild(t);
    });

    if (window.TradeItMotion) window.TradeItMotion.animateSvgPaths(svg);
  }

  window.TradeItCharts = {
    renderSparkline,
    renderCandleChart,
    renderEquityChart,
  };
})();
