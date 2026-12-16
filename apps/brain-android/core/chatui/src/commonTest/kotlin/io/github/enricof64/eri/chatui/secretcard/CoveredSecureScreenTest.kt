// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.secretcard

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class CoveredSecureScreenTest {
    private class Fake : ScreenCoverPlatform {
        override var inactive = false
        override var captured = false
        var cover = false
        var watching: (() -> Unit)? = null
        var watches = 0
        override fun setCovered(on: Boolean) { cover = on }
        override fun watch(onChange: () -> Unit) { watching = onChange; watches++ }
        override fun unwatch() { watching = null }
        fun change(inactive: Boolean = this.inactive, captured: Boolean = this.captured) {
            this.inactive = inactive; this.captured = captured; watching?.invoke()
        }
    }

    @Test fun nothingIsCoveredWhileNoCardIsOpen() {
        val p = Fake(); CoveredSecureScreen(p)
        p.change(inactive = true)
        assertFalse(p.cover); assertNull(p.watching)
    }

    @Test fun anOpenCardIsCoveredWhenTheAppGoesInactiveAndUncoveredOnReturn() {
        val p = Fake(); val s = CoveredSecureScreen(p)
        s.acquire()
        assertFalse(p.cover)
        p.change(inactive = true); assertTrue(p.cover)
        p.change(inactive = false); assertFalse(p.cover)
    }

    @Test fun aCaptureCoversAnOpenCardAtOnceEvenWhenActive() {
        val p = Fake(); val s = CoveredSecureScreen(p)
        p.captured = true
        s.acquire()
        assertTrue(p.cover)
        p.change(captured = false); assertFalse(p.cover)
    }

    @Test fun twoCardsReleaseTheWatchOnlyWhenBothAreGone() {
        val p = Fake(); val s = CoveredSecureScreen(p)
        s.acquire(); s.acquire()
        assertEquals(1, p.watches)
        s.release(); assertTrue(p.watching != null)
        s.release(); assertNull(p.watching)
        s.release() // an extra release changes nothing
        p.inactive = true
        assertFalse(p.cover)
    }

    @Test fun closingTheLastCardRemovesTheCover() {
        val p = Fake(); val s = CoveredSecureScreen(p)
        s.acquire(); p.change(inactive = true); assertTrue(p.cover)
        s.release(); assertFalse(p.cover)
    }
}
