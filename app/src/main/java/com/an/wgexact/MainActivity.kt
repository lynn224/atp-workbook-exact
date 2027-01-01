package com.an.wgexact

import android.annotation.SuppressLint
import android.content.Intent
import android.app.DownloadManager
import android.content.Context
import android.os.Environment
import android.webkit.URLUtil
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.webkit.DownloadListener
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private val handler = Handler(Looper.getMainLooper())
    private var serverUrl: String = "http://127.0.0.1:8765"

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
            allowFileAccess = true
            allowContentAccess = true
            cacheMode = WebSettings.LOAD_NO_CACHE
        }
        webView.clearCache(true)

        webView.webViewClient = WebViewClient()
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
        webView.setDownloadListener(DownloadListener { dlUrl, userAgent, contentDisposition, mimetype, _ ->
            try {
                val filename = run {
                    var parsed: String? = null
                    if (!contentDisposition.isNullOrBlank()) {
                        val utf8 = Regex("filename\\*\\s*=\\s*(?:UTF-8''|utf-8'')([^;]+)").find(contentDisposition)
                        val plain = Regex("filename\\s*=\\s*\"?([^\";]+)\"?").find(contentDisposition)
                        parsed = when {
                            utf8 != null -> try { java.net.URLDecoder.decode(utf8.groupValues[1].trim(), "UTF-8") } catch (_: Exception) { utf8.groupValues[1].trim() }
                            plain != null -> plain.groupValues[1].trim()
                            else -> null
                        }
                    }
                    val clean = parsed?.replace(Regex("[\\\\/:*?\"<>|]"), "_")?.trim().orEmpty()
                    if (clean.isNotEmpty() && clean != "download") clean
                    else URLUtil.guessFileName(dlUrl, contentDisposition, mimetype)
                }
                if (dlUrl.startsWith("http://") || dlUrl.startsWith("https://")) {
                    val req = DownloadManager.Request(Uri.parse(dlUrl)).apply {
                        setMimeType(mimetype)
                        addRequestHeader("User-Agent", userAgent)
                        setTitle(filename)
                        setDescription("Mengunduh file workbook...")
                        setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                        setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, filename)
                    }
                    val dm = getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
                    dm.enqueue(req)
                    Toast.makeText(this, "Mengunduh $filename ke folder Download...", Toast.LENGTH_LONG).show()
                } else {
                    Toast.makeText(this, "URL unduhan tidak didukung: $dlUrl", Toast.LENGTH_SHORT).show()
                }
            } catch (e: Exception) {
                Toast.makeText(this, "Gagal mengunduh: ${e.message}", Toast.LENGTH_LONG).show()
            }
        })

        webView.loadData("<h3>Menyiapkan aplikasi...</h3>", "text/html", "UTF-8")

        val svcIntent = Intent(this, LocalServerService::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(svcIntent)
        } else {
            startService(svcIntent)
        }

        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
        val runner = Python.getInstance().getModule("android_runner")
        serverUrl = runner.callAttr("start_server", 8765, filesDir.absolutePath).toString()

        pollServer(runner, serverUrl, 0)
    }

    private fun pollServer(runner: PyObject, url: String, attempt: Int) {
        val status = runner.callAttr("get_status", 8765).toString()
        when {
            status == "READY" -> {
                webView.clearCache(true)
                webView.loadUrl(url)
            }
            status.startsWith("ERROR:") -> {
                val err = status.removePrefix("ERROR:").replace("<", "&lt;").replace(">", "&gt;")
                webView.loadData("<h3>Aplikasi Gagal Dimulai</h3><pre style='font-size:11px;white-space:pre-wrap;'>$err</pre>", "text/html", "UTF-8")
            }
            attempt < 40 -> handler.postDelayed({ pollServer(runner, url, attempt + 1) }, 500)
            else -> webView.loadData("<h3>Waktu tunggu habis saat menyiapkan aplikasi</h3>", "text/html", "UTF-8")
        }
    }

    override fun onResume() {
        super.onResume()
        val current = webView.url ?: ""
        if (current.isEmpty() || current.startsWith("data:")) {
            if (Python.isStarted()) {
                val runner = Python.getInstance().getModule("android_runner")
                if (runner.callAttr("get_status", 8765).toString() == "READY") {
                    webView.loadUrl(serverUrl)
                }
            }
        }
    }

    override fun onBackPressed() {
        val current = webView.url ?: ""
        if (current.startsWith(serverUrl)) {
            val backList = webView.copyBackForwardList()
            val prevIndex = backList.currentIndex - 1
            val prevUrl = if (prevIndex >= 0) backList.getItemAtIndex(prevIndex)?.url ?: "" else ""
            if (prevIndex >= 0 && !prevUrl.startsWith("data:")) {
                webView.goBack()
            } else {
                moveTaskToBack(true)
            }
        } else {
            super.onBackPressed()
        }
    }
}
