// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.device

import android.app.AlarmManager
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import io.github.enricof64.eri.assist.device.toZoned
import io.github.enricof64.eri.shared.device.DefinedTool
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.IsoDateTime
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.bool
import io.github.enricof64.eri.shared.device.string
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.time.Instant

// Non disturbare e torcia (P2 «Mani»): nessuno chiede permessi runtime;
// «Non disturbare» vuole l'accesso speciale dalle impostazioni. Navigazione,
// media e volume stanno in core/assist (condivisi con ERI Chat, SPEC §172).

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
