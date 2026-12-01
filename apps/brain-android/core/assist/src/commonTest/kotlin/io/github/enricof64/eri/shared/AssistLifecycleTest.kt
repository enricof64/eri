// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.AssistActivity
import io.github.enricof64.eri.shared.assist.AssistEndReason
import io.github.enricof64.eri.shared.assist.AssistSessionGuard
import io.github.enricof64.eri.shared.assist.OutsideTapPolicy
import io.github.enricof64.eri.shared.assist.PillLayout
import io.github.enricof64.eri.shared.assist.WindowFrame
import io.github.enricof64.eri.shared.assist.PillDiagnosis
import io.github.enricof64.eri.shared.assist.PillFacts
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** La guardia che chiude l'Assist quando non può più essere usato (sessione appesa del telefono di prova, 07/10). */
class AssistLifecycleTest {

    private val visibleIdle = AssistActivity(voiceBusy = false, pendingAction = false, windowVisible = true)
    private val invisible = visibleIdle.copy(windowVisible = false)

    @Test fun notShownNeverCloses() {
        val g = AssistSessionGuard()
        assertNull(g.check(1_000_000, invisible))
    }

    @Test fun invisibleWindowClosesAfterTheTimeout() {
        val g = AssistSessionGuard(invisibleTimeoutMs = 4_000, showGraceMs = 1_500)
        g.onShow(0)
        assertNull(g.check(1_000, invisible)) // ancora nella tolleranza d'apertura
        assertNull(g.check(2_000, invisible)) // invisibile da qui
        assertNull(g.check(5_999, invisible))
        assertEquals(AssistEndReason.NOT_VISIBLE, g.check(6_000, invisible))
    }

    @Test fun becomingVisibleAgainResetsTheInvisibleClock() {
        val g = AssistSessionGuard(invisibleTimeoutMs = 4_000, showGraceMs = 0)
        g.onShow(0)
        assertNull(g.check(0, invisible))
        assertNull(g.check(3_000, visibleIdle))
        assertNull(g.check(4_000, invisible))
        assertNull(g.check(7_000, invisible))
        assertEquals(AssistEndReason.NOT_VISIBLE, g.check(8_000, invisible))
    }

    @Test fun idleTimeoutOnlyWhenNothingHappens() {
        val g = AssistSessionGuard(idleTimeoutMs = 90_000)
        g.onShow(0)
        assertNull(g.check(60_000, visibleIdle))
        // ERI parla a lungo: non è inattività, e il cronometro riparte da lì
        assertNull(g.check(80_000, visibleIdle.copy(voiceBusy = true)))
        assertNull(g.check(169_000, visibleIdle))
        assertEquals(AssistEndReason.IDLE, g.check(170_000, visibleIdle))
    }

    @Test fun pendingConfirmationAndTypingKeepItOpen() {
        val g = AssistSessionGuard(idleTimeoutMs = 10_000)
        g.onShow(0)
        assertNull(g.check(20_000, visibleIdle.copy(pendingAction = true)))
        g.onActivity(25_000) // l'utente scrive
        assertNull(g.check(34_000, visibleIdle))
        assertEquals(AssistEndReason.IDLE, g.check(35_000, visibleIdle))
    }

    @Test fun hideStopsTheGuardAndShowRestartsIt() {
        val g = AssistSessionGuard(idleTimeoutMs = 10_000)
        g.onShow(0)
        g.onHide()
        assertNull(g.check(100_000, visibleIdle))
        g.onShow(100_000)
        assertNull(g.check(105_000, visibleIdle))
    }

    @Test fun pillDiagnosisNamesTheFirstMissingPiece() {
        val ok = PillFacts(
            contentViewCreated = true, controllerPresent = true, windowAttached = true, windowVisible = true,
            hiddenBeforeRender = false, composed = true,
        )
        assertEquals("sessione chiusa prima del rendering", PillDiagnosis.reason(ok.copy(hiddenBeforeRender = true, windowVisible = false)))
        assertEquals("controller assente", PillDiagnosis.reason(ok.copy(controllerPresent = false)))
        assertEquals("finestra non agganciata", PillDiagnosis.reason(ok.copy(windowAttached = false, windowVisible = false)))
        assertEquals("display spento", PillDiagnosis.reason(ok.copy(displayOn = false, windowVisible = false)))
        assertEquals("finestra non visibile", PillDiagnosis.reason(ok.copy(windowVisible = false)))
        assertEquals("composizione non partita", PillDiagnosis.reason(ok.copy(composed = false)))
        assertTrue(PillDiagnosis.reason(ok).startsWith("pillola non misurata"))
    }

    // ── foldable cover screen, 07/10: pill placed before layout, spurious «utente» closes ──

    private val cover = WindowFrame(
        width = 1248, height = 1972, navBottom = 90, imeBottom = 0, tappableBottom = 90, gesturesBottom = 0,
        statusTop = 80, insetsDispatched = true,
    )

    @Test fun pillWaitsForARealWindowAndInsets() {
        assertFalse(PillLayout.ready(null, 0))
        assertFalse(PillLayout.ready(WindowFrame(0, 0, 0, 0, 0, 0, 0, insetsDispatched = false), 5_000))
        assertFalse(PillLayout.ready(cover.copy(insetsDispatched = false), 5_000))
        assertFalse(PillLayout.ready(cover.copy(width = 0, height = 0), 5_000))
        assertTrue(PillLayout.ready(cover, 0))
    }

    @Test fun zeroInsetsAreAcceptedOnlyAfterAWait() {
        val bare = cover.copy(navBottom = 0, tappableBottom = 0, statusTop = 0)
        assertFalse(PillLayout.ready(bare, 100))
        assertTrue(PillLayout.ready(bare, PillLayout.ZERO_INSETS_WAIT_MS))
    }

    @Test fun pillUnderTheNavigationBarIsAnOverflow() {
        // the field case: pill=[32,1882][1216,1972] with a 90 px navigation bar
        assertTrue(PillLayout.overflows(1882f, 1972f, cover))
        assertFalse(PillLayout.overflows(1700f, 1860f, cover))
        assertEquals(90, cover.copy(navBottom = 40, gesturesBottom = 90, tappableBottom = 0).systemBottom)
    }

    @Test fun outsideTapClosesOnlyOnceThePillIsOnScreen() {
        assertFalse(OutsideTapPolicy.accept(msSinceShow = 700, pillVisible = false))
        assertFalse(OutsideTapPolicy.accept(msSinceShow = 300, pillVisible = true))
        assertTrue(OutsideTapPolicy.accept(msSinceShow = 600, pillVisible = true))
    }
}
