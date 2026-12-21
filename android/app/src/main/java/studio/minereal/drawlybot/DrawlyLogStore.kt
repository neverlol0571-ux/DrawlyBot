package studio.minereal.drawlybot

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

object DrawlyLogStore {
    private const val MAX_FILE_BYTES = 1_000_000L
    private const val MAX_ENTRY_CHARS = 16_000
    private const val MAX_READ_CHARS = 500_000

    private fun redact(value: String): String {
        var safe = value
        safe = safe.replace(
        Regex("(?i)([\\\"']?(?:bot[_ -]?token|cloud[_ -]?control[_ -]?key|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|authorization|password|secret)[\\\"']?\\s*[:=]\\s*)(\\\"[^\\\"]*\\\"|'[^']*'|[^\\s,;&}]+)"),
            "$1=[REDACTED]"
        )
        safe = safe.replace(Regex("(?i)bearer\\s+[A-Za-z0-9._~+/-]+=*"), "Bearer [REDACTED]")
        safe = safe.replace(Regex("\\b[0-9]{6,12}:[A-Za-z0-9_-]{20,}\\b"), "[TELEGRAM_TOKEN_REDACTED]")
        safe = safe.replace(Regex("(?i)([?&](?:bot[_-]?token|cloud[_-]?control[_-]?key|api[_-]?key|access[_-]?token|refresh[_-]?token|token|key|secret|password|auth)=)[^&\\s]+"), "$1[REDACTED]")
        return safe
    }

    @Synchronized
    fun append(context: android.content.Context, message: String) {
        try {
            val file = File(context.filesDir, "diagnostics.log")
            val previous = File(context.filesDir, "diagnostics.old.log")
            if (file.exists() && file.length() >= MAX_FILE_BYTES) {
                if (previous.exists()) previous.delete()
                if (!file.renameTo(previous)) file.writeText("")
            }
            val stamp = SimpleDateFormat("yyyy-MM-dd HH:mm:ss.SSS", Locale.US).format(Date())
            val safeMessage = redact(message.take(MAX_ENTRY_CHARS))
            FileOutputStream(file, true).bufferedWriter().use {
                it.appendLine("[$stamp] $safeMessage")
            }
        } catch (_: Exception) {
            // Diagnostics must never crash the host application.
        }
    }

    @Synchronized
    fun read(context: android.content.Context): String {
        val current = File(context.filesDir, "diagnostics.log")
        val previous = File(context.filesDir, "diagnostics.old.log")
        val combined = listOf(previous, current)
            .filter { it.exists() && it.isFile }
            .joinToString("\n") { file ->
                try { file.readText() } catch (_: Exception) { "[Не удалось прочитать файл журнала]" }
            }
        return redact(combined.takeLast(MAX_READ_CHARS))
    }
}

class DrawlyLogProvider : ContentProvider() {
    override fun onCreate() = true
    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, selectionArgs: Array<out String>?, sortOrder: String?): Cursor? = null
    override fun getType(uri: Uri) = "text/plain"
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?) = 0

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        require(mode == "r") { "Read only" }
        require(uri.lastPathSegment == "diagnostics") { "Unknown diagnostics resource" }
        val appContext = context ?: throw IllegalStateException("Provider is not attached")
        val snapshot = File.createTempFile("drawly-logs-", ".txt", appContext.cacheDir)
        try {
            snapshot.writeText(DrawlyLogStore.read(appContext))
            return ParcelFileDescriptor.open(snapshot, ParcelFileDescriptor.MODE_READ_ONLY, null) {
                snapshot.delete()
            }
        } catch (error: Exception) {
            snapshot.delete()
            throw error
        }
    }
}