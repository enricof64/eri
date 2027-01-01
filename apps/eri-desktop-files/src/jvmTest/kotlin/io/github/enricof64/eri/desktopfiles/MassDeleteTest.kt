// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MassDeleteTest {
    private val digest = "3f9c0a1b2d4e5f60"
    private val held = """{"version":1,"state":"needs_confirmation","reason":"mass_delete_held","message":"m","mass_delete":{"digest":"$digest","count":40,"on_server":40,"here":0,"known":40,"percent":100,"recent":0,"why":"share","paths":[{"path":"Notes/a.txt","side":"server","is_dir":false,"files":1},{"path":"Photos","side":"server","is_dir":true,"files":39}],"more":0}}"""

    @Test fun theHeldSetIsReadFromTheStatus() {
        val s = SyncStatus.parse(held)
        val m = assertNotNull(MassDeleteView.held(s))
        assertEquals(digest, m.digest)
        assertEquals(40, m.count)
        assertEquals("share", m.why)
        assertEquals(2, m.paths.size)
        assertTrue(m.paths[1].isDir)
        assertTrue(s.needsAttention)
    }

    @Test fun aSetIsShownOnlyWhileTheEngineHoldsIt() {
        // the last set stays in the file while a pass runs: it must not be answered then
        assertNull(MassDeleteView.held(SyncStatus.parse(held.replace("needs_confirmation", "syncing"))))
        assertNull(MassDeleteView.held(SyncStatus.parse(held.replace(digest, "not-a-digest"))))
        assertNull(MassDeleteView.held(SyncStatus.parse("""{"state":"needs_confirmation"}""")))
    }

    @Test fun anAnswerNamesTheSetAndABareFlagCannotBeBuilt() {
        assertEquals(listOf("once", "--dir", "/d", "--confirm-mass-delete=$digest"), SyncCommands.once("/d", MassAnswer.Confirm(digest)))
        assertEquals(listOf("once", "--dir", "/d", "--restore-mass-delete=$digest"), SyncCommands.once("/d", MassAnswer.Restore(digest)))
        assertEquals(listOf("once", "--dir", "/d"), SyncCommands.once("/d"))
        listOf("", "3f9c", "3F9C0A1B2D4E5F60", "3f9c0a1b2d4e5f6z", "3f9c0a1b2d4e5f601", "--x").forEach { bad ->
            assertFailsWith<IllegalArgumentException>(bad) { MassAnswer.Confirm(bad) }
            assertFailsWith<IllegalArgumentException>(bad) { MassAnswer.Restore(bad) }
        }
    }

    @Test fun exitCodesMeanWhatTheEngineSays() {
        assertEquals(MassOutcome.APPLIED, MassOutcome.fromExit(0))
        assertEquals(MassOutcome.APPLIED, MassOutcome.fromExit(2))
        assertEquals(MassOutcome.HELD_AGAIN, MassOutcome.fromExit(5))
        assertEquals(MassOutcome.CHANGED, MassOutcome.fromExit(8))
        assertEquals(MassOutcome.VOLUME_LOST, MassOutcome.fromExit(7))
        assertEquals(MassOutcome.BUSY, MassOutcome.fromExit(1, "Error: another eri-sync is already working on /d"))
        assertEquals(MassOutcome.FAILED, MassOutcome.fromExit(1, "boom"))
        assertEquals(MassOutcome.FAILED, MassOutcome.fromExit(3))
        assertEquals(MassOutcome.FAILED, MassOutcome.fromExit(6))
    }

    @Test fun theListHoldsTheFirstPathsAndCountsEveryOtherOne() {
        val paths = (1..50).map { HeldPath("d/f$it.txt", "server", false, 1) }
        val m = MassDelete(digest, 80, 80, 0, 100, 80, 0, "cap", paths, more = 30)
        val (first, more) = MassDeleteView.listed(m)
        assertEquals(MassDeleteView.SHOWN, first.size)
        assertEquals("d/f1.txt", first.first().path)
        assertEquals(50 - MassDeleteView.SHOWN + 30, more) // not just the engine's `more`
        assertEquals(0, MassDeleteView.listed(MassDelete(digest, 1, paths = listOf(HeldPath("a", "here")))).second)
        assertEquals(0, MassDeleteView.listed(MassDelete(digest, 0)).second)
    }

    @Test fun aLongPathIsCutInTheMiddleAndAShortOneIsLeftAlone() {
        assertEquals("a/b.txt", MassDeleteView.elide("a/b.txt"))
        val long = "Documents/" + "x".repeat(80) + "/report-final.pdf"
        val e = MassDeleteView.elide(long, 40)
        assertEquals(40, e.length)
        assertTrue(e.startsWith("Documents/") && e.endsWith("report-final.pdf".takeLast(20)) && "…" in e)
    }

    @Test fun aChangedDigestIsAnotherSet() {
        val a = MassDelete(digest, 3)
        assertTrue(MassDeleteView.sameSet(a, a.copy(count = 3)))
        assertFalse(MassDeleteView.sameSet(a, a.copy(digest = "0000000000000001")))
        assertFalse(MassDeleteView.sameSet(a, null))
        assertFalse(MassDeleteView.sameSet(null, a))
    }

    @Test fun theSideIsWhoLosesTheFilesAndTheWordsSayIt() {
        val server = MassDelete(digest, 5, onServer = 5)
        val here = MassDelete(digest, 5, here = 5)
        val both = MassDelete(digest, 9, onServer = 4, here = 5)
        assertEquals(MassDeleteView.Side.SERVER, MassDeleteView.side(server))
        assertEquals(MassDeleteView.Side.HERE, MassDeleteView.side(here))
        assertEquals(MassDeleteView.Side.BOTH, MassDeleteView.side(both))
        val t = MassTexts.ENGLISH
        assertEquals("5 files would be deleted from the server.", t.headline(server))
        assertEquals("5 files would be deleted from this Mac.", t.headline(here))
        assertEquals("9 files would be deleted: 4 from the server, 5 from this Mac.", t.headline(both))
    }

    @Test fun everyReasonHasAWordAndAnUnknownOneHasAFallback() {
        listOf("share", "cap", "window", "resync").forEach {
            assertTrue(MassTexts.ENGLISH.why.containsKey(it)); assertTrue(MassTexts.ITALIAN.why.containsKey(it))
        }
        assertEquals(MassTexts.ENGLISH.whyOther, MassTexts.ENGLISH.reason(MassDelete(digest, 1, why = "future_reason")))
    }

    @Test fun restoreIsTheRecommendedAnswerAndItalianHasTheSameKeys() {
        assertEquals("restore", MassDeleteView.recommended())
        assertEquals(MassTexts.ENGLISH.why.keys, MassTexts.ITALIAN.why.keys)
        assertEquals(MacTexts.ITALIAN.mass, MassTexts.ITALIAN)
        assertEquals(MacTexts.ENGLISH.mass, MassTexts.ENGLISH)
    }
}
