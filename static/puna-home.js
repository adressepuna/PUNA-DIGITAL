(() => {
  const root=document.querySelector('[data-home-carousel]');
  if(!root) return;
  const controls=root.querySelector('.home-showcase-controls');
  const dots=[...root.querySelectorAll('[data-home-dot]')];
  const slides=[...root.querySelectorAll('[data-home-slide]')].map((el,i)=>({el,dot:dots[i]}));
  const motion=matchMedia('(prefers-reduced-motion: reduce)');
  let index=0,timer;
  function show(n){
    clearTimeout(timer);
    if(!slides.length){root.remove();return;}
    if(controls) controls.style.setProperty('display',slides.length>1?'flex':'none','important');
    index=(n+slides.length)%slides.length;
    slides.forEach(({el,dot},i)=>{
      el.classList.toggle('is-current',i===index);
      el.inert=i!==index;
      dot?.classList.toggle('is-current',i===index);
      dot?.setAttribute('aria-pressed',String(i===index));
    });
    if(slides.length>1&&!document.hidden&&!motion.matches&&!root.matches(':focus-within, :hover'))
      timer=setTimeout(()=>show(index+1),6500);
  }
  slides.slice().forEach(item=>{
    const img=item.el.querySelector('img');
    const discard=()=>{
      const i=slides.indexOf(item);
      if(i<0) return;
      slides.splice(i,1);
      item.el.remove();
      item.dot?.remove();
      show(i<index?index-1:index);
    };
    img.addEventListener('error',discard,{once:true});
    if(img.complete&&!img.naturalWidth) discard();
    item.dot?.addEventListener('click',()=>show(slides.indexOf(item)));
  });
  root.querySelector('[data-home-prev]')?.addEventListener('click',()=>show(index-1));
  root.querySelector('[data-home-next]')?.addEventListener('click',()=>show(index+1));
  for(const event of ['mouseenter','mouseleave','focusin','focusout'])
    root.addEventListener(event,()=>requestAnimationFrame(()=>show(index)));
  document.addEventListener('visibilitychange',()=>show(index));
  motion.addEventListener?.('change',()=>show(index));
  show(index);
})();
(() => {
  function failed(img) {
    const card=img.closest('.story,.portrait');
    if (!card?.isConnected) return;
    const grid=card.parentElement;
    card.remove();
    if(!grid.childElementCount){
      if(grid.previousElementSibling?.id==='a-la-une') grid.previousElementSibling.remove();
      if(!grid.parentElement.querySelector('.story,.portrait')) grid.parentElement.hidden=true;
    }
  }
  document.querySelectorAll('.edition img').forEach(img=>{
    img.addEventListener('error',()=>failed(img),{once:true});
    if(img.complete&&!img.naturalWidth) failed(img);
  });
  document.querySelectorAll('a[href="/#medias"],a[href="/#documents"]').forEach(a=>{
    if(!document.querySelector(a.hash)) a.remove();
  });
  if (!('IntersectionObserver' in window)||matchMedia('(prefers-reduced-motion: reduce)').matches||navigator.connection?.saveData) return;
  const visible=new Set(), stopped=new WeakSet();
  let playing;
  function sync(){
    const next=document.hidden?null:[...visible].find(v=>!stopped.has(v));
    if(playing===next) return;
    const previous=playing;
    playing=next;
    previous?.pause();
    if(next && next.muted) next.play().catch(()=>{});
  }
  const watcher=new IntersectionObserver(entries=>{
    for(const entry of entries){
      if(entry.intersectionRatio>=.6) visible.add(entry.target);
      else visible.delete(entry.target);
    }
    sync();
  },{threshold:[0,.6]});
  document.querySelectorAll('.story video').forEach(video=>{
    video.addEventListener('pause',()=>{if(playing===video&&!video.ended)stopped.add(video)});
    video.addEventListener('ended',()=>{stopped.add(video);sync()});
    video.addEventListener('play',()=>{
      if(playing!==video){const prev=playing;playing=video;prev?.pause()}
      stopped.delete(video);
    });
    watcher.observe(video);
  });
  document.addEventListener('visibilitychange',sync);
})();
