package studio.minereal.drawlybot

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import androidx.core.app.NotificationCompat
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class BotService : Service() {
    companion object {
        const val ACTION_START = "studio.minereal.drawlybot.START"
        const val ACTION_STOP = "studio.minereal.drawlybot.STOP"
        const val ACTION_STATUS = "studio.minereal.drawlybot.STATUS"
        const val ACTION_RESTART = "studio.minereal.drawlybot.RESTART"
        const val ACTION_CONNECT_CLOUD = "studio.minereal.drawlybot.CONNECT_CLOUD"
        const val ACTION_DISCONNECT_CLOUD = "studio.minereal.drawlybot.DISCONNECT_CLOUD"
        const val ACTION_PREPARE_RESTORE = "studio.minereal.drawlybot.PREPARE_RESTORE"
        const val PREFS = "drawlybot_secure"
        private const val CHANNEL_ID = "drawlybot_runtime"
        private const val NOTIFICATION_ID = 41
    }

    private val handler = Handler(Looper.getMainLooper())
    private val statusCheckInProgress = AtomicBoolean(false)
    private val cloudStop = AtomicBoolean(false)
    @Volatile private var stopRequested = false
    @Volatile private var startupInProgress = false
    @Volatile private var stopInProgress = false
    @Volatile private var preparingRestore = false
    @Volatile private var cloudThread: Thread? = null
    @Volatile private var cloudLeader = false

    override fun onCreate() {
        super.onCreate()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(CHANNEL_ID, "DrawlyBot", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val key = cloudKey()
        val cloudActive = cloudEnabled() && key.isNotBlank()
        when (intent?.action) {
            ACTION_DISCONNECT_CLOUD -> {
                startForeground(NOTIFICATION_ID, notification("Останавливаем бота на ведущем устройстве перед отключением облака…"))
                if (key.isBlank()) {
                    publishStatus("Нет ключа облака · безопасное отключение невозможно")
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    return START_STICKY
                }
                startCloudControl(key)
                Thread({
                    try {
                        val client = CloudControlClient(key)
                        val id = deviceId()
                        val accepted = client.call("request", JSONObject()
                            .put("command", "stop")
                            .put("device_id", id)
                            .put("device_name", Build.MODEL ?: "Android")
                            .put("requested_by", id))
                        if (!accepted.optBoolean("ok", false)) {
                            throw IllegalStateException("Сервер не подтвердил остановку")
                        }
                        var stopped = false
                        val deadline = System.currentTimeMillis() + 35_000L
                        while (System.currentTimeMillis() < deadline && !stopped) {
                            val snapshot = client.call("status", JSONObject().put("device_id", id))
                            val control = snapshot.optJSONObject("control")
                            val leaderId = control?.optString("leader_device_id").orEmpty()
                            val desired = control?.optString("desired_state").orEmpty()
                            stopped = desired == "stopped" && leaderId.isBlank()
                            if (!stopped) Thread.sleep(1_000L)
                        }
                        if (!stopped) throw IllegalStateException("Остановка не подтверждена за 35 секунд; облако оставлено включённым")
                        securePrefs().edit().putBoolean("cloud_sync_enabled", false).apply()
                        cloudStop.set(true)
                        try { cloudThread?.join(10_000L) } catch (_: InterruptedException) { }
                        cloudLeader = false
                        handler.post {
                            publishStatus("Бот остановлен на обоих устройствах · облако отключено")
                            stopForeground(STOP_FOREGROUND_REMOVE)
                            stopSelf(startId)
                        }
                    } catch (error: Exception) {
                        securePrefs().edit().putBoolean("cloud_sync_enabled", true).apply()
                        handler.post {
                            publishStatus("Не удалось безопасно отключить облако: ${error.message ?: "ошибка связи"}. Синхронизация оставлена включённой.")
                            stopForeground(STOP_FOREGROUND_REMOVE)
                        }
                    }
                }, "DrawlyBotCloudDisconnect").start()
            }
            ACTION_PREPARE_RESTORE -> {
                preparingRestore = true
                startForeground(NOTIFICATION_ID, notification("Останавливаем бота перед восстановлением…"))
                cloudStop.set(true)
                stopPythonBot {
                    Thread({
                        try { cloudThread?.join(8_000L) } catch (_: InterruptedException) { }
                        try {
                            if (key.isNotBlank()) {
                                CloudControlClient(key).call("release", JSONObject().put("device_id", deviceId()))
                            }
                        } catch (error: Exception) {
                            DrawlyLogStore.append(this, "Не удалось освободить облачную аренду перед восстановлением: ${error.message}")
                        }
                        cloudLeader = false
                        handler.post {
                            publishStatus("Остановлен для восстановления")
                            stopForeground(STOP_FOREGROUND_REMOVE)
                            stopSelf(startId)
                        }
                    }, "DrawlyBotPrepareRestore").start()
                }
            }
            ACTION_CONNECT_CLOUD -> {
                startForeground(NOTIFICATION_ID, notification("Подключаем облачную синхронизацию…"))
                startCloudControl(key)
            }
            ACTION_STOP -> {
                if (cloudActive) {
                    startForeground(NOTIFICATION_ID, notification("Передаём команду остановки…"))
                    startCloudControl(key)
                    requestCloudCommand(key, "stop")
                } else {
                    stopPythonBot {
                        stopForeground(STOP_FOREGROUND_REMOVE)
                        stopSelf(startId)
                    }
                }
            }
            ACTION_RESTART -> {
                if (cloudActive) {
                    startForeground(NOTIFICATION_ID, notification("Передаём команду перезапуска…"))
                    startCloudControl(key)
                    requestCloudCommand(key, "restart")
                } else {
                    startForeground(NOTIFICATION_ID, notification("Перезапуск…"))
                    stopPythonBot { startPythonBot() }
                }
            }
            ACTION_START -> {
                if (cloudActive) {
                    // With cloud enabled, start through the shared command queue so both devices agree.
                    startForeground(NOTIFICATION_ID, notification("Передаём команду запуска…"))
                    startCloudControl(key)
                    requestCloudCommand(key, "start")
                } else {
                    // Re-apply the latest saved token, developer/client IDs and usernames.
                    // A plain start could leave the old embedded Python instance running
                    // with stale admin identity settings.
                    startForeground(NOTIFICATION_ID, notification("Применяем настройки и запускаем Telegram…"))
                    publishStatus("Применяем настройки…")
                    stopPythonBot { startPythonBot() }
                }
            }
            else -> {
                startForeground(NOTIFICATION_ID, notification("Восстанавливаем DrawlyBot…"))
                if (cloudActive) {
                    startCloudControl(key)
                } else {
                    startPythonBot()
                }
            }
        }
        return START_STICKY
    }

    private fun securePrefs() = EncryptedSharedPreferences.create(
        this, PREFS,
        MasterKey.Builder(this).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    private fun cloudEnabled(): Boolean = try { securePrefs().getBoolean("cloud_sync_enabled", false) } catch (_: Exception) { false }

    private fun cloudKey(): String = try {
        securePrefs().getString("cloud_control_key", "").orEmpty().trim()
    } catch (_: Exception) { "" }

    private fun deviceId(): String {
        val prefs = getSharedPreferences("drawlybot_device", MODE_PRIVATE)
        val existing = prefs.getString("device_id", null)
        if (!existing.isNullOrBlank()) return existing
        val created = UUID.randomUUID().toString()
        prefs.edit().putString("device_id", created).apply()
        return created
    }

    private val statusPoll: Runnable = object : Runnable {
        override fun run() {
            if (!statusCheckInProgress.compareAndSet(false, true)) {
                handler.postDelayed(this, 5000)
                return
            }
            Thread({
                var state = "Ошибка статуса"
                var stats = "{}"
                var failure: String? = null
                try {
                    if (!Python.isStarted()) {
                        state = "stopped"
                    } else {
                        val runtime = Python.getInstance().getModule("drawlybot.android_runtime")
                        state = runtime.callAttr("runtime_status").toString()
                        stats = runtime.callAttr("runtime_stats_json").toString()
                    }
                } catch (error: Exception) {
                    failure = "Ошибка статуса: " + (error.message ?: "неизвестно")
                }
                handler.post {
                    try {
                        if (stopRequested) return@post
                        if (failure != null) {
                            getSystemService(NotificationManager::class.java)
                                .notify(NOTIFICATION_ID, notification(failure!!))
                            publishStatus(failure!!)
                        } else {
                            val display = when {
                                state == "running" && cloudEnabled() && cloudKey().isNotBlank() && cloudStop.get() -> "Работает · локально, облако отключено"
                                state == "running" && cloudEnabled() && cloudKey().isNotBlank() && cloudLeader -> "Работает · облачный ведущий"
                                state == "running" && cloudEnabled() && cloudKey().isNotBlank() -> "Работает · облако подключено"
                                state == "stopped" && cloudEnabled() && cloudKey().isNotBlank() -> "Облачный режим · бот остановлен"
                                else -> state
                            }
                            getSystemService(NotificationManager::class.java)
                                .notify(NOTIFICATION_ID, notification(display))
                            publishStatus(display, stats)
                            if (state.startsWith("error:") || (state == "stopped" && (!cloudEnabled() || cloudKey().isBlank()))) {
                                stopForeground(STOP_FOREGROUND_REMOVE)
                                stopSelf()
                                return@post
                            }
                        }
                    } finally {
                        statusCheckInProgress.set(false)
                    }
                    handler.postDelayed(statusPoll, 5000)
                }
            }, "DrawlyBotStatusCheck").start()
        }
    }

    private fun startPythonBot(done: ((Boolean, String) -> Unit)? = null) {
        synchronized(this) {
            if (startupInProgress) {
                done?.invoke(false, "Запуск уже выполняется")
                return
            }
            startupInProgress = true
            stopRequested = false
        }
        Thread({
            var errorText = ""
            var success = false
            try {
                val prefs = securePrefs()
                val token = prefs.getString("bot_token", "").orEmpty()
                val developerId = prefs.getString("developer_id", "").orEmpty()
                val clientId = prefs.getString("client_id", "").orEmpty()
                val username = prefs.getString("client_username", "").orEmpty()
                val developerUsername = prefs.getString("developer_username", "").orEmpty()
                val channel = prefs.getString("public_channel", "").orEmpty()
                require(token.isNotBlank() && developerId.isNotBlank() && clientId.isNotBlank()) {
                    "Сначала заполни настройки бота"
                }
                if (stopRequested) return@Thread
                if (!Python.isStarted()) Python.start(AndroidPlatform(this))
                val databaseFile = getDatabasePath("drawlybot.sqlite3")
                databaseFile.parentFile?.mkdirs()
                val runtime = Python.getInstance().getModule("drawlybot.android_runtime")
                runtime.callAttr(
                    "start_bot", token, developerId.toLong(), clientId.toLong(),
                    username, channel, databaseFile.absolutePath, developerUsername
                )
                if (stopRequested) {
                    runtime.callAttr("stop_bot")
                    return@Thread
                }
                success = true
                handler.post {
                    handler.removeCallbacks(statusPoll)
                    handler.post(statusPoll)
                    publishStatus("running")
                    done?.invoke(true, "running")
                }
            } catch (error: Exception) {
                errorText = error.message ?: "неизвестно"
                handler.post {
                    if (!stopRequested) {
                        val failure = "Ошибка запуска: $errorText"
                        getSystemService(NotificationManager::class.java)
                            .notify(NOTIFICATION_ID, notification(failure))
                        publishStatus(failure)
                    }
                    done?.invoke(false, errorText)
                }
            } finally {
                startupInProgress = false
            }
        }, "DrawlyBotBootstrap").start()
    }

    private fun stopPythonBot(onStopped: (() -> Unit)? = null) {
        stopRequested = true
        handler.removeCallbacks(statusPoll)
        publishStatus("Остановка…")
        synchronized(this) {
            if (stopInProgress) {
                if (onStopped != null) handler.post { onStopped.invoke() }
                return
            }
            stopInProgress = true
        }
        Thread({
            try {
                if (Python.isStarted()) {
                    Python.getInstance().getModule("drawlybot.android_runtime").callAttr("stop_bot")
                }
            } catch (_: Exception) {
            } finally {
                synchronized(this) { stopInProgress = false }
                handler.post {
                    publishStatus(if (cloudKey().isNotBlank()) "Облачный режим · бот остановлен" else "Остановлен")
                    onStopped?.invoke()
                }
            }
        }, "DrawlyBotStop").start()
    }

    private fun awaitStopPythonBot(): Pair<Boolean, String> {
        val latch = CountDownLatch(1)
        stopPythonBot { latch.countDown() }
        val completed = latch.await(12, TimeUnit.SECONDS)
        return Pair(completed, if (completed) "stopped" else "stop_timeout")
    }

    private fun awaitStartPythonBot(): Pair<Boolean, String> {
        val latch = CountDownLatch(1)
        var result = Pair(false, "start_timeout")
        startPythonBot { ok, message -> result = Pair(ok, message); latch.countDown() }
        latch.await(25, TimeUnit.SECONDS)
        return result
    }

    private fun requestCloudCommand(key: String, command: String) {
        Thread({
            try {
                val response = CloudControlClient(key).call(
                    "request",
                    JSONObject()
                        .put("command", command)
                        .put("device_id", deviceId())
                        .put("device_name", Build.MODEL ?: "Android")
                        .put("requested_by", deviceId())
                )
                if (!response.optBoolean("ok", false)) {
                    throw IllegalStateException("Сервер не подтвердил команду")
                }
                val generation = response.optLong("generation", -1L)
                publishStatus("Команда $command принята облаком · операция #$generation")
            } catch (error: Exception) {
                publishStatus("Ошибка облачной команды: ${error.message ?: "сеть недоступна"}")
            }
        }, "DrawlyBotCloudRequest").start()
    }

    private fun startCloudControl(key: String) {
        if (key.isBlank()) {
            publishStatus("Не задан ключ облачной синхронизации")
            return
        }
        synchronized(this) {
            if (cloudThread?.isAlive == true) return
            cloudStop.set(false)
            cloudThread = Thread({
                val client = CloudControlClient(key)
                val id = deviceId()
                var consecutiveFailures = 0
                var lastSnapshotSync = 0L
                var wasLeader = false
                val runtime = try {
                    if (!Python.isStarted()) Python.start(AndroidPlatform(this))
                    val databaseFile = getDatabasePath("drawlybot.sqlite3")
                    databaseFile.parentFile?.mkdirs()
                    Python.getInstance().getModule("drawlybot.android_runtime").also {
                        it.callAttr("configure_database_path", databaseFile.absolutePath)
                    }
                } catch (error: Exception) {
                    publishStatus("Не удалось подготовить облачную базу: ${error.message}")
                    null
                }
                while (!cloudStop.get()) {
                    try {
                        val state = if (Python.isStarted()) {
                            try { Python.getInstance().getModule("drawlybot.android_runtime").callAttr("runtime_status").toString() }
                            catch (_: Exception) { "error" }
                        } else "stopped"
                        client.call("heartbeat", JSONObject()
                            .put("device_id", id)
                            .put("device_name", Build.MODEL ?: "Android")
                            .put("platform", "android")
                            .put("app_version", "0.4.3")
                            .put("bot_state", if (state == "running") "running" else if (state.startsWith("error")) "error" else "stopped"))
                        val claim = client.call("claim", JSONObject().put("device_id", id).put("lease_seconds", 30))
                        cloudLeader = claim.optBoolean("claimed", false)
                        if (!cloudLeader && state == "running") {
                            // A device without the lease must never keep polling Telegram.
                            awaitStopPythonBot()
                        }
                        val now = System.currentTimeMillis()
                        if (runtime != null && cloudLeader && !wasLeader) {
                            // Restore the last cloud snapshot before accepting commands on a new leader.
                            val cloudSnapshot = client.call("get_snapshot", JSONObject().put("device_id", id))
                            runtime.callAttr("app_import_cloud_snapshot_json", cloudSnapshot.toString())
                            lastSnapshotSync = now
                        }
                        if (runtime != null && cloudLeader && now - lastSnapshotSync >= 30_000L) {
                            val localSnapshot = JSONObject(
                                runtime.callAttr("app_export_cloud_snapshot_json").toString()
                            ).put("device_id", id)
                            client.call("sync_snapshot", localSnapshot)
                            lastSnapshotSync = now
                        } else if (runtime != null && !cloudLeader && now - lastSnapshotSync >= 30_000L) {
                            val cloudSnapshot = client.call("get_snapshot", JSONObject().put("device_id", id))
                            runtime.callAttr("app_import_cloud_snapshot_json", cloudSnapshot.toString())
                            lastSnapshotSync = now
                        }
                        wasLeader = cloudLeader
                        val cloudStatus = client.call("status", JSONObject().put("device_id", id))
                        val control = cloudStatus.optJSONObject("control")
                        val desired = control?.optString("desired_state", "stopped") ?: "stopped"
                        if (!cloudLeader) {
                            val remoteLabel = if (desired == "running") {
                                "Бот работает на другом устройстве"
                            } else {
                                "Облачный режим · бот остановлен"
                            }
                            val currentStats = if (runtime != null) {
                                try { runtime.callAttr("runtime_stats_json").toString() } catch (_: Exception) { null }
                            } else null
                            publishStatus(remoteLabel, currentStats)
                        }
                        if (cloudLeader) {
                            val response = client.call("poll", JSONObject().put("device_id", id))
                            val command = response.optJSONObject("command")
                            if (command != null) {
                                val commandId = command.optString("command_id")
                                val action = command.optString("command")
                                val outcome = when (action) {
                                    "start" -> awaitStartPythonBot()
                                    "stop" -> awaitStopPythonBot()
                                    "restart" -> {
                                        awaitStopPythonBot()
                                        awaitStartPythonBot()
                                    }
                                    else -> Pair(false, "unsupported_command")
                                }
                                client.call("complete", JSONObject()
                                    .put("device_id", id)
                                    .put("command_id", commandId)
                                    .put("success", outcome.first)
                                    .put("result", JSONObject().put("message", outcome.second)))
                                publishStatus(if (outcome.first) "Облачная команда выполнена: $action" else "Ошибка команды $action: ${outcome.second}")
                            } else if (desired == "running") {
                                // Recover the bot if the lease/network was lost after a prior start command.
                                val actualState = try {
                                    if (Python.isStarted()) Python.getInstance()
                                        .getModule("drawlybot.android_runtime")
                                        .callAttr("runtime_status").toString()
                                    else "stopped"
                                } catch (_: Exception) { "stopped" }
                                if (actualState != "running") {
                                    val recovered = awaitStartPythonBot()
                                    publishStatus(if (recovered.first) "Бот восстановлен после потери связи" else "Не удалось восстановить бота: ${recovered.second}")
                                }
                            }
                        }
                        consecutiveFailures = 0
                    } catch (error: Exception) {
                        val detail = error.message ?: "нет сети"
                        // HTTP 400 can be a recoverable RPC/input error; only explicit auth failures
                        // should disable cloud sync and be presented as an invalid key.
                        val unauthorized = detail.contains("unauthorized", ignoreCase = true) ||
                            detail.contains("Cloud API 401", ignoreCase = true) ||
                            detail.contains("Cloud API 403", ignoreCase = true)
                        if (unauthorized) {
                            // Invalid/missing cloud authorization disables sync only; keep the local bot running.
                            cloudLeader = false
                            cloudStop.set(true)
                            publishStatus("Облако недоступно (проверь ключ и SQL-настройку). Бот продолжает работать локально.")
                            break
                        }
                        consecutiveFailures += 1
                        publishStatus("Облако: ошибка связи ($detail)")
                        // Keep the local bot alive during temporary cloud outages. When the connection
                        // returns, the lease claim decides whether this device may continue polling.
                        if (consecutiveFailures >= 3) {
                            val hadLease = cloudLeader || wasLeader
                            cloudLeader = false
                            if (hadLease) {
                                // Stop polling before the server lease can expire; otherwise a second phone
                                // could acquire the lease while this phone continues getUpdates offline.
                                val stopped = awaitStopPythonBot()
                                wasLeader = false
                                publishStatus("Потеряна связь с облаком · локальный поллер остановлен для защиты от дублей (${stopped.second})")
                            } else {
                                publishStatus("Облако временно недоступно · ожидаем восстановления связи")
                            }
                        }
                    }
                    try { Thread.sleep(5000) } catch (_: InterruptedException) { break }
                }
                // Publish the final observed bot state before releasing the lease.
                // This prevents a freshly stopped device from looking like an active poller.
                try {
                    val finalState = try {
                        if (Python.isStarted()) Python.getInstance().getModule("drawlybot.android_runtime")
                            .callAttr("runtime_status").toString()
                        else "stopped"
                    } catch (_: Exception) { "stopped" }
                    client.call("heartbeat", JSONObject()
                        .put("device_id", id)
                        .put("device_name", Build.MODEL ?: "Android")
                        .put("platform", "android")
                        .put("app_version", "0.4.4")
                        .put("bot_state", if (finalState == "running") "running" else "stopped"))
                    client.call("release", JSONObject().put("device_id", id))
                } catch (_: Exception) { }
                cloudLeader = false
            }, "DrawlyBotCloudControl").also { it.isDaemon = true; it.start() }
        }
    }

    private fun publishStatus(status: String, stats: String? = null) {
        DrawlyLogStore.append(this, status)
        val state = getSharedPreferences("drawlybot_state", MODE_PRIVATE)
        val snapshot = stats ?: state.getString("stats", "{}").orEmpty()
        state.edit().putString("status", status).putString("stats", snapshot).apply()
        sendBroadcast(
            Intent(ACTION_STATUS).setPackage(packageName)
                .putExtra("status", status)
                .putExtra("stats", snapshot)
        )
    }

    private fun notification(message: String): Notification =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("DrawlyBot")
            .setContentText(message)
            .setOngoing(true)
            .build()

    override fun onDestroy() {
        handler.removeCallbacks(statusPoll)
        cloudStop.set(true)
        // The restore action has already stopped Python and released the lease.
        // Do not launch a second asynchronous stop that could overwrite its completion status.
        if (!preparingRestore) stopPythonBot()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
