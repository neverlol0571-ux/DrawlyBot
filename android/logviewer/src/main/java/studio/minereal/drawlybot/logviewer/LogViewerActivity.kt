package studio.minereal.drawlybot.logviewer

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import android.text.Editable
import android.text.TextWatcher
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Handler
import android.os.Looper
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

class LogViewerActivity : Activity() {
    private lateinit var output: TextView
    private lateinit var search: EditText
    private lateinit var resultCount: TextView
    private var allLogs: String = ""
    private lateinit var refresh: Button
    private lateinit var copyAll: Button
    private lateinit var shareLogs: Button
    private lateinit var saveLogs: Button
    private lateinit var logScroll: ScrollView
    private val logExecutor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val loadGeneration = AtomicInteger(0)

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

        search = EditText(this).apply {
            hint = "Поиск по журналу"
            setSingleLine(true)
            textSize = 14f
            setTextColor(Color.WHITE)
            setHintTextColor(Color.rgb(160, 151, 178))
            setPadding(dp(14), 0, dp(14), 0)
            background = panel(Color.rgb(34, 28, 49), dp(13).toFloat(), Color.rgb(78, 64, 105))
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = applyFilter()
                override fun afterTextChanged(s: Editable?) = Unit
            })
        }

        resultCount = TextView(this).apply {
            text = "Записей: —"
            textSize = 11f
            setTextColor(Color.rgb(185, 174, 207))
            setPadding(dp(3), dp(2), dp(3), dp(8))
        }

        copyAll = actionButton("Копировать всё", "copy")
        shareLogs = actionButton("Поделиться", "share")
        saveLogs = actionButton("Сохранить TXT", "save")
        val actions = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(copyAll, LinearLayout.LayoutParams(0, dp(46), 1f).apply { marginEnd = dp(4) })
            addView(shareLogs, LinearLayout.LayoutParams(0, dp(46), 1f).apply { marginHorizontalCompat(dp(4)) })
            addView(saveLogs, LinearLayout.LayoutParams(0, dp(46), 1f).apply { marginStart = dp(4) })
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
        logScroll = ScrollView(this).apply {
            isFillViewport = true
            clipToPadding = false
            setPadding(0, dp(12), 0, 0)
            addView(output)
        }
        val logCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = panel(Color.rgb(27, 23, 42), dp(19).toFloat(), Color.rgb(67, 55, 91))
            setPadding(dp(1), dp(1), dp(1), dp(1))
            addView(logScroll, LinearLayout.LayoutParams(-1, 0, 1f))
        }
        root.addView(header)
        root.addView(search, LinearLayout.LayoutParams(-1, dp(48)).apply { bottomMargin = dp(5) })
        root.addView(resultCount, LinearLayout.LayoutParams(-1, -2))
        root.addView(refresh, LinearLayout.LayoutParams(-1, dp(50)).apply { bottomMargin = dp(10) })
        root.addView(actions, LinearLayout.LayoutParams(-1, dp(46)).apply { bottomMargin = dp(4) })
        root.addView(logCard, LinearLayout.LayoutParams(-1, 0, 1f))
        setContentView(root)
        search.setText(savedInstanceState?.getString(STATE_SEARCH).orEmpty())
        logScroll.post { logScroll.scrollTo(0, savedInstanceState?.getInt(STATE_SCROLL_Y) ?: 0) }
        loadLogs()
    }

    private fun LinearLayout.LayoutParams.marginHorizontalCompat(value: Int) {
        marginStart = value
        marginEnd = value
    }

    private fun actionButton(label: String, action: String) = Button(this).apply {
        text = label
        isAllCaps = false
        textSize = 11f
        setTextColor(Color.WHITE)
        background = panel(Color.rgb(53, 42, 75), dp(13).toFloat(), Color.rgb(103, 82, 139))
        setOnClickListener {
            when (action) {
                "copy" -> copyLogs()
                "share" -> shareLogs()
                "save" -> saveLogsToFile()
            }
        }
    }

    private fun safeLogs(): String {
        var safe = allLogs
        safe = safe.replace(
        Regex("(?i)([\\\"']?(?:bot[_ -]?token|cloud[_ -]?control[_ -]?key|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|authorization|password|secret)[\\\"']?\\s*[:=]\\s*)(\\\"[^\\\"]*\\\"|'[^']*'|[^\\s,;&}]+)"),
            "$1=[СКРЫТО]"
        )
        safe = safe.replace(Regex("(?i)bearer\\s+[A-Za-z0-9._~+/-]+=*"), "Bearer [СКРЫТО]")
        safe = safe.replace(Regex("\\b[0-9]{6,12}:[A-Za-z0-9_-]{20,}\\b"), "[TELEGRAM_TOKEN СКРЫТ]")
        safe = safe.replace(Regex("(?i)([?&](?:bot[_-]?token|cloud[_-]?control[_-]?key|api[_-]?key|access[_-]?token|refresh[_-]?token|token|key|secret|password|auth)=)[^&\\s]+"), "$1[СКРЫТО]")
        return safe.ifBlank { "Журнал пуст." }
    }
    private fun copyLogs() {
        val clipboard = getSystemService(CLIPBOARD_SERVICE) as ClipboardManager
        clipboard.setPrimaryClip(ClipData.newPlainText("DrawlyBot logs", safeLogs()))
        Toast.makeText(this, "Журнал скопирован (секреты скрыты)", Toast.LENGTH_SHORT).show()
    }

    private fun shareLogs() {
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = "text/plain"
            putExtra(Intent.EXTRA_SUBJECT, "DrawlyBot — журнал диагностики")
            putExtra(Intent.EXTRA_TEXT, safeLogs())
        }
        startActivity(Intent.createChooser(intent, "Поделиться журналом"))
    }

    private fun saveLogsToFile() {
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "text/plain"
            putExtra(Intent.EXTRA_TITLE, "drawlybot-diagnostics.txt")
        }
        startActivityForResult(intent, REQUEST_SAVE_LOGS)
    }

    @Deprecated("Deprecated in Android, retained for compatibility with the current Activity implementation")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQUEST_SAVE_LOGS || resultCode != RESULT_OK) return
        val uri: Uri = data?.data ?: return
        try {
            contentResolver.openOutputStream(uri)?.bufferedWriter()?.use { it.write(safeLogs()) }
                ?: throw IllegalStateException("Не удалось открыть выбранный файл")
            Toast.makeText(this, "Журнал сохранён", Toast.LENGTH_SHORT).show()
        } catch (e: Exception) {
            Toast.makeText(this, "Ошибка сохранения: ${e.message}", Toast.LENGTH_LONG).show()
        }
    }

    private fun loadLogs() {
        val generation = loadGeneration.incrementAndGet()
        refresh.isEnabled = false
        refresh.text = "Загружаю…"
        logExecutor.execute {
            val result = try {
                val uri = Uri.parse("content://studio.minereal.drawlybot.logs/diagnostics")
                val logs = contentResolver.openInputStream(uri)?.bufferedReader()?.use { reader ->
                    buildString {
                        val buffer = CharArray(8_192)
                        while (true) {
                            val count = reader.read(buffer)
                            if (count < 0) break
                            require(length + count <= MAX_LOG_CHARS) { "Журнал слишком большой для безопасной загрузки. Сохрани его из основного приложения или очисти старые записи." }
                            append(buffer, 0, count)
                        }
                    }
                }
                logs?.ifBlank { "Пока нет записей. Запусти основное приложение и повтори." }
                    ?: "Основное приложение не найдено или версия не установлена. Установи DrawlyBot с тем же сертификатом подписи."
            } catch (e: Exception) {
                "Не удалось получить журнал: ${e.message}\\n\\nПроверь, что основное приложение установлено и версия подписана тем же сертификатом."
            }
            mainHandler.post {
                if (generation != loadGeneration.get() || isFinishing || isDestroyed) return@post
                allLogs = result
                applyFilter()
                refresh.isEnabled = true
                refresh.text = "↻   Обновить журнал"
            }
        }
    }

    override fun onDestroy() {
        loadGeneration.incrementAndGet()
        logExecutor.shutdownNow()
        super.onDestroy()
    }


    private fun applyFilter() {
        if (!::output.isInitialized) return
        val query = if (::search.isInitialized) search.text.toString().trim() else ""
        // Never render raw diagnostics: redact before filtering and displaying.
        val lines = safeLogs().lineSequence().toList()
        val matches = if (query.isBlank()) lines else lines.filter { it.contains(query, ignoreCase = true) }
        if (::resultCount.isInitialized) {
            val total = lines.size
            resultCount.text = if (query.isBlank()) {
                "Строк: $total  •  отображается весь журнал"
            } else {
                "Найдено: ${matches.size} из $total строк"
            }
        }
        output.text = when {
            query.isBlank() -> lines.joinToString("\n")
            matches.isEmpty() -> "Совпадений не найдено."
            else -> matches.joinToString("\n")
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString(STATE_SEARCH, if (::search.isInitialized) search.text.toString() else "")
        outState.putInt(STATE_SCROLL_Y, if (::logScroll.isInitialized) logScroll.scrollY else 0)
        super.onSaveInstanceState(outState)
    }

    override fun onResume() { super.onResume(); if (::output.isInitialized) loadLogs() }

    companion object {
        private const val REQUEST_SAVE_LOGS = 4107
        private const val STATE_SEARCH = "log_search"
        private const val STATE_SCROLL_Y = "log_scroll_y"
        private const val MAX_LOG_CHARS = 8 * 1024 * 1024
    }
}
