/* TradeIt Motion Engine — Value Feedback + Scroll-Linked Choreography */
(function () {
  const prefersReduced =
    typeof window !== "undefined" &&
    window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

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
    const previous = _currentValues.get(el);
    const target = Number(targetValue);
    if (targetValue == null || targetValue === "" || !Number.isFinite(target)) {
      el.textContent = "--";
      _currentValues.delete(el);
      return;
    }
    // Keep the exact amount readable throughout the transition.
    el.textContent = formatNumber(target, format);
    _currentValues.set(el, target);
    if (!prefersReduced && previous !== target && el.animate) {
      el.animate([
        {opacity:0.6, transform:"translateY(4px)"},
        {opacity:1, transform:"translateY(0)"}
      ], {duration:opts.duration ?? 300, easing:"ease-out"});
    }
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
