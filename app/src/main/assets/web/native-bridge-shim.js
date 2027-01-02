(function () {
  if (!window.NativeBridge) return;
  const origFetch = window.fetch.bind(window);

  function jsonResponse(obj, status = 200) {
    return new Response(JSON.stringify(obj), {
      status,
      headers: { "Content-Type": "application/json" }
    });
  }

  window.fetch = async function (input, init) {
    const urlStr = typeof input === "string" ? input : (input && input.url ? input.url : "");
    let path = urlStr;
    try {
      path = new URL(urlStr, window.location.origin).pathname;
    } catch (_) {}

    // 1. Health & status
    if (path === "/api/health") {
      try {
        return jsonResponse(JSON.parse(window.NativeBridge.health()));
      } catch (e) {
        return jsonResponse({ ok: false, error: String(e) }, 500);
      }
    }

    // 2. Job status
    if (path.startsWith("/api/jobs/") && path.endsWith("/status")) {
      try {
        return jsonResponse(JSON.parse(window.NativeBridge.getJobStatus()));
      } catch (e) {
        return jsonResponse({ ok: false, status: "failed", message: String(e) }, 500);
      }
    }

    // 3. Fallback untuk endpoint lain yang belum di-port penuh ke Rust
    if (
      path.startsWith("/api/upload/") ||
      path.startsWith("/api/inventory/") ||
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
