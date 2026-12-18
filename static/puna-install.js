(() => {
  const open = document.getElementById('puna-install');
  const guide = document.getElementById('puna-install-guide');
  if (!open || !guide) return;
  const install = document.getElementById('install-now');
  const status = document.getElementById('install-state');
  const ua = navigator.userAgent;
  const device = /iPad|iPhone|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)
    ? 'ios' : /Android/.test(ua) ? 'android' : 'desktop';
  guide.querySelector('[data-device="' + device + '"]').open = true;
  let pending;
  const installed = () => {
    pending = null;
    install.hidden = true;
    open.hidden = true;
    status.textContent = 'PUNA DIGITAL est installée sur cet appareil.';
  };
  if (matchMedia('(display-mode: standalone)').matches || navigator.standalone) installed();
  else open.hidden = false;
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    pending = event;
    install.hidden = false;
  });
  window.addEventListener('appinstalled', installed);
  open.addEventListener('click', () => {
    if (guide.showModal) guide.showModal();
    else guide.setAttribute('open','');
  });
  guide.querySelector('form').addEventListener('submit', event => {
    event.preventDefault();
    if (guide.close) guide.close();
    else guide.removeAttribute('open');
  });
  install.addEventListener('click', async () => {
    if (!pending) return;
    const prompt = pending;
    pending = null;
    install.hidden = true;
    try {
      await prompt.prompt();
      const choice = await prompt.userChoice;
      if (choice.outcome === 'dismissed') status.textContent = 'Installation annulée. Vous pouvez utiliser les étapes ci-dessous.';
    } catch {
      status.textContent = 'Utilisez le menu de votre navigateur en suivant les étapes ci-dessous.';
    }
  });
  if ('serviceWorker' in navigator && window.isSecureContext)
    navigator.serviceWorker.register('/puna-sw.js').catch(() => {});
})();
