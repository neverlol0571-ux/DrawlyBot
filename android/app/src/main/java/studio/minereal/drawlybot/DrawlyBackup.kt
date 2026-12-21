package studio.minereal.drawlybot

import org.json.JSONObject
import java.io.*
import java.security.SecureRandom
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream
import javax.crypto.Cipher
import javax.crypto.CipherInputStream
import javax.crypto.CipherOutputStream
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.PBEKeySpec
import javax.crypto.spec.SecretKeySpec

object DrawlyBackup {
    private const val MAGIC = "DRB1"
    private const val ITERATIONS = 210000
    private const val MAX_DATABASE_BYTES = 4L * 1024 * 1024 * 1024
    private const val MAX_SETTINGS_BYTES = 32L * 1024 * 1024

    private fun copyBounded(input: InputStream, output: OutputStream, limit: Long, error: String) {
        val buffer = ByteArray(8192)
        var total = 0L
        while (true) {
            val count = input.read(buffer)
            if (count < 0) break
            total += count
            require(total <= limit) { error }
            output.write(buffer, 0, count)
        }
    }

    private fun readBounded(input: InputStream, limit: Long, error: String): ByteArray {
        val output = ByteArrayOutputStream()
        copyBounded(input, output, limit, error)
        return output.toByteArray()
    }

    private fun hasSqliteHeader(file: File): Boolean {
        if (!file.isFile || file.length() < 16) return false
        val expected = byteArrayOf(83, 81, 76, 105, 116, 101, 32, 102, 111, 114, 109, 97, 116, 32, 51, 0)
        return file.inputStream().use { input ->
            val actual = ByteArray(expected.size)
            var offset = 0
            while (offset < actual.size) {
                val count = input.read(actual, offset, actual.size - offset)
                if (count < 0) return@use false
                offset += count
            }
            actual.contentEquals(expected)
        }
    }

    private fun key(password: String, salt: ByteArray): ByteArray {
        val spec = PBEKeySpec(password.toCharArray(), salt, ITERATIONS, 256)
        return try { SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded }
        finally { spec.clearPassword() }
    }

    // Stream ZIP data directly into AES-GCM instead of buffering the whole backup in RAM.
    fun encrypt(database: File, secrets: Map<String, String>, output: File, password: String) {
        require(database.isFile && database.length() > 0) { "Локальная база данных не найдена или пуста" }
        val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val iv = ByteArray(12).also { SecureRandom().nextBytes(it) }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key(password, salt), "AES"), GCMParameterSpec(128, iv))
        output.outputStream().buffered().use { stream ->
            stream.write(MAGIC.toByteArray(Charsets.US_ASCII))
            stream.write(salt)
            stream.write(iv)
            ZipOutputStream(CipherOutputStream(stream, cipher)).use { zip ->
                zip.putNextEntry(ZipEntry("database.sqlite3"))
                database.inputStream().buffered().use { it.copyTo(zip) }
                zip.closeEntry()
                zip.putNextEntry(ZipEntry("settings.json"))
                zip.write(JSONObject(secrets).toString().toByteArray(Charsets.UTF_8))
                zip.closeEntry()
            }
        }
        require(output.isFile && output.length() > 32) { "Не удалось сформировать файл резервной копии" }
    }

    fun decrypt(input: File, database: File, password: String): Map<String, String> {
        require(input.isFile && input.length() > 16) { "Файл резервной копии пуст или повреждён" }
        val parent = database.absoluteFile.parentFile ?: throw IllegalArgumentException("Не удалось определить папку базы данных")
        require(parent.exists() || parent.mkdirs()) { "Не удалось создать папку для восстановления" }
        val plainZip = File.createTempFile("drawly_restore_plain_", ".zip", parent)
        val stagedDatabase = File.createTempFile("drawly_restore_staged_", ".sqlite3", parent)
        val previousDatabase = File.createTempFile("drawly_restore_previous_", ".sqlite3", parent).also { it.delete() }
        var hasDatabase = false
        var hasSettings = false
        var settings: Map<String, String> = emptyMap()
        try {
            input.inputStream().buffered().use { raw ->
                val prefix = ByteArray(16)
                var prefixSize = 0
                while (prefixSize < prefix.size) {
                    val read = raw.read(prefix, prefixSize, prefix.size - prefixSize)
                    if (read < 0) break
                    prefixSize += read
                }
                val sqliteHeader = byteArrayOf(
                    83, 81, 76, 105, 116, 101, 32, 102, 111, 114, 109, 97, 116, 32, 51, 0
                )
                if (prefixSize == sqliteHeader.size && prefix.contentEquals(sqliteHeader)) {
                    // Legacy exports were plain SQLite database files without a DRB container.
                    stagedDatabase.outputStream().buffered().use { output ->
                        output.write(prefix)
                        copyBounded(raw, output, MAX_DATABASE_BYTES - prefix.size, "Старая база данных превышает допустимый размер")
                    }
                    hasDatabase = stagedDatabase.isFile && stagedDatabase.length() > 0
                } else {
                    val header = ByteArray(32)
                    prefix.copyInto(header, 0, 0, prefixSize)
                    var offset = prefixSize
                    while (offset < header.size) {
                        val read = raw.read(header, offset, header.size - offset)
                        require(read > 0) { "Файл резервной копии обрезан" }
                        offset += read
                    }
                    require(String(header.copyOfRange(0, 4), Charsets.US_ASCII) == MAGIC) {
                        "Файл не является резервной копией DrawlyBot"
                    }
                    val salt = header.copyOfRange(4, 20)
                    val iv = header.copyOfRange(20, 32)
                    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
                    cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key(password, salt), "AES"), GCMParameterSpec(128, iv))
                    CipherInputStream(raw, cipher).use { decrypted ->
                        plainZip.outputStream().buffered().use { decrypted.copyTo(it) }
                    }
                }
            }

            if (!hasDatabase) {
                ZipInputStream(plainZip.inputStream().buffered()).use { zip ->
                    while (true) {
                        val entry = zip.nextEntry ?: break
                        when (entry.name) {
                            "database.sqlite3" -> {
                                require(!hasDatabase) { "В резервной копии повторяется файл базы данных" }
                                stagedDatabase.outputStream().buffered().use {
                                    copyBounded(zip, it, MAX_DATABASE_BYTES, "База данных в резервной копии превышает допустимый размер")
                                }
                                hasDatabase = stagedDatabase.isFile && stagedDatabase.length() > 0
                            }
                            "settings.json" -> {
                                require(!hasSettings) { "В резервной копии повторяется файл настроек" }
                                val bytes = readBounded(zip, MAX_SETTINGS_BYTES, "Файл настроек в бэкапе слишком большой")
                                val json = JSONObject(bytes.toString(Charsets.UTF_8))
                                val values = linkedMapOf<String, String>()
                                val keys = json.keys()
                                while (keys.hasNext()) {
                                    val name = keys.next()
                                    val value = json.opt(name)
                                    if (value is String && value.isNotBlank()) values[name] = value
                                }
                                settings = values
                                hasSettings = true
                            }
                        }
                        zip.closeEntry()
                    }
                }
            }
            require((hasDatabase && stagedDatabase.isFile && stagedDatabase.length() > 0) || hasSettings) {
                "В резервной копии нет распознаваемых данных"
            }
            require(!hasDatabase || hasSqliteHeader(stagedDatabase)) {
                "Файл базы данных в резервной копии повреждён или имеет неизвестный формат"
            }

            // Keep the live database untouched until decryption and archive validation succeed.
            if (hasDatabase) {
                if (database.exists()) {
                    require(database.renameTo(previousDatabase)) { "Не удалось временно сохранить текущую базу данных" }
                }
                if (!stagedDatabase.renameTo(database)) {
                    if (previousDatabase.exists()) previousDatabase.renameTo(database)
                    throw IOException("Не удалось установить восстановленную базу данных")
                }
                previousDatabase.delete()
            }
            return settings
        } finally {
            plainZip.delete()
            stagedDatabase.delete()
            if (previousDatabase.exists() && !database.exists()) previousDatabase.renameTo(database)
        }
    }
}
