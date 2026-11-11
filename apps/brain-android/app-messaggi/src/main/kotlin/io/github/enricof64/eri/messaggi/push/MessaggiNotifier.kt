package io.github.enricof64.eri.messaggi.push

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import androidx.core.graphics.drawable.IconCompat
import io.github.enricof64.eri.core.designsystem.R as DS
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.messaggi.MainActivity
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.JoinedMember
import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.isVoiceMessage
import io.github.enricof64.eri.messaggi.data.str
import io.github.enricof64.eri.messaggi.messaggiContainer
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Builds and posts the Android notification for one Matrix push: two targeted REST calls (the
 * event itself, the room's name — never a full `/sync`, see [PushGatewayPayload]'s doc), plus a
 * third ([io.github.enricof64.eri.messaggi.data.MatrixApi.joinedMembers]) for the "other DM
 * member" fallback and — since the group-sender-identity fix below — for resolving who actually
 * sent a group message, duplicated in miniature from
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator] (that one needs a fully synced room
 * to do the same job — not worth starting the whole sync engine just to label one notification).
 *
 * Bug fix ("mostra solo il nome del gruppo, non chi ha scritto"): WhatsApp/Element both show WHO
 * in a group sent a message, with their photo. This now uses
 * [androidx.core.app.NotificationCompat.MessagingStyle] — the platform's own "chat app"
 * notification, not a hand-rolled layout — with a per-sender [Person] (name + avatar). A named
 * room is *usually* a GROUP ([NotificationIdentity.isGroup]): in this app's two bridges
 * (mautrix-whatsapp / mautrix-gmessages), a 1:1 portal is not expected to set `m.room.name` —
 * but [resolveNotificationIdentity] does not simply trust that; see its own doc for the guard
 * against a bridge naming a DM portal after its contact too, which would otherwise double-label
 * a 1:1 as "contact: contact". For a true 1:1, the sender IS the room's title (same contact), so
 * [MessagingStyle] gets `setGroupConversation(false)` and no separate conversation title,
 * matching what WhatsApp/Element show for a 1:1 too.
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

    /** "Tu" — same label this app already uses elsewhere for "me" in a sender-name slot (see
     * `ConversationViewModel`/`PendingComposeViewModel`'s own `MY_SMS_SENDER_NAME`, duplicated
     * rather than exported since none of those are public either). [MessagingStyle] needs a
     * non-blank name for this [Person] or it throws; the icon doesn't matter — Android does not
     * render it for an incoming message anyway. */
    private const val SELF_NAME = "Tu"

    /** A large icon worth showing (the default [io.github.enricof64.eri.messaggi.data.AvatarLoader]
     * size, 96px, is sized for a small avatar bubble, not a notification's large icon). */
    private const val SENDER_AVATAR_SIZE_PX = 192

    /** Never let a slow/unreachable media server delay the notification noticeably (see this
     * object's class doc: a failed/slow avatar fetch must degrade to a name-only [Person], not
     * block showing the message at all). */
    private const val AVATAR_FETCH_TIMEOUT_MS = 3_000L

    private val BRIDGE_SUFFIX = Regex("""\s*\((WA|SMS|RCS)\)\s*$""", RegexOption.IGNORE_CASE)

    suspend fun show(context: Context, notification: PushGatewayNotification) {
        val roomId = notification.roomId ?: return
        val eventId = notification.eventId ?: return
        if (!AppNotifications.canNotify(context)) return
        val container = context.messaggiContainer
        val account = container.session.current() ?: return
        val token = container.session.accessToken() ?: return

        val event = runCatching { container.api.getEvent(account.homeserverUrl, token, roomId, eventId) }.getOrNull()
        val roomName = runCatching { container.api.roomName(account.homeserverUrl, token, roomId) }.getOrNull()
        // Fetched unconditionally now (previously only for the unnamed-room "other DM member"
        // fallback): a group message's sender identity needs it too, named room or not.
        val members = runCatching { container.api.joinedMembers(account.homeserverUrl, token, roomId) }.getOrNull().orEmpty()
        val body = resolve(context, notificationBodyFor(event))

        val identity = resolveNotificationIdentity(
            roomName = roomName,
            members = members,
            selfUserId = account.userId,
            senderMxid = event?.sender,
            resolveContact = container.contactResolver::nameFor,
        )

        val senderAvatarBytes = identity.senderAvatarMxc?.let { mxc ->
            withTimeoutOrNull(AVATAR_FETCH_TIMEOUT_MS) {
                runCatching { container.avatars.load(mxc, SENDER_AVATAR_SIZE_PX) }.getOrNull()
            }
        }
        val senderIcon = senderAvatarBytes?.let { bytes ->
            runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size) }.getOrNull()
        }?.let(IconCompat::createWithBitmap)

        val senderPersonBuilder = Person.Builder().setName(identity.senderName)
        senderIcon?.let { senderPersonBuilder.setIcon(it) }
        val senderPerson = senderPersonBuilder.build()
        val selfPerson = Person.Builder().setName(SELF_NAME).build()
        val timestampMs = event?.originServerTs?.takeIf { it > 0 } ?: System.currentTimeMillis()
        val style = messagingStyleFor(identity, senderPerson, selfPerson, body, timestampMs)

        val requestCode = notificationIdFor(roomId)
        val pendingIntent = PendingIntent.getActivity(
            context,
            requestCode,
            openIntent(context, roomId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val builder = NotificationCompat.Builder(context, MessaggiNotificationChannel.ID)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setContentTitle(identity.title)
            .setContentText(body)
            .setStyle(style)
            .setContentIntent(pendingIntent)
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
        // The sender's photo as the notification's large icon, with the small icon above auto-
        // composited as its badge (plain `setSmallIcon` + `setLargeIcon` platform behaviour, no
        // compositing code needed here) — only when a photo was actually resolved.
        senderIcon?.let { builder.setLargeIcon(it.toIcon(context)) }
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

    /** Strips the bridge's own "(WA)"/"(SMS)"/"(RCS)" suffix, then — same rule
     * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator] uses — tries the Android
     * contacts resolver when what's left looks like a phone number (P3's "mai più MXID grezzo"
     * promise: a push notification follows it too). A plain `(String) -> String?` resolver
     * instead of the whole `MessaggiContainer` (same pattern as
     * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine]'s own `resolveContact`): no Android
     * context needed to unit-test this, and it is now shared between [resolveNotificationIdentity]'s
     * room-name path and a group message's per-sender name — one name-resolution function, not two. */
    internal fun formatName(raw: String, resolveContact: (String) -> String?): String {
        val stripped = raw.replace(BRIDGE_SUFFIX, "").trim()
        if (stripped.isEmpty()) return GENERIC_TITLE
        if (PhoneNumbers.matchKey(stripped) == null) return stripped
        return resolveContact(stripped) ?: stripped
    }

    /** Everything [show] needs to label the notification and build its [MessagingStyle] — a pure
     * function of the room/member data already fetched, no `Context`/network/icon decoding (see
     * this object's class doc on why plain JVM tests can exercise this without Robolectric, which
     * this module does not depend on). [senderAvatarMxc] is left for [show] to fetch/decode; a
     * `null` here always means "no photo to try", never a fetch failure (that is [show]'s own
     * graceful-degrade concern). */
    internal data class NotificationIdentity(
        val title: String,
        val isGroup: Boolean,
        val senderName: String,
        val senderAvatarMxc: String?,
    )

    /** A named room is *usually* a group — in this app's two bridges, a 1:1 portal is not
     * expected to set `m.room.name` (see this function's own pre-existing "other DM member"
     * fallback below, which already assumed exactly this) — but that is an assumption about the
     * bridges' config, not something this function can verify, and a bridge's
     * `private_chat_portal_meta` setting can in principle name a DM portal after its contact too.
     * So [isGroup] does NOT trust `roomName != null` alone: it also requires the resolved
     * [senderName] to actually be a DIFFERENT person than the room's own [title] — the one piece
     * of positive evidence this call has that a named room really holds more than one other
     * person. Getting this wrong for a named *1:1* would be a real regression (double "contact:
     * contact" labelling where today there is just the contact's name); getting it wrong for a
     * named *group* with a sender this call could not resolve is not — [senderName] then already
     * falls back to [title], so the notification still reads fine either way, just without the
     * `conversationTitle`/sender-prefix layout.
     *
     * For an unnamed room (no `m.room.name` at all), the sender IS the other member whose name
     * already becomes the room's own title — same person, same string, by construction, so
     * [NotificationIdentity.senderName] and [NotificationIdentity.title] end up equal and
     * [isGroup] is always `false`: exactly what [show] needs to call
     * `setGroupConversation(false)` and skip a separate conversation title, matching today's 1:1
     * notification. */
    internal fun resolveNotificationIdentity(
        roomName: String?,
        members: Map<String, JoinedMember>,
        selfUserId: String,
        senderMxid: String?,
        resolveContact: (String) -> String?,
    ): NotificationIdentity {
        val otherMember = members.entries.firstOrNull { it.key != selfUserId }?.value
        val title = roomName?.let { formatName(it, resolveContact) }
            ?: otherMember?.displayName?.let { formatName(it, resolveContact) }
            ?: GENERIC_TITLE
        val sender = senderMxid?.let { members[it] }
        val resolvedSenderName = sender?.displayName?.let { formatName(it, resolveContact) }
        val isGroup = roomName != null && resolvedSenderName != null && resolvedSenderName != title
        val senderName = resolvedSenderName ?: title
        // Never offer an avatar for a sender this call could not actually identify (the `title`
        // fallback above has none to offer either) — [show] then skips straight to a name-only
        // [androidx.core.app.Person], same graceful degrade as a real fetch failure.
        val senderAvatarMxc = sender?.avatarUrl
        return NotificationIdentity(title, isGroup, senderName, senderAvatarMxc)
    }

    /** The actual [NotificationCompat.MessagingStyle] for [identity] — kept separate from
     * [resolveNotificationIdentity] (see that function's own doc) because constructing a real
     * [NotificationCompat.MessagingStyle]/[Person] touches Android framework internals
     * (`TextUtils`) that are "not mocked" on a plain JVM unit test; this is exercised for real
     * only on a device/emulator, same as [resolve] below needing a `Context`. */
    private fun messagingStyleFor(
        identity: NotificationIdentity,
        senderPerson: Person,
        selfPerson: Person,
        body: String,
        timestampMs: Long,
    ): NotificationCompat.MessagingStyle {
        val style = NotificationCompat.MessagingStyle(selfPerson)
            .addMessage(body, timestampMs, senderPerson)
            .setGroupConversation(identity.isGroup)
        if (identity.isGroup) style.setConversationTitle(identity.title)
        return style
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
