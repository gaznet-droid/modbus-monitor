package app.modpi.energy

import org.json.JSONObject

/** The reply from /api/widget/week: seven daily house totals, today last. An unknown day is null, never a guess. */
data class Week(val ts: Long, val totalKwh: Double, val daysCounted: Int, val days: List<Day>) {
    data class Day(val date: String, val kwh: Double?) {
        /** "2026-12-21" as "21/12". */
        val label: String get() = date.split("-").let { if (it.size == 3) "${it[2]}/${it[1]}" else date }
    }

    companion object {
        fun parse(json: String): Week {
            val o = JSONObject(json)
            val list = o.getJSONArray("days")
            val days = (0 until list.length()).map { i ->
                val d = list.getJSONObject(i)
                val v = if (d.isNull("kwh")) null else d.getDouble("kwh")
                Day(d.getString("date"), v?.takeIf { it.isFinite() && it >= 0 })
            }
            return Week(o.getLong("ts"), o.getDouble("totalKwh"), o.getInt("daysCounted"), days)
        }
    }
}
