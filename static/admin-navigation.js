/* Navigation mobile de l'administration PUNA DIGITAL */
document.addEventListener("DOMContentLoaded",()=>{
 const button=document.querySelector(".admin-menu-toggle");
 const nav=document.querySelector("#admin-navigation");
 if(!button||!nav)return;
 const close=()=>{nav.classList.remove("admin-nav-open");button.setAttribute("aria-expanded","false");button.setAttribute("aria-label","Ouvrir le menu");document.body.classList.remove("admin-menu-open")};
 const open=()=>{nav.classList.add("admin-nav-open");button.setAttribute("aria-expanded","true");button.setAttribute("aria-label","Fermer le menu");document.body.classList.add("admin-menu-open")};
 button.addEventListener("click",()=>button.getAttribute("aria-expanded")==="true"?close():open());
 nav.querySelectorAll("a").forEach(a=>a.addEventListener("click",close));
 document.addEventListener("keydown",e=>{if(e.key==="Escape")close()});
 document.addEventListener("click",e=>{if(nav.classList.contains("admin-nav-open")&&!nav.contains(e.target)&&!button.contains(e.target))close()});
 window.addEventListener("resize",()=>{if(window.innerWidth>760)close()});
});
