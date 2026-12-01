// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.shared.push.PushChannel
import kotlinx.coroutines.launch

/**
 * «Annulla» sulla notifica «Chiamata salvata in Monica» (deep link
 * `brain://calls/<id>`): `POST /v1/calls/<id>/undo` col profilo delle chiamate,
 * poi la notifica dice com'è andata. Non esportato: lo lancia solo il nostro
 * PendingIntent.
 */
class CallUndoReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(EXTRA_CALL_ID) ?: return
        // The profile whose push announced the call; older notifications carry none.
        val profileId = intent.getStringExtra(EXTRA_PROFILE)
        val notifId = intent.getIntExtra(EXTRA_NOTIF_ID, 0)
        val pending = goAsync()
        val ctx = context.applicationContext
        ctx.container.appScope.launch {
            val text = try {
                val api = (if (profileId != null) CallsCore.apiFor(ctx, profileId) else CallsCore.api(ctx))
                    ?: error("nessun profilo")
                api.undoCall(id)
                "Annullato: tolto da Monica e dal diario."
            } catch (e: Exception) {
                Log.w(CallsCore.TAG, "annulla fallito per $id: ${e.message}")
                "Non sono riuscito ad annullare: ${e.message ?: "errore"}. Riprova dalla sezione Chiamate."
            }
            try {
                if (Notifier.canNotify(ctx)) {
                    val n = NotificationCompat.Builder(ctx, PushChannel.SYSTEM.id)
                        .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
                        .setContentTitle("Chiamata")
                        .setContentText(text)
                        .setStyle(NotificationCompat.BigTextStyle().bigText(text))
                        .setAutoCancel(true)
                        .build()
                    NotificationManagerCompat.from(ctx).notify(notifId, n)
                }
            } catch (e: SecurityException) {
                Log.w(CallsCore.TAG, "notifica rifiutata: ${e.message}")
            }
            pending.finish()
        }
    }

    companion object {
        const val EXTRA_CALL_ID = "call_id"
        const val EXTRA_NOTIF_ID = "notif_id"
        const val EXTRA_PROFILE = "profile_id"
    }
}
