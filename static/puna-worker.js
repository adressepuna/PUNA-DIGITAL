// Never cache account pages, forms, payments or personal records.
self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.mode !== 'navigate' || req.method !== 'GET' || new URL(req.url).origin !== self.location.origin) return;
  event.respondWith(fetch(req).catch(() => new Response(
    '<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>PUNA DIGITAL</title><main style="max-width:30rem;margin:15vh auto;padding:24px;font:16px/1.6 system-ui;color:#102b67"><h1>PUNA DIGITAL</h1><p>Connexion indisponible. Vérifiez votre réseau puis actualisez la page.</p><a href="/">Retour à l’accueil</a></main></html>',
    {status:503, headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}}
  )));
});
