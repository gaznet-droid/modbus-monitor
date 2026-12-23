package app.modpi.energy

import android.content.Context
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL

/** Keeps the widget address and the last good reading on the phone only. Nothing is logged. */
object Store {
    private fun prefs(c: Context) = c.getSharedPreferences("modpi", Context.MODE_PRIVATE)

    fun url(c: Context): String = prefs(c).getString("url", "") ?: ""
    fun setUrl(c: Context, value: String) = prefs(c).edit().putString("url", value).apply()
    fun lastWeekJson(c: Context): String? = prefs(c).getString("lastWeek", null)
    fun lastJson(c: Context): String? = prefs(c).getString("last", null)
    private fun keep(c: Context, key: String, value: String) = prefs(c).edit().putString(key, value).apply()

    /** Turns what was typed into the full https address, or null if it cannot be one. */
    fun normalise(input: String): String? {
        var s = input.trim()
        if (s.isEmpty()) return null
        if (!s.contains("://")) s = "https://$s"
        return try {
            val u = URI(s)
            if (u.scheme != "https" || u.host.isNullOrEmpty()) return null
            if (u.rawPath.isNullOrEmpty() || u.rawPath == "/") "https://${u.rawAuthority}/api/widget" else s
        } catch (e: Exception) {
            null
        }
    }

    /** The 7 day address sits under the one that was pasted, so nothing new has to be typed in. */
    fun weekAddress(address: String) = address.substringBefore('?').substringBefore('#').trimEnd('/') + "/week"

    sealed class Result<out T> {
        data class Ok<T>(val reading: T) : Result<T>()
        data class Failed(val why: String) : Result<Nothing>()
    }

    fun fetch(c: Context): Result<Reading> = get(c, "last", { it }) { Reading.parse(it) }
    fun fetchWeek(c: Context): Result<Week> = get(c, "lastWeek", ::weekAddress) { Week.parse(it) }

    /** Fetches on the calling thread, so never call it from the main thread. Keeps the reply only if it parses. */
    private fun <T> get(c: Context, key: String, path: (String) -> String, parse: (String) -> T): Result<T> {
        val address = normalise(url(c)) ?: return Result.Failed("No address set")
        return try {
            val conn = URL(path(address)).openConnection() as HttpURLConnection
            conn.connectTimeout = 10000
            conn.readTimeout = 10000
            conn.requestMethod = "GET"
            conn.setRequestProperty("User-Agent", "ModPiWidget/1.1")
            conn.setRequestProperty("Accept", "application/json")
            try {
                val code = conn.responseCode
                if (code != 200) return Result.Failed(if (code == 503) "No readings yet" else "Server said $code")
                val body = conn.inputStream.bufferedReader().use { it.readText() }
                val reading = parse(body)
                keep(c, key, body)
                Result.Ok(reading)
            } finally {
                conn.disconnect()
            }
        } catch (e: java.net.UnknownHostException) {
            Result.Failed("No connection")
        } catch (e: java.net.SocketTimeoutException) {
            Result.Failed("Timed out")
        } catch (e: java.io.IOException) {
            Result.Failed("No connection")
        } catch (e: org.json.JSONException) {
            Result.Failed("Unexpected reply")
        }
    }
}
