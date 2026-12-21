package studio.minereal.drawlybot

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.background
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.InputStream

class MainActivity : ComponentActivity() {
    private val notificationPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }
    private val backupExporter = registerForActivityResult(ActivityResultContracts.CreateDocument("application/octet-stream")) { uri ->
        if (uri != null) exportDatabaseBackup(uri, backupPasswordForAction)
    }
    private val backupImporter = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) importDatabaseBackup(uri, backupPasswordForAction)
    }
    private var backupPasswordForAction: String = ""
    private var selectedFiles by mutableStateOf<List<File>>(emptyList())
    private var onFilesChanged: ((List<File>) -> Unit)? = null
    private val filePicker = registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        val copied = uris.take(10).mapNotNull { uri -> copyToCache(uri) }
        selectedFiles = copied
        onFilesChanged?.invoke(copied)
    }

    private fun backupRuntime() = try {
        if (!Python.isStarted()) Python.start(com.chaquo.python.android.AndroidPlatform(this))
        Python.getInstance().getModule("drawlybot.android_runtime").also {
            it.callAttr("configure_database_path", getDatabasePath("drawlybot.sqlite3").absolutePath)
        }
    } catch (error: Exception) {
        throw IllegalStateException(error.message ?: "Не удалось запустить резервное копирование")
    }

    private fun exportDatabaseBackup(destination: Uri, password: String) {
        Thread({
            val database = File(cacheDir, "drawlybot_backup.sqlite3")
            val archive = File(cacheDir, "drawlybot_backup.drb")
            database.delete()
            archive.delete()
            try {
                require(password.length >= 10) { "Пароль резервной копии должен содержать минимум 10 символов" }
                backupRuntime().callAttr("app_backup_to", database.absolutePath)
                val values = collectFullBackupSettings()
                DrawlyBackup.encrypt(database, values, archive, password)
                require(archive.isFile && archive.length() > 32) { "Архив резервной копии не создан" }
                contentResolver.openOutputStream(destination, "wt")?.use { output ->
                    archive.inputStream().buffered().use { it.copyTo(output) }
                    output.flush()
                } ?: throw IllegalStateException("Не удалось открыть файл для записи")
                runOnUiThread { Toast.makeText(this, "Зашифрованная копия базы и настроек сохранена", Toast.LENGTH_LONG).show() }
            } catch (error: Exception) {
                runOnUiThread { Toast.makeText(this, "Ошибка резервного копирования: ${error.message}", Toast.LENGTH_LONG).show() }
            } finally { database.delete(); archive.delete() }
        }, "DrawlyBotBackupExport").start()
    }

    private fun prepareBotForRestore() {
        val state = getSharedPreferences("drawlybot_state", MODE_PRIVATE)
        state.edit().putString("status", "Подготовка восстановления…").apply()
        ContextCompat.startForegroundService(
            this,
            Intent(this, BotService::class.java).setAction(BotService.ACTION_PREPARE_RESTORE)
        )
        val deadline = System.currentTimeMillis() + 25_000L
        while (System.currentTimeMillis() < deadline) {
            val serviceStatus = state.getString("status", "").orEmpty()
            val runtimeStatus = if (Python.isStarted()) {
                try {
                    Python.getInstance().getModule("drawlybot.android_runtime").callAttr("runtime_status").toString()
                } catch (_: Exception) { "stopped" }
            } else "stopped"
            if (serviceStatus == "Остановлен для восстановления" && runtimeStatus != "running" && runtimeStatus != "stopping") return
            Thread.sleep(400)
        }
        throw IllegalStateException("Не удалось безопасно остановить бота и облачную синхронизацию. База не изменена.")
    }

    private fun copyBackupBounded(source: InputStream, destination: File) {
        destination.outputStream().buffered().use { output ->
            val buffer = ByteArray(64 * 1024)
            var total = 0L
            while (true) {
                val count = source.read(buffer)
                if (count < 0) break
                total += count
                require(total <= MAX_BACKUP_ARCHIVE_BYTES) {
                    "Файл резервной копии превышает допустимый размер"
                }
                output.write(buffer, 0, count)
            }
        }
        require(destination.isFile && destination.length() > 16) {
            "Файл резервной копии пуст или повреждён"
        }
    }

    private fun importDatabaseBackup(source: Uri, password: String) {
        Thread({
            val encrypted = File(cacheDir, "drawlybot_restore.drb")
            val database = File(cacheDir, "drawlybot_restore.sqlite3")
            encrypted.delete()
            database.delete()
            try {
                require(password.length >= 10) { "Введи пароль резервной копии (минимум 10 символов)" }
                contentResolver.openInputStream(source)?.use { input -> copyBackupBounded(input, encrypted) }
                    ?: throw IllegalStateException("Не удалось прочитать резервную копию")
                val restored = DrawlyBackup.decrypt(encrypted, database, password)
                val databaseRestored = database.isFile && database.length() > 0
                if (databaseRestored) {
                    prepareBotForRestore()
                    backupRuntime().callAttr("app_restore_from", database.absolutePath)
                }
                val settingsRestored = restoreFullBackupSettings(restored)
                val restoredParts = buildList {
                    if (databaseRestored) add("база данных")
                    if (settingsRestored > 0) add("$settingsRestored настроек")
                }.joinToString(" и ")
                runOnUiThread {
                    Toast.makeText(
                        this,
                        if (restoredParts.isBlank()) "В файле не нашлось данных для восстановления"
                        else "Восстановлено: $restoredParts. Перезапусти приложение.",
                        Toast.LENGTH_LONG
                    ).show()
                }
            } catch (error: Exception) {
                runOnUiThread { Toast.makeText(this, "Восстановление не выполнено: ${error.message}", Toast.LENGTH_LONG).show() }
            } finally { encrypted.delete(); database.delete() }
        }, "DrawlyBotBackupImport").start()
    }

    private fun copyToCache(uri: Uri): File? = try {
        val name = contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        } ?: "attachment"
        val safeName = name.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)
        val target = File(cacheDir, "broadcast_${System.currentTimeMillis()}_$safeName")
        contentResolver.openInputStream(uri)?.use { input -> target.outputStream().use(input::copyTo) }
        target
    } catch (_: Exception) { null }

    private fun securePrefs() = EncryptedSharedPreferences.create(
        this, BotService.PREFS,
        MasterKey.Builder(this).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    private fun collectFullBackupSettings(): Map<String, String> {
        val result = linkedMapOf<String, String>()
        fun encode(value: Any?): String = when (value) {
            is Boolean -> JSONObject().put("type", "boolean").put("value", value).toString()
            is Int -> JSONObject().put("type", "int").put("value", value).toString()
            is Long -> JSONObject().put("type", "long").put("value", value).toString()
            is Float -> JSONObject().put("type", "float").put("value", value.toDouble()).toString()
            else -> JSONObject().put("type", "string").put("value", value?.toString().orEmpty()).toString()
        }
        securePrefs().all.forEach { (key, value) ->
            if (value != null && key != "device_id" && key != "deviceId") result["@secure:" + key] = encode(value)
        }
        listOf("drawlybot_state", "drawlybot_onboarding").forEach { prefName ->
            getSharedPreferences(prefName, MODE_PRIVATE).all.forEach { (key, value) ->
                result["@pref:" + prefName + ":" + key] = encode(value)
            }
        }
        val root = filesDir
        if (root.exists()) root.walkTopDown().filter { it.isFile }.forEach { file ->
            val relative = file.relativeTo(root).invariantSeparatorsPath
            if (relative.isNotBlank() && !relative.contains("..")) {
                result["@file:" + relative] = android.util.Base64.encodeToString(file.readBytes(), android.util.Base64.NO_WRAP)
            }
        }
        databaseList().filter { it != "drawlybot.sqlite3" }.forEach { name ->
            val file = getDatabasePath(name)
            if (file.isFile && file.length() > 0) result["@database:" + name] =
                android.util.Base64.encodeToString(file.readBytes(), android.util.Base64.NO_WRAP)
        }
        return result
    }

    private fun restoreFullBackupSettings(values: Map<String, String>): Int {
        var count = 0
        val secureEditor = securePrefs().edit()
        val sharedEditors = mutableMapOf<String, android.content.SharedPreferences.Editor>()
        values.forEach { (key, raw) ->
            if (raw.isBlank()) return@forEach
            try {
                when {
                    key.startsWith("@secure:") -> {
                        val name = key.removePrefix("@secure:")
                        if (name.isBlank() || name == "device_id" || name == "deviceId") return@forEach
                        val item = JSONObject(raw)
                        when (item.optString("type", "string")) {
                            "boolean" -> secureEditor.putBoolean(name, item.optBoolean("value"))
                            "int" -> secureEditor.putInt(name, item.optInt("value"))
                            "long" -> secureEditor.putLong(name, item.optLong("value"))
                            "float" -> secureEditor.putFloat(name, item.optDouble("value").toFloat())
                            else -> secureEditor.putString(name, item.optString("value"))
                        }
                        count++
                    }
                    key.startsWith("@pref:") -> {
                        val parts = key.removePrefix("@pref:").split(":", limit = 2)
                        if (parts.size != 2) return@forEach
                        val editor = sharedEditors.getOrPut(parts[0]) { getSharedPreferences(parts[0], MODE_PRIVATE).edit() }
                        val item = JSONObject(raw)
                        when (item.optString("type", "string")) {
                            "boolean" -> editor.putBoolean(parts[1], item.optBoolean("value"))
                            "int" -> editor.putInt(parts[1], item.optInt("value"))
                            "long" -> editor.putLong(parts[1], item.optLong("value"))
                            "float" -> editor.putFloat(parts[1], item.optDouble("value").toFloat())
                            else -> editor.putString(parts[1], item.optString("value"))
                        }
                        count++
                    }
                    key.startsWith("@file:") -> {
                        val root = filesDir.canonicalFile
                        val target = File(root, key.removePrefix("@file:")).canonicalFile
                        require(target.path.startsWith(root.path + File.separator))
                        target.parentFile?.mkdirs()
                        target.writeBytes(android.util.Base64.decode(raw, android.util.Base64.DEFAULT))
                        count++
                    }
                    key.startsWith("@database:") -> {
                        val name = key.removePrefix("@database:")
                        require(name.matches(Regex("[A-Za-z0-9_.-]+")))
                        val target = getDatabasePath(name)
                        target.parentFile?.mkdirs()
                        target.writeBytes(android.util.Base64.decode(raw, android.util.Base64.DEFAULT))
                        count++
                    }
                    !key.startsWith("@") -> {
                        secureEditor.putString(key, raw)
                        count++
                    }
                }
            } catch (error: Exception) {
                DrawlyLogStore.append(this, "Пропущен элемент бэкапа " + key + ": " + error.message)
            }
        }
        secureEditor.apply()
        sharedEditors.values.forEach { it.apply() }
        return count
    }

    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        if (level >= TRIM_MEMORY_RUNNING_LOW) {
            DrawlyLogStore.append(this, "Android сообщает о снижении доступной памяти (уровень $level)")
        }
    }

    override fun onLowMemory() {
        super.onLowMemory()
        DrawlyLogStore.append(this, "Android сообщил о критически низком объёме памяти")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = android.graphics.Color.rgb(13, 11, 23)
        window.navigationBarColor = android.graphics.Color.rgb(13, 11, 23)
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        val prefs = securePrefs()
        setContent {
            val scheme = darkColorScheme(
                primary = Color(0xFFB69AFF),
                secondary = Color(0xFFFFA66E),
                background = Color(0xFF11101B),
                surface = Color(0xFF211B32),
                surfaceVariant = Color(0xFF2A2340),
                onSurface = Color(0xFFFBF8FF),
                onSurfaceVariant = Color(0xFFB8AEC9),
                onBackground = Color(0xFFFBF8FF),
                tertiary = Color(0xFF8DDDB8),
                outline = Color(0xFF514566),
            )
            val shapes = Shapes(
                small = RoundedCornerShape(12.dp),
                medium = RoundedCornerShape(18.dp),
                large = RoundedCornerShape(24.dp),
            )
            MaterialTheme(colorScheme = scheme, shapes = shapes) {
                var token by remember { mutableStateOf(prefs.getString("bot_token", "").orEmpty()) }
                var developer by rememberSaveable { mutableStateOf(prefs.getString("developer_id", "").orEmpty()) }
                var developerUsername by rememberSaveable { mutableStateOf(prefs.getString("developer_username", "").orEmpty()) }
                var client by rememberSaveable { mutableStateOf(prefs.getString("client_id", "").orEmpty()) }
                var username by rememberSaveable { mutableStateOf(prefs.getString("client_username", "").orEmpty()) }
                var channel by rememberSaveable { mutableStateOf(prefs.getString("public_channel", "").orEmpty()) }
                var cloudKey by remember { mutableStateOf(prefs.getString("cloud_control_key", "").orEmpty()) }
                var cloudEnabled by rememberSaveable { mutableStateOf(prefs.getBoolean("cloud_sync_enabled", false)) }
                var showCompanionPrompt by rememberSaveable { mutableStateOf(!getSharedPreferences("drawlybot_onboarding", MODE_PRIVATE).getBoolean("companion_prompt_shown", false)) }
                var backupPassword by remember { mutableStateOf("") }
                SideEffect { backupPasswordForAction = backupPassword }
                val savedState = getSharedPreferences("drawlybot_state", MODE_PRIVATE)
                var status by rememberSaveable { mutableStateOf(savedState.getString("status", "Остановлен") ?: "Остановлен") }
                var stats by rememberSaveable { mutableStateOf(savedState.getString("stats", "{}") ?: "{}") }
                var title by rememberSaveable { mutableStateOf("") }
                var description by rememberSaveable { mutableStateOf("") }
                var winnerCount by rememberSaveable { mutableStateOf("1") }
                var participationMode by rememberSaveable { mutableIntStateOf(1) }
                var requiredChannels by rememberSaveable { mutableStateOf("") }
                var referralChats by rememberSaveable { mutableStateOf("") }
                var referralBots by rememberSaveable { mutableStateOf("") }
                var closeYear by rememberSaveable { mutableStateOf("") }
                var closeDayMonth by rememberSaveable { mutableStateOf("") }
                var closeTime by rememberSaveable { mutableStateOf("") }
                var organizerIsDeveloper by rememberSaveable { mutableStateOf(true) }
                var scheduleYear by rememberSaveable { mutableStateOf("") }
                var scheduleDayMonth by rememberSaveable { mutableStateOf("") }
                var scheduleTime by rememberSaveable { mutableStateOf("") }
                var scheduleGiveawayId by rememberSaveable { mutableStateOf("") }
                var featureGiveawayId by rememberSaveable { mutableStateOf("") }
                var confirmationHours by rememberSaveable { mutableStateOf("48") }
                var featureDetails by rememberSaveable { mutableStateOf("") }
                var appealId by rememberSaveable { mutableStateOf("") }
                var appealResolution by rememberSaveable { mutableStateOf("") }
                var openAppeals by remember { mutableStateOf(listOf<JSONObject>()) }
                var moderationUsername by rememberSaveable { mutableStateOf("") }
                var moderationChannel by rememberSaveable { mutableStateOf("") }
                var broadcastText by rememberSaveable { mutableStateOf("") }
                var attachments by remember { mutableStateOf<List<File>>(emptyList()) }
                onFilesChanged = { attachments = it }
                var giveaways by remember { mutableStateOf(listOf<JSONObject>()) }
                var busy by remember { mutableStateOf(false) }
                var message by remember { mutableStateOf("") }

                fun runtimeCall(method: String, vararg args: Any, done: (String) -> Unit) {
                    if (!Python.isStarted()) { message = "Сначала запусти бота"; return }
                    busy = true
                    Thread({
                        val result = try {
                            Python.getInstance().getModule("drawlybot.android_runtime").callAttr(method, *args).toString()
                        } catch (e: Exception) {
                            DrawlyLogStore.append(this@MainActivity, "Ошибка действия $method: ${e.message ?: "неизвестная ошибка"}")
                            "ОШИБКА: ${e.message ?: "неизвестная ошибка"}"
                        }
                        runOnUiThread { busy = false; done(result) }
                    }, "DrawlyBotAppAction").start()
                }

                fun refreshGiveaways() {
                    runtimeCall("app_giveaways_json") { raw ->
                        try {
                            val array = JSONArray(raw)
                            giveaways = (0 until array.length()).map { array.getJSONObject(it) }
                        } catch (_: Exception) { message = raw }
                    }
                }

                DisposableEffect(Unit) {
                    val receiver = object : BroadcastReceiver() {
                        override fun onReceive(context: Context?, intent: Intent?) {
                            if (intent?.action != BotService.ACTION_STATUS) return
                            status = intent.getStringExtra("status") ?: status
                            stats = intent.getStringExtra("stats") ?: stats
                        }
                    }
                    ContextCompat.registerReceiver(this@MainActivity, receiver, IntentFilter(BotService.ACTION_STATUS), ContextCompat.RECEIVER_NOT_EXPORTED)
                    onDispose { unregisterReceiver(receiver) }
                }

                if (showCompanionPrompt) AlertDialog(
                    onDismissRequest = { showCompanionPrompt = false; getSharedPreferences("drawlybot_onboarding", MODE_PRIVATE).edit().putBoolean("companion_prompt_shown", true).apply() },
                    title = { Text("Приложение журналов DrawlyBot") },
                    text = { Text("Дополнительное приложение показывает технические события и ошибки основного DrawlyBot. Его можно установить отдельно.") },
                    confirmButton = { TextButton(onClick = { showCompanionPrompt = false; getSharedPreferences("drawlybot_onboarding", MODE_PRIVATE).edit().putBoolean("companion_prompt_shown", true).apply(); startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://github.com/neverlol0571-ux/DrawlyBot/actions"))) }) { Text("Скачать") } },
                    dismissButton = { TextButton(onClick = { showCompanionPrompt = false; getSharedPreferences("drawlybot_onboarding", MODE_PRIVATE).edit().putBoolean("companion_prompt_shown", true).apply() }) { Text("Позже") } }
                )
                Surface(Modifier.fillMaxSize(), color = Color(0xFF11101B)) {
                    Column(
                        Modifier.fillMaxSize()
                            .background(Brush.verticalGradient(listOf(Color(0xFF171329), Color(0xFF211A36), Color(0xFF10131F))))
                            .verticalScroll(rememberScrollState()).padding(18.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                        Text("DrawlyBot", style = MaterialTheme.typography.headlineLarge)
                        Text("Центр управления розыгрышами", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)

                        Card(shape = RoundedCornerShape(24.dp), colors = CardDefaults.cardColors(containerColor = Color.White.copy(alpha = 0.085f)), elevation = CardDefaults.cardElevation(defaultElevation = 10.dp)) {
                            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Text("Состояние системы", style = MaterialTheme.typography.titleLarge)
                                Text(if (status == "running") "● Бот работает" else "● $status", style = MaterialTheme.typography.titleMedium)
                                val metrics = try { JSONObject(stats) } catch (_: Exception) { JSONObject() }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Metric("Пользователи", metrics.optInt("users"))
                                    Metric("Розыгрыши", metrics.optInt("giveaways"))
                                    Metric("Регистрации", metrics.optInt("entries"))
                                }
                                val botRunningOnOtherDevice = status.contains("Бот работает на другом устройстве", ignoreCase = true)
                                if (botRunningOnOtherDevice) {
                                    Text("☁ Бот уже работает на втором телефоне. Запуск и перезапуск здесь заблокированы, чтобы не создать второй Telegram-поллер.", color = MaterialTheme.colorScheme.secondary)
                                }
                                Button(enabled = !botRunningOnOtherDevice, onClick = {
                                    val d = developer.toLongOrNull(); val c = client.toLongOrNull()
                                    if (token.isBlank() || d == null || c == null || d <= 0 || c <= 0 || d == c) {
                                        message = "Проверь токен и два разных числовых Telegram ID"
                                    } else {
                                        prefs.edit().putString("bot_token", token.trim()).putString("developer_id", d.toString()).putString("developer_username", developerUsername.trim().removePrefix("@")).putString("client_id", c.toString()).putString("client_username", username.trim().removePrefix("@")).putString("public_channel", channel.trim()).putString("cloud_control_key", cloudKey.trim()).apply()
                                        ContextCompat.startForegroundService(this@MainActivity, Intent(this@MainActivity, BotService::class.java).setAction(BotService.ACTION_START))
                                        status = "Подключаем Telegram…"
                                    }
                                }, modifier = Modifier.fillMaxWidth()) { Text("Запустить бота", maxLines = 1, softWrap = false) }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    OutlinedButton(onClick = {
                                        ContextCompat.startForegroundService(this@MainActivity, Intent(this@MainActivity, BotService::class.java).setAction(BotService.ACTION_STOP))
                                        status = "Остановка…"
                                    }, modifier = Modifier.weight(1f)) { Text("Остановить", maxLines = 1, softWrap = false) }
                                    OutlinedButton(onClick = {
                                        ContextCompat.startForegroundService(this@MainActivity, Intent(this@MainActivity, BotService::class.java).setAction(BotService.ACTION_RESTART))
                                        status = "Перезапуск…"
                                    }, enabled = !botRunningOnOtherDevice, modifier = Modifier.weight(1f)) { Text("Перезапуск", maxLines = 1, softWrap = false) }
                                }
                            }
                        }

                        Card(shape = RoundedCornerShape(24.dp), colors = CardDefaults.cardColors(containerColor = Color.White.copy(alpha = 0.075f))) {
                            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Text("➕ Создать розыгрыш", style = MaterialTheme.typography.titleLarge)
                                OutlinedTextField(title, { title = it }, label = { Text("Название") }, modifier = Modifier.fillMaxWidth(), singleLine = true)
                                OutlinedTextField(description, { description = it }, label = { Text("Описание") }, modifier = Modifier.fillMaxWidth(), minLines = 2)
                                OutlinedTextField(winnerCount, { winnerCount = it.filter(Char::isDigit).take(3) }, label = { Text("Количество победителей (1–100)") }, modifier = Modifier.fillMaxWidth(), singleLine = true)
                                Text("Режим участия", style = MaterialTheme.typography.titleMedium)
                                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    RadioButton(selected = participationMode == 1, onClick = { participationMode = 1 })
                                    Text("1. Без условий")
                                }
                                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    RadioButton(selected = participationMode == 2, onClick = { participationMode = 2 })
                                    Text("2. Подписка на каналы")
                                }
                                if (participationMode == 2) {
                                    Text("📣 Спонсорские каналы и группы", style = MaterialTheme.typography.titleMedium)
                                    OutlinedTextField(
                                        requiredChannels, { requiredChannels = it },
                                        label = { Text("До 10 ссылок, каждая с новой строки") },
                                        modifier = Modifier.fillMaxWidth(), minLines = 2
                                    )
                                    Text("Эти подписки бот проверяет автоматически. Бот должен быть администратором каждого спонсорского чата.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    Text("🤝 Реферальные Telegram-чаты и каналы", style = MaterialTheme.typography.titleMedium)
                                    OutlinedTextField(
                                        referralChats, { referralChats = it },
                                        label = { Text("До 20 ссылок, каждая с новой строки") },
                                        modifier = Modifier.fillMaxWidth(), minLines = 2
                                    )
                                    Text("Подписку здесь бот не проверяет: участник сам нажмёт «Я выполнил условия».", color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    Text("🤖 Реферальные боты", style = MaterialTheme.typography.titleMedium)
                                    OutlinedTextField(
                                        referralBots, { referralBots = it },
                                        label = { Text("До 20 ссылок https://t.me/bot?start=код") },
                                        modifier = Modifier.fillMaxWidth(), minLines = 2
                                    )
                                }
                                HorizontalDivider()
                                // Optional close deadline is saved atomically with the new giveaway.\n                                Text("⏰ Автоматическое закрытие набора", style = MaterialTheme.typography.titleMedium)
                                Text("Необязательно. Заполни все три поля, чтобы закрыть набор автоматически по Москве.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                                OutlinedTextField(closeYear, { closeYear = it.filter(Char::isDigit).take(4) }, label = { Text("Год, например 2027") }, modifier = Modifier.fillMaxWidth(), singleLine = true)
                                OutlinedTextField(closeDayMonth, { closeDayMonth = it.filter { ch -> ch.isDigit() || ch == '.' }.take(5) }, label = { Text("Дата ДД.ММ, например 25.12") }, modifier = Modifier.fillMaxWidth(), singleLine = true)
                                OutlinedTextField(closeTime, { closeTime = it.filter { ch -> ch.isDigit() || ch == ':' }.take(5) }, label = { Text("Время ЧЧ:ММ по Москве") }, modifier = Modifier.fillMaxWidth(), singleLine = true)
                                Text("Кому отправлять итоги?", style = MaterialTheme.typography.titleMedium)
                                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    RadioButton(selected = organizerIsDeveloper, onClick = { organizerIsDeveloper = true })
                                    Text("Я (разработчик)")
                                }
                                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    RadioButton(selected = !organizerIsDeveloper, onClick = { organizerIsDeveloper = false })
                                    Text("Заказчик")
                                }
                                Button(enabled = !busy, onClick = {
                                    val organizerId = if (organizerIsDeveloper) developer.toLongOrNull() else client.toLongOrNull()
                                    val channels = requiredChannels.lines().map { it.trim() }.filter { it.isNotEmpty() }
                                    val referralChatLinks = referralChats.lines().map { it.trim() }.filter { it.isNotEmpty() }
                                    val referralBotLinks = referralBots.lines().map { it.trim() }.filter { it.isNotEmpty() }
                                    val scheduleParts = listOf(closeYear, closeDayMonth, closeTime).count { it.isNotBlank() }
                                    if (organizerId == null) {
                                        message = "Проверь Telegram ID выбранного организатора"
                                    } else if (participationMode == 2 && channels.isEmpty() && referralChatLinks.isEmpty() && referralBotLinks.isEmpty()) {
                                        message = "Добавь хотя бы один тип условий участия"
                                    } else if (channels.size > 10 || referralChatLinks.size > 20 || referralBotLinks.size > 20) {
                                        message = "Превышен лимит ссылок одного из типов"
                                    } else if (scheduleParts != 0 && scheduleParts != 3) {
                                        message = "Для автозакрытия заполни год, дату и время"
                                    } else {
                                        runtimeCall("app_create_giveaway", title, winnerCount.toIntOrNull() ?: 0, description, participationMode, JSONArray(channels).toString(), organizerId, JSONArray(referralChatLinks).toString(), JSONArray(referralBotLinks).toString(), closeYear, closeDayMonth, closeTime) { result ->
                                            message = result
                                            if (!result.startsWith("ОШИБКА:")) {
                                                title = ""; description = ""; winnerCount = "1"; requiredChannels = ""
                                                referralChats = ""; referralBots = ""; closeYear = ""; closeDayMonth = ""; closeTime = ""
                                                participationMode = 1; refreshGiveaways()
                                            }
                                        }
                                    }
                                }, modifier = Modifier.fillMaxWidth()) { Text("Создать и получить ссылку") }
                            }
                        }

                        Card(shape = RoundedCornerShape(24.dp)) {
                            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text("📚 Розыгрыши", style = MaterialTheme.typography.titleLarge)
                                    TextButton(onClick = { refreshGiveaways() }) { Text("Обновить") }
                                }
                                OutlinedTextField(
                                    scheduleGiveawayId, { scheduleGiveawayId = it.filter(Char::isDigit) },
                                    label = { Text("ID розыгрыша для автозакрытия") },
                                    modifier = Modifier.fillMaxWidth(), singleLine = true
                                )
                                OutlinedTextField(
                                    scheduleYear, { scheduleYear = it.filter(Char::isDigit).take(4) },
                                    label = { Text("Год закрытия — например 2026") },
                                    modifier = Modifier.fillMaxWidth(), singleLine = true
                                )
                                OutlinedTextField(
                                    scheduleDayMonth, { scheduleDayMonth = it.filter { ch -> ch.isDigit() || ch == '.' }.take(5) },
                                    label = { Text("Число и месяц — ДД.ММ, например 20.12") },
                                    modifier = Modifier.fillMaxWidth(), singleLine = true
                                )
                                OutlinedTextField(
                                    scheduleTime, { scheduleTime = it.filter { ch -> ch.isDigit() || ch == ':' }.take(5) },
                                    label = { Text("Время по Москве — ЧЧ:ММ, например 19:30") },
                                    modifier = Modifier.fillMaxWidth(), singleLine = true
                                )
                                Text("Порядок: ID розыгрыша → год → число и месяц → время. Всё вводится отдельно.", style = MaterialTheme.typography.bodySmall)
                                Button(enabled = !busy && scheduleGiveawayId.isNotBlank() && scheduleYear.length == 4 && scheduleDayMonth.length == 5 && scheduleTime.length == 5, onClick = {
                                    runtimeCall("app_schedule_close", scheduleGiveawayId.toIntOrNull() ?: 0, scheduleYear, scheduleDayMonth, scheduleTime) {
                                        message = it
                                        if (!it.startsWith("ОШИБКА:")) {
                                            scheduleGiveawayId = ""
                                            scheduleYear = ""
                                            scheduleDayMonth = ""
                                            scheduleTime = ""
                                            refreshGiveaways()
                                        }
                                    }
                                }, modifier = Modifier.fillMaxWidth()) { Text("Назначить автозакрытие") }
                                if (giveaways.isEmpty()) Text("Нажми «Обновить», чтобы загрузить список.")
                                giveaways.forEach { item ->
                                    Column(Modifier.fillMaxWidth().padding(vertical = 5.dp)) {
                                        Text("#${item.optInt("id")} · ${item.optString("title")}", style = MaterialTheme.typography.titleMedium)
                                        Text("Статус: ${item.optString("status")} · участников: ${item.optInt("participants")} · победителей: ${item.optInt("winners")}")
                                        if (item.optString("scheduled_close_at").isNotBlank()) Text("Автозакрытие назначено (МСК): ${item.optString("scheduled_close_at")}", color = MaterialTheme.colorScheme.secondary)
                                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            if (item.optString("status") == "open") OutlinedButton(enabled = !busy, onClick = {
                                                runtimeCall("app_close_giveaway", item.optInt("id")) { message = it; refreshGiveaways() }
                                            }) { Text("Закрыть набор") }
                                            if (item.optString("status") == "closed") Button(enabled = !busy, onClick = {
                                                runtimeCall("app_draw_giveaway", item.optInt("id")) { message = it; refreshGiveaways() }
                                            }) { Text("Подвести итоги") }
                                        }
                                    }
                                    HorizontalDivider()
                                }
                            }
                        }


                        Card(shape = RoundedCornerShape(24.dp)) {
                            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Text("🏆 Дополнительные функции розыгрышей", style = MaterialTheme.typography.titleLarge)
                                Text("Заморозка списка происходит автоматически при закрытии набора. Здесь можно управлять сроками, резервом, подтверждениями и апелляциями.")
                                OutlinedTextField(
                                    featureGiveawayId,
                                    { featureGiveawayId = it.filter(Char::isDigit) },
                                    label = { Text("ID розыгрыша") },
                                    modifier = Modifier.fillMaxWidth(),
                                    singleLine = true
                                )
                                OutlinedTextField(
                                    confirmationHours,
                                    { confirmationHours = it.filter(Char::isDigit).take(3) },
                                    label = { Text("Срок подтверждения выигрыша (1–720 часов)") },
                                    modifier = Modifier.fillMaxWidth(),
                                    singleLine = true
                                )
                                Button(enabled = !busy && featureGiveawayId.isNotBlank() && confirmationHours.toIntOrNull() != null && confirmationHours.toInt() in 1..720, onClick = {
                                    val actorId = if (organizerIsDeveloper) developer.toLongOrNull() ?: 0L else client.toLongOrNull() ?: 0L
                                    runtimeCall("app_set_confirmation_deadline", featureGiveawayId.toInt(), confirmationHours.toInt(), actorId) { message = it }
                                }, modifier = Modifier.fillMaxWidth()) { Text("Сохранить срок подтверждения") }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    OutlinedButton(enabled = !busy && featureGiveawayId.isNotBlank(), onClick = {
                                        runtimeCall("app_giveaway_reserves_json", featureGiveawayId.toInt()) { raw ->
                                            featureDetails = try {
                                                val array = JSONArray(raw)
                                                if (array.length() == 0) "Резервных кандидатов нет." else
                                                    (0 until array.length()).joinToString("\n") { index ->
                                                        val item = array.getJSONObject(index)
                                                        "${item.optInt("reserve_place")}. ${item.optString("username").ifBlank { item.optString("display_name") }} · билет №${item.optInt("entry_number")} · ${item.optString("status")}"
                                                    }
                                            } catch (_: Exception) { raw }
                                        }
                                    }, modifier = Modifier.weight(1f)) { Text("Резерв") }
                                    OutlinedButton(enabled = !busy && featureGiveawayId.isNotBlank(), onClick = {
                                        runtimeCall("app_giveaway_claims_json", featureGiveawayId.toInt()) { raw ->
                                            featureDetails = try {
                                                val array = JSONArray(raw)
                                                if (array.length() == 0) "Записей о подтверждении нет." else
                                                    (0 until array.length()).joinToString("\n") { index ->
                                                        val item = array.getJSONObject(index)
                                                        "${item.optInt("place")}. ${item.optString("username").ifBlank { item.optString("display_name") }} · ${item.optString("status")} · до ${item.optString("deadline_at")}"
                                                    }
                                            } catch (_: Exception) { raw }
                                        }
                                    }, modifier = Modifier.weight(1f)) { Text("Подтверждения") }
                                }
                                OutlinedButton(enabled = !busy && featureGiveawayId.isNotBlank(), onClick = {
                                    val actorId = if (organizerIsDeveloper) developer.toLongOrNull() ?: 0L else client.toLongOrNull() ?: 0L
                                    runtimeCall("app_promote_backup_winner", featureGiveawayId.toInt(), actorId) {
                                        message = it
                                        runtimeCall("app_giveaway_reserves_json", featureGiveawayId.toInt()) { featureDetails = it }
                                    }
                                }, modifier = Modifier.fillMaxWidth()) { Text("Назначить следующего резервного победителя") }
                                if (featureDetails.isNotBlank()) Text(featureDetails, style = MaterialTheme.typography.bodySmall)
                                HorizontalDivider()
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Text("⚖️ Обращения участников", style = MaterialTheme.typography.titleMedium)
                                    TextButton(enabled = !busy, onClick = {
                                        runtimeCall("app_appeals_json") { raw ->
                                            try {
                                                val array = JSONArray(raw)
                                                openAppeals = (0 until array.length()).map { array.getJSONObject(it) }
                                                if (openAppeals.isEmpty()) featureDetails = "Открытых обращений нет."
                                            } catch (_: Exception) { featureDetails = raw }
                                        }
                                    }) { Text("Обновить") }
                                }
                                if (openAppeals.isEmpty()) {
                                    Text("Нажми «Обновить», чтобы загрузить обращения.")
                                } else {
                                    openAppeals.forEach { appeal ->
                                        Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                                            Text("#${appeal.optInt("id")} · розыгрыш #${appeal.optInt("giveaway_id")} · Telegram ID ${appeal.optLong("telegram_id")}", style = MaterialTheme.typography.labelLarge)
                                            Text(appeal.optString("reason"), style = MaterialTheme.typography.bodySmall)
                                            TextButton(onClick = { appealId = appeal.optInt("id").toString() }) { Text("Выбрать обращение") }
                                        }
                                    }
                                }
                                OutlinedTextField(
                                    appealId,
                                    { appealId = it.filter(Char::isDigit) },
                                    label = { Text("ID обращения") },
                                    modifier = Modifier.fillMaxWidth(),
                                    singleLine = true
                                )
                                OutlinedTextField(
                                    appealResolution,
                                    { appealResolution = it },
                                    label = { Text("Комментарий решения") },
                                    modifier = Modifier.fillMaxWidth(),
                                    minLines = 2
                                )
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Button(enabled = !busy && appealId.isNotBlank() && appealResolution.isNotBlank(), onClick = {
                                        val actorId = if (organizerIsDeveloper) developer.toLongOrNull() ?: 0L else client.toLongOrNull() ?: 0L
                                        runtimeCall("app_resolve_appeal", appealId.toInt(), actorId, appealResolution, false) {
                                            message = it
                                            appealResolution = ""
                                            runtimeCall("app_appeals_json") { raw ->
                                                val array = JSONArray(raw)
                                                openAppeals = (0 until array.length()).map { index -> array.getJSONObject(index) }
                                            }
                                        }
                                    }, modifier = Modifier.weight(1f)) { Text("Рассмотреть") }
                                    OutlinedButton(enabled = !busy && appealId.isNotBlank() && appealResolution.isNotBlank(), onClick = {
                                        val actorId = if (organizerIsDeveloper) developer.toLongOrNull() ?: 0L else client.toLongOrNull() ?: 0L
                                        runtimeCall("app_resolve_appeal", appealId.toInt(), actorId, appealResolution, true) {
                                            message = it
                                            appealResolution = ""
                                            runtimeCall("app_appeals_json") { raw ->
                                                val array = JSONArray(raw)
                                                openAppeals = (0 until array.length()).map { index -> array.getJSONObject(index) }
                                            }
                                        }
                                    }, modifier = Modifier.weight(1f)) { Text("Отклонить") }
                                }
                            }
                        }

                        Card(shape = RoundedCornerShape(24.dp)) {
                            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Text("🛡️ Блокировка пользователей", style = MaterialTheme.typography.titleLarge)
                                Text("Блокировка по @username в боте и, если бот администратор с правом блокировки, в настроенных каналах. Пользователь должен хотя бы раз запустить бота.")
                                OutlinedTextField(moderationUsername, { moderationUsername = it.trim().removePrefix("@") }, label = { Text("Username пользователя") }, placeholder = { Text("example") }, modifier = Modifier.fillMaxWidth(), singleLine = true)
                                OutlinedTextField(moderationChannel, { moderationChannel = it.trim() }, label = { Text("Канал (необязательно, @channel или ID)") }, modifier = Modifier.fillMaxWidth(), singleLine = true)
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Button(enabled = !busy && moderationUsername.isNotBlank(), onClick = {
                                        runtimeCall("app_ban_user", moderationUsername, moderationChannel) { message = it }
                                    }, modifier = Modifier.weight(1f)) { Text("Заблокировать") }
                                    OutlinedButton(enabled = !busy && moderationUsername.isNotBlank(), onClick = {
                                        runtimeCall("app_unban_user", moderationUsername, moderationChannel) { message = it }
                                    }, modifier = Modifier.weight(1f)) { Text("Разблокировать") }
                                }
                                Text("Если поле канала пустое, используются каналы из настроек приложения.", style = MaterialTheme.typography.bodySmall)
                            }
                        }

                        Card(shape = RoundedCornerShape(24.dp)) {
                            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Text("📢 Рассылка", style = MaterialTheme.typography.titleLarge)
                                Text("Текст и до 10 вложений. Получатели — пользователи, которые запускали бота.")
                                OutlinedTextField(broadcastText, { broadcastText = it }, label = { Text("Текст сообщения / подпись к файлам") }, modifier = Modifier.fillMaxWidth(), minLines = 3)
                                OutlinedButton(onClick = { filePicker.launch(arrayOf("*/*")) }, modifier = Modifier.fillMaxWidth()) { Text("＋ Прикрепить файлы") }
                                if (attachments.isNotEmpty()) {
                                    attachments.forEach { file -> Text("📎 ${file.name} · ${file.length() / 1024} КБ") }
                                    TextButton(onClick = { attachments.forEach { it.delete() }; attachments = emptyList() }) { Text("Очистить вложения") }
                                }
                                Button(enabled = !busy && (broadcastText.isNotBlank() || attachments.isNotEmpty()), onClick = {
                                    val paths = JSONArray().apply { attachments.forEach { put(it.absolutePath) } }.toString()
                                    runtimeCall("app_broadcast", broadcastText, paths) { result ->
                                        message = result
                                        if (!result.startsWith("ОШИБКА:")) { broadcastText = ""; attachments.forEach { it.delete() }; attachments = emptyList() }
                                    }
                                }, modifier = Modifier.fillMaxWidth()) { Text(if (busy) "Отправка…" else "Отправить рассылку") }
                            }
                        }

                        Card(shape = RoundedCornerShape(24.dp)) {
                            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Text("⚙️ Настройки и роли", style = MaterialTheme.typography.titleLarge)
                                OutlinedTextField(token, { token = it }, label = { Text("Токен Telegram-бота") }, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                                OutlinedTextField(developer, { developer = it.filter(Char::isDigit) }, label = { Text("Telegram ID разработчика") }, modifier = Modifier.fillMaxWidth())
                                OutlinedTextField(developerUsername, { developerUsername = it.trim().removePrefix("@") }, label = { Text("Username разработчика (без @)") }, modifier = Modifier.fillMaxWidth())
                                OutlinedTextField(client, { client = it.filter(Char::isDigit) }, label = { Text("Telegram ID заказчика") }, modifier = Modifier.fillMaxWidth())
                                OutlinedTextField(username, { username = it.removePrefix("@") }, label = { Text("Username заказчика") }, modifier = Modifier.fillMaxWidth())
                                OutlinedTextField(channel, { channel = it }, label = { Text("ID каналов через запятую (бот — администратор)") }, modifier = Modifier.fillMaxWidth())
                                OutlinedTextField(cloudKey, { cloudKey = it.trim() }, label = { Text("Ключ облачной синхронизации (одинаковый на двух телефонах)") }, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                                OutlinedTextField(backupPassword, { backupPassword = it }, label = { Text("Пароль резервной копии (от 10 символов)") }, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    OutlinedButton(onClick = {
                                        if (backupPassword.length < 10) {
                                            message = "Задай пароль минимум из 10 символов"
                                        } else {
                                            backupPasswordForAction = backupPassword
                                            message = "Выбери место сохранения зашифрованного бэкапа"
                                            try {
                                                backupExporter.launch("DrawlyBot-full-backup.drb")
                                            } catch (error: Exception) {
                                                message = "Не удалось открыть сохранение: ${error.message}"
                                            }
                                        }
                                    }, modifier = Modifier.weight(1f)) { Text("Создать бэкап") }
                                    OutlinedButton(onClick = {
                                        if (backupPassword.length < 10) {
                                            message = "Введи пароль резервной копии (минимум 10 символов)"
                                        } else {
                                            backupPasswordForAction = backupPassword
                                            message = "Выбери файл резервной копии DrawlyBot"
                                            try {
                                                backupImporter.launch(arrayOf("*/*"))
                                            } catch (error: Exception) {
                                                message = "Не удалось открыть выбор файла: ${error.message}"
                                            }
                                        }
                                    }, modifier = Modifier.weight(1f)) { Text("Загрузить бэкап") }
                                 }
                                 Text("Бэкап включает базу, настройки, токен, ID администраторов, ключ облака, локальные файлы и дополнительные базы. Локальный ID устройства создаётся заново при переносе, чтобы телефоны не конфликтовали. Пароль не теряй.", style = MaterialTheme.typography.bodySmall)
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Text(if (cloudEnabled) "Облако включено" else "Работа локально", modifier = Modifier.weight(1f))
                                    Switch(checked = cloudEnabled, onCheckedChange = { enabled ->
                                        if (enabled && cloudKey.trim().length < 32) {
                                            message = "Сначала введи ключ облачной синхронизации"
                                        } else {
                                            cloudEnabled = enabled
                                            prefs.edit().putString("cloud_control_key", cloudKey.trim()).putBoolean("cloud_sync_enabled", enabled).apply()
                                            val action = if (enabled) BotService.ACTION_CONNECT_CLOUD else BotService.ACTION_DISCONNECT_CLOUD
                                            val serviceIntent = Intent(this@MainActivity, BotService::class.java).setAction(action)
                                            if (enabled) ContextCompat.startForegroundService(this@MainActivity, serviceIntent)
                                            else startService(serviceIntent)
                                            message = if (enabled) "Облачная синхронизация включена по запросу." else "Облако отключено. Приложение работает локально."
                                        }
                                    })
                                }
                                OutlinedButton(enabled = cloudKey.length >= 32 && !cloudEnabled, onClick = {
                                    prefs.edit().putString("cloud_control_key", cloudKey.trim()).putBoolean("cloud_sync_enabled", true).apply()
                                    cloudEnabled = true
                                    ContextCompat.startForegroundService(this@MainActivity, Intent(this@MainActivity, BotService::class.java).setAction(BotService.ACTION_CONNECT_CLOUD))
                                    message = "Подключаем облачный контроль. Держи DrawlyBot активным на обоих устройствах."
                                }, modifier = Modifier.fillMaxWidth()) { Text("☁ Включить связь с сервером") }
                                Text("Оба администратора получают одинаковые права управления. Сохрани настройки кнопкой «Запустить».", style = MaterialTheme.typography.bodySmall)
                            }
                        }
                        if (message.isNotBlank()) Text(message, style = MaterialTheme.typography.bodyMedium)
                        Text("Токен хранится в зашифрованном хранилище Android. Для работы бота разреши фоновую активность приложения.", style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }

    @Composable
    private fun Metric(label: String, value: Int) {
        Card(modifier = Modifier.width(100.dp), shape = RoundedCornerShape(16.dp), colors = CardDefaults.cardColors(containerColor = Color.White.copy(alpha = 0.10f)), elevation = CardDefaults.cardElevation(defaultElevation = 6.dp)) {
            Column(Modifier.padding(10.dp)) {
                Text(value.toString(), style = MaterialTheme.typography.headlineSmall)
                Text(label, style = MaterialTheme.typography.labelSmall)
            }
        }
    companion object {
        private const val MAX_BACKUP_ARCHIVE_BYTES = 4L * 1024 * 1024 * 1024 + 64L * 1024 * 1024
    }
    }
}
