(()=>{"use strict";
const clean=s=>(s||"").replace(/\s+/g," ").trim();
const csvCell=s=>'"'+String(s??"").replace(/"/g,'""')+'"';
function enhance(table,index){
 if(table.dataset.punaTools==="1"||!table.tHead||!table.tBodies.length)return;
 table.dataset.punaTools="1";
 const wrap=table.closest(".responsive-table")||table.parentElement;
 const bar=document.createElement("section");bar.className="puna-table-tools";
 const search=document.createElement("input");search.type="search";search.placeholder="Rechercher dans cette liste…";search.setAttribute("aria-label","Rechercher dans la liste");
 const filter=document.createElement("select");filter.setAttribute("aria-label","Filtrer les enregistrements");filter.innerHTML='<option value="">Tous les enregistrements</option>';
 const count=document.createElement("span");count.className="puna-table-count";
 const excel=document.createElement("button");excel.type="button";excel.className="puna-tool-btn";excel.textContent="↓ Excel";
 const print=document.createElement("button");print.type="button";print.className="puna-tool-btn puna-tool-print";print.textContent="⎙ Imprimer / PDF";
 const actions=document.createElement("div");actions.className="puna-table-actions";actions.append(excel,print);
 bar.append(search,filter,count,actions);wrap.parentNode.insertBefore(bar,wrap);
 const body=table.tBodies[0],rows=[...body.rows];
 const statusIndex=[...table.tHead.rows[0].cells].findIndex(c=>/statut|état|niveau|catégorie|type/i.test(clean(c.textContent)));
 if(statusIndex>=0){const vals=[...new Set(rows.map(r=>clean(r.cells[statusIndex]?.textContent)).filter(Boolean))].sort((a,b)=>a.localeCompare(b,"fr"));vals.forEach(v=>{const o=document.createElement("option");o.value=v;o.textContent=v;filter.append(o)})}
 function apply(){const q=search.value.toLocaleLowerCase("fr"),f=filter.value;let n=0;rows.forEach(row=>{const text=clean(row.innerText).toLocaleLowerCase("fr"),v=statusIndex>=0?clean(row.cells[statusIndex]?.textContent):"";const show=(!q||text.includes(q))&&(!f||v===f);row.hidden=!show;if(show)n++});count.textContent=n+" / "+rows.length+" élément(s)"}
 search.addEventListener("input",apply);filter.addEventListener("change",apply);apply();
 [...table.tHead.rows[0].cells].forEach((th,i)=>{if(i===table.tHead.rows[0].cells.length-1&&/action/i.test(clean(th.textContent)))return;th.classList.add("puna-sortable");th.tabIndex=0;th.setAttribute("role","button");th.setAttribute("aria-label","Trier par "+clean(th.textContent));let dir=1;const sort=()=>{const sorted=[...rows].sort((a,b)=>{const x=clean(a.cells[i]?.innerText),y=clean(b.cells[i]?.innerText);const nx=Number(x.replace(/[\s,]/g,".")),ny=Number(y.replace(/[\s,]/g,"."));return (Number.isFinite(nx)&&Number.isFinite(ny)&&x&&y?nx-ny:x.localeCompare(y,"fr",{numeric:true,sensitivity:"base"}))*dir});dir*=-1;sorted.forEach(r=>body.appendChild(r));apply()};th.addEventListener("click",sort);th.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();sort()}})});
 excel.addEventListener("click",()=>{const headers=[...table.tHead.rows[0].cells].filter((c,i)=>!(i===table.tHead.rows[0].cells.length-1&&/action/i.test(clean(c.textContent)))).map(c=>clean(c.innerText));const data=rows.filter(r=>!r.hidden).map(r=>[...r.cells].slice(0,headers.length).map(c=>clean(c.innerText)));const csv="\ufeff"+[headers,...data].map(r=>r.map(csvCell).join(";")).join("\r\n");const blob=new Blob([csv],{type:"text/csv;charset=utf-8"}),url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download="PUNA-DIGITAL-liste-"+(index+1)+".csv";document.body.append(a);a.click();a.remove();URL.revokeObjectURL(url)});
 print.addEventListener("click",()=>{document.body.classList.add("puna-printing");window.print();setTimeout(()=>document.body.classList.remove("puna-printing"),700)});
}
document.addEventListener("DOMContentLoaded",()=>document.querySelectorAll(".responsive-table table, .panel table, table.data-table").forEach(enhance));
})();