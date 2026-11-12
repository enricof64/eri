package io.github.enricof64.eri.messaggi.ui

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Campaign
import androidx.compose.material.icons.rounded.Chat
import androidx.compose.material.icons.rounded.Forum
import androidx.compose.material.icons.rounded.Sms
import androidx.compose.runtime.Composable
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.ui.components.MessagingApp
import io.github.enricof64.eri.ui.theme.BrainTheme

/**
 * [room]'s [MessagingApp] badge (DESIGN.md §1/§2 "App badge on the avatar") — icon is
 * deliberately NOT the real WhatsApp/SMS logo (a registered mark): Material Icons Extended —
 * already a project dependency, see build.gradle.kts — has no neutral brand glyph for either,
 * and vendoring a third-party asset (even an open one) would need a THIRD_PARTY_NOTICES row and
 * trips the repo's licence-check CI job for no real gain here. [Icons.Rounded.Chat]/
 * [Icons.Rounded.Sms]/[Icons.Rounded.Forum] are exactly the generic equivalents DESIGN.md asks
 * for ("chat" for WhatsApp, "sms" for SMS/RCS") instead of the proprietary marks; [RoomSource.OTHER]
 * is not named in DESIGN.md at all (no third integration exists yet) so it keeps the old neutral
 * "Forum" glyph in `t3`, the monochrome default, rather than guessing a colour token for it.
 *
 * [index] is [messagingAppIndexFor]'s result — passed in rather than recomputed here so a
 * caller that already has it (e.g. iterating a room list) does the ordinal lookup once.
 */
@Composable
internal fun messagingAppFor(source: RoomSource, index: Int = 0): MessagingApp {
    val c = BrainTheme.colors
    return when (source) {
        RoomSource.WHATSAPP -> MessagingApp("whatsapp", c.wa, Icons.Rounded.Chat, index)
        RoomSource.SMS_RCS -> MessagingApp("sms-rcs", c.sms, Icons.Rounded.Sms, index)
        RoomSource.OTHER -> MessagingApp("other", c.t3, Icons.Rounded.Forum, index)
    }
}

/**
 * [room]'s 1-based position among every known [ChatCategory] of the same [RoomSource] — `0` for
 * the only/first account (DESIGN.md: no index badge for e.g. "WA FR"), `2`/`3`/… otherwise (e.g.
 * "WA IT" is the second WhatsApp account). [allCategories] must be the UNFILTERED list
 * ([RoomAccumulator.categories], as [ChatListScreen] already receives it) — filtering by the
 * selected category first would make every room look like the only account of its kind.
 *
 * SMS/RCS always resolves to `0` here: every SMS/RCS login collapses onto one shared
 * [ChatCategory] by design (see [ChatCategory]'s own doc — splitting it by SIM would be a
 * near-empty filter), so there is no per-room SIM field in [ChatRoom] to tell "SMS FR" apart
 * from "SMS IT" yet. Surfacing that distinction for the index badge would mean adding a field to
 * the domain model, which this stage (tokens/badge only) deliberately does not do — see the PR
 * description.
 *
 * Bug fix (the real "Amore" group, a WhatsApp chat both of Enrico's own numbers are in): `0` also
 * for a room whose own-source categories are not exactly one, i.e. [ChatRoom.categories] itself
 * already says "A shared group room can belong to more than one account" — before this fix,
 * `room.categories.firstOrNull { ... }` collapsed that set down to ONE account picked by
 * whichever order the set happened to iterate in (sync/restore order, not anything meaningful),
 * which asserted a specific account as if it were the one currently sending. There is no such
 * thing to read: mautrix-whatsapp's own per-portal "preferred login for sending" (`!wa
 * set-preferred-login`, stored in its `user_portal.preferred` column) is never published as
 * Matrix room state — verified live against the real homeserver on 2026-11-12, right after
 * Enrico had switched it the day before: neither the portal's `m.bridge`/`uk.half-shot.bridge`
 * state event nor either account space's `m.space.child` relation to the room changed; both are
 * still the original 2026-11-09 backfill events. The bridge's own provisioning API
 * (`/v3/whoami`, `/v3/logins`) has no per-portal route for it either — it is a purely internal
 * bridge routing decision, by design, with no client-visible signal to key an index off of. So
 * once a room has more than one candidate account, `0` (no numeral at all) is the only honest
 * answer — same "don't fake what isn't known" rule [shortChipLabel] already follows for an
 * unrecognised calling code. See [combinedAccountLabel] for the matching fix on the text label.
 */
internal fun messagingAppIndexFor(room: ChatRoom, allCategories: List<ChatCategory>): Int {
    val ownCategories = room.categories.filter { it.source == room.source }
    val ownCategory = ownCategories.singleOrNull() ?: return 0
    return messagingAppIndexForCategory(ownCategory, allCategories)
}

/** Same ordinal as [messagingAppIndexFor], for a bare [ChatCategory] rather than a room — the
 * Lista account-filter chips (DESIGN.md §3) badge their own category directly, with no room to
 * read it off of. */
internal fun messagingAppIndexForCategory(category: ChatCategory, allCategories: List<ChatCategory>): Int {
    val sameSource = allCategories.filter { it.source == category.source }
    if (sameSource.size <= 1) return 0
    val ordinal = sameSource.indexOfFirst { it.id == category.id }
    return if (ordinal <= 0) 0 else ordinal + 1
}

/**
 * The Lista account-filter chip's own label (DESIGN.md §3: "WA FR · WA IT · SMS FR · SMS IT").
 * For a WhatsApp account, [ChatCategory.label] is
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.shortCategoryLabel]'s output — the
 * bridge room name's parenthesised phone number (e.g. "+33 6 39 98 xx xx"), which is exactly
 * right for the rail/the old per-row subtitle but is the same "number on every surface" problem
 * DESIGN.md's row fix is about, just moved onto the filter instead of the row. This maps the
 * number's calling code to the two countries Enrico's own WhatsApp numbers are actually in
 * (+33 -> FR, +39 -> IT) — never guessed, there is no third one today — and falls back to the
 * raw [ChatCategory.label] for anything else (a future third number, or a bridge-given name with
 * no phone number in it at all), the same "don't fake what isn't known" rule
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator] already follows for communities.
 *
 * SMS/RCS is untouched: its one shared category's label is already the constant "SMS/RCS" (see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.SMS_RCS_LABEL]), never a phone number
 * — splitting it into "SMS FR"/"SMS IT" would need a per-room SIM field the domain model does not
 * have yet (see [messagingAppIndexFor]'s own doc on the same gap).
 */
internal fun shortChipLabel(category: ChatCategory): String {
    if (category.source != RoomSource.WHATSAPP) return category.label
    val digits = category.label.filter { it.isDigit() }
    return when {
        digits.startsWith("33") -> "WA FR"
        digits.startsWith("39") -> "WA IT"
        else -> category.label
    }
}

/**
 * The chat-list header subtitle's / composer "INVIA CON" row's own label for a room's
 * own-source [categories] — [shortChipLabel] for the ordinary single-account room, unchanged.
 * For a room bridged on more than one of Enrico's own accounts at once (the real "Amore" group:
 * both his French and Italian numbers are members of the same WhatsApp group, so the room is an
 * `m.space.child` of BOTH account spaces — see [ChatRoom.categories]'s own doc), every matching
 * label is joined with " + " (e.g. "WA FR + WA IT") instead of silently picking one.
 *
 * This is NOT an attempt to show which of the two logins mautrix-whatsapp is actually SENDING
 * through right now (its `!wa set-preferred-login` / `user_portal.preferred`) — that fact is not
 * reachable from this client at all, by the bridge's own design (see [messagingAppIndexFor]'s own
 * doc for exactly what was checked live on 2026-11-12 to confirm that, after Enrico had switched
 * it the day before and neither the room's `m.bridge` state nor its space membership moved).
 * Asserting one specific number here would be exactly the bug this replaces: it looked right by
 * accident for however long the old pick happened to match, and silently wrong the moment Enrico
 * ran that bridge command again. Showing both is the honest "don't fake what isn't known" answer
 * — callers fall back to [io.github.enricof64.eri.messaggi.domain.ChatRoom.displayName] on a
 * `null` result the same way they already did before this change (a community chat with no
 * account-space link at all).
 */
internal fun combinedAccountLabel(categories: Collection<ChatCategory>): String? = when {
    categories.isEmpty() -> null
    categories.size == 1 -> shortChipLabel(categories.first())
    else -> categories.sortedBy { it.id }.joinToString(" + ") { shortChipLabel(it) }
}

/** Total unread count across [rooms] — "Tutte"'s own badge on both [AccountFilterChipsRow]
 * (Lista's phone-width account chips) and the Fold rail's own "Tutte" item ([FoldRail],
 * restyle stage 5) — one shared helper so the two can never drift on what "unread" means.
 *
 * Bug fix (feature request: "se è silenziato vuol dire che non me ne frega niente" — a muted
 * room still inflated this total): [ChatRoom.muted] rooms are excluded from every AGGREGATE
 * total, per WhatsApp's own convention — see [unreadCountFor]/[channelUnreadCount] right below
 * for the same exclusion, and `ChatListScreen.ListaRow`'s own doc for the one place a muted
 * room's REAL count still shows (its own row, rendered passive/outline, never folded into a
 * total). The "Non lette" filter chip's own RESULTS are deliberately NOT filtered this way
 * (`filterRooms` is untouched) — only aggregate COUNT badges are. */
internal fun totalUnreadCount(rooms: List<ChatRoom>): Int = rooms.filterNot { it.muted }.sumOf { it.unreadCount }

/** The "Canali" chip's own badge — a NEUTRAL [MessagingApp] (`t3`, not any [RoomSource]'s own
 * colour), shared by the phone chip row ([AccountFilterChipsRow]) and the Fold rail ([FoldRail]):
 * a channel is an account-agnostic, Matrix-native signal (see
 * [io.github.enricof64.eri.messaggi.domain.isChannelByPowerLevel]'s own doc), grouping every
 * channel across every account rather than belonging to one — tinting it like a specific WA/SMS
 * account would misleadingly suggest the opposite. [Icons.Rounded.Campaign] is already the glyph
 * [ChatListScreen]'s own "Sposta in Canali"/"Togli da Canali" swipe action uses for the same
 * concept, reused here rather than introducing a second icon for it. */
@Composable
internal fun channelsMessagingApp(): MessagingApp {
    val c = BrainTheme.colors
    return MessagingApp("channels", c.t3, Icons.Rounded.Campaign, 0)
}

/** Unread count across every channel room in [rooms] (feature request: the "Canali" filter
 * chip's own badge, same convention as [totalUnreadCount]/[unreadCountFor] right below) —
 * [isChannelRoom] itself already folds in [channelOverrides] (the manual "Sposta in
 * Canali"/"Togli da Canali" override), so this never drifts from what tapping the chip actually
 * shows. Muted rooms excluded — see [totalUnreadCount]'s own doc. */
internal fun channelUnreadCount(rooms: List<ChatRoom>, channelOverrides: Map<String, Boolean> = emptyMap()): Int =
    rooms.filter { room -> isChannelRoom(room, channelOverrides) && !room.muted }.sumOf { it.unreadCount }

/** Unread count for one [category] across [rooms] — same sharing reason as [totalUnreadCount],
 * muted rooms excluded the same way. */
internal fun unreadCountFor(category: ChatCategory, rooms: List<ChatRoom>): Int =
    rooms.filter { room -> room.categories.any { it.id == category.id } && !room.muted }.sumOf { it.unreadCount }
