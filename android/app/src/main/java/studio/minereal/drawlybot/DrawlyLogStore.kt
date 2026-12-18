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
    private const val MAX_BYTES = 1_000_000

    @Synchronized
    fun append(context: android.content.Context, message: String) {
        try {
            val file = File(context.filesDir, "diagnostics.log")
            if (file.exists() && file.length() > MAX_BYTES) {
                val previous = File(context.filesDir, "diagnostics.old.log")
                previous.delete()
                file.renameTo(previous)
            }
            val stamp = SimpleDateFormat("yyyy-MM-dd HH:mm:ss.SSS", Locale.US).format(Date())
            val safe = message.replace(Regex("(?i)(bot_token|cloud_control_key|password|secret)[=: ]+[^ ,;]+"), "$1=[REDACTED]")
            FileOutputStream(file, true).bufferedWriter().use { it.appendLine("[$stamp] $safe") }
        } catch (_: Exception) { }
    }

    @Synchronized
    fun read(context: android.content.Context): String {
        val current = File(context.filesDir, "diagnostics.log")
        val previous = File(context.filesDir, "diagnostics.old.log")
        return listOf(previous, current).filter { it.exists() }.joinToString("\n") { it.readText() }
            .takeLast(300_000)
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
        val snapshot = File.createTempFile("drawly-logs-", ".txt", context!!.cacheDir)
        snapshot.writeText(DrawlyLogStore.read(context!!))
        return ParcelFileDescriptor.open(snapshot, ParcelFileDescriptor.MODE_READ_ONLY)
    }
}
