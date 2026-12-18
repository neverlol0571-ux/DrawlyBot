package studio.minereal.drawlybot

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * Authenticated DrawlyBot device-control client.
 * The shared control key is stored only in Android EncryptedSharedPreferences.
 */
class CloudControlClient(private val accessKey: String) {
    companion object {
        const val ENDPOINT = "https://fiutbhvdgrndtntdtojq.supabase.co/functions/v1/drawlybot-sync"
    }

    fun call(action: String, payload: JSONObject = JSONObject()): JSONObject {
        val connection = (URL(ENDPOINT).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 12_000
            readTimeout = 12_000
            doOutput = true
            setRequestProperty("Authorization", "Bearer $accessKey")
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("Accept", "application/json")
        }
        try {
            val body = JSONObject().put("action", action).put("payload", payload).toString()
            connection.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val response = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
            if (status !in 200..299) {
                throw IllegalStateException("Cloud API $status: ${response.take(240)}")
            }
            return if (response.isBlank()) JSONObject() else JSONObject(response)
        } finally {
            connection.disconnect()
        }
    }
}
