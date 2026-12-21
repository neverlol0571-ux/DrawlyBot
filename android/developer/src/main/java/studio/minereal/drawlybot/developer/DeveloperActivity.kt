package studio.minereal.drawlybot.developer

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

private const val CLOUD_ENDPOINT =
    "https://fiutbhvdgrndtntdtojq.supabase.co/functions/v1/drawlybot-sync"

private fun safeDisplay(raw: String, limit: Int = 160): String {
    var value = raw.filter { it == '\n' || it == '\t' || it >= ' ' }.take(limit)
    value = value.replace(
        Regex("(?i)(bot[_ -]?token|cloud[_ -]?control[_ -]?key|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|authorization|password|secret)(\\s*[:=]\\s*|\\s+bearer\\s+)[^\\s,;]+"),
        "$1=[СКРЫТО]"
    )
    value = value.replace(Regex("(?i)bearer\\s+[A-Za-z0-9._~+/-]+=*"), "Bearer [СКРЫТО]")
    value = value.replace(Regex("\\b[0-9]{6,12}:[A-Za-z0-9_-]{20,}\\b"), "[TELEGRAM_TOKEN СКРЫТ]")
    return value
}

class DeveloperActivity : ComponentActivity() {
    private val io = Executors.newSingleThreadExecutor()
    @Volatile private var activeConnection: HttpURLConnection? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = android.graphics.Color.rgb(13, 11, 23)
        window.navigationBarColor = android.graphics.Color.rgb(13, 11, 23)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(
                primary = Color(0xFFFF7A36),
                secondary = Color(0xFFB58CFF),
                background = Color(0xFF0D0B17),
                surface = Color(0xFF211B32),
                surfaceVariant = Color(0xFF2A2340),
                onSurfaceVariant = Color(0xFFB8AEC9),
                tertiary = Color(0xFF8DDDB8),
                outline = Color(0xFF514566)
            ), shapes = Shapes(
                small = RoundedCornerShape(12.dp),
                medium = RoundedCornerShape(18.dp),
                large = RoundedCornerShape(24.dp)
            )) {
                DeveloperConsole(loadKey(), ::saveKey, ::loadCloudStatus)
            }
        }
    }

    private fun securePrefs() = EncryptedSharedPreferences.create(
        this,
        "drawlybot_developer_secure",
        MasterKey.Builder(this).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    private fun loadKey(): String = runCatching {
        securePrefs().getString("cloud_access_key", "").orEmpty()
    }.getOrDefault("")

    private fun saveKey(value: String) {
        securePrefs().edit().putString("cloud_access_key", value.trim()).apply()
    }

    private fun loadCloudStatus(key: String, callback: (Result<CloudStatus>) -> Unit) {
        io.execute {
            val result = runCatching {
                require(key.length in 32..256) { "Проверь облачный ключ (32–256 символов)." }
                val connection = (URL(CLOUD_ENDPOINT).openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 8_000
                    readTimeout = 8_000
                    doOutput = true
                    setRequestProperty("Authorization", "Bearer $key")
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    setRequestProperty("Accept", "application/json")
                }
                activeConnection = connection
                try {
                    val body = JSONObject().put("action", "status").put("payload", JSONObject()).toString()
                    connection.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
                    val statusCode = connection.responseCode
                    val stream = if (statusCode in 200..299) connection.inputStream else connection.errorStream
                    val responseText = stream?.bufferedReader()?.use { reader ->
                        buildString {
                            val buffer = CharArray(8_192)
                            while (true) {
                                val count = reader.read(buffer)
                                if (count < 0) break
                                require(length + count <= 1_048_576) { "Ответ облака слишком большой." }
                                append(buffer, 0, count)
                            }
                        }
                    }.orEmpty()
                    check(statusCode in 200..299) {
                        if (statusCode == 401) "Ключ не принят сервером." else "Ошибка облака: HTTP $statusCode"
                    }
                    val root = JSONObject(responseText)
                    val control = root.optJSONObject("control") ?: JSONObject()
                    val devicesJson = root.optJSONArray("devices")
                    val devices = buildList {
                        if (devicesJson != null) {
                            for (i in 0 until devicesJson.length()) {
                                val item = devicesJson.optJSONObject(i) ?: continue
                                add(DeviceStatus(
                                    name = safeDisplay(item.optString("device_name", item.optString("device_id", "Устройство")), 80),
                                    platform = safeDisplay(item.optString("platform", "—"), 40),
                                    state = safeDisplay(item.optString("bot_state", "неизвестно"), 40),
                                    online = item.optBoolean("is_online", false),
                                    seen = safeDisplay(item.optString("last_seen_at", "—"), 60),
                                    error = safeDisplay(item.optString("last_error", ""), 240)
                                ))
                            }
                        }
                    }
                    CloudStatus(
                        desiredState = safeDisplay(control.optString("desired_state", "неизвестно"), 40),
                        leader = safeDisplay(control.optString("leader_device_id", "нет"), 80),
                        generation = control.optInt("generation", 0),
                        devices = devices
                    )
                } finally {
                    if (activeConnection === connection) activeConnection = null
                    connection.disconnect()
                }
            }
            if (!isFinishing && !isDestroyed) runOnUiThread {
                if (!isFinishing && !isDestroyed) callback(result)
            }
        }
    }

    override fun onDestroy() {
        activeConnection?.disconnect()
        activeConnection = null
        io.shutdownNow()
        super.onDestroy()
    }
}

private data class DeviceStatus(
    val name: String, val platform: String, val state: String,
    val online: Boolean, val seen: String, val error: String
)
private data class CloudStatus(
    val desiredState: String, val leader: String,
    val generation: Int, val devices: List<DeviceStatus>
)

@Composable
private fun DeveloperConsole(
    initialKey: String,
    onSaveKey: (String) -> Unit,
    onLoadStatus: (String, (Result<CloudStatus>) -> Unit) -> Unit
) {
    var key by remember { mutableStateOf(initialKey) }
    var loading by rememberSaveable { mutableStateOf(false) }
    var message by rememberSaveable { mutableStateOf("Подключи облако, чтобы увидеть свои устройства.") }
    var status by remember { mutableStateOf<CloudStatus?>(null) }

    Surface(Modifier.fillMaxSize(), color = Color(0xFF0B0B12)) {
        LazyColumn(
            Modifier.fillMaxSize().padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            item {
                Text("MINEREAL_STUDIO  /  CONTROL", color = Color(0xFFB99AFF), fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.3.sp)
                Text("Центр разработчика", color = Color.White, fontSize = 28.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.7).sp)
                Text("Центр управления инфраструктурой", color = Color(0xFFAAA9BA), fontSize = 14.sp)
            }
            item {
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF211B32)),
                    shape = RoundedCornerShape(20.dp)) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("Облачное подключение", color = Color.White, fontWeight = FontWeight.Bold)
                        OutlinedTextField(
                            value = key, onValueChange = { key = it },
                            modifier = Modifier.fillMaxWidth(),
                            label = { Text("Ключ управления Supabase") },
                            singleLine = true,
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password)
                        )
                        Button(
                            onClick = {
                                loading = true
                                message = "Подключаемся…"
                                onSaveKey(key)
                                onLoadStatus(key) { result ->
                                    loading = false
                                    result.onSuccess {
                                        status = it
                                        message = "Подключение установлено."
                                    }.onFailure {
                                        status = null
                                        message = it.message ?: "Не удалось подключиться."
                                    }
                                }
                            },
                            enabled = !loading && key.isNotBlank(),
                            modifier = Modifier.fillMaxWidth()
                        ) { Text(if (loading) "Проверка…" else "Подключить и обновить") }
                        Text(message, color = Color(0xFFB9B8C8), fontSize = 12.sp)
                    }
                }
            }
            item {
                Text("Состояние системы", color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.height(2.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    MetricCard("Режим", status?.desiredState ?: "—", Modifier.weight(1f))
                    MetricCard("Поколение", status?.generation?.toString() ?: "—", Modifier.weight(1f))
                }
                Spacer(Modifier.height(8.dp))
                MetricCard("Активный лидер", status?.leader ?: "—", Modifier.fillMaxWidth())
            }
            item { Text("Устройства", color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold) }
            if (status?.devices.isNullOrEmpty()) {
                item {
                    Text("Пока нет данных об устройствах. Убедись, что клиентские приложения подключены к облаку.",
                        color = Color(0xFFAAA9BA), fontSize = 13.sp)
                }
            } else {
                items(status!!.devices) { device ->
                    Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF171722)),
                        shape = RoundedCornerShape(18.dp)) {
                        Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text(device.name, color = Color.White, fontWeight = FontWeight.Bold)
                                Text(if (device.online) "В сети" else "Не в сети",
                                    color = if (device.online) Color(0xFF72D99A) else Color(0xFFFF8B80),
                                    fontSize = 12.sp)
                            }
                            Text("\${device.platform} • Бот: \${device.state}", color = Color(0xFFB9B8C8), fontSize = 13.sp)
                            Text("Последняя связь: \${device.seen}", color = Color(0xFF858497), fontSize = 11.sp)
                            if (device.error.isNotBlank()) Text("Ошибка: \${device.error}", color = Color(0xFFFFA18F), fontSize = 12.sp)
                        }
                    }
                }
            }
            item {
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF241C18)),
                    shape = RoundedCornerShape(18.dp)) {
                    Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("Управление командами", color = Color(0xFFFFB27F), fontWeight = FontWeight.Bold)
                        Text(
                            "Запуск, остановка и перезапуск появятся после добавления серверной проверки роли разработчика. Сейчас облачный API использует общий ключ устройств, поэтому приложение не отправляет управляющие команды без отдельной авторизации владельца.",
                            color = Color(0xFFE0CFC5), fontSize = 12.sp
                        )
                    }
                }
            }
            item { Text("DrawlyBot Developer • ранняя сборка 0.1.0", color = Color(0xFF686779), fontSize = 11.sp) }
        }
    }
}

@Composable
private fun MetricCard(title: String, value: String, modifier: Modifier = Modifier) {
    Card(modifier, colors = CardDefaults.cardColors(containerColor = Color(0xFF171722)),
        shape = RoundedCornerShape(16.dp)) {
        Column(Modifier.padding(14.dp)) {
            Text(title, color = Color(0xFF9998AA), fontSize = 11.sp)
            Spacer(Modifier.height(5.dp))
            Text(value, color = Color.White, fontWeight = FontWeight.Bold, fontSize = 16.sp)
        }
    }
}
