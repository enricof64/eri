package io.github.enricof64.eri.calls

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.telephony.TelephonyManager
import android.util.Log
import io.github.enricof64.eri.shared.calls.CallDirection

/**
 * P7 — stato delle chiamate (PHONE_STATE), NON CallScreeningService: quel ruolo
 * è unico e lo tiene SpamBlocker.
 *
 * Con READ_PHONE_STATE + READ_CALL_LOG Android manda OGNI cambio di stato DUE
 * volte: una senza numero e una col numero. Qui:
 * - RINGING col numero → scheda (chiamata in arrivo);
 * - OFFHOOK senza RINGING prima, col numero → scheda (chiamata in uscita);
 * - IDLE → scheda chiusa e scansione delle registrazioni fra ~20 s (il
 *   registratore deve finire di scrivere il file).
 */
class CallStateReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != TelephonyManager.ACTION_PHONE_STATE_CHANGED) return
        val state = intent.getStringExtra(TelephonyManager.EXTRA_STATE) ?: return
        @Suppress("DEPRECATION")
        val number = intent.getStringExtra(TelephonyManager.EXTRA_INCOMING_NUMBER)?.takeIf { it.isNotBlank() }
        handle(context, state, number)
    }

    companion object {
        // Stato della chiamata in corso (il receiver è un oggetto nuovo a ogni broadcast).
        @Volatile private var lastState: String = TelephonyManager.EXTRA_STATE_IDLE
        @Volatile private var ringing = false

        fun handle(context: Context, state: String, number: String?) {
            val s = CallSettings.get(context)
            val changed = state != lastState
            when (state) {
                TelephonyManager.EXTRA_STATE_RINGING -> {
                    ringing = true
                    if (number != null && s.cardEnabled) CallerCard.show(context, number, CallDirection.IN)
                }
                TelephonyManager.EXTRA_STATE_OFFHOOK -> {
                    if (!ringing && number != null && s.cardEnabled) CallerCard.show(context, number, CallDirection.OUT)
                }
                TelephonyManager.EXTRA_STATE_IDLE -> {
                    // Idempotente (il doppio broadcast, o un processo nuovo che non sa
                    // dello stato prima): chiudere e riaccodare la scansione UNICA non costa nulla.
                    ringing = false
                    CallerCard.hide(context)
                    if (s.importEnabled) CallsWork.scanSoon(context, delaySeconds = 20)
                    if (changed) Log.i(CallsCore.TAG, "chiamata finita")
                }
            }
            lastState = state
        }
    }
}
