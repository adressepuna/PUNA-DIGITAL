/* Navigation publique PUNA DIGITAL — panneau mobile stable */
document.addEventListener("DOMContentLoaded", () => {
  const toggle = document.querySelector(".mobile-menu-toggle");
  const nav = document.getElementById("public-navigation");
  if (!toggle || !nav) return;

  const isOpen = () => toggle.getAttribute("aria-expanded") === "true";
  const close = () => {
    nav.classList.remove("open");
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-label", "Ouvrir le menu");
    document.body.classList.remove("menu-open");
  };
  const open = () => {
    nav.classList.add("open");
    toggle.setAttribute("aria-expanded", "true");
    toggle.setAttribute("aria-label", "Fermer le menu");
    document.body.classList.add("menu-open");
  };

  toggle.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (isOpen()) close(); else open();
  });

  const adminLogin = document.querySelector(".header-admin-login");
  if (adminLogin) adminLogin.addEventListener("click", () => adminLogin.blur());

  nav.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", (event) => {
      const href = link.getAttribute("href") || "";
      close();
      const match = href.match(/^\/(?:#)([A-Za-z0-9_-]+)$/) || href.match(/^#([A-Za-z0-9_-]+)$/);
      if (match) {
        const target = document.getElementById(match[1]);
        if (target) {
          event.preventDefault();
          history.pushState(null, "", "/#" + match[1]);
          target.scrollIntoView({behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start"});
        }
      }
    });
  });

  document.addEventListener("click", (event) => {
    if (isOpen() && !nav.contains(event.target) && !toggle.contains(event.target)) close();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && isOpen()) {
      close();
      toggle.focus();
    }
  });
  window.addEventListener("resize", () => {
    if (window.innerWidth > 1000) close();
  });
});
