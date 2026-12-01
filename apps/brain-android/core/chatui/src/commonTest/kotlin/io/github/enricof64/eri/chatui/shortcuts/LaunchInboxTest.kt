// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.shortcuts

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** SPEC §400: what the App Intents post is taken once, and not after it went stale. */
class LaunchInboxTest {
    @Test fun aRequestIsTakenOnce() {
        ChatLaunchInbox.take(0)
        ChatLaunchInbox.post(LaunchRequest("What is on today?"), nowMs = 1_000)
        assertEquals("What is on today?", ChatLaunchInbox.pending.value?.text)
        assertEquals("What is on today?", ChatLaunchInbox.take(nowMs = 2_000)?.text)
        assertNull(ChatLaunchInbox.take(nowMs = 2_001))
        assertNull(ChatLaunchInbox.pending.value)
    }

    @Test fun aStaleRequestIsDroppedUnread() {
        ChatLaunchInbox.post(LaunchRequest("old"), nowMs = 0)
        assertNull(ChatLaunchInbox.take(nowMs = ChatLaunchInbox.MAX_AGE_MS + 1))
        assertNull(ChatLaunchInbox.pending.value)
    }

    @Test fun theLatestRequestWins() {
        ChatLaunchInbox.post(LaunchRequest("first"), nowMs = 0)
        ChatLaunchInbox.post(LaunchRequest("second"), nowMs = 1)
        assertEquals("second", ChatLaunchInbox.take(nowMs = 2)?.text)
    }
}
