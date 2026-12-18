(() => {
  const form=document.getElementById('puna-membership-form');
  if(!form)return;
  const $=id=>document.getElementById(id), canvas=$('signature-pad'), ctx=canvas.getContext('2d');
  const signature=$('signature-data'), placeholder=$('signature-placeholder'), signatureStatus=$('signature-status');
  const feedback=$('membership-feedback'), progress=$('membership-progress'), submit=$('membership-submit');
  const photo=$('member-photo'), preview=$('photo-preview'), zoom=$('photo-zoom'), photoFeedback=$('photo-feedback');
  const crop=document.createElement('canvas'); crop.width=crop.height=600;
  let signed=false,drawing=false,last=null,source=null,sourceUrl=null,photoReady=false,panX=0,panY=0,drag=null,busy=false;
  const defaultButton=submit.innerHTML;
  const showError=(message,focus=null)=>{
    feedback.textContent=message;feedback.hidden=false;progress.hidden=true;
    feedback.scrollIntoView({behavior:'smooth',block:'center'});
    if(focus){focus.focus({preventScroll:true});}else feedback.focus({preventScroll:true});
  };
  function setBusy(value,message=''){
    busy=value;submit.disabled=value;submit.innerHTML=value?'Transmission en cours…':defaultButton;
    submit.setAttribute('aria-busy',String(value));
    progress.hidden=!value;progress.textContent=message;
  }
  function setSignatureState(value){
    signed=value;placeholder.hidden=value;
    signatureStatus.textContent=value?'Signature saisie':'Signature requise';
    signatureStatus.classList.toggle('is-ready',value);
  }
  function fitCanvas(){
    const rect=canvas.getBoundingClientRect(), ratio=Math.min(2,window.devicePixelRatio||1);
    const w=Math.max(1,Math.round(rect.width*ratio)),h=Math.max(1,Math.round(rect.height*ratio));
    if(canvas.width===w&&canvas.height===h)return;
    const copy=document.createElement('canvas');copy.width=canvas.width;copy.height=canvas.height;
    if(signed)copy.getContext('2d').drawImage(canvas,0,0);
    canvas.width=w;canvas.height=h;
    if(signed)ctx.drawImage(copy,0,0,w,h);
    ctx.setTransform(ratio,0,0,ratio,0,0);
    ctx.lineWidth=2.6;ctx.lineCap='round';ctx.lineJoin='round';ctx.strokeStyle='#123c86';
  }
  const point=e=>{const r=canvas.getBoundingClientRect();return{x:e.clientX-r.left,y:e.clientY-r.top};};
  canvas.addEventListener('pointerdown',e=>{
    if(busy)return;e.preventDefault();drawing=true;last=point(e);
    try{canvas.setPointerCapture(e.pointerId);}catch(_){}
    ctx.beginPath();ctx.moveTo(last.x,last.y);ctx.lineTo(last.x+.1,last.y+.1);ctx.stroke();setSignatureState(true);
  });
  canvas.addEventListener('pointermove',e=>{
    if(!drawing)return;e.preventDefault();const p=point(e);ctx.beginPath();ctx.moveTo(last.x,last.y);ctx.lineTo(p.x,p.y);ctx.stroke();last=p;
  });
  ['pointerup','pointercancel','lostpointercapture'].forEach(ev=>canvas.addEventListener(ev,()=>{drawing=false;last=null;}));
  function clearSignature(){ctx.save();ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,canvas.width,canvas.height);ctx.restore();signature.value='';setSignatureState(false);}
  $('clear-signature').addEventListener('click',clearSignature);
  fitCanvas();window.addEventListener('resize',fitCanvas);if('ResizeObserver'in window)new ResizeObserver(fitCanvas).observe(canvas);
  if(signature.value){const old=new Image();old.onload=()=>{ctx.save();ctx.setTransform(1,0,0,1,0,0);ctx.drawImage(old,0,0,canvas.width,canvas.height);ctx.restore();setSignatureState(true);};old.src=signature.value;}else setSignatureState(false);
  preview.style.touchAction='none';preview.style.cursor='grab';
  function drawCrop(){
    if(!source||!photoReady)return;
    const w=source.naturalWidth,h=source.naturalHeight,scale=Math.max(600/w,600/h)*Number(zoom.value||1);
    const sw=600/scale,sh=600/scale,sx=(w-sw)/2*(1-panX),sy=(h-sh)/2*(1-panY);
    const cx=crop.getContext('2d');cx.fillStyle='#fff';cx.fillRect(0,0,600,600);cx.drawImage(source,sx,sy,sw,sh,0,0,600,600);
    const im=document.createElement('img');im.alt='Aperçu de la photo recadrée';im.src=crop.toDataURL('image/jpeg',.88);preview.replaceChildren(im);
  }
  preview.addEventListener('pointerdown',e=>{if(!photoReady||busy)return;e.preventDefault();drag={x:e.clientX,y:e.clientY};try{preview.setPointerCapture(e.pointerId);}catch(_){}preview.style.cursor='grabbing';});
  preview.addEventListener('pointermove',e=>{if(!drag||!photoReady)return;e.preventDefault();
    const w=source.naturalWidth,h=source.naturalHeight,scale=Math.max(600/w,600/h)*Number(zoom.value||1);
    const mx=Math.max(1,(w-600/scale)/2),my=Math.max(1,(h-600/scale)/2);
    panX=Math.max(-1,Math.min(1,panX+(e.clientX-drag.x)/Math.max(1,(preview.clientWidth||600)/600*scale)/mx));
    panY=Math.max(-1,Math.min(1,panY+(e.clientY-drag.y)/Math.max(1,(preview.clientHeight||600)/600*scale)/my));drag={x:e.clientX,y:e.clientY};drawCrop();
  });
  ['pointerup','pointercancel','lostpointercapture'].forEach(ev=>preview.addEventListener(ev,()=>{drag=null;preview.style.cursor='grab';}));
  function resetPhoto(message='Photo obligatoire — aucune photo sélectionnée.'){
    photo.value='';source=null;photoReady=false;
    if(sourceUrl){URL.revokeObjectURL(sourceUrl);sourceUrl=null;}
    zoom.disabled=true;zoom.value='1';panX=panY=0;preview.replaceChildren(Object.assign(document.createElement('span'),{textContent:'PHOTO D’IDENTITÉ'}));
    $('remove-photo').hidden=true;photoFeedback.textContent=message;photoFeedback.classList.remove('is-ready');
  }
  $('choose-photo').addEventListener('click',()=>{photo.removeAttribute('capture');photo.click();});
  $('take-photo').addEventListener('click',()=>{photo.setAttribute('capture','user');photo.click();});
  $('remove-photo').addEventListener('click',()=>resetPhoto());
  photo.addEventListener('change',()=>{
    const file=photo.files?.[0];photo.removeAttribute('capture');if(!file)return;
    if(file.size>10*1024*1024){resetPhoto('Photo trop volumineuse : 10 Mo maximum.');showError('Choisissez une photo plus légère.',$('choose-photo'));return;}
    if(file.type&&!['image/jpeg','image/png','image/webp'].includes(file.type)){resetPhoto('Format non pris en charge.');showError('Choisissez une image JPG, PNG ou WEBP.',$('choose-photo'));return;}
    photoReady=false;photoFeedback.textContent='Lecture de la photo…';if(sourceUrl)URL.revokeObjectURL(sourceUrl);
    const image=new Image();source=image;sourceUrl=URL.createObjectURL(file);image.onload=()=>{
      if(source!==image)return;photoReady=true;zoom.disabled=false;zoom.value='1';panX=panY=0;drawCrop();$('remove-photo').hidden=false;
      photoFeedback.textContent='Photo prête à être transmise';photoFeedback.classList.add('is-ready');};
    image.onerror=()=>{if(source===image){resetPhoto('Image illisible.');showError('Impossible de lire la photo. Sélectionnez une autre image.',$('choose-photo'));}};image.src=sourceUrl;
  });
  zoom.addEventListener('input',drawCrop);
  form.noValidate=true;
  form.addEventListener('input',e=>{e.target.removeAttribute('aria-invalid');});
  form.addEventListener('change',e=>{e.target.removeAttribute('aria-invalid');});
  const exportSignature=()=>{
    const output=document.createElement('canvas'),scale=Math.min(1,900/canvas.width,360/canvas.height);
    output.width=Math.max(1,Math.round(canvas.width*scale));output.height=Math.max(1,Math.round(canvas.height*scale));output.getContext('2d').drawImage(canvas,0,0,output.width,output.height);
    return output.toDataURL('image/png');
  };
  async function preparePhoto(){
    const original=photo.files[0];if(!photoReady)return original;
    const blob=await new Promise(resolve=>crop.toBlob(resolve,'image/jpeg',.88));
    if(!blob)return original;const cropped=new File([blob],'portrait-puna.jpg',{type:'image/jpeg'});
    // Some mobile browsers do not permit replacing a file input. Fall back to its genuine file.
    try{const dt=new DataTransfer();dt.items.add(cropped);photo.files=dt.files;return cropped;}catch(_){return original;}
  }
  form.addEventListener('submit',async e=>{
    e.preventDefault();if(busy)return;feedback.hidden=true;
    const invalid=Array.from(form.elements).find(el=>el.willValidate&&!el.validity.valid);
    if(invalid){invalid.setAttribute('aria-invalid','true');const label=invalid.closest('label');const name=label?.childNodes[0]?.textContent?.trim()||invalid.name;showError('Complétez ou corrigez le champ : '+name+'.',invalid);invalid.scrollIntoView({block:'center',behavior:'smooth'});return;}
    if(!photo.files?.length||!photoReady){showError('Ajoutez une photo d’identité valide.',$('choose-photo'));return;}
    if(!form.querySelector('[name="education_levels"]:checked')){showError('Sélectionnez au moins un niveau d’études.',form.querySelector('[name="education_levels"]'));return;}
    const languages=form.querySelectorAll('[name="notification_languages"]:checked').length;
    if(languages<1||languages>2){showError('Choisissez une ou deux langues de notification.',form.querySelector('[name="notification_languages"]'));return;}
    if(!signed){showError('Apposez votre signature dans la zone prévue.',canvas);canvas.scrollIntoView({block:'center',behavior:'smooth'});return;}
    signature.value=exportSignature();
    setBusy(true,'Préparation et vérification du dossier…');
    try{
      const prepared=await preparePhoto();
      if(!navigator.onLine){
        const event=new CustomEvent('puna:membership-ready',{cancelable:true,detail:{photo:prepared,finished:()=>setBusy(false)}});
        if(form.dispatchEvent(event)){setBusy(false);showError('Connexion indisponible. Les données sont conservées dans le formulaire. Reconnectez-vous puis réessayez.');}
        return;
      }
      const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),12000);
      try{
        const response=await fetch(form.dataset.tokenUrl,{credentials:'same-origin',cache:'no-store',signal:controller.signal});
        const data=await response.json();if(!response.ok||!data.csrf_token)throw Error('Le jeton de sécurité n’a pas pu être renouvelé.');
        form.querySelector('[name="csrf_token"]').value=data.csrf_token;
      }finally{clearTimeout(timeout);}
      progress.textContent='Transmission sécurisée au serveur. Patientez…';
      HTMLFormElement.prototype.submit.call(form);
    }catch(error){setBusy(false);showError('Impossible de transmettre le dossier. Vérifiez la connexion puis réessayez : '+(error.message||'Erreur de connexion'));}
  });
  form.addEventListener('puna:membership-reset',()=>{form.reset();resetPhoto();clearSignature();form.dispatchEvent(new Event('puna:geography-reset'));setBusy(false);});
  window.addEventListener('pageshow',()=>{setBusy(false);});
  const serverErrors=$('server-form-errors');if(serverErrors){serverErrors.focus({preventScroll:true});serverErrors.scrollIntoView({block:'center'});}
})();
