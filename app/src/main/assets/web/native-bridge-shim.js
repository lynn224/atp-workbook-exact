(function () {
  if (!window.NativeBridge) return;
  const origFetch = window.fetch.bind(window);
  const uploadMeta = {};

  function jsonResponse(obj, status = 200) {
    return new Response(JSON.stringify(obj), {
      status,
      headers: { "Content-Type": "application/json" }
    });
  }

  function blobToBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onloadend = () => {
        const res = String(reader.result || "");
        const comma = res.indexOf(",");
        resolve(comma >= 0 ? res.slice(comma + 1) : res);
      };
      reader.onerror = () => reject(reader.error || new Error("FileReader gagal"));
      reader.readAsDataURL(blob);
    });
  }

  window.fetch = async function (input, init) {
    const urlStr = typeof input === "string" ? input : (input && input.url ? input.url : "");
    let path = urlStr;
    try {
      path = new URL(urlStr, window.location.origin).pathname;
    } catch (_) {}

    // --- Endpoint inisialisasi UI ---
    if (path === "/api/health") {
      return jsonResponse(JSON.parse(window.NativeBridge.health()));
    }
    if (path === "/api/auth/status") {
      return jsonResponse({ ok: true, required: false, authenticated: true });
    }
    if (path === "/api/config/schema") {
      return jsonResponse({ groups: [] });
    }
    if (path === "/api/config/default") {
      return jsonResponse({});
    }
    if (path === "/api/template/catalog") {
      return jsonResponse({ pole_templates: [] });
    }

    // --- Upload resumable lokal (tanpa HTTP) ---
    if (path === "/api/upload/init") {
      const body = init && init.body ? JSON.parse(init.body) : {};
      const res = JSON.parse(window.NativeBridge.initUpload(body.filename || "upload.zip"));
      if (res.upload_id) {
        uploadMeta[res.upload_id] = { expectedSize: Number(body.size || 0), path: null, actualSize: 0 };
      }
      return jsonResponse(res, res.ok ? 200 : 500);
    }

    const chunkMatch = path.match(/^\/api\/upload\/([^/]+)\/chunk\/(\d+)$/);
    if (chunkMatch) {
      const uploadId = chunkMatch[1];
      const chunkIndex = parseInt(chunkMatch[2], 10);
      let blob;
      if (init && init.body instanceof Blob) {
        blob = init.body;
      } else if (init && init.body instanceof ArrayBuffer) {
        blob = new Blob([init.body]);
      } else {
        blob = await new Response(init.body).blob();
      }
      const b64 = await blobToBase64(blob);
      const res = JSON.parse(window.NativeBridge.writeChunkBase64(uploadId, chunkIndex, b64));
      return jsonResponse(res, res.ok ? 200 : 500);
    }

    const completeMatch = path.match(/^\/api\/upload\/([^/]+)\/complete$/);
    if (completeMatch) {
      const uploadId = completeMatch[1];
      const res = JSON.parse(window.NativeBridge.completeUpload(uploadId));
      if (res.ok && res.path) {
        uploadMeta[uploadId] = { ...(uploadMeta[uploadId] || {}), path: res.path, actualSize: Number(res.size || 0) };
      }
      return jsonResponse(res, res.ok ? 200 : 500);
    }

    // --- Inventory preview -> Rust Core ---
    if (path === "/api/inventory/preview-upload") {
      const body = init && init.body ? JSON.parse(init.body) : {};
      const uploadIds = body.upload_ids || [];
      const firstId = uploadIds[0];
      const meta = firstId ? uploadMeta[firstId] : null;
      if (!meta || !meta.path) {
        return jsonResponse({ ok: false, detail: "File ZIP belum selesai digabungkan." }, 400);
      }
      if (meta.expectedSize > 0 && meta.actualSize > 0 && meta.expectedSize !== meta.actualSize) {
        return jsonResponse({
          ok: false,
          detail: `Ukuran ZIP tidak cocok (diterima ${meta.actualSize} byte, seharusnya ${meta.expectedSize} byte).`
        }, 400);
      }
      const sessionId = "sess-" + Date.now();
      const res = JSON.parse(window.NativeBridge.scanZip(sessionId, meta.path));
      if (!res.ok) {
        return jsonResponse({
          ok: false,
          detail: `${res.error || "Scan ZIP gagal"} (size=${meta.actualSize || 0} byte)`
        }, 400);
      }
      return jsonResponse(res, 200);
    }

    if (path.startsWith("/api/inventory/progress/")) {
      return jsonResponse({ status: "completed", percent: 100, stage_label: "Selesai", message: "Dipindai dengan Rust Core" });
    }

    if (path.startsWith("/api/inventory/session/")) {
      return jsonResponse({ ok: false, detail: "Sesi belum tersedia" }, 404);
    }

    if (path.startsWith("/api/jobs/") && path.endsWith("/status")) {
      return jsonResponse(JSON.parse(window.NativeBridge.getJobStatus()));
    }

    if (
      path.startsWith("/api/template/") ||
      path.startsWith("/api/config/") ||
      path.startsWith("/api/captions/")
    ) {
      return jsonResponse({
        ok: false,
        detail: `Endpoint ${path} sedang dalam tahap porting ke Rust Core (native-rust).`
      }, 501);
    }

    return origFetch(input, init);
  };
})();
