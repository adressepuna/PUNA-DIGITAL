/* Navigation mobile PUNA DIGITAL */
document.addEventListener("DOMContentLoaded", () => {
 const toggle=document.querySelector(".mobile-menu-toggle");
 const nav=document.getElementById("public-navigation");
 if(!toggle||!nav)return;
 const close=()=>{nav.classList.remove("open");toggle.setAttribute("aria-expanded","false");toggle.setAttribute("aria-label","Ouvrir le menu");document.body.classList.remove("menu-open")};
 const open=()=>{nav.classList.add("open");toggle.setAttribute("aria-expanded","true");toggle.setAttribute("aria-label","Fermer le menu");document.body.classList.add("menu-open")};
 toggle.addEventListener("click",()=>toggle.getAttribute("aria-expanded")==="true"?close():open());
 nav.querySelectorAll("a").forEach(a=>a.addEventListener("click",e=>{
  const href=a.getAttribute("href")||"";
  close();
  if(href.startsWith("#")){
   const target=document.querySelector(href);
   if(target){e.preventDefault();history.replaceState(null,"",href);target.scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth",block:"start"});}
  }
 }));
 document.addEventListener("click",e=>{if(nav.classList.contains("open")&&!nav.contains(e.target)&&!toggle.contains(e.target))close()});
 document.addEventListener("keydown",e=>{if(e.key==="Escape")close()});
 window.addEventListener("resize",()=>{if(window.innerWidth>1000)close()});
});
