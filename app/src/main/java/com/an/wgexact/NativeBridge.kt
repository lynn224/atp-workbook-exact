package com.an.wgexact

import android.content.Context
import android.util.Base64
import android.webkit.JavascriptInterface
import java.io.File
import java.io.FileOutputStream
import java.util.UUID

object NativeBridge {
    private var appContext: Context? = null

    init {
        System.loadLibrary("wgexact_core")
    }

    fun attachContext(ctx: Context) {
        appContext = ctx.applicationContext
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

    @JavascriptInterface
    fun initUpload(filename: String): String {
        val ctx = appContext ?: return """{"ok":false,"detail":"Context belum siap"}"""
        val id = UUID.randomUUID().toString()
        val dir = File(ctx.cacheDir, "uploads")
        if (!dir.exists()) dir.mkdirs()
        val safeName = filename.replace(Regex("[^a-zA-Z0-9._-]"), "_")
        val file = File(dir, "${id}_${safeName}")
        if (file.exists()) file.delete()
        file.createNewFile()
        return """{"ok":true,"upload_id":"$id","path":"${file.absolutePath.replace("\\", "\\\\")}"}"""
    }

    @JavascriptInterface
    fun appendChunkBase64(uploadId: String, b64: String): String {
        val ctx = appContext ?: return """{"ok":false,"detail":"Context belum siap"}"""
        val dir = File(ctx.cacheDir, "uploads")
        val target = dir.listFiles()?.firstOrNull { it.name.startsWith("${uploadId}_") }
            ?: return """{"ok":false,"detail":"Upload ID tidak ditemukan"}"""
        val bytes = Base64.decode(b64, Base64.DEFAULT)
        FileOutputStream(target, true).use { it.write(bytes) }
        return """{"ok":true}"""
    }

    @JavascriptInterface
    fun completeUpload(uploadId: String): String {
        val ctx = appContext ?: return """{"ok":false,"detail":"Context belum siap"}"""
        val dir = File(ctx.cacheDir, "uploads")
        val target = dir.listFiles()?.firstOrNull { it.name.startsWith("${uploadId}_") }
            ?: return """{"ok":false,"detail":"Upload ID tidak ditemukan"}"""
        return """{"ok":true,"upload_id":"$uploadId","path":"${target.absolutePath.replace("\\", "\\\\")}"}"""
    }
}
