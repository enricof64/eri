// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.device

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import android.provider.ContactsContract
import android.view.KeyEvent
import io.github.enricof64.eri.shared.device.ContactNavigation
import io.github.enricof64.eri.shared.device.DefinedTool
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.NavPlan
import io.github.enricof64.eri.shared.device.Navigation
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.double
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.device.string
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import org.json.JSONObject
import kotlin.math.roundToInt

// Navigazione, media, volume (P2 «Mani»): nessuno chiede permessi runtime.
// Shared by Second Brain and ERI Chat in the car (SPEC §172); «Non disturbare»
// and the torch stay in Second Brain.

/**
 * I luoghi con nome («casa», «lavoro»…): Second Brain li modifica in Profili →
 * ERI sul telefono → Luoghi, ERI Chat in Impostazioni → ERI in auto. Each app
 * keeps its own (preferences are per app).
 */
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

/**
 * [placesHint]: where this app lets the person set «casa»/«lavoro» (said by
 * ERI when a named place is still empty).
 */
class NavigateTool(
    private val context: Context,
    private val placesHint: String = PLACES_HINT_SECOND_BRAIN,
) : DefinedTool(PhoneTools.NAVIGATE) {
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
        val plan = plan(context, dest, args.string("which"), PlacesStore(context).all(), placesHint)
        val query = when (plan) {
            is NavPlan.Fail -> return plan.result
            is NavPlan.OpenContact -> return openContact(plan)
            is NavPlan.Go -> plan
        }
        val useWaze = args.string("app") != "maps" && wazeInstalled()
        val intent = if (useWaze) {
            Intent(Intent.ACTION_VIEW, Uri.parse(Navigation.wazeUrl(query.query))).setPackage(WAZE)
        } else {
            Intent(Intent.ACTION_VIEW, Uri.parse(Navigation.geoUri(query.query)))
        }
        return try {
            context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            DeviceToolResult.ok("navigazione verso ${query.display} con ${if (useWaze) "Waze" else "l'app di mappe"}")
        } catch (e: android.content.ActivityNotFoundException) {
            DeviceErrors.result(DeviceErrors.UNAVAILABLE, "nessuna app di navigazione installata")
        }
    }

    private fun openContact(c: NavPlan.OpenContact): DeviceToolResult = try {
        val uri = Uri.withAppendedPath(ContactsContract.Contacts.CONTENT_URI, c.contactId)
        context.startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        DeviceToolResult.ok("scheda di ${c.name} aperta in Contatti")
    } catch (e: android.content.ActivityNotFoundException) {
        DeviceErrors.result(DeviceErrors.UNAVAILABLE, "no contacts app to open ${c.name}")
    }

    companion object {
        private const val WAZE = "com.waze"
        const val PLACES_HINT_SECOND_BRAIN = "nell'app (Profili → ERI sul telefono → Luoghi)"

        /**
         * SPEC §175: destination → what to open, with the phone's contacts
         * (a person, «mamma», «dai miei») read here and nowhere else.
         * Shared with the car ([io.github.enricof64.eri.assist.car.CarNavigateTool]).
         */
        suspend fun plan(context: Context, destination: String, which: String?, places: Map<String, String>, hint: String): NavPlan =
            withContext(Dispatchers.IO) {
                val dir = if (DeviceAccess.granted(context, DevicePermission.CONTACTS)) ContactsReader(context) else null
                ContactNavigation.plan(destination, which, places, dir) { missingPlace(it, hint) }
            }

        /** What the model reads when «casa»/«lavoro» has no address yet. */
        fun missingPlace(key: String, hint: String): String =
            "il luogo «$key» non è ancora impostato: l'utente può aggiungerlo $hint, oppure dimmi l'indirizzo."
    }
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
