(function () {
  if (!window.NativeBridge) return;
  const origFetch = window.fetch.bind(window);
  const OrigXHR = window.XMLHttpRequest;
  const uploadMeta = {};
  const sessions = {};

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

  async function uploadSingleFileToNative(file) {
    const initRes = JSON.parse(window.NativeBridge.initUpload(file.name || "file.bin"));
    if (!initRes.ok) throw new Error(initRes.detail || "Gagal init upload file");
    const chunkSize = initRes.chunk_size || 1048576;
    const total = Math.max(1, Math.ceil(file.size / chunkSize));
    for (let i = 0; i < total; i++) {
      const slice = file.slice(i * chunkSize, Math.min(file.size, (i + 1) * chunkSize));
      const b64 = await blobToBase64(slice);
      const r = JSON.parse(window.NativeBridge.writeChunkBase64(initRes.upload_id, i, b64));
      if (!r.ok) throw new Error(r.detail || "Gagal kirim chunk file");
    }
    const done = JSON.parse(window.NativeBridge.completeUpload(initRes.upload_id));
    if (!done.ok) throw new Error(done.detail || "Gagal finalisasi file");
    return { uploadId: initRes.upload_id, path: done.path };
  }

  function recalcSession(sess) {
    const items = sess.items || [];
    sess.photos = items;
    sess.total_photos = items.length;
    sess.photo_count = items.length;
    sess.needs_review = items.filter(it => it.needs_review).length;
    sess.ready = items.length - sess.needs_review;
    return sess;
  }

  // --- Intercept XMLHttpRequest khusus untuk POST /api/generate ---
  function NativeXHR() {
    this._method = "GET";
    this._url = "";
    this._headers = {};
    this._respHeaders = {};
    this.status = 0;
    this.readyState = 0;
    this.response = null;
    this.responseType = "";
    this.upload = { onprogress: null };
    this.onload = null;
    this.onerror = null;
    this.onloadend = null;
    this._native = false;
    this._real = null;
  }

  NativeXHR.prototype.open = function (method, url) {
    this._method = String(method || "GET").toUpperCase();
    this._url = String(url || "");
    let path = this._url;
    try { path = new URL(this._url, window.location.origin).pathname; } catch (_) {}
    if (this._method === "POST" && path === "/api/generate") {
      this._native = true;
      this.readyState = 1;
      return;
    }
    this._real = new OrigXHR();
    this._real.open.apply(this._real, arguments);
  };

  NativeXHR.prototype.setRequestHeader = function (k, v) {
    if (this._native) this._headers[k] = v;
    else if (this._real) this._real.setRequestHeader(k, v);
  };

  NativeXHR.prototype.getResponseHeader = function (name) {
    if (!this._native) return this._real ? this._real.getResponseHeader(name) : null;
    const key = String(name || "").toLowerCase();
    return this._respHeaders[key] !== undefined ? this._respHeaders[key] : null;
  };

  NativeXHR.prototype.send = function (body) {
    if (!this._native) {
      if (this._real) {
        this._real.responseType = this.responseType;
        this._real.onload = this.onload;
        this._real.onerror = this.onerror;
        this._real.onloadend = this.onloadend;
        this._real.send(body);
      }
      return;
    }

    const self = this;
    (async () => {
      try {
        if (self.upload && typeof self.upload.onprogress === "function") {
          self.upload.onprogress({ lengthComputable: true, loaded: 1, total: 1 });
        }

        let projectJson = "{}";
        let templateUploadId = "";
        if (body instanceof FormData) {
          const p = body.get("project");
          if (typeof p === "string") projectJson = p;
          const tpl = body.get("workbook_template");
          if (tpl instanceof File && tpl.size > 0) {
            const up = await uploadSingleFileToNative(tpl);
            templateUploadId = up.uploadId;
          }
        }

        const manifest = JSON.parse(projectJson);
        const jobId = manifest.job_id || "00000000000000000000000000000000";
        const res = JSON.parse(window.NativeBridge.generateWorkbook(jobId, projectJson, templateUploadId));

        if (!res.ok) {
          self.status = 400;
          self.readyState = 4;
          self.response = new Blob([JSON.stringify({ detail: res.detail || "Generate gagal" })], { type: "application/json" });
          if (typeof self.onload === "function") self.onload();
          if (typeof self.onloadend === "function") self.onloadend();
          return;
        }

        const fname = res.filename || "Workbook_Dokumentasi.xlsx";
        self._respHeaders = {
          "x-wg-job-id": String(res.job_id || jobId),
          "x-wg-artifact-sha256": String(res.sha256 || ""),
          "x-wg-artifact-size": String(res.size_bytes || 0),
          "x-wg-download-url": String(res.download_url || `/api/jobs/${jobId}/download`),
          "content-disposition": `attachment; filename="${fname}"`
        };
        if (Array.isArray(res.warnings) && res.warnings.length > 0) {
          self._respHeaders["x-wg-warnings"] = encodeURIComponent(JSON.stringify(res.warnings));
        }

        self.status = 200;
        self.readyState = 4;
        self.response = new Blob([], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
        if (typeof self.onload === "function") self.onload();
        if (typeof self.onloadend === "function") self.onloadend();
      } catch (err) {
        self.status = 500;
        self.readyState = 4;
        self.response = new Blob([JSON.stringify({ detail: String(err && err.message ? err.message : err) })], { type: "application/json" });
        if (typeof self.onload === "function") self.onload();
        if (typeof self.onloadend === "function") self.onloadend();
      }
    })();
  };

  window.XMLHttpRequest = NativeXHR;

  // --- Intercept window.fetch ---
  window.fetch = async function (input, init) {
    const urlStr = typeof input === "string" ? input : (input && input.url ? input.url : "");
    let path = urlStr;
    try { path = new URL(urlStr, window.location.origin).pathname; } catch (_) {}

    if (path === "/api/health") return jsonResponse(JSON.parse(window.NativeBridge.health()));
    if (path === "/api/auth/status") return jsonResponse({ ok: true, required: false, authenticated: true });
    if (path === "/api/config/schema") return jsonResponse({ groups: [] });
    if (path === "/api/config/default") return jsonResponse({});
    if (path === "/api/config/profile") return jsonResponse({ ok: true });
    if (path === "/api/template/catalog") return jsonResponse({ pole_templates: [] });

    // --- Upload resumable lokal ---
    if (path === "/api/upload/init") {
      const body = init && init.body ? JSON.parse(init.body) : {};
      const res = JSON.parse(window.NativeBridge.initUpload(body.filename || "upload.bin"));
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
      if (init && init.body instanceof Blob) blob = init.body;
      else if (init && init.body instanceof ArrayBuffer) blob = new Blob([init.body]);
      else blob = await new Response(init.body).blob();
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

    // --- Inventory preview (ZIP + foto satuan sekaligus) ---
    if (path === "/api/inventory/preview-upload") {
      const body = init && init.body ? JSON.parse(init.body) : {};
      const uploadIds = body.upload_ids || [];
      const paths = uploadIds.map(id => uploadMeta[id] && uploadMeta[id].path).filter(Boolean);
      if (!paths.length) {
        return jsonResponse({ ok: false, detail: "Berkas sumber belum selesai digabungkan." }, 400);
      }
      const sessionId = "sess-" + Date.now();
      const res = JSON.parse(window.NativeBridge.scanZip(sessionId, JSON.stringify({ workflow: body.workflow || "pole", paths })));
      if (!res.ok) {
        return jsonResponse({ ok: false, detail: res.error || "Pemeriksaan foto gagal" }, 400);
      }
      sessions[sessionId] = recalcSession(res);
      return jsonResponse(sessions[sessionId], 200);
    }

    if (path.startsWith("/api/inventory/progress/")) {
      return jsonResponse({ status: "completed", percent: 100, stage_label: "Selesai", message: "Dipindai dengan Rust Core" });
    }

    // --- Inventory session: corrections, delete, duplicate, get ---
    const corrMatch = path.match(/^\/api\/inventory\/session\/([^/]+)\/corrections$/);
    if (corrMatch) {
      const sid = corrMatch[1];
      const sess = sessions[sid];
      if (!sess) return jsonResponse({ ok: false, detail: "Sesi inventaris tidak ditemukan." }, 404);
      const body = init && init.body ? JSON.parse(init.body) : {};
      const corr = body.corrections || {};
      sess.corrections = { ...(sess.corrections || {}), ...corr };
      for (const item of (sess.items || [])) {
        const c = sess.corrections[item.relative_path] || sess.corrections[item.path];
        if (c) {
          if (c.group_code !== undefined) item.group_code = c.group_code;
          if (c.status !== undefined) item.status = c.status;
          if (c.order !== undefined) item.order = c.order;
          item.needs_review = false;
        }
      }
      if (window.NativeBridge.applyCorrections) { try { window.NativeBridge.applyCorrections(sid, JSON.stringify(sess.corrections || {})); } catch (_) {} }
      return jsonResponse(recalcSession(sess), 200);
    }

    const delMatch = path.match(/^\/api\/inventory\/session\/([^/]+)\/photos\/delete$/);
    if (delMatch) {
      const sid = delMatch[1];
      const sess = sessions[sid];
      if (!sess) return jsonResponse({ ok: false, detail: "Sesi inventaris tidak ditemukan." }, 404);
      const body = init && init.body ? JSON.parse(init.body) : {};
      const delSet = new Set(body.paths || []);
      sess.items = (sess.items || []).filter(it => !delSet.has(it.relative_path) && !delSet.has(it.path));
      return jsonResponse(recalcSession(sess), 200);
    }

    const dupMatch = path.match(/^\/api\/inventory\/session\/([^/]+)\/photos\/duplicate$/);
    if (dupMatch) {
      const sid = dupMatch[1];
      const sess = sessions[sid];
      if (!sess) return jsonResponse({ ok: false, detail: "Sesi inventaris tidak ditemukan." }, 404);
      const body = init && init.body ? JSON.parse(init.body) : {};
      const src = (sess.items || []).find(it => it.relative_path === body.path || it.path === body.path);
      if (!src) return jsonResponse({ ok: false, detail: "Foto sumber tidak ditemukan." }, 404);
      const count = Math.max(1, Number(body.count || 1));
      for (let i = 0; i < count; i++) {
        const copyPath = `${src.relative_path}#dup${Date.now()}_${i}`;
        sess.items.push({ ...src, path: copyPath, relative_path: copyPath, group_code: body.target_group || src.group_code });
      }
      return jsonResponse(recalcSession(sess), 200);
    }

    const getSessMatch = path.match(/^\/api\/inventory\/session\/([^/]+)$/);
    if (getSessMatch) {
      const sess = sessions[getSessMatch[1]];
      if (!sess) return jsonResponse({ ok: false, detail: "Sesi tidak ditemukan" }, 404);
      return jsonResponse(sess, 200);
    }

    // --- Template inspect via Rust OOXML ---
    if (path === "/api/template/inspect" && init && init.body instanceof FormData) {
      try {
        const file = init.body.get("file");
        if (!(file instanceof File)) return jsonResponse({ ok: false, detail: "File template kosong" }, 400);
        const up = await uploadSingleFileToNative(file);
        const res = JSON.parse(window.NativeBridge.inspectXlsx(up.path));
        if (!res.ok) return jsonResponse({ ok: false, detail: res.error || "Template tidak valid" }, 400);
        return jsonResponse({
          ok: true,
          sheets: res.sheets || [],
          template_capacity: res.media_count || 0,
          message: "Diperiksa oleh Rust OOXML."
        }, 200);
      } catch (e) {
        return jsonResponse({ ok: false, detail: String(e.message || e) }, 400);
      }
    }

    // --- Captions parse (TXT/CSV lokal) ---
    if (path === "/api/captions/parse" && init && init.body instanceof FormData) {
      const file = init.body.get("file");
      if (!(file instanceof File)) return jsonResponse({ ok: false, detail: "File caption kosong" }, 400);
      const text = await file.text();
      const lines = text.split(/\r?\n/);
      const emptyPositions = [];
      lines.forEach((l, idx) => { if (!l.trim()) emptyPositions.push(idx + 1); });
      return jsonResponse({ ok: true, captions: lines, count: lines.length, empty_positions: emptyPositions }, 200);
    }

    if (path.startsWith("/api/jobs/") && path.endsWith("/status")) {
      return jsonResponse(JSON.parse(window.NativeBridge.getJobStatus()));
    }

    if (path.startsWith("/api/captions/dokumen-atp/")) {
      return jsonResponse({ ok: false, detail: "Inspeksi Dokumen ATP otomatis sedang dalam tahap porting ke Rust." }, 501);
    }

    return origFetch(input, init);
  };
})();
