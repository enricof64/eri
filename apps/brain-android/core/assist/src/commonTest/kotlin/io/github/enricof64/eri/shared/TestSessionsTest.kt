// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.speaker.TestSessions
import io.github.enricof64.eri.shared.assist.voice.speaker.TestSessions.Entry
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class TestSessionsTest {
    private val serverName = Regex("^voce-\\d{8}-\\d{6}\\.(wav|log\\.txt)$")

    @Test fun namesMatchWhatTheServerAccepts() {
        for (n in TestSessions.filesOf("20261208-203000")) assertTrue(serverName.matches(n), n)
        assertEquals("voce-20261208-203000.wav", TestSessions.wavName("20261208-203000"))
    }

    @Test fun theLogGoesBeforeTheAudio() {
        assertEquals(listOf("voce-20261208-203000.log.txt", "voce-20261208-203000.wav"), TestSessions.filesOf("20261208-203000"))
    }

    @Test fun scanListsNewestFirstWithUploadState() {
        val s = TestSessions.scan(listOf(
            Entry("voce-20261208-203000.wav", 1000), Entry("voce-20261208-203000.log.txt", 10),
            Entry("voce-20261208-211500.wav", 2000), Entry("voce-20261208-211500.log.txt", 20),
            Entry("voce-20261208-211500.uploaded", 1),
        ))
        assertEquals(listOf("20261208-211500", "20261208-203000"), s.map { it.stamp })
        assertEquals(listOf(true, false), s.map { it.uploaded })
        assertEquals(2000L, s[0].wavBytes)
    }

    @Test fun aLoneLogOrMarkerIsNotASession() {
        assertTrue(TestSessions.scan(listOf(Entry("voce-20261208-203000.log.txt", 10), Entry("voce-20261208-203000.uploaded", 1))).isEmpty())
        assertTrue(TestSessions.scan(listOf(Entry("other.wav", 5), Entry("voce-1.wav", 5))).isEmpty())
    }

    @Test fun prettyStampAndFallback() {
        assertEquals("2026-12-08 20:30:00", TestSessions.pretty("20261208-203000"))
        assertEquals("weird", TestSessions.pretty("weird"))
    }

    @Test fun pendingIsWhatIsNotOnTheServerOldestFirst() {
        val s = TestSessions.scan(listOf(
            Entry("voce-20261208-203000.wav", 1), Entry("voce-20261208-211500.wav", 1), Entry("voce-20261208-220000.wav", 1),
            Entry("voce-20261208-211500.uploaded", 1),
        ))
        assertEquals(listOf("20261208-203000", "20261208-220000"), TestSessions.pending(s).map { it.stamp })
    }
}
