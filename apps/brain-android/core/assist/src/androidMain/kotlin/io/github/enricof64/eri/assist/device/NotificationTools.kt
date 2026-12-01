// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.device

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import io.github.enricof64.eri.shared.device.DefinedTool
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.NameText
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.device.string
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import java.lang.ref.WeakReference
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * Ascoltatore delle notifiche: l'utente lo attiva a mano (Impostazioni →
 * Notifiche → Accesso alle notifiche). Non conserva nulla: le notifiche si
 * leggono dal sistema solo quando ERI le chiede (`read_notifications`).
 *
 * Each app declares its OWN subclass in its manifest (Second Brain:
 * `BrainNotificationListener`, ERI Chat: `ChatNotificationListener`): the
 * access the person granted is tied to that component name, so it must never
 * change. One process = one app = one listener, hence the static reference.
 */
abstract class EriNotificationListener : NotificationListenerService() {
    override fun onListenerConnected() {
        super.onListenerConnected()
        current = WeakReference(this)
    }

    override fun onListenerDisconnected() {
        if (current?.get() === this) current = null
        super.onListenerDisconnected()
    }

    companion object {
        @Volatile private var current: WeakReference<EriNotificationListener>? = null

        fun connected(): EriNotificationListener? = current?.get()

        /** Concesso ma non (ancora) collegato, es. dopo un aggiornamento dell'app: si chiede di ricollegarlo. */
        fun rebind(context: Context, listener: Class<out EriNotificationListener>) {
            runCatching { NotificationListenerService.requestRebind(ComponentName(context, listener)) }
        }
    }
}

/** [listener]: this app's [EriNotificationListener] subclass (the one in its manifest). */
class ReadNotificationsTool(
    private val context: Context,
    private val listener: Class<out EriNotificationListener>,
) : DefinedTool(PhoneTools.READ_NOTIFICATIONS) {
    private val timeFmt = DateTimeFormatter.ofPattern("HH:mm")

    /** Nome visibile dell'app (le app col launcher sono visibili grazie al blocco <queries>). */
    private fun label(pkg: String): String = try {
        val pm = context.packageManager
        @Suppress("DEPRECATION")
        pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString()
    } catch (e: PackageManager.NameNotFoundException) {
        pkg
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        if (!DeviceAccess.granted(context, DevicePermission.NOTIFICATIONS)) {
            return DeviceErrors.permissionRequired(DevicePermission.NOTIFICATIONS)
        }
        val service = EriNotificationListener.connected() ?: run {
            EriNotificationListener.rebind(context, listener)
            return DeviceErrors.result(DeviceErrors.UNAVAILABLE, "il servizio notifiche si sta ricollegando: riprova tra qualche secondo")
        }
        val limit = (args.int("limit") ?: 10).coerceIn(1, 30)
        val appFilter = args.string("app")?.let { NameText.normalize(it) }?.takeIf { it.isNotEmpty() }
        val all: Array<StatusBarNotification> = runCatching { service.activeNotifications }.getOrNull() ?: emptyArray()
        val rows = all.asSequence()
            .filter { it.packageName != context.packageName }
            .filter { !it.isOngoing } // musica, navigazione, download: non sono «notifiche da leggere»
            .filter { (it.notification.flags and Notification.FLAG_GROUP_SUMMARY) == 0 }
            .sortedByDescending { it.postTime }
            .map { it to label(it.packageName) }
            .filter { (sbn, app) ->
                appFilter == null || NameText.normalize(app).contains(appFilter) || sbn.packageName.lowercase().contains(appFilter.replace(" ", ""))
            }
            // Nessuna app nascosta e nessun codice mascherato: scelta esplicita del proprietario
            // (06/10), il modello gira in casa. SensitiveApps/Redaction restano in shared.
            .take(limit)
            .toList()
        val zone = ZoneId.systemDefault()
        return DeviceToolResult.ok(buildJsonObject {
            putJsonArray("notifications") {
                rows.forEach { (sbn, app) ->
                    val extras = sbn.notification.extras
                    val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()
                    val text = (extras.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: extras.getCharSequence(Notification.EXTRA_TEXT))?.toString()
                    addJsonObject {
                        put("app", app)
                        put("time", Instant.ofEpochMilli(sbn.postTime).atZone(zone).format(timeFmt))
                        title?.let { put("title", it.take(120)) }
                        text?.let { put("text", it.take(400)) }
                    }
                }
            }
        })
    }
}
