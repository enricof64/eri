// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.RemoteItem
import io.github.enricof64.eri.tasks.ui.ProjectTasks
import io.github.enricof64.eri.tasks.ui.ProjectTasksRemote
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The «Tasks» section of a project page: what it asks, what it files, what it does when the server is away. */
@OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
class ProjectTasksTest {
    private class Fake : ProjectTasksRemote {
        val rows = mutableListOf<RemoteItem>()
        val added = mutableListOf<Pair<String, String>>()
        val done = mutableListOf<String>()
        var fail: BrainApiException? = null
        override suspend fun open(projectId: String): List<RemoteItem> {
            fail?.let { throw it }
            return rows.toList()
        }
        override suspend fun add(projectId: String, title: String) {
            fail?.let { throw it }
            added += projectId to title
            rows += RemoteItem(id = "task:n${rows.size}", type = "task", title = title)
        }
        override suspend fun complete(item: RemoteItem) {
            fail?.let { throw it }
            done += item.id
            rows.removeAll { it.id == item.id }
        }
    }

    private fun item(n: Int) = RemoteItem(id = "task:r$n", type = "task", title = "T$n", listId = "L", taskId = "$n")

    @Test fun loadsTheOpenTasksOfTheProject() = runTest {
        val f = Fake().apply { rows += item(1); rows += item(2) }
        val m = ProjectTasks(f, "pr_a", TestScope(testScheduler))
        m.load(); advanceUntilIdle()
        assertEquals(listOf("T1", "T2"), m.ui.value.items.map { it.title })
        assertEquals(true, m.ui.value.loaded)
        assertNull(m.ui.value.error)
    }

    @Test fun addFilesUnderTheProjectAndRereadsTheServersList() = runTest {
        val f = Fake()
        val m = ProjectTasks(f, "pr_a", TestScope(testScheduler))
        m.load(); advanceUntilIdle()
        m.add("  Call Anna  "); advanceUntilIdle()
        assertEquals(listOf("pr_a" to "Call Anna"), f.added)
        assertEquals(listOf("Call Anna"), m.ui.value.items.map { it.title })
        m.add("   "); advanceUntilIdle()
        assertEquals(1, f.added.size)                        // a blank title files nothing
    }

    @Test fun completeRemovesAtOnceAndRereadsOnFailure() = runTest {
        val f = Fake().apply { rows += item(1); rows += item(2) }
        val m = ProjectTasks(f, "pr_a", TestScope(testScheduler))
        m.load(); advanceUntilIdle()
        m.complete(m.ui.value.items[0]); advanceUntilIdle()
        assertEquals(listOf("task:r1"), f.done)
        assertEquals(listOf("T2"), m.ui.value.items.map { it.title })
        f.fail = BrainApiException(412, "tasks.conflict", "changed")
        m.complete(m.ui.value.items[0]); advanceUntilIdle()
        assertEquals("tasks.conflict", m.ui.value.error)      // the row is read again from the server, not lost silently
    }

    @Test fun anOfflineServerLeavesAQuietErrorNotACrash() = runTest {
        val f = Fake().apply { fail = BrainApiException(0, "network", "down") }
        val m = ProjectTasks(f, "pr_a", TestScope(testScheduler))
        m.load(); advanceUntilIdle()
        assertEquals("network", m.ui.value.error)
        assertEquals(false, m.ui.value.loaded)
        f.fail = null
        m.load(); advanceUntilIdle()
        assertNull(m.ui.value.error)
        assertEquals(true, m.ui.value.loaded)
    }
}
