// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.incall

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import io.github.enricof64.eri.phone.domain.ExternalCall
import io.github.enricof64.eri.phone.domain.SimPicker
import io.github.enricof64.eri.phone.phoneContainerOrNull

/**
 * SPEC §189.31: ERI Chat's car pill and ERI Brain's pill ask ERI Telefono to place a call, so
 * the contact's channel (WhatsApp / Business / cellular, the server's `phone_contact_channels`)
 * and SIM hold from the car too. Protected by the family signature permission (only ERI apps
 * signed with the same key can send it). Ordered broadcast: the answer is the result code
 * ([Activity.RESULT_OK] = placed, [Activity.RESULT_CANCELED] = not placed) and a one-line
 * English result for the assistant.
 */
class PlaceCallReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        val number = intent.getStringExtra(EXTRA_NUMBER)?.trim().orEmpty()
        val via = intent.getStringExtra(EXTRA_VIA)
        val pending = goAsync()
        kotlin.concurrent.thread(name = "eri-place-call") {
            val (ok, text) = runCatching { place(context, number, via) }
                .getOrElse { Log.w(TAG, "external call failed", it); false to (it.message ?: "error") }
            pending.setResult(if (ok) Activity.RESULT_OK else Activity.RESULT_CANCELED, text, null)
            pending.finish()
        }
    }

    private fun place(context: Context, number: String, via: String?): Pair<Boolean, String> {
        val app = context.phoneContainerOrNull ?: return false to "ERI Telefono is not ready (safe mode)"
        if (number.isEmpty()) return false to ExternalCall.INVALID
        val numbers = listOf(number)
        val channel = ExternalCall.channel(via, app.channels.channelFor(numbers))
        val sims = app.calls.sims()
        val simId = SimPicker.resolve(sims, SimPicker.choose(sims, null, app.sims.simFor(numbers)))
        val action = app.calls.plan(number, channel, simId)
        val shell = app.recorder.shellReady()
        return when (val r = ExternalCall.route(action, shell, explicit = !via.isNullOrBlank())) {
            is ExternalCall.Route.Telecom -> {
                val out = app.calls.execute(r.action)
                if (out !is io.github.enricof64.eri.phone.data.PhoneCalls.Outcome.Placed) return false to "the phone refused the call"
                val sim = sims.firstOrNull { it.id == r.action.simId }?.let { SimPicker.short(it).ifBlank { it.label } }
                true to buildString {
                    append("call placed on cellular")
                    sim?.let { append(" (SIM ").append(it).append(')') }
                    if (r.action.fellBackFrom != null) append("; the contact's WhatsApp is not available on this phone")
                }
            }
            is ExternalCall.Route.ShellWhatsApp -> {
                val row = app.provider.voipRowUri(r.action.dataId).toString()
                val mime = app.provider.mimeOf(r.action.dataId) ?: return false to ExternalCall.NO_CALL_ROW
                if (app.recorder.openWhatsAppCall(row, mime, r.action.packageName)) {
                    true to (if (r.action.packageName == "com.whatsapp.w4b") "WhatsApp Business call started" else "WhatsApp call started")
                } else false to ExternalCall.NEEDS_SHIZUKU
            }
            is ExternalCall.Route.Fail -> false to r.reason
        }
    }

    companion object {
        const val ACTION = "io.github.enricof64.eri.action.PLACE_CALL"
        const val EXTRA_NUMBER = "number"
        const val EXTRA_VIA = "via"
        private const val TAG = "EriPlaceCall"
    }
}
