package app.modpi.energy

import android.app.Activity
import android.graphics.Color
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Set-up screen: paste the widget address once, test it, see a preview, then add the widget from the Home Screen. */
class MainActivity : Activity() {
    private lateinit var address: EditText
    private lateinit var status: TextView
    private lateinit var preview: FrameLayout

    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    private fun text(s: String, size: Float, color: Int = Color.parseColor("#E8E8EC")) = TextView(this).apply {
        text = s
        textSize = size
        setTextColor(color)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(20), dp(20), dp(28))
        }
        column.addView(text("Paste the widget address from ModPi once. It is kept on this phone only.", 14f, Color.parseColor("#9A9AA2")).apply {
            setPadding(0, dp(6), 0, dp(14))
        })

        address = EditText(this).apply {
            setText(Store.url(this@MainActivity))
            hint = "https://…"
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            setSingleLine(true)
            setTextColor(Color.WHITE)
            setHintTextColor(Color.parseColor("#6A6A72"))
        }
        column.addView(address)

        val save = Button(this).apply {
            text = "Save and test"
            setOnClickListener { saveAndTest() }
        }
        column.addView(save, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            topMargin = dp(10)
        })

        status = text("", 14f, Color.parseColor("#F2B13C")).apply { setPadding(0, dp(10), 0, dp(10)) }
        column.addView(status)

        preview = FrameLayout(this)
        column.addView(preview, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(150)))

        column.addView(
            text(
                "To add it: touch and hold an empty space on the Home Screen, tap Widgets, find ModPi Energy and drag a widget onto the screen: the live figures, or the last 7 days in either of two layouts. " +
                    "Tap a widget to refresh it. It also refreshes by itself about every 15 to 30 minutes, which is as often as Android allows.",
                14f, Color.parseColor("#9A9AA2"),
            ).apply { setPadding(0, dp(18), 0, 0) },
        )

        val scroll = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#101013"))
            addView(column)
        }
        setContentView(scroll)
        showPreview(Store.lastJson(this)?.let { runCatching { Reading.parse(it) }.getOrNull() }, null)
    }

    private fun showPreview(reading: Reading?, note: String?) {
        preview.removeAllViews()
        val v = Render.views(this, reading, note).apply(this, preview)
        preview.addView(v, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT, Gravity.CENTER))
    }

    private fun saveAndTest() {
        val clean = Store.normalise(address.text.toString())
        if (clean == null) {
            status.text = "That does not look like an https address."
            return
        }
        Store.setUrl(this, clean)
        address.setText(clean)
        status.text = "Testing…"
        Thread {
            val result = Store.fetch(applicationContext)
            runOnUiThread {
                when (result) {
                    is Store.Result.Ok -> {
                        status.text = "Working. The widget will use this."
                        showPreview(result.reading, null)
                        ModPiWidget.refresh(applicationContext, null)
                        WeekWidget.refresh(applicationContext, null)
                    }
                    is Store.Result.Failed -> status.text = "Could not read it: ${result.why}."
                }
            }
        }.start()
    }
}
