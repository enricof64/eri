// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.isChannelByPowerLevel
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * [isChannelByPowerLevel] (feature request: auto-detect a WhatsApp broadcast channel and route it
 * into "Canali"): a room where the current user's own effective power level is LESS than the
 * level required to send a message there — "I am in this room but cannot post in it". Cases below
 * are modelled on the real `power_levels` shapes a Matrix homeserver sends, verified live (see
 * [io.github.enricof64.eri.messaggi.domain.isChannelByPowerLevel]'s own doc for the full
 * fallback-chain reasoning) — never the real room/channel name this was derived from, only generic
 * numbers.
 */
class ChannelDetectionTest {
    @Test fun belowTheRequiredLevelIsAChannel() {
        // A genuine broadcast channel: `events_default` raised above the spec default, this user
        // absent from `power_levels.users` (so their own level falls back to `users_default: 0`).
        assertTrue(isChannelByPowerLevel(myPowerLevel = 0, sendMessageRequiredLevel = 50))
    }

    @Test fun equalLevelsCanAlwaysPost() {
        // An ordinary room: `events_default: 0`, everyone (including the spec default) can post.
        assertFalse(isChannelByPowerLevel(myPowerLevel = 0, sendMessageRequiredLevel = 0))
    }

    @Test fun aboveTheRequiredLevelIsNeverAChannel() {
        // A moderator/admin in an otherwise-normal room: still able to post, never flagged.
        assertFalse(isChannelByPowerLevel(myPowerLevel = 100, sendMessageRequiredLevel = 50))
    }

    @Test fun roomWithNoPowerLevelsEventSeenYetDefaultsToNotAChannel() {
        // Both ints default to 0 (the spec default) when `RoomAccumulator` has never seen a
        // `power_levels` event for a room — 0 < 0 is false, never a false-positive channel.
        assertFalse(isChannelByPowerLevel(myPowerLevel = 0, sendMessageRequiredLevel = 0))
    }
}
