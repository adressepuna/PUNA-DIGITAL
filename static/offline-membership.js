(() => {
  const form = document.getElementById('puna-membership-form');
  if (!form || !('indexedDB' in window) || !crypto.subtle) return;
  const syncUrl = form.dataset.syncUrl || '/adhesion';
  const dbName = 'puna-membership-v1';
  const openDb = () => new Promise((resolve, reject) => {
    const req = indexedDB.open(dbName, 1);
    req.onupgradeneeded = () => req.result.createObjectStore('queue', { keyPath: 'id' });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  const store = async (mode, action, value) => {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction('queue', mode);
      const req = action === 'getAll' ? tx.objectStore('queue').getAll()
        : action === 'put' ? tx.objectStore('queue').put(value)
        : tx.objectStore('queue').delete(value);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
      tx.oncomplete = () => db.close();
    });
  };
  const bytesToB64 = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes)));
  const b64ToBytes = value => Uint8Array.from(atob(value), c => c.charCodeAt(0));
  async function encryptObject(data, passphrase) {
    const enc = new TextEncoder(), salt = crypto.getRandomValues(new Uint8Array(16));
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const material = await crypto.subtle.importKey('raw', enc.encode(passphrase), 'PBKDF2', false, ['deriveKey']);
    const key = await crypto.subtle.deriveKey({name:'PBKDF2',salt,iterations:310000,hash:'SHA-256'}, material, {name:'AES-GCM',length:256}, false, ['encrypt']);
    const cipher = await crypto.subtle.encrypt({name:'AES-GCM',iv}, key, enc.encode(JSON.stringify(data)));
    return {id: crypto.randomUUID(), salt:bytesToB64(salt), iv:bytesToB64(iv), cipher:bytesToB64(cipher), createdAt:new Date().toISOString()};
  }
  async function decryptObject(record, passphrase) {
    const enc = new TextEncoder();
    const material = await crypto.subtle.importKey('raw', enc.encode(passphrase), 'PBKDF2', false, ['deriveKey']);
    const key = await crypto.subtle.deriveKey({name:'PBKDF2',salt:b64ToBytes(record.salt),iterations:310000,hash:'SHA-256'}, material, {name:'AES-GCM',length:256}, false, ['decrypt']);
    const plain = await crypto.subtle.decrypt({name:'AES-GCM',iv:b64ToBytes(record.iv)}, key, b64ToBytes(record.cipher));
    return JSON.parse(new TextDecoder().decode(plain));
  }
  const fileToDataUrl = file => new Promise((resolve,reject) => {
    const reader = new FileReader(); reader.onload=()=>resolve(reader.result); reader.onerror=()=>reject(reader.error); reader.readAsDataURL(file);
  });
  const panel = document.createElement('aside');
  panel.className = 'offline-membership-panel';
  panel.innerHTML = '<strong>Mode hors connexion</strong><p id="puna-offline-status" role="status">Vos demandes peuvent être mises en attente sous forme chiffrée sur cet appareil.</p><button type="button" id="puna-sync-queue" class="btn-gold">Synchroniser les demandes en attente</button>';
  form.append(panel);
  const status = panel.querySelector('#puna-offline-status'), syncButton = panel.querySelector('#puna-sync-queue');
  const refresh = async () => {
    try { const items=await store('readonly','getAll'); status.textContent = items.length ? items.length+' demande(s) chiffrée(s) en attente de synchronisation.' : (navigator.onLine ? 'Connexion disponible. Aucune demande en attente.' : 'Hors connexion. Vous pouvez enregistrer une demande chiffrée.'); }
    catch (_) { status.textContent='Le stockage sécurisé de ce navigateur est indisponible.'; }
  };
  async function queueForm() {
    const pass1 = prompt('Créez une phrase secrète (12 caractères minimum) pour chiffrer cette demande sur cet appareil.');
    if (!pass1 || pass1.length < 12) { alert('Phrase secrète trop courte. Aucune donnée n’a été enregistrée.'); return; }
    const pass2 = prompt('Confirmez votre phrase secrète.');
    if (pass1 !== pass2) { alert('Les phrases secrètes ne correspondent pas.'); return; }
    const fields = {};
    for (const [key,value] of new FormData(form).entries()) {
      if (key === 'photo') continue;
      if (key === 'education_levels') (fields[key] ||= []).push(value); else fields[key] = value;
    }
    const photo = form.querySelector('[name="photo"]').files[0];
    if (!photo) { alert('Ajoutez une photo avant l’enregistrement hors connexion.'); return; }
    fields.photo_data_url = await fileToDataUrl(photo);
    const record = await encryptObject(fields, pass1);
    await store('readwrite','put',record);
    status.textContent='Demande enregistrée sous forme chiffrée. Conservez votre phrase secrète : elle sera nécessaire pour synchroniser.';
    form.reset();
    await refresh();
  }
  async function syncQueue() {
    if (!navigator.onLine) { alert('Une connexion Internet est nécessaire pour synchroniser.'); return; }
    const records = await store('readonly','getAll');
    if (!records.length) { await refresh(); return; }
    const isPublicSubmission = new URL(syncUrl, window.location.href).pathname === '/adhesion';
    // Turnstile tokens are single-use. Never bypass the public anti-bot check:
    // require a token solved on this page and submit only one queued record per token.
    const turnstileToken = isPublicSubmission
      ? (form.querySelector('input[name="cf-turnstile-response"]')?.value || '').trim()
      : '';
    if (isPublicSubmission && !turnstileToken) {
      alert('Pour synchroniser une demande publique, complétez d’abord la vérification anti-robot sur cette page.');
      return;
    }
    const passphrase = prompt('Saisissez la phrase secrète utilisée lors de l’enregistrement hors connexion.');
    if (!passphrase) return;
    syncButton.disabled = true;
    try {
      const recordsToSync = isPublicSubmission ? records.slice(0, 1) : records;
      for (const record of recordsToSync) {
        const fields = await decryptObject(record, passphrase);
        const fresh = await fetch(syncUrl, {credentials:'same-origin',cache:'no-store'});
        if (!fresh.ok) throw new Error('Impossible de renouveler le jeton de sécurité.');
        const html = await fresh.text();
        const parsed = new DOMParser().parseFromString(html,'text/html');
        const csrf = parsed.querySelector('input[name="csrf_token"]')?.value;
        if (!csrf) throw new Error('Jeton de sécurité introuvable.');
        const body = new FormData();
        for (const [key,value] of Object.entries(fields)) {
          if (key === 'photo_data_url') continue;
          if (Array.isArray(value)) value.forEach(v=>body.append(key,v)); else body.append(key,value);
        }
        body.set('csrf_token',csrf);
        if (isPublicSubmission) body.set('cf-turnstile-response',turnstileToken);
        const blob = await (await fetch(fields.photo_data_url)).blob();
        body.set('photo',new File([blob],'portrait-adhesion.jpg',{type:blob.type || 'image/jpeg'}));
        const response = await fetch(syncUrl,{method:'POST',body,credentials:'same-origin',redirect:'follow'});
        if (!response.ok || !response.url.includes(syncUrl)) throw new Error('La demande n’a pas été acceptée. Elle reste chiffrée sur cet appareil.');
        await store('readwrite','delete',record.id);
      }
      if (isPublicSubmission && records.length > 1) {
        alert('Une demande a été synchronisée. Pour chaque demande restante, complétez à nouveau la vérification anti-robot puis relancez la synchronisation.');
      } else {
        alert('Synchronisation terminée. Vérifiez les références de dépôt affichées pour chaque demande.');
      }
    } catch (error) { alert(error.message || 'Synchronisation impossible. La demande chiffrée est conservée.'); }
    finally { syncButton.disabled=false; await refresh(); }
  }
  form.addEventListener('submit', async event => {
    if (navigator.onLine) return;
    event.preventDefault();
    try { await queueForm(); } catch (_) { alert('Impossible de chiffrer et conserver cette demande.'); }
  });
  syncButton.addEventListener('click',syncQueue);
  window.addEventListener('online',refresh); window.addEventListener('offline',refresh);
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/service-worker.js').catch(()=>{});
  refresh();
})();