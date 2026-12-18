/* PUNA DIGITAL — shared, non-blocking navigation feedback. */
(() => {
  const screen = document.getElementById("puna-loading-screen");
  if (!screen || screen.dataset.ready === "1") return;
  screen.dataset.ready = "1";
  let progress = 8, timer, watchdog, fade, first, cycle = 0, active = false, phase = "";
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const setProgress = value => {
    progress = Math.max(0, Math.min(100, value));
    screen.style.setProperty("--puna-progress", progress + "%");
  };
  const clearTimers = () => {
    clearInterval(timer); clearTimeout(watchdog); clearTimeout(fade); clearTimeout(first);
  };
  const release = (complete = false, immediate = false) => {
    clearTimers();
    if (!active) return;
    active = false;
    const current = ++cycle;
    if (complete) setProgress(100);
    const finish = () => {
      if (cycle !== current) return;
      screen.classList.add("is-leaving");
      screen.setAttribute("aria-hidden", "true");
      fade = setTimeout(() => { if (cycle === current) screen.hidden = true; }, reduceMotion.matches ? 0 : 180);
    };
    if (immediate) {
      screen.classList.remove("is-leaving");
      screen.hidden = true;
      screen.setAttribute("aria-hidden", "true");
    } else if (complete && !reduceMotion.matches) fade = setTimeout(finish, 160);
    else finish();
  };
  const show = (kind) => {
    clearTimers(); cycle++; phase = kind; active = true;
    screen.hidden = false;
    screen.setAttribute("aria-hidden", "false");
    screen.classList.remove("is-leaving");
    setProgress(reduceMotion.matches ? 35 : 8);
    if (!reduceMotion.matches) timer = setInterval(() => {
      if (progress < 88) setProgress(Math.min(88, progress + Math.max(1, (88 - progress) * .08)));
    }, 180);
    // Slow requests or browser-intercepted downloads must never block the page.
    watchdog = setTimeout(() => release(false, true), kind === "initial" ? 7000 : 12000);
  };
  if (document.readyState !== "complete") {
    first = setTimeout(() => show("initial"), 180);
    window.addEventListener("load", () => {
      clearTimeout(first);
      if (active && phase === "initial") release(true);
    }, {once:true});
  }
  document.addEventListener("click", event => {
    const link = event.target instanceof Element && event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if ((link.target && link.target !== "_self") || link.hasAttribute("download") || link.dataset.noLoader === "true") return;
    const href = link.getAttribute("href") || "";
    if (!href || href.startsWith("#") || /^(mailto:|tel:|javascript:)/i.test(href)) return;
    let url;
    try { url = new URL(link.href, location.href); } catch (_) { return; }
    if (url.origin !== location.origin || /\.(pdf|xlsx?|csv|zip|docx?|jpg|jpeg|png|mp4)$/i.test(url.pathname)) return;
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return;
    if (/\/(download|export|telecharger|imprimer)(\/|$)/i.test(url.pathname)) return;
    queueMicrotask(() => { if (!event.defaultPrevented) show("navigation"); });
  }, true);
  document.addEventListener("submit", event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || (form.target && form.target !== "_self")) return;
    if (event.submitter?.formTarget && event.submitter.formTarget !== "_self") return;
    if (form.id === "punaAssistForm" || form.dataset.noLoader === "true" || form.hasAttribute("data-ajax")) return;
    queueMicrotask(() => { if (!event.defaultPrevented) show("form"); });
  }, true);
  window.addEventListener("pageshow", event => {
    if (event.persisted) { release(false, true); screen.hidden = true; screen.setAttribute("aria-hidden","true"); }
  });
})();
