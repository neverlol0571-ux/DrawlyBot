package studio.minereal.drawlybot

import org.json.JSONObject
import java.io.*
import java.security.SecureRandom
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream
import javax.crypto.Cipher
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

    fun encrypt(database: File, secrets: Map<String, String>, output: File, password: String) {
        val plain = ByteArrayOutputStream()
        ZipOutputStream(plain).use { zip ->
            zip.putNextEntry(ZipEntry("database.sqlite3"))
            database.inputStream().use { it.copyTo(zip) }
            zip.closeEntry()
            zip.putNextEntry(ZipEntry("settings.json"))
            zip.write(JSONObject(secrets).toString().toByteArray(Charsets.UTF_8))
            zip.closeEntry()
        }
        val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val iv = ByteArray(12).also { SecureRandom().nextBytes(it) }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key(password, salt), "AES"), GCMParameterSpec(128, iv))
        output.outputStream().use { stream ->
            stream.write(MAGIC.toByteArray(Charsets.US_ASCII))
            stream.write(salt); stream.write(iv)
            stream.write(cipher.doFinal(plain.toByteArray()))
        }
    }

    fun decrypt(input: File, database: File, password: String): Map<String, String> {
        val bytes = input.readBytes()
        require(bytes.size > 32 && String(bytes.copyOfRange(0,4), Charsets.US_ASCII) == MAGIC) { "Файл не является резервной копией DrawlyBot" }
        val salt = bytes.copyOfRange(4,20)
        val iv = bytes.copyOfRange(20,32)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key(password, salt), "AES"), GCMParameterSpec(128, iv))
        val plain = cipher.doFinal(bytes.copyOfRange(32, bytes.size))
        var settings: Map<String,String> = emptyMap()
        var hasRecognizedData = false
        ZipInputStream(ByteArrayInputStream(plain)).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                when (entry.name) {
                    "database.sqlite3" -> {
                        database.outputStream().use { zip.copyTo(it) }
                        hasRecognizedData = database.isFile && database.length() > 0
                    }
                    "settings.json" -> {
                        val text = zip.readBytes().toString(Charsets.UTF_8)
                        val json = JSONObject(text)
                        val values = linkedMapOf<String, String>()
                        val keys = json.keys()
                        while (keys.hasNext()) {
                            val name = keys.next()
                            val value = json.opt(name)
                            if (value is String && value.isNotBlank()) values[name] = value
                        }
                        settings = values
                        hasRecognizedData = true
                    }
                }
                zip.closeEntry()
            }
        }
        require(hasRecognizedData) { "В резервной копии нет распознаваемых данных" }
        require(!database.exists() || database.length() > 0) { "База данных в резервной копии повреждена" }
        return settings
    }
}
