package studio.minereal.drawlybot.logviewer

import android.app.Activity
import android.os.Bundle
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri

class LogViewerActivity : Activity() {
    private lateinit var output: TextView
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 28, 24, 24)
            setBackgroundColor(Color.rgb(17, 16, 27))
        }
        val title = TextView(this).apply {
            text = "DrawlyBot · Журнал"
            textSize = 25f
            setTextColor(Color.WHITE)
            typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)
        }
        val refresh = Button(this).apply { text = "Обновить журнал"; setOnClickListener { loadLogs() } }
        output = TextView(this).apply {
            textSize = 12f
            typeface = Typeface.MONOSPACE
            setTextColor(Color.rgb(225, 218, 245))
            setPadding(12, 12, 12, 12)
            text = "Загружаю журнал…"
        }
        val scroll = ScrollView(this).apply { addView(output) }
        root.addView(title)
        root.addView(refresh)
        root.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        setContentView(root)
        loadLogs()
    }

    private fun loadLogs() {
        try {
            val uri = Uri.parse("content://studio.minereal.drawlybot.logs/diagnostics")
            val logs = contentResolver.openInputStream(uri)?.bufferedReader()?.use { it.readText() }
            output.text = logs?.ifBlank { "Пока нет записей. Запусти основное приложение и повтори." }
                ?: "Основное приложение не найдено или не установлено. Установи DrawlyBot с тем же сертификатом подписи."
        } catch (e: Exception) {
            output.text = "Не удалось получить журнал: ${e.message}\n\nПроверь, что основное приложение установлено и версия подписана тем же сертификатом."
        }
    }

    override fun onResume() { super.onResume(); if (::output.isInitialized) loadLogs() }
}
