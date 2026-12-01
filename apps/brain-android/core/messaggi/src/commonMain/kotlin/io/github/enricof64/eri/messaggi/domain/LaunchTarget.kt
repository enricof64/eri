// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * What `MainActivity` was launched/re-delivered an intent to do, before any chat is even known
 * yet (sign-in/sync may still be in progress) — see `MainActivity.consumeLaunchIntent` and
 * `MessaggiApp`'s own handling.
 *
 * Two unrelated producers write these two extras, deliberately kept as separate constants
 * rather than one combined extra so neither producer needs to know about the other:
 * - [EXTRA_ROOM_ID]: a notification tap (push notifications work, a different PR) — open that
 *   room directly, never guessed, never re-matched.
 * - [EXTRA_COMPOSE_NUMBER]: `app-phone`'s "ERI Messaggi" row on a contact's card — open (or
 *   start) a conversation with that phone number, resolved against the chat list the same way
 *   the manual "new message" composer resolves a typed number.
 */
sealed interface LaunchTarget {
    data class OpenRoom(val roomId: String) : LaunchTarget
    data class ComposeNumber(val number: String) : LaunchTarget

    companion object {
        const val EXTRA_ROOM_ID = "room_id"
        const val EXTRA_COMPOSE_NUMBER = "compose_number"

        /** `null` when neither extra was present (an ordinary launcher tap) — [roomId] wins if,
         * somehow, both are ever set on the same intent, since a room id is a precise, already-
         * resolved target and a bare phone number is not. */
        fun from(roomId: String?, composeNumber: String?): LaunchTarget? = when {
            !roomId.isNullOrBlank() -> OpenRoom(roomId)
            !composeNumber.isNullOrBlank() -> ComposeNumber(composeNumber)
            else -> null
        }
    }
}

/**
 * Finds an already-known chat for a phone number (Obj 3: before ever sending a `start-chat`,
 * which is visible to the bridge bot and must never be sent "a scrocco" for a number that
 * already has a thread). Same [PhoneNumbers.matchKey] rule as everywhere else in this module —
 * last 9 digits, prefix-agnostic.
 */
object RoomMatcher {
    /** Several rooms can match the same person (WhatsApp FR + WhatsApp IT + SMS/RCS can all have
     * a thread with the same contact) — the most recently active one wins, never an arbitrary
     * one (list order is not a meaningful tiebreaker here). `null` when [number] is not
     * phone-shaped, or matches nothing known yet. */
    fun findExisting(rooms: List<ChatRoom>, number: String): ChatRoom? {
        val key = PhoneNumbers.matchKey(number) ?: return null
        return rooms.filter { PhoneNumbers.matchKey(it.contactPhoneCandidate) == key }
            .maxByOrNull { it.sortTimestamp }
    }
}
