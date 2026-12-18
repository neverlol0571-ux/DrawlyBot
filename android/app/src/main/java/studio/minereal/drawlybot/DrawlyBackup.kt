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
        require(input.isFile && input.length() > 32) { "Файл резервной копии пуст или повреждён" }
        val plainZip = File(input.parentFile, "drawly_restore_plain_\${System.currentTimeMillis()}.zip")
        try {
            input.inputStream().buffered().use { raw ->
                val header = ByteArray(32)
                var offset = 0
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
                // Drain the complete cipher stream so AES-GCM authentication is always verified.
                CipherInputStream(raw, cipher).use { decrypted ->
                    plainZip.outputStream().buffered().use { decrypted.copyTo(it) }
                }
            }

            var settings: Map<String, String> = emptyMap()
            var hasDatabase = false
            var hasSettings = false
            ZipInputStream(plainZip.inputStream().buffered()).use { zip ->
                while (true) {
                    val entry = zip.nextEntry ?: break
                    when (entry.name) {
                        "database.sqlite3" -> {
                            database.outputStream().buffered().use { zip.copyTo(it) }
                            hasDatabase = database.isFile && database.length() > 0
                        }
                        "settings.json" -> {
                            val bytes = zip.readBytes()
                            require(bytes.size <= 32 * 1024 * 1024) { "Файл настроек в бэкапе слишком большой" }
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
            require(hasDatabase || hasSettings) { "В резервной копии нет распознаваемых данных" }
            require(!hasDatabase || database.length() > 0) { "База данных в резервной копии повреждена" }
            return settings
        } finally {
            plainZip.delete()
        }
    }
}
