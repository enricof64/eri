// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.util.Log
import io.github.enricof64.eri.MainActivity

/**
 * Il microfono del widget «ERI rapido» (ERI Chat): apre la pillola dell'Assist
 * come il tasto laterale, se Second Brain è l'assistente attivo; altrimenti
 * apre Second Brain sulla scheda ERI (`brain://eri`). Nessuna interfaccia sua.
 * Esportata dietro il permesso di firma della famiglia.
 */
class AssistLaunchActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // SPEC §189.30: ERI Telefono opens the pill with its calls/contacts profile
        val forPhone = PillRequest.offer(intent?.getStringExtra(PillRequest.EXTRA_PROFILE),
            intent?.getStringExtra(PillRequest.EXTRA_NUMBER), android.os.SystemClock.elapsedRealtime())
        if (forPhone) Log.i(BrainVoiceInteractionService.TAG, "widget: pillola con profilo")
        if (BrainVoiceInteractionService.isActive()) {
            Log.i(BrainVoiceInteractionService.TAG, "widget: apro l'Assist")
            BrainVoiceInteractionService.reopen()
        } else {
            Log.i(BrainVoiceInteractionService.TAG, "widget: Second Brain non è l'assistente attivo, apro la scheda ERI")
            startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse("brain://eri"), this, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        }
        finish()
    }
}
