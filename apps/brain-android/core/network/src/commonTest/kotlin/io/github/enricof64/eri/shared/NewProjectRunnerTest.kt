// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.NewProjectRequest
import io.github.enricof64.eri.shared.history.NewProjectResult
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.net.NewProjectRunner
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** SPEC §112: the client flow without UI (send, follow, send again for the first session). */
class NewProjectRunnerTest {
    private val card = ApprovalCard(id = "ap1", status = "pending", canApprove = true, nonce = "n".repeat(32))

    private fun runner(posts: MutableList<NewProjectRequest>, postAnswers: ArrayDeque<NewProjectResult>,
                       statusAnswers: ArrayDeque<NewProjectResult>) =
        NewProjectRunner({ posts += it; postAnswers.removeFirst() }, { statusAnswers.removeFirst() }, pollMs = 0)

    @Test fun followsTheApprovalThenSendsAgainForTheSession() = runTest {
        val posts = mutableListOf<NewProjectRequest>()
        val seen = mutableListOf<String>()
        val req = NewProjectRequest(kind = "fork", sourceUrl = "https://github.test/acme/tool", connectionId = "gh1",
            openSession = true, task = "Read the plan")
        val end = runner(posts,
            ArrayDeque(listOf(NewProjectResult("np1", "approval_pending", approval = card),
                NewProjectResult("np1", "done", sessionId = "s1"))),
            ArrayDeque(listOf(NewProjectResult("np1", "approval_pending"), NewProjectResult("np1", "running"),
                NewProjectResult("np1", "done")))).run(req) { seen += it.status }
        assertEquals(listOf("approval_pending", "approval_pending", "running", "done", "done"), seen)
        assertEquals("s1", end.sessionId)
        assertEquals(listOf(req, req), posts)
    }

    @Test fun workSpaceAndNoSessionStopAtDone() = runTest {
        val posts = mutableListOf<NewProjectRequest>()
        val req = NewProjectRequest(kind = "local", name = "notes", spaceId = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", openSession = true)
        val end = runner(posts, ArrayDeque(listOf(NewProjectResult("np2", "done"))), ArrayDeque()).run(req) {}
        assertEquals("done", end.status)
        assertNull(end.sessionId)
        assertEquals(1, posts.size)
    }

    @Test fun errorEndsTheFlowWithItsMessage() = runTest {
        val posts = mutableListOf<NewProjectRequest>()
        val end = runner(posts, ArrayDeque(listOf(NewProjectResult("np3", "running"))),
            ArrayDeque(listOf(NewProjectResult("np3", "error", error = "code.forge_scope: no permission"))))
            .run(NewProjectRequest(kind = "scratch", name = "app", connectionId = "gh1")) {}
        assertEquals("error", end.status)
        assertEquals("code.forge_scope: no permission", end.error)
    }
}
