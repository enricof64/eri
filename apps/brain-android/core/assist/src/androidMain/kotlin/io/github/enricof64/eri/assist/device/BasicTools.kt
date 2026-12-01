// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.device

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.provider.AlarmClock
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.bool
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.device.string
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject

// Strumenti del telefono di P0 (SPEC §1.6) implementati con intent di sistema.
// Nessuno richiede permessi pericolosi: SET_ALARM è un permesso "normal".
// Shared by Second Brain and ERI Chat (SPEC §172). NOTE: they start an
// activity, which Android blocks (silently) from the background.

private fun Context.launch(intent: Intent): DeviceToolResult = try {
    startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    DeviceToolResult.ok("fatto")
} catch (e: ActivityNotFoundException) {
    DeviceToolResult.fail("nessuna app gestisce ${intent.action}")
} catch (e: SecurityException) {
    DeviceToolResult.fail("permesso negato: ${e.message}")
}

class SetTimerTool(private val context: Context) : DeviceTool {
    override val name = "set_timer"
    override val description = "Avvia un timer (conto alla rovescia) sul telefono."
    override val risk = Risk.LOW
    override val parameters = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("seconds") { put("type", "integer"); put("minimum", 1); put("maximum", 86400); put("description", "Durata in secondi") }
            putJsonObject("label") { put("type", "string"); put("description", "Etichetta del timer") }
        }
        putJsonArray("required") { add("seconds") }
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val seconds = args.int("seconds")?.takeIf { it in 1..86400 } ?: return DeviceToolResult.fail("seconds mancante o fuori intervallo")
        val intent = Intent(AlarmClock.ACTION_SET_TIMER)
            .putExtra(AlarmClock.EXTRA_LENGTH, seconds)
            .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        args.string("label")?.let { intent.putExtra(AlarmClock.EXTRA_MESSAGE, it) }
        return context.launch(intent).let { if (it.ok) DeviceToolResult.ok("timer di $seconds secondi avviato") else it }
    }
}

class SetAlarmTool(private val context: Context) : DeviceTool {
    override val name = "set_alarm"
    override val description = "Imposta una sveglia all'ora indicata (formato 24 ore)."
    override val risk = Risk.LOW
    override val parameters = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("hour") { put("type", "integer"); put("minimum", 0); put("maximum", 23) }
            putJsonObject("minutes") { put("type", "integer"); put("minimum", 0); put("maximum", 59) }
            putJsonObject("label") { put("type", "string") }
            putJsonObject("skip_ui") { put("type", "boolean"); put("description", "Non aprire l'app Orologio") }
        }
        putJsonArray("required") { add("hour"); add("minutes") }
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val hour = args.int("hour")?.takeIf { it in 0..23 } ?: return DeviceToolResult.fail("hour mancante o fuori intervallo")
        val minutes = args.int("minutes")?.takeIf { it in 0..59 } ?: 0
        val intent = Intent(AlarmClock.ACTION_SET_ALARM)
            .putExtra(AlarmClock.EXTRA_HOUR, hour)
            .putExtra(AlarmClock.EXTRA_MINUTES, minutes)
            .putExtra(AlarmClock.EXTRA_SKIP_UI, args.bool("skip_ui") ?: true)
        args.string("label")?.let { intent.putExtra(AlarmClock.EXTRA_MESSAGE, it) }
        return context.launch(intent).let {
            if (it.ok) DeviceToolResult.ok("sveglia alle %02d:%02d".format(hour, minutes)) else it
        }
    }
}

class OpenAppTool(private val context: Context) : DeviceTool {
    override val name = "open_app"
    override val description = "Apre un'app installata, per nome (es. «Spotify») o nome del pacchetto."
    override val risk = Risk.LOW
    override val parameters = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("app") { put("type", "string"); put("description", "Nome visibile o package dell'app") }
        }
        putJsonArray("required") { add("app") }
    }

    /** Le app con un'icona nel launcher: serve il blocco <queries> del manifest. */
    fun launchableApps(): List<Pair<String, String>> {
        val pm = context.packageManager
        val main = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        // L'overload con ResolveInfoFlags esiste solo da API 33; minSdk è 31.
        // (Lo ha trovato lint: compilava, e su Android 12 sarebbe stato un crash.)
        val infos = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.queryIntentActivities(main, PackageManager.ResolveInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION")
            pm.queryIntentActivities(main, 0)
        }
        return infos
            .map { it.loadLabel(pm).toString() to it.activityInfo.packageName }
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val query = args.string("app")?.trim()?.takeIf { it.isNotEmpty() } ?: return DeviceToolResult.fail("app mancante")
        val apps = launchableApps()
        val q = query.lowercase()
        val match = apps.firstOrNull { it.second.equals(query, ignoreCase = true) }
            ?: apps.firstOrNull { it.first.equals(query, ignoreCase = true) }
            ?: apps.filter { it.first.lowercase().contains(q) }.minByOrNull { it.first.length }
            ?: return DeviceToolResult.fail("nessuna app trovata per «$query»")
        val intent = context.packageManager.getLaunchIntentForPackage(match.second)
            ?: return DeviceToolResult.fail("${match.first} non si può aprire")
        return context.launch(intent).let { if (it.ok) DeviceToolResult.ok("aperta ${match.first}") else it }
    }
}
