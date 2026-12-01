// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.SpeechEvidence
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SpeechEvidenceTest {

    /** Un turno come in AssistVoiceSession: ogni frame passa da observe, poi si conta. */
    private fun turn(e: SpeechEvidence, frames: List<Pair<Boolean, Double>>): Int {
        e.startTurn()
        for ((speech, db) in frames) {
            e.observe(db, speech)
            e.count(e.isStrong(speech, db))
        }
        return e.speechMs
    }

    @Test fun floorFollowsTheQuietQuicklyAndTheVoiceSlowly() {
        val e = SpeechEvidence()
        assertNull(e.floorDb)
        repeat(30) { e.observe(-55.0, false) }
        assertEquals(-55.0, assertNotNull(e.floorDb), 0.01)
        // 1 s di voce forte: il fondo sale di ~1 dB, non fino alla voce
        repeat(31) { e.observe(-20.0, true) }
        assertTrue(assertNotNull(e.floorDb) < -53.0, "fondo ${e.floorDb}")
        // il silenzio lo riporta giù subito
        repeat(10) { e.observe(-60.0, false) }
        assertTrue(assertNotNull(e.floorDb) < -59.0)
        // una ventola che parte: il fondo la raggiunge in un paio di secondi
        repeat(60) { e.observe(-42.0, false) }
        assertEquals(-42.0, assertNotNull(e.floorDb), 0.01)
    }

    @Test fun whoOpensEriTalkingIsNotTheFloor() {
        val e = SpeechEvidence()
        repeat(10) { e.observe(-96.0, false) }   // zeri digitali: modalità comunicazione che parte
        repeat(10) { e.observe(-20.0, true) }    // l'utente parla subito
        assertNull(e.floorDb)
        // fondo ignoto: conta la VAD
        assertTrue(e.isStrong(true, -40.0))
        assertFalse(e.isStrong(false, -10.0))
    }

    @Test fun aRealShortWordIsEnoughButASyllableIsNot() {
        val quiet = List(20) { false to -55.0 }
        // "Sì" vicino al telefono: 8 frame (256 ms) a -25 dBFS
        val si = SpeechEvidence()
        turn(si, quiet)
        assertEquals(256, turn(si, List(8) { true to -25.0 } + List(20) { false to -55.0 }))
        assertTrue(si.enough)
        // un colpo / una sillaba: 3 frame
        val click = SpeechEvidence()
        turn(click, quiet)
        turn(click, List(3) { true to -25.0 } + List(20) { false to -55.0 })
        assertFalse(click.enough)
    }

    @Test fun voicesOfTheRoomAtTheFloorLevelDoNotCount() {
        val e = SpeechEvidence()
        // bar: Silero dice "voce" a -36/-33 dBFS, con le pause del brusio a -42
        val bar = List(100) { if (it % 4 == 0) false to -42.0 else true to -36.0 + (it % 4) }
        assertEquals(0, turn(e, bar))
        assertFalse(e.enough)
        // l'utente vicino, 15-20 dB sopra il brusio
        assertEquals(320, turn(e, List(10) { true to -22.0 }))
        assertTrue(e.enough)
    }

    @Test fun preRollCountsAndZeroDisablesTheCheck() {
        val e = SpeechEvidence(minSpeechMs = 192)
        e.startTurn(strongInPreRoll = 6)
        assertTrue(e.enough)
        val off = SpeechEvidence(minSpeechMs = 0)
        off.startTurn()
        assertTrue(off.enough)
    }
}
