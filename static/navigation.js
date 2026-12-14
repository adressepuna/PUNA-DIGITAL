/* Navigation mobile PUNA DIGITAL — tiroir fiable et accessible */
(() => {
  const init = () => {
    const toggle = document.querySelector(".mobile-menu-toggle");
    const nav = document.getElementById("public-navigation");
    if (!toggle || !nav || nav.dataset.menuReady === "1") return;
    nav.dataset.menuReady = "1";
    /* Sortir le tiroir de l’en-tête pour éviter tout contexte d’empilement parent. */
    document.body.appendChild(nav);

    const backdrop = document.createElement("button");
    backdrop.type = "button";
    backdrop.className = "public-menu-backdrop";
    backdrop.setAttribute("aria-label", "Fermer le menu");
    backdrop.tabIndex = -1;
    document.body.appendChild(backdrop);

    const heading = document.createElement("div");
    heading.className = "public-nav-heading";
    heading.innerHTML = '<div><span class="public-nav-eyebrow">NAVIGATION OFFICIELLE</span><strong>Explorer le PUNA</strong></div><button type="button" class="public-nav-close" aria-label="Fermer le menu"><span aria-hidden="true">×</span></button>';
    nav.prepend(heading);
    const closeButton = heading.querySelector(".public-nav-close");

    const isOpen = () => toggle.getAttribute("aria-expanded") === "true";
    const close = (restoreFocus = false) => {
      nav.classList.remove("open");
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-label", "Ouvrir le menu");
      backdrop.classList.remove("is-visible");
      document.body.classList.remove("menu-open");
      if (restoreFocus) toggle.focus({ preventScroll: true });
    };
    const open = () => {
      nav.classList.add("open");
      toggle.setAttribute("aria-expanded", "true");
      toggle.setAttribute("aria-label", "Fermer le menu");
      backdrop.classList.add("is-visible");
      document.body.classList.add("menu-open");
      closeButton.focus({ preventScroll: true });
    };

    toggle.addEventListener("click", event => {
      event.preventDefault();
      event.stopPropagation();
      isOpen() ? close() : open();
    });
    closeButton.addEventListener("click", () => close(true));
    backdrop.addEventListener("click", () => close(true));
    nav.querySelectorAll("a").forEach(link => {
      link.addEventListener("click", () => close());
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && isOpen()) close(true);
      if (event.key === "Tab" && isOpen()) {
        const focusables = [...nav.querySelectorAll('a[href],button:not([disabled])')];
        if (!focusables.length) return;
        const first = focusables[0], last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    });
    window.addEventListener("resize", () => { if (window.innerWidth > 1000) close(); });
    window.addEventListener("pageshow", () => close());
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init, { once: true });
  else init();
})();
