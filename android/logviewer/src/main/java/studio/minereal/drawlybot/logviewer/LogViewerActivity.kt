package studio.minereal.drawlybot.logviewer

import android.app.Activity
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri

class LogViewerActivity : Activity() {
    private lateinit var output: TextView
    private lateinit var refresh: Button

    private fun panel(color: Int, radius: Float, stroke: Int = Color.TRANSPARENT) =
        GradientDrawable().apply {
            setColor(color)
            cornerRadius = radius
            if (stroke != Color.TRANSPARENT) setStroke(dp(1), stroke)
        }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.rgb(13, 11, 23)
        window.navigationBarColor = Color.rgb(13, 11, 23)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(24), dp(20), dp(18))
            setBackgroundColor(Color.rgb(13, 11, 23))
        }
        val eyebrow = TextView(this).apply {
            text = "MINEREAL_STUDIO  /  SYSTEM"
            textSize = 10f
            letterSpacing = .16f
            setTextColor(Color.rgb(185, 154, 255))
            typeface = Typeface.create("sans-serif", Typeface.BOLD)
        }
        val title = TextView(this).apply {
            text = "Журнал событий"
            textSize = 27f
            setTextColor(Color.WHITE)
            typeface = Typeface.create("sans-serif", Typeface.BOLD)
            setPadding(0, dp(5), 0, dp(3))
        }
        val subtitle = TextView(this).apply {
            text = "Диагностика основного приложения DrawlyBot"
            textSize = 13f
            setTextColor(Color.rgb(169, 161, 188))
        }
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 0, 0, dp(18))
            addView(eyebrow)
            addView(title)
            addView(subtitle)
        }

        refresh = Button(this).apply {
            text = "↻   Обновить журнал"
            isAllCaps = false
            textSize = 14f
            setTextColor(Color.rgb(25, 16, 36))
            background = GradientDrawable(
                GradientDrawable.Orientation.LEFT_RIGHT,
                intArrayOf(Color.rgb(196, 171, 255), Color.rgb(255, 158, 101))
            ).apply { cornerRadius = dp(15).toFloat() }
            setOnClickListener { loadLogs() }
        }

        output = TextView(this).apply {
            textSize = 12f
            typeface = Typeface.create("monospace", Typeface.NORMAL)
            setTextColor(Color.rgb(231, 224, 246))
            setTextIsSelectable(true)
            setLineSpacing(dp(3).toFloat(), 1f)
            setPadding(dp(15), dp(15), dp(15), dp(15))
            text = "Подключаем журнал…"
        }
        val scroll = ScrollView(this).apply {
            isFillViewport = true
            clipToPadding = false
            setPadding(0, dp(12), 0, 0)
            addView(output)
        }
        val logCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = panel(Color.rgb(27, 23, 42), dp(19).toFloat(), Color.rgb(67, 55, 91))
            setPadding(dp(1), dp(1), dp(1), dp(1))
            addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        }
        root.addView(header)
        root.addView(refresh, LinearLayout.LayoutParams(-1, dp(50)).apply { bottomMargin = dp(14) })
        root.addView(logCard, LinearLayout.LayoutParams(-1, 0, 1f))
        setContentView(root)
        loadLogs()
    }

    private fun loadLogs() {
        refresh.isEnabled = false
        refresh.text = "Загружаю…"
        try {
            val uri = Uri.parse("content://studio.minereal.drawlybot.logs/diagnostics")
            val logs = contentResolver.openInputStream(uri)?.bufferedReader()?.use { it.readText() }
            output.text = logs?.ifBlank { "Пока нет записей. Запусти основное приложение и повтори." }
                ?: "Основное приложение не найдено или версия не установлена. Установи DrawlyBot с тем же сертификатом подписи."
        } catch (e: Exception) {
            output.text = "Не удалось получить журнал: ${e.message}\n\nПроверь, что основное приложение установлено и версия подписана тем же сертификатом."
        } finally {
            refresh.isEnabled = true
            refresh.text = "↻   Обновить журнал"
        }
    }

    override fun onResume() { super.onResume(); if (::output.isInitialized) loadLogs() }
}
