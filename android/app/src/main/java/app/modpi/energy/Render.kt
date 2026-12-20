package app.modpi.energy

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews
import java.util.Locale
import kotlin.math.max
import kotlin.math.roundToInt

/** Draws a reading into the widget layout. Used by the widget and by the preview in the app. */
object Render {
    private const val DASH = "–"

    private fun watts(v: Double?) = if (v == null) DASH else String.format(Locale.UK, "%,d", v.roundToInt())
    private fun kwh(v: Double?) = if (v == null) "$DASH kWh" else String.format(Locale.UK, "%.1f kWh", v)

    private fun ago(ts: Long?, now: Long): String? {
        if (ts == null) return null
        val mins = ((now - ts) / 60000).toInt()
        return when {
            mins < 5 -> null
            mins < 120 -> "$mins min ago"
            else -> "${mins / 60} h ago"
        }
    }

    fun views(c: Context, reading: Reading?, note: String?, now: Long = System.currentTimeMillis()): RemoteViews {
        val v = RemoteViews(c.packageName, R.layout.widget_modpi)
        val suffix = note ?: ago(reading?.ts, now)
        v.setTextViewText(R.id.label, if (suffix == null) "Solar now" else "Solar now · $suffix")
        v.setTextViewText(R.id.solar, watts(reading?.solarW))
        v.setTextViewText(R.id.charging, "Charging ${watts(reading?.chargingW)} W")
        v.setTextViewText(R.id.importW, reading?.gridW?.let { "${watts(max(it, 0.0))} W" } ?: DASH)
        v.setTextViewText(R.id.house, reading?.loadW?.let { "${watts(it)} W" } ?: DASH)
        v.setTextViewText(R.id.batteryV, reading?.batteryV?.let { String.format(Locale.UK, "%.2f V", it) } ?: DASH)
        val pct = reading?.batteryPct?.roundToInt()
        v.setProgressBar(R.id.bar, 100, pct ?: 0, false)
        v.setTextViewText(R.id.pct, if (pct == null) DASH else "$pct%")
        v.setTextViewText(R.id.genKwh, kwh(reading?.genKwh))
        v.setTextViewText(R.id.impKwh, kwh(reading?.impKwh))
        v.setTextViewText(R.id.expKwh, kwh(reading?.expKwh))
        val refresh = Intent(c, ModPiWidget::class.java).setAction(ModPiWidget.ACTION_REFRESH)
        v.setOnClickPendingIntent(
            R.id.root,
            PendingIntent.getBroadcast(c, 0, refresh, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT),
        )
        return v
    }
}
