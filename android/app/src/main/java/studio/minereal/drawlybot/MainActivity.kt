package studio.minereal.drawlybot

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import org.json.JSONObject

class MainActivity : ComponentActivity() {
    private val notificationPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { }

    private fun securePrefs() = EncryptedSharedPreferences.create(
        this, BotService.PREFS,
        MasterKey.Builder(this).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        val prefs = securePrefs()
        setContent {
            MaterialTheme {
                var token by remember { mutableStateOf(prefs.getString("bot_token", "").orEmpty()) }
                var developer by remember { mutableStateOf(prefs.getString("developer_id", "").orEmpty()) }
                var client by remember { mutableStateOf(prefs.getString("client_id", "").orEmpty()) }
                var username by remember { mutableStateOf(prefs.getString("client_username", "").orEmpty()) }
                var channel by remember { mutableStateOf(prefs.getString("public_channel", "").orEmpty()) }
                val savedState = getSharedPreferences("drawlybot_state", MODE_PRIVATE)
                var status by remember { mutableStateOf(savedState.getString("status", "Остановлен") ?: "Остановлен") }
                var stats by remember {
                    mutableStateOf(
                        savedState.getString("stats", null)?.let { raw ->
                            try {
                                val data = JSONObject(raw)
                                "Пользователи: ${data.optInt("users")} · Активны за 7 дней: ${data.optInt("active")} · " +
                                    "Регистрации: ${data.optInt("entries")} · Розыгрыши: ${data.optInt("giveaways")} · " +
                                    "Открытые: ${data.optInt("open")}"
                            } catch (_: Exception) {
                                "Пользователи: 0 · Активны за 7 дней: 0 · Регистрации: 0 · Розыгрыши: 0 · Открытые: 0"
                            }
                        } ?: "Пользователи: 0 · Активны за 7 дней: 0 · Регистрации: 0 · Розыгрыши: 0 · Открытые: 0"
                    )
                }
                DisposableEffect(Unit) {
                    val receiver = object : BroadcastReceiver() {
                        override fun onReceive(context: Context?, intent: Intent?) {
                            if (intent?.action != BotService.ACTION_STATUS) return
                            status = intent.getStringExtra("status") ?: status
                            try {
                                val data = JSONObject(intent.getStringExtra("stats") ?: "{}")
                                stats = "Пользователи: ${data.optInt("users")} · Активны за 7 дней: ${data.optInt("active")} · " +
                                    "Регистрации: ${data.optInt("entries")} · Розыгрыши: ${data.optInt("giveaways")} · " +
                                    "Открытые: ${data.optInt("open")}"
                            } catch (_: Exception) { }
                        }
                    }
                    ContextCompat.registerReceiver(
                        this@MainActivity, receiver, IntentFilter(BotService.ACTION_STATUS),
                        ContextCompat.RECEIVER_NOT_EXPORTED
                    )
                    onDispose { unregisterReceiver(receiver) }
                }
                Surface(Modifier.fillMaxSize()) {
                    Column(
                        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        Text("DrawlyBot", style = MaterialTheme.typography.headlineLarge)
                        Text("Управление Telegram-розыгрышами")
                        OutlinedTextField(token, { token = it }, label = { Text("Токен Telegram-бота") },
                            visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                        OutlinedTextField(developer, { developer = it.filter(Char::isDigit) },
                            label = { Text("Telegram ID разработчика") }, modifier = Modifier.fillMaxWidth())
                        OutlinedTextField(client, { client = it.filter(Char::isDigit) },
                            label = { Text("Telegram ID заказчика") }, modifier = Modifier.fillMaxWidth())
                        OutlinedTextField(username, { username = it.removePrefix("@") },
                            label = { Text("Username заказчика (необязательно)") }, modifier = Modifier.fillMaxWidth())
                        OutlinedTextField(channel, { channel = it },
                            label = { Text("Канал итогов (необязательно)") }, modifier = Modifier.fillMaxWidth())
                        Text("Статус: $status", style = MaterialTheme.typography.titleMedium)
                        Text(stats, style = MaterialTheme.typography.bodyMedium)
                        Button(modifier = Modifier.fillMaxWidth(), onClick = {
                            val developerNumeric = developer.toLongOrNull()
                            val clientNumeric = client.toLongOrNull()
                            if (token.isBlank() || developerNumeric == null || clientNumeric == null ||
                                developerNumeric <= 0L || clientNumeric <= 0L ||
                                developerNumeric == clientNumeric
                            ) {
                                status = "Проверь токен и два разных Telegram ID"
                            } else {
                                prefs.edit().putString("bot_token", token.trim())
                                    .putString("developer_id", developerNumeric.toString())
                                    .putString("client_id", clientNumeric.toString())
                                    .putString("client_username", username.trim().removePrefix("@"))
                                    .putString("public_channel", channel.trim()).apply()
                                ContextCompat.startForegroundService(
                                    this@MainActivity,
                                    Intent(this@MainActivity, BotService::class.java).setAction(BotService.ACTION_START)
                                )
                                status = "Команда запуска отправлена"
                            }
                        }) { Text("Запустить бота") }
                        OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = {
                            startService(Intent(this@MainActivity, BotService::class.java).setAction(BotService.ACTION_STOP))
                            status = "Команда остановки отправлена"
                        }) { Text("Остановить бота") }
                        Text("Токен хранится в зашифрованном хранилище. Android должен разрешать фоновую работу DrawlyBot.",
                            style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
}
