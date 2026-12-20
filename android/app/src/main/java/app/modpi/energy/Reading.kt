package app.modpi.energy

import org.json.JSONObject

/** One reading from /api/widget. A missing or null figure stays null and shows as a dash, never a guess. */
data class Reading(
    val ts: Long?,
    val solarW: Double?,
    val chargingW: Double?,
    val gridW: Double?,
    val loadW: Double?,
    val batteryV: Double?,
    val batteryPct: Double?,
    val genKwh: Double?,
    val impKwh: Double?,
    val expKwh: Double?,
) {
    companion object {
        fun parse(json: String): Reading {
            val o = JSONObject(json)
            fun num(src: JSONObject, key: String): Double? {
                if (!src.has(key) || src.isNull(key)) return null
                val v = src.optDouble(key)
                return if (v.isNaN() || v.isInfinite()) null else v
            }
            val today = o.optJSONObject("todayKwh") ?: JSONObject()
            return Reading(
                ts = num(o, "ts")?.toLong(),
                solarW = num(o, "solarW"),
                chargingW = num(o, "chargingW"),
                gridW = num(o, "gridW"),
                loadW = num(o, "loadW"),
                batteryV = num(o, "batteryV"),
                batteryPct = num(o, "batteryPct"),
                genKwh = num(today, "generated"),
                impKwh = num(today, "imported"),
                expKwh = num(today, "exported"),
            )
        }
    }
}
