package com.lynn224.wgexact

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.webkit.DownloadListener
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private val handler = Handler(Looper.getMainLooper())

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
            cacheMode = WebSettings.LOAD_DEFAULT
        }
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
        webView.setDownloadListener(DownloadListener { dlUrl, _, _, _, _ ->
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(dlUrl)))
        })

        webView.loadData("<h3>Menyalakan server lokal...</h3>", "text/html", "UTF-8")

        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
        val runner = Python.getInstance().getModule("android_runner")
        val url = runner.callAttr("start_server", 8765, filesDir.absolutePath).toString()

        pollServer(runner, url, 0)
    }

    private fun pollServer(runner: PyObject, url: String, attempt: Int) {
        val status = runner.callAttr("get_status", 8765).toString()
        when {
            status == "READY" -> webView.loadUrl(url)
            status.startsWith("ERROR:") -> {
                val err = status.removePrefix("ERROR:").replace("<", "&lt;").replace(">", "&gt;")
                webView.loadData("<h3>Server Python Gagal Start</h3><pre style='font-size:11px;white-space:pre-wrap;'>$err</pre>", "text/html", "UTF-8")
            }
            attempt < 40 -> handler.postDelayed({ pollServer(runner, url, attempt + 1) }, 500)
            else -> webView.loadData("<h3>Timeout menunggu server di port 8765</h3>", "text/html", "UTF-8")
        }
    }

    override fun onBackPressed() {
        if (webView.canGoBack()) webView.goBack() else super.onBackPressed()
    }
}
