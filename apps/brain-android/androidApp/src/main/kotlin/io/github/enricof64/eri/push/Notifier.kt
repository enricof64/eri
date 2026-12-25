// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.push

import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.containerOrNull
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.net.toUri
import io.github.enricof64.eri.MainActivity
import io.github.enricof64.eri.R
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.ChannelMigration
import io.github.enricof64.eri.shared.push.PushChannel
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.NotificationGate
import io.github.enricof64.eri.shared.push.NotificationSweep
import io.github.enricof64.eri.shared.push.NotifyDecision
import io.github.enricof64.eri.shared.push.RecentPushes
import io.github.enricof64.eri.core.designsystem.R as DS

/**
 * Canali e notifiche. I canali (Assist, Approvazioni, Allarmi, Promemoria, Sistema) si creano
 * all'avvio dell'app: così compaiono nelle impostazioni di Android anche prima
 * della prima notifica, e l'utente può silenziarli uno per uno.
 */
object Notifier {
    private const val TAG = "BrainPush"
    /** The orb's lilac: accent of every notification (the small icon itself is an alpha mask). */
    const val ORB_ACCENT = 0xFFB3A6FF.toInt()
    private val recent = RecentPushes()

    /** The full-colour ERI orb v2, for large icons and the conversation avatar. */
    fun orbIcon(context: Context): androidx.core.graphics.drawable.IconCompat =
        androidx.core.graphics.drawable.IconCompat.createWithResource(context, DS.drawable.eri_orb_color)

    /** Clears the notification of a conversation (or of the Assist) now on screen. */
    fun clearConversation(context: Context, key: String) {
        NotificationManagerCompat.from(context).cancel(NotificationGate.conversationNotificationId(key))
    }

    /**
     * Archive rows read or deleted in the app ([ids], all when null): their notifications leave the drawer, and with them the
     * launcher badge. [cutoff]: a push posted after the request left is news and stays.
     */
    fun clearArchive(context: Context, ids: Set<String>?, cutoff: Long) {
        AppNotifications.sweep(context) { NotificationSweep.archiveRead(it, ids, cutoff) }
    }

    /** The server's unread list against the drawer (app start/return, after a push): what is no longer unread goes. */
    fun clearAgainstUnread(context: Context, unreadIds: Set<String>, complete: Boolean, cutoff: Long) {
        AppNotifications.sweep(context) { NotificationSweep.archiveAgainstUnread(it, unreadIds, complete, cutoff) }
    }

    fun createChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        PushChannel.entries.forEach { ch ->
            val high = ch.importance == ChannelImportance.HIGH
            val ch2 = NotificationChannel(ch.id, ch.label, importanceOf(ch.importance)).apply {
                description = ch.description
                // An alerting channel (sound + vibration) is what One UI and
                // stock Android need to show a heads-up popup.
                if (high) enableVibration(true)
            }
            // Versioned ids (PushChannel): carry over sound/vibration and a
            // BLOCKED state from the old channel, never a lowered importance
            // (Android would not let the app raise it again: ChannelMigration).
            ch.legacyIds.forEach { oldId ->
                val old = nm.getNotificationChannel(oldId) ?: return@forEach
                if (nm.getNotificationChannel(ch.id) == null) {
                    val d = ChannelMigration.decide(ChannelMigration.Old(
                        importance = old.importance,
                        userSetImportance = old.hasUserSetImportance(),
                        userSetSound = old.hasUserSetSound(),
                        vibrates = old.shouldVibrate(),
                        // Android has no public "user set vibration" flag: an old
                        // channel without vibration is not proof of a choice
                        userSetVibration = false,
                    ))
                    d.importance?.let { ch2.importance = it }
                    d.vibrate?.let { ch2.enableVibration(it) }
                    if (d.copySound) ch2.setSound(old.sound, old.audioAttributes)
                }
                nm.deleteNotificationChannel(oldId)
                Log.i(TAG, "notification channel $oldId -> ${ch.id}")
            }
            nm.createNotificationChannel(ch2)
        }
    }

    /** One row of the «Canali» list in settings: what Android says now vs what the app wants. */
    data class ChannelState(val channel: PushChannel, val importance: Int, val wanted: Int, val exists: Boolean) {
        val tooQuiet: Boolean get() = !exists || ChannelMigration.belowWanted(importance, wanted)
    }

    fun channelStates(context: Context): List<ChannelState> {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return emptyList()
        return PushChannel.entries.map { ch ->
            val c = nm.getNotificationChannel(ch.id)
            ChannelState(ch, c?.importance ?: NotificationManager.IMPORTANCE_NONE, importanceOf(ch.importance), c != null)
        }
    }

    /** The system settings page of one channel (where the user can raise it). */
    fun channelSettingsIntent(context: Context, channelId: String): Intent =
        Intent(android.provider.Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
            .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, context.packageName)
            .putExtra(android.provider.Settings.EXTRA_CHANNEL_ID, channelId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    fun importanceOf(i: ChannelImportance): Int = AppNotifications.importanceOf(i)

    /** Implicit before Android 13 (see [AppNotifications.hasPermission]). */
    fun hasPermission(context: Context): Boolean = AppNotifications.hasPermission(context)

    fun canNotify(context: Context): Boolean = AppNotifications.canNotify(context)

    /**
     * L'intent che apre l'app sul deep link (o su «Oggi»). Con `notificationId`
     * (id nell'archivio delle notifiche) l'app la segna come letta all'apertura.
     */
    fun openIntent(context: Context, deepLink: String?, notificationId: String? = null): Intent =
        Intent(Intent.ACTION_VIEW, (deepLink ?: "brain://today").toUri(), context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .also { i -> notificationId?.let { i.putExtra(io.github.enricof64.eri.inbox.Inbox.EXTRA_NOTIFICATION_ID, it) } }

    fun show(context: Context, msg: PushMessage, profileName: String?, profileId: String? = null) {
        if (!canNotify(context)) {
            Log.i(TAG, "notifica scartata: permesso POST_NOTIFICATIONS assente o notifiche spente")
            return
        }
        // P9 ops: richiesta di approvazione (tasti Approva/Nega) ed esito, che
        // sostituisce la domanda. Decise col profilo che ha ricevuto il push.
        val approval = msg.approval
        if (msg.isApprovalRequest && approval != null) {
            io.github.enricof64.eri.approvals.ApprovalsCore.showRequest(context, msg.title, msg.body, approval, profileId, profileName)
            return
        }
        if (msg.isApprovalResult && approval != null) {
            // app on screen: the card there shows the answer; the question leaves the drawer instead of turning into a notice
            if (BrainFocus.focus.foreground) {
                NotificationManagerCompat.from(context).cancel(io.github.enricof64.eri.shared.model.ApprovalLogic.notificationId(approval.id))
                return
            }
            io.github.enricof64.eri.approvals.ApprovalsCore.showOutcome(context, approval.id, msg.title, msg.body, profileId)
            return
        }
        // the same message twice (ntfy redelivery, two sources): once only
        if (!synchronized(recent) { recent.firstTime(NotificationGate.dedupeKey(msg)) }) {
            Log.i(TAG, "duplicate push dropped")
            return
        }
        when (BrainFocus.focus.decide(msg.deepLink)) {
            NotifyDecision.SUPPRESS -> {
                Log.i(TAG, "push about the conversation on screen: not notified")
                return
            }
            NotifyDecision.IN_APP -> {
                inAppCue(context, msg.title.ifBlank { msg.body })
                return
            }
            NotifyDecision.SHOW -> Unit
        }
        // one notification per conversation: a new answer replaces the previous one
        val id = NotificationGate.notificationId(msg) ?: (System.currentTimeMillis() and 0x7fffffff).toInt()
        // SPEC §176: a leave-time alert opens the maps app on the destination («Portami lì»)
        val nav = io.github.enricof64.eri.shared.places.NavigateLink.parse(msg.deepLink)
        val pi = PendingIntent.getActivity(
            context, id, nav?.let { navigateIntent(it) } ?: openIntent(context, msg.openLink, msg.notificationId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = NotificationCompat.Builder(context, msg.channel.id)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setColor(ORB_ACCENT)
            .setContentTitle(msg.title.ifBlank { "ERI Brain" })
            .setContentText(msg.body)
            .setStyle(
                if (NotificationGate.conversationKey(msg.deepLink) != null) conversationStyle(context, msg, profileId)
                else NotificationCompat.BigTextStyle().bigText(msg.body),
            )
            .also { if (msg.channel == PushChannel.ASSIST) it.setLargeIcon(orbIcon(context).toIcon(context)) }
            .setSubText(profileName)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setCategory(
                when (msg.channel) {
                    PushChannel.ASSIST -> NotificationCompat.CATEGORY_MESSAGE
                    PushChannel.REMINDER -> NotificationCompat.CATEGORY_REMINDER
                    PushChannel.SYSTEM -> NotificationCompat.CATEGORY_STATUS
                    PushChannel.APPROVAL -> NotificationCompat.CATEGORY_REMINDER
                    PushChannel.ALERT -> NotificationCompat.CATEGORY_ERROR
                },
            )
            // pre-O fallback of the channel importance (minSdk is 31, kept for consistency)
            .setPriority(if (msg.channel.importance == ChannelImportance.HIGH) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .also { addCallUndo(context, it, msg, id, profileId) }
            .also { addContinueInChat(context, it, msg, id) }
            .also { addOpenCode(context, it, msg, id) }
            .also { b -> nav?.let { b.addAction(0, "Portami lì", pi) } }
            // what it stands for, so reading it in the app can take it out of the drawer (the launcher badge counts the drawer)
            .also { AppNotifications.stamp(it, NotificationGate.stampKey(msg), msg.notificationId) }
        // generic on the lock screen, the real text once unlocked (SPEC §769)
        AppNotifications.postLocked(context, id, n, TAG, fullOnLock = msg.fullOnLock)
    }

    /** Any maps app (`geo:`), no Google Maps required (same link as the `navigate` phone tool). */
    fun navigateIntent(t: io.github.enricof64.eri.shared.places.NavigateLink.Target): Intent =
        Intent(Intent.ACTION_VIEW, io.github.enricof64.eri.shared.device.Navigation.geoUri(t.lat, t.lon, t.label).toUri())
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    /** ERI's answer as a conversation: the orb in colour as ERI's avatar. */
    private fun conversationStyle(context: Context, msg: PushMessage, profileId: String?): NotificationCompat.MessagingStyle {
        val eri = androidx.core.app.Person.Builder().setName(context.containerOrNull?.profiles?.assistantName(profileId) ?: "ERI").setIcon(orbIcon(context)).setBot(true).build()
        val me = androidx.core.app.Person.Builder().setName("Tu").build()
        return NotificationCompat.MessagingStyle(me)
            .setConversationTitle(msg.title.ifBlank { null })
            .addMessage(msg.body.ifBlank { msg.title }, System.currentTimeMillis(), eri)
    }

    /** App on screen, another page: a toast instead of a heads-up. */
    private fun inAppCue(context: Context, text: String) {
        if (text.isBlank()) return
        val app = context.applicationContext
        android.os.Handler(android.os.Looper.getMainLooper()).post {
            android.widget.Toast.makeText(app, text.take(120), android.widget.Toast.LENGTH_SHORT).show()
        }
    }

    /**
     * An answer that lives in a conversation (`brain://chat/<id>`, e.g. "ERI ha
     * risposto") gets "Continue in <chat app>": [ContinueInChatActivity] asks for
     * the unlock if needed, then opens the chat app (or says where to get it).
     */
    private fun addContinueInChat(context: Context, b: NotificationCompat.Builder, msg: PushMessage, notifId: Int) {
        val cid = io.github.enricof64.eri.shared.nav.ChatLink.conversationId(msg.deepLink) ?: return
        val pi = PendingIntent.getActivity(
            context, notifId, io.github.enricof64.eri.chat.ContinueInChatActivity.intent(context, cid),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val label = context.getString(R.string.continue_in_chat, context.getString(R.string.chat_app_name))
        b.addAction(
            NotificationCompat.Action.Builder(0, label, pi)
                // from the lock screen: the system asks for the unlock before running it
                .setAuthenticationRequired(true)
                .build(),
        )
    }

    /**
     * ERI Code P3: a notification of a Code session (`brain://code/<sid>`: end of
     * a run, stop, error, budget) gets «Apri», which opens the session in the chat
     * app like a tap does (MainActivity → ChatHandoff.openCode).
     */
    private fun addOpenCode(context: Context, b: NotificationCompat.Builder, msg: PushMessage, notifId: Int) {
        val sid = CodeOpenAction.sessionOf(msg) ?: return
        val link = CodeOpenAction.link(sid) ?: return
        val pi = PendingIntent.getActivity(
            context, CodeOpenAction.notificationRequestCode(notifId), openIntent(context, link, msg.notificationId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        b.addAction(0, context.getString(R.string.notification_open_code), pi)
    }

    /**
     * P7: «Chiamata salvata in Monica» (deep link `brain://calls/<id>`) porta il
     * tasto «Annulla», che toglie nota/attività e voce del diario senza aprire l'app.
     */
    private fun addCallUndo(context: Context, b: NotificationCompat.Builder, msg: PushMessage, notifId: Int, profileId: String?) {
        val route = io.github.enricof64.eri.shared.nav.BrainRoute.parse(msg.deepLink) as? io.github.enricof64.eri.shared.nav.BrainRoute.Calls ?: return
        val callId = route.id ?: return
        val i = Intent(context, io.github.enricof64.eri.calls.CallUndoReceiver::class.java)
            .putExtra(io.github.enricof64.eri.calls.CallUndoReceiver.EXTRA_CALL_ID, callId)
            .putExtra(io.github.enricof64.eri.calls.CallUndoReceiver.EXTRA_NOTIF_ID, notifId)
            .putExtra(io.github.enricof64.eri.calls.CallUndoReceiver.EXTRA_PROFILE, profileId)
        val pi = PendingIntent.getBroadcast(context, callId.hashCode(), i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        b.addAction(0, "Annulla", pi)
    }
}
