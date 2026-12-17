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
 const photo=$('member-photo'),camera=$('camera-photo'),preview=$('photo-preview'),zoom=$('photo-zoom'),crop=document.createElement('canvas');crop.width=600;crop.height=600;
 let source=null,sourceUrl=null,panX=0,panY=0,dragPoint=null;
 preview.style.touchAction='none';
 preview.style.cursor='grab';
 preview.addEventListener('pointerdown',e=>{
  if(!source)return;
  e.preventDefault();dragPoint={x:e.clientX,y:e.clientY};
  preview.setPointerCapture(e.pointerId);preview.style.cursor='grabbing';
 });
 preview.addEventListener('pointermove',e=>{
  if(!dragPoint||!source)return;
  const w=source.naturalWidth,h=source.naturalHeight,scale=Math.max(600/w,600/h)*Number(zoom.value||1);
  const maxX=Math.max(1,(w-600/scale)/2),maxY=Math.max(1,(h-600/scale)/2);
  const displayScaleX=(preview.clientWidth||600)/600*scale,displayScaleY=(preview.clientHeight||600)/600*scale;
  panX=Math.max(-1,Math.min(1,panX+(e.clientX-dragPoint.x)/Math.max(1,displayScaleX)/maxX));
  panY=Math.max(-1,Math.min(1,panY+(e.clientY-dragPoint.y)/Math.max(1,displayScaleY)/maxY));
  dragPoint={x:e.clientX,y:e.clientY};drawCrop();
 });
 ['pointerup','pointercancel','lostpointercapture'].forEach(ev=>preview.addEventListener(ev,()=>{dragPoint=null;preview.style.cursor='grab';}));
 $('choose-photo').addEventListener('click',()=>{photo.removeAttribute('capture');photo.click();});
 $('take-photo').addEventListener('click',()=>{photo.setAttribute('capture','user');photo.click();});
 function resetPhoto(){photo.value='';source=null;if(sourceUrl){URL.revokeObjectURL(sourceUrl);sourceUrl=null;}zoom.disabled=true;zoom.value='1';panX=0;panY=0;dragPoint=null;preview.replaceChildren(Object.assign(document.createElement('span'),{innerHTML:'PHOTO<br>D’IDENTITÉ'}));$('remove-photo').hidden=true;}
 $('remove-photo').addEventListener('click',resetPhoto);
 function acceptPhoto(file){if(!file)return;if(file.size>10*1024*1024){resetPhoto();alert('La photo dépasse la limite de 10 Mo.');return;}if(!['image/jpeg','image/png','image/webp'].includes(file.type)){resetPhoto();alert('Format accepté : JPG, PNG ou WEBP.');return;}const transfer=new DataTransfer();transfer.items.add(file);photo.files=transfer.files;if(sourceUrl)URL.revokeObjectURL(sourceUrl);sourceUrl=URL.createObjectURL(file);source=new Image();source.onload=()=>{zoom.disabled=false;zoom.value='1';panX=0;panY=0;drawCrop();$('remove-photo').hidden=false;};source.onerror=()=>{resetPhoto();alert('Impossible de lire cette photo.');};source.src=sourceUrl;}
 function drawCrop(){if(!source)return;const w=source.naturalWidth,h=source.naturalHeight,scale=Math.max(600/w,600/h)*Number(zoom.value||1),sw=600/scale,sh=600/scale,maxX=(w-sw)/2,maxY=(h-sh)/2,sx=maxX*(1-panX),sy=maxY*(1-panY),cx=crop.getContext('2d');cx.clearRect(0,0,600,600);cx.drawImage(source,sx,sy,sw,sh,0,0,600,600);const im=document.createElement('img');im.alt='Aperçu de la photo recadrée';im.src=crop.toDataURL('image/jpeg',.88);preview.replaceChildren(im);}
 photo.addEventListener('change',()=>{photo.removeAttribute('capture');acceptPhoto(photo.files[0]);});
 zoom.addEventListener('input',drawCrop);
 const province=$('province-select'),capital=$('capital-field'),districtWrap=$('district-wrap'),district=$('district-select'),territoryWrap=$('territory-wrap'),territory=$('territory-select'),communeWrap=$('commune-wrap'),commune=$('commune-select');
 let geo=null;
 const geoPayload=document.getElementById('rdc-geo-data');
 const fill=(el,items,label,selected='')=>{el.replaceChildren(new Option(label,''));items.forEach(item=>{const v=typeof item==='string'?item:item.name;el.add(new Option(v,v,v===selected,v===selected));});};
 const saved={province:province.dataset.selected||'',district:district.dataset.selected||'',territory:territory.dataset.selected||'',commune:commune.dataset.selected||''};
 province.addEventListener('change',()=>{if(!geo)return;const p=geo.provinces.find(x=>x.name===province.value),isKin=province.value==='Kinshasa';if(capital)capital.value=p?.capital||'';districtWrap.hidden=!isKin;territoryWrap.hidden=isKin;communeWrap.hidden=false;district.required=isKin;territory.required=!isKin;commune.required=isKin;
 if(isKin){fill(district,Object.keys(geo.kinshasa?.districts||{}),'Sélectionner un district',saved.district);fill(commune,geo.kinshasa?.communes||[],'Sélectionner une commune',saved.commune);}
 else{fill(territory,p?.territories||[],'Sélectionner un territoire',saved.territory);fill(commune,[],'Sélectionner d’abord un territoire');commune.required=false;}
 });
 territory.addEventListener('change',()=>{if(!geo||province.value==='Kinshasa')return;const p=geo.provinces.find(x=>x.name===province.value),t=p?.territories.find(x=>x.name===territory.value);fill(commune,t?.subdivisions||[],'Sélectionner une subdivision',saved.commune);commune.required=false;});
 district.addEventListener('change',()=>{if(!geo)return;fill(commune,geo.kinshasa?.districts?.[district.value]||[],'Sélectionner une commune');});
 try{const data=JSON.parse(geoPayload?.textContent||'{}');if(!Array.isArray(data.provinces)||!data.provinces.length)throw Error('Référentiel administratif vide ou indisponible.');geo=data;fill(province,data.provinces.map(p=>p.name),'Sélectionner une province',saved.province);province.dispatchEvent(new Event('change'));}catch(error){province.replaceChildren(new Option('Impossible de charger les provinces',''));const note=document.createElement('small');note.className='puna-geo-error';note.setAttribute('role','alert');note.textContent=error.message;province.closest('label')?.append(note);}
 resize();window.addEventListener('resize',resize);
 form.addEventListener('submit',e=>{if(!signed){e.preventDefault();alert('Veuillez apposer votre signature.');return;}if(!province.value||(!territoryWrap.hidden&&!territory.value)||(districtWrap.hidden===false&&(!district.value||!commune.value))){e.preventDefault();alert('Complétez votre adresse administrative.');return;}hidden.value=canvas.toDataURL('image/png');if(source && navigator.onLine){e.preventDefault();crop.toBlob(blob=>{if(!blob){alert('Le recadrage a échoué.');return;}const dt=new DataTransfer();dt.items.add(new File([blob],'portrait-puna.jpg',{type:'image/jpeg'}));photo.files=dt.files;form.submit();},'image/jpeg',.88);}});
})();
