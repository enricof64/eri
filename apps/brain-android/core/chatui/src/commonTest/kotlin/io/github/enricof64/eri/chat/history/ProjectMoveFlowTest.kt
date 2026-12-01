// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.history

import io.github.enricof64.eri.shared.history.ConversationOrigin
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class ProjectMoveFlowTest {
    private val ws = "ws_01HZ7ACME0WRKSPCE0000000AA"
    private val ws2 = "ws_01HZ7ACME0WRKSPCE0000000BB"

    @Test fun confirmationOnlyWhenTheAudienceChanges() {
        val r = ProjectMoveRules
        assertFalse(r.needsConfirmation(null, null, null, null, null), "same space")
        assertFalse(r.needsConfirmation(ws, ws, "project", true, true), "same space, shared")
        assertTrue(r.needsConfirmation(null, ws, null, true, null), "into a space with other members")
        assertFalse(r.needsConfirmation(null, ws, null, false, null), "into a space of one")
        assertTrue(r.needsConfirmation(null, ws, null, null, null), "unknown audience asks")
        assertTrue(r.needsConfirmation(ws, null, "project", false, true), "leaving a shared chat's audience")
        assertFalse(r.needsConfirmation(ws, null, "private", false, true), "private chat to Personal")
        assertFalse(r.needsConfirmation(ws, null, "project", false, false), "leaving a space of one")
        assertTrue(r.needsConfirmation(ws, ws2, "private", true, false), "private chat into a space with others")
    }

    @Test fun noProjectGoesBackToTheOrigin() {
        val moved = HistoryConversation(id = "c", spaceId = ws, projectId = "p", origin = ConversationOrigin(spaceId = null, projectId = null))
        assertNull(ProjectMoveRules.destinationSpace(moved, null))
        assertEquals(ws, ProjectMoveRules.destinationSpace(HistoryConversation(id = "c", spaceId = ws, projectId = "p"), null))
        assertEquals(ws2, ProjectMoveRules.destinationSpace(moved, HistoryProject(id = "x", spaceId = ws2)))
    }

    private fun l(vararg p: Pair<String, String?>): List<Pair<String, String?>> = p.toList()

    private fun TestScope.flow(
        other: Boolean?, log: MutableList<Pair<String, String?>>, fail: Boolean = false,
    ) = ProjectMoveFlow(
        this, audience = { other },
        perform = { cv, pid -> log += cv.id to pid; if (fail) error("boom"); cv.copy(projectId = pid, spaceId = if (pid == "pw") ws else null) },
        projectName = { it?.name }, onError = { log += "error" to it.message },
    )

    @Test fun moveWithinASpaceIsImmediateAndLeavesAnUndo() = runTest {
        val log = mutableListOf<Pair<String, String?>>()
        val f = flow(true, log)
        val cv = HistoryConversation(id = "c", projectId = "p1")
        f.request(cv, HistoryProject(id = "p2", name = "Casa")); advanceUntilIdle()
        assertEquals(l("c" to "p2"), log)
        assertNull(f.pending.value)
        val n = assertNotNull(f.notice.value)
        assertEquals("Casa", n.projectName); assertEquals("p1", n.previousProjectId)
        f.undo(); advanceUntilIdle()
        assertEquals(l("c" to "p2", "c" to "p1"), log)
        assertNull(f.notice.value)
    }

    @Test fun intoASpaceWithOthersAsksFirstAndCancelMovesNothing() = runTest {
        val log = mutableListOf<Pair<String, String?>>()
        val f = flow(true, log)
        val cv = HistoryConversation(id = "c")
        val target = HistoryProject(id = "pw", name = "Acme", spaceId = ws)
        f.request(cv, target); advanceUntilIdle()
        val p = assertNotNull(f.pending.value)
        assertEquals(ws, p.spaceId); assertFalse(p.narrowing)
        assertTrue(log.isEmpty())
        f.cancel(); advanceUntilIdle()
        assertTrue(log.isEmpty() && f.pending.value == null)
        f.request(cv, target); advanceUntilIdle(); f.confirm(); advanceUntilIdle()
        assertEquals(l("c" to "pw"), log)
        // Undo of a cross-space move asks nothing and goes back to «no project» (the server returns it to Personal)
        f.undo(); advanceUntilIdle()
        assertEquals(l("c" to "pw", "c" to null), log)
        assertNull(f.pending.value)
    }

    @Test fun aSpaceOfOneMovesAtOnceAndAFailureIsReportedWithoutAnUndo() = runTest {
        val log = mutableListOf<Pair<String, String?>>()
        flow(false, log).request(HistoryConversation(id = "c"), HistoryProject(id = "pw", spaceId = ws)); advanceUntilIdle()
        assertEquals(l("c" to "pw"), log)
        val bad = mutableListOf<Pair<String, String?>>()
        val f = flow(false, bad, fail = true)
        f.request(HistoryConversation(id = "c"), HistoryProject(id = "pw", spaceId = ws)); advanceUntilIdle()
        assertEquals("error", bad.last().first); assertNull(f.notice.value)
    }
}
