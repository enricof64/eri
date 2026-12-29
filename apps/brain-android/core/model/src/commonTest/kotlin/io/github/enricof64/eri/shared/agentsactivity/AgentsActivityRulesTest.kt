// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.agentsactivity

import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class AgentsActivityRulesTest {
    private fun row(id: String, state: String) = ActivityRow(id = id, name = "Nova $id", state = state)

    @Test fun parsesTheContractAndToleratesMissingFields() {
        val a = BrainJson.decodeFromString(AgentsActivity.serializer(),
            """{"rows":[{"kind":"crew","id":"t1","name":"Weekly review","state":"working","step_count":3,"since":10.5,"open":{"route":"/v1/crews/runs/t1"},"extra":1},{"id":"x"}],"degraded":["mail"],"at":1}""")
        assertEquals(2, a.rows.size)
        assertEquals(listOf("crew", 3, "/v1/crews/runs/t1"), listOf(a.rows[0].kind, a.rows[0].stepCount, a.rows[0].open.route))
        assertEquals(listOf("agent", "idle"), listOf(a.rows[1].kind, a.rows[1].state))
        assertEquals(listOf("mail"), a.degraded)
    }

    @Test fun splitListsLiveRowsAndCountsTheQuietOnes() {
        val s = AgentsActivityRules.split(AgentsActivity(listOf(row("1", "working"), row("2", "waiting"), row("3", "failed"),
            row("4", "paused"), row("5", "idle"), row("", "working"))))
        assertEquals(listOf("1", "2", "3"), s.live.map { it.id })
        assertEquals(2, s.quiet)
    }

    @Test fun busyOnlyWhenSomethingRunsOrWaits() {
        assertFalse(AgentsActivityRules.busy(null))
        assertFalse(AgentsActivityRules.busy(AgentsActivity(listOf(row("1", "idle"), row("2", "failed")))))
        assertTrue(AgentsActivityRules.busy(AgentsActivity(listOf(row("1", "waiting")))))
    }

    @Test fun aFailedReadKeepsWhatWasShown() {
        val shown = AgentsActivity(listOf(row("1", "working")))
        assertEquals(shown, AgentsActivityRules.afterRead(shown, Result.failure(RuntimeException("x"))))
        assertEquals(null, AgentsActivityRules.afterRead(shown, Result.success(null)))
    }
}
