// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.approvals

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.push.CodeOpenAction
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalPush
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.push.PushChannel

/**
 * Approvazioni delle azioni sul server (P9 ops, 2026-10-07): la notifica con
 * «Approva» / «Nega», il client del profilo giusto e la notifica di esito.
 *
 * Regole che non dipendono dall'interfaccia:
 * - la richiesta si decide SEMPRE col profilo che ha ricevuto il push
 *   (istanza UnifiedPush = id del profilo), mai con quello attivo per caso;
 * - «Approva» passa SEMPRE da [ApprovalActivity], che chiede lo sblocco
 *   (biometria o PIN/sequenza) prima di chiamare il server;
 * - «Nega» non chiede nulla: negare non può fare danni.
 */
object ApprovalsCore {
    const val TAG = "BrainApproval"

    /** Exactly the profile that received the request; null if unknown or removed (no fallback to the active one). */
    fun profile(context: Context, profileId: String?): Profile? =
        io.github.enricof64.eri.shared.profile.ProfileBinding.exact(context.container.profiles.state.value, profileId)

    suspend fun api(context: Context, profileId: String?): SectionsApi? {
        val p = profile(context, profileId) ?: return null
        val token = context.container.profiles.token(p.id) ?: return null
        return SectionsApi(p.serverUrl, token, context.container.http)
    }

    fun detailIntent(context: Context, id: String, profileId: String?, nonce: String? = null, autoApprove: Boolean = false): Intent =
        Intent(context, ApprovalActivity::class.java)
            .putExtra(ApprovalActivity.EXTRA_ID, id)
            .putExtra(ApprovalActivity.EXTRA_PROFILE, profileId)
            .putExtra(ApprovalActivity.EXTRA_NONCE, nonce)
            .putExtra(ApprovalActivity.EXTRA_AUTO_APPROVE, autoApprove)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

    /** La domanda: heads-up sul canale «Approvazioni», tasti Approva/Nega, sparisce alla scadenza. */
    fun showRequest(context: Context, title: String, body: String, a: ApprovalPush, profileId: String?, profileName: String?) {
        if (!Notifier.canNotify(context)) return
        val nid = ApprovalLogic.notificationId(a.id)
        val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        // PendingIntent distinti (request code diversi): con lo stesso
        // codice Android li fonderebbe e «Nega» aprirebbe il dettaglio.
        val open = PendingIntent.getActivity(context, nid, detailIntent(context, a.id, profileId, a.nonce), flags)
        val approve = PendingIntent.getActivity(
            context, nid + 1, detailIntent(context, a.id, profileId, a.nonce, autoApprove = true), flags,
        )
        val deny = PendingIntent.getBroadcast(
            context, nid + 2,
            Intent(context, ApprovalDenyReceiver::class.java)
                .putExtra(ApprovalActivity.EXTRA_ID, a.id)
                .putExtra(ApprovalActivity.EXTRA_PROFILE, profileId)
                .putExtra(ApprovalActivity.EXTRA_NONCE, a.nonce),
            flags,
        )
        val leftMs = a.expires * 1000 - System.currentTimeMillis()
        val b = NotificationCompat.Builder(context, PushChannel.APPROVAL.id)
            .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setSubText(profileName)
            .setContentIntent(open)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setAutoCancel(false)
        // a truncated card has no nonce in the push (the server leaves it out): no Approve/Deny from the notification, only «Open»
        if (a.actionable) {
            b.addAction(0, context.getString(R.string.approval_deny), deny)
            b.addAction(0, context.getString(R.string.approval_approve), approve)
        }
        // ERI Code P3: an approval of a Code session also offers «Apri» (the session in the
        // chat app). «Approva» still goes through ApprovalActivity (unlock), «Nega» is unchanged.
        CodeOpenAction.sessionOf(a)?.let(CodeOpenAction::link)?.let { link ->
            val openSession = PendingIntent.getActivity(
                context, CodeOpenAction.approvalRequestCode(nid), Notifier.openIntent(context, link), flags,
            )
            b.addAction(0, context.getString(R.string.notification_open_code), openSession)
        }
        // Any agent's request from a chat: «Apri» continues in that conversation of the
        // chat app (unlock first, like «Continua in chat»), where the card has every detail.
        CodeOpenAction.conversationOf(a)?.let { cid ->
            val openChat = PendingIntent.getActivity(
                context, CodeOpenAction.approvalRequestCode(nid),
                io.github.enricof64.eri.chat.ContinueInChatActivity.intent(context, cid), flags,
            )
            b.addAction(
                NotificationCompat.Action.Builder(0, context.getString(R.string.notification_open_code), openChat)
                    .setAuthenticationRequired(true)
                    .build(),
            )
        }
        if (leftMs > 0) b.setTimeoutAfter(leftMs)
        post(context, nid, b, io.github.enricof64.eri.core.push.LockScreen.Kind.APPROVAL)
    }

    /** Esito (dal server o locale): sostituisce la domanda, niente tasti. */
    fun showOutcome(context: Context, approvalId: String, title: String, body: String, profileId: String? = null) {
        if (!Notifier.canNotify(context)) return
        val nid = ApprovalLogic.notificationId(approvalId)
        val open = PendingIntent.getActivity(
            context, nid, detailIntent(context, approvalId, profileId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val b = NotificationCompat.Builder(context, PushChannel.APPROVAL.id)
            .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            // an outcome nobody taps used to stay in the drawer (and in the launcher badge) for ever
            .setTimeoutAfter(io.github.enricof64.eri.shared.push.NotificationSweep.OUTCOME_TIMEOUT_MS)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
        post(context, nid, b)
    }

    private fun post(context: Context, id: Int, b: NotificationCompat.Builder, kind: io.github.enricof64.eri.core.push.LockScreen.Kind = io.github.enricof64.eri.core.push.LockScreen.Kind.GENERIC) =
        AppNotifications.postLocked(context, id, b, TAG, kind)
}
