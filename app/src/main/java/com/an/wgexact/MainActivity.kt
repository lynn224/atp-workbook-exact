package com.an.wgexact

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import java.io.ByteArrayInputStream

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private val appHost = "appassets.androidplatform.net"
    private val appOrigin = "https://$appHost"

    private val fileChooserLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val callback = filePathCallback ?: return@registerForActivityResult
        val data = result.data
        val uris = if (result.resultCode == RESULT_OK && data != null) {
            when {
                data.clipData != null -> Array(data.clipData!!.itemCount) { i -> data.clipData!!.getItemAt(i).uri }
                data.data != null -> arrayOf(data.data!!)
                else -> null
            }
        } else null
        callback.onReceiveValue(uris)
        filePathCallback = null
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        webView = WebView(this)
        setContentView(webView)

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = true
            cacheMode = WebSettings.LOAD_NO_CACHE
        }
        webView.clearCache(true)
        NativeBridge.attachContext(this)
        webView.addJavascriptInterface(NativeBridge, "NativeBridge")

        webView.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(
                view: WebView?,
                request: WebResourceRequest?
            ): WebResourceResponse? {
                val uri = request?.url ?: return null
                if (uri.host != appHost) return null

                val path = uri.path ?: "/"

                // Thumbnail foto langsung dari Rust JNI tanpa HTTP
                if (path.startsWith("/api/inventory/session/") && path.endsWith("/photo")) {
                    val parts = path.split("/")
                    val sessionId = parts.getOrNull(4).orEmpty()
                    val photoName = uri.getQueryParameter("path") ?: uri.getQueryParameter("name").orEmpty()
                    val bytes = NativeBridge.nativeGetThumbnail(sessionId, photoName)
                    if (bytes.isNotEmpty()) {
                        return WebResourceResponse("image/jpeg", null, ByteArrayInputStream(bytes))
                    }
                    return WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", null, ByteArrayInputStream(ByteArray(0)))
                }

                // Sajikan aset statis langsung dari assets/web/
                val assetPath = when {
                    path == "/" || path == "/index.html" -> "web/index.html"
                    path.startsWith("/static/") -> "web/" + path.removePrefix("/static/")
                    else -> "web/" + path.trimStart('/')
                }

                return try {
                    val stream = assets.open(assetPath)
                    val mime = when {
                        assetPath.endsWith(".html") -> "text/html"
                        assetPath.endsWith(".css") -> "text/css"
                        assetPath.endsWith(".js") -> "application/javascript"
                        assetPath.endsWith(".png") -> "image/png"
                        assetPath.endsWith(".jpg") || assetPath.endsWith(".jpeg") -> "image/jpeg"
                        assetPath.endsWith(".svg") -> "image/svg+xml"
                        else -> "application/octet-stream"
                    }
                    WebResourceResponse(mime, "UTF-8", stream)
                } catch (_: Exception) {
                    null
                }
            }
        }

        webView.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                vw: WebView?,
                callback: ValueCallback<Array<Uri>>?,
                params: FileChooserParams?
            ): Boolean {
                filePathCallback?.onReceiveValue(null)
                filePathCallback = callback
                val intent = params?.createIntent() ?: Intent(Intent.ACTION_GET_CONTENT).apply {
                    type = "*/*"
                    addCategory(Intent.CATEGORY_OPENABLE)
                }
                fileChooserLauncher.launch(intent)
                return true
            }
        }

        webView.loadUrl("$appOrigin/index.html")
    }

    override fun onBackPressed() {
        val current = webView.url ?: ""
        if (current.startsWith(appOrigin)) {
            if (webView.canGoBack()) {
                webView.goBack()
            } else {
                moveTaskToBack(true)
            }
        } else {
            super.onBackPressed()
        }
    }
}
