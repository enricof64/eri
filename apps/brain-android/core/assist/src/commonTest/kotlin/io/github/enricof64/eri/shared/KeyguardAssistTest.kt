// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.AssistEndReason
import io.github.enricof64.eri.shared.assist.AssistHidePolicy
import io.github.enricof64.eri.shared.assist.HideFacts
import io.github.enricof64.eri.shared.assist.HideFollowUp
import io.github.enricof64.eri.shared.assist.ChatKind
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

    @Test fun harmlessPhoneControlsWorkOverTheLockScreen() {
        for ((q, tool) in listOf(
            "accendi la torcia" to "flashlight", "spegni la torcia" to "flashlight", "lumos" to "flashlight",
            "alza il volume" to "set_volume", "metti in pausa la musica" to "media_control", "prossima canzone" to "media_control",
            "turn on the flashlight" to "flashlight",
        )) {
            val t = KeyguardAssist.classify(q)
            assertIs<LockedTurn.Device>(t, q)
            assertEquals(tool, t.match.tool, q)
        }
    }

    @Test fun otherPhoneActionsStillNeedUnlock() {
        val r = KeyguardAssist.classify("non disturbare")
        assertIs<LockedTurn.NeedsUnlock>(r)
        assertEquals("azione:dnd", r.why)
        assertIs<LockedTurn.NeedsUnlock>(KeyguardAssist.classify("apri WhatsApp"))
        assertIs<LockedTurn.NeedsUnlock>(KeyguardAssist.classify("portami a casa"))
        assertIs<LockedTurn.NeedsUnlock>(KeyguardAssist.classify("chiama Bob"))
    }

    @Test fun smallTalkIsAnsweredWithoutUnlock() {
        for ((q, kind, lang) in listOf(
            Triple("ciao", ChatKind.GREETING, "it"), Triple("Ciao ERI!", ChatKind.GREETING, "it"),
            Triple("buongiorno", ChatKind.GREETING, "it"), Triple("come stai?", ChatKind.HOW_ARE_YOU, "it"),
            Triple("grazie mille", ChatKind.THANKS, "it"), Triple("a dopo", ChatKind.GOODBYE, "it"),
            Triple("hello", ChatKind.GREETING, "en"), Triple("thank you", ChatKind.THANKS, "en"),
            Triple("bonjour", ChatKind.GREETING, "fr"), Triple("ça va ?", ChatKind.HOW_ARE_YOU, "fr"),
        )) {
            assertEquals(LockedTurn.Chat(kind, lang), KeyguardAssist.classify(q), q)
        }
        assertEquals("Ciao! Dimmi pure.", KeyguardAssist.chatAnswer(ChatKind.GREETING, "it"))
        // a greeting followed by a request is not small talk
        assertIs<LockedTurn.NeedsUnlock>(KeyguardAssist.classify("ciao, cosa ho in agenda"))
    }

    @Test fun openQuestionsAreSplitIntoGeneralAndPersonal() {
        for (q in listOf("chi ha vinto il Giro d'Italia nel 2020", "quanto è alta la Torre Eiffel", "how far is the moon", "qui a écrit les Misérables")) {
            val r = KeyguardAssist.classify(q)
            assertIs<LockedTurn.NeedsUnlock>(r, q)
            assertEquals(LockedTurn.NeedsUnlock.GENERAL, r.why, q)
            assertTrue(r.isOpenQuestion && !r.isPersonal, q)
        }
        for (q in listOf(
            "cosa ho in agenda domani", "leggi la mia ultima mail", "quanti soldi ho sul conto", "what is on my calendar",
            "dove sono le chiavi di casa", "che memorie hai su di me", "what did my wife say", "quand est mon rendez vous",
        )) {
            val r = KeyguardAssist.classify(q)
            assertIs<LockedTurn.NeedsUnlock>(r, q)
            assertEquals(LockedTurn.NeedsUnlock.PERSONAL, r.why, q)
        }
    }

    @Test fun unlockPromptSaysWhy() {
        val personal = KeyguardAssist.unlockPrompt("it", LockedTurn.NeedsUnlock.PERSONAL)
        val action = KeyguardAssist.unlockPrompt("it", "azione:dnd")
        val general = KeyguardAssist.unlockPrompt("it", LockedTurn.NeedsUnlock.GENERAL)
        assertTrue("dati personali" in personal)
        assertTrue("sblocchi" in action && "dopo" in action)
        assertTrue("riprendo la tua domanda" in general)
        assertEquals(3, setOf(personal, action, general).size)
        for (lang in listOf("it", "en", "fr")) for (why in listOf("personale", "generale", "azione:x")) {
            assertTrue(KeyguardAssist.unlockPrompt(lang, why).isNotBlank())
        }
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
