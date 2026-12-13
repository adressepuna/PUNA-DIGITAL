(() => {
 const form=document.getElementById('puna-membership-form'); if(!form)return;
 const $=id=>document.getElementById(id);
 const canvas=$('signature-pad'),ctx=canvas.getContext('2d'),hidden=$('signature-data'),placeholder=$('signature-placeholder'),status=$('signature-status');
 let drawing=false,signed=false,last=null;
 function resize(){const r=canvas.getBoundingClientRect(),ratio=Math.max(devicePixelRatio||1,1),old=signed?canvas.toDataURL():null;canvas.width=Math.max(1,r.width*ratio);canvas.height=Math.max(1,r.height*ratio);ctx.setTransform(ratio,0,0,ratio,0,0);ctx.lineWidth=2.2;ctx.lineCap='round';ctx.lineJoin='round';ctx.strokeStyle='#153b91';if(old){const im=new Image();im.onload=()=>ctx.drawImage(im,0,0,r.width,r.height);im.src=old;}}
 const point=e=>{const r=canvas.getBoundingClientRect();return{x:e.clientX-r.left,y:e.clientY-r.top};};
 canvas.addEventListener('pointerdown',e=>{e.preventDefault();drawing=true;last=point(e);canvas.setPointerCapture(e.pointerId);ctx.beginPath();ctx.moveTo(last.x,last.y);ctx.lineTo(last.x+.1,last.y+.1);ctx.stroke();signed=true;placeholder.hidden=true;status.textContent='Signature saisie';});
 canvas.addEventListener('pointermove',e=>{if(!drawing)return;e.preventDefault();const p=point(e);ctx.beginPath();ctx.moveTo(last.x,last.y);ctx.lineTo(p.x,p.y);ctx.stroke();last=p;});
 ['pointerup','pointercancel','lostpointercapture'].forEach(ev=>canvas.addEventListener(ev,()=>{drawing=false;last=null;}));
 $('clear-signature').addEventListener('click',()=>{ctx.clearRect(0,0,canvas.width,canvas.height);signed=false;hidden.value='';placeholder.hidden=false;status.textContent='En attente';});
 const photo=$('member-photo'),camera=$('camera-photo'),preview=$('photo-preview'),zoom=$('photo-zoom'),resetCrop=$('reset-photo-crop'),photoStatus=$('photo-file-status');
 const crop=document.createElement('canvas');crop.width=600;crop.height=750;const cropCtx=crop.getContext('2d');
 let source=null,sourceUrl=null,focalX=0,focalY=0,dragging=false,lastDrag=null,photoPrepared=false,preparingPhoto=false;
 const clamp=(v,min,max)=>Math.max(min,Math.min(max,v));
 const sizeText=n=>n<1048576?Math.round(n/1024)+' Ko':(n/1048576).toFixed(1).replace('.',',')+' Mo';
 $('choose-photo').addEventListener('click',()=>photo.click());$('take-photo').addEventListener('click',()=>camera.click());
 function drawCrop(){
   if(!source)return;const w=source.naturalWidth,hh=source.naturalHeight;
   const scale=Math.max(crop.width/w,crop.height/hh)*Number(zoom.value||1),sw=crop.width/scale,sh=crop.height/scale;
   const rx=Math.max(0,(w-sw)/2),ry=Math.max(0,(hh-sh)/2);
   cropCtx.clearRect(0,0,crop.width,crop.height);
   cropCtx.drawImage(source,clamp(w/2+focalX*rx-sw/2,0,w-sw),clamp(hh/2+focalY*ry-sh/2,0,hh-sh),sw,sh,0,0,crop.width,crop.height);
   let image=preview.querySelector('img');if(!image){preview.replaceChildren();image=document.createElement('img');image.alt='Aperçu de la photo recadrée';preview.append(image);}
   image.src=crop.toDataURL('image/jpeg',.9);
 }
 function acceptPhoto(file){
   if(!file)return;
   if(!['image/jpeg','image/png','image/webp'].includes(file.type)){photo.value='';camera.value='';alert('Formats acceptés : JPG, PNG ou WEBP.');return;}
   if(file.size>10*1024*1024){photo.value='';camera.value='';alert('La photo source ne doit pas dépasser 10 Mo.');return;}
   const dt=new DataTransfer();dt.items.add(file);photo.files=dt.files;photoPrepared=false;focalX=0;focalY=0;zoom.value='1';
   if(sourceUrl)URL.revokeObjectURL(sourceUrl);sourceUrl=URL.createObjectURL(file);source=new Image();
   source.onload=()=>{zoom.disabled=false;resetCrop.disabled=false;photoStatus.textContent='Photo sélectionnée : '+sizeText(file.size)+'. Déplacez-la dans le cadre pour ajuster le cadrage.';drawCrop();};
   source.onerror=()=>{photo.value='';source=null;alert('Impossible de lire cette photo.');};source.src=sourceUrl;camera.value='';
 }
 photo.addEventListener('change',()=>acceptPhoto(photo.files[0]));camera.addEventListener('change',()=>acceptPhoto(camera.files[0]));
 zoom.addEventListener('input',drawCrop);resetCrop.addEventListener('click',()=>{focalX=0;focalY=0;zoom.value='1';drawCrop();});
 preview.addEventListener('pointerdown',e=>{if(!source)return;e.preventDefault();dragging=true;lastDrag={x:e.clientX,y:e.clientY};preview.setPointerCapture(e.pointerId);preview.classList.add('is-dragging');});
 preview.addEventListener('pointermove',e=>{if(!dragging||!source)return;const r=preview.getBoundingClientRect(),dx=e.clientX-lastDrag.x,dy=e.clientY-lastDrag.y;focalX=clamp(focalX-dx/Math.max(r.width,1)*2,-1,1);focalY=clamp(focalY-dy/Math.max(r.height,1)*2,-1,1);lastDrag={x:e.clientX,y:e.clientY};drawCrop();});
 ['pointerup','pointercancel','lostpointercapture'].forEach(name=>preview.addEventListener(name,()=>{dragging=false;lastDrag=null;preview.classList.remove('is-dragging');}));
 const province=$('province-select'),capital=$('capital-field'),capitalWrap=$('capital-wrap'),districtWrap=$('district-wrap'),district=$('district-select');
 const territoryWrap=$('territory-wrap'),territory=$('territory-select'),communeWrap=$('commune-wrap'),commune=$('commune-select'),communeLabel=$('commune-label-text');
 let geo=null,restoring=true;const saved={province:province.dataset.selected||'',district:district.dataset.selected||'',territory:territory.dataset.selected||'',commune:commune.dataset.selected||''};
 const fill=(el,items,placeholder,selected='')=>{el.replaceChildren(new Option(placeholder,''));items.forEach(item=>{const value=typeof item==='string'?item:item.name;el.add(new Option(value,value,value===selected,value===selected));});};
 function clearGeo(){fill(district,[],'Choisir le district');fill(territory,[],'Choisir le territoire');fill(commune,[],'Choisir le niveau précédent');district.disabled=true;territory.disabled=true;commune.disabled=true;}
 province.addEventListener('change',()=>{
   if(!geo)return;const p=geo.provinces.find(x=>x.name===province.value),kin=province.value==='Kinshasa';capital.value=p?.capital||'';
   capitalWrap.hidden=!province.value||kin;districtWrap.hidden=!kin;territoryWrap.hidden=kin;communeWrap.hidden=!province.value;
   district.required=kin;territory.required=Boolean(province.value)&&!kin;commune.required=Boolean(province.value);
   district.disabled=!kin;territory.disabled=kin||!p;commune.disabled=true;fill(commune,[],kin?'Choisir d’abord un district':'Choisir d’abord un territoire');
   if(kin){fill(district,Object.keys(geo.kinshasa.districts),'Sélectionner un district',restoring?saved.district:'');if(restoring&&saved.district)district.dispatchEvent(new Event('change'));else district.disabled=false;}
   else{fill(territory,p?.territories||[],'Sélectionner un territoire',restoring?saved.territory:'');if(restoring&&saved.territory)territory.dispatchEvent(new Event('change'));else territory.disabled=!p;}
 });
 district.addEventListener('change',()=>{if(!geo||province.value!=='Kinshasa')return;fill(commune,geo.kinshasa.districts[district.value]||[],'Sélectionner une commune',restoring?saved.commune:'');commune.disabled=!district.value;communeLabel.textContent='Commune';});
 territory.addEventListener('change',()=>{if(!geo||province.value==='Kinshasa')return;const p=geo.provinces.find(x=>x.name===province.value),t=p?.territories.find(x=>x.name===territory.value);fill(commune,t?.subdivisions||[],'Sélectionner une commune / subdivision',restoring?saved.commune:'');commune.disabled=!territory.value;communeLabel.textContent='Commune / secteur / chefferie';});
 fetch('/static/data/rdc-administrative.json',{cache:'no-cache'}).then(r=>{if(!r.ok)throw Error('geo');return r.json();}).then(data=>{geo=data;fill(province,data.provinces.map(x=>x.name),'Sélectionner une province',saved.province);province.dispatchEvent(new Event('change'));restoring=false;}).catch(()=>{province.replaceChildren(new Option('Référentiel indisponible',''));clearGeo();capital.value='';});
 resize();window.addEventListener('resize',resize);
 form.addEventListener('submit',e=>{
   if(!signed){e.preventDefault();alert('Veuillez apposer votre signature.');return;}
   if(!photo.files.length||!source){e.preventDefault();alert('Veuillez importer une photo ou en prendre une avec votre appareil.');return;}
   if(!province.value||!capital.value||(province.value==='Kinshasa'&&(!district.value||!commune.value))||(province.value!=='Kinshasa'&&(!territory.value||!commune.value))){e.preventDefault();alert('Complétez la province, le chef-lieu et les subdivisions demandées.');return;}
   hidden.value=canvas.toDataURL('image/png');
   if(!photoPrepared&&!preparingPhoto){
     e.preventDefault();preparingPhoto=true;form.dataset.punaPreparingPhoto='1';const submitter=e.submitter;
     crop.toBlob(blob=>{
       preparingPhoto=false;form.dataset.punaPreparingPhoto='0';
       if(!blob){alert('Le recadrage de la photo a échoué. Veuillez réessayer.');return;}
       const file=new File([blob],'portrait-puna.jpg',{type:'image/jpeg',lastModified:Date.now()}),dt=new DataTransfer();dt.items.add(file);photo.files=dt.files;
       photoPrepared=true;photoStatus.textContent='Photo recadrée et optimisée : '+sizeText(file.size)+'.';
       if(submitter)form.requestSubmit(submitter);else form.requestSubmit();
     },'image/jpeg',.88);
   }
 });
})();
