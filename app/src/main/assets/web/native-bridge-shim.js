(function () {
  if (!window.NativeBridge) return;
  const origFetch = window.fetch.bind(window);
  const uploadPaths = {};

  function jsonResponse(obj, status = 200) {
    return new Response(JSON.stringify(obj), {
      status,
      headers: { "Content-Type": "application/json" }
    });
  }

  function bufferToBase64(buf) {
    const bytes = new Uint8Array(buf);
    let binary = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  window.fetch = async function (input, init) {
    const urlStr = typeof input === "string" ? input : (input && input.url ? input.url : "");
    let path = urlStr;
    try {
      path = new URL(urlStr, window.location.origin).pathname;
    } catch (_) {}

    if (path === "/api/health") {
      return jsonResponse(JSON.parse(window.NativeBridge.health()));
    }

    if (path.startsWith("/api/jobs/") && path.endsWith("/status")) {
      return jsonResponse(JSON.parse(window.NativeBridge.getJobStatus()));
    }

    // Upload init
    if (path === "/api/upload/init") {
      const body = init && init.body ? JSON.parse(init.body) : {};
      const res = JSON.parse(window.NativeBridge.initUpload(body.filename || "upload.zip"));
      if (res.upload_id && res.path) uploadPaths[res.upload_id] = res.path;
      return jsonResponse(res, res.ok ? 200 : 500);
    }

    // Upload chunk
    const chunkMatch = path.match(/^\/api\/upload\/([^/]+)\/chunk\/(\d+)$/);
    if (chunkMatch) {
      const uploadId = chunkMatch[1];
      let buf;
      if (init && init.body instanceof Blob) {
        buf = await init.body.arrayBuffer();
      } else if (init && init.body instanceof ArrayBuffer) {
        buf = init.body;
      } else {
        buf = await new Response(init.body).arrayBuffer();
      }
      const res = JSON.parse(window.NativeBridge.appendChunkBase64(uploadId, bufferToBase64(buf)));
      return jsonResponse(res, res.ok ? 200 : 500);
    }

    // Upload complete
    const completeMatch = path.match(/^\/api\/upload\/([^/]+)\/complete$/);
    if (completeMatch) {
      const uploadId = completeMatch[1];
      const res = JSON.parse(window.NativeBridge.completeUpload(uploadId));
      if (res.path) uploadPaths[uploadId] = res.path;
      return jsonResponse(res, res.ok ? 200 : 500);
    }

    // Inventory preview -> langsung scan ZIP di Rust Core
    if (path === "/api/inventory/preview-upload") {
      const body = init && init.body ? JSON.parse(init.body) : {};
      const uploadIds = body.upload_ids || [];
      const firstId = uploadIds[0];
      const zipPath = firstId ? uploadPaths[firstId] : null;
      if (!zipPath) {
        return jsonResponse({ ok: false, detail: "File ZIP belum siap untuk dipindai." }, 400);
      }
      const sessionId = "sess-" + Date.now();
      const res = JSON.parse(window.NativeBridge.scanZip(sessionId, zipPath));
      return jsonResponse(res, res.ok ? 200 : 500);
    }

    if (path.startsWith("/api/inventory/progress/")) {
      return jsonResponse({ status: "completed", percent: 100, stage_label: "Selesai", message: "Dipindai dengan Rust Core" });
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
