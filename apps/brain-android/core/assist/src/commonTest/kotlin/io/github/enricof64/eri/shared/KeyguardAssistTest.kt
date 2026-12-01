// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.AssistEndReason
import io.github.enricof64.eri.shared.assist.AssistHidePolicy
import io.github.enricof64.eri.shared.assist.HideFacts
import io.github.enricof64.eri.shared.assist.HideFollowUp
import io.github.enricof64.eri.shared.assist.KeyguardAssist
import io.github.enricof64.eri.shared.assist.LockedTurn
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** L'Assist sopra la schermata di blocco e la decisione di onHide (telefono di prova, 07/10). */
class KeyguardAssistTest {

    // ── Cosa si fa col telefono bloccato ────────────────────────────────────

    @Test fun timeQuestionsAreSafeInThreeLanguages() {
        for (q in listOf("Che ore sono?", "Ehi ERI, che ore sono adesso?", "dimmi l'ora", "che ora è")) {
            assertEquals(LockedTurn.Time("it"), KeyguardAssist.classify(q), q)
        }
        assertEquals(LockedTurn.Time("en"), KeyguardAssist.classify("What time is it?"))
        assertEquals(LockedTurn.Time("fr"), KeyguardAssist.classify("Quelle heure est-il ?"))
    }

    @Test fun dateAndWeatherAreSafe() {
        assertIs<LockedTurn.Date>(KeyguardAssist.classify("che giorno è oggi"))
        assertIs<LockedTurn.Date>(KeyguardAssist.classify("what's the date"))
        assertIs<LockedTurn.Weather>(KeyguardAssist.classify("Che tempo fa?"))
        assertIs<LockedTurn.Weather>(KeyguardAssist.classify("quel temps fait-il"))
    }

    @Test fun timerAndAlarmRunOverTheLockScreen() {
        val t = KeyguardAssist.classify("metti un timer di 5 minuti")
        assertIs<LockedTurn.Device>(t)
        assertEquals("set_timer", t.match.tool)
        val a = KeyguardAssist.classify("svegliami alle 7")
        assertIs<LockedTurn.Device>(a)
        assertEquals("set_alarm", a.match.tool)
    }

    @Test fun personalQuestionsNeedUnlock() {
        for (q in listOf(
            "a che ora è la riunione domani",
            "che ore sono a Tokyo e chiama Bob",
            "cosa ho in agenda oggi",
            "chi è Bob",
            "che tempo fa a Parigi",
            "manda un messaggio a Bob",
            "ricordami di comprare il latte",
        )) {
            val r = KeyguardAssist.classify(q)
            assertIs<LockedTurn.NeedsUnlock>(r, q)
        }
    }

    @Test fun otherPhoneActionsNeedUnlock() {
        val r = KeyguardAssist.classify("accendi la torcia")
        assertIs<LockedTurn.NeedsUnlock>(r)
        assertEquals("azione:flashlight", r.why)
        assertIs<LockedTurn.NeedsUnlock>(KeyguardAssist.classify("apri WhatsApp"))
        assertIs<LockedTurn.NeedsUnlock>(KeyguardAssist.classify("portami a casa"))
    }

    @Test fun emptyOrOnlyPoliteIsEmpty() {
        assertEquals(LockedTurn.Empty, KeyguardAssist.classify("  "))
        assertEquals(LockedTurn.Empty, KeyguardAssist.classify("ehi ERI"))
    }

    @Test fun politeStrippingNeverEatsTheQuestion() {
        // «dimmi l'ora»: togliere «ora» in coda lascerebbe «l»
        assertTrue("l ora" in KeyguardAssist.variants("dimmi l ora"))
    }

    @Test fun answersAreFormattedAndWeatherHasNoPlace() {
        assertEquals("Sono le 14:05.", KeyguardAssist.timeAnswer(14, 5, "it"))
        assertEquals("It's 9:30.", KeyguardAssist.timeAnswer(9, 30, "en"))
        assertEquals("Oggi è martedì 7 ottobre.", KeyguardAssist.dateAnswer(2, 7, 10, "it"))
        assertEquals("Nous sommes mercredi 1er octobre.", KeyguardAssist.dateAnswer(3, 1, 10, "fr"))
        val w = KeyguardAssist.weatherAnswer("Sereno", 18.4, 11.0, 21.6, "it")
        assertEquals("Ci sono 18°, Sereno. Oggi fra 11° e 22°.", w)
        assertEquals(KeyguardAssist.unavailable("it"), KeyguardAssist.weatherAnswer("", null, null, null, "it"))
    }

    // ── onHide: la sessione appesa non deve più esistere ────────────────────

    private val base = HideFacts(
        endingReason = null, rendered = false, windowHasDisplay = false, keyguardLocked = false,
        msSinceShow = 800, retriedRecently = false, unlockedRecently = true,
    )

    @Test fun hiddenBeforeRenderWhileLockedFinishesAndOpensTheLockPanel() {
        val d = AssistHidePolicy.decide(base.copy(keyguardLocked = true))
        assertTrue(d.finish)
        assertEquals(HideFollowUp.LOCK_PANEL, d.followUp)
    }

    @Test fun hiddenBeforeRenderByHomeIsNotReopened() {
        val d = AssistHidePolicy.decide(base.copy(unlockedRecently = false))
        assertTrue(d.finish)
        assertEquals(HideFollowUp.NONE, d.followUp)
    }

    @Test fun hiddenBeforeRenderDuringUnlockFinishesAndReshowsOnce() {
        val d = AssistHidePolicy.decide(base)
        assertTrue(d.finish)
        assertEquals(HideFollowUp.RESHOW, d.followUp)
        val again = AssistHidePolicy.decide(base.copy(retriedRecently = true))
        assertTrue(again.finish)
        assertEquals(HideFollowUp.NONE, again.followUp)
        val late = AssistHidePolicy.decide(base.copy(msSinceShow = 5_000))
        assertTrue(late.finish)
        assertEquals(HideFollowUp.NONE, late.followUp)
    }

    @Test fun renderedWindowWithoutDisplayStillFinishes() {
        val d = AssistHidePolicy.decide(base.copy(rendered = true, windowHasDisplay = false))
        assertTrue(d.finish)
    }

    @Test fun normalSystemHideAfterRenderStillFinishes() {
        val d = AssistHidePolicy.decide(base.copy(rendered = true, windowHasDisplay = true))
        assertTrue(d.finish)
        assertEquals(HideFollowUp.NONE, d.followUp)
    }

    @Test fun everyReasonFinishes() {
        for (r in AssistEndReason.entries) {
            assertTrue(AssistHidePolicy.decide(base.copy(endingReason = r, rendered = true, windowHasDisplay = true)).finish, r.code)
        }
        assertEquals(HideFollowUp.NONE, AssistHidePolicy.decide(base.copy(endingReason = AssistEndReason.LOCKED, keyguardLocked = true)).followUp)
    }
}
