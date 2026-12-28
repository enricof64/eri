// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.privacy

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ScreenshotPolicyTest {
    @Test fun screenshotsAreAllowedByDefault() {
        assertTrue(ScreenshotPolicy.DEFAULT_ALLOWED)
        assertTrue(ScreenshotPolicy(MemoryScreenshotSettings()).allowed.value)
    }

    @Test fun aChoiceIsStoredAndSeenAtOnce() {
        val store = MemoryScreenshotSettings()
        val p = ScreenshotPolicy(store)
        p.setAllowed(false)
        assertEquals(false, p.allowed.value)
        assertEquals(false, store.allowed)
        assertEquals(false, ScreenshotPolicy(store).allowed.value, "a new process (or a re-created activity) reads the stored choice")
        p.setAllowed(true)
        assertEquals(true, p.allowed.value)
    }
}
