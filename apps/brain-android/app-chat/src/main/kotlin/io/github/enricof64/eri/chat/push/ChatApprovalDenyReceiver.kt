// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.push

import android.content.Context
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.core.push.BaseApprovalDenyReceiver
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.net.BrainApiException

/**
 * «Nega» on an approval notification: no unlock (denying runs nothing), the
 * decision with the profile that received the push, then the outcome. Not
 * exported: only our PendingIntent starts it. The flow is in [BaseApprovalDenyReceiver].
 */
class ChatApprovalDenyReceiver : BaseApprovalDenyReceiver() {
    override val extraId = ChatApprovalActivity.EXTRA_ID
    override val extraNonce = ChatApprovalActivity.EXTRA_NONCE
    override val extraProfile = ChatApprovalActivity.EXTRA_PROFILE

    override fun scope(ctx: Context) = ctx.chatContainer.appScope

    override suspend fun deny(ctx: Context, id: String, nonce: String, profileId: String?): Pair<String, String> {
        val api = ctx.chatContainer.sections(profileId) ?: throw BrainApiException(404, "no_profile", "")
        val r = api.decideApproval(id, ApprovalDecision.DENY, nonce)
        return ctx.getString(R.string.approval_denied_title, r.text.ifBlank { "${r.verb} ${r.arg}" }) to
            ctx.getString(R.string.approval_nothing_done)
    }

    override fun refused(ctx: Context, id: String, e: BrainApiException) =
        ctx.getString(R.string.approval_card_label) to ApprovalLogic.errorLabel(e.status, e.code)

    override fun failed(ctx: Context, id: String, e: Exception) =
        ctx.getString(R.string.approval_card_label) to ApprovalLogic.errorLabel(0, null)

    override fun showOutcome(ctx: Context, id: String, title: String, body: String, profileId: String?) =
        ChatNotifier.showOutcome(ctx, id, title, body, profileId)
}
