// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §403: ERI Brain's Chat tab turns on the chat's actions without ERI Chat's filter row, side panel or artifacts. */
class BrainTabFlagsTest {
    @Test fun plainBackendHasNoneOfIt() {
        val b = FixtureChatBackend()
        assertFalse(b.supportsMessageActions)
        assertFalse(b.supportsLibrary)
    }

    @Test fun fullActionsWithoutTheRest() = kotlinx.coroutines.test.runTest {
        val b = FixtureChatBackend(fullActions = true)
        assertTrue(b.supportsMessageActions)
        assertTrue(b.supportsLibrary)
        assertTrue(b.supportsApprovals)
        assertFalse(b.supportsFilters)
        assertNull(b.panel)
        assertNull(b.artifacts)
        // the settings page can still offer «more on the web»
        assertEquals("https://eri.example", b.webUrl())
    }

    @Test fun eriChatStillGetsEverythingFromFilters() {
        val b = FixtureChatBackend(filters = true)
        assertTrue(b.supportsMessageActions)
        assertTrue(b.supportsLibrary)
        assertTrue(b.supportsFilters)
    }

    /** SPEC 456: Brain's tab now builds its backend with `filters = true` (the whole ERI Chat screen): panel, artifacts, filters. */
    @Test fun brainTabIsTheWholeChatScreen() {
        val b = FixtureChatBackend(filters = true)
        assertTrue(b.supportsFilters)
        assertTrue(b.supportsApprovals)
        assertTrue(b.panel != null, "the side panel carries the agent picker")
    }
}
