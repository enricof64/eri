package io.github.enricof64.eri.messaggi.push

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import io.github.enricof64.eri.core.designsystem.R as DS
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.messaggi.MainActivity
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.str
import io.github.enricof64.eri.messaggi.messaggiContainer
import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * Builds and posts the Android notification for one Matrix push: two targeted REST calls (the
 * event itself, the room's name — never a full `/sync`, see [PushGatewayPayload]'s doc), with an
 * "other DM member" fallback duplicated in miniature from
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator] (that one needs a fully synced room
 * to do the same job — not worth starting the whole sync engine just to label one notification).
 *
 * The tap only opens the app with a [EXTRA_ROOM_ID] extra: which screen that leads to is a
 * router/navigation decision that belongs to another change (see that change's own scope on
 * `MainActivity`/`MessaggiApp.kt`) — nothing here reads this extra back.
 */
object MessaggiNotifier {
    const val EXTRA_ROOM_ID = "room_id"

    private const val TAG = "MessaggiPush"
    private const val GENERIC_TITLE = "ERI Messaggi"
    private const val GENERIC_BODY = "Nuovo messaggio"
    private const val BODY_MAX_LENGTH = 200
    private val BRIDGE_SUFFIX = Regex("""\s*\((WA|SMS|RCS)\)\s*$""", RegexOption.IGNORE_CASE)

    suspend fun show(context: Context, notification: PushGatewayNotification) {
        val roomId = notification.roomId ?: return
        val eventId = notification.eventId ?: return
        if (!AppNotifications.canNotify(context)) return
        val container = context.messaggiContainer
        val account = container.session.current() ?: return
        val token = container.session.accessToken() ?: return

        val event = runCatching { container.api.getEvent(account.homeserverUrl, token, roomId, eventId) }.getOrNull()
        val title = roomTitle(container, account.homeserverUrl, token, account.userId, roomId)
        val body = bodyFor(event)

        val requestCode = roomId.hashCode()
        val pendingIntent = PendingIntent.getActivity(
            context,
            requestCode,
            openIntent(context, roomId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val builder = NotificationCompat.Builder(context, MessaggiNotificationChannel.ID)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(pendingIntent)
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
        // one notification per room: a second message before the first is opened replaces it,
        // same as the chat/notes apps' own conversation notifications, rather than stacking.
        AppNotifications.post(context, requestCode, builder, TAG)
    }

    private suspend fun roomTitle(
        container: MessaggiContainer,
        homeserverUrl: String,
        token: String,
        selfUserId: String,
        roomId: String,
    ): String {
        runCatching { container.api.roomName(homeserverUrl, token, roomId) }.getOrNull()?.let {
            return formatName(container, it)
        }
        val members = runCatching { container.api.joinedMembers(homeserverUrl, token, roomId) }.getOrNull()
            ?: return GENERIC_TITLE
        val other = members.entries.firstOrNull { it.key != selfUserId }?.value ?: return GENERIC_TITLE
        return formatName(container, other)
    }

    /** Strips the bridge's own "(WA)"/"(SMS)"/"(RCS)" suffix, then — same rule
     * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator] uses — tries the Android
     * contacts resolver when what's left looks like a phone number (P3's "mai più MXID grezzo"
     * promise: a push notification follows it too). */
    private fun formatName(container: MessaggiContainer, raw: String): String {
        val stripped = raw.replace(BRIDGE_SUFFIX, "").trim()
        if (stripped.isEmpty()) return GENERIC_TITLE
        if (PhoneNumbers.matchKey(stripped) == null) return stripped
        return container.contactResolver.nameFor(stripped) ?: stripped
    }

    /** Plain-text body of an `m.room.message`. These rooms run with no end-to-end encryption
     * (both bridges have `encryption.allow: false`, see `MatrixApi`'s own class doc), so a real
     * `m.room.encrypted` event is not expected; it falls back to [GENERIC_BODY] like any other
     * non-text event (a reaction, a membership change, ...) rather than guessing. */
    private fun bodyFor(event: MatrixEvent?): String {
        if (event == null || event.type != "m.room.message") return GENERIC_BODY
        return event.content.str("body")?.take(BODY_MAX_LENGTH) ?: GENERIC_BODY
    }

    /** Explicit-component intent: no `brain://messaggi/...` scheme is declared on `MainActivity`
     * (unlike ERI Chat's `brain://chat/...`), so this does not need one — an Intent naming the
     * exact Activity class launches it with no intent-filter match required. */
    private fun openIntent(context: Context, roomId: String): Intent =
        Intent(context, MainActivity::class.java).apply {
            action = Intent.ACTION_MAIN
            addCategory(Intent.CATEGORY_LAUNCHER)
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra(EXTRA_ROOM_ID, roomId)
            // TODO(router/"nuovo messaggio" redesign PR): read this extra in MainActivity/the
            // NavHost and open the room it names. Deliberately left undone here — that PR owns
            // MainActivity.kt/MessaggiApp.kt's navigation; this module's only job is to produce
            // the extra (see the repo's cross-PR file boundaries for this round of changes).
        }
}
