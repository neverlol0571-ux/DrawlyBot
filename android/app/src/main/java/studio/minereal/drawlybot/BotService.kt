package studio.minereal.drawlybot

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder
import android.os.Handler
import android.os.Looper
import java.util.concurrent.atomic.AtomicBoolean
import androidx.core.app.NotificationCompat
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class BotService : Service() {
    companion object {
        const val ACTION_START = "studio.minereal.drawlybot.START"
        const val ACTION_STOP = "studio.minereal.drawlybot.STOP"
        const val ACTION_STATUS = "studio.minereal.drawlybot.STATUS"
        const val PREFS = "drawlybot_secure"
        private const val CHANNEL_ID = "drawlybot_runtime"
        private const val NOTIFICATION_ID = 41
    }

    override fun onCreate() {
        super.onCreate()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(CHANNEL_ID, "DrawlyBot", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopPythonBot {
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    stopSelf(startId)
                }
                return START_NOT_STICKY
            }
            else -> {
                startForeground(NOTIFICATION_ID, notification("Подключаем Telegram…"))
                startPythonBot()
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

    private val handler = Handler(Looper.getMainLooper())
    private val statusCheckInProgress = AtomicBoolean(false)
    @Volatile private var stopRequested = false
    @Volatile private var startupInProgress = false
    @Volatile private var stopInProgress = false
    private val statusPoll = object : Runnable {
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
                        state = "Python runtime не запущен"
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
                            sendBroadcast(
                                Intent(ACTION_STATUS).setPackage(packageName)
                                    .putExtra("status", failure)
                                    .putExtra("stats", runtimeStatsSnapshot())
                            )
                        } else {
                            getSystemService(NotificationManager::class.java)
                                .notify(NOTIFICATION_ID, notification("Статус: $state"))
                            sendBroadcast(
                                Intent(ACTION_STATUS).setPackage(packageName)
                                    .putExtra("status", state).putExtra("stats", stats)
                            )
                            if (state.startsWith("error:") || state == "stopped") {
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

    private fun startPythonBot() {
        synchronized(this) {
            if (startupInProgress) return
            startupInProgress = true
            stopRequested = false
        }
        Thread({
            try {
                val prefs = securePrefs()
                val token = prefs.getString("bot_token", "").orEmpty()
                val developerId = prefs.getString("developer_id", "").orEmpty()
                val clientId = prefs.getString("client_id", "").orEmpty()
                val username = prefs.getString("client_username", "").orEmpty()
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
                    username, channel, databaseFile.absolutePath
                )
                if (stopRequested) {
                    runtime.callAttr("stop_bot")
                    return@Thread
                }
                handler.post {
                    handler.removeCallbacks(statusPoll)
                    handler.post(statusPoll)
                }
            } catch (error: Exception) {
                val message = error.message ?: "неизвестно"
                handler.post {
                    getSystemService(NotificationManager::class.java)
                        .notify(NOTIFICATION_ID, notification("Ошибка запуска: $message"))
                    sendBroadcast(
                        Intent(ACTION_STATUS).setPackage(packageName)
                            .putExtra("status", "Ошибка запуска: $message")
                            .putExtra("stats", runtimeStatsSnapshot())
                    )
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    stopSelf()
                }
            } finally {
                startupInProgress = false
            }
        }, "DrawlyBotBootstrap").start()
    }

    private fun stopPythonBot(onStopped: (() -> Unit)? = null) {
        stopRequested = true
        handler.removeCallbacks(statusPoll)
        sendBroadcast(Intent(ACTION_STATUS).setPackage(packageName)
            .putExtra("status", "Остановка…").putExtra("stats", runtimeStatsSnapshot()))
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
                    sendBroadcast(Intent(ACTION_STATUS).setPackage(packageName)
                        .putExtra("status", "Остановлен").putExtra("stats", runtimeStatsSnapshot()))
                    onStopped?.invoke()
                }
            }
        }, "DrawlyBotStop").start()
    }

    private fun runtimeStatsSnapshot(): String {
        return try {
            if (Python.isStarted()) {
                Python.getInstance().getModule("drawlybot.android_runtime")
                    .callAttr("runtime_stats_json").toString()
            } else "{}"
        } catch (_: Exception) {
            "{}"
        }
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
        stopPythonBot()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
