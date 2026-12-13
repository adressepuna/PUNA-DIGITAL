const CACHE='puna-adhesion-shell-v1';
self.addEventListener('install',event=>event.waitUntil((async()=>{const c=await caches.open(CACHE);try{await c.add('/adhesion');}catch(_){} self.skipWaiting();})()));
self.addEventListener('activate',event=>event.waitUntil((async()=>{const keys=await caches.keys();await Promise.all(keys.filter(k=>k!==CACHE).map(k=>caches.delete(k)));await self.clients.claim();})()));
self.addEventListener('fetch',event=>{const u=new URL(event.request.url);if(event.request.method!=='GET'||u.origin!==location.origin)return;
 if(u.pathname==='/adhesion'){event.respondWith((async()=>{try{const live=await fetch(event.request);if(live.ok){const c=await caches.open(CACHE);c.put(event.request,live.clone());}return live;}catch(_){return (await caches.match(event.request))||Response.error();}})());return;}
 if(u.pathname.startsWith('/static/'))event.respondWith((async()=>{const c=await caches.open(CACHE);const hit=await c.match(event.request);if(hit)return hit;try{const r=await fetch(event.request);if(r.ok)c.put(event.request,r.clone());return r;}catch(_){return Response.error();}})());
});