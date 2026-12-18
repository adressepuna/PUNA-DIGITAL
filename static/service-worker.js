const CACHE='puna-adhesion-shell-v4';
self.addEventListener('install',event=>event.waitUntil((async()=>{await caches.open(CACHE);await self.skipWaiting();})()));
self.addEventListener('activate',event=>event.waitUntil((async()=>{const keys=await caches.keys();await Promise.all(keys.filter(k=>k.startsWith('puna-adhesion-shell-')&&k!==CACHE).map(k=>caches.delete(k)));await self.clients.claim();})()));
self.addEventListener('fetch',event=>{
 const u=new URL(event.request.url);
 if(event.request.method!=='GET'||u.origin!==location.origin)return;
 if(u.pathname==='/adhesion'){
  event.respondWith((async()=>{
   const cache=await caches.open(CACHE);
   try{
    const live=await fetch(event.request);
    if(live.ok){
     const html=await live.clone().text();
     const safe=html.replace(/(<input[^>]*name=["']csrf_token["'][^>]*value=["'])[^"']*(["'][^>]*>)/gi,'$1$3');
     await cache.put('/adhesion',new Response(safe,{status:200,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}}));
    }
    return live;
   }catch(_){return (await cache.match('/adhesion'))||Response.error();}
  })());
  return;
 }
 if(u.pathname.startsWith('/static/'))event.respondWith((async()=>{
  const cache=await caches.open(CACHE);
  /* Network-first : ne jamais conserver indéfiniment un ancien JS/CSS après un déploiement. */
  try{
   const fresh=await fetch(event.request,{cache:'no-store'});
   if(fresh.ok)await cache.put(event.request,fresh.clone());
   return fresh;
  }catch(_){
   const cached=await cache.match(event.request);
   return cached||Response.error();
  }
 })());
});