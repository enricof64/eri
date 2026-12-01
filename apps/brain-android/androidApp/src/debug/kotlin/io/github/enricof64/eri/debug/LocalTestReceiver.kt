// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.debug

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.SystemClock
import android.util.Log
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.local.LocalAssistant
import io.github.enricof64.eri.shared.assist.local.LocalFirst
import io.github.enricof64.eri.shared.assist.local.LocalModelRequest
import io.github.enricof64.eri.shared.assist.local.LocalOutcome
import io.github.enricof64.eri.shared.assist.local.LocalPrompt
import io.github.enricof64.eri.shared.assist.local.TurnOrigin
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import kotlinx.coroutines.launch

/**
 * SOLO debug: prova dei livelli 0-1 senza UI, senza profilo e senza server.
 *
 *   adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.LocalTestReceiver \
 *       --es text "timer di 3 minuti" [--ez offline true] [--ez raw true]
 *   adb logcat -s BrainLocalTest BrainLocal
 *
 * `raw`: chiama direttamente il modello locale col prompt vero e stampa l'uscita.
 * Le conferme (SMS, chiamate) sono SEMPRE rifiutate: la prova non manda niente.
 */
class LocalTestReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val text = intent.getStringExtra("text") ?: return
        val offline = intent.getBooleanExtra("offline", false)
        val raw = intent.getBooleanExtra("raw", false)
        val app = context.container
        app.appScope.launch {
            val t0 = SystemClock.elapsedRealtime()
            try {
                if (raw) {
                    val specs = app.deviceAgent.specs()
                    val out = app.localModels.model.generate(
                        LocalModelRequest(LocalPrompt.system(specs, !offline), LocalPrompt.user(text, null), LocalPrompt.schema(specs.map { it.name })),
                    )
                    Log.i(TAG, "MISURA_P4 raw ${SystemClock.elapsedRealtime() - t0} ms backend=${app.localModels.model.backend} load=${app.localModels.model.lastLoadMs} gen=${app.localModels.model.lastGenerateMs} «$text» → $out")
                    return@launch
                }
                val lf = LocalFirst(LocalAssistant(app.deviceAgent, app.localModels.model), online = { !offline })
                val deny = ConfirmationPrompt { a -> Log.i(TAG, "conferma rifiutata (prova): ${a.name} ${a.args}"); false }
                val out = lf.run(text, TurnOrigin.TYPED, deny)
                val ms = SystemClock.elapsedRealtime() - t0
                when (out) {
                    is LocalOutcome.Handled -> Log.i(
                        TAG,
                        "MISURA_P4 L${out.reply.tier.level} ${out.reply.reason} ${ms} ms (locale ${out.reply.ms} ms, modello ${out.reply.modelMs}) «$text» → ${out.reply.text} " +
                            out.reply.actions.joinToString { "${it.action.name}${it.action.args} ok=${it.ok} ${it.detail}" },
                    )
                    is LocalOutcome.Escalate -> Log.i(TAG, "MISURA_P4 L${out.tier.level} ${out.reason} ${ms} ms «$text» → al server")
                }
            } catch (e: Exception) {
                Log.e(TAG, "prova fallita «$text»: $e", e)
            }
        }
    }

    companion object {
        const val TAG = "BrainLocalTest"
    }
}
