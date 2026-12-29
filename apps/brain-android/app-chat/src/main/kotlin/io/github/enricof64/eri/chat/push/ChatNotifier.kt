// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.push

import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.chat.chatContainerOrNull
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.net.toUri
import io.github.enricof64.eri.chat.MainActivity
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalPush
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.NotificationGate
import io.github.enricof64.eri.shared.push.NotificationSweep
import io.github.enricof64.eri.shared.push.NotifyDecision
import io.github.enricof64.eri.shared.push.RecentPushes
import io.github.enricof64.eri.core.designsystem.R as DS

/**
 * ERI Chat's notifications: channels ([ChatPushChannel]), «ERI ha risposto»
 * and Code notifications that open the conversation/session, and approval
 * requests with «Nega» / «Approva» (the latter after the unlock).
 */
object ChatNotifier {
    private const val TAG = "ChatPush"
    /** The orb's lilac: accent of the notifications (the small icon itself is an alpha mask). */
    private const val ORB_ACCENT = 0xFFB3A6FF.toInt()
    private val recent = RecentPushes()
    /** Stamp of a notification about no conversation (see [clearGeneral]). */
    private const val OTHER_KEY = "other"

    private fun orbIcon(context: Context) =
        androidx.core.graphics.drawable.IconCompat.createWithResource(context, DS.drawable.eri_orb_color)

    /** Clears the notification of a conversation now on screen. */
    fun clearConversation(context: Context, conversationId: String) {
        NotificationManagerCompat.from(context).cancel(NotificationGate.conversationNotificationId(conversationId))
    }

    /** A Code session (`code:<id>`) or conversation the user opened: everything the drawer holds about it goes. */
    fun clearKey(context: Context, key: String) {
        AppNotifications.sweep(context) { NotificationSweep.conversationOpened(it, key) }
    }

    /**
     * The conversations the app lists ([known]) and the ones it shows as unread ([unread]): the drawer keeps only the latter.
     * ERI Chat's «read» is per device (SeenStore), so this lines the badge up with the dots the user sees.
     */
    fun clearRead(context: Context, known: Set<String>, unread: Set<String>) {
        AppNotifications.sweep(context) { NotificationSweep.conversationsRead(it, known, unread) }
    }

    /**
     * App brought to the foreground: what the drawer holds that is about no conversation (a ticket, a task, an outcome) is not
     * something this app can show as unread, so it cannot stay counting in the badge after the user opened the app.
     * Approval requests wait for an answer and keep their own timeout.
     */
    fun clearGeneral(context: Context) {
        AppNotifications.sweep(context) { all -> all.filter { it.key == OTHER_KEY } }
    }

    fun createChannels(context: Context) {
        AppNotifications.createChannels(context, ChatPushChannel.entries.map { ch ->
            val (name, desc) = when (ch) {
                ChatPushChannel.ANSWERS -> R.string.notif_channel_answers to R.string.notif_channel_answers_desc
                ChatPushChannel.APPROVALS -> R.string.notif_channel_approvals to R.string.notif_channel_approvals_desc
                ChatPushChannel.OTHER -> R.string.notif_channel_other to R.string.notif_channel_other_desc
            }
            AppNotifications.Channel(ch.id, context.getString(name), context.getString(desc), ch.importance)
        })
    }

    fun hasPermission(context: Context): Boolean = AppNotifications.hasPermission(context)

    fun canNotify(context: Context): Boolean = AppNotifications.canNotify(context)

    private fun openIntent(context: Context, link: String): Intent =
        Intent(Intent.ACTION_VIEW, link.toUri(), context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)

    fun show(context: Context, msg: PushMessage, profileId: String?, profileName: String?) {
        if (!canNotify(context)) {
            Log.i(TAG, "notification dropped: no permission or notifications off")
            return
        }
        // the same message twice (ntfy redelivery, two sources): once only
        if (!synchronized(recent) { recent.firstTime(NotificationGate.dedupeKey(msg)) }) {
            Log.i(TAG, "duplicate push dropped")
            return
        }
        val approval = msg.approval
        if (msg.isApprovalRequest && approval != null) { showRequest(context, msg.title, msg.body, approval, profileId, profileName); return }
        if (msg.isApprovalResult && approval != null) {
            // app on screen: the card there shows the answer; the question leaves the drawer instead of turning into a notice
            if (ChatFocus.focus.foreground) { NotificationManagerCompat.from(context).cancel(ApprovalLogic.notificationId(approval.id)); return }
            showOutcome(context, approval.id, msg.title, msg.body, profileId); return
        }
        when (ChatFocus.focus.decide(msg.deepLink)) {
            NotifyDecision.SUPPRESS -> {
                // the conversation is on screen: it shows the answer itself
                Log.i(TAG, "push about the conversation on screen: not notified")
                NotificationGate.conversationKey(msg.deepLink)?.let(ChatFocus::requestRefresh)
                return
            }
            NotifyDecision.IN_APP -> {
                inAppCue(context, msg.title.ifBlank { msg.body })
                return
            }
            NotifyDecision.SHOW -> Unit
        }
        val ch = ChatPushChannel.forMessage(msg.type, msg.priorityHint, msg.deepLink)
        // one notification per conversation: a new answer replaces the previous one
        val id = NotificationGate.notificationId(msg) ?: (System.currentTimeMillis() and 0x7fffffff).toInt()
        // only the chat's own links: anything else opens the app
        val link = msg.deepLink?.takeIf { it.startsWith("brain://chat") || it.startsWith("brain://code/") || isProjectsLink(it) } ?: "brain://chat"
        val pi = PendingIntent.getActivity(context, id, openIntent(context, link),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = NotificationCompat.Builder(context, ch.id)
            .setSmallIcon(R.drawable.ic_stat_chat)
            .setColor(ORB_ACCENT)
            .setContentTitle(msg.title.ifBlank { context.getString(R.string.app_name) })
            .setContentText(msg.body)
            .setStyle(
                if (link.startsWith("brain://chat/")) conversationStyle(context, msg, profileId)
                else NotificationCompat.BigTextStyle().bigText(msg.body),
            )
            .setLargeIcon(orbIcon(context).toIcon(context))
            .setSubText(profileName)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setCategory(if (ch == ChatPushChannel.ANSWERS) NotificationCompat.CATEGORY_MESSAGE else NotificationCompat.CATEGORY_STATUS)
            .setPriority(if (ch.importance == ChannelImportance.HIGH) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
        // SPEC §48: a notification about one conversation (a follow-up check,
        // a detached answer) also says «Apri», like an approval does
        if (link.startsWith("brain://chat/")) {
            b.addAction(0, context.getString(R.string.approval_open), pi)
            // «Mark read»: clears the dot and the notification without opening the app (a reply is typed in the conversation, one tap away)
            io.github.enricof64.eri.shared.nav.ChatLink.conversationId(link)?.let { cid ->
                val read = PendingIntent.getBroadcast(context, id + 1,
                    Intent(context, ChatMarkReadReceiver::class.java)
                        .putExtra(ChatMarkReadReceiver.EXTRA_CONVERSATION, cid)
                        .putExtra(ChatMarkReadReceiver.EXTRA_PROFILE, profileId)
                        .putExtra(ChatMarkReadReceiver.EXTRA_NOTIF, id),
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                b.addAction(0, context.getString(R.string.notif_mark_read), read)
            }
        }
        // what it stands for: opening or reading it elsewhere takes it out of the drawer (the launcher badge counts the drawer)
        AppNotifications.stamp(b, NotificationGate.stampKey(msg) ?: OTHER_KEY, msg.notificationId)
        // generic on the lock screen, the real text once unlocked (SPEC §769)
        AppNotifications.postLocked(context, id, b, TAG, fullOnLock = msg.fullOnLock)
    }

    /** ERI's answer as a conversation: the orb in colour as ERI's avatar. */
    private fun conversationStyle(context: Context, msg: PushMessage, profileId: String?): NotificationCompat.MessagingStyle {
        val eri = androidx.core.app.Person.Builder().setName(context.chatContainerOrNull?.profiles?.assistantName(profileId) ?: "ERI").setIcon(orbIcon(context)).setBot(true).build()
        val me = androidx.core.app.Person.Builder().setName(context.getString(R.string.notif_you)).build()
        return NotificationCompat.MessagingStyle(me)
            .setConversationTitle(msg.title.ifBlank { null })
            .addMessage(msg.body.ifBlank { msg.title }, System.currentTimeMillis(), eri)
    }

    /** App on screen, another conversation: a toast instead of a heads-up. */
    private fun inAppCue(context: Context, text: String) {
        if (text.isBlank()) return
        val app = context.applicationContext
        android.os.Handler(android.os.Looper.getMainLooper()).post {
            android.widget.Toast.makeText(app, text.take(120), android.widget.Toast.LENGTH_SHORT).show()
        }
    }

    fun showRequest(context: Context, title: String, body: String, a: ApprovalPush, profileId: String?, profileName: String?) {
        if (!canNotify(context)) return
        val nid = ApprovalLogic.notificationId(a.id)
        val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        // distinct request codes: Android would merge identical PendingIntents
        val approve = PendingIntent.getActivity(context, nid + 1,
            ChatApprovalActivity.intent(context, a.id, a.nonce, profileId, title), flags)
        val deny = PendingIntent.getBroadcast(context, nid + 2,
            Intent(context, ChatApprovalDenyReceiver::class.java)
                .putExtra(ChatApprovalActivity.EXTRA_ID, a.id)
                .putExtra(ChatApprovalActivity.EXTRA_NONCE, a.nonce)
                .putExtra(ChatApprovalActivity.EXTRA_PROFILE, profileId), flags)
        // the conversation (or Code session) that asked: tap and «Apri» lead there
        val open = io.github.enricof64.eri.shared.nav.ChatLink.approvalOpenLink(a.openLink)
            ?.let { PendingIntent.getActivity(context, nid, openIntent(context, it), flags) }
        val tap = open ?: approve
        val leftMs = a.expires * 1000 - System.currentTimeMillis()
        val b = NotificationCompat.Builder(context, ChatPushChannel.APPROVALS.id)
            .setSmallIcon(R.drawable.ic_stat_chat)
            .setColor(ORB_ACCENT)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setSubText(profileName)
            .setContentIntent(tap)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setAutoCancel(false)
        // a truncated card has no nonce in the push (the server leaves it out): no Approve/Deny from the notification, only «Open»
        if (a.actionable) {
            b.addAction(0, context.getString(R.string.code_deny), deny)
            b.addAction(0, context.getString(R.string.code_approve), approve)
        }
        open?.let { b.addAction(0, context.getString(R.string.approval_open), it) }
        if (leftMs > 0) b.setTimeoutAfter(leftMs)
        AppNotifications.postLocked(context, nid, b, TAG, io.github.enricof64.eri.core.push.LockScreen.Kind.APPROVAL)
    }

    /** The outcome replaces the request (same id). [body] is the server's summary, never raw JSON. */
    fun showOutcome(context: Context, approvalId: String, title: String, body: String, profileId: String?) {
        if (!canNotify(context)) return
        val nid = ApprovalLogic.notificationId(approvalId)
        val b = NotificationCompat.Builder(context, ChatPushChannel.APPROVALS.id)
            .setSmallIcon(R.drawable.ic_stat_chat)
            .setColor(ORB_ACCENT)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(PendingIntent.getActivity(context, nid, openIntent(context, "brain://chat"),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            // an outcome nobody taps used to stay in the drawer (and in the launcher badge) for ever
            .setTimeoutAfter(NotificationSweep.OUTCOME_TIMEOUT_MS)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
        AppNotifications.postLocked(context, nid, b, TAG)
    }

    private fun timerReadyId(timerId: String) = ("clock-timer:" + timerId).hashCode()

    /**
     * SPEC §33.4: a timer the app could not put in the Clock while in the
     * background. The tap opens the chat (a user interaction: the app is then
     * in the foreground and starts the Clock for the time left). Without a tap
     * the server's end push is the alert.
     */
    fun showTimerReady(context: Context, timer: io.github.enricof64.eri.chat.conversation.PendingClockTimer, timeoutMs: Long) {
        if (!canNotify(context) || timeoutMs <= 0) return
        val nid = timerReadyId(timer.timerId)
        val link = timer.conversationId?.let { "brain://chat/$it" } ?: "brain://chat"
        val pi = PendingIntent.getActivity(context, nid, openIntent(context, link),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val label = timer.label ?: context.getString(R.string.timer_label)
        val b = NotificationCompat.Builder(context, ChatPushChannel.ANSWERS.id)
            .setSmallIcon(R.drawable.ic_stat_chat)
            .setContentTitle(context.getString(R.string.timer_ready_title, label))
            .setContentText(context.getString(R.string.timer_ready_body))
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setTimeoutAfter(timeoutMs)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
        post(context, nid, b)
    }

    fun cancelTimerReady(context: Context, timerId: String) {
        NotificationManagerCompat.from(context).cancel(timerReadyId(timerId))
    }

    private fun post(context: Context, id: Int, b: NotificationCompat.Builder) = AppNotifications.post(context, id, b, TAG)
}

/** SPEC §832: `brain://projects[/invites][?folder=<id>]` (an invitation or a shared-folder answer): the Projects area of this app. */
internal fun isProjectsLink(link: String): Boolean =
    io.github.enricof64.eri.shared.nav.BrainRoute.parse(link) is io.github.enricof64.eri.shared.nav.BrainRoute.Projects
