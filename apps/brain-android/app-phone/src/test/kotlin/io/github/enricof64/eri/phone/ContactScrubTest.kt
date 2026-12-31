// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.ui.ContactScrub
import org.junit.Test
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue

class ContactScrubTest {
    @Test fun shortListsHaveNoScrubber() {
        assertFalse(ContactScrub.worthShowing(ContactScrub.MIN_GROUPS - 1))
        assertTrue(ContactScrub.worthShowing(ContactScrub.MIN_GROUPS))
    }

    @Test fun touchMapsToLetterSlot() {
        assertEquals(0, ContactScrub.indexAt(0f, 260f, 26))
        assertEquals(13, ContactScrub.indexAt(135f, 260f, 26))
        assertEquals(25, ContactScrub.indexAt(259f, 260f, 26))
    }

    @Test fun touchOutsideStaysInRange() {
        assertEquals(0, ContactScrub.indexAt(-40f, 260f, 26))
        assertEquals(25, ContactScrub.indexAt(900f, 260f, 26))
        assertEquals(0, ContactScrub.indexAt(10f, 0f, 26))
        assertEquals(0, ContactScrub.indexAt(10f, 100f, 0))
    }
}
