// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.crews.Crew
import io.github.enricof64.eri.shared.crews.CrewList
import io.github.enricof64.eri.shared.crews.CrewRun
import io.github.enricof64.eri.shared.crews.CrewState
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class CrewsTest {
    private val list = """{"crews":[{"id":"cr_0123456789ab","name":"Coding","autonomy":"full_auto","max_parallel":2,
        "slots":[{"id":"planner","kind":"chat","agent":"a1"},{"id":"writer","kind":"coding","human_gate":true}],
        "flow":{"type":"review_loop","steps":["planner","writer"],"max_rounds":2},
        "auto_confirm":{"needed":true,"confirmed":false,"by":null,"at":null},"something":"new"}]}"""

    @Test
    fun parsesTheCrewListAndIgnoresWhatItDoesNotKnow() {
        val c = BrainJson.decodeFromString(CrewList.serializer(), list).crews.single()
        assertEquals("Coding", c.name)
        assertEquals(listOf("planner", "writer"), c.slots.map { it.id })
        assertTrue(c.slots[1].humanGate)
        assertTrue(CrewState.needsConfirm(c))
        assertFalse(CrewState.needsConfirm(c.copy(autoConfirm = c.autoConfirm.copy(confirmed = true))))
    }

    @Test
    fun aRunShowsMembersInOrderTheLeadLastAndTheGateOnlyWhileOpen() {
        val crew: Crew = BrainJson.decodeFromString(CrewList.serializer(), list).crews.single()
        val run = BrainJson.decodeFromString(CrewRun.serializer(), """{"job":{"status":"running"},"gate_open":true,
            "progress":{"slots":{"planner":{"state":"done","steps":2,"text":"plan"},"writer":{"state":"awaiting_human","text":"diff"}},
            "gate":{"slot":"writer","output":"diff","since":1700000000.5},"direct":[{"slot":"planner","text":"hi","reply":"yo"}],"round":1}}""")
        val rows = CrewState.rows(crew, run)
        assertEquals(listOf("planner", "writer", "lead"), rows.map { it.id })
        assertEquals(listOf("done", "awaiting_human", "waiting"), rows.map { it.state })
        assertEquals(listOf(true, false, false), rows.map { it.chat })            // only a chat member can be written to from the app
        assertEquals("yo", rows[0].direct.single().reply)
        assertEquals("writer", CrewState.gate(run)?.slot)
        assertEquals(1700000000.5, CrewState.gate(run)?.since)
        assertNull(CrewState.gate(run.copy(gateOpen = false)))
        assertFalse(CrewState.finished(run))
        assertTrue(CrewState.finished(run.copy(job = run.job.copy(status = "done"))))
        assertEquals(listOf("waiting", "waiting", "waiting"), CrewState.rows(crew, null).map { it.state })
    }

    @Test
    fun anOldOrEmptyAnswerIsTamed() {
        assertEquals(0, BrainJson.decodeFromString(CrewList.serializer(), "{}").crews.size)
        assertEquals("queued", BrainJson.decodeFromString(CrewRun.serializer(), "{}").job.status)
    }
}
