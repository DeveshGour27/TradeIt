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
    const targets = root.querySelectorAll("[data-reveal], .row-stagger, [data-scroll-rule]");
    if (!targets.length) return;

    if (prefersReduced || typeof IntersectionObserver === "undefined") {
      targets.forEach((el) => {
        el.classList.add("is-visible");
        if (el.hasAttribute("data-scroll-rule")) el.classList.add("drawn");
      });
      return;
    }

    if (!_revealObserver) {
      _revealObserver = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            const el = entry.target;
            if (el.hasAttribute("data-scroll-rule")) {
              el.classList.add("drawn");
            } else {
              el.classList.add("is-visible");
              const drawHolder = el.querySelector("svg");
              if (drawHolder && !drawHolder.dataset.drawnOnce) {
                drawHolder.dataset.drawnOnce = "1";
                animateSvgPaths(drawHolder);
              }
            }
            _revealObserver.unobserve(el);
          });
        },
        { threshold: 0.08, rootMargin: "0px 0px -24px 0px" }
      );
    }

    targets.forEach((el, idx) => {
      if (el.classList.contains("row-stagger")) {
        el.style.transitionDelay = `${Math.min(idx * 32, 320)}ms`;
      }
      _revealObserver.observe(el);
    });
  }

  function updateNavActiveBar(activeSectionId) {
    const nav = document.getElementById("top-nav");
    const bar = document.getElementById("nav-active-bar");
    if (!nav || !bar) return;
    const links = Array.from(nav.querySelectorAll(".nav-link"));
    let activeLink = links.find((l) => l.dataset.section === activeSectionId) || links[0];
    links.forEach((l) => l.classList.toggle("active", l === activeLink));
    if (activeLink) {
      bar.style.width = `${activeLink.offsetWidth}px`;
      bar.style.transform = `translateX(${activeLink.offsetLeft}px)`;
    }
  }

  function initScrollChoreography() {
    const rail = document.getElementById("scroll-rail-fill");
    const shiftNodes = Array.from(document.querySelectorAll("[data-scroll-shift]"));
    const yParallaxNodes = Array.from(document.querySelectorAll("[data-scroll-y]"));
    const ruleNodes = Array.from(document.querySelectorAll("[data-scroll-rule]"));
    const sectionBlocks = Array.from(document.querySelectorAll("[data-section-block]"));

    let smoothRatio = 0;
    let targetRatio = 0;
    let rafPending = false;

    function computeScroll() {
      const doc = document.documentElement;
      const maxScroll = Math.max(1, doc.scrollHeight - window.innerHeight);
      targetRatio = Math.min(1, Math.max(0, window.scrollY / maxScroll));

      // Active nav section tracking
      const probeY = window.scrollY + 180;
      let currentSec = "terminal";
      for (const sec of sectionBlocks) {
        if (sec.offsetTop <= probeY) {
          currentSec = sec.dataset.sectionBlock || currentSec;
        }
      }
      updateNavActiveBar(currentSec);

      if (prefersReduced) {
        if (rail) rail.style.transform = `scaleX(${targetRatio})`;
        ruleNodes.forEach((r) => { r.style.transform = "scaleX(1)"; });
        return;
      }

      if (!rafPending) {
        rafPending = true;
        requestAnimationFrame(stepFrame);
      }
    }

    function stepFrame() {
      rafPending = false;
      smoothRatio += (targetRatio - smoothRatio) * 0.24;
      if (Math.abs(targetRatio - smoothRatio) < 0.0008) smoothRatio = targetRatio;

      if (rail) {
        rail.style.transform = `scaleX(${smoothRatio.toFixed(4)})`;
      }

      const vh = window.innerHeight || 800;
      for (const node of shiftNodes) {
        const amp = Number(node.dataset.scrollShift || 10);
        const rect = node.getBoundingClientRect();
        const centerOffset = (rect.top + rect.height / 2 - vh * 0.5) / vh;
        const clamped = Math.max(-1, Math.min(1, centerOffset));
        const tx = clamped * amp;
        node.style.transform = `translate3d(${tx.toFixed(2)}px, 0, 0)`;
      }

      for (const yNode of yParallaxNodes) {
        const amp = Number(yNode.dataset.scrollY || 12);
        const rect = yNode.getBoundingClientRect();
        const centerOffset = (rect.top + rect.height / 2 - vh * 0.5) / vh;
        const clamped = Math.max(-1, Math.min(1, centerOffset));
        const ty = clamped * amp;
        yNode.style.transform = `translate3d(0, ${ty.toFixed(2)}px, 0)`;
      }

      for (const rule of ruleNodes) {
        const rect = rule.getBoundingClientRect();
        // Continuously scrub horizontal rule width from 0.15 to 1.0 as it rises into view
        const enterProgress = Math.max(0.15, Math.min(1, (vh * 0.96 - rect.top) / (vh * 0.45)));
        rule.style.transform = `scaleX(${enterProgress.toFixed(3)})`;
      }

      if (Math.abs(targetRatio - smoothRatio) >= 0.0008) {
        rafPending = true;
        requestAnimationFrame(stepFrame);
      }
    }

    const navLinks = Array.from(document.querySelectorAll("#top-nav .nav-link"));
    navLinks.forEach((link) => {
      link.addEventListener("click", () => {
        if (link.dataset.section) updateNavActiveBar(link.dataset.section);
      });
    });

    window.addEventListener("scroll", computeScroll, { passive: true });
    window.addEventListener("resize", () => {
      computeScroll();
      const active = document.querySelector(".nav-link.active");
      updateNavActiveBar(active ? active.dataset.section : "terminal");
    });

    computeScroll();
    observeReveals(document);
  }

  window.TradeItMotion = {
    animateValue,
    formatNumber,
    animateSvgPaths,
    observeReveals,
    initScrollChoreography,
    updateNavActiveBar,
  };
})();
