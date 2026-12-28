/* Navigation mobile PUNA DIGITAL — panneau et voile indépendants */
(() => {
  const init = () => {
    const toggle = document.querySelector(".mobile-menu-toggle");
    const nav = document.getElementById("public-navigation");
    if (!toggle || !nav || nav.dataset.menuReady === "1") return;
    nav.dataset.menuReady = "1";
    // Le tiroir mobile doit être hors de l’en-tête, le menu bureau à l’intérieur.
    const slot = document.createComment("navigation publique");
    nav.before(slot);
    const viewport = matchMedia("(max-width: 1000px)");
    const placeMenu = () => {
      if (viewport.matches) document.body.appendChild(nav);
      else slot.after(nav);
    };
    placeMenu();

    const backdrop = document.createElement("button");
    backdrop.type = "button";
    backdrop.className = "public-menu-backdrop";
    backdrop.setAttribute("aria-label", "Fermer le menu");
    backdrop.tabIndex = -1;
    document.body.appendChild(backdrop);

    const heading = document.createElement("div");
    heading.className = "public-nav-heading";
    heading.innerHTML = '<img src="/identite/logo/primary" width="42" height="42" alt=""><strong>PUNA DIGITAL</strong><button type="button" class="public-nav-close" aria-label="Fermer le menu"><span aria-hidden="true">×</span></button>';
    nav.prepend(heading);
    nav.querySelectorAll('details').forEach(group => {
      group.addEventListener('toggle', () => {
        if (!group.open || !viewport.matches) return;
        nav.querySelectorAll('details[open]').forEach(other => { if (other !== group) other.open=false; });
      });
    });
    const closeButton = heading.querySelector(".public-nav-close");
    const desktop = () => window.matchMedia("(min-width: 1001px) and (hover: hover)").matches;
    nav.querySelectorAll(".public-nav-group").forEach(group => {
      group.addEventListener("pointerenter", () => { if (desktop()) group.open = true; });
      group.addEventListener("pointerleave", () => { if (desktop()) group.open = false; });
      group.addEventListener("keydown", event => {
        if (event.key === "Escape") { group.open = false; group.querySelector("summary")?.focus(); }
      });
    });
    const mobile = () => window.matchMedia("(max-width: 1000px)").matches;
    const isOpen = () => toggle.getAttribute("aria-expanded") === "true";

    const close = (restoreFocus = false) => {
      nav.classList.remove("open");
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-label", "Ouvrir le menu");
      backdrop.classList.remove("is-visible");
      backdrop.style.setProperty("display", "none", "important");
      nav.removeAttribute("style");
      backdrop.removeAttribute("style");
      document.body.classList.remove("menu-open");
      document.documentElement.classList.remove("menu-open");
      if (restoreFocus && mobile()) toggle.focus({ preventScroll: true });
    };

    const open = () => {
      if (!mobile()) return;
      nav.classList.add("open");
      toggle.setAttribute("aria-expanded", "true");
      toggle.setAttribute("aria-label", "Fermer le menu");
      backdrop.classList.add("is-visible");
      backdrop.style.setProperty("display", "block", "important");
      backdrop.style.setProperty("position", "fixed", "important");
      backdrop.style.setProperty("inset", "0", "important");
      backdrop.style.setProperty("z-index", "2147483000", "important");
      backdrop.style.setProperty("background", "rgba(4,13,32,.62)", "important");
      backdrop.style.setProperty("border", "0", "important");
      backdrop.style.setProperty("padding", "0", "important");
      backdrop.style.setProperty("width", "100%", "important");
      backdrop.style.setProperty("height", "100%", "important");
      nav.style.setProperty("position", "fixed", "important");
      nav.style.setProperty("z-index", "2147483001", "important");
      nav.style.setProperty("top", "0", "important");
      nav.style.setProperty("bottom", "0", "important");
      nav.style.setProperty("left", "0", "important");
      nav.style.setProperty("right", "auto", "important");
      nav.style.setProperty("width", "min(86vw, 360px)", "important");
      nav.style.setProperty("height", "100dvh", "important");
      nav.style.setProperty("display", "flex", "important");
      nav.style.setProperty("visibility", "visible", "important");
      nav.style.setProperty("opacity", "1", "important");
      nav.style.setProperty("pointer-events", "auto", "important");
      nav.style.setProperty("transform", "translateX(0)", "important");

      nav.style.setProperty("flex-direction", "column", "important");
      document.body.classList.add("menu-open");
      document.documentElement.classList.add("menu-open");
      closeButton.focus({ preventScroll: true });
    };

    toggle.addEventListener("click", event => {
      event.preventDefault();
      event.stopPropagation();
      isOpen() ? close() : open();
    });
    closeButton.addEventListener("click", () => close(true));
    backdrop.addEventListener("click", () => close(true));
    nav.querySelectorAll("a").forEach(link => link.addEventListener("click", () => close()));
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && isOpen()) close(true);
      if (event.key === "Tab" && isOpen()) {
        const focusables = [...nav.querySelectorAll('a[href],summary,select,button:not([disabled])')].filter(el=>el.getClientRects().length);
        if (!focusables.length) return;
        const first = focusables[0], last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    });
    viewport.addEventListener("change", () => {
      close();
      nav.querySelectorAll("details").forEach(item => item.open = false);
      placeMenu();
    });
    window.addEventListener("pageshow", () => close());
    close();
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init, { once: true });
  else init();
})();
