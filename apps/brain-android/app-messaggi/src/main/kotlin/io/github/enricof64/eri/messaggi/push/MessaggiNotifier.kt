package io.github.enricof64.eri.messaggi.push

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import io.github.enricof64.eri.core.designsystem.R as DS
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.messaggi.MainActivity
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.isVoiceMessage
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
        val body = resolve(context, notificationBodyFor(event))

        val requestCode = notificationIdFor(roomId)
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

    /** Shared with [cancelFor] (bug fix below) — a plain `roomId.hashCode()`, pulled out so the
     * two can never drift on what id means "this room's own notification". */
    private fun notificationIdFor(roomId: String): Int = roomId.hashCode()

    /** Cancels [roomId]'s own notification (bug fix, real-device report: "mi restano notifiche
     * come non lette" — a message arriving while the chat is ALREADY open posts a new
     * notification that otherwise only ever clears on a tap, via `setAutoCancel` above). Called
     * from [io.github.enricof64.eri.messaggi.ui.ConversationViewModel] alongside the read receipt
     * itself — both when the room is first opened AND every time that receipt is re-sent while
     * the chat stays open (see that class's own doc) — so a notification that lands mid-session
     * is cleared the same moment, not just once at open. A no-op (never throws) for an id that
     * was never posted or is already gone. */
    fun cancelFor(context: Context, roomId: String) {
        NotificationManagerCompat.from(context).cancel(notificationIdFor(roomId))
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

    /** msgtype-aware body of an `m.room.message` — same taxonomy as
     * [io.github.enricof64.eri.messaggi.ui.mediaPreviewText] (the chat list's one-line preview),
     * reused here rather than re-derived: a bridged media message's `body` is typically just the
     * bridge-chosen filename (e.g. "PTT-20261110-WA0001.ogg" for a voice note) or empty, which is
     * what made the pre-fix notification ("only the sender's name, nothing else") unhelpful.
     *
     * Returns a [NotificationBody] rather than a resolved `String` so this stays a pure function
     * of the event with no `Context`/`R.string` lookup — straightforward to unit-test without
     * Robolectric (see [MediaBubblesTest]'s own doc on the same constraint for a sibling pure
     * function in this module). [resolve] below does the actual string lookup.
     *
     * These rooms run with no end-to-end encryption (both bridges have `encryption.allow: false`,
     * see `MatrixApi`'s own class doc), so a real `m.room.encrypted` event is not expected; it
     * falls back to [GENERIC_BODY] like any other non-message event (a reaction, a membership
     * change, ...) rather than guessing. Anything that is an `m.room.message` but not one of the
     * known media msgtypes below (plain `m.text`, `m.notice`, or an unrecognized future msgtype)
     * keeps the previous behavior: the literal `body`, truncated. */
    internal fun notificationBodyFor(event: MatrixEvent?): NotificationBody {
        if (event == null || event.type != "m.room.message") return NotificationBody.Text(GENERIC_BODY)
        val content = event.content
        val text = content.str("body")
        return when (content.str("msgtype")) {
            "m.image" -> NotificationBody.Localized(R.string.media_photo)
            "m.video" -> NotificationBody.Localized(R.string.media_video)
            "m.audio" ->
                if (content.isVoiceMessage()) NotificationBody.Localized(R.string.media_voice)
                else NotificationBody.Localized(R.string.media_audio)
            // Same "📎 <filename>" shape as mediaPreviewText/FileBubble — reused verbatim rather
            // than the plain icon+label used for the other media types, since the filename is
            // usually the one useful thing a file attachment's notification can show. Bug fix:
            // prefers `content.filename` over `body` first — same fallback order as
            // [io.github.enricof64.eri.messaggi.domain.ChatMessage.fileDisplayName], a bare `📎 `
            // with no name at all had the identical root cause (a live bridge can leave `body`
            // generic/blank while `filename` carries the real name).
            "m.file" -> {
                val filename = content.str("filename")?.takeIf { it.isNotBlank() } ?: text
                if (!filename.isNullOrBlank()) NotificationBody.Text("📎 ${filename.take(BODY_MAX_LENGTH)}") else NotificationBody.Localized(R.string.media_file)
            }
            "m.location" -> NotificationBody.Localized(R.string.media_location)
            else -> NotificationBody.Text(text?.take(BODY_MAX_LENGTH) ?: GENERIC_BODY)
        }
    }

    private fun resolve(context: Context, body: NotificationBody): String = when (body) {
        is NotificationBody.Text -> body.text
        is NotificationBody.Localized -> context.getString(body.resId)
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

/** What [MessaggiNotifier.notificationBodyFor] decided a notification body should be — a literal
 * string already fully formed ([Text], e.g. the truncated message text or a "📎 filename" line)
 * or a reference to one of this module's existing `media_*` string resources ([Localized], the
 * same ones [io.github.enricof64.eri.messaggi.ui.mediaPreviewText] uses for the chat list
 * preview) that still needs a `Context` to resolve. Kept outside [MessaggiNotifier] so a unit
 * test can reference it without the object's other `private` members. */
internal sealed interface NotificationBody {
    data class Text(val text: String) : NotificationBody
    data class Localized(val resId: Int) : NotificationBody
}
