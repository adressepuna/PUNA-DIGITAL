/* Local preview and optional non-destructive crop, no external service. */
(() => {
  const create = (tag, text, className) => {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (className) el.className = className;
    return el;
  };
  const button = (text, fn, primary = false) => {
    const el = create('button', text); el.type = 'button'; el.addEventListener('click', fn);
    if (primary) el.dataset.primary = 'true'; return el;
  };
  document.querySelectorAll('input[type=file][data-image-editor]').forEach(input => {
    const box = create('div', '', 'puna-image-editors');
    const label = input.closest('label'); (label || input).insertAdjacentElement('afterend', box);
    const ratio = input.dataset.imageEditor === 'portrait' ? 4 / 5 : input.dataset.imageEditor === 'landscape' ? 16 / 9 : 4 / 3;
    let generation = 0, originals = [], files = [], urls = [], pending = 0;
    const sync = () => {
      const dt = new DataTransfer();
      files.forEach(file => dt.items.add(file));
      input.files = dt.files;
    };
    input.form?.addEventListener('submit', e => {
      if (pending) { e.preventDefault(); window.alert('Attendez la fin du traitement de la photo.'); }
    });
    input.addEventListener('change', () => {
      generation++; const version = generation; pending = 0;
      urls.forEach(url => URL.revokeObjectURL(url)); urls = [];
      originals = Array.from(input.files); files = [...originals]; box.replaceChildren();
      originals.forEach((file, index) => {
        if (!file.type.startsWith('image/')) return;
        const card = create('section', '', 'puna-image-editor');
        const title = create('strong', file.name);
        const preview = create('div', '', 'puna-image-editor-preview');
        const img = create('img'); img.alt = 'Aperçu de la photo sélectionnée';
        const url = URL.createObjectURL(file); urls.push(url); img.src = url;
        const canvas = create('canvas'); canvas.hidden = true; canvas.setAttribute('aria-label','Aperçu du recadrage');
        preview.append(img, canvas);
        const status = create('span', 'Photo originale — aucun recadrage appliqué.', 'puna-image-editor-status');
        status.setAttribute('role','status');
        const controls = create('div', '', 'puna-image-editor-controls'); controls.hidden = true;
        const actions = create('div', '', 'puna-media-actions');
        let zoom, x, y;
        const range = (name, min, max, value, step) => {
          const l = create('label', name), r = create('input');
          r.type = 'range'; r.min = min; r.max = max; r.step = step; r.value = value;
          l.append(r); controls.append(l); r.addEventListener('input', render); return r;
        };
        const render = () => {
          if (!img.naturalWidth || !img.naturalHeight) return;
          const iw = img.naturalWidth, ih = img.naturalHeight;
          const baseW = Math.min(iw, ih * ratio), baseH = baseW / ratio;
          const w = baseW / Number(zoom.value), h = baseH / Number(zoom.value);
          const left = (iw - w) * Number(x.value) / 100, top = (ih - h) * Number(y.value) / 100;
          canvas.width = Math.min(1500, Math.max(1, Math.round(w)));
          canvas.height = Math.max(1, Math.round(canvas.width / ratio));
          const ctx = canvas.getContext('2d');
          ctx.fillStyle = '#ffffff'; ctx.fillRect(0,0,canvas.width,canvas.height);
          ctx.drawImage(img, left, top, w, h, 0, 0, canvas.width, canvas.height);
        };
        zoom = range('Zoom', 1, 3, 1, 0.02); x = range('Position horizontale', 0, 100, 50, 1); y = range('Position verticale', 0, 100, 50, 1);
        const crop = button('Rogner', () => {
          if (!img.complete || !img.naturalWidth) { status.textContent = 'Image non disponible pour le recadrage.'; return; }
          controls.hidden = false; canvas.hidden = false; img.hidden = true; render();
          status.textContent = 'Ajustez puis cliquez sur Appliquer le recadrage.';
        });
        const apply = button('Appliquer le recadrage', () => {
          if (pending || !img.naturalWidth || !canvas.width) return;
          if (!window.DataTransfer) { status.textContent = 'Le recadrage nécessite un navigateur récent.'; return; }
          pending++; apply.disabled = true;
          canvas.toBlob(blob => {
            if (version !== generation) return;
            try {
              if (!blob) throw new Error('Image vide');
              files[index] = new File([blob], file.name.replace(/\.[^.]+$/, '') + '-rogne.jpg', {type:'image/jpeg', lastModified:Date.now()});
              sync(); controls.hidden = true;
              status.textContent = 'Recadrage appliqué. Enregistrez le formulaire pour le conserver.';
            } catch (_) {
              files[index] = originals[index];
              status.textContent = 'Impossible d’appliquer le recadrage. Choisissez de nouveau le fichier.';
            } finally { pending--; apply.disabled = false; }
          }, 'image/jpeg', 0.87);
        }, true);
        controls.append(apply);
        const reset = button('Conserver l’original', () => {
          if (pending) return;
          files[index] = originals[index];
          try { sync(); } catch (_) { status.textContent = 'Sélectionnez à nouveau le fichier original.'; return; }
          controls.hidden = true; canvas.hidden = true; img.hidden = false; zoom.value=1; x.value=50; y.value=50;
          status.textContent = 'Photo originale — aucun recadrage appliqué.';
        });
        actions.append(crop, reset); card.append(title, preview, status, actions, controls); box.append(card);
        img.addEventListener('error', () => { crop.disabled = true; status.textContent = 'Aperçu indisponible. Vérifiez le format du fichier.'; });
      });
    });
  });
})();
