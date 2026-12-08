// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.SyncResponse
import io.github.enricof64.eri.messaggi.data.bool
import io.github.enricof64.eri.messaggi.data.geoUri
import io.github.enricof64.eri.messaggi.data.info
import io.github.enricof64.eri.messaggi.data.inReplyToEventId
import io.github.enricof64.eri.messaggi.data.stripReplyFallback
import io.github.enricof64.eri.messaggi.data.isGifVideo
import io.github.enricof64.eri.messaggi.data.isVoiceMessage
import io.github.enricof64.eri.messaggi.data.long
import io.github.enricof64.eri.messaggi.data.int
import io.github.enricof64.eri.messaggi.data.mediaUrl
import io.github.enricof64.eri.messaggi.data.mentionDisplayPairs
import io.github.enricof64.eri.messaggi.data.newContent
import io.github.enricof64.eri.messaggi.data.obj
import io.github.enricof64.eri.messaggi.data.redactedEventId
import io.github.enricof64.eri.messaggi.data.relType
import io.github.enricof64.eri.messaggi.data.relatesToEventId
import io.github.enricof64.eri.messaggi.data.relatesToKey
import io.github.enricof64.eri.messaggi.data.str
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject

/**
 * Folds `/sync` batches into a chat-list + per-room timeline. Pure and
 * synchronous on purpose (no coroutines, no Android types) so it is testable
 * with plain constructed DTOs or captured JSON, without a running server.
 *
 * A room only shows up in [rooms] once it has an `m.bridge` (or the older
 * `uk.half-shot.bridge`) state event with a `protocol.id` — that is exactly
 * the discriminator mautrix-whatsapp/mautrix-gmessages set on a bridged
 * portal, and exactly what a bridge's own 1:1 management room (used for bot
 * commands like `login`/`start-chat`) never has. Verified against the live
 * rooms on the live homeserver on 2026-11-09.
 *
 * Each bridged account also owns a Matrix *space* (one per login): "WhatsApp
 * (+33...)", "WhatsApp (+39...)". That space's own `m.bridge` event also
 * carries `protocol.id`, so by the rule above it would otherwise show up as a
 * *fake, empty, no-op chat row* too — verified live: all 4 of the owner's spaces
 * (2 WhatsApp account spaces, 2 WhatsApp community spaces) passed the old
 * `isPortal` check before this fix. [rooms] now excludes every space,
 * account or community alike.
 *
 * Not every space is an *account* category, though. Verified live on
 * 2026-11-09 against the real homeserver: a WhatsApp *community* ("Example
 * Community", "Example Club") is *also* an `m.space` room with its own `m.bridge`
 * event, but that event's `com.beeper.room_type(.v2)` is `"space"`, never
 * `"personal_filtering_space"` — only an account's own space carries that
 * value (equivalently, `channel.id == "__personal_filtering_space__"`).
 * [categories] and [accounts] only ever surface account spaces; a community
 * never becomes a filter. The punch list's original assumption that
 * communities are nested *inside* the account space via `m.space.child` did
 * NOT hold on the live server (checked directly in Postgres: zero such state
 * events) — a community is its own independent top-level space, and nothing
 * visible over the Matrix API links its child chats back to one specific
 * login. [accountCategoriesFor] climbs through a community parent to look for
 * an account-space grandparent anyway (cheap, and correct if that link is
 * ever added bridge-side), but today a community's chats simply get no
 * category and only show up in "Tutte" — an honest limit of what the bridge
 * exposes, not something worth faking with a guess.
 */
class RoomAccumulator(
    private val myUserId: String,
    /** Looks up an Android contact's name for a phone-shaped string (digits, optionally with a
     * leading `+`/spaces/dashes). Returns `null` when nothing matches — the caller then falls
     * back to whatever name the bridge already gave. Pure function, injected so this class stays
     * Android-free; see `AndroidContactNameResolver` in the `data` layer for the real one. */
    private val resolveContact: (String) -> String? = { null },
) {
    private val rooms = LinkedHashMap<String, RoomState>()

    /** childRoomId -> set of space roomIds it is currently an `m.space.child` of. A room leaves a
     * space when the corresponding state event's content goes empty (the Matrix convention for
     * retracting a state relation), so this is kept in sync both ways, not just added to. */
    private val spaceMemberships = LinkedHashMap<String, MutableSet<String>>()

    /** Rooms touched since the last [drainDirty] — every mutator below (`applySync`,
     * [prependHistory], [markRead], [setPinned]) adds to this instead of writing straight to a
     * local store itself: this class stays Android-free (class doc) and knows nothing of SQLite.
     * `MatrixSyncEngine` drains it after every change it makes and hands the result to
     * `MessaggiLocalStore` — see that engine's doc for why that write happens before its next
     * `/sync`, not just at some later point. */
    private val dirtyRoomIds = mutableSetOf<String>()

    /** reactionEventId -> which (target message, emoji key, sender) it is annotating — a reverse
     * index of every `RoomState.reactions` forward map, rebuilt from [RoomSnapshot.reactions] in
     * [restore] (same "forward snapshot persisted, reverse index rebuilt on load" split
     * [spaceMemberships] already uses for `m.space.child`), so an `m.room.redaction` targeting a
     * REACTION (not a message) can find and remove the right entry in O(1) without scanning every
     * message's own reaction map. Keyed GLOBALLY (not per-room) because a Matrix event id is
     * globally unique and a redaction can only ever target a reaction in the same room it was
     * sent to — the caller's own `roomId` (already in hand from [applyEvent]'s parameter) is
     * always the right `RoomState` to mutate, so this index itself needs no room id in the value. */
    private val reactionIndex = mutableMapOf<String, ReactionLocation>()
    private data class ReactionLocation(val targetEventId: String, val key: String, val senderId: String)

    /** The full set of currently-muted room ids, as of the last `m.push_rules` global account-data
     * event seen (see [applySync]) — remembered here (not just applied to [rooms] on the spot) so
     * a room created later in the SAME batch, or in a future one, still starts out with the
     * correct [RoomState.muted] instead of the default `false` until its own next push-rule
     * change happens to repeat it (which, per ordinary Matrix account-data semantics, may be
     * never — the server does not resend an unchanged `m.push_rules`). */
    private var mutedRoomIds: Set<String> = emptySet()

    private class RoomState {
        /** `m.read` receipts of the other members, user id -> event id (SPEC §683). Not persisted. */
        val readReceipts: MutableMap<String, String> = HashMap()
        /** Members currently typing (`m.typing`, SPEC §684). Not persisted. */
        var typingUsers: Set<String> = emptySet()
        var name: String? = null
        var isPortal: Boolean = false
        var isSpace: Boolean = false
        /** True only for a bridge-login's own "personal filtering space" — never a community. */
        var isAccountSpace: Boolean = false
        /** The bridge portal is WhatsApp's `status@broadcast` (see [WhatsAppStatus]). */
        var statusPortal: Boolean = false
        /** `m.bridge.content.bridgebot`: the appservice bot's own MXID. Present on every portal
         * and every space (account or community) a bridge creates — used to find the bridge's
         * management room without hard-coding any bot's name (see [findManagementRoom]). */
        var bridgeBot: String? = null
        /** `m.bridge.content.channel["fi.mau.receiver"]`: the bridge's internal login id for this
         * account space — exactly the `<login ID>` argument `start-chat` expects. Null on a
         * community space, and on a bridge that only has one login (where it is also optional). */
        var loginId: String? = null
        var source: RoomSource = RoomSource.OTHER
        var avatarMxc: String? = null
        var unreadCount: Int = 0
        /** Set by [markRead] to the room's own latest known event id at the moment of the call —
         * a short-lived "told (or about to tell) the server everything up to here is read" marker,
         * consulted by [applySync] so a `/sync` response computed by the homeserver BEFORE it has
         * processed our read receipt (an in-flight long-poll racing the receipt, or the receipt
         * failing to send at all while offline — see `MatrixSyncEngine.markRead`'s own doc) does
         * not flip [unreadCount] back to its stale `unread_notifications.notification_count`.
         * Deliberately NOT persisted ([toExport]/[restore] leave it out): the real, durable fix is
         * the network receipt itself ([io.github.enricof64.eri.messaggi.data.MatrixApi.sendReadReceipt]),
         * not this field — this is only a short local bridge over the window before that receipt
         * is known to have landed, and a stale guard surviving a process restart would be strictly
         * worse than just falling back to whatever the server says. Cleared the moment the
         * server's own count agrees (`0`) or a newer message arrives — see [applySync]'s own doc
         * for exactly when. */
        var readUpToEventId: String? = null
        var backfillToken: String? = null
        /** From an `m.tag` *account data* event on this room: `true` iff `m.favourite` is one of
         * its tags (P3 feedback point 2 — "pin a chat"). Matrix tags are account data, not room
         * state: they live in `jr.accountData`, never `jr.state`/`jr.timeline` (see [applySync]),
         * and a tag event's content always *replaces* the whole tag set, never merges — so this
         * is simply reset to whatever the latest event says, like every other field here. */
        var pinned: Boolean = false
        /** From the SAME `m.tag` account-data event as [pinned] (a tag event's content always
         * REPLACES the whole tag set — see [pinned]'s own doc, the same convention applies here):
         * `true` iff [ARCHIVE_TAG] is one of this room's tags (feature request: "metterla in
         * archivio"). */
        var archived: Boolean = false
        /** Whether a Matrix push-rule override currently silences this room (feature request:
         * "posso silenziare la chat") — set from the GLOBAL `m.push_rules` account-data event,
         * never a per-room one (see [applySync]'s own doc on why that event is handled
         * differently from [pinned]/[archived] above). */
        var muted: Boolean = false
        /** From the stable `m.marked_unread` room *account-data* event (feature request: "come
         * su whatsapp... rimettere la chat come da leggere" — swipe right to force a chat back to
         * unread even though it has genuinely been read). The spec-defined, purpose-built flag for
         * exactly this UI (originally MSC2867, now stable) — a per-account signal independent of
         * the server's own `unread_notifications.notification_count`
         * ([RoomState.readUpToEventId]'s own doc covers that separate, server-computed number).
         * PERSISTED (unlike [readUpToEventId]): a `/sync` only resends an account-data event when
         * it actually changes (ordinary Matrix account-data semantics, same rule [mutedRoomIds]'s
         * own doc already relies on for `m.push_rules`), so this must survive a restore the same
         * way [pinned]/[archived]/[muted] do, or a process restart followed by a plain incremental
         * sync would silently forget a manually-marked-unread chat was ever marked at all — the
         * exact opposite failure mode of what [readUpToEventId] guards against, and the reason it
         * is deliberately NOT treated the same way as that field. */
        var manuallyMarkedUnread: Boolean = false
        /** This user's own effective power level in this room, from the latest
         * `m.room.power_levels` state event — see [isChannelByPowerLevel]'s own doc on the
         * fallback chain this already resolves (`users[myUserId]` -> `users_default` -> spec
         * default `0`). `0` (the spec default) until a `power_levels` event has actually been
         * seen for this room. */
        var myPowerLevel: Int = 0
        /** The power level required to send `m.room.message` here — same event, see
         * [isChannelByPowerLevel]'s own doc on its own fallback chain
         * (`events["m.room.message"]` -> `events_default` -> spec default `0`). Defaulting to `0`
         * alongside [myPowerLevel] defaulting to `0` means a room this client has no
         * `power_levels` for at all is never misclassified as a channel (`0 < 0` is `false`). */
        var sendMessageRequiredLevel: Int = 0
        /** An `m.room.encryption` state event was seen: the room is end-to-end encrypted (it never turns back). */
        var encrypted: Boolean = false
        /** Bumped every time a `limited` sync resets [messages] (see [applySync]). Lets a
         * [prependHistory] call started *before* that reset detect that its page is now stale
         * (fetched for a message list this room doesn't have anymore) and drop it instead of
         * re-introducing the very gap the reset just fixed, or clobbering the new token with its
         * own — `MatrixSyncEngine.loadOlder` reads this alongside the token it is about to fetch
         * with, under the same lock, so the two can never drift apart from its point of view. */
        var generation: Int = 0
        /** Who is *currently* joined — presence only, used for "who's the other side of this
         * DM" / "is this really the 2-person management room" checks. Never used for a name. */
        val members: MutableSet<String> = mutableSetOf()
        /** The last known displayname for every uid this room has ever told us about, joined or
         * not — a "leave" event still carries the departing member's `displayname` in its own
         * content, so this is never pruned: a departed group member's older messages keep their
         * real name instead of falling back to a generic placeholder. */
        val names: MutableMap<String, String> = mutableMapOf()
        /** The last known `m.room.member` `avatar_url` (an `mxc://` URI, same shape as
         * [avatarMxc] two fields up — Matrix's own wire name for a per-member photo, read from the
         * exact same event [names] already reads `displayname` from) for every uid this room has
         * ever told us about — same "never pruned, `?.let`-only update, joined or not" convention
         * as [names] right above, kept as a PARALLEL map rather than folded into a single
         * `Map<String, MemberInfo>` so every existing `Set<String>`-shaped use of [members] (the
         * 1:1 "other party" detection, the management-room check, ...) keeps compiling unchanged.
         * Feeds [RoomMention.avatarMxc] via [membersFor] (bug fix: "quando taggo qualcuno posso
         * vedere anche la sua foto?" — the mention dropdown had no photo at all). A uid simply
         * absent from this map means "no avatar ever seen for them", never "unknown" vs "known
         * empty" — same honest limit [RoomMention.avatarMxc]'s own doc already states. */
        val memberAvatars: MutableMap<String, String> = mutableMapOf()
        // ascending by timestamp, deduplicated by eventId.
        val messages: MutableList<ChatMessage> = mutableListOf()

        /** `targetEventId -> emoji key -> senderId -> that reaction's own event id` (feature
         * request: `m.reaction` support — see [MessageReaction]'s own doc). A `LinkedHashMap`-
         * backed nested structure so insertion order survives into [reactionsFor]'s own pill
         * ordering (see [ChatMessage.reactions]'s own doc on why: by first-reacted emoji, not by
         * count). Deliberately independent of whether [targetEventId] is currently present in
         * [messages] — see [putReaction]'s own doc: a reaction for a message not yet locally known
         * (e.g. it arrived over `/sync` before an older page carrying the message itself was
         * backfilled) must still aggregate correctly once that message does show up, exactly like
         * every other field here that is read fresh on every [messagesFor] call. */
        val reactions: MutableMap<String, MutableMap<String, MutableMap<String, String>>> = linkedMapOf()
    }

    fun applySync(sync: SyncResponse) {
        // GLOBAL account data (never per-room — see `SyncResponse.accountData`'s own doc), read
        // BEFORE the `rooms?.join ?: return` below on purpose: a quiet long-poll with nothing new
        // in any room still needs this to run on its own (muting a room from another Matrix
        // client changes NOTHING else about that room, so it may well not appear in `rooms.join`
        // at all on an incremental sync — see `MatrixApi.setRoomMuteRule`'s own doc on why the
        // actual rule is the cross-client source of truth, not a per-room event this loop would
        // otherwise see go by).
        sync.accountData?.events?.firstOrNull { it.type == "m.push_rules" }?.let { ev ->
            mutedRoomIds = extractMutedRoomIds(ev.content)
            for ((roomId, st) in rooms) {
                val newMuted = roomId in mutedRoomIds
                if (st.muted != newMuted) {
                    st.muted = newMuted
                    dirtyRoomIds += roomId
                }
            }
        }
        val joined = sync.rooms?.join ?: return
        for ((roomId, jr) in joined) {
            // A brand-new RoomState starts out already reflecting the last-known mute ruleset
            // (see [mutedRoomIds]'s own doc) — never the field's bare `false` default, which
            // would be wrong for a room muted before this client ever saw it (a cold/full sync
            // delivers the global `m.push_rules` event and every room in the same batch).
            val st = rooms.getOrPut(roomId) { RoomState().also { it.muted = roomId in mutedRoomIds } }
            dirtyRoomIds += roomId
            // A `limited: true` timeline means the homeserver skipped a chunk of this room's
            // history between the previous sync and this one (a stale `since` token after the
            // app was backgrounded a while on a busy room, or a bridge backfill burst) — the
            // messages already held are no longer contiguous with what is about to be applied,
            // so keeping them would silently show a gap as if the history were continuous.
            // Starting over from exactly this timeline (and from *its* `prev_batch`, not whatever
            // backfill token was held before) is the only honest option; scrolling up re-fetches
            // whatever is missing via the normal `loadOlder` path.
            if (jr.timeline?.limited == true && st.messages.isNotEmpty()) {
                st.messages.clear()
                st.backfillToken = jr.timeline.prevBatch
                st.generation++
            }
            jr.state?.events?.forEach { applyEvent(roomId, st, it) }
            jr.timeline?.events?.forEach { applyEvent(roomId, st, it) }
            jr.accountData?.events?.forEach { applyEvent(roomId, st, it) }
            jr.ephemeral?.events?.forEach { ev ->
                if (ev.type == "m.receipt") st.readReceipts.putAll(parseReadReceipts(ev.content))
                if (ev.type == "m.typing") st.typingUsers = parseTypingUsers(ev.content)
            }
            // Only set once per room (unless the reset above already forced it): the first page
            // back from here is the oldest point this client has ever seen for the room, whether
            // that came from the initial full sync or from a later limited one.
            if (st.backfillToken == null) jr.timeline?.prevBatch?.let { st.backfillToken = it }
            // See [RoomState.readUpToEventId]'s own doc: skip the server's count ONLY when we
            // have told it (or are about to) that everything up to the room's own latest message
            // is read AND nothing newer has arrived locally since — otherwise apply it normally,
            // same as before this guard existed, and drop the now-stale/no-longer-relevant guard.
            // This is what stops the exact bug reported live: without it, a `/sync` the homeserver
            // had already started computing before processing our read receipt (or one that never
            // arrives at all, offline) kept re-reporting the old count, silently overwriting the
            // local "read" right back to "unread" on the very next poll.
            jr.unreadNotifications?.let { notif ->
                val lastEventId = st.messages.lastOrNull()?.eventId
                val stillCaughtUpLocally = st.readUpToEventId != null && st.readUpToEventId == lastEventId
                if (!(stillCaughtUpLocally && notif.notificationCount != 0)) {
                    st.unreadCount = notif.notificationCount
                    st.readUpToEventId = null
                }
            }
        }
    }

    private fun applyEvent(roomId: String, st: RoomState, ev: MatrixEvent) {
        when (ev.type) {
            "m.room.create" -> if (ev.content.str("type") == "m.space") st.isSpace = true
            "m.room.name" -> ev.content.str("name")?.let { st.name = it }
            "m.room.avatar" -> ev.content.str("url")?.let { st.avatarMxc = it }
            "m.bridge", "uk.half-shot.bridge" -> {
                val protocolId = ev.content.obj("protocol")?.str("id")
                if (protocolId != null) {
                    st.isPortal = true
                    st.source = RoomSource.fromBridge(protocolId, ev.content.str("com.beeper.bridge_name"), ev.content.str("bridgebot"))
                }
                ev.content.str("bridgebot")?.let { st.bridgeBot = it }
                val channel = ev.content.obj("channel")
                val roomType = ev.content.str("com.beeper.room_type.v2") ?: ev.content.str("com.beeper.room_type")
                if (roomType == "personal_filtering_space" || channel?.str("id") == PERSONAL_FILTERING_SPACE_CHANNEL_ID) {
                    st.isAccountSpace = true
                }
                channel?.str("fi.mau.receiver")?.let { st.loginId = it }
                if (WhatsAppStatus.isStatusBridgeEvent(ev.stateKey, ev.content)) st.statusPortal = true
            }
            "m.room.member" -> {
                val uid = ev.stateKey ?: return
                val membership = ev.content.str("membership")
                // Captured before the leave/ban branch below: the content of a "leave" event
                // still carries the name the member had, and that is exactly the point of
                // keeping [RoomState.names] separate from presence (see its own doc).
                ev.content.str("displayname")?.let { st.names[uid] = it }
                // Same accessor, same `mxc://` shape, same "only update when present" rule as
                // `m.room.avatar`'s `url` two cases up — just the per-MEMBER field name Matrix
                // itself defines (see [RoomState.memberAvatars]'s own doc).
                ev.content.str("avatar_url")?.let { st.memberAvatars[uid] = it }
                if (membership == "leave" || membership == "ban") {
                    st.members.remove(uid)
                } else {
                    st.members += uid
                }
            }
            // State on the SPACE room (roomId here), keyed by the child room id. Empty content
            // retracts the relation (Matrix convention), a non-empty one (normally `{"via":[...]}`)
            // asserts it.
            "m.space.child" -> {
                val childId = ev.stateKey ?: return
                val set = spaceMemberships.getOrPut(childId) { mutableSetOf() }
                if (ev.content.isNotEmpty()) set += roomId else set -= roomId
            }
            "m.room.redaction" -> {
                val target = ev.redactedEventId ?: return
                st.messages.removeAll { it.eventId == target }
                // [target] is EITHER a message's own event id (the branch above) OR a reaction's
                // own event id (retracting it — Matrix reactions are retracted by redacting the
                // original `m.reaction`, never by sending a new event, see [MessageReaction]'s own
                // doc) — never both, so both cleanups below are safe to run unconditionally; the
                // one that does not apply is simply a no-op (`reactionIndex`/`st.reactions` has no
                // entry keyed by a plain message id, and vice versa).
                removeReactionByEventId(st, target)
                // The message [target] ITSELF had reactions on it (now meaningless: nothing left
                // to show them under) — drop them too, and their reverse-index entries, rather
                // than leaving them to sit forever as orphaned state nothing ever reads again.
                st.reactions.remove(target)?.values?.forEach { bySender -> bySender.values.forEach { reactionIndex.remove(it) } }
            }
            "m.reaction" -> {
                val eventId = ev.eventId ?: return
                val sender = ev.sender ?: return
                // A server-redacted reaction (e.g. backfilled well after it was retracted) comes
                // back from `/messages` with its content stripped to `{}` — [relType]/
                // [relatesToEventId]/[relatesToKey] all return null for that, so this bails out
                // before ever resurrecting a reaction the redaction already removed.
                if (ev.content.relType() != "m.annotation") return
                val targetId = ev.content.relatesToEventId() ?: return
                val key = ev.content.relatesToKey() ?: return
                putReaction(st, targetId, key, sender, eventId)
            }
            "m.room.message", "m.sticker" -> addOrEditMessage(roomId, st, ev)
            // A tag event's content always REPLACES the whole tag set (see RoomState.pinned's
            // own doc) — both flags are simply reset to whatever this latest event says, exactly
            // like `pinned` alone used to be.
            "m.tag" -> {
                val tags = ev.content.obj("tags")
                st.pinned = tags?.containsKey(FAVOURITE_TAG) == true
                st.archived = tags?.containsKey(ARCHIVE_TAG) == true
            }
            // Per-room account data, separate from `m.tag` above on purpose: `m.marked_unread`'s
            // content is its own `{"unread": bool}` shape, not one more tag in that event's tag
            // set — see [RoomState.manuallyMarkedUnread]'s own doc. `MARKED_UNREAD_LEGACY_TYPE` is
            // the unstable MSC2867 name some older clients still write instead of the now-stable
            // one; accepting either on READ (never writing the legacy one — [MatrixApi.setMarkedUnread]
            // always writes the stable name) means a flag another Matrix client set is honoured
            // here too, same "visible from any other client" spirit as [pinned]/[archived]/[muted].
            "m.marked_unread", MARKED_UNREAD_LEGACY_TYPE -> {
                st.manuallyMarkedUnread = ev.content.bool("unread") ?: false
            }
            "m.room.encryption" -> st.encrypted = true
            "m.room.power_levels" -> {
                val usersDefault = ev.content.int("users_default") ?: 0
                val eventsDefault = ev.content.int("events_default") ?: 0
                st.myPowerLevel = ev.content.obj("users")?.int(myUserId) ?: usersDefault
                st.sendMessageRequiredLevel = ev.content.obj("events")?.int("m.room.message") ?: eventsDefault
            }
        }
    }

    /** The current `m.push_rules` global account-data content -> every room id with an `override`
     * rule whose own `actions` array is empty (see `MatrixApi.setRoomMuteRule`'s own doc on why
     * that specific shape IS "muted", not any override rule in general — a different override
     * with real `actions` set, e.g. a highlight rule, is not a mute and must not be read as one).
     * This event always carries the owner's FULL current ruleset (same "replaces, never merges"
     * convention [applyEvent]'s `m.tag` case already follows for room tags), so a room id simply
     * missing from the result really does mean "not muted", never "not known yet". */
    private fun extractMutedRoomIds(pushRulesContent: JsonObject): Set<String> {
        val overrides = pushRulesContent.obj("global")?.get("override") as? JsonArray ?: return emptySet()
        return overrides.mapNotNullTo(mutableSetOf()) { element ->
            val rule = element as? JsonObject ?: return@mapNotNullTo null
            val ruleId = rule.str("rule_id") ?: return@mapNotNullTo null
            val actions = rule["actions"] as? JsonArray ?: return@mapNotNullTo null
            ruleId.takeIf { actions.isEmpty() }
        }
    }

    private fun addOrEditMessage(roomId: String, st: RoomState, ev: MatrixEvent) {
        // An edit (`m.replace`) folds its `m.new_content` into the original message in place; it
        // is never appended as a new bubble (its own fallback body, e.g. "* corrected text", would
        // otherwise show up as a confusing extra line — this is what showed up as empty-looking
        // grey bubbles in the field, on messages WhatsApp decrypts a moment after delivery).
        if (ev.content.relType() == "m.replace") {
            val targetId = ev.content.relatesToEventId() ?: return
            val newContent = ev.content.newContent() ?: return
            val newBody = newContent.str("body") ?: return
            val idx = st.messages.indexOfFirst { it.eventId == targetId }
            if (idx >= 0) {
                val msgtype = newContent.str("msgtype") ?: st.messages[idx].msgtype
                val newInfo = newContent.info()
                // `?:` onto the existing value, never a flat overwrite: a few real edits seen live
                // (e.g. the bridge finalizing a voice note's upload) repeat the SAME media fields
                // in `m.new_content` as a fallback for clients that ignore it, but a future edit
                // that is purely textual (a caption fix) carries no `info`/`url` at all — losing
                // the original media on a caption-only edit would be exactly backwards.
                st.messages[idx] = st.messages[idx].copy(
                    body = newBody, edited = true, msgtype = msgtype,
                    mediaUrl = newContent.mediaUrl() ?: st.messages[idx].mediaUrl,
                    mediaMimeType = newInfo?.str("mimetype") ?: st.messages[idx].mediaMimeType,
                    mediaSizeBytes = newInfo?.long("size") ?: st.messages[idx].mediaSizeBytes,
                    mediaWidth = newInfo?.int("w") ?: st.messages[idx].mediaWidth,
                    mediaHeight = newInfo?.int("h") ?: st.messages[idx].mediaHeight,
                    mediaDurationMillis = newInfo?.long("duration") ?: st.messages[idx].mediaDurationMillis,
                    mediaIsVoice = newContent.isVoiceMessage() || st.messages[idx].mediaIsVoice,
                    mediaIsGif = (msgtype == "m.video" && newContent.isGifVideo()) || st.messages[idx].mediaIsGif,
                    geoUri = newContent.geoUri() ?: st.messages[idx].geoUri,
                    mediaFilename = newContent.str("filename") ?: st.messages[idx].mediaFilename,
                    caption = mediaCaption(
                        msgtype,
                        // An edit usually omits `filename`: the original's still names the file (so a caption edit stays a caption).
                        (newContent.str("filename") ?: st.messages[idx].mediaFilename)
                            ?.let { fn -> JsonObject(newContent + ("filename" to kotlinx.serialization.json.JsonPrimitive(fn))) } ?: newContent,
                        newBody,
                    ),
                    // Same `?:`-onto-the-old-value reasoning as every other field above: an edit
                    // that is purely textual (a caption fix with no mention at all in the new
                    // text) should not retroactively ERASE a mention the ORIGINAL send carried —
                    // only a `newContent` that itself names at least one mention replaces the set
                    // (per the Matrix `m.new_content` convention: it replaces the whole content,
                    // but an edit with no mentions of its own saying nothing about them is far
                    // more likely "I fixed a typo" than "I meant to un-mention everyone").
                    mentions = newContent.mentionDisplayPairs().map { (uid, name) -> RoomMention(uid, name) }
                        .ifEmpty { st.messages[idx].mentions },
                )
            }
            return
        }
        val eventId = ev.eventId ?: return
        val sender = ev.sender ?: return
        val replyTo = ev.content.inReplyToEventId()
        val body = stripReplyFallback(ev.content.str("body") ?: return, replyTo != null)
        if (st.messages.any { it.eventId == eventId }) return
        // An `m.sticker` EVENT has no msgtype: it is a picture, shown like a photo.
        val msgtype = ev.content.str("msgtype") ?: if (ev.type == "m.sticker") "m.image" else "m.text"
        val info = ev.content.info()
        val sharedLink = parseSharedLink(msgtype, ev.content, body)
        // senderName and mine here are only placeholders (see ChatMessage's doc): messagesFor()/
        // rooms() recompute both fresh — senderName from the current member map + contact
        // resolver, mine from isOwnGhost — on every read, never frozen at insert time.
        val msg = ChatMessage(
            eventId, roomId, sender, sender, body, ev.originServerTs, mine = sender == myUserId, msgtype = msgtype,
            mediaUrl = ev.content.mediaUrl(),
            mediaMimeType = info?.str("mimetype"),
            mediaSizeBytes = info?.long("size"),
            mediaWidth = info?.int("w"),
            mediaHeight = info?.int("h"),
            mediaDurationMillis = info?.long("duration"),
            mediaIsVoice = ev.content.isVoiceMessage(),
            geoUri = ev.content.geoUri(),
            mediaFilename = ev.content.str("filename"),
            caption = if (sharedLink != null) null else mediaCaption(msgtype, ev.content, body),
            sharedLink = sharedLink,
            mediaIsGif = msgtype == "m.video" && ev.content.isGifVideo(),
            mentions = ev.content.mentionDisplayPairs().map { (uid, name) -> RoomMention(uid, name) },
            replyToEventId = replyTo,
        )
        st.messages += msg
        st.messages.sortBy { it.timestampMillis }
    }

    /** Records that [senderId] annotated [targetEventId] with [key], via the reaction event
     * [reactionEventId] — the one place both [RoomState.reactions] and [reactionIndex] are
     * written, so the two can never drift apart. Called from [applyEvent]'s own `m.reaction` case
     * (a reaction arriving live or via backfill) AND from [addReactionLocally] (the optimistic
     * local echo of a reaction THIS account just sent, before `/sync` confirms it — see that
     * method's own doc). Deliberately takes no stance on whether [targetEventId] is a message
     * this accumulator currently knows about (see [RoomState.reactions]'s own doc): a reaction for
     * a not-yet-locally-known message still aggregates correctly the moment that message shows up,
     * exactly like every other per-message field here. */
    private fun putReaction(st: RoomState, targetEventId: String, key: String, senderId: String, reactionEventId: String) {
        st.reactions.getOrPut(targetEventId) { linkedMapOf() }.getOrPut(key) { linkedMapOf() }[senderId] = reactionEventId
        reactionIndex[reactionEventId] = ReactionLocation(targetEventId, key, senderId)
    }

    /** The other half of [putReaction]: removes whatever reaction [reactionEventId] itself IS
     * (never a message id — see [applyEvent]'s own `m.room.redaction` doc on why both cleanups
     * are tried unconditionally), consulting [reactionIndex] rather than scanning every message's
     * own reaction map. Guards against removing a DIFFERENT, newer reaction that happens to now
     * occupy the same (target, key, sender) slot (`bySender[senderId] != reactionEventId`) — not
     * expected to ever actually fire live (Matrix rejects a second `m.annotation` for the same
     * sender/key/target as `M_DUPLICATE_ANNOTATION` while the first is still live, so a slot is
     * only ever reoccupied AFTER its previous occupant was already redacted, which already cleared
     * it below), but cheap insurance against a stale/out-of-order redaction ever wiping a reaction
     * that is still genuinely live. */
    private fun removeReactionByEventId(st: RoomState, reactionEventId: String) {
        val loc = reactionIndex[reactionEventId] ?: return
        val bySender = st.reactions[loc.targetEventId]?.get(loc.key) ?: return
        if (bySender[loc.senderId] != reactionEventId) return
        bySender.remove(loc.senderId)
        reactionIndex.remove(reactionEventId)
        if (bySender.isEmpty()) st.reactions[loc.targetEventId]?.remove(loc.key)
        if (st.reactions[loc.targetEventId]?.isEmpty() == true) st.reactions.remove(loc.targetEventId)
    }

    /** Every aggregated [MessageReaction] on [eventId] within [st] — the one place
     * `RoomState.reactions`' raw `senderId -> reactionEventId` maps become the plain
     * `count`/`mine` shape [ChatMessage.reactions] exposes, read fresh on every [messagesFor] call
     * exactly like [resolvedMemberName]/[isOwnGhost] already are for [ChatMessage.senderName]/
     * [ChatMessage.mine]. [myUserId] comparison, not [isOwnGhost] — see [MessageReaction.mine]'s
     * own doc on why that is the right, narrower check here. Insertion-ordered (see
     * [RoomState.reactions]'s own doc), never sorted by count. */
    private fun reactionsFor(eventId: String, st: RoomState): List<MessageReaction> {
        val byKey = st.reactions[eventId] ?: return emptyList()
        return byKey.mapNotNull { (key, bySender) ->
            if (bySender.isEmpty()) null else MessageReaction(key, bySender.size, myUserId in bySender.keys)
        }
    }

    /** The event id of THIS account's own reaction with [key] on [targetEventId] in [roomId], or
     * `null` if it never reacted that way — exactly what `MatrixSyncEngine.toggleReaction` needs
     * to decide whether a tap should send a new `m.reaction` or redact an existing one, and (if
     * redacting) which event id to target (feature request: Matrix retracts a reaction by
     * redacting the ORIGINAL event, so this has to be remembered, not just "did I react" as a
     * bare boolean). */
    fun myReactionEventId(roomId: String, targetEventId: String, key: String): String? =
        rooms[roomId]?.reactions?.get(targetEventId)?.get(key)?.get(myUserId)

    /** Optimistic local echo of a reaction THIS account just sent, applied right after
     * [io.github.enricof64.eri.messaggi.data.MatrixApi.sendReaction] succeeds and BEFORE its
     * `/sync` echo lands — same "network call, then flip local state, then persist" shape
     * [setPinned]/[setArchived]/[setMutedLocally] already use, and for the same reason: without
     * it, a SECOND tap landing before the first reaction's echo would find no event id to redact
     * (via [myReactionEventId]) and send a DUPLICATE `m.annotation`, which Synapse rejects outright
     * (`M_DUPLICATE_ANNOTATION`). The eventual `/sync` echo of the very same event re-applies
     * harmlessly through [putReaction] (same (target, key, sender) slot, same reaction event id —
     * an idempotent overwrite, not a second entry). A no-op for a room this accumulator has not
     * seen (nothing to flip). */
    fun addReactionLocally(roomId: String, targetEventId: String, key: String, senderId: String, reactionEventId: String) {
        val st = rooms[roomId] ?: return
        putReaction(st, targetEventId, key, senderId, reactionEventId)
        dirtyRoomIds += roomId
    }

    /** The other half of [addReactionLocally]: the optimistic local echo of a SUCCESSFUL
     * [io.github.enricof64.eri.messaggi.data.MatrixApi.redactEvent] retracting this account's own
     * reaction — applied the moment the network call succeeds, same reasoning as
     * [addReactionLocally]'s own doc (a second tap landing before the `/sync` echo of the
     * redaction must see the reaction already gone, or it would try to redact an event id that no
     * longer resolves to anything live from this account's point of view and get a confusing
     * second redaction instead of sending a fresh reaction). */
    fun removeReactionLocally(roomId: String, targetEventId: String, key: String, senderId: String) {
        val st = rooms[roomId] ?: return
        val reactionEventId = st.reactions[targetEventId]?.get(key)?.get(senderId) ?: return
        removeReactionByEventId(st, reactionEventId)
        dirtyRoomIds += roomId
    }

    /** Best available name for a room: its bridge-set `m.room.name` if there is one (passed
     * through [resolveDisplayName] so a plain-number name still gets a contact match), otherwise
     * the resolved display name of the one other member — covers 1:1 DMs the bridge set no room
     * name for. Never the raw MXID nor the room id (P3 punch list point 7): the last-resort
     * fallback is a neutral placeholder. */
    /** The bridge bot itself is joined to every portal it manages (it has to be, to administer
     * the room) — excluded here explicitly, otherwise "the other member" of an unnamed 1:1 DM
     * can resolve to the bot (e.g. "WhatsApp") instead of the actual contact, since the bot is
     * typically the room's very first joined member and `members` iterates in join order. */
    private fun displayNameFor(roomId: String, st: RoomState): String {
        st.name?.takeIf { it.isNotBlank() }?.let { return resolveDisplayName(it) }
        val otherId = otherPartyId(st)
        val other = otherId?.let { st.names[it] }
        if (other != null) return resolveDisplayName(other)
        return UNNAMED_CHAT_LABEL
    }

    /** The one other (non-bot, non-owner, non-own-ghost) member of a 1:1 room — see [isOwnGhost]'s
     * doc for why "non-owner" alone is not enough. Used by [displayNameFor] and
     * [otherPartyPhoneCandidate]; returns `null` for a group (ambiguous) or a room with no other
     * member yet. */
    private fun otherPartyId(st: RoomState): String? =
        st.members.firstOrNull { it != myUserId && it != st.bridgeBot && !isOwnGhost(it, st) }

    /** Verified live, 2026-11-09 (see the P3 bug report this fixes): a handful of portals keep
     * landing the owner's own WhatsApp-sent messages on a *ghost* of his own number
     * (`@whatsapp_lid-...`) instead of double-puppeting them as [myUserId] — double puppeting
     * itself works correctly for the vast majority of rooms/messages (verified in Postgres:
     * the account's own MXID is the sender in ~99% of portals), so this is a narrow, still-active bridge gap
     * in a few specific 1:1s, not a missing/disabled double-puppet configuration overall. Past
     * events are immutable — no bridge command re-attributes a sender after the fact (checked:
     * `!wa help` lists no such command) — so this is the only way to display them correctly.
     *
     * [uid] counts as "the owner" when it IS [myUserId], or when its current display name in [st],
     * once the bridge's own "(WA)"/"(SMS)"/"(RCS)" suffix is stripped, is an EXACT (last-9-digit)
     * match for one of [ownPhoneKeys] — the owner's own WhatsApp login numbers, discovered the same
     * way [RoomState.loginId] already is (from `m.bridge.content.channel["fi.mau.receiver"]`),
     * never hardcoded (personal data never belongs in this source). Deliberately NOT a name
     * heuristic: a contact that merely happens to share the owner's own full name is never caught by
     * this, only an exact number. */
    private fun isOwnGhost(uid: String, st: RoomState): Boolean {
        if (uid == myUserId) return true
        val raw = st.names[uid] ?: return false
        val stripped = raw.replace(BRIDGE_SUFFIX, "").trim()
        val key = PhoneNumbers.matchKey(stripped) ?: return false
        return key in ownPhoneKeys()
    }

    /** Every WhatsApp login number of the owner's own that has shown up anywhere in the synced
     * rooms so far (account spaces AND portals both carry `fi.mau.receiver` — verified live).
     * Recomputed from current state on every call (cheap: at most a handful of rooms care), never
     * cached, so a login discovered mid-session (e.g. right after signing into a second WhatsApp
     * account) is picked up immediately. */
    private fun ownPhoneKeys(): Set<String> =
        rooms.values.asSequence()
            .filter { it.source == RoomSource.WHATSAPP }
            .mapNotNull { it.loginId }
            .mapNotNull { PhoneNumbers.matchKey(it) }
            .toSet()

    /** Best-effort bare phone candidate for the other party of a 1:1 room (P3 feedback point 3:
     * "tap the contact name to open their native contact card", and point 2 of the original
     * punch list: the Android-contacts photo fallback) — same phone-shaped detection
     * [resolveDisplayName] already uses. `null` whenever WhatsApp hides the contact behind a LID
     * with no phone number anywhere the bridge exposes over Matrix (verified live: increasingly
     * common since WhatsApp's own LID privacy rollout — even `m.bridge.content.channel.id` is a
     * bare LID, not a phone number, for many contacts) — callers then do nothing, never guess.
     *
     * Delegates to [phoneCandidateFor]: the "other party" framing is only about WHICH uid to look
     * up, the actual resolution is identical for any member of any room — see [memberPhoneCandidate]
     * for the group equivalent (feature request: "Partecipanti" screen, tap a member's row). */
    private fun otherPartyPhoneCandidate(st: RoomState): String? {
        val other = otherPartyId(st) ?: return null
        return phoneCandidateFor(other, st)
    }

    /** Same resolution [otherPartyPhoneCandidate] already applies to a 1:1's one other member,
     * generalized to any known member of [st] — extracted so a GROUP participant (feature
     * request: "Partecipanti" screen, "tap a member to open their contact card" — the same
     * mechanism the 1:1 title tap already uses, see [memberPhoneCandidate]) gets the exact same
     * phone-shaped detection + MXID-digits fallback, not a second, parallel implementation. */
    private fun phoneCandidateFor(uid: String, st: RoomState): String? {
        val raw = st.names[uid] ?: return null
        val stripped = raw.replace(BRIDGE_SUFFIX, "").trim()
        return stripped.takeIf { PhoneNumbers.matchKey(it) != null } ?: mxidDigits(uid)
    }

    /** Best-effort bare phone candidate for ANY member of [roomId] (feature request: "Partecipanti"
     * screen — tapping a group member should open their native contact card exactly like the
     * title tap already does for a 1:1's other party). `null` for an unknown room/member, or the
     * same honest "nothing phone-shaped here" limit [otherPartyPhoneCandidate]'s own doc states —
     * callers (see [io.github.enricof64.eri.messaggi.ui.openNativeContactCard]) already treat that
     * as a no-op, never a guess. */
    fun memberPhoneCandidate(roomId: String, userId: String): String? {
        val st = rooms[roomId] ?: return null
        return phoneCandidateFor(userId, st)
    }

    /** The resolved name of [sender] inside [st]: strips the bridge's own "(WA)"/"(SMS)"/"(RCS)"
     * suffix, then — if what's left is phone-shaped — tries [resolveContact] before falling back
     * to the bridge's own name. If the name itself is not phone-shaped (a WhatsApp pushname like
     * "Mario", not a number), also tries the plain digits in [sender]'s own MXID as a second
     * candidate (`@whatsapp_393479752127:...` -> "393479752127") — covers a contact whose
     * WhatsApp pushname differs from the name the owner has for them. Never returns a raw MXID (P3
     * punch list point 7); a sender this room has no name for at all (a rare race between a
     * message and its own membership state) gets a neutral placeholder, never [sender] itself. */
    private fun resolvedMemberName(sender: String, st: RoomState): String {
        val raw = st.names[sender] ?: return UNKNOWN_CONTACT_LABEL
        return resolveDisplayName(raw, fallbackPhoneCandidate = mxidDigits(sender))
    }

    /** [PhoneNumbers.matchKey] (the same last-9-digits key `wa-analisi`'s own `corpus.py` uses)
     * decides whether [raw] is phone-shaped at all — it is `null` for a short code ("38656"), an
     * already-resolved name ("ALICESMITH", "Bob Example"), or anything under 9 digits, so
     * [resolveContact] is only ever tried on something that could plausibly be a phone number;
     * [fallbackPhoneCandidate] (see [resolvedMemberName]) is only tried when [raw] itself isn't. */
    private fun resolveDisplayName(raw: String, fallbackPhoneCandidate: String? = null): String {
        val stripped = raw.replace(BRIDGE_SUFFIX, "").trim()
        if (stripped.isEmpty()) return UNKNOWN_CONTACT_LABEL
        val candidate = stripped.takeIf { PhoneNumbers.matchKey(it) != null } ?: fallbackPhoneCandidate
        if (candidate != null) {
            resolveContact(candidate)?.takeIf { it.isNotBlank() }?.let { return it }
        }
        return stripped
    }

    /** `@whatsapp_393479752127:server` -> "393479752127"; `null` for an id with no plain digits
     * worth trying (`@whatsapp_lid-...`, `@gmessages_1.893`, the management bot, ...). */
    private fun mxidDigits(mxid: String): String? {
        val localpart = mxid.removePrefix("@").substringBefore(':')
        val afterUnderscore = localpart.substringAfter('_', missingDelimiterValue = "")
        return afterUnderscore.takeIf { it.isNotEmpty() && it.all(Char::isDigit) }
    }

    /** Older history from `GET /rooms/{id}/messages?dir=b`, already reordered to chronological
     * (oldest first — see [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.loadOlder]):
     * non-state events (messages, edits, redactions) go through the same [applyEvent] the live
     * sync uses, so an edit/redaction in the page is applied correctly (dir=b's own chunk order
     * is newest-first, which would otherwise apply an edit before the message it targets even
     * exists yet).
     *
     * State events in the page are handled separately, and deliberately NOT by just calling
     * [applyEvent] on them too: a `/messages` page can contain a room's OLD state (an old
     * `m.room.name` from before a rename, an old `m.room.member` displayname from before the
     * bridge's own fix to drop the "(WA)" suffix, ...) — replaying that naively overwrote the
     * room's *current* (live-synced) name and member names with stale history on every backfill,
     * which is exactly backwards. The one thing worth keeping from old state is an old
     * `m.room.member` displayname as a *name for that uid if nothing newer is already known*
     * ([RoomState.names]`.putIfAbsent`, never overwriting): that is what keeps a message from a
     * long-departed group member showing their real name instead of the generic placeholder. Any
     * other historical state (name, avatar, bridge info, space membership, ...) is simply
     * ignored here — current (live) state always wins.
     *
     * [expectedGeneration] is the room's [RoomState.generation] at the moment the caller read
     * [backfillToken] to start this very fetch (see [generationOf]) — if a `limited` sync has
     * reset this room's messages in the meantime (the network call for this page can take a
     * while, and the sync loop runs concurrently), this call is a deliberate no-op instead of
     * re-introducing the gap the reset just fixed or clobbering the *new* token with [nextToken],
     * which belongs to a page fetched against the *old*, now-discarded message list.
     * [nextToken] is that call's `end`, the token to pass next time (null = no older page
     * follows). */
    fun prependHistory(roomId: String, olderChronological: List<MatrixEvent>, nextToken: String?, expectedGeneration: Int) {
        val st = rooms.getOrPut(roomId) { RoomState() }
        if (st.generation != expectedGeneration) return
        dirtyRoomIds += roomId
        for (ev in olderChronological) {
            val stateKey = ev.stateKey
            when {
                stateKey == null -> applyEvent(roomId, st, ev)
                ev.type == "m.room.member" -> ev.content.str("displayname")?.let { if (!st.names.containsKey(stateKey)) st.names[stateKey] = it }
                else -> Unit
            }
        }
        st.messages.sortBy { it.timestampMillis }
        st.backfillToken = nextToken
    }

    /** The token for the next «load older» page, or null if the room is unknown / exhausted. */
    fun backfillToken(roomId: String): String? = rooms[roomId]?.backfillToken

    /** See [prependHistory]'s doc on [RoomState.generation]. */
    fun generationOf(roomId: String): Int = rooms[roomId]?.generation ?: 0

    /** The unified, chronological chat list: pinned rooms first ([ChatRoom.pinned] — P3 feedback
     * point 2), newest message first within each of those two groups. Every known bridged portal
     * — never a space, account or community (see the class doc: a space always has
     * `isPortal == true` too under the bridge's own `m.bridge` convention, so that has to be
     * excluded explicitly here). A bridge/system notice (`m.notice`, e.g. "Failed to bridge
     * photo") is never shown as the preview nor used for the sort order: see the original note
     * this carries forward — a bridge can edit a years-old placeholder well after the fact, which
     * would otherwise sort that whole conversation to the top with today's time for a message
     * nobody actually sent today. */
    fun rooms(): List<ChatRoom> =
        rooms.entries
            .filter { it.value.isPortal && !it.value.isSpace }
            .map { (id, st) ->
                val preview = (st.messages.lastOrNull { it.msgtype != "m.notice" } ?: st.messages.lastOrNull())
                    ?.let { it.copy(senderName = resolvedMemberName(it.sender, st), mine = isOwnGhost(it.sender, st)) }
                    ?.let { if (it.mine && st.readReceipts.isNotEmpty() && isReadByOther(st, it.eventId)) it.copy(readByOther = true) else it }
                ChatRoom(
                    roomId = id, displayName = displayNameFor(id, st), source = st.source, avatarMxc = st.avatarMxc,
                    lastMessage = preview, unreadCount = st.unreadCount, categories = accountCategoriesFor(id),
                    pinned = st.pinned, contactPhoneCandidate = otherPartyPhoneCandidate(st),
                    archived = st.archived, muted = st.muted, myPowerLevel = st.myPowerLevel,
                    sendMessageRequiredLevel = st.sendMessageRequiredLevel, manuallyMarkedUnread = st.manuallyMarkedUnread,
                    encrypted = st.encrypted,
                    statusBroadcast = st.statusPortal || WhatsAppStatus.isStatusName(st.name),
                )
            }
            .sortedWith(compareByDescending<ChatRoom> { it.pinned }.thenByDescending { it.sortTimestamp })

    /** Every discovered account category (one per bridge login's own space — never a community),
     * sorted for a stable panel order, WhatsApp accounts first. Driven entirely by what the
     * homeserver actually sent — see the class doc. */
    fun categories(): List<ChatCategory> {
        val accountSpaces = rooms.values.filter { it.isSpace && it.isAccountSpace }
        val whatsapp = accountSpaces
            .filter { it.source == RoomSource.WHATSAPP }
            .mapNotNull { it.name }
            .distinct()
            .sorted()
            .map { ChatCategory(it, shortCategoryLabel(it), RoomSource.WHATSAPP) }
        val smsRcs = if (accountSpaces.any { it.source == RoomSource.SMS_RCS }) {
            listOf(ChatCategory(SMS_RCS_CATEGORY_ID, SMS_RCS_LABEL, RoomSource.SMS_RCS))
        } else {
            emptyList()
        }
        // Instagram: one entry, like SMS/RCS. Also present when the bridge sent no personal filtering space
        // but its portals exist (the filter must not depend on a setting of the bridge).
        val instagram = if (accountSpaces.any { it.source == RoomSource.INSTAGRAM } || rooms.values.any { it.isPortal && !it.isSpace && it.source == RoomSource.INSTAGRAM }) {
            listOf(ChatCategory(INSTAGRAM_CATEGORY_ID, INSTAGRAM_LABEL, RoomSource.INSTAGRAM))
        } else {
            emptyList()
        }
        return whatsapp + smsRcs + instagram
    }

    /** One entry per account login the "new chat" flow can start a conversation from (P3 punch
     * list point 2) — never an account with no space at all (e.g. gmessages while logged out:
     * naturally absent, no special-casing needed since it just never created its space). Every
     * SMS/RCS login collapses onto one representative entry, same id/label as [categories]. */
    fun accounts(): List<MessagingAccount> {
        val accountSpaces = rooms.entries.filter { it.value.isSpace && it.value.isAccountSpace }
        val whatsapp = accountSpaces
            .filter { it.value.source == RoomSource.WHATSAPP }
            .mapNotNull { (spaceId, st) -> buildAccount(spaceId, st) }
            .sortedBy { it.label }
        val smsRcs = accountSpaces
            .firstOrNull { it.value.source == RoomSource.SMS_RCS }
            ?.let { (spaceId, st) -> buildAccount(spaceId, st)?.copy(categoryId = SMS_RCS_CATEGORY_ID, label = SMS_RCS_LABEL) }
        return whatsapp + listOfNotNull(smsRcs)
    }

    private fun buildAccount(spaceId: String, st: RoomState): MessagingAccount? {
        val name = st.name ?: return null
        val managementRoomId = st.bridgeBot?.let { findManagementRoom(it) }
        return MessagingAccount(name, shortCategoryLabel(name), st.source, st.loginId, managementRoomId)
    }

    /** The 1:1 room between the owner and [bot] that is neither a portal nor a space: exactly a
     * bridge's management room (verified live, 2026-11-09: that room has no `m.bridge` state and
     * no `m.room.name` at all, only two joined members — unlike, say, a renamed WhatsApp group
     * where the owner is the only Matrix-side member besides the bot: that one still has `m.bridge`
     * and a name, so the checks below already exclude it; `st.name == null` is kept as a second,
     * independent check anyway rather than relying on `isPortal` alone). Found generically from
     * the bot's own MXID — discovered from any space/portal's `m.bridge.bridgebot` — never a
     * hard-coded bot name, so a future bridge (Instagram, Messenger, ...) works the same way with
     * no change here. */
    private fun findManagementRoom(bot: String): String? =
        rooms.entries.firstOrNull { (_, st) ->
            !st.isPortal && !st.isSpace && st.name == null &&
                st.members.size == 2 && st.members.contains(bot) && st.members.contains(myUserId)
        }?.key

    /** The account categories [roomId] belongs to: its direct space parents when those are
     * account spaces, or — climbing one level further — the account-space grandparent of a
     * community parent, if the bridge ever exposes that link (see the class doc: it does not
     * today, so this currently only ever returns non-empty for rooms directly under an account
     * space). Cycle-guarded in case a community were ever (incorrectly) its own ancestor. */
    private fun accountCategoriesFor(roomId: String): Set<ChatCategory> {
        val result = mutableSetOf<ChatCategory>()
        val visited = mutableSetOf<String>()
        fun walk(id: String) {
            for (parentId in spaceMemberships[id].orEmpty()) {
                if (!visited.add(parentId)) continue
                val parent = rooms[parentId] ?: continue
                if (!parent.isSpace) continue
                if (parent.isAccountSpace) {
                    val name = parent.name ?: continue
                    val categoryId = when (parent.source) {
                        RoomSource.SMS_RCS -> SMS_RCS_CATEGORY_ID
                        RoomSource.INSTAGRAM -> INSTAGRAM_CATEGORY_ID
                        else -> name
                    }
                    val label = when (parent.source) {
                        RoomSource.SMS_RCS -> SMS_RCS_LABEL
                        RoomSource.INSTAGRAM -> INSTAGRAM_LABEL
                        else -> shortCategoryLabel(name)
                    }
                    result += ChatCategory(categoryId, label, parent.source)
                } else {
                    walk(parentId) // a community: keep climbing for an account-space grandparent.
                }
            }
        }
        walk(roomId)
        // An Instagram portal always belongs to the Instagram filter, space or no space.
        if (rooms[roomId]?.let { it.isPortal && it.source == RoomSource.INSTAGRAM } == true) {
            result.removeAll { it.source == RoomSource.INSTAGRAM }
            result += ChatCategory(INSTAGRAM_CATEGORY_ID, INSTAGRAM_LABEL, RoomSource.INSTAGRAM)
        }
        return result
    }

    /** Rooms where somebody other than the owner (his ghosts and the bridge bot excluded) is typing right now. */
    fun typingRoomIds(): Set<String> =
        rooms.filter { (_, st) -> st.typingUsers.any { it != myUserId && it != st.bridgeBot && !isOwnGhost(it, st) } }.keys

    /** True when, in a 1:1, the other party's receipt points at [eventId] or at something newer (SPEC §683). */
    private fun isReadByOther(st: RoomState, eventId: String): Boolean {
        val other = otherPartyId(st) ?: return false
        if (st.members.count { it != myUserId && it != st.bridgeBot && !isOwnGhost(it, st) } != 1) return false
        val receipt = st.readReceipts[other] ?: return false
        val at = st.messages.indexOfFirst { it.eventId == eventId }
        val read = st.messages.indexOfFirst { it.eventId == receipt }
        return at >= 0 && read >= at
    }

    fun messagesFor(roomId: String): List<ChatMessage> {
        val st = rooms[roomId] ?: return emptyList()
        val resolved = st.messages.map {
            it.copy(
                senderName = resolvedMemberName(it.sender, st), mine = isOwnGhost(it.sender, st),
                reactions = reactionsFor(it.eventId, st),
            )
        }
        // «Letto» only in a 1:1 (in a group a receipt says nothing about everyone), only from a real receipt.
        val other = otherPartyId(st)
        if (other == null || st.members.count { it != myUserId && it != st.bridgeBot && !isOwnGhost(it, st) } != 1) return resolved
        val readId = lastReadOwnEventId(resolved, st.readReceipts.filterKeys { it == other }.values) ?: return resolved
        return resolved.map { if (it.eventId == readId) it.copy(readByOther = true) else it }
    }

    /** Every joined member of [roomId] eligible to be "@"-mentioned from the composer (feature
     * request: typing "@" to autocomplete a group member) — the bridge bot and the owner's own
     * account/ghosts excluded, the exact same filter [otherPartyId] already applies to a 1:1's
     * "other member" (see [isOwnGhost]'s own doc on why "non-owner" alone is not enough there
     * either: a handful of 1:1s still land the owner's own messages on a ghost of his own number).
     * Each name resolved through the exact same [resolvedMemberName] chain a message bubble's
     * sender name already goes through (contact match, bridge-name fallback, never a raw MXID —
     * see [RoomMention]'s own doc on why this differs from [ChatMessage.mentions], which is
     * deliberately NOT resolved this way), so the autocomplete list and a bubble's sender name are
     * never out of sync about what to call someone. Reuses [RoomState.members]/[RoomState.names]
     * — already populated by the live `/sync` (lazy-loaded member events for this room's senders,
     * see [MatrixApi]'s own `SYNC_FILTER` doc) — no separate fetch. A member who has never sent a
     * message in the synced window has no lazy-loaded name yet and resolves to
     * [UNKNOWN_CONTACT_LABEL] here, the same honest limit [resolvedMemberName] already has
     * everywhere else. Sorted by name for a stable, scannable dropdown, THEN deduplicated by that
     * same name (see [dedupedByDisplayName]'s own doc on why: two WhatsApp ghosts — e.g. a contact
     * registered under two phone numbers — can resolve to the identical display name, which
     * otherwise listed that one person twice). Empty for a room this accumulator has not seen, or
     * a 1:1 with no other member yet (nothing to mention). */
    fun membersFor(roomId: String): List<RoomMention> {
        val st = rooms[roomId] ?: return emptyList()
        return st.members
            .filter { it != myUserId && it != st.bridgeBot && !isOwnGhost(it, st) }
            .map { uid -> RoomMention(uid, resolvedMemberName(uid, st), st.memberAvatars[uid]) }
            .sortedBy { it.displayName }
            .let(::dedupedByDisplayName)
    }

    /** Collapses two-or-more [RoomMention]s that share the exact same [RoomMention.displayName]
     * (case-insensitive fold, same "ignoreCase" convention [ChatListScreen]'s own
     * `matchesSearch`/`contains(ignoreCase = true)` already uses for name matching elsewhere in
     * this app — no new comparison rule invented here) down to exactly one — the real bug this
     * fixes: a WhatsApp contact registered under two phone numbers gets two separate
     * mautrix-whatsapp ghost ids, [resolvedMemberName] resolves BOTH to that one person's name,
     * and [members] tracks no identity beyond the uid, so both ghosts used to show up as two
     * "identical-looking" entries in the mention dropdown.
     *
     * Which of the two to KEEP is a real judgment call, in this priority order:
     *  1. the one with a non-null [RoomMention.avatarMxc] wins over one with none — a real photo
     *     (Bug 1's own fix) is strictly more useful for picking a mention target than a second,
     *     photo-less copy of the same name; if a caller only ever sees one "Giulia" row, it should
     *     be the one that actually looks like Giulia.
     *  2. if that's a tie (both have a photo, or neither does), keep whichever one [input] already
     *     lists FIRST — [input] is always sorted by [RoomMention.displayName] by the one caller
     *     ([membersFor]) before reaching here, so "first" is a stable, deterministic choice with
     *     no extra tie-break (e.g. by uid) needed. */
    private fun dedupedByDisplayName(input: List<RoomMention>): List<RoomMention> {
        val byFoldedName = LinkedHashMap<String, RoomMention>()
        for (mention in input) {
            val key = mention.displayName.lowercase()
            val kept = byFoldedName[key]
            if (kept == null || (kept.avatarMxc == null && mention.avatarMxc != null)) {
                byFoldedName[key] = mention
            }
        }
        return byFoldedName.values.toList()
    }

    /** Returns `true` iff this room was manually marked unread and that flag was just cleared —
     * `MatrixSyncEngine.markRead` uses that to decide whether it also owes the homeserver a
     * `m.marked_unread: {"unread": false}` PUT (see its own doc: both the real read receipt and
     * this one are "I've now seen this room" signals, fired together, but there is no point firing
     * the second one for a room that was never manually marked in the first place). */
    fun markRead(roomId: String): Boolean {
        val st = rooms[roomId] ?: return false
        st.unreadCount = 0
        st.readUpToEventId = st.messages.lastOrNull()?.eventId
        val wasManuallyUnread = st.manuallyMarkedUnread
        st.manuallyMarkedUnread = false
        dirtyRoomIds += roomId
        return wasManuallyUnread
    }

    /** Optimistic local flip of [RoomState.manuallyMarkedUnread] (feature request: swipe right to
     * mark a chat back as unread), same reasoning as [setPinned]/[setArchived]/[setMutedLocally]
     * right below it — applied right after the `m.marked_unread` account-data `PUT` succeeds,
     * instead of waiting for it to echo back on the next `/sync`. */
    fun setManuallyUnread(roomId: String, unread: Boolean) {
        rooms[roomId]?.let {
            it.manuallyMarkedUnread = unread
            dirtyRoomIds += roomId
        }
    }

    /** The most recent event id known for [roomId] — [RoomState.messages] is always kept sorted
     * ascending by timestamp (see [addOrEditMessage]/[prependHistory]), so its last entry already
     * IS the latest known message event; no separate "last event id" field needs tracking.
     * `MatrixSyncEngine.markRead` uses this to send a real Matrix read receipt (`m.read`) for the
     * right event — see that method's and [MatrixApi.sendReadReceipt]'s own doc for why that call
     * exists at all. `null` for a room with no messages yet (nothing to mark as read server-side
     * either, or a room this accumulator has not seen). */
    fun lastEventIdFor(roomId: String): String? = rooms[roomId]?.messages?.lastOrNull()?.eventId

    /** Optimistic local flip of [RoomState.pinned] (P3 feedback point 2), applied immediately so
     * the chat list re-sorts without waiting for this tag change to echo back on the next `/sync`
     * — `MatrixSyncEngine.setPinned` calls this right after the `PUT`/`DELETE` to the homeserver
     * succeeds. A no-op for a room this accumulator has not seen (nothing to flip). */
    fun setPinned(roomId: String, pinned: Boolean) {
        rooms[roomId]?.let {
            it.pinned = pinned
            dirtyRoomIds += roomId
        }
    }

    /** Optimistic local flip of [RoomState.archived] (feature request: "metterla in archivio"),
     * same reasoning as [setPinned] right above it — applied right after the tag `PUT`/`DELETE`
     * succeeds, instead of waiting for the echo on the next `/sync`. */
    fun setArchived(roomId: String, archived: Boolean) {
        rooms[roomId]?.let {
            it.archived = archived
            dirtyRoomIds += roomId
        }
    }

    /** Optimistic local flip of [RoomState.muted] (feature request: "posso silenziare la chat"),
     * same reasoning as [setPinned]/[setArchived] — the only one of the three NOT sourced from a
     * per-room event, so there is no `applyEvent` case this mirrors; the real, cross-client truth
     * still arrives later as the global `m.push_rules` account-data event (see [applySync]'s own
     * doc), this just avoids a visible flicker/delay in [rooms] until that echoes back. */
    fun setMutedLocally(roomId: String, muted: Boolean) {
        rooms[roomId]?.let {
            it.muted = muted
            dirtyRoomIds += roomId
        }
    }

    /** Every room this accumulator currently knows is muted (feature request: the timed 8h/1d/1w
     * options) — `MatrixSyncEngine` intersects this against its own local expiry timestamps
     * (`RoomLocalPrefs`) to decide which ones are due to be unmuted on a sync tick; see that
     * engine's `checkExpiredMutes` doc. */
    fun mutedRoomIds(): Set<String> = rooms.filterValues { it.muted }.keys

    /** Drains and returns every room touched since the last call (or since construction/[restore])
     * — see [dirtyRoomIds]'s own doc. Each call consumes the set: a room not touched again is not
     * returned a second time. */
    fun drainDirty(): List<RoomExport> {
        val ids = dirtyRoomIds.toList()
        dirtyRoomIds.clear()
        return ids.mapNotNull { id -> rooms[id]?.let { toExport(id, it) } }
    }

    private fun toExport(roomId: String, st: RoomState): RoomExport {
        val spaceChildren = spaceMemberships.entries
            .asSequence()
            .filter { (_, parents) -> roomId in parents }
            .map { (childId, _) -> childId }
            .toSet()
        val snapshot = RoomSnapshot(
            roomId = roomId, name = st.name, isPortal = st.isPortal, isSpace = st.isSpace,
            isAccountSpace = st.isAccountSpace, bridgeBot = st.bridgeBot, loginId = st.loginId,
            statusPortal = st.statusPortal,
            source = st.source, avatarMxc = st.avatarMxc, unreadCount = st.unreadCount,
            backfillToken = st.backfillToken, pinned = st.pinned,
            archived = st.archived, muted = st.muted, myPowerLevel = st.myPowerLevel,
            sendMessageRequiredLevel = st.sendMessageRequiredLevel, manuallyMarkedUnread = st.manuallyMarkedUnread,
            encrypted = st.encrypted,
            generation = st.generation,
            members = st.members.toSet(), names = st.names.toMap(), memberAvatars = st.memberAvatars.toMap(),
            spaceChildren = spaceChildren,
            reactions = st.reactions.mapValues { (_, byKey) -> byKey.mapValues { (_, bySender) -> bySender.toMap() } },
        )
        return RoomExport(snapshot, st.messages.toList())
    }

    /** Rebuilds this (freshly constructed, otherwise-empty) accumulator from a previous
     * [drainDirty] export — see `MatrixSyncEngine.start`'s doc for when this runs (once, before
     * the sync loop's first iteration of a cold app start) and [RoomSnapshot]'s doc for why this
     * is not just "replay the same events again": a snapshot IS the already-folded state, not a
     * log of events to fold. Never marks anything dirty — a restore is not a change to persist
     * back, it is the previous persist coming home. */
    fun restore(exports: List<RoomExport>) {
        for (export in exports) {
            val snap = export.snapshot
            val st = RoomState()
            st.name = snap.name
            st.isPortal = snap.isPortal
            st.isSpace = snap.isSpace
            st.isAccountSpace = snap.isAccountSpace
            st.bridgeBot = snap.bridgeBot
            st.loginId = snap.loginId
            st.statusPortal = snap.statusPortal
            st.source = snap.source
            st.avatarMxc = snap.avatarMxc
            st.unreadCount = snap.unreadCount
            st.backfillToken = snap.backfillToken
            st.pinned = snap.pinned
            st.archived = snap.archived
            st.muted = snap.muted
            st.manuallyMarkedUnread = snap.manuallyMarkedUnread
            st.myPowerLevel = snap.myPowerLevel
            st.sendMessageRequiredLevel = snap.sendMessageRequiredLevel
            st.encrypted = snap.encrypted
            st.generation = snap.generation
            st.members += snap.members
            st.names += snap.names
            st.memberAvatars += snap.memberAvatars
            st.messages += export.messages
            // Rebuild both [RoomState.reactions] AND the reverse [reactionIndex] from the
            // persisted forward map — same "forward snapshot, reverse index rebuilt on load" split
            // as [spaceMemberships] right below, see [RoomSnapshot.reactions]'s own doc on why
            // this has to be persisted at all (an already-seen `m.reaction` is never resent by an
            // unchanged incremental `/sync`).
            for ((targetId, byKey) in snap.reactions) {
                for ((key, bySender) in byKey) {
                    for ((senderId, reactionEventId) in bySender) {
                        putReaction(st, targetId, key, senderId, reactionEventId)
                    }
                }
            }
            rooms[snap.roomId] = st
            // Rebuild the reverse (child -> parent spaces) map from this space's own forward
            // (space -> children) list — see RoomSnapshot.spaceChildren's doc. A no-op list for a
            // room that isn't a space (the overwhelmingly common case).
            for (childId in snap.spaceChildren) {
                spaceMemberships.getOrPut(childId) { mutableSetOf() } += snap.roomId
            }
        }
        // Rebuilt from the restored rooms' own [RoomState.muted] (persisted per room, see
        // `toExport`), not left at its freshly-constructed empty default — otherwise a room
        // created in a later sync batch, before the NEXT `m.push_rules` change happens to repeat
        // the ruleset, would wrongly start out unmuted even though [mutedRoomIds]'s whole point
        // (see its own doc) is to carry that forward.
        mutedRoomIds = rooms.filterValues { it.muted }.keys.toSet()
    }

    companion object {
        /** The stable id/label for the one unified SMS/RCS filter (see [ChatCategory]'s doc). */
        const val SMS_RCS_CATEGORY_ID = "sms-rcs"
        const val SMS_RCS_LABEL = "SMS/RCS"
        const val INSTAGRAM_CATEGORY_ID = "instagram"
        const val INSTAGRAM_LABEL = "Instagram"

        private const val PERSONAL_FILTERING_SPACE_CHANNEL_ID = "__personal_filtering_space__"
        /** Same tag ids `MatrixApi.setFavouriteTag`/`setArchivedTag` write — duplicated as plain
         * string constants here rather than a shared import: this class takes no dependency on
         * `MatrixApi` at all (class doc: "Pure and synchronous on purpose... no coroutines, no
         * Android types"), and a Matrix tag id is a stable wire constant, not something that
         * should route through the network-call layer just to be read back. */
        private const val FAVOURITE_TAG = "m.favourite"
        private const val ARCHIVE_TAG = "u.eri.archived"
        /** The unstable MSC2867 account-data type name — see [applyEvent]'s own `m.marked_unread`
         * case doc on why this is accepted on read, never written. */
        private const val MARKED_UNREAD_LEGACY_TYPE = "com.famedly.marked_unread"
        private const val UNNAMED_CHAT_LABEL = "Chat"
        private const val UNKNOWN_CONTACT_LABEL = "Contatto"
        private val BRIDGE_SUFFIX = Regex("""\s*\((WA|SMS|RCS)\)\s*$""", RegexOption.IGNORE_CASE)

        /** "WhatsApp (+33 6 39 98 xx xx)" -> "+33 6 39 98 xx xx"; a name with no parenthesised
         * part is kept as-is. */
        fun shortCategoryLabel(category: String): String {
            val open = category.indexOf('(')
            val close = category.indexOf(')', open + 1)
            if (open < 0 || close < 0) return category
            return category.substring(open + 1, close)
        }
    }
}
