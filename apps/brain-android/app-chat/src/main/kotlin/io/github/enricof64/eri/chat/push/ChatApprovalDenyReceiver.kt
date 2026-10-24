package io.github.enricof64.eri.chat.push

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.launch

/**
 * «Nega» on an approval notification: no unlock (denying runs nothing), the
 * decision with the profile that received the push, then the outcome. Not
 * exported: only our PendingIntent starts it.
 */
class ChatApprovalDenyReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(ChatApprovalActivity.EXTRA_ID)?.takeIf { ApprovalLogic.validId(it) } ?: return
        val nonce = intent.getStringExtra(ChatApprovalActivity.EXTRA_NONCE)?.takeIf { ApprovalLogic.validNonce(it) } ?: return
        val profileId = intent.getStringExtra(ChatApprovalActivity.EXTRA_PROFILE)
        val pending = goAsync()
        val ctx = context.applicationContext
        ctx.chatContainer.appScope.launch {
            val (title, body) = try {
                val api = ctx.chatContainer.sections(profileId) ?: throw BrainApiException(404, "no_profile", "")
                val r = api.decideApproval(id, ApprovalDecision.DENY, nonce)
                ctx.getString(R.string.approval_denied_title, r.text.ifBlank { "${r.verb} ${r.arg}" }) to
                    ctx.getString(R.string.approval_nothing_done)
            } catch (e: BrainApiException) {
                ctx.getString(R.string.approval_card_label) to ApprovalLogic.errorLabel(e.status, e.code)
            } catch (e: Exception) {
                ctx.getString(R.string.approval_card_label) to ApprovalLogic.errorLabel(0, null)
            }
            ChatNotifier.showOutcome(ctx, id, title, body, profileId)
            pending.finish()
        }
    }
}
