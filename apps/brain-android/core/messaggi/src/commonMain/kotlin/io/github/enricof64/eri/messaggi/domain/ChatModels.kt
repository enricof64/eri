// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import kotlinx.serialization.Serializable

/** One "@" mention participant — [userId] is the full MXID (what the wire `m.mentions.user_ids`/
 * matrix.to pill actually needs); [displayName] means something slightly different depending on
 * which side of the feature produced it (feature request: "@" mention support — see
 * [io.github.enricof64.eri.messaggi.data.MatrixDto.kt]'s own `mentionDisplayPairs`/
 * `mentionMessageContent` doc for the verified mautrix-whatsapp wire behaviour behind both):
 *  - from [RoomAccumulator.membersFor] (the composer's autocomplete candidates): a normalized
 *    contact name with NO leading `@` — the same [RoomAccumulator.resolvedMemberName] chain a
 *    message bubble's own sender name already goes through, never a raw MXID. The composer adds
 *    the `@` itself when inserting a selection into the draft.
 *  - from [ChatMessage.mentions] (an already-sent/received message): the EXACT literal text
 *    already present in that message's [ChatMessage.body] at the mention's spot — WITH a leading
 *    `@` for a message the owner composed here (the composer never strips it), WITHOUT one for a
 *    real incoming WhatsApp mention (mautrix-whatsapp's own bridge code drops the `@` when it
 *    substitutes the WhatsApp "@<number>" token for the resolved name — verified in
 *    `pkg/msgconv/from-whatsapp.go`'s `addMentions`). Never a raw MXID either way.
 *
 * [avatarMxc] (bug fix: "quando taggo qualcuno posso vedere anche la sua foto?" — the
 * autocomplete dropdown rendered a bare name, no photo at all) is only ever populated from
 * [RoomAccumulator.membersFor]'s per-member `m.room.member` `avatar_url` ([RoomAccumulator]'s own
 * `RoomState.memberAvatars` doc) — `null` for a member the bridge never sent an avatar for, and
 * always `null` on the [ChatMessage.mentions] side (a sent message's literal mention text has no
 * use for an avatar at all). */
@Serializable
data class RoomMention(val userId: String, val displayName: String, val avatarMxc: String? = null)

/** One aggregated emoji reaction on a [ChatMessage] (feature request: `m.reaction` support — the
 * module had zero before this, see `push/MessaggiNotifier.kt`'s own doc-comment listing it as an
 * example of a non-message event type to ignore). [key] is the literal Matrix `m.relates_to.key`
 * (an emoji, exactly as the sender's client put it on the wire — never normalized/re-encoded, so a
 * variation-selector mismatch between this app's own quick-react row and a bridged sender's exact
 * codepoints would show as two separate pills rather than one merged count; not verified against a
 * real WhatsApp round trip, same honest limit every other bridge-dependent guess in this module
 * already states). [count] is how many distinct senders currently hold this key on this message
 * (one reaction per sender per key — Matrix itself rejects a second `m.annotation` with the same
 * sender/key/target as `M_DUPLICATE_ANNOTATION`, so [count] is never inflated by a resend).
 * [mine] is `true` iff this account's own exact MXID (never the [ChatMessage.mine] ghost-fallback
 * — see that field's own doc) is one of the senders: a reaction this app sends is always sent as
 * the real account, never through a ghost, so [RoomAccumulator.isOwnGhost]'s own trick does not
 * apply here the way it does for [ChatMessage.mine] itself — a known, narrower limit than that
 * field's, stated rather than silently reused. */
@Serializable
data class MessageReaction(val key: String, val count: Int, val mine: Boolean)

/** Which bridge a room comes from, read from its `m.bridge` state event's `protocol.id`. */
@Serializable
enum class RoomSource {
    WHATSAPP,
    SMS_RCS,
    /** Instagram direct messages (`mautrix-instagram`, protocol id `instagram`; SPEC §720). */
    INSTAGRAM,
    OTHER,
    ;

    companion object {
        /** `protocol.id` as mautrix sets it. Verified live in Postgres, 2026-11-10: the account's
         * own space (the "personal filtering space") carries the bare `"gmessages"` id, but every
         * actual portal room carries `"gmessages-rcs"` or `"gmessages-sms"` instead — the bare id
         * alone (the only thing this matched before this fix) classified every single SMS/RCS
         * portal as [OTHER], which silently broke the chat-list source badge (fell back to the
         * generic "Chat"/grey icon) for all of them; [categories]/[accounts] still worked because
         * those are driven by the *account space*'s own bridge event, never a portal's. */
        fun fromProtocolId(id: String?): RoomSource = when (id) {
            "whatsapp" -> WHATSAPP
            "gmessages", "gmessages-rcs", "gmessages-sms" -> SMS_RCS
            "instagram" -> INSTAGRAM
            else -> OTHER
        }

        /** [fromProtocolId], then the other places a bridge names itself when `protocol.id` is missing or
         * unexpected: the Beeper-style `com.beeper.bridge_name` and the bridge bot's own mxid (`@instagrambot:…`,
         * the mautrix-instagram default). Only ever upgrades an [OTHER] to [INSTAGRAM]; never touches the others. */
        fun fromBridge(protocolId: String?, bridgeName: String?, bridgeBot: String?): RoomSource {
            val byProtocol = fromProtocolId(protocolId)
            if (byProtocol != OTHER) return byProtocol
            if (bridgeName?.trim()?.lowercase() == "instagram") return INSTAGRAM
            val bot = bridgeBot?.removePrefix("@")?.substringBefore(':')?.lowercase()
            return if (bot == "instagrambot" || bot == "instagram") INSTAGRAM else OTHER
        }
    }
}

/** A message inside a room, already resolved to plain text for the MVP (see README: no inline
 * media rendering yet — a photo/file still shows as a line with its filename, picked by [msgtype]).
 *
 * [mine] is for DISPLAY only (which side of the conversation a bubble sits on) and is `true` for
 * `sender == <this account's own MXID>` **or** for one of the owner's own WhatsApp-ghost ids — see
 * [RoomAccumulator.isOwnGhost]'s doc, which supersedes the earlier assumption in this file (the
 * one that follows was checked, and does NOT hold): double-puppeting is NOT broadly disabled —
 * verified in Postgres, the account's own MXID (`@alice:example.org`) is the sender of ~99% of its own portal messages — but a small,
 * still-active handful of specific 1:1 portals keep landing his own WhatsApp-sent messages on a
 * ghost of his own number instead, confirmed ongoing as of 2026-11-09 (ghost-sender timestamps
 * right up to the same day, interleaved with correctly-attributed ones in the very same room —
 * this is not stale pre-fix history). Matrix events are immutable, so this can only be corrected
 * for display, in the app; there is no bridge command that re-attributes a sender after the fact.
 *
 * For anything that actually needs the owner's TRUE identity rather than the display fallback (e.g.
 * whether a message can be edited — only one he, not a ghost, can ever have the credentials for),
 * compare `sender` to the account's own MXID directly instead of trusting [mine]. */
@Serializable
data class ChatMessage(
    val eventId: String,
    val roomId: String,
    val sender: String,
    /** Display name of [sender]. Only trustworthy right after [RoomAccumulator.messagesFor] (or
     * the room list's preview) builds it — both resolve it fresh on every read via
     * [RoomAccumulator.resolveDisplayName], never a raw MXID, and never frozen at insert time so
     * a later contact match or bridge rename is picked up retroactively. */
    val senderName: String,
    val body: String,
    val timestampMillis: Long,
    val mine: Boolean,
    /** `content.msgtype`, e.g. `"m.text"`, `"m.image"`, `"m.notice"` (a bridge/system line). */
    val msgtype: String = "m.text",
    /** True once an `m.replace` edit has been folded into [body] (see [RoomAccumulator]). */
    val edited: Boolean = false,
    /** `content.url`: the `mxc://` location of the main file for `m.image`/`m.video`/`m.audio`/
     * `m.file`. Null for anything else, and also null for the rare media event the bridge sent
     * with no recognizable `url` at all (verified live on a handful of `m.video` events — the
     * UI then falls back to the same text placeholder it always had). */
    val mediaUrl: String? = null,
    /** `content.info.mimetype`. Verified live: sometimes a generic `"application/octet-stream"`
     * (a `m.video` event where the bridge never detected the real type) — callers that need to
     * know the real container should not trust this blindly, same caveat as upstream. */
    val mediaMimeType: String? = null,
    val mediaSizeBytes: Long? = null,
    /** `content.info.w`/`.h` — present for `m.image`, absent for `m.video` on this bridge
     * (verified live: never populated there) and for `m.audio`. */
    val mediaWidth: Int? = null,
    val mediaHeight: Int? = null,
    /** `content.info.duration`, milliseconds — present for `m.audio`, absent for `m.video` here. */
    val mediaDurationMillis: Long? = null,
    /** `content.org.matrix.msc3245.voice` key present (even as `{}`) — a voice note, not a plain
     * audio file attachment. Both bridges distinguish the two on sending (see
     * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.sendAudio]'s doc). */
    val mediaIsVoice: Boolean = false,
    /** `content.geo_uri` for an `m.location` message, e.g. `"geo:45.123,7.654"`. Null for every
     * other msgtype. */
    val geoUri: String? = null,
    /** `content.filename` for an `m.file` attachment — the ORIGINAL filename, distinct from
     * [body] (bug fix: a real-device report showed the file bubble labelled plainly "File"). Per
     * the Matrix spec `body` is the primary/caption field and `filename` is only set when `body`
     * holds something else (a caption) — but `mediaMessageContent`'s own doc notes this app sends
     * the two as the SAME string on the way out, and the live bridges were seen leaving `body`
     * generic/blank on the way in while `filename` carried the real name, so [fileDisplayName]
     * prefers this field first. Null for every msgtype that isn't `m.file`, and also null for an
     * `m.file` event where the bridge genuinely never set it (see [fileDisplayName]'s own
     * `body`/placeholder fallback for that case). */
    val mediaFilename: String? = null,
    /** "@" mentions this message carries (feature request: "@" mention support — today's module
     * had zero: no "mention"/"m.mentions" anywhere in it before this). Parsed once by
     * [RoomAccumulator.addOrEditMessage] from the raw event content ([RoomMention]'s own doc on
     * what [RoomMention.displayName] means here) and never re-resolved on a later read, UNLIKE
     * [senderName]/[mine] — see [RoomMention]'s own doc for why: it is already the exact literal
     * text present in [body], and re-resolving it through a different name would just break that
     * match. Empty for the overwhelming majority of messages. */
    val mentions: List<RoomMention> = emptyList(),
    /** Aggregated `m.reaction` annotations on this message (feature request — see [MessageReaction]'s
     * own doc), recomputed on every read by [RoomAccumulator.messagesFor] from its own
     * `RoomState.reactions`, exactly like [senderName]/[mine] are — NEVER folded into [body] and
     * never frozen at insert time, since a reaction can be added/removed well after the message
     * itself was sent. Empty for the overwhelming majority of messages (same expectation
     * [mentions] already states for its own feature). Insertion-ordered by which emoji was first
     * reacted with on this message, not by count — a stable, low-surprise pill order rather than
     * one that reshuffles every time a count changes. */
    val reactions: List<MessageReaction> = emptyList(),
    /** `content.m.relates_to.m.in_reply_to.event_id`: the message this one quotes (a real Matrix
     * reply, which mautrix-whatsapp/gmessages turn into a native quoted reply and back). Null for
     * an ordinary message. See [resolveReplyQuote] for how the UI looks the original up. */
    val replyToEventId: String? = null,
    /** A message that exists ONLY on this phone (read from the Telephony provider, no matching
     * Matrix event — see [io.github.enricof64.eri.messaggi.domain.sms.SmsMerge]): never a Matrix
     * event, never sent to a server. The bubble shows a small «from this phone» marker. */
    val fromPhone: Boolean = false,
    /** SPEC §683: the other party's `m.read` receipt covers this message and it is the newest own message
     * that does (a 1:1 only, set by [RoomAccumulator.messagesFor], never persisted). */
    val readByOther: Boolean = false,
    /** SPEC §697: the caption of an `m.image`/`m.video`/`m.audio`/`m.file` (see [mediaCaption]): text shown UNDER
     * the media, e.g. a WhatsApp Business order message that arrives as an image whose body is the whole text.
     * Null for a plain attachment and for every other msgtype. */
    val caption: String? = null,
    /** SPEC §707: an `m.video` the bridge marked as a GIF (`info.fi.mau.loop` / `fi.mau.gif`): shown looped, muted,
     * without controls, previewed as «GIF». */
    val mediaIsGif: Boolean = false,
    /** SPEC §720: a card the bridge itself sent with the event (a shared Instagram post/reel, or the link preview the
     * bridge attached to a text): shown as a card with thumbnail, title, caption and an «open» button. Null otherwise. */
    val sharedLink: SharedLink? = null,
)

/** Every [body] span that one of [mentions] literally refers to (feature request: visually
 * highlighting a received/sent "@" mention in the bubble) — a plain, best-effort
 * [String.indexOf] of each [RoomMention.displayName] exactly as stored (see that type's own doc:
 * it IS the literal substring, with or without a leading `@` depending on which side produced the
 * message). A mention whose text does not occur verbatim in [body] (vanishingly rare given how it
 * is produced, but not impossible — an `m.mentions`-only id with no matching pill, see
 * [io.github.enricof64.eri.messaggi.data.MatrixDto.kt]'s `mentionDisplayPairs` doc) is simply
 * skipped, never highlighted at the wrong range. Pure function, no Compose/Android dependency, so
 * it is unit-testable with plain strings; [io.github.enricof64.eri.messaggi.ui.ConversationScreen]
 * turns the result into bold `AnnotatedString` spans. */
fun mentionHighlightRanges(body: String, mentions: List<RoomMention>): List<IntRange> =
    mentions.mapNotNull { mention ->
        if (mention.displayName.isBlank()) return@mapNotNull null
        val idx = body.indexOf(mention.displayName)
        if (idx < 0) null else idx until (idx + mention.displayName.length)
    }.sortedBy { it.first }

/** The real filename to show for an `m.file` attachment (bug fix — see [ChatMessage.mediaFilename]'s
 * own doc): [mediaFilename] first, then [ChatMessage.body] (near-certainly the filename too, per
 * the Matrix spec, whenever the bridge left `filename` unset), and only a generic placeholder when
 * literally neither is populated. Never used for any other msgtype — those have their own
 * localized preview text ([io.github.enricof64.eri.messaggi.ui.mediaPreviewText]'s own doc). */
val ChatMessage.fileDisplayName: String?
    get() = mediaFilename?.takeIf { it.isNotBlank() } ?: body.takeIf { it.isNotBlank() }

/** One discovered account/bridge filter: a Matrix "personal filtering space" (one per bridged
 * login) — never a WhatsApp *community* space, those are excluded on purpose (see
 * [RoomAccumulator]). [id] is the stable key used for filtering ([ChatRoom.categories] and the
 * UI's `selectedCategory`); [label] is what the owner sees. Both WhatsApp numbers keep their own
 * [id]/[label] (he wants to tell them apart), but every SMS/RCS login collapses onto one shared
 * id/label — splitting that by SIM would be a near-empty filter (verified: only 2 of 25 SMS/RCS
 * conversations use the IT number), so the UI only ever shows one unified "SMS/RCS" entry. */
data class ChatCategory(val id: String, val label: String, val source: RoomSource)

/** A WhatsApp/SMS-RCS login the "new chat" flow (P3 punch list point 2) can start a conversation
 * from — one per [ChatCategory]. [loginId] and [managementRoomId] are exactly what sending a
 * `start-chat` bot command needs (see [RoomAccumulator.accounts]): the bridge's own login id
 * (`fi.mau.receiver` in its `m.bridge` state event, omitted when the bridge has a single login)
 * and the bridge bot's 1:1 management room with the owner. */
data class MessagingAccount(
    val categoryId: String,
    val label: String,
    val source: RoomSource,
    val loginId: String?,
    val managementRoomId: String?,
)

/** One unified chat-list entry: a bridged portal room — never a bridge's own management room,
 * and never a space (account or community) itself. */
data class ChatRoom(
    val roomId: String,
    val displayName: String,
    val source: RoomSource,
    val avatarMxc: String? = null,
    val lastMessage: ChatMessage? = null,
    val unreadCount: Int = 0,
    /** The account-space categories this room belongs to — directly, or transitively through a
     * WhatsApp community space (see [RoomAccumulator.accountCategoriesFor]: the community itself
     * never becomes a filter, but its chats still carry their account's category here). A shared
     * group room can belong to more than one account, so this is a set, not a single value. */
    val categories: Set<ChatCategory> = emptySet(),
    /** From an `m.tag`/`m.favourite` account-data event (P3 feedback point 2) — pinned rooms sort
     * first in [RoomAccumulator.rooms], ahead of the normal newest-first order. A plain Matrix
     * room tag, not a local-only flag, so it is visible from any other Matrix client too. */
    val pinned: Boolean = false,
    /** Best-effort bare phone number for the other party of a 1:1 room (P3 feedback point 3: tap
     * the title to open its native Android contact card). `null` whenever nothing the bridge
     * exposes over Matrix is phone-shaped for that contact — most commonly a WhatsApp contact
     * hidden behind a LID with no number anywhere in sight (see
     * [RoomAccumulator.otherPartyPhoneCandidate]'s doc) — the UI then does nothing, never guesses. */
    val contactPhoneCandidate: String? = null,
    /** From the `u.eri.archived` room tag (feature request: "metterla in archivio") — same account-
     * data mechanism as [pinned], see [RoomAccumulator]'s own doc on why a custom tag, not
     * `m.lowpriority`. A room never shows in the normal Fissate/Chat/Canali groups while this is
     * `true`; only the separate Archivio destination (see `ChatListScreen`'s own doc) does. */
    val archived: Boolean = false,
    /** Whether a Matrix push-rule override currently silences this room (feature request:
     * "posso silenziare la chat") — the actual, server-side, cross-client truth (see
     * [RoomAccumulator]'s own doc on where this is read from `/sync`'s global account data), not
     * a local-only flag. Covers BOTH "per sempre" and an active timed mute; the timed options'
     * own expiry is a local-only detail the UI/engine track separately (see
     * `RoomLocalPrefs.muteExpiryAtFor`'s doc) — this field alone cannot distinguish the two, which
     * is fine: the row only ever needs to know "silenced right now or not". */
    val muted: Boolean = false,
    /** This room's `m.room.power_levels` content, resolved for THIS user (`users[myUserId]`,
     * falling back to `users_default`, falling back to the Matrix spec default of `0` if the
     * whole state event is missing — see [isChannelByPowerLevel]'s own doc). `0` (the universal
     * default) for a room whose `power_levels` this client has not seen yet. */
    val myPowerLevel: Int = 0,
    /** The power level required to send `m.room.message` in this room: `events["m.room.message"]`
     * if the event sets one, else `events_default`, else the spec default `0` — same fallback
     * chain as [myPowerLevel]. See [isChannelByPowerLevel]'s own doc. */
    val sendMessageRequiredLevel: Int = 0,
    /** From the stable `m.marked_unread` room account-data event (feature request: "come su
     * whatsapp... rimettere la chat come da leggere" — swipe right to force a chat back to unread
     * even though it has genuinely been read). Deliberately kept SEPARATE from [unreadCount]
     * rather than folded into it: a UI that needs "is this unread at all" should use [showsAsUnread]
     * below; one that needs the real server-computed number (a badge, an ERI summary) must keep
     * reading [unreadCount] alone, never a fabricated nonzero value — see
     * [io.github.enricof64.eri.messaggi.data.MatrixApi.setMarkedUnread]'s own doc on why this is
     * the spec-correct mechanism, not a local fake count. */
    val manuallyMarkedUnread: Boolean = false,
    /** The SMS conversation key ([io.github.enricof64.eri.messaggi.domain.sms.SmsAddress.key]) of
     * the local SMS thread merged into this room (or this synthetic `local-sms:` room's own key);
     * `null` for every room with no local SMS attached. See `domain/sms/UnifiedRooms.kt`. */
    val smsKey: String? = null,
    /** Bodies of this conversation's local SMS, so the chat-list search also finds text that only
     * exists on this phone (references to the same strings, no copies). Empty without local SMS. */
    val searchBodies: List<String> = emptyList(),
    /** The room has an `m.room.encryption` state event (end-to-end encrypted): the homeserver must not be told what is in it (no link previews). Both bridges run unencrypted, so today this is `false` everywhere. */
    val encrypted: Boolean = false,
    /** WhatsApp Status (stories) room, see [WhatsAppStatus]: hidden unless «Show WhatsApp statuses» is on. */
    val statusBroadcast: Boolean = false,
) {
    /** Sort key for the unified chronological list: rooms with no message yet sink to the bottom. */
    val sortTimestamp: Long get() = lastMessage?.timestampMillis ?: 0L

    /** Whether this room should read as "unread" anywhere in the UI (the "Non lette" filter, the
     * bold name / `t1` time in [io.github.enricof64.eri.messaggi.ui.ChatListScreen]'s own
     * `ListaRow`): a REAL nonzero [unreadCount] OR the manual [manuallyMarkedUnread] flag, either
     * one. Never used to pick what number/indicator to actually render — a badge must keep showing
     * [unreadCount] as-is (zero genuinely means zero new messages), and the manual-only case shows
     * a plain dot instead of a fabricated count — see `ListaRow`'s own doc. */
    val showsAsUnread: Boolean get() = unreadCount > 0 || manuallyMarkedUnread
}

/**
 * The general, Matrix-native broadcast/channel signal (feature request: auto-detect a WhatsApp
 * broadcast channel like a subscribed newsletter, and route it into "Canali" instead of burying
 * it among normal chats): true when the current user's own effective power level in a room is
 * LESS than the level required to send a message there — "I am in this room but cannot post in
 * it", exactly a read-only broadcast channel's defining property. Not a WhatsApp-bridge-specific
 * heuristic: any room shaped this way (a moderated space, a future non-WhatsApp broadcast room,
 * ...) is caught the same way, with no per-bridge special-casing. Verified against real
 * `power_levels` content read from the live homeserver: a genuine broadcast channel sets
 * `events_default` above the (absent, so default `0`) level this user has there; two ordinary
 * rooms compared alongside it (a multi-person group, a 1:1) both set `events_default: 0`, so
 * everyone — including a user with no explicit entry — can post, and neither false-positives.
 *
 * A pure function over the two already-resolved ints (see [ChatRoom.myPowerLevel]/
 * [ChatRoom.sendMessageRequiredLevel]) rather than raw JSON, so it is trivial to unit-test with
 * made-up levels, no `power_levels` event shape involved.
 */
fun isChannelByPowerLevel(myPowerLevel: Int, sendMessageRequiredLevel: Int): Boolean =
    myPowerLevel < sendMessageRequiredLevel

/** The "Silenzia" duration options (feature request: "per sempre, o per tipo 8 ore, 1 giorno,
 * 1 settimana"). [FOREVER] sets the Matrix push-rule override with no local expiry tracked at
 * all (see `MatrixApi.setRoomMuteRule`'s doc); the other three ALSO set that same rule (so
 * notifications are actually silenced for the window, not just hidden in this app's own UI), but
 * additionally remember a local wake-up timestamp — see [muteExpiryAtMillis]. */
enum class MuteDuration(val millis: Long?) {
    FOREVER(null),
    HOURS_8(8 * 60 * 60 * 1000L),
    DAY_1(24 * 60 * 60 * 1000L),
    WEEK_1(7 * 24 * 60 * 60 * 1000L),
}

/** The absolute wake-up instant for a timed mute started at [nowMillis], or `null` for
 * [MuteDuration.FOREVER] (nothing to schedule — see that case's own doc). A pure function so the
 * 8h/1d/1w arithmetic is unit-testable without a clock/Android dependency. */
fun muteExpiryAtMillis(duration: MuteDuration, nowMillis: Long): Long? =
    duration.millis?.let { nowMillis + it }

/** The persistable shape of [RoomAccumulator]'s internal `RoomState` — everything EXCEPT its
 * message list (that travels separately in [RoomExport.messages], one row per message, so an
 * incremental persist never has to rewrite a whole room's history to update one field like
 * [unreadCount] or [backfillToken]). Round-tripped through [RoomAccumulator.drainDirty] /
 * [RoomAccumulator.restore] so a process restart resumes from exactly the state the live `/sync`
 * loop had built, not from an empty accumulator — see `MatrixSyncEngine.start`'s doc.
 *
 * Persisting this (not just the derived [ChatRoom]/[ChatCategory] lists) is what lets
 * [RoomAccumulator.restore] resume an INCREMENTAL `/sync` after a restart: [MatrixApi]'s
 * `lazy_load_members` filter (see its own doc) only resends a member's `m.room.member` once per
 * connection lifetime, so [names]/[members] have to survive the restart themselves, in the cache,
 * or a contact/sender name silently reverts to a placeholder the next time this room's state is
 * read — never observed live (every portal on the real homeserver carries its own `m.room.name`,
 * verified 2026-11-10: 404/404), but [names] still backs [RoomAccumulator.resolvedMemberName] for
 * group senders and [RoomAccumulator.isOwnGhost], both still exercised daily. */
@Serializable
data class RoomSnapshot(
    val roomId: String,
    val name: String? = null,
    val isPortal: Boolean = false,
    val isSpace: Boolean = false,
    val isAccountSpace: Boolean = false,
    val bridgeBot: String? = null,
    val loginId: String? = null,
    /** Mirrors the accumulator's `statusPortal` (WhatsApp `status@broadcast`); old rows decode `false`. */
    val statusPortal: Boolean = false,
    val source: RoomSource = RoomSource.OTHER,
    val avatarMxc: String? = null,
    val unreadCount: Int = 0,
    val backfillToken: String? = null,
    val pinned: Boolean = false,
    /** Mirrors [ChatRoom.archived] (the `u.eri.archived` tag) — added together with [muted]/
     * [myPowerLevel]/[sendMessageRequiredLevel] below; `BrainJson`'s `coerceInputValues` means a
     * row written by an older APK (before this field existed) just decodes it at this default
     * (`false`/`0`), same as any other field added here, never a crash or a migration. */
    val archived: Boolean = false,
    val muted: Boolean = false,
    /** Mirrors [ChatRoom.manuallyMarkedUnread] — persisted (unlike
     * [RoomAccumulator.RoomState.readUpToEventId]) for the reason that field's own doc gives: a
     * `/sync` only resends an account-data event when it changes, so this has to survive a restart
     * on its own, the same way [pinned]/[archived]/[muted] already do. */
    val manuallyMarkedUnread: Boolean = false,
    val myPowerLevel: Int = 0,
    val sendMessageRequiredLevel: Int = 0,
    /** Mirrors [ChatRoom.encrypted]; persisted because an unchanged incremental sync never resends the state event. */
    val encrypted: Boolean = false,
    val generation: Int = 0,
    val members: Set<String> = emptySet(),
    val names: Map<String, String> = emptyMap(),
    /** Mirrors [RoomAccumulator.RoomState.memberAvatars] (bug fix: the "@" mention dropdown had
     * no photo at all — see [RoomMention.avatarMxc]'s own doc) — same round-trip reasoning as
     * [names] right above: a member's `m.room.member` `avatar_url` is lazy-loaded too, so this has
     * to survive a restart on its own rather than waiting for a live event to repeat it. */
    val memberAvatars: Map<String, String> = emptyMap(),
    /** This room's own `m.space.child` children, ONLY meaningful when this snapshot's room is
     * itself a space — [RoomAccumulator.spaceMemberships] is keyed the other way around (by
     * child), so [RoomAccumulator.restore] rebuilds that reverse map from this field instead of
     * persisting it directly; without this, every account category would vanish on restart until
     * the next live `m.space.child` event happened to repeat it (which a normal, non-gappy
     * incremental sync never does). */
    val spaceChildren: Set<String> = emptySet(),
    /** Mirrors [RoomAccumulator.RoomState.reactions] (feature request: `m.reaction` support) —
     * `targetEventId -> emoji key -> senderId -> that reaction's own event id`. Persisted for the
     * same reason [memberAvatars]/[names] are (see their own doc): a `m.reaction` event, once
     * seen, is never resent by an unchanged incremental `/sync` either, so this has to survive a
     * restart on its own or a reaction added before the last app close would silently vanish from
     * the UI until something else touched that message's reactions again — which, for a quiet
     * chat, may be never. [RoomAccumulator.restore] rebuilds the reverse `reactionIndex` (keyed by
     * the reaction's OWN event id, for O(1) redaction lookup) from this forward map, the same
     * "forward snapshot persisted, reverse index rebuilt on load" split [spaceMemberships]'s own
     * doc already uses for `m.space.child`. */
    val reactions: Map<String, Map<String, Map<String, String>>> = emptyMap(),
)

/** One room's full export for [RoomAccumulator.drainDirty] / [MessaggiLocalStore.writeBatch] —
 * [messages] is the room's RAW stored list (the same placeholder `senderName`/`mine` values
 * [RoomAccumulator.addOrEditMessage] inserts, never the display-resolved ones [ChatRoom.lastMessage]/
 * [RoomAccumulator.messagesFor] compute on every read), so re-resolving them after
 * [RoomAccumulator.restore] behaves identically to a live room that was never persisted. */
data class RoomExport(val snapshot: RoomSnapshot, val messages: List<ChatMessage>)
