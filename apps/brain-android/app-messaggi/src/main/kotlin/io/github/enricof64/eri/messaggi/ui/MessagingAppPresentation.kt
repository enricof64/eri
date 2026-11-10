package io.github.enricof64.eri.messaggi.ui

import androidx.compose.material.icons.Icons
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
 */
internal fun messagingAppIndexFor(room: ChatRoom, allCategories: List<ChatCategory>): Int {
    val ownCategory = room.categories.firstOrNull { it.source == room.source } ?: return 0
    val sameSource = allCategories.filter { it.source == room.source }
    if (sameSource.size <= 1) return 0
    val ordinal = sameSource.indexOfFirst { it.id == ownCategory.id }
    return if (ordinal <= 0) 0 else ordinal + 1
}
