(()=>{document.addEventListener('invalid',event=>{
  const input=event.target,form=input.form;if(!form||form.id==='puna-membership-form'||!input.willValidate)return;
  input.setAttribute('aria-invalid','true');
  let msg=form.querySelector('.puna-native-error');
  if(!msg){msg=document.createElement('div');msg.className='puna-native-error';msg.setAttribute('role','alert');form.prepend(msg);}
  const name=input.labels?.[0]?.textContent?.trim()||input.placeholder||input.name||'ce champ';
  if(!msg.textContent)msg.textContent='Vérifiez '+name+' : '+input.validationMessage;
},true);
function clear(event){const input=event.target;if(!input.form||input.form.id==='puna-membership-form')return;input.removeAttribute('aria-invalid');input.form.querySelector('.puna-native-error')?.remove();}
document.addEventListener('input',clear);document.addEventListener('change',clear);
})();