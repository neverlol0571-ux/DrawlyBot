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
import androidx.core.app.NotificationCompat
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class BotService : Service() {
    companion object {
        const val ACTION_START = "studio.minereal.drawlybot.START"
        const val ACTION_STOP = "studio.minereal.drawlybot.STOP"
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
                stopPythonBot()
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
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
    private val statusPoll = object : Runnable {
        override fun run() {
            if (!Python.isStarted()) return
            try {
                val state = Python.getInstance().getModule("drawlybot.android_runtime")
                    .callAttr("runtime_status").toString()
                getSystemService(NotificationManager::class.java)
                    .notify(NOTIFICATION_ID, notification("Статус: $state"))
                if (state.startsWith("error:") || state == "stopped") {
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    stopSelf()
                    return
                }
            } catch (error: Exception) {
                getSystemService(NotificationManager::class.java)
                    .notify(NOTIFICATION_ID, notification("Ошибка статуса: " + (error.message ?: "неизвестно")))
            }
            handler.postDelayed(this, 5000)
        }
    }

    private fun startPythonBot() {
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
            if (!Python.isStarted()) Python.start(AndroidPlatform(this))
            val databaseFile = getDatabasePath("drawlybot.sqlite3")
            databaseFile.parentFile?.mkdirs()
            Python.getInstance().getModule("drawlybot.android_runtime").callAttr(
                "start_bot", token, developerId.toInt(), clientId.toInt(),
                username, channel, databaseFile.absolutePath
            )
            handler.removeCallbacks(statusPoll)
            handler.post(statusPoll)
        } catch (error: Exception) {
            getSystemService(NotificationManager::class.java)
                .notify(NOTIFICATION_ID, notification("Ошибка запуска: " + (error.message ?: "неизвестно")))
            stopSelf()
        }
    }

    private fun stopPythonBot() {
        handler.removeCallbacks(statusPoll)
        try {
            if (Python.isStarted()) {
                Python.getInstance().getModule("drawlybot.android_runtime").callAttr("stop_bot")
            }
        } catch (_: Exception) { }
    }

    private fun notification(message: String): Notification =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("DrawlyBot")
            .setContentText(message)
            .setOngoing(true)
            .build()

    override fun onDestroy() {
        stopPythonBot()
        super.onDestroy()
    }

    override fun onDestroy() {
        handler.removeCallbacks(statusPoll)
        stopPythonBot()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
