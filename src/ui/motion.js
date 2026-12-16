/* TradeIt Motion Engine — Kinetic Telemetry Counters + Scroll-Linked Choreography */
(function () {
  const prefersReduced =
    typeof window !== "undefined" &&
    window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const _activeAnimations = new WeakMap();
  const _currentValues = new WeakMap();

  function formatNumber(val, format) {
    const num = Number(val);
    if (!Number.isFinite(num)) return "--";
    if (format === "inr") {
      return (
        "₹" +
        num.toLocaleString("en-IN", {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })
      );
    }
    if (format === "usd") {
      return (
        "$" +
        num.toLocaleString("en-US", {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })
      );
    }
    if (format === "signed-inr") {
      const sign = num > 0 ? "+" : num < 0 ? "-" : "";
      return (
        sign +
        "₹" +
        Math.abs(num).toLocaleString("en-IN", {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })
      );
    }
    if (format === "pct") {
      return num.toFixed(2) + "%";
    }
    if (format === "dec2") {
      return num.toFixed(2);
    }
    return num.toLocaleString("en-IN");
  }

  function animateValue(el, targetValue, opts = {}) {
    if (!el) return;
    const format = opts.format || el.dataset.format || "dec2";
    const duration = prefersReduced ? 0 : opts.duration || 480;
    const target = Number(targetValue);
    if (!Number.isFinite(target)) {
      el.textContent = "--";
      return;
    }

    const prevFrame = _activeAnimations.get(el);
    if (prevFrame) cancelAnimationFrame(prevFrame);

    const startVal = _currentValues.has(el) ? _currentValues.get(el) : 0;
    if (duration <= 0 || Math.abs(target - startVal) < 0.0001) {
      _currentValues.set(el, target);
      el.textContent = formatNumber(target, format);
      return;
    }

    const cell = el.closest(".tele-cell, .kpi-card, .mini-stat, .hero-quote-box");
    if (cell && _currentValues.has(el)) {
      cell.classList.remove("flash-up", "flash-down");
      void cell.offsetWidth;
      if (target > startVal) cell.classList.add("flash-up");
      else if (target < startVal) cell.classList.add("flash-down");
      setTimeout(() => cell.classList.remove("flash-up", "flash-down"), 380);
    }

    const startTs = performance.now();
    function tick(now) {
      const elapsed = now - startTs;
      const t = Math.min(1, elapsed / duration);
      // Expo ease out for crisp mechanical telemetry settle
      const eased = t === 1 ? 1 : 1 - Math.pow(2, -10 * t);
      const val = startVal + (target - startVal) * eased;
      _currentValues.set(el, val);
      el.textContent = formatNumber(val, format);
      if (t < 1) {
        _activeAnimations.set(el, requestAnimationFrame(tick));
      } else {
        _currentValues.set(el, target);
        el.textContent = formatNumber(target, format);
        _activeAnimations.delete(el);
      }
    }
    _activeAnimations.set(el, requestAnimationFrame(tick));
  }

  function animateSvgPaths(container) {
    if (!container || prefersReduced) return;
    const paths = container.querySelectorAll("[data-draw-path]");
    paths.forEach((p, idx) => {
      if (typeof p.getTotalLength !== "function") return;
      const len = p.getTotalLength();
      if (!len || !Number.isFinite(len)) return;
      p.style.transition = "none";
      p.style.strokeDasharray = `${len}`;
      p.style.strokeDashoffset = `${len}`;
      void p.getBoundingClientRect();
      const delay = idx * 60;
      p.style.transition = `stroke-dashoffset 0.6s cubic-bezier(0.22, 1, 0.36, 1) ${delay}ms`;
      p.style.strokeDashoffset = "0";
    });
  }

  let _revealObserver = null;
  function observeReveals(root = document) {
    const targets = root.querySelectorAll(".row-stagger");
    if (!targets.length) return;

    if (prefersReduced || typeof IntersectionObserver === "undefined") {
      targets.forEach((el) => el.classList.add("is-visible"));
      return;
    }

    if (!_revealObserver) {
      _revealObserver = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            entry.target.classList.add("is-visible");
            _revealObserver.unobserve(entry.target);
          });
        },
        { threshold: 0.08, rootMargin: "0px 0px -24px 0px" }
      );
    }

    targets.forEach((el, idx) => {
      el.style.transitionDelay = `${Math.min(idx * 32, 320)}ms`;
      _revealObserver.observe(el);
    });
  }

  window.TradeItMotion = {
    animateValue,
    formatNumber,
    animateSvgPaths,
    observeReveals,
  };
})();
