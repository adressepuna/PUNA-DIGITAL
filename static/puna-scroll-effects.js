/* PUNA DIGITAL — interactions de liste et effets de défilement premium */
(() => {
  const ready = () => {
    document.querySelectorAll("[data-member-accordion]").forEach(group => {
      if (group.dataset.accordionReady === "1") return;
      group.dataset.accordionReady = "1";
      const items = [...group.querySelectorAll("[data-member-item]")];
      const toggle = group.querySelector("[data-accordion-toggle]");
      if (toggle) {
        const sync = () => {
          const allOpen = items.length > 0 && items.every(item => item.open);
          toggle.setAttribute("aria-expanded", String(allOpen));
          toggle.textContent = allOpen ? "Tout réduire" : "Tout développer";
        };
        toggle.addEventListener("click", () => {
          const openNext = !items.every(item => item.open);
          items.forEach(item => { item.open = openNext; });
          sync();
        });
        items.forEach(item => item.addEventListener("toggle", sync));
        sync();
      }
    });


    const bulkForm = document.querySelector("#bulkMembershipActions");
    const selectAll = document.querySelector("[data-select-all-members]");
    if (bulkForm && selectAll) {
      const checks = [...document.querySelectorAll('input[name="member_ids"][form="bulkMembershipActions"]')];
      const sync = () => {
        const selected = checks.filter(input => input.checked).length;
        selectAll.textContent = selected === checks.length && checks.length ? "Tout désélectionner" : "Tout sélectionner";
      };
      selectAll.addEventListener("click", () => {
        const next = !checks.every(input => input.checked);
        checks.forEach(input => { input.checked = next; });
        sync();
      });
      checks.forEach(input => input.addEventListener("change", sync));
      sync();
    }

    const root = document.documentElement;
    const bars = [...document.querySelectorAll("body > .public-header, .app-shell > .sidebar, .main > .topbar, .main > .admin-top-navigation")];
    if (bars.length) {
      const line = document.createElement("div");
      line.className = "puna-reading-line";
      line.setAttribute("aria-hidden", "true");
      document.body.append(line);
      root.classList.add("puna-fixed");
      let frame = 0;
      const update = () => {
        frame = 0;
        const range = root.scrollHeight - root.clientHeight;
        const progress = range > 0 ? Math.max(0, Math.min(1, scrollY / range)) : 0;
        root.classList.toggle("puna-elevated", scrollY > 12);
        line.style.transform = "scaleX(" + progress + ")";
      };
      const schedule = () => { if (!frame) frame = requestAnimationFrame(update); };
      const measure = () => {
        const heights = bars.map(bar => bar.getBoundingClientRect().height);
        let total = 0;
        bars.forEach((bar,i) => {
          bar.style.setProperty("--bar-top", total + "px");
          total += heights[i];
        });
        root.style.setProperty("--puna-bars", total + "px");
        schedule();
      };
      measure();
      if ("ResizeObserver" in window) {
        const observer = new ResizeObserver(measure);
        bars.forEach(bar => observer.observe(bar));
        new ResizeObserver(schedule).observe(document.body);
      }
      window.addEventListener("resize", measure, {passive:true});
      window.addEventListener("pageshow", measure);
      window.addEventListener("scroll", schedule, {passive:true});
    }

    const candidates = document.querySelectorAll(
      ".public-section,.section-head,.panel,.control-kpi,.module-card,.stat-card,.member-accordion,.premium-form,.public-news-card,.public-doc-card,.public-event-card,.leadership-card"
    );
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!reducedMotion && "IntersectionObserver" in window) {
      const observer = new IntersectionObserver(entries => {
        entries.forEach(entry => {
          if (entry.isIntersecting) {
            entry.target.classList.add("puna-revealed");
            observer.unobserve(entry.target);
          }
        });
      }, { threshold: 0.08, rootMargin: "0px 0px -32px 0px" });
      candidates.forEach((element, index) => {
        if (element.classList.contains("puna-reveal-ready")) return;
        element.classList.add("puna-reveal-ready");
        element.style.setProperty("--puna-reveal-delay", Math.min(index % 5, 4) * 45 + "ms");
        observer.observe(element);
      });
    }
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready, { once: true });
  else ready();
})();
