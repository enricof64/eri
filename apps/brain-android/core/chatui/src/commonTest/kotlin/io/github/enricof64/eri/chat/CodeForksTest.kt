// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeNotice
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.shared.history.CodeFork
import io.github.enricof64.eri.shared.history.CodeForkCleanup
import io.github.enricof64.eri.shared.history.CodeForkList
import io.github.enricof64.eri.shared.history.CodeForkOutcome
import io.github.enricof64.eri.shared.history.CodeForks
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.CodeProjectList
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// SPEC §86, the picker's local forks. Fictional project «Acme Care».
@OptIn(ExperimentalCoroutinesApi::class)
class CodeForksTest {
    private val merged = CodeFork("wt-login", "wt-login", branch = "feat/login", state = "merged", cleanable = true,
        lastCommit = 1_000L, ahead = 2, behind = 5, dirty = false)
    private val dirty = CodeFork("wt-notes", "wt-notes", branch = "feat/notes", state = "merged", dirty = true,
        blocked = listOf("dirty"), lastCommit = 3_000L)
    private val active = CodeFork("wt-wip", "wt-wip", branch = "feat/wip", state = "active", lastCommit = 9_000L,
        blocked = listOf("not_merged"))
    private val old = CodeFork("wt-old", "wt-old", state = "abandoned", lastCommit = 10L, blocked = listOf("not_merged"))

    inner class Forky : io.github.enricof64.eri.chat.code.CodeSource by FakeCode() {
        val loads = mutableListOf<Pair<String, Boolean>>()
        val cleans = mutableListOf<Pair<String, List<String>>>()
        var fail = false
        override suspend fun projects() = CodeProjectList(results = listOf(
            CodeProject("acme-care", git = true, kind = "repo", branch = "main", forks = 4),
            CodeProject("notes", git = false)))
        override suspend fun catalog() = io.github.enricof64.eri.shared.history.CodeCatalog(projects = projects().results)
        override suspend fun forks(project: String, fresh: Boolean): CodeForkList {
            loads += project to fresh
            if (fail) throw BrainApiException(403, "code.forbidden", "owner only")
            return CodeForkList(project = project, forks = listOf(old, active, merged, dirty))
        }
        override suspend fun cleanForks(project: String, paths: List<String>): CodeForkCleanup {
            cleans += project to paths
            return CodeForkCleanup(removed = listOf(CodeForkOutcome("wt-login")),
                skipped = listOf(CodeForkOutcome("wt-notes", listOf("dirty"))))
        }
    }

    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    @Test fun rulesSortCountAndExplain() {
        val rows = CodeForks.sorted(listOf(old, active, merged, dirty))
        assertEquals(listOf("wt-notes", "wt-login", "wt-wip", "wt-old"), rows.map { it.path })
        assertEquals(listOf("wt-login"), CodeForks.cleanable(rows).map { it.path })
        assertEquals(2, CodeForks.count(rows, "merged"))
        assertEquals("↑2 ↓5", CodeForks.aheadBehind(merged))
        assertNull(CodeForks.aheadBehind(old))
        assertEquals(listOf("dirty"), CodeForks.keptBecause(dirty))
        assertEquals(emptyList(), CodeForks.keptBecause(active))
        assertEquals(1L, CodeForks.ageDays(merged, 1_000L + 86_400L + 5))
    }

    @Test fun theChipOpensTheListOnce() = runTest {
        val src = Forky()
        val vm = CodeViewModel(src, { it.message ?: "?" })
        vm.newSession()
        assertEquals(4, vm.state.value.form!!.projects.first().forks)
        vm.toggleForks("acme-care")
        val p = vm.state.value.form!!.forks["acme-care"]!!
        assertTrue(p.open)
        assertEquals(4, p.data!!.forks.size)
        vm.toggleForks("acme-care")
        assertFalse(vm.state.value.form!!.forks["acme-care"]!!.open)
        vm.toggleForks("acme-care")
        assertEquals(listOf("acme-care" to false), src.loads)
    }

    @Test fun cleanupAsksTheServerThenReloads() = runTest {
        val src = Forky()
        val vm = CodeViewModel(src, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.newSession()
        vm.toggleForks("acme-care")
        vm.cleanForks("acme-care", "wt-login")
        vm.cleanForks("acme-care", null)
        assertEquals(listOf("acme-care" to listOf("wt-login"), "acme-care" to emptyList()), src.cleans)
        assertEquals(CodeNotice.ForksCleaned(1, 1, 0), notices.first())
        assertEquals("acme-care" to true, src.loads.last())
        assertFalse(vm.state.value.form!!.forks["acme-care"]!!.busy)
        job.cancel()
    }

    @Test fun aRefusedListSaysWhy() = runTest {
        val src = Forky().apply { fail = true }
        val vm = CodeViewModel(src, { it.message ?: "?" })
        vm.newSession()
        vm.toggleForks("acme-care")
        assertEquals("owner only", vm.state.value.form!!.forks["acme-care"]!!.error)
    }

    @Test fun cleanupWithoutAnOpenListDoesNothing() = runTest {
        val src = Forky()
        val vm = CodeViewModel(src, { it.message ?: "?" })
        vm.newSession()
        vm.cleanForks("acme-care", null)
        assertTrue(src.cleans.isEmpty())
    }
}
