// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.approvals

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.core.push.BaseApprovalDenyReceiver
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.net.BrainApiException

/**
 * «Nega» sulla notifica di approvazione: nessuno sblocco richiesto (negare
 * non esegue nulla), `POST /v1/app/approvals/{id}` con `deny` e il nonce
 * della notifica, poi la notifica dice com'è andata. Non esportato: lo lancia
 * solo il nostro PendingIntent. Il flusso è in [BaseApprovalDenyReceiver].
 */
class ApprovalDenyReceiver : BaseApprovalDenyReceiver() {
    override val extraId = ApprovalActivity.EXTRA_ID
    override val extraNonce = ApprovalActivity.EXTRA_NONCE
    override val extraProfile = ApprovalActivity.EXTRA_PROFILE

    override fun scope(ctx: Context) = ctx.container.appScope

    override suspend fun deny(ctx: Context, id: String, nonce: String, profileId: String?): Pair<String, String> {
        val api = ApprovalsCore.api(ctx, profileId) ?: error(ctx.getString(R.string.approval_profile_missing))
        val r = api.decideApproval(id, ApprovalDecision.DENY, nonce)
        return ctx.getString(R.string.approval_denied_title, r.text.ifBlank { "${r.verb} ${r.arg}" }) to ctx.getString(R.string.approval_denied_body)
    }

    override fun refused(ctx: Context, id: String, e: BrainApiException): Pair<String, String> {
        Log.w(ApprovalsCore.TAG, "nega fallito per $id: ${e.status} ${e.code}")
        return ctx.getString(R.string.approval_notif_label) to ApprovalLogic.errorLabel(e.status, e.code)
    }

    override fun failed(ctx: Context, id: String, e: Exception): Pair<String, String> {
        Log.w(ApprovalsCore.TAG, "nega fallito per $id: ${e.message}")
        return ctx.getString(R.string.approval_notif_label) to ctx.getString(R.string.approval_deny_failed, e.message ?: ctx.getString(R.string.approval_unknown))
    }

    override fun showOutcome(ctx: Context, id: String, title: String, body: String, profileId: String?) =
        ApprovalsCore.showOutcome(ctx, id, title, body, profileId)
}
