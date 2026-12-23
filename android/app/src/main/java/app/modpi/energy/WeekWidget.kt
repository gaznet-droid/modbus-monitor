package app.modpi.energy

import android.app.AlarmManager
import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock

/**
 * The "last 7 days" widget. Refreshes on a tap and about every half hour, as the daily totals move slowly.
 * Its two layouts share one fetch and one alarm, both sent to this class.
 */
open class WeekWidget : AppWidgetProvider() {

    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        schedule(context)
        refresh(context, goAsync())
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == ModPiWidget.ACTION_REFRESH) {
            schedule(context)
            refresh(context, goAsync())
        } else {
            super.onReceive(context, intent)
        }
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) {
        draw(context, null)
    }

    override fun onDisabled(context: Context) {
        if (placed(context).isEmpty()) alarms(context).cancel(pending(context))
    }

    companion object {
        private const val EVERY_MS = 30L * 60 * 1000

        private fun alarms(c: Context) = c.getSystemService(Context.ALARM_SERVICE) as AlarmManager

        private fun pending(c: Context): PendingIntent {
            val i = Intent(c, WeekWidget::class.java).setAction(ModPiWidget.ACTION_REFRESH)
            return PendingIntent.getBroadcast(c, 1, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }

        private fun schedule(c: Context) {
            alarms(c).setInexactRepeating(
                AlarmManager.ELAPSED_REALTIME,
                SystemClock.elapsedRealtime() + EVERY_MS,
                EVERY_MS,
                pending(c),
            )
        }

        /** Every widget on the Home Screen in either layout, with whether it is the wide one. */
        private fun placed(c: Context): List<Pair<Int, Boolean>> {
            val manager = AppWidgetManager.getInstance(c)
            return manager.getAppWidgetIds(ComponentName(c, WeekWidget::class.java)).map { it to false } +
                manager.getAppWidgetIds(ComponentName(c, WeekWideWidget::class.java)).map { it to true }
        }

        private fun draw(c: Context, note: String?) {
            val manager = AppWidgetManager.getInstance(c)
            val last = Store.lastWeekJson(c)?.let { runCatching { Week.parse(it) }.getOrNull() }
            for ((id, wide) in placed(c)) {
                // Held upright, a widget is its minimum width by its maximum height.
                val size = manager.getAppWidgetOptions(id)
                val w = size.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH).takeIf { it > 0 } ?: 320
                val h = size.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT).takeIf { it > 0 } ?: 130
                manager.updateAppWidget(id, if (wide) WeekRender.wideViews(c, last, note, w, h) else WeekRender.views(c, last, note, w, h))
            }
        }

        /** Fetches in the background and redraws every week widget. On a failure the last figures stay, marked. */
        fun refresh(c: Context, pending: BroadcastReceiver.PendingResult?) {
            val app = c.applicationContext
            Thread {
                try {
                    when (val r = Store.fetchWeek(app)) {
                        is Store.Result.Ok -> draw(app, null)
                        is Store.Result.Failed -> draw(app, if (Store.lastWeekJson(app) == null) r.why else "offline")
                    }
                } finally {
                    pending?.finish()
                }
            }.start()
        }
    }
}

/** The same figures in the full-width layout: the total in the title and each day's total under its date. */
class WeekWideWidget : WeekWidget()
