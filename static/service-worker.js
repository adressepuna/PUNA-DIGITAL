const CACHE='puna-adhesion-shell-v2';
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
  const cache=await caches.open(CACHE),hit=await cache.match(event.request);
  if(hit)return hit;
  try{const r=await fetch(event.request);if(r.ok)await cache.put(event.request,r.clone());return r;}
  catch(_){return Response.error();}
 })());
});