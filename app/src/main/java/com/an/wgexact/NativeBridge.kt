package com.an.wgexact

import android.content.Context
import android.util.Base64
import android.webkit.JavascriptInterface
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.util.UUID

object NativeBridge {
    private var appContext: Context? = null
    private const val CHUNK_SIZE_BYTES = 1024 * 1024 // 1 MB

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
        val dir = File(ctx.cacheDir, "uploads/$id")
        if (dir.exists()) dir.deleteRecursively()
        dir.mkdirs()
        val safeName = filename.replace(Regex("[^a-zA-Z0-9._-]"), "_")
        File(dir, "filename.txt").writeText(safeName)
        return """{"ok":true,"upload_id":"$id","filename":"$safeName","chunk_size":$CHUNK_SIZE_BYTES,"received_chunks":[],"completed":false}"""
    }

    @JavascriptInterface
    fun writeChunkBase64(uploadId: String, chunkIndex: Int, b64: String): String {
        val ctx = appContext ?: return """{"ok":false,"detail":"Context belum siap"}"""
        val dir = File(ctx.cacheDir, "uploads/$uploadId")
        if (!dir.exists()) return """{"ok":false,"detail":"Upload ID tidak ditemukan"}"""
        val bytes = try {
            Base64.decode(b64, Base64.NO_WRAP)
        } catch (_: Exception) {
            try {
                Base64.decode(b64, Base64.DEFAULT)
            } catch (e: Exception) {
                return """{"ok":false,"detail":"Base64 decode gagal: ${e.message}"}"""
            }
        }
        val chunkFile = File(dir, String.format("chunk_%06d.bin", chunkIndex))
        FileOutputStream(chunkFile, false).use { it.write(bytes) }
        return """{"ok":true,"chunk":$chunkIndex,"bytes":${bytes.size}}"""
    }

    @JavascriptInterface
    fun completeUpload(uploadId: String): String {
        val ctx = appContext ?: return """{"ok":false,"detail":"Context belum siap"}"""
        val dir = File(ctx.cacheDir, "uploads/$uploadId")
        if (!dir.exists()) return """{"ok":false,"detail":"Upload ID tidak ditemukan"}"""
        val safeName = File(dir, "filename.txt").takeIf { it.exists() }?.readText()?.trim().orEmpty()
            .ifEmpty { "upload.zip" }
        val target = File(ctx.cacheDir, "uploads/${uploadId}_${safeName}")
        if (target.exists()) target.delete()

        val chunks = dir.listFiles { f -> f.isFile && f.name.startsWith("chunk_") && f.name.endsWith(".bin") }
            ?.sortedBy { it.name }
            .orEmpty()

        if (chunks.isEmpty()) {
            return """{"ok":false,"detail":"Upload kosong (0 chunk diterima)"}"""
        }

        var totalBytes = 0L
        FileOutputStream(target, false).use { out ->
            val buf = ByteArray(64 * 1024)
            for (c in chunks) {
                FileInputStream(c).use { inp ->
                    while (true) {
                        val n = inp.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        totalBytes += n
                    }
                }
            }
        }
        dir.deleteRecursively()

        if (totalBytes <= 0L) {
            return """{"ok":false,"detail":"File hasil penggabungan kosong (0 byte)"}"""
        }

        val escapedPath = target.absolutePath.replace("\\", "\\\\")
        return """{"ok":true,"upload_id":"$uploadId","path":"$escapedPath","size":$totalBytes,"chunks":${chunks.size}}"""
    }
}
