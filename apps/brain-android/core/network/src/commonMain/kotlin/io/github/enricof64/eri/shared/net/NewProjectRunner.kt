// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.history.NewProjectRequest
import io.github.enricof64.eri.shared.history.NewProjectResult
import kotlinx.coroutines.delay

/**
 * The flow of SPEC §112, without UI: send the request, follow it while it waits for the
 * approval or runs, and — for a personal project that asked for its first session — send
 * the same request once more when it is done (the server never duplicates anything).
 */
class NewProjectRunner(
    private val post: suspend (NewProjectRequest) -> NewProjectResult,
    private val status: suspend (String) -> NewProjectResult,
    private val pollMs: Long = 2_000,
    private val maxPolls: Int = 300,
) {
    suspend fun run(req: NewProjectRequest, onUpdate: (NewProjectResult) -> Unit): NewProjectResult {
        var r = post(req)
        onUpdate(r)
        var n = 0
        while (r.status in WAITING && n++ < maxPolls) {
            delay(pollMs)
            val prev = r
            r = status(r.key).let { if (it.approval == null) it.copy(approval = prev.approval) else it }
            onUpdate(r)
        }
        if (r.status == "done" && req.openSession && r.sessionId == null && req.spaceId?.startsWith("ws_") != true) {
            r = post(req)
            onUpdate(r)
        }
        return r
    }

    companion object {
        val WAITING = setOf("new", "approval_pending", "running")
    }
}
