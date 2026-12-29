// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeStrip
import io.github.enricof64.eri.shared.history.CodeSession
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The «agents at work» strip: active sessions only, waiting first, true counts, nothing when idle. */
class CodeStripTest {
    private fun s(id: String, status: String, updated: Double = 0.0, origin: String = "") =
        CodeSession(id = id, status = status, updated = updated, origin = origin)

    @Test fun nothingActiveDrawsNothing() {
        assertNull(CodeStrip.of(emptyList()))
        assertNull(CodeStrip.of(listOf(s("a", "finished"), s("b", "idle"))))
    }

    @Test fun waitingFirstThenRunningThenQueuedAndTerminalMirrorsAreLeftOut() {
        val v = CodeStrip.of(listOf(s("q", "queued", 9.0), s("r", "running", 8.0), s("w", "waiting_approval", 7.0),
            s("t", "running", 99.0, origin = "cli"), s("d", "finished", 99.0)))!!
        assertEquals(listOf("w", "r", "q"), v.tiles.map { it.id })
        assertEquals(listOf(1, 1, 1, 3, 0), listOf(v.running, v.waiting, v.queued, v.total, v.more))
    }

    @Test fun theTrueCountSurvivesTheCap() {
        val v = CodeStrip.of(List(9) { s("s$it", "running", it.toDouble()) }, max = 4)!!
        assertEquals(4, v.tiles.size)
        assertEquals(5, v.more)
        assertEquals(9, v.running)
    }
}
