// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.telephony.SmsManager
import androidx.core.content.ContextCompat
import java.util.UUID

/**
 * Sends a plain SMS straight through Android's own `SmsManager`, bypassing `mautrix-gmessages`
 * entirely (Obj 2) — the only way to choose a SIM explicitly: the bridge inherits whatever SIM
 * Google itself decided per conversation, with no API to override it (verified against the
 * bridge's own source, see `eri-messaggi-progetto-2026-11-09` memory). `SEND_SMS` is the only
 * permission this needs (checked by the caller — see `MessaggiViewModel.sendNativeSms` — not
 * here, so this class stays a thin, easily-testable-by-inspection wrapper).
 *
 * This fires [onResult] from the `SENT` broadcast of the *last* part of a (possibly multi-part)
 * message — good enough for the "pending -> sent/failed" bubble this drives (Obj 2); it is NOT a
 * delivery receipt and NOT a signal that the bridge/Matrix saw anything (there is deliberately no
 * echo into Matrix this round — see the module README's native-SMS section for why).
 */
object NativeSmsSender {
    private const val ACTION_SMS_SENT = "io.github.enricof64.eri.messaggi.SMS_SENT"

    fun send(context: Context, subscriptionId: Int, destinationNumber: String, body: String, onResult: (success: Boolean) -> Unit) {
        val app = context.applicationContext
        val sms = ContextCompat.getSystemService(app, SmsManager::class.java)?.createForSubscriptionId(subscriptionId)
        if (sms == null) {
            onResult(false)
            return
        }
        val parts = sms.divideMessage(body)
        val requestId = UUID.randomUUID().toString()
        var pending = parts.size

        val receiver = object : BroadcastReceiver() {
            override fun onReceive(ctx: Context, intent: Intent) {
                if (intent.getStringExtra(EXTRA_REQUEST_ID) != requestId) return
                val ok = resultCode == android.app.Activity.RESULT_OK
                pending -= 1
                // Only the last part's outcome drives the bubble (good enough for a 1-3 part SMS;
                // a prior part failing while a later one "succeeds" is not a case worth a separate
                // state for a local-only, best-effort bubble).
                if (pending <= 0) {
                    runCatching { app.unregisterReceiver(this) }
                    onResult(ok)
                }
            }
        }
        val filter = IntentFilter(ACTION_SMS_SENT + requestId)
        ContextCompat.registerReceiver(app, receiver, filter, ContextCompat.RECEIVER_NOT_EXPORTED)

        val sentIntents = parts.map { _ ->
            val intent = Intent(ACTION_SMS_SENT + requestId).setPackage(app.packageName).putExtra(EXTRA_REQUEST_ID, requestId)
            PendingIntent.getBroadcast(app, 0, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }
        runCatching {
            sms.sendMultipartTextMessage(destinationNumber, null, parts, ArrayList(sentIntents), null)
        }.onFailure {
            runCatching { app.unregisterReceiver(receiver) }
            onResult(false)
        }
    }

    private const val EXTRA_REQUEST_ID = "request_id"
}
