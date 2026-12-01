// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import android.app.Notification
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.drawable.Icon
import android.os.Bundle
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import androidx.core.app.RemoteInput
import androidx.core.graphics.drawable.IconCompat
import io.github.enricof64.eri.core.designsystem.R as DS
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.messaggi.MainActivity
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.JoinedMember
import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.isVoiceMessage
import io.github.enricof64.eri.messaggi.data.str
import io.github.enricof64.eri.messaggi.domain.OtpCodeDetector
import io.github.enricof64.eri.messaggi.messaggiContainer
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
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
 * Round-avatar/history/actions round (Element comparison): the sender avatar is cropped to a
 * perfect circle before it ever reaches [IconCompat] (some OEM launchers — this app's own Fold
 * test device included — do not auto-crop a square large icon); a new message EXTENDS the
 * room's own currently-showing [NotificationCompat.MessagingStyle] instead of replacing it
 * (Element/WhatsApp's stacked "Alice, Bob, Carol, …" history), reset for free the moment
 * [cancelFor] (or a swipe-away) makes the room's notification stop existing; and the notification
 * carries two actions — "mark as read" and a `RemoteInput` quick reply — that act without
 * opening the app, via [MessaggiNotificationActionReceiver]. [circularAlphaMask] and
 * [notificationActionFrom] are the pure cores of the first and third of those (see each one's own
 * doc for why — this module has no Robolectric, so anything touching a real `Bitmap`/`Intent`/
 * `RemoteInput` can only be exercised on a device/emulator, same limitation [resolve] below
 * already has).
 *
 * The tap only opens the app with a [EXTRA_ROOM_ID] extra: which screen that leads to is a
 * router/navigation decision that belongs to another change (see that change's own scope on
 * `MainActivity`/`MessaggiApp.kt`) — nothing here reads this extra back.
 */
object MessaggiNotifier {
    const val EXTRA_ROOM_ID = "room_id"

    /** [MessaggiNotificationActionReceiver]'s own extras/actions — kept here, not on the
     * receiver, so every constant describing this notification's wire shape lives next to
     * [EXTRA_ROOM_ID] in one place. */
    const val EXTRA_EVENT_ID = "event_id"
    const val ACTION_MARK_READ = "io.github.enricof64.eri.messaggi.action.MARK_READ"
    const val ACTION_QUICK_REPLY = "io.github.enricof64.eri.messaggi.action.QUICK_REPLY"
    const val KEY_QUICK_REPLY = "quick_reply"

    /** «Copia codice» (SPEC §OTP): the verification code rides in this extra of the action's own broadcast, and — so a
     * later message in the same stacked notification does not lose the button — in the notification's own extras
     * ([EXTRA_OTP_AT] says when that message arrived). It never leaves the phone and is never logged. */
    const val ACTION_COPY_CODE = "io.github.enricof64.eri.messaggi.action.COPY_CODE"
    const val EXTRA_OTP_CODE = "otp_code"
    const val EXTRA_OTP_AT = "otp_at"

    /** A code stays on the button for this long after its message, across later non-code messages in the same notification. */
    internal const val OTP_KEEP_MS = 10 * 60 * 1000L

    private const val TAG = "MessaggiPush"
    private const val GENERIC_TITLE = "ERI Message"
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

    /** One lock per room around "read the currently active notification -> extend/build its
     * [NotificationCompat.MessagingStyle] -> post" (history round): two pushes for the SAME room
     * can run concurrently — each [show] call is launched independently on
     * [io.github.enricof64.eri.messaggi.MessaggiContainer.scope] — and without this, a second
     * message landing before the first finishes posting would also read "no active notification
     * yet" and both would post a fresh single-message style, silently losing one message from the
     * stack. A quick-reply re-post ([updateAfterReply]) takes the same lock for the same reason.
     * Keyed by room, never global: unrelated rooms must never serialize on each other. Entries
     * are never removed — a `Mutex` is a few bytes and the key space is this account's own room
     * count, not unbounded. */
    private val postLocks = ConcurrentHashMap<String, Mutex>()
    private fun postLockFor(roomId: String): Mutex = postLocks.computeIfAbsent(roomId) { Mutex() }

    suspend fun show(context: Context, notification: PushGatewayNotification) {
        val roomId = notification.roomId ?: return
        val eventId = notification.eventId ?: return
        if (!AppNotifications.canNotify(context)) return
        val container = context.messaggiContainer
        val account = container.session.current() ?: return
        val token = container.session.accessToken() ?: return

        if (!container.statusPrefs.showWhatsAppStatus && isStatusRoom(container, account.homeserverUrl, token, roomId)) {
            cancelFor(context, roomId)
            return
        }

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
        // Cropped to a circle UNCONDITIONALLY (class doc) before it ever becomes an [IconCompat]
        // — never left to the OS/launcher, which the Fold test device showed does not do it.
        val senderIcon = senderAvatarBytes?.let { bytes ->
            runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size) }.getOrNull()
        }?.let(::circularBitmap)?.let(IconCompat::createWithBitmap)

        val senderPersonBuilder = Person.Builder().setName(identity.senderName)
        senderIcon?.let { senderPersonBuilder.setIcon(it) }
        val senderPerson = senderPersonBuilder.build()
        val selfPerson = Person.Builder().setName(SELF_NAME).build()
        val timestampMs = event?.originServerTs?.takeIf { it > 0 } ?: System.currentTimeMillis()

        // When this phone already notified for the same message, or already holds it as seen/read (the
        // bridge's backfill after a long gap), do not notify a second time. Does nothing unless «Read SMS
        // from this phone» is on; matches on contact title + text + time, so it is safe for any room kind.
        // See SmsNotifyPolicy.
        if (event?.sender != account.userId && container.smsPushGate.isRedundant(identity.title, body, timestampMs)) return

        // The read-active-notification -> extend-style -> post sequence is the critical section
        // this room's lock protects (see [postLockFor]'s own doc) — everything above is network
        // I/O that unrelated concurrent pushes (this room or another) should never be serialized
        // behind.
        postLockFor(roomId).withLock {
            val style = messagingStyleFor(context, roomId, identity, senderPerson, selfPerson, body, timestampMs)
            val otp = otpToShow(
                fresh = otpCodeFor(event)?.let { OtpInfo(it, System.currentTimeMillis()) },
                carried = activeNotification(context, roomId)?.let(::otpFrom),
                now = System.currentTimeMillis(),
            )
            val builder = buildNotification(
                context = context,
                roomId = roomId,
                lastEventId = eventId,
                title = identity.title,
                body = body,
                style = style,
                largeIcon = senderIcon?.toIcon(context),
                otp = otp,
            )
            AppNotifications.post(context, notificationIdFor(roomId), builder, TAG)
        }
        container.smsPushGate.recordPosted(identity.title, body, timestampMs)
    }

    private val statusRoomCache = ConcurrentHashMap<String, Boolean>()

    /** Is [roomId] WhatsApp's Status room? The synced chat list first (free), then the name, then
     * the bridge state (once per room per process; a failed lookup is never cached and means "no"). */
    private suspend fun isStatusRoom(container: io.github.enricof64.eri.messaggi.MessaggiContainer, homeserverUrl: String, token: String, roomId: String): Boolean {
        statusRoomCache[roomId]?.let { return it }
        if (container.engine.rooms.value.any { it.roomId == roomId && it.statusBroadcast }) return true.also { statusRoomCache[roomId] = true }
        val name = runCatching { container.api.roomName(homeserverUrl, token, roomId) }.getOrNull()
        if (io.github.enricof64.eri.messaggi.domain.WhatsAppStatus.isStatusName(name)) return true.also { statusRoomCache[roomId] = true }
        val viaBridge = runCatching { container.api.isWhatsAppStatusRoom(homeserverUrl, token, roomId) }.getOrNull() ?: return false
        statusRoomCache[roomId] = viaBridge
        return viaBridge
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
     * was never posted or is already gone.
     *
     * Also what makes [messagingStyleFor]'s stacked history reset for free (history round): once
     * this cancels the notification, [activeNotification] finds nothing for this room, so the
     * NEXT message starts a fresh single-message style rather than trying (and failing) to
     * extend one that is gone. */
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

    // ───────────────────────── round avatar (pure core + Bitmap wrapper) ─────────────────────────

    /** Zeroes the alpha of every pixel outside the inscribed circle of a [side] x [side] ARGB
     * pixel buffer, in [Bitmap.getPixels]/[Bitmap.setPixels]'s own row-major layout — kept
     * entirely free of `android.graphics` types on purpose, so a plain JVM unit test can exercise
     * it directly (this module has no Robolectric — see the class doc — and a real `Bitmap`/
     * `Canvas` throws "not mocked" without it; `android.testOptions.unitTests.returnDefaultValues`
     * is not set either). [circularBitmap] below is the thin wrapper that actually touches
     * `Bitmap`. A no-op for a non-positive [side] (defensive only — [circularBitmap] never calls
     * this with one). */
    internal fun circularAlphaMask(pixels: IntArray, side: Int): IntArray {
        if (side <= 0) return pixels
        val radiusSq = (side / 2f) * (side / 2f)
        val center = (side - 1) / 2f
        return IntArray(pixels.size) { i ->
            val x = i % side
            val y = i / side
            val dx = x - center
            val dy = y - center
            if (dx * dx + dy * dy > radiusSq) pixels[i] and 0x00FFFFFF else pixels[i]
        }
    }

    /** Center-crops [source] to a square (defensive: [io.github.enricof64.eri.messaggi.data.
     * AvatarLoader] already requests a `method=crop` thumbnail at equal width/height, but a
     * server is free to ignore that), then applies [circularAlphaMask] into a FRESH
     * [Bitmap.Config.ARGB_8888] bitmap — never writes the mask back into [source]/the square
     * crop: a decoded JPEG thumbnail has `hasAlpha=false`, and alpha written into a bitmap like
     * that is silently dropped. This is what makes the avatar round "for real" rather than
     * depending on the launcher/OS to crop a square [IconCompat] — the bug this round fixes (some
     * OEMs, the Fold test device included, don't). */
    private fun circularBitmap(source: Bitmap): Bitmap {
        val side = minOf(source.width, source.height)
        val left = (source.width - side) / 2
        val top = (source.height - side) / 2
        val square = Bitmap.createBitmap(source, left, top, side, side)
        val pixels = IntArray(side * side)
        square.getPixels(pixels, 0, side, 0, 0, side, side)
        val masked = circularAlphaMask(pixels, side)
        return Bitmap.createBitmap(side, side, Bitmap.Config.ARGB_8888).apply {
            setPixels(masked, 0, side, 0, 0, side, side)
        }
    }

    // ───────────────────────── stacked history (extract + extend) ─────────────────────────

    /** Pure seam for [activeNotification] below: given [active] (in production, every currently
     * shown Android notification) and a way to read each one's id ([idOf]), finds the one for
     * [id]. Tested with a fake item type instead of a real `StatusBarNotification` — same
     * Robolectric-free reasoning as [circularAlphaMask] — [MessaggiNotifierTest] exercises this
     * directly; [activeNotification] (device/emulator only) is the one-line wrapper around the
     * real platform call. */
    internal fun <T> findActive(id: Int, active: List<T>, idOf: (T) -> Int): T? = active.firstOrNull { idOf(it) == id }

    /** [roomId]'s own CURRENTLY SHOWING notification, if any — same [notificationIdFor] both
     * [cancelFor] and [show] already share. `null` the moment it was cancelled (tap, [cancelFor],
     * or swiped away), which is exactly what [messagingStyleFor] needs: a `null` here always
     * means "start a fresh [NotificationCompat.MessagingStyle]", matching Element/WhatsApp's own
     * behaviour of restarting the stack once a conversation notification is gone — see
     * [cancelFor]'s own doc for the other half of that reset. */
    private fun activeNotification(context: Context, roomId: String): Notification? =
        findActive(notificationIdFor(roomId), NotificationManagerCompat.from(context).activeNotifications) { it.id }?.notification

    /** Pure seam for "extend the currently active notification's style, or start a fresh one" —
     * both [messagingStyleFor] and [updateAfterReply] are this same shape ([active] either has
     * nothing to extract from, or [extract] itself returns `null` — e.g. a notification that
     * exists but was never built with a [NotificationCompat.MessagingStyle] in the first place —
     * and either case must fall back to [fresh], never crash). Generic over the "active item"
     * type ([N]) and the "style" type ([S]) so [MessaggiNotifierTest] can exercise both branches
     * — including the "extraction itself returns null" one real `StatusBarNotification`/
     * `MessagingStyle` plumbing cannot construct without Robolectric — with plain fakes. */
    internal fun <N, S> extendOrStart(active: N?, extract: (N) -> S?, fresh: () -> S): S =
        active?.let(extract) ?: fresh()

    /** Starts from [roomId]'s currently active notification's own [NotificationCompat.
     * MessagingStyle] (Element's stacked "Alice, Bob, Carol" history) when there is one,
     * appending [body] as a new message — [NotificationCompat.MessagingStyle] caps retained
     * messages at its own `MAXIMUM_RETAINED_MESSAGES` (25, verified against the exact androidx.core
     * build this module compiles against via `javap`) on its own, so this adds no second,
     * redundant cap. `setGroupConversation`/`setConversationTitle` are re-applied from [identity]
     * EVERY time, not just at style creation: an earlier push for this room could have resolved
     * `isGroup=false` (unknown sender — see [resolveNotificationIdentity]'s own doc) and a later
     * one `true` — the stacked notification must always reflect the LATEST resolution, not
     * whichever one happened to create the style object still being extended. */
    private fun messagingStyleFor(
        context: Context,
        roomId: String,
        identity: NotificationIdentity,
        senderPerson: Person,
        selfPerson: Person,
        body: String,
        timestampMs: Long,
    ): NotificationCompat.MessagingStyle {
        val style = extendOrStart(
            activeNotification(context, roomId),
            NotificationCompat.MessagingStyle::extractMessagingStyleFromNotification,
        ) { NotificationCompat.MessagingStyle(selfPerson) }
        style.addMessage(body, timestampMs, senderPerson)
        style.setGroupConversation(identity.isGroup)
        style.setConversationTitle(if (identity.isGroup) identity.title else null)
        return style
    }

    // ───────────────────────── notification actions (mark as read / quick reply) ─────────────────────────

    /** What one notification-action broadcast means, decided from plain extras — the pure core
     * [MessaggiNotificationActionReceiver] (Android `Intent`/`RemoteInput` extraction, device/
     * emulator only, same limitation as everything else in this section) hands off to
     * immediately, same "pure core + thin wrapper" split as [notificationBodyFor]/[resolve]. */
    internal sealed interface NotificationAction {
        data class MarkRead(val roomId: String, val lastEventId: String?) : NotificationAction
        /** [lastEventId] rides along even on a REPLY action (not just mark-read): if the send
         * fails, [MessaggiNotificationActionReceiver.handleQuickReply] still needs the latest
         * known event id to re-attach to the "mark as read" action on the re-posted notification
         * — [FLAG_UPDATE_CURRENT] REPLACES a `PendingIntent`'s extras wholesale, it does not
         * merge them, so that id has to be carried forward explicitly or a failed reply would
         * silently downgrade "mark as read" to "just dismiss, no receipt sent". */
        data class QuickReply(val roomId: String, val text: String, val lastEventId: String?) : NotificationAction
        /** «Copia codice»: [code] is what [OtpCodeDetector] found; it is re-validated on the way in. */
        data class CopyCode(val roomId: String, val code: String) : NotificationAction {
            override fun toString() = "CopyCode(roomId=$roomId, code=***)" // never let the code reach a log line
        }
    }

    /** Maps one broadcast's extras to a [NotificationAction], or `null` for anything that is not
     * a well-formed action this app sent itself (a blank/missing room id, an unrecognized
     * `action` string, or a quick-reply with no — or blank-after-trim — typed text) — the
     * receiver then does nothing rather than guess. Plain `String?` parameters only, no
     * `Intent`/`RemoteInput`: this is the piece [MessaggiNotifierTest] can exercise without
     * Robolectric. */
    internal fun notificationActionFrom(
        action: String?,
        roomId: String?,
        lastEventId: String?,
        replyText: String?,
        code: String? = null,
    ): NotificationAction? {
        val id = roomId?.takeIf { it.isNotBlank() } ?: return null
        val eventId = lastEventId?.takeIf { it.isNotBlank() }
        return when (action) {
            ACTION_MARK_READ -> NotificationAction.MarkRead(id, eventId)
            ACTION_QUICK_REPLY -> replyText?.trim()?.takeIf { it.isNotBlank() }?.let { NotificationAction.QuickReply(id, it, eventId) }
            ACTION_COPY_CODE -> code?.takeIf(OtpCodeDetector::isPlausibleCode)?.let { NotificationAction.CopyCode(id, it) }
            else -> null
        }
    }

    /** Dispatches one already-decided [NotificationAction] to the matching handler — pulled out
     * of [MessaggiNotificationActionReceiver] so the "which action means which handler" wiring is
     * testable with plain fake lambdas (assert the right one ran, with the right arguments)
     * instead of only via a real `BroadcastReceiver`/`Context`. */
    internal suspend fun dispatch(
        action: NotificationAction,
        onMarkRead: suspend (roomId: String, lastEventId: String?) -> Unit,
        onReply: suspend (roomId: String, text: String, lastEventId: String?) -> Unit,
        onCopyCode: suspend (roomId: String, code: String) -> Unit = { _, _ -> },
    ) {
        when (action) {
            is NotificationAction.CopyCode -> onCopyCode(action.roomId, action.code)
            is NotificationAction.MarkRead -> onMarkRead(action.roomId, action.lastEventId)
            is NotificationAction.QuickReply -> onReply(action.roomId, action.text, action.lastEventId)
        }
    }

    /** What sending a quick reply came down to — [Sent] carries the NEW event id (the just-sent
     * message), [Failed] covers both a real send failure AND a timeout, identically (task
     * requirement: either way, "don't silently pretend it sent"). */
    internal sealed interface ReplyOutcome {
        data class Sent(val eventId: String) : ReplyOutcome
        data object Failed : ReplyOutcome
    }

    /** Pure-ISH core of the quick-reply network call: [send] is the one real suspending side
     * effect ([MessaggiNotificationActionReceiver.handleQuickReply] supplies the actual
     * [io.github.enricof64.eri.messaggi.data.MatrixApi.sendText] call, or `null` when there is no
     * session/token to send with at all — explicit, so "not signed in" is never mistaken for
     * "sent"). Bounded by [timeoutMs] so a stuck homeserver cannot hang the notification's
     * RemoteInput spinner forever; a `null` [send] skips the network call entirely rather than
     * timing out on nothing. Testable with `kotlinx.coroutines.test.runTest`'s virtual clock and
     * a fake `send` lambda — no real network, `Context`, or `Intent` involved. */
    internal suspend fun sendQuickReply(send: (suspend () -> String)?, timeoutMs: Long): ReplyOutcome {
        if (send == null) return ReplyOutcome.Failed
        val eventId = withTimeoutOrNull(timeoutMs) { runCatching { send() }.getOrNull() }
        return eventId?.let { ReplyOutcome.Sent(it) } ?: ReplyOutcome.Failed
    }

    /** Builds (never posts) the one [NotificationCompat.Builder] shape this room's notification
     * ever has — shared by [show] (a genuinely new incoming message) and
     * [MessaggiNotificationActionReceiver]/[updateAfterReply] (re-posting the SAME notification
     * after a quick reply is sent or fails — WhatsApp's own convention: update in place, don't
     * just clear it), so both ends agree on the content intent, the large icon and the two
     * actions. [onlyAlertOnce] is true ONLY for that reply-update repost: [show] must still alert
     * for every genuinely new incoming message, but re-posting after the owner's OWN reply should
     * not buzz the phone again. */
    internal fun buildNotification(
        context: Context,
        roomId: String,
        lastEventId: String?,
        title: String,
        body: String,
        style: NotificationCompat.MessagingStyle,
        largeIcon: Icon?,
        onlyAlertOnce: Boolean = false,
        otp: OtpInfo? = null,
    ): NotificationCompat.Builder {
        val requestCode = notificationIdFor(roomId)
        val contentPendingIntent = PendingIntent.getActivity(
            context,
            requestCode,
            openIntent(context, roomId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val builder = NotificationCompat.Builder(context, MessaggiNotificationChannel.ID)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(style)
            .setContentIntent(contentPendingIntent)
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setOnlyAlertOnce(onlyAlertOnce)
        // A verification code: «Copia codice» first (the one thing the person wants in the next ten seconds), and the
        // lock screen shows a generic public version instead of the digits.
        if (otp != null) applyOtp(context, builder, roomId, otp, contentPendingIntent)
        builder
            .addAction(markAsReadAction(context, roomId, lastEventId))
            .addAction(quickReplyAction(context, roomId, lastEventId))
        // The sender's photo as the notification's large icon, with the small icon above auto-
        // composited as its badge (plain `setSmallIcon` + `setLargeIcon` platform behaviour, no
        // compositing code needed here) — only when a photo was actually resolved (fresh fetch
        // on [show], carried over from the still-active notification on [updateAfterReply]).
        largeIcon?.let { builder.setLargeIcon(it) }
        return builder
    }

    /** "Segna come letto" — no `RemoteInput`, so (unlike [quickReplyAction]) this keeps this
     * file's otherwise-universal `FLAG_IMMUTABLE` (see that function's own doc for the one
     * exception). [lastEventId] rides along as an extra so
     * [MessaggiNotificationActionReceiver] can send a real `m.read` receipt straight through
     * [io.github.enricof64.eri.messaggi.data.MatrixApi.sendReadReceipt] — deliberately NOT routed
     * through [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.markRead], which silently
     * no-ops without a running sync accumulator (`accumulator ?: return`); a notification action
     * is exactly the case where the process may have just been woken from nothing for this one
     * broadcast, sync not yet started. */
    private fun markAsReadAction(context: Context, roomId: String, lastEventId: String?): NotificationCompat.Action {
        val intent = Intent(context, MessaggiNotificationActionReceiver::class.java).apply {
            action = ACTION_MARK_READ
            putExtra(EXTRA_ROOM_ID, roomId)
            lastEventId?.let { putExtra(EXTRA_EVENT_ID, it) }
        }
        val pendingIntent = PendingIntent.getBroadcast(
            context,
            notificationIdFor(roomId),
            intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Action.Builder(0, context.getString(R.string.action_mark_read), pendingIntent).build()
    }

    /** "Risposta rapida" — a `RemoteInput`-carrying action, Element/WhatsApp's own pattern for
     * replying without opening the app. `FLAG_MUTABLE` is required here, the one deliberate
     * exception to this file's otherwise-`FLAG_IMMUTABLE` `PendingIntent`s: the system delivers a
     * `RemoteInput` result by FILLING IN the fired intent's extras at send time, which an
     * immutable `PendingIntent` refuses by definition (`PendingIntent`'s own class doc). A
     * distinct `action` string from [markAsReadAction] (sharing the same request code) keeps the
     * two `PendingIntent`s from colliding on identity despite one being mutable and the other
     * not. No `setAuthenticationRequired` — this channel's existing lock-screen behaviour
     * ([MessaggiNotificationChannel]) is left exactly as it was; this action does not widen it.
     * [lastEventId] rides along here too, same reason as [markAsReadAction]'s own copy of it —
     * see [NotificationAction.QuickReply]'s own doc for why a FAILED reply still needs it. */
    private fun quickReplyAction(context: Context, roomId: String, lastEventId: String?): NotificationCompat.Action {
        val intent = Intent(context, MessaggiNotificationActionReceiver::class.java).apply {
            action = ACTION_QUICK_REPLY
            putExtra(EXTRA_ROOM_ID, roomId)
            lastEventId?.let { putExtra(EXTRA_EVENT_ID, it) }
        }
        val pendingIntent = PendingIntent.getBroadcast(
            context,
            notificationIdFor(roomId),
            intent,
            PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val remoteInput = RemoteInput.Builder(KEY_QUICK_REPLY)
            .setLabel(context.getString(R.string.quick_reply_hint))
            .build()
        return NotificationCompat.Action.Builder(0, context.getString(R.string.action_quick_reply), pendingIntent)
            .addRemoteInput(remoteInput)
            .setAllowGeneratedReplies(true)
            .build()
    }

    // ───────────────────────── verification code («Copia codice») ─────────────────────────

    /** A code and the time its message arrived. [toString] hides the code so it can never reach a log by accident. */
    internal data class OtpInfo(val code: String, val atMs: Long) {
        override fun toString() = "OtpInfo(code=***, atMs=$atMs)"
    }

    /** The code in [event], when it is a plain text message that carries one — never for media, never for anything that
     * is not an `m.room.message`. Pure: [OtpCodeDetector] has no Android types. */
    internal fun otpCodeFor(event: MatrixEvent?): String? {
        if (event == null || event.type != "m.room.message") return null
        val content = event.content
        return when (content.str("msgtype")) {
            "m.text", "m.notice", "m.emote", null -> OtpCodeDetector.detect(content.str("body"))
            else -> null
        }
    }

    /** What the notification shows now: a code in the new message wins; otherwise the one already on the notification is
     * kept for [OTP_KEEP_MS] (the stack still shows that message, so the button stays with it); then it goes. */
    internal fun otpToShow(fresh: OtpInfo?, carried: OtpInfo?, now: Long): OtpInfo? {
        if (fresh != null) return fresh
        if (carried == null || !OtpCodeDetector.isPlausibleCode(carried.code)) return null
        return carried.takeIf { now - it.atMs in 0..OTP_KEEP_MS }
    }

    private fun otpFrom(notification: Notification): OtpInfo? {
        val extras = notification.extras ?: return null
        val code = extras.getString(EXTRA_OTP_CODE) ?: return null
        return OtpInfo(code, extras.getLong(EXTRA_OTP_AT, 0L))
    }

    /** Adds everything a code changes on [builder]: the extras that let the next message keep the button, the «Copia
     * codice 123456» action, and the lock-screen rule — PRIVATE with a public version that says only «Verification code»
     * (so the digits are not readable on a locked phone; that version carries a «Copy code» button too, which asks for
     * the unlock before it runs). Called once per build, and the builder is built from scratch each time, so a
     * second message never stacks a second button. */
    private fun applyOtp(context: Context, builder: NotificationCompat.Builder, roomId: String, otp: OtpInfo, contentIntent: PendingIntent) {
        builder.addExtras(Bundle().apply {
            putString(EXTRA_OTP_CODE, otp.code)
            putLong(EXTRA_OTP_AT, otp.atMs)
        })
        builder.addAction(copyCodeAction(context, roomId, otp.code, context.getString(R.string.action_copy_code_with, otp.code), authenticationRequired = false))
        val publicVersion = NotificationCompat.Builder(context, MessaggiNotificationChannel.ID)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setContentTitle(context.getString(R.string.app_name))
            .setContentText(context.getString(R.string.otp_public_text))
            .setContentIntent(contentIntent)
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .addAction(copyCodeAction(context, roomId, otp.code, context.getString(R.string.action_copy_code), authenticationRequired = true))
            .build()
        builder.setVisibility(NotificationCompat.VISIBILITY_PRIVATE).setPublicVersion(publicVersion)
    }

    /** One broadcast `PendingIntent` per room (same request code as the other two actions; the distinct action string
     * keeps them apart), `FLAG_IMMUTABLE` — there is no RemoteInput here, so nothing has to be filled in. The code is an
     * extra of an explicit-component intent to this app's own non-exported receiver. */
    internal fun copyCodeAction(context: Context, roomId: String, code: String, title: String, authenticationRequired: Boolean): NotificationCompat.Action {
        val intent = Intent(context, MessaggiNotificationActionReceiver::class.java).apply {
            action = ACTION_COPY_CODE
            putExtra(EXTRA_ROOM_ID, roomId)
            putExtra(EXTRA_OTP_CODE, code)
        }
        val pendingIntent = PendingIntent.getBroadcast(
            context,
            notificationIdFor(roomId),
            intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Action.Builder(0, title, pendingIntent)
            .setAuthenticationRequired(authenticationRequired)
            .build()
    }

    /** Re-posts [roomId]'s own notification right after a quick reply actually reached the
     * homeserver — WhatsApp's own convention: show the just-sent message as delivered, under
     * "Tu" ([NotificationCompat.MessagingStyle.addMessage] with a `null` [Person] means the
     * local user), rather than just clearing the notification. [sentEventId] becomes the new
     * "last known event" for a LATER mark-as-read tap on this same notification (other messages
     * in the room could still be unread). Called by [MessaggiNotificationActionReceiver]. */
    internal suspend fun showQuickReplySent(context: Context, roomId: String, text: String, sentEventId: String) {
        updateAfterReply(context, roomId, lastEventId = sentEventId, contentText = text) { style ->
            style.addMessage(text, System.currentTimeMillis(), null as Person?)
        }
    }

    /** Same re-post convention, but marking the reply as NOT delivered — "don't silently pretend
     * it sent" (task requirement), same tone [io.github.enricof64.eri.messaggi.ui.
     * ConversationViewModel.send] already uses via its own `ConversationUi.error` for an in-chat
     * failure, just surfaced on the notification instead of a Compose screen that is not on
     * screen right now. [text] is still shown (as the failed attempt), and the quick-reply action
     * stays attached below so the owner can just retype and retry from the same notification.
     * [fallbackEventId] — the latest INCOMING event id this notification already knew about
     * before the failed attempt (carried on the reply's own `PendingIntent`, see
     * [NotificationAction.QuickReply]'s doc) — is what "mark as read" on the re-posted
     * notification re-attaches to, since nothing new actually reached the homeserver to replace
     * it with. */
    internal suspend fun showQuickReplyFailed(context: Context, roomId: String, text: String, fallbackEventId: String?) {
        updateAfterReply(context, roomId, lastEventId = fallbackEventId, contentText = context.getString(R.string.notification_reply_failed, text)) { style ->
            style.addMessage(context.getString(R.string.notification_reply_failed, text), System.currentTimeMillis(), null as Person?)
        }
    }

    private suspend fun updateAfterReply(
        context: Context,
        roomId: String,
        lastEventId: String?,
        contentText: String,
        appendOwnMessage: (NotificationCompat.MessagingStyle) -> Unit,
    ) {
        postLockFor(roomId).withLock {
            val active = activeNotification(context, roomId)
            val style = extendOrStart(active, NotificationCompat.MessagingStyle::extractMessagingStyleFromNotification) {
                NotificationCompat.MessagingStyle(Person.Builder().setName(SELF_NAME).build())
            }
            appendOwnMessage(style)
            val title = style.conversationTitle?.toString() ?: GENERIC_TITLE
            val builder = buildNotification(
                context = context,
                roomId = roomId,
                lastEventId = lastEventId,
                title = title,
                body = contentText,
                style = style,
                largeIcon = active?.getLargeIcon(),
                onlyAlertOnce = true,
                otp = otpToShow(fresh = null, carried = active?.let(::otpFrom), now = System.currentTimeMillis()),
            )
            AppNotifications.post(context, notificationIdFor(roomId), builder, TAG)
        }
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
