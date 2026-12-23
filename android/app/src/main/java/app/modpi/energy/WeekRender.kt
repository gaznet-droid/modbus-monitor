package app.modpi.energy

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.widget.RemoteViews
import java.util.Locale
import kotlin.math.max
import kotlin.math.roundToInt

/** Draws the last 7 days into the week widget: the total on the left, one bar a day on the right. */
object WeekRender {
    private const val DASH = "–"
    private const val PADDING_DP = 16
    private const val LEFT_DP = 112      // the total's column in widget_week.xml
    private const val HEADER_DP = 34     // the title row and the gap under it
    private const val NOTE_MIN_DP = 140  // the least height that fits a third line under the total

    private fun ago(ts: Long, now: Long): String? {
        val mins = ((now - ts) / 60000).toInt()
        return when {
            mins < 30 -> null
            mins < 120 -> "$mins min ago"
            else -> "${mins / 60} h ago"
        }
    }

    /** widthDp and heightDp are the whole widget's size; the chart is drawn to fit what is left of it. */
    fun views(c: Context, week: Week?, note: String?, widthDp: Int, heightDp: Int, now: Long = System.currentTimeMillis()): RemoteViews {
        val v = RemoteViews(c.packageName, R.layout.widget_week)
        val suffix = note ?: week?.let { ago(it.ts, now) }
        v.setTextViewText(R.id.weekTotal, week?.let { String.format(Locale.UK, if (it.totalKwh < 100) "%.2f" else "%.1f", it.totalKwh) } ?: DASH)
        val counted = week?.takeIf { it.daysCounted < it.days.size }?.let { "${it.daysCounted} of ${it.days.size} days" }
        val roomForNote = heightDp >= NOTE_MIN_DP      // on a short widget the count goes in the label instead
        val days = if (roomForNote) null else counted
        v.setTextViewText(R.id.weekLabel, if (suffix == null) days ?: "Last 7 days" else "${days ?: "7 days"} · $suffix")
        val showNote = counted != null && roomForNote
        v.setTextViewText(R.id.weekNote, if (showNote) counted else "")
        v.setViewVisibility(R.id.weekNote, if (showNote) android.view.View.VISIBLE else android.view.View.GONE)
        if (week != null) {
            val w = max(widthDp - 2 * PADDING_DP - LEFT_DP, 90)
            val h = max(heightDp - 2 * PADDING_DP - HEADER_DP, 40)
            v.setImageViewBitmap(R.id.weekChart, chart(c, week.days, w, h))
            v.setContentDescription(R.id.weekChart, week.days.joinToString(", ") { d ->
                "${d.label} " + (d.kwh?.let { String.format(Locale.UK, "%.2f kWh", it) } ?: "not known")
            })
        }
        val refresh = Intent(c, WeekWidget::class.java).setAction(ModPiWidget.ACTION_REFRESH)
        v.setOnClickPendingIntent(
            R.id.weekRoot,
            PendingIntent.getBroadcast(c, 0, refresh, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT),
        )
        return v
    }

    private fun chart(c: Context, days: List<Week.Day>, wDp: Int, hDp: Int): Bitmap {
        // Capped so that a widget stretched across a tablet stays well inside Android's limit for widget pictures.
        val density = c.resources.displayMetrics.density.coerceAtMost(3f)
        val scale = density * minOf(1f, 400f / wDp, 300f / hDp)
        val w = wDp * scale
        val h = hDp * scale
        val bitmap = Bitmap.createBitmap(w.roundToInt(), h.roundToInt(), Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        val step = w / days.size
        val text = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#6B6B70")
            textAlign = Paint.Align.CENTER
            textSize = 10f * scale
        }
        val widest = days.maxOf { text.measureText(it.label) }
        if (widest > step * 0.92f) text.textSize *= step * 0.92f / widest
        val base = h - text.textSize - 5 * scale
        val top = 2 * scale
        val guide = Paint().apply { color = Color.parseColor("#E9E9EC"); strokeWidth = scale }
        canvas.drawLine(0f, top, w, top, guide)
        val bar = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#F0B24A") }
        val half = minOf(5 * scale, step * 0.22f)
        val peak = days.mapNotNull { it.kwh }.maxOrNull() ?: 0.0
        days.forEachIndexed { i, day ->
            val x = step * (i + 0.5f)
            val kwh = day.kwh
            if (kwh == null) {
                canvas.drawText(DASH, x, base - 2 * scale, text)      // an unknown day is a dash, not a zero bar
            } else {
                val tall = if (peak > 0) ((base - top) * (kwh / peak)).toFloat() else 0f
                canvas.drawRoundRect(x - half, base - max(tall, 2 * scale), x + half, base, half, half, bar)
            }
            canvas.drawText(day.label, x, h - 2 * scale, text)
        }
        return bitmap
    }
}
