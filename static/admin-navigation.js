/* Navigation mobile PUNA DIGITAL — tiroir isolé du voile */
document.addEventListener("DOMContentLoaded", () => {
  const button = document.querySelector(".admin-menu-toggle");
  const nav = document.querySelector("#admin-navigation");
  if (!button || !nav || nav.dataset.menuReady === "1") return;
  nav.dataset.menuReady = "1";
  const originalParent = nav.parentNode;
  const placeholder = document.createComment("emplacement original du menu administration");
  originalParent.insertBefore(placeholder, nav);
  let portaled = false;

  const backdrop = document.createElement("button");
  backdrop.type = "button";
  backdrop.className = "admin-nav-backdrop";
  backdrop.setAttribute("aria-label", "Fermer le menu d’administration");
  backdrop.tabIndex = -1;
  document.body.appendChild(backdrop);

  const heading = document.createElement("div");
  heading.className = "admin-nav-heading";
  const copy = document.createElement("div");
  const eyebrow = document.createElement("span");
  eyebrow.textContent = "ESPACE SÉCURISÉ";
  const title = document.createElement("strong");
  title.textContent = "Navigation principale";
  copy.append(eyebrow, title);
  const closeButton = document.createElement("button");
  closeButton.type = "button";
  closeButton.className = "admin-nav-close";
  closeButton.setAttribute("aria-label", "Fermer le menu");
  closeButton.textContent = "×";
  heading.append(copy, closeButton);
  nav.prepend(heading);
  const searchWrap = document.querySelector("#punaGlobalSearchWrap");
  const searchPlaceholder = searchWrap ? document.createComment("emplacement de la recherche globale") : null;
  if (searchWrap) searchWrap.parentNode.insertBefore(searchPlaceholder, searchWrap);
  const moveSearchToMenu = () => {
    if (searchWrap && searchWrap.parentNode !== nav) nav.insertBefore(searchWrap, heading.nextSibling);
  };
  const restoreSearchToTopbar = () => {
    if (searchWrap && searchPlaceholder?.parentNode) searchPlaceholder.parentNode.insertBefore(searchWrap, searchPlaceholder);
  };

  const moveToLayer = () => {
    if (window.innerWidth > 760) return;
    moveSearchToMenu();
    if (portaled) return;
    document.body.appendChild(nav);
    portaled = true;
  };
  const restoreToSidebar = () => {
    restoreSearchToTopbar();
    if (!portaled) return;
    placeholder.parentNode?.insertBefore(nav, placeholder);
    portaled = false;
  };
  const isOpen = () => button.getAttribute("aria-expanded") === "true";
  const close = (restoreFocus = false) => {
    nav.classList.remove("admin-nav-open");
    backdrop.classList.remove("is-visible");
    document.body.classList.remove("admin-menu-open");
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-label", "Ouvrir le menu");
    if (restoreFocus) button.focus({ preventScroll: true });
  };
  const open = () => {
    moveToLayer();
    nav.classList.add("admin-nav-open");
    backdrop.classList.add("is-visible");
    document.body.classList.add("admin-menu-open");
    button.setAttribute("aria-expanded", "true");
    button.setAttribute("aria-label", "Fermer le menu");
    closeButton.focus({ preventScroll: true });
  };

  button.addEventListener("click", event => {
    event.preventDefault(); event.stopPropagation();
    isOpen() ? close() : open();
  });
  closeButton.addEventListener("click", () => close(true));
  backdrop.addEventListener("click", () => close(true));
  nav.querySelectorAll("a").forEach(link => link.addEventListener("click", () => close()));
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && isOpen()) close(true);
    if (event.key === "Tab" && isOpen()) {
      const items = [...nav.querySelectorAll('a[href],button:not([disabled])')];
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
  });
  window.addEventListener("resize", () => {
    if (window.innerWidth > 760) { close(); restoreToSidebar(); }
    else moveToLayer();
  });
  window.addEventListener("pageshow", () => close());
  if (window.innerWidth <= 760) moveToLayer();

  // Navigation horizontale sur ordinateur : ouverture au survol, fermeture en quittant le menu.
  const desktopNavigation = document.querySelector(".admin-top-navigation");
  if (desktopNavigation) {
    const desktopQuery = window.matchMedia("(min-width: 761px) and (hover: hover)");
    const desktopMenus = [...desktopNavigation.querySelectorAll(".admin-top-menu")];
    const closeDesktopMenus = except => desktopMenus.forEach(menu => {
      if (menu !== except) menu.removeAttribute("open");
    });
    const enableDesktopHover = () => {
      if (!desktopQuery.matches) {
        desktopMenus.forEach(menu => menu.removeAttribute("open"));
        return;
      }
      desktopMenus.forEach(menu => {
        if (menu.dataset.hoverReady === "1") return;
        menu.dataset.hoverReady = "1";
        menu.addEventListener("pointerenter", () => {
          closeDesktopMenus(menu);
          menu.setAttribute("open", "");
        });
        menu.addEventListener("pointerleave", () => menu.removeAttribute("open"));
        menu.addEventListener("focusin", () => {
          closeDesktopMenus(menu);
          menu.setAttribute("open", "");
        });
        menu.addEventListener("focusout", event => {
          if (!menu.contains(event.relatedTarget)) menu.removeAttribute("open");
        });
        const summary = menu.querySelector(":scope > summary");
        summary?.addEventListener("click", event => {
          if (desktopQuery.matches) {
            event.preventDefault();
            closeDesktopMenus(menu);
            menu.setAttribute("open", "");
          }
        });
      });
    };
    enableDesktopHover();
    desktopQuery.addEventListener?.("change", enableDesktopHover);
    desktopNavigation.addEventListener("pointerleave", () => closeDesktopMenus(null));
  }
  document.querySelectorAll("[data-page-history]").forEach(control => control.addEventListener("click", () => { const direction=control.dataset.pageHistory; if(direction==="back"){ if(window.history.length>1) window.history.back(); else window.location.assign("/gestion"); } else if(direction==="forward" && window.history.length>1) window.history.forward(); }));
});
