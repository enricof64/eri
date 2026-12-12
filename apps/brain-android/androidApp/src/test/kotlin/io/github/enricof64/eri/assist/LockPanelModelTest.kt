// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import io.github.enricof64.eri.shared.assist.KeyguardAssist
import io.github.enricof64.eri.shared.assist.LockedTurn
import io.github.enricof64.eri.ui.components.OrbMode
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** SPEC §850.5: the lock-screen panel states and the suggestion chips. */
class LockPanelModelTest {
    private fun p(l: Boolean = false, b: Boolean = false, h: String = "", a: String = "", n: Boolean = false) =
        LockPanelModel.phase(l, b, h, a, n)

    @Test fun listeningWinsThenBusyThenResult() {
        assertEquals(LockPhase.IDLE, p())
        assertEquals(LockPhase.LISTENING, p(l = true, b = true, h = "x", a = "y"))
        assertEquals(LockPhase.THINKING, p(b = true, h = "x"))
        assertEquals(LockPhase.ANSWERED, p(h = "che ore sono", a = "Sono le 9:00."))
        assertEquals(LockPhase.NEEDS_UNLOCK, p(h = "chiama Marco", a = "Sblocca", n = true))
    }

    @Test fun orbModes() {
        assertEquals(OrbMode.LISTENING, LockPanelModel.orbMode(LockPhase.LISTENING))
        assertEquals(OrbMode.THINKING, LockPanelModel.orbMode(LockPhase.THINKING))
        assertEquals(OrbMode.SPEAKING, LockPanelModel.orbMode(LockPhase.ANSWERED))
        assertEquals(OrbMode.IDLE, LockPanelModel.orbMode(LockPhase.NEEDS_UNLOCK))
    }

    @Test fun micLevelIsBounded() {
        assertEquals(0f, LockPanelModel.level(ShortArray(0)))
        assertEquals(0f, LockPanelModel.level(ShortArray(160)))
        assertEquals(1f, LockPanelModel.level(ShortArray(160) { 30000 }))
    }

    @Test fun reducedMotionDoesNotTravel() {
        assertEquals(0f, LockPanelModel.travel(0.7f, reduced = true))
        assertEquals(0.7f, LockPanelModel.travel(0.7f, reduced = false))
    }

    @Test fun everyChipIsAnsweredWithoutUnlocking() {
        for (lang in listOf("it", "en")) for (c in LockChip.entries) {
            val t = KeyguardAssist.classify(c.query(lang))
            assertTrue(t !is LockedTurn.NeedsUnlock && t !is LockedTurn.Empty, "$lang $c -> $t")
        }
    }

    @Test fun chipLanguage() {
        assertEquals("it", LockChip.langOf("it"))
        assertEquals("en", LockChip.langOf("fr"))
    }
}
