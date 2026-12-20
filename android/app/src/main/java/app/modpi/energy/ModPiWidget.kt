package app.modpi.energy

import android.app.AlarmManager
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.app.PendingIntent
import android.os.SystemClock

class ModPiWidget : AppWidgetProvider() {

    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        schedule(context)
        refresh(context, goAsync())
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == ACTION_REFRESH) {
            schedule(context)
            refresh(context, goAsync())
        } else {
            super.onReceive(context, intent)
        }
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: android.os.Bundle) {
        draw(context, null)
    }

    override fun onDisabled(context: Context) {
        alarms(context).cancel(pending(context))
    }

    companion object {
        const val ACTION_REFRESH = "app.modpi.energy.REFRESH"
        private const val EVERY_MS = 15L * 60 * 1000

        private fun alarms(c: Context) = c.getSystemService(Context.ALARM_SERVICE) as AlarmManager

        private fun pending(c: Context): PendingIntent {
            val i = Intent(c, ModPiWidget::class.java).setAction(ACTION_REFRESH)
            return PendingIntent.getBroadcast(c, 1, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }

        /** An inexact repeating alarm: no special permission, and Android may bunch it with other work. */
        fun schedule(c: Context) {
            alarms(c).setInexactRepeating(
                AlarmManager.ELAPSED_REALTIME,
                SystemClock.elapsedRealtime() + EVERY_MS,
                EVERY_MS,
                pending(c),
            )
        }

        private fun draw(c: Context, note: String?) {
            val manager = AppWidgetManager.getInstance(c)
            val ids = manager.getAppWidgetIds(ComponentName(c, ModPiWidget::class.java))
            if (ids.isEmpty()) return
            val last = Store.lastJson(c)?.let { runCatching { Reading.parse(it) }.getOrNull() }
            val views = Render.views(c, last, note)
            for (id in ids) manager.updateAppWidget(id, views)
        }

        /** Fetches in the background and redraws every ModPi widget. On a failure the last reading stays, marked. */
        fun refresh(c: Context, pending: android.content.BroadcastReceiver.PendingResult?) {
            val app = c.applicationContext
            Thread {
                try {
                    when (val r = Store.fetch(app)) {
                        is Store.Result.Ok -> draw(app, null)
                        is Store.Result.Failed -> draw(app, if (Store.lastJson(app) == null) r.why else "offline")
                    }
                } finally {
                    pending?.finish()
                }
            }.start()
        }
    }
}
