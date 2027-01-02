package com.an.wgexact

import android.content.ContentValues
import android.content.Context
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.util.Base64
import android.webkit.JavascriptInterface
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

object NativeBridge {
    private var appContext: Context? = null
    private const val CHUNK_SIZE_BYTES = 1024 * 1024 // 1 MB
    private val uploadedFiles = ConcurrentHashMap<String, File>()
    private val outputArtifacts = ConcurrentHashMap<String, Pair<File, String>>()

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
    external fun nativeApplyCorrections(sessionId: String, correctionsJson: String): String
    external fun nativeGenerateWorkbook(
        jobId: String,
        templatePath: String,
        outputPath: String,
        manifestJson: String
    ): String

    @JavascriptInterface
    fun health(): String = nativeHealth()

    @JavascriptInterface
    fun scanZip(sessionId: String, zipPath: String): String = nativeScanZip(sessionId, zipPath)

    @JavascriptInterface
    fun getJobStatus(): String = nativeGetJobStatus()

    @JavascriptInterface
    fun inspectXlsx(xlsxPath: String): String = nativeInspectXlsx(xlsxPath)

    @JavascriptInterface
    fun applyCorrections(sessionId: String, correctionsJson: String): String = nativeApplyCorrections(sessionId, correctionsJson)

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

        uploadedFiles[uploadId] = target
        val escapedPath = target.absolutePath.replace("\\", "\\\\")
        return """{"ok":true,"upload_id":"$uploadId","path":"$escapedPath","size":$totalBytes,"chunks":${chunks.size}}"""
    }

    private fun ensureDefaultTemplate(ctx: Context): File {
        val dir = File(ctx.cacheDir, "templates")
        if (!dir.exists()) dir.mkdirs()
        val dst = File(dir, "atp_default_template.xlsx")
        ctx.assets.open("templates/atp_default_template.xlsx").use { inp ->
            FileOutputStream(dst, false).use { out -> inp.copyTo(out) }
        }
        return dst
    }

    @JavascriptInterface
    fun generateWorkbook(jobId: String, manifestJson: String, templateUploadId: String): String {
        val ctx = appContext ?: return """{"ok":false,"detail":"Context belum siap"}"""
        return try {
            val tplFile = if (templateUploadId.isNotBlank() && uploadedFiles.containsKey(templateUploadId)) {
                uploadedFiles[templateUploadId]!!
            } else {
                ensureDefaultTemplate(ctx)
            }

            val manifestObj = JSONObject(manifestJson)
            val rawName = manifestObj.optString("project_name", "Workbook_Dokumentasi").trim()
                .ifEmpty { "Workbook_Dokumentasi" }
            val cleanBase = rawName.replace(Regex("[\\\\/:*?\"<>|]"), "_")
            val filename = if (cleanBase.endsWith(".xlsx", ignoreCase = true)) cleanBase else "$cleanBase.xlsx"

            val outDir = File(ctx.cacheDir, "outputs")
            if (!outDir.exists()) outDir.mkdirs()
            val outFile = File(outDir, "${jobId}.xlsx")

            val rawRes = nativeGenerateWorkbook(jobId, tplFile.absolutePath, outFile.absolutePath, manifestJson)
            val resObj = JSONObject(rawRes)
            if (!resObj.optBoolean("ok", false)) {
                val err = resObj.optString("error", "Generate workbook gagal")
                return JSONObject().put("ok", false).put("detail", err).toString()
            }

            outputArtifacts[jobId] = Pair(outFile, filename)
            resObj.put("job_id", jobId)
            resObj.put("filename", filename)
            resObj.put("download_url", "/api/jobs/$jobId/download")
            resObj.toString()
        } catch (e: Exception) {
            JSONObject().put("ok", false).put("detail", e.message ?: e.toString()).toString()
        }
    }

    fun getOutputArtifact(jobId: String): Pair<File, String>? = outputArtifacts[jobId]

    @JavascriptInterface
    fun saveOutputToDownloads(jobId: String): String {
        val ctx = appContext ?: return """{"ok":false,"detail":"Context belum siap"}"""
        val pair = outputArtifacts[jobId] ?: return """{"ok":false,"detail":"File hasil tidak ditemukan"}"""
        val (srcFile, filename) = pair
        if (!srcFile.exists()) return """{"ok":false,"detail":"File hasil sudah terhapus"}"""

        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val values = ContentValues().apply {
                    put(MediaStore.Downloads.DISPLAY_NAME, filename)
                    put(MediaStore.Downloads.MIME_TYPE, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                    put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
                }
                val resolver = ctx.contentResolver
                val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                    ?: return """{"ok":false,"detail":"Gagal membuat file di folder Download"}"""
                resolver.openOutputStream(uri)?.use { out ->
                    FileInputStream(srcFile).use { inp -> inp.copyTo(out) }
                }
                JSONObject().put("ok", true).put("filename", filename).put("location", "Download/$filename").toString()
            } else {
                @Suppress("DEPRECATION")
                val dlDir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
                if (!dlDir.exists()) dlDir.mkdirs()
                val dst = File(dlDir, filename)
                FileInputStream(srcFile).use { inp ->
                    FileOutputStream(dst, false).use { out -> inp.copyTo(out) }
                }
                JSONObject().put("ok", true).put("filename", filename).put("location", dst.absolutePath).toString()
            }
        } catch (e: Exception) {
            JSONObject().put("ok", false).put("detail", e.message ?: e.toString()).toString()
        }
    }
}
