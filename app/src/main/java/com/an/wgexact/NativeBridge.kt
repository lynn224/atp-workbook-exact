package com.an.wgexact

import android.webkit.JavascriptInterface

object NativeBridge {
    init {
        System.loadLibrary("wgexact_core")
    }

    external fun nativeHealth(): String
    external fun nativeScanZip(sessionId: String, zipPath: String): String
    external fun nativeGetThumbnail(sessionId: String, photoName: String): ByteArray
    external fun nativeGetJobStatus(): String
    external fun nativeInspectXlsx(xlsxPath: String): String

    @JavascriptInterface
    fun health(): String = nativeHealth()

    @JavascriptInterface
    fun scanZip(sessionId: String, zipPath: String): String = nativeScanZip(sessionId, zipPath)

    @JavascriptInterface
    fun getJobStatus(): String = nativeGetJobStatus()

    @JavascriptInterface
    fun inspectXlsx(xlsxPath: String): String = nativeInspectXlsx(xlsxPath)
}
