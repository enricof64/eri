package io.github.enricof64.eri.approvals

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.launch

/**
 * «Nega» sulla notifica di approvazione: nessuno sblocco richiesto (negare
 * non esegue nulla), `POST /v1/app/approvals/{id}` con `deny` e il nonce
 * della notifica, poi la notifica dice com'è andata. Non esportato: lo lancia
 * solo il nostro PendingIntent.
 */
class ApprovalDenyReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(ApprovalActivity.EXTRA_ID)?.takeIf { ApprovalLogic.validId(it) } ?: return
        val nonce = intent.getStringExtra(ApprovalActivity.EXTRA_NONCE)?.takeIf { ApprovalLogic.validNonce(it) } ?: return
        val profileId = intent.getStringExtra(ApprovalActivity.EXTRA_PROFILE)
        val pending = goAsync()
        val ctx = context.applicationContext
        ctx.container.appScope.launch {
            val (title, body) = try {
                val api = ApprovalsCore.api(ctx, profileId) ?: error("profilo non trovato")
                val r = api.decideApproval(id, ApprovalDecision.DENY, nonce)
                "Negato: ${r.text.ifBlank { "${r.verb} ${r.arg}" }}" to "Non è stato eseguito nulla."
            } catch (e: BrainApiException) {
                Log.w(ApprovalsCore.TAG, "nega fallito per $id: ${e.status} ${e.code}")
                "Approvazione" to ApprovalLogic.errorLabel(e.status, e.code)
            } catch (e: Exception) {
                Log.w(ApprovalsCore.TAG, "nega fallito per $id: ${e.message}")
                "Approvazione" to "Non sono riuscito a negare: ${e.message ?: "errore"}. Riprova dall'app."
            }
            ApprovalsCore.showOutcome(ctx, id, title, body, profileId)
            pending.finish()
        }
    }
}
