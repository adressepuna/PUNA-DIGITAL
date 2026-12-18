/* PUNA DIGITAL — progression de chargement et transitions de navigation */
(() => {
  const screen = document.getElementById("puna-loading-screen");
  if (!screen || screen.dataset.ready === "1") return;
  screen.dataset.ready = "1";
  const fill = screen.querySelector(".puna-loader-fill");
  const status = screen.querySelector(".puna-loader-status");
  let progress = 8, timer = null, watchdog = null, cycle = 0, startedAt = Date.now(), finished = false;
  const walker = screen.querySelector(".puna-loader-leopard");
  const setProgress = value => {
    progress = Math.min(100, Math.max(0, value));
    fill.style.width = progress + "%";
    screen.style.setProperty("--puna-progress", progress + "%");
    const track = screen.querySelector(".puna-loader-track");
    if (track) track.setAttribute("aria-valuenow", String(Math.round(progress)));
    if (walker) walker.setAttribute("aria-label", "Léopard : " + Math.round(progress) + "%");
  };
  const show = (message = "Préparation de votre espace…") => {
    finished = false; startedAt = Date.now(); cycle++;
    clearTimeout(watchdog); watchdog=setTimeout(hide,18000);
    screen.classList.remove("is-leaving");
    screen.setAttribute("aria-hidden","false");
    setProgress(8);
    status.textContent = message;
    if (timer) clearInterval(timer);
    timer = setInterval(() => {
      if (progress < 88) {
        setProgress(progress + Math.max(1, Math.round((88-progress)*.09)));
      }
    }, 180);
  };
  const hide = () => {
    if (finished) return;
    finished = true;
    if (timer) clearInterval(timer);
    clearTimeout(watchdog);
    const currentCycle=cycle;
    setProgress(100);
    status.textContent = "Votre espace est prêt";
    const delay = Math.max(0, 720 - (Date.now()-startedAt));
    setTimeout(() => {
      if(currentCycle!==cycle)return;
      screen.classList.add("is-leaving");
      screen.setAttribute("aria-hidden","true");
    }, delay + 220);
  };
  show();
  if (document.readyState === "complete") hide();
  else window.addEventListener("load", hide, {once:true});
  setTimeout(() => { if (!finished) hide(); }, 4500);

  document.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (link.target === "_blank" || link.hasAttribute("download")) return;
    const href = link.getAttribute("href") || "";
    if (!href || href.startsWith("#") || /^(mailto:|tel:|javascript:)/i.test(href)) return;
    let destination;
    try { destination = new URL(link.href, location.href); } catch (_) { return; }
    if (destination.origin !== location.origin) return;
    if (destination.pathname === location.pathname && destination.search === location.search && destination.hash) return;
    queueMicrotask(()=>{if(!event.defaultPrevented)show("Ouverture de la rubrique…");});
  }, true);

  document.addEventListener("submit", event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || form.target === "_blank") return;
    // Les formulaires envoyés en AJAX (notamment l'assistant) ne changent pas de page.
    // Ne jamais afficher le préchargeur global pour eux : leur réponse est rendue dans le panneau.
    if (form.id === "punaAssistForm" || form.dataset.noLoader === "true" || form.hasAttribute("data-ajax")) return;
    queueMicrotask(()=>{if(!event.defaultPrevented)show("Traitement de votre demande…");});
  }, true);

  window.addEventListener("pageshow", event => {
    if (event.persisted) {
      clearInterval(timer);clearTimeout(watchdog);finished=true;cycle++;
      screen.classList.add("is-leaving");
      screen.setAttribute("aria-hidden","true");
    }
  });
})();
