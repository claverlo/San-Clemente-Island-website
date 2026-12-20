// Shrink big phone photos in the browser before they upload.
// Faster on island internet, and the server never sees a huge file.
// If a photo can't be read here (for example an unusual format), it's sent as is.
(function () {
  const MAX_SIDE = 2000;           // longest side in pixels
  const SHRINK_OVER = 1.5 * 1024 * 1024; // only touch photos bigger than 1.5 MB
  if (!window.DataTransfer || !HTMLCanvasElement.prototype.toBlob) return;

  function loadImage(file) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => { URL.revokeObjectURL(url); resolve(img); };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('unreadable')); };
      img.src = url;
    });
  }

  async function shrink(file) {
    if (!file.type.startsWith('image/') || file.type === 'image/gif' || file.size <= SHRINK_OVER) return file;
    try {
      const img = await loadImage(file);
      const scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(img.naturalWidth * scale);
      canvas.height = Math.round(img.naturalHeight * scale);
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.85));
      if (!blob || blob.size >= file.size) return file;
      const name = file.name.replace(/\.[^.]+$/, '') + '.jpg';
      return new File([blob], name, { type: 'image/jpeg', lastModified: Date.now() });
    } catch (error) {
      return file;
    }
  }

  const pending = new WeakMap(); // form -> promise of photos still shrinking
  // The listing form keeps its own photo list (main.js) and calls these itself.
  window.SCIPhotos = { shrink, track: (form, job) => { if (form) pending.set(form, job); } };

  document.addEventListener('change', (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || input.type !== 'file' || !input.files.length) return;
    if (input.hasAttribute('data-own-shrink')) return;
    if (input.dataset.shrinking === 'done') { delete input.dataset.shrinking; return; }
    const files = Array.from(input.files);
    if (!files.some((file) => file.type.startsWith('image/') && file.size > SHRINK_OVER)) return;
    const job = Promise.all(files.map(shrink)).then((smaller) => {
      const list = new DataTransfer();
      smaller.forEach((file) => list.items.add(file));
      input.files = list.files;
      input.dataset.shrinking = 'done';
      input.dispatchEvent(new Event('change', { bubbles: true })); // let previews update
    });
    if (input.form) pending.set(input.form, job);
  }, true);

  // If someone taps Post while photos are still shrinking, wait for them first.
  document.addEventListener('submit', (event) => {
    const form = event.target;
    const job = pending.get(form);
    if (!job) return;
    event.preventDefault();
    pending.delete(form);
    const submitter = event.submitter;
    job.finally(() => (form.requestSubmit ? form.requestSubmit(submitter) : form.submit()));
  }, true);
})();
