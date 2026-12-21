// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.AutoProjectMemory
import io.github.enricof64.eri.chat.ui.ProjectMemorySource
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.model.MemoryItem
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** A work project's memory never goes through the person's own memories (SPEC §812.5). */
class ProjectMemoryRoutingTest {
    private class Src(val tag: String, val ro: Boolean = false) : ProjectMemorySource {
        val calls = mutableListOf<String>()
        override suspend fun list(p: HistoryProject) = listOf(MemoryItem(id = tag, memory = tag))
        override suspend fun update(id: String, text: String) { calls += "update:$id" }
        override suspend fun delete(id: String) { calls += "delete:$id" }
        override suspend fun update(p: HistoryProject, id: String, text: String) { calls += "update:${p.id}:$id" }
        override fun readOnly(p: HistoryProject) = ro
    }

    private val work = HistoryProject("f1", name = "Acme", spaceId = "ws_1", brainProjectId = "pr_1")
    private val personal = HistoryProject("f2", name = "Garden")

    @Test fun aWorkProjectReadsItsOwnScopeAndAPersonalOneThePersonsMemories() = runTest {
        val mine = Src("personal"); val shared = Src("work", ro = true)
        val auto = AutoProjectMemory(mine, shared)
        assertEquals("work", auto.list(work).single().id)
        assertEquals("personal", auto.list(personal).single().id)
        assertTrue(auto.readOnly(work)); assertTrue(!auto.readOnly(personal))
        auto.update(work, "m1", "x")
        assertEquals(listOf("update:f1:m1"), shared.calls)
        assertTrue(mine.calls.isEmpty())
    }
}
