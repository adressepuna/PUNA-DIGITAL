// No stored pages or replay of form submissions.
const fallback = `<!doctype html>
<html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Connexion interrompue · PUNA DIGITAL</title>
<style>
body{margin:0;display:grid;place-items:center;min-height:100vh;min-height:100svh;font:16px/1.55 system-ui;color:#102b67;background:repeating-radial-gradient(circle at 8% 14%,transparent 0 44px,#2655951b 45px 46px,transparent 47px 65px),
             repeating-radial-gradient(circle at 95% 88%,transparent 0 66px,#26559517 67px 68px,transparent 69px 94px),
             linear-gradient(42deg,transparent 14%,#26559512 14.2% 14.5%,transparent 14.7% 81%,#26559512 81.2% 81.5%,transparent 81.7%), linear-gradient(145deg,#e0ebfa,#f6f9fe 48%,#dae7f8) !important;}
main{width:min(26rem,82vw);padding:2rem 0;text-align:center}
strong{letter-spacing:.13em;font-size:.88rem}
h1{font-size:clamp(1.55rem,6vw,2rem);line-height:1.2;margin:1rem 0}
p{color:#324866;min-height:3.1em}
button{font:inherit;font-weight:700;color:white;background:#103993;border:none;border-radius:14px;padding:.85rem 2rem;cursor:pointer}
a{display:block;color:#103993;padding:1rem}
svg{display:block;margin:0 auto 1rem;background:#102b67;border-radius:50%;padding:16px}
</style>
<main>
<svg width="40" height="40" viewBox="0 0 40 40" aria-hidden="true" fill="none" stroke="#ffda55" stroke-width="3" stroke-linecap="round"><path d="M4 14Q20 0 36 14M10 21Q20 12 30 21M16 28Q20 24 24 28M20 34v.2"/></svg>
<strong>PUNA DIGITAL</strong><h1>Connexion interrompue</h1>
<p role="status">La page se rouvrira automatiquement dès que la connexion sera rétablie.</p>
<button type="button">Réessayer</button><a href="/">Retour à l’accueil</a>
</main>
<script>
let timer, busy=false, delay=5000;
const statusText=document.querySelector('p');
async function retry(){
  if(busy)return;
  clearTimeout(timer);
  busy=true;
  statusText.textContent='Vérification de la connexion…';
  const controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),9000);
  try{
    const response=await fetch('/puna-sw.js',{cache:'no-store',signal:controller.signal,redirect:'error'});
    if(response.ok && response.headers.get('content-type')?.includes('javascript')){
      location.reload();
      return;
    }
  }catch{}finally{clearTimeout(timeout)}
  busy=false;
  statusText.textContent='Connexion toujours indisponible. Nouvelle tentative dans '+delay/1000+' secondes.';
  timer=setTimeout(retry,delay);
  delay=Math.min(delay*2,30000);
}
document.querySelector('button').onclick=retry;
window.addEventListener('online',retry);
timer=setTimeout(retry,3000);
</script></html>`;
self.addEventListener('install',event=>event.waitUntil(self.skipWaiting()));
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.mode !== 'navigate' || req.method !== 'GET' || new URL(req.url).origin !== self.location.origin) return;
  event.respondWith(fetch(req).catch(() => new Response(fallback,
    {status:503, headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}})));
});
