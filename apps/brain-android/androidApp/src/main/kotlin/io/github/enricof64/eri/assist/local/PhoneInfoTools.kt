// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.local

import android.Manifest
import android.app.AlarmManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import io.github.enricof64.eri.shared.assist.local.LocalInfoRules
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.device.string
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.Weather
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.add
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.temporal.ChronoUnit

// Strumenti SOLO del telefono per l'Assist senza server (livelli 0-1): non si
// annunciano al server (che ha i suoi: weather, l'ora nel prompt…), quindi non
// toccano il blocco strumenti né la cache del prompt. Tutti in sola lettura.
// Risultati: i contratti di LocalAnswers (core/assist), che compone la frase.

private fun schema(props: kotlinx.serialization.json.JsonObjectBuilder.() -> Unit = {}) = buildJsonObject {
    put("type", "object")
    putJsonObject("properties", props)
}

/** Le ultime previsioni buone (dal telefono o dalla home del server), per quando internet non c'è. */
class WeatherCache(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("offline_weather", Context.MODE_PRIVATE)

    fun last(): JsonObject? = prefs.getString(KEY, null)
        ?.let { runCatching { BrainJson.parseToJsonElement(it).jsonObject }.getOrNull() }

    fun save(report: JsonObject) {
        prefs.edit().putString(KEY, report.toString()).apply()
    }

    /** Le coordinate di una località già cercata (le città non si spostano). */
    fun geo(place: String): Triple<Double, Double, String>? {
        val o = prefs.getString("geo:" + place.lowercase(), null)?.split('|') ?: return null
        return if (o.size == 3) Triple(o[0].toDouble(), o[1].toDouble(), o[2]) else null
    }

    fun saveGeo(place: String, lat: Double, lon: Double, name: String) {
        prefs.edit().putString("geo:" + place.lowercase(), "$lat|$lon|${name.replace('|', ' ')}").apply()
    }

    /** Il meteo della home (server): stessa forma del telefono, così vale offline. */
    fun saveFromServer(w: Weather) {
        if (w.daily.isEmpty()) return
        save(buildJsonObject {
            w.place?.let { put("place", it) }
            put("fetched_at", OffsetDateTime.now().withNano(0).toString())
            put("from", "server")
            putJsonObject("current") {
                w.current.temp?.let { put("temp", it) }
                w.current.code?.let { put("code", it) }
                w.current.wind?.let { put("wind", it) }
            }
            putJsonArray("days") {
                w.daily.forEach { d ->
                    addJsonObject {
                        put("date", d.date)
                        d.code?.let { put("code", it) }
                        d.min?.let { put("min", it) }
                        d.max?.let { put("max", it) }
                        d.rainPct?.let { put("rain_pct", it) }
                    }
                }
            }
        })
    }

    private companion object { const val KEY = "last" }
}

/**
 * Meteo dal telefono: Open-Meteo diretto (gratuito, senza chiave, lo stesso del
 * server) quando c'è internet anche se il server non risponde; senza internet
 * le ultime previsioni salvate, dette come tali. Località: quella chiesta,
 * altrimenti l'ultima posizione nota (se l'app ha il permesso di posizione
 * approssimativa), altrimenti quella delle ultime previsioni.
 */
class WeatherTool(private val context: Context, private val cache: WeatherCache = WeatherCache(context)) : DeviceTool {
    override val name = LocalInfoRules.WEATHER
    override val description = "Meteo attuale e previsioni (fino a 7 giorni) per una località; senza località: dove sei."
    override val risk = Risk.LOW
    override val parameters = schema {
        putJsonObject("location") { put("type", "string"); put("description", "Città; vuoto = posizione attuale") }
        putJsonObject("day_offset") { put("type", "integer"); put("minimum", 0); put("maximum", 6); put("description", "0 oggi, 1 domani…") }
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult = withContext(Dispatchers.IO) {
        val asked = args.string("location")?.trim()?.takeIf { it.isNotEmpty() }
        val offset = (args.int("day_offset") ?: 0).coerceIn(0, 6)
        if (hasInternet()) {
            try {
                val target = when {
                    asked != null -> geocode(asked) ?: return@withContext DeviceToolResult.fail("not_found: non trovo la località «$asked».")
                    else -> lastLocation() ?: cache.last()?.let { (it["place"] as? JsonPrimitive)?.contentOrNull }?.let { geocode(it) }
                }
                if (target != null) {
                    val report = forecast(target.first, target.second, target.third, offset)
                    if (asked == null || cache.last() == null) cache.save(report)
                    return@withContext DeviceToolResult.ok(report)
                }
            } catch (e: Exception) {
                Log.w(TAG, "Open-Meteo non raggiungibile: ${e.message}")
            }
        }
        val saved = cache.last()
        val savedPlace = (saved?.get("place") as? JsonPrimitive)?.contentOrNull
        if (saved != null && (asked == null || savedPlace == null || savedPlace.equals(asked, ignoreCase = true))) {
            return@withContext DeviceToolResult.ok(stale(saved, offset))
        }
        DeviceToolResult.fail(
            when {
                !hasInternet() -> "no_network: senza internet non posso leggere il meteo" + (if (asked != null) " di $asked" else "") + " e non ho previsioni salvate."
                asked == null -> "no_location: non so dove sei. Dimmi la città, per esempio «che tempo fa a Milano»."
                else -> "failed: il servizio meteo non risponde."
            },
        )
    }

    /** Le previsioni salvate, riallineate a oggi: `days[0]` = oggi, così `day_offset` vale ancora. */
    private fun stale(saved: JsonObject, offset: Int): JsonObject {
        val days = (saved["days"] as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty()
        val today = LocalDate.now().toString()
        val from = days.indexOfFirst { (it["date"] as? JsonPrimitive)?.contentOrNull == today }
        return JsonObject(
            saved + mapOf(
                "source" to JsonPrimitive("cache"),
                "day_offset" to JsonPrimitive(offset),
                // se oggi non c'è più (previsioni troppo vecchie) non si dice nulla di sbagliato
                "days" to JsonArray(if (from >= 0) days.drop(from) else emptyList()),
            ),
        )
    }

    private fun hasInternet(): Boolean {
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return false
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
    }

    private fun lastLocation(): Triple<Double, Double, String?>? {
        val granted = context.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
            context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
        if (!granted) return null
        val lm = context.getSystemService(LocationManager::class.java) ?: return null
        val best = try {
            lm.getProviders(true).mapNotNull { lm.getLastKnownLocation(it) }.maxByOrNull { it.time }
        } catch (e: SecurityException) {
            null
        } ?: return null
        // Più vecchia di 2 giorni: meglio la località delle ultime previsioni.
        if (System.currentTimeMillis() - best.time > 48 * 3_600_000L) return null
        return Triple(best.latitude, best.longitude, null)
    }

    private fun get(url: String): JsonObject {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 4_000
        c.readTimeout = 5_000
        c.setRequestProperty("Accept", "application/json")
        try {
            if (c.responseCode !in 200..299) error("HTTP ${c.responseCode}")
            return BrainJson.parseToJsonElement(c.inputStream.bufferedReader().use { it.readText() }).jsonObject
        } finally {
            c.disconnect()
        }
    }

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")

    private fun geocode(place: String): Triple<Double, Double, String?>? {
        cache.geo(place)?.let { return Triple(it.first, it.second, it.third) }
        val r = get("https://geocoding-api.open-meteo.com/v1/search?name=${enc(place)}&count=1&language=it")
        val hit = (r["results"] as? JsonArray)?.firstOrNull() as? JsonObject ?: return null
        val lat = (hit["latitude"] as? JsonPrimitive)?.doubleOrNull ?: return null
        val lon = (hit["longitude"] as? JsonPrimitive)?.doubleOrNull ?: return null
        val name = (hit["name"] as? JsonPrimitive)?.contentOrNull ?: place
        cache.saveGeo(place, lat, lon, name)
        return Triple(lat, lon, name)
    }

    private fun forecast(lat: Double, lon: Double, place: String?, offset: Int): JsonObject {
        val r = get(
            "https://api.open-meteo.com/v1/forecast?latitude=$lat&longitude=$lon&timezone=auto&forecast_days=7" +
                "&current=temperature_2m,weather_code,wind_speed_10m" +
                "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum",
        )
        val cur = r["current"] as? JsonObject
        val daily = r["daily"] as? JsonObject
        fun col(k: String) = (daily?.get(k) as? JsonArray)
        val dates = col("time")?.map { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
        return buildJsonObject {
            place?.let { put("place", it) }
            put("source", "live")
            put("fetched_at", OffsetDateTime.now().withNano(0).toString())
            put("day_offset", offset)
            if (cur != null) putJsonObject("current") {
                cur["temperature_2m"]?.let { put("temp", it) }
                cur["weather_code"]?.let { put("code", it) }
                cur["wind_speed_10m"]?.let { put("wind", it) }
            }
            putJsonArray("days") {
                dates.forEachIndexed { i, d ->
                    addJsonObject {
                        put("date", d)
                        col("weather_code")?.getOrNull(i)?.let { put("code", it) }
                        col("temperature_2m_min")?.getOrNull(i)?.let { put("min", it) }
                        col("temperature_2m_max")?.getOrNull(i)?.let { put("max", it) }
                        col("precipitation_probability_max")?.getOrNull(i)?.let { put("rain_pct", it) }
                        col("precipitation_sum")?.getOrNull(i)?.let { put("rain_mm", it) }
                    }
                }
            }
        }
    }

    companion object { const val TAG = "BrainLocal" }
}

/** Batteria e rete (Wi-Fi/dati, internet, server di casa, modalità aereo). */
class DeviceStatusTool(private val context: Context, private val connectivity: Connectivity) : DeviceTool {
    override val name = LocalInfoRules.DEVICE_STATUS
    override val description = "Stato del telefono: batteria (livello, carica) e rete (Wi-Fi/dati, internet, server)."
    override val risk = Risk.LOW
    override val parameters = schema {
        putJsonObject("what") { put("type", "string"); putJsonArray("enum") { add("battery"); add("network"); add("all") } }
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val battery = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = battery?.let {
            val l = it.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
            val s = it.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
            if (l >= 0 && s > 0) l * 100 / s else null
        }
        val status = battery?.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        val charging = status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL
        val powerSave = context.getSystemService(PowerManager::class.java)?.isPowerSaveMode == true

        val cm = context.getSystemService(ConnectivityManager::class.java)
        // Con Tailscale la rete attiva è la VPN: si guardano tutte le reti per il tipo vero.
        @Suppress("DEPRECATION")
        val all = runCatching { cm?.allNetworks?.mapNotNull { cm.getNetworkCapabilities(it) } }.getOrNull().orEmpty()
        val type = when {
            all.any { it.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) } -> "wifi"
            all.any { it.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) } -> "ethernet"
            all.any { it.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) } -> "cellular"
            else -> "none"
        }
        val internet = all.any { it.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) }
        val airplane = Settings.Global.getInt(context.contentResolver, Settings.Global.AIRPLANE_MODE_ON, 0) == 1
        return DeviceToolResult.ok(buildJsonObject {
            put("what", args.string("what") ?: "all")
            putJsonObject("battery") {
                level?.let { put("level", it) }
                put("charging", charging)
                put("power_save", powerSave)
            }
            putJsonObject("network") {
                put("type", type)
                put("internet", internet)
                put("server", connectivity.online())
                put("airplane", airplane)
            }
        })
    }
}

/** La prossima sveglia del telefono (quella che il sistema mostra nella barra di stato). */
class NextAlarmTool(private val context: Context) : DeviceTool {
    override val name = LocalInfoRules.NEXT_ALARM
    override val description = "La prossima sveglia impostata sul telefono."
    override val risk = Risk.LOW
    override val parameters = schema()

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val next = context.getSystemService(AlarmManager::class.java)?.nextAlarmClock
            ?: return DeviceToolResult.ok(buildJsonObject { put("set", false) })
        val at = java.time.Instant.ofEpochMilli(next.triggerTime).atZone(ZoneId.systemDefault())
        return DeviceToolResult.ok(buildJsonObject {
            put("set", true)
            put("hour", at.hour)
            put("minute", at.minute)
            put("day_offset", ChronoUnit.DAYS.between(LocalDate.now(), at.toLocalDate()))
            put("weekday", at.dayOfWeek.value)
            put("time", at.toOffsetDateTime().toString())
        })
    }
}

/** Ora e data dall'orologio del telefono. */
class NowTool : DeviceTool {
    override val name = LocalInfoRules.NOW
    override val description = "Ora e data attuali del telefono."
    override val risk = Risk.LOW
    override val parameters = schema {
        putJsonObject("what") { put("type", "string"); putJsonArray("enum") { add("time"); add("date") } }
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val t = LocalDateTime.now()
        return DeviceToolResult.ok(buildJsonObject {
            put("what", args.string("what") ?: "time")
            put("hour", t.hour); put("minute", t.minute)
            put("weekday", t.dayOfWeek.value); put("day", t.dayOfMonth); put("month", t.monthValue); put("year", t.year)
        })
    }
}

/** Gli strumenti solo-telefono, nell'ordine di [LocalInfoRules.PHONE_ONLY_TOOLS]. */
fun phoneInfoAgent(context: Context, connectivity: Connectivity, cache: WeatherCache = WeatherCache(context)): DeviceAgent =
    DeviceAgent(listOf(WeatherTool(context, cache), DeviceStatusTool(context, connectivity), NextAlarmTool(context), NowTool()))
