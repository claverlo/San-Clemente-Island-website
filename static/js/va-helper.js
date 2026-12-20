// VA Helper page (same tool as github.com/claverlo/veteran-benefits-helper).
// Photos are shrunk and turned into JPEG in the browser (this also converts iPhone HEIC photos),
// so uploads are fast on a weak connection. PDFs are sent as they are.
(function () {
  const MAX_PAGES = 6;
  const MAX_SIDE = 2000;           // longest side of a photo, in pixels
  const pages = [];                // [{file: File|Blob, name, kind: "image"|"pdf", url}]

  const $ = (id) => document.getElementById(id);
  const form = $("va-form");
  if (!form) return;  // helper not turned on yet
  const list = $("va-pages"), status = $("va-status"), go = $("va-go");

  function shrinkImage(file) {
    return new Promise((resolve) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        const scale = Math.min(1, MAX_SIDE / Math.max(img.width, img.height));
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(img.width * scale);
        canvas.height = Math.round(img.height * scale);
        canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
        URL.revokeObjectURL(url);
        canvas.toBlob((blob) => resolve(blob || file), "image/jpeg", 0.85);
      };
      img.onerror = () => { URL.revokeObjectURL(url); resolve(null); };
      img.src = url;
    });
  }

  async function addFiles(fileList) {
    for (const file of fileList) {
      if (pages.length >= MAX_PAGES) { status.textContent = `Up to ${MAX_PAGES} pages at a time.`; break; }
      if (file.type === "application/pdf") {
        pages.push({ file, name: file.name, kind: "pdf" });
      } else if (file.type.startsWith("image/") || /\.(heic|heif)$/i.test(file.name)) {
        const blob = await shrinkImage(file);
        if (!blob) { status.textContent = `Couldn't open “${file.name}”. Try a JPG or PNG.`; continue; }
        pages.push({ file: blob, name: `page-${pages.length + 1}.jpg`, kind: "image", url: URL.createObjectURL(blob) });
      } else {
        status.textContent = `“${file.name}” isn't a photo or PDF.`;
      }
    }
    render();
  }

  function render() {
    list.replaceChildren();
    pages.forEach((p, i) => {
      const li = document.createElement("li");
      if (p.kind === "image") {
        const img = document.createElement("img");
        img.src = p.url; img.alt = `Page ${i + 1}`;
        li.append(img);
      } else {
        const span = document.createElement("span");
        span.className = "va-pdf"; span.textContent = "PDF";
        li.append(span);
      }
      const label = document.createElement("span");
      label.textContent = p.kind === "pdf" ? p.name : `Page ${i + 1}`;
      const rm = document.createElement("button");
      rm.type = "button"; rm.textContent = "Remove"; rm.className = "va-remove";
      rm.onclick = () => { if (p.url) URL.revokeObjectURL(p.url); pages.splice(i, 1); render(); };
      li.append(label, rm);
      list.append(li);
    });
  }

  ["va-camera", "va-upload"].forEach((id) => {
    $(id).addEventListener("change", (e) => { status.textContent = ""; addFiles(e.target.files); e.target.value = ""; });
  });

  function fill(id, items, make) {
    const box = $(id + "-box"), el = $(id);
    el.replaceChildren();
    (items || []).forEach((it) => el.append(...make(it)));
    box.hidden = !(items && items.length);
  }
  const li = (text) => { const x = document.createElement("li"); x.textContent = text; return [x]; };

  function showResult(r) {
    $("r-tag").textContent = r.good_news_or_bad_news;
    $("r-tag").dataset.kind = r.good_news_or_bad_news;
    $("r-type").textContent = r.document_type;
    $("r-summary").textContent = r.summary;
    fill("r-warnings", r.warnings, li);
    fill("r-deadlines", r.deadlines, (d) => li(`${d.date}: ${d.what}`));
    fill("r-steps", r.next_steps, li);
    fill("r-terms", r.terms_explained, (t) => {
      const dt = document.createElement("dt"); dt.textContent = t.term;
      const dd = document.createElement("dd"); dd.textContent = t.meaning;
      return [dt, dd];
    });
    fill("r-contact", r.who_to_contact, li);
    fill("r-questions", r.questions_to_ask, li);
    fill("r-unclear", r.unclear_parts, li);
    $("va-form").hidden = true;
    $("va-result").hidden = false;
    $("va-result").scrollIntoView({ behavior: "smooth" });
  }

  $("va-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("va-text").value.trim();
    if (!pages.length && !text) { status.textContent = "Please add a photo, a file, or paste the text first."; return; }

    const data = new FormData();
    pages.forEach((p) => data.append("files", p.file, p.name));
    data.append("text", text);
    data.append("question", $("va-question").value.trim());
    data.append("language", $("va-language").value);

    go.disabled = true;
    status.textContent = "Reading your letter… this can take up to a minute.";
    try {
      const res = await fetch(form.dataset.explainUrl, {
        method: "POST", body: data, credentials: "same-origin",
        headers: { "X-CSRFToken": form.querySelector("[name=csrfmiddlewaretoken]").value },
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.error || "Something went wrong. Please try again.");
      status.textContent = "";
      showResult(body);
    } catch (err) {
      status.textContent = err.message;
    } finally {
      go.disabled = false;
    }
  });

  $("va-again").addEventListener("click", () => {
    pages.forEach((p) => p.url && URL.revokeObjectURL(p.url));
    pages.length = 0; render();
    $("va-text").value = ""; $("va-question").value = "";
    $("va-result").hidden = true; $("va-form").hidden = false;
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
})();
