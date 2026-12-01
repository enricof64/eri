// SPDX-License-Identifier: AGPL-3.0-only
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
 *
 * Quando ERI Telefono è il dialer predefinito ([CallHandoff]) SOLO la scheda
 * si salta per questa chiamata: ERI Telefono ha la propria scheda contatto
 * nativa, quindi quella qui sopra sarebbe doppione sopra doppione.
 *
 * La scansione delle registrazioni ([CallsWork.scanSoon]) NON si tocca: legge
 * la cartella di ShizuCallRecorder (un'app terza, non ERI Telefono — vedi
 * [CallsSettingsCard]'s INITIAL_TREE), che registra per conto suo a prescindere
 * da quale dialer sia predefinito. Il registratore sperimentale di ERI
 * Telefono ([io.github.enricof64.eri.phone.recording.CallRecorderService], spento
 * di default) è una pipeline del tutto diversa: file privati, upload diretto —
 * nessuna sovrapposizione di cartella con questo scanner. Se un giorno
 * qualcuno accende ENTRAMBI i registratori per la stessa chiamata, il server
 * riceve due file con nomi diversi (nessuna deduplica per nome li riconosce
 * come lo stesso doppione): rischio noto, non risolto qui.
 *
 * L'interruttore dell'utente non si tocca mai qui: si legge il dialer
 * predefinito a ogni chiamata, non si spegne/riaccende `cardEnabled`.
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
            val deferToEriTelefono = CallHandoff.eriTelefonoHandlesCalls(context)
            when (state) {
                TelephonyManager.EXTRA_STATE_RINGING -> {
                    ringing = true
                    if (number != null && s.cardEnabled && !deferToEriTelefono) CallerCard.show(context, number, CallDirection.IN)
                }
                TelephonyManager.EXTRA_STATE_OFFHOOK -> {
                    if (!ringing && number != null && s.cardEnabled && !deferToEriTelefono) CallerCard.show(context, number, CallDirection.OUT)
                }
                TelephonyManager.EXTRA_STATE_IDLE -> {
                    // Idempotente (il doppio broadcast, o un processo nuovo che non sa
                    // dello stato prima): chiudere e riaccodare la scansione UNICA non costa nulla.
                    ringing = false
                    CallerCard.hide(context)
                    // NON gated su deferToEriTelefono: ShizuCallRecorder registra per
                    // conto suo, a prescindere dal dialer predefinito (vedi sopra).
                    if (s.importEnabled) CallsWork.scanSoon(context, delaySeconds = 20)
                    if (changed) Log.i(CallsCore.TAG, "chiamata finita")
                }
            }
            lastState = state
        }
    }
}
