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

/** Draws the last 7 days into the two week widgets: views() has the total on the left, wideViews() in the title. */
object WeekRender {
    private const val DASH = "–"
    private const val PADDING_DP = 16
    private const val LEFT_DP = 112      // the total's column in widget_week.xml
    private const val HEADER_DP = 34     // the title row and the gap under it
    private const val WIDE_PADDING_DP = 14
    private const val WIDE_HEADER_DP = 36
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
            showChart(v, c, week, widthDp - 2 * PADDING_DP - LEFT_DP, heightDp - 2 * PADDING_DP - HEADER_DP, false)
        }
        refreshOnTap(v, c)
        return v
    }

    /** The full-width layout: the total in the title, wide bars, and each day's kWh under its date. */
    fun wideViews(c: Context, week: Week?, note: String?, widthDp: Int, heightDp: Int, now: Long = System.currentTimeMillis()): RemoteViews {
        val v = RemoteViews(c.packageName, R.layout.widget_week_wide)
        val days = if (week != null && week.daysCounted < week.days.size) "${week.daysCounted} of ${week.days.size}" else "7"
        val total = week?.let { String.format(Locale.UK, "%.2f kWh", it.totalKwh) } ?: DASH
        v.setTextViewText(R.id.weekTitle, "$days Days Consumption: $total")
        val state = note ?: week?.let { ago(it.ts, now) }
        v.setTextViewText(R.id.weekState, state ?: "")
        v.setViewVisibility(R.id.weekState, if (state != null) android.view.View.VISIBLE else android.view.View.GONE)
        if (week != null) {
            showChart(v, c, week, widthDp - 2 * WIDE_PADDING_DP, heightDp - 2 * WIDE_PADDING_DP - WIDE_HEADER_DP, true)
        }
        refreshOnTap(v, c)
        return v
    }

    private fun showChart(v: RemoteViews, c: Context, week: Week, wDp: Int, hDp: Int, wide: Boolean) {
        v.setImageViewBitmap(R.id.weekChart, chart(c, week.days, max(wDp, 90), max(hDp, 40), wide))
        v.setContentDescription(R.id.weekChart, week.days.joinToString(", ") { d ->
            "${d.label} " + (d.kwh?.let { String.format(Locale.UK, "%.2f kWh", it) } ?: "not known")
        })
    }

    private fun refreshOnTap(v: RemoteViews, c: Context) {
        val refresh = Intent(c, WeekWidget::class.java).setAction(ModPiWidget.ACTION_REFRESH)
        v.setOnClickPendingIntent(
            R.id.weekRoot,
            PendingIntent.getBroadcast(c, 0, refresh, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT),
        )
    }

    /** wide: wide bars, no line across the top, and the day's total in a second row under the date. */
    private fun chart(c: Context, days: List<Week.Day>, wDp: Int, hDp: Int, wide: Boolean): Bitmap {
        // Capped so that a widget stretched across a tablet stays well inside Android's limit for widget pictures.
        val density = c.resources.displayMetrics.density.coerceAtMost(3f)
        val scale = density * minOf(1f, 400f / wDp, 300f / hDp)
        val w = wDp * scale
        val h = hDp * scale
        val bitmap = Bitmap.createBitmap(w.roundToInt(), h.roundToInt(), Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        val step = w / days.size
        fun label(hex: String, size: Float, texts: List<String>) = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor(hex)
            textAlign = Paint.Align.CENTER
            textSize = size * scale
            val widest = texts.maxOf { measureText(it) }
            if (widest > step * 0.92f) textSize *= step * 0.92f / widest
        }
        val dates = label("#6B6B70", if (wide) 11f else 10f, days.map { it.label })
        val totals = days.map { d -> d.kwh?.let { String.format(Locale.UK, "%.2f", it) } ?: DASH }
        val bold = label("#17171A", 12f, totals).apply { isFakeBoldText = true }
        val totalsRow = if (wide) bold.textSize + 3 * scale else 0f
        val datesAt = h - 2 * scale - totalsRow
        val base = datesAt - dates.textSize - 3 * scale
        val top = 2 * scale
        if (!wide) {
            val guide = Paint().apply { color = Color.parseColor("#E9E9EC"); strokeWidth = scale }
            canvas.drawLine(0f, top, w, top, guide)
        }
        val bar = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#F0B24A") }
        val half = if (wide) step * 0.34f else minOf(5 * scale, step * 0.22f)
        val corner = if (wide) minOf(5 * scale, half) else half
        val peak = days.mapNotNull { it.kwh }.maxOrNull() ?: 0.0
        days.forEachIndexed { i, day ->
            val x = step * (i + 0.5f)
            val kwh = day.kwh
            if (kwh != null) {
                val tall = if (peak > 0) ((base - top) * (kwh / peak)).toFloat() else 0f
                canvas.drawRoundRect(x - half, base - max(tall, 2 * scale), x + half, base, corner, corner, bar)
            } else if (!wide) {
                canvas.drawText(DASH, x, base - 2 * scale, dates)      // an unknown day is a dash, not a zero bar
            }
            canvas.drawText(day.label, x, datesAt, dates)
            if (wide) canvas.drawText(totals[i], x, h - 2 * scale, bold)
        }
        return bitmap
    }
}
