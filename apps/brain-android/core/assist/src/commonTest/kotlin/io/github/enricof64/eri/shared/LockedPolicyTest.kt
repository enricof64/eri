// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.KeyguardAssist
import io.github.enricof64.eri.shared.assist.LockedTurn
import io.github.enricof64.eri.shared.assist.voice.speaker.LockedPolicy
import io.github.enricof64.eri.shared.assist.voice.speaker.LockedRoute
import io.github.enricof64.eri.shared.assist.voice.speaker.LockedRouting
import io.github.enricof64.eri.shared.assist.voice.speaker.LockedVoiceCheck
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class LockedPolicyTest {
    private val on = LockedPolicy(enabled = true)
    private val open = KeyguardAssist.classify("chi ha vinto il Giro d'Italia nel 2020")
    private val action = KeyguardAssist.classify("manda un messaggio a Carol")

    @Test fun offByDefaultAllowsNothing() {
        assertTrue(LockedPolicy().categories().isEmpty())
        assertEquals(LockedRoute.Unlock, LockedRouting.route(LockedPolicy(), open, ownerRecognised = true))
    }

    @Test fun lowRiskOnlyUntilPersonalIsTurnedOn() {
        assertEquals(listOf("low_risk"), on.categories())
        assertEquals(listOf("low_risk", "personal"), on.copy(personal = true).categories())
    }

    @Test fun noCategoryForActionsOrSecurityExists() {
        val all = on.copy(personal = true).categories()
        assertFalse(all.any { it in setOf("acts", "security", "payments", "home", "doors") })
    }

    @Test fun recognisedOwnerOpenQuestionGoesToTheServer() {
        assertTrue(open is LockedTurn.NeedsUnlock)
        val q = "chi ha vinto il Giro d'Italia nel 2020"
        assertEquals(LockedRoute.AskServer(listOf("low_risk")), LockedRouting.route(on, open, ownerRecognised = true, question = q))
        for (ok in listOf("quanto è alta la Torre Eiffel", "who wrote this song", "cosa c'è in agenda domani")) {
            assertTrue(LockedRouting.route(on, KeyguardAssist.classify(ok), true, ok) is LockedRoute.AskServer, ok)
        }
    }

    @Test fun unrecognisedOrUnknownVoiceAlwaysUnlocks() {
        assertEquals(LockedRoute.Unlock, LockedRouting.route(on.copy(personal = true), open, ownerRecognised = false))
    }

    @Test fun phoneActionsAlwaysUnlockEvenForTheOwner() {
        assertTrue(action is LockedTurn.NeedsUnlock)
        for (q in listOf("manda un messaggio a Carol", "non disturbare", "ehi ERI, paga la bolletta", "please delete my photos",
            "call Marco", "envoie un message à Carol", "ricordami di comprare il latte")) {
            assertEquals(LockedRoute.Unlock, LockedRouting.route(on.copy(personal = true), KeyguardAssist.classify(q), ownerRecognised = true, question = q), q)
        }
    }

    @Test fun localAnswersStayLocal() {
        assertEquals(LockedRoute.Unlock, LockedRouting.route(on, KeyguardAssist.classify("che ore sono"), ownerRecognised = true))
    }

    // ── the voice check ───────────────────────────────────────────────────────────

    @Test fun shortClipsAreNotVerified() {
        assertTrue(LockedVoiceCheck.windows(12_799).isEmpty())
        assertEquals(listOf(0 until 15_000), LockedVoiceCheck.windows(15_000))
    }

    @Test fun longClipsGetOverlappingWindowsIncludingTheTail() {
        val w = LockedVoiceCheck.windows(40_000)
        assertEquals(0 until 24_000, w.first())
        assertEquals(16_000 until 40_000, w.last())
        assertTrue(w.all { it.last < 40_000 })
    }

    @Test fun clipScoreIsTheMeanOfTheBetterHalf() {
        assertNull(LockedVoiceCheck.clipScore(emptyList()))
        assertEquals(0.7f, LockedVoiceCheck.clipScore(listOf(0.7f, 0.1f))!!, 1e-6f)
        assertEquals(0.65f, LockedVoiceCheck.clipScore(listOf(0.7f, 0.6f, 0.2f, 0.1f))!!, 1e-6f)
    }

    @Test fun lockScreenIsStricterThanTheDialogueGate() {
        assertFalse(LockedVoiceCheck.isOwner(0.46f, acceptAt = 0.45f))  // dialogue would accept
        assertTrue(LockedVoiceCheck.isOwner(0.50f, acceptAt = 0.45f))
        assertFalse(LockedVoiceCheck.isOwner(0.56f, acceptAt = 0.60f))  // Strict raises it further
        assertFalse(LockedVoiceCheck.isOwner(null, acceptAt = 0.45f))
    }

    @Test fun generalQuestionsMayAskTheServerWithoutVoiceProofButPersonalOnesAndOrdersNever() {
        for (q in listOf("quanto è alta la Torre Eiffel", "chi ha vinto il Giro d'Italia nel 2020", "how far is the moon")) {
            assertTrue(LockedRouting.canAskGeneral(KeyguardAssist.classify(q), q), q)
        }
        for (q in listOf("cosa ho in agenda domani", "leggi la mia ultima mail", "manda un messaggio a Carol", "che ore sono", "ciao",
            "delete the file about my taxes", "accendi la luce di casa")) {
            assertFalse(LockedRouting.canAskGeneral(KeyguardAssist.classify(q), q), q)
        }
    }
}
