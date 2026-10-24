package io.github.enricof64.eri.device

import android.app.AlarmManager
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import android.view.KeyEvent
import io.github.enricof64.eri.shared.device.DefinedTool
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.IsoDateTime
import io.github.enricof64.eri.shared.device.Navigation
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.bool
import io.github.enricof64.eri.shared.device.double
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.device.string
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.json.JSONObject
import java.time.Instant
import kotlin.math.roundToInt

// Navigazione, media, volume, Non disturbare, torcia (P2 «Mani»). Nessuno di
// questi chiede permessi runtime; «Non disturbare» vuole l'accesso speciale
// dalle impostazioni. STATO: compila; NON eseguito su un telefono.

/** I luoghi con nome («casa», «lavoro»…) modificabili in Impostazioni → ERI sul telefono. */
class PlacesStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("device_places", Context.MODE_PRIVATE)

    /** Chiave → indirizzo, sempre con i luoghi predefiniti (anche vuoti), in ordine stabile. */
    fun all(): Map<String, String> {
        val saved = runCatching { JSONObject(prefs.getString(KEY, "{}") ?: "{}") }.getOrNull()
        val out = LinkedHashMap<String, String>()
        Navigation.DEFAULT_PLACES.forEach { out[it] = "" }
        saved?.keys()?.forEach { k -> out[k] = saved.optString(k, "") }
        return out
    }

    fun save(places: Map<String, String>) {
        val o = JSONObject()
        places.forEach { (k, v) -> if (k.isNotBlank()) o.put(k.trim().lowercase(), v.trim()) }
        prefs.edit().putString(KEY, o.toString()).apply()
    }

    private companion object { const val KEY = "places" }
}

class NavigateTool(private val context: Context) : DefinedTool(PhoneTools.NAVIGATE) {
    /** Serve il <package com.waze> nel blocco <queries> del manifest (visibilità dei pacchetti). */
    private fun wazeInstalled(): Boolean = try {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.packageManager.getPackageInfo(WAZE, PackageManager.PackageInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION")
            context.packageManager.getPackageInfo(WAZE, 0)
        }
        true
    } catch (e: PackageManager.NameNotFoundException) {
        false
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val dest = args.string("destination")?.trim()?.takeIf { it.isNotEmpty() } ?: return DeviceErrors.invalid("destination mancante")
        // SPEC §40 «portami lì»: a place found by nearby_places comes with its coordinates
        Navigation.coords(args.double("lat"), args.double("lon"))?.let { (lat, lon) ->
            val waze = args.string("app") != "maps" && wazeInstalled()
            val intent = if (waze) Intent(Intent.ACTION_VIEW, Uri.parse(Navigation.wazeUrl(lat, lon))).setPackage(WAZE)
            else Intent(Intent.ACTION_VIEW, Uri.parse(Navigation.geoUri(lat, lon, dest)))
            return try {
                context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                DeviceToolResult.ok("navigazione verso $dest con ${if (waze) "Waze" else "l'app di mappe"}")
            } catch (e: android.content.ActivityNotFoundException) {
                DeviceErrors.result(DeviceErrors.UNAVAILABLE, "nessuna app di navigazione installata")
            }
        }
        val query = when (val t = Navigation.resolve(dest, PlacesStore(context).all())) {
            is Navigation.Target.MissingPlace -> return DeviceErrors.result(
                DeviceErrors.NOT_FOUND,
                "il luogo «${t.key}» non è ancora impostato: l'utente può aggiungerlo nell'app (Profili → ERI sul telefono → Luoghi), oppure dimmi l'indirizzo.",
            )
            is Navigation.Target.Address -> t
        }
        val useWaze = args.string("app") != "maps" && wazeInstalled()
        val intent = if (useWaze) {
            Intent(Intent.ACTION_VIEW, Uri.parse(Navigation.wazeUrl(query.query))).setPackage(WAZE)
        } else {
            Intent(Intent.ACTION_VIEW, Uri.parse(Navigation.geoUri(query.query)))
        }
        return try {
            context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            DeviceToolResult.ok("navigazione verso ${query.placeName ?: query.query} con ${if (useWaze) "Waze" else "l'app di mappe"}")
        } catch (e: android.content.ActivityNotFoundException) {
            DeviceErrors.result(DeviceErrors.UNAVAILABLE, "nessuna app di navigazione installata")
        }
    }

    private companion object { const val WAZE = "com.waze" }
}

class MediaControlTool(private val context: Context) : DefinedTool(PhoneTools.MEDIA_CONTROL) {
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val code = when (args.string("action")) {
            "play" -> KeyEvent.KEYCODE_MEDIA_PLAY
            "pause" -> KeyEvent.KEYCODE_MEDIA_PAUSE
            "toggle" -> KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE
            "next" -> KeyEvent.KEYCODE_MEDIA_NEXT
            "previous" -> KeyEvent.KEYCODE_MEDIA_PREVIOUS
            else -> return DeviceErrors.invalid("action: play, pause, toggle, next o previous")
        }
        val audio = context.getSystemService(AudioManager::class.java) ?: return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "audio non disponibile")
        // Il tasto va all'ultima sessione media attiva (Spotify, YouTube Music…), come quello delle cuffie.
        val now = SystemClock.uptimeMillis()
        audio.dispatchMediaKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_DOWN, code, 0))
        audio.dispatchMediaKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_UP, code, 0))
        return DeviceToolResult.ok("comando ${args.string("action")} inviato")
    }
}

class SetVolumeTool(private val context: Context) : DefinedTool(PhoneTools.SET_VOLUME) {
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val stream = when (args.string("stream") ?: "media") {
            "media" -> AudioManager.STREAM_MUSIC
            "ring" -> AudioManager.STREAM_RING
            "notification" -> AudioManager.STREAM_NOTIFICATION
            "alarm" -> AudioManager.STREAM_ALARM
            "call" -> AudioManager.STREAM_VOICE_CALL
            else -> return DeviceErrors.invalid("stream: media, ring, notification, alarm o call")
        }
        val level = args.int("level"); val delta = args.int("delta")
        if (level == null && delta == null) return DeviceErrors.invalid("serve level (0-100) o delta")
        val audio = context.getSystemService(AudioManager::class.java) ?: return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "audio non disponibile")
        val max = audio.getStreamMaxVolume(stream)
        val min = audio.getStreamMinVolume(stream)
        val currentPct = audio.getStreamVolume(stream) * 100.0 / max
        val targetPct = (level?.toDouble() ?: (currentPct + (delta ?: 0))).coerceIn(0.0, 100.0)
        val index = (targetPct / 100.0 * max).roundToInt().coerceIn(min, max)
        return try {
            audio.setStreamVolume(stream, index, AudioManager.FLAG_SHOW_UI)
            DeviceToolResult.ok("volume ${args.string("stream") ?: "media"} al ${(index * 100.0 / max).roundToInt()}%")
        } catch (e: SecurityException) {
            // Suoneria/notifiche con «Non disturbare» attivo: Android vuole l'accesso a Non disturbare.
            DeviceErrors.permissionRequired(DevicePermission.DND)
        }
    }
}

class DndTool(private val context: Context) : DefinedTool(PhoneTools.DND) {
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val on = args.bool("on") ?: return DeviceErrors.invalid("on mancante (true/false)")
        val nm = context.getSystemService(NotificationManager::class.java) ?: return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "notifiche non disponibili")
        if (!nm.isNotificationPolicyAccessGranted) return DeviceErrors.permissionRequired(DevicePermission.DND)
        nm.setInterruptionFilter(if (on) NotificationManager.INTERRUPTION_FILTER_PRIORITY else NotificationManager.INTERRUPTION_FILTER_ALL)
        DndOffReceiver.cancel(context)
        val untilText = args.string("until")
        if (!on || untilText.isNullOrBlank()) return DeviceToolResult.ok(if (on) "Non disturbare attivo" else "Non disturbare spento")
        val until = IsoDateTime.parse(untilText)?.toZoned()?.toInstant()
            ?: return DeviceToolResult.ok("Non disturbare attivo (until non è ISO-8601: resta acceso finché non lo spegni)")
        if (!until.isAfter(Instant.now())) return DeviceToolResult.ok("Non disturbare attivo (until è già passato: resta acceso)")
        DndOffReceiver.schedule(context, until.toEpochMilli())
        return DeviceToolResult.ok(buildJsonObject {
            put("status", "Non disturbare attivo")
            put("until", until.toString())
            put("note", "lo spegnimento può ritardare di qualche minuto (allarme non esatto)")
        })
    }
}

/**
 * Spegne «Non disturbare» all'ora chiesta. Allarme NON esatto (niente permesso
 * SCHEDULE_EXACT_ALARM): può arrivare con qualche minuto di ritardo.
 */
class DndOffReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        if (nm.isNotificationPolicyAccessGranted) nm.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_ALL)
    }

    companion object {
        private fun pending(context: Context) = PendingIntent.getBroadcast(
            context, 7301, Intent(context, DndOffReceiver::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        fun schedule(context: Context, atMs: Long) {
            context.getSystemService(AlarmManager::class.java)?.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMs, pending(context))
        }

        fun cancel(context: Context) {
            context.getSystemService(AlarmManager::class.java)?.cancel(pending(context))
        }
    }
}

class FlashlightTool(private val context: Context) : DefinedTool(PhoneTools.FLASHLIGHT) {
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val on = args.bool("on") ?: return DeviceErrors.invalid("on mancante (true/false)")
        val cm = context.getSystemService(CameraManager::class.java) ?: return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "fotocamera non disponibile")
        // setTorchMode non chiede il permesso CAMERA. Si prende la prima fotocamera col flash (di solito la posteriore).
        val id = cm.cameraIdList.firstOrNull { cm.getCameraCharacteristics(it).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true }
            ?: return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "nessuna torcia su questo telefono")
        return try {
            cm.setTorchMode(id, on)
            DeviceToolResult.ok(if (on) "torcia accesa" else "torcia spenta")
        } catch (e: android.hardware.camera2.CameraAccessException) {
            DeviceErrors.result(DeviceErrors.UNAVAILABLE, "torcia occupata (fotocamera in uso?)")
        }
    }
}
