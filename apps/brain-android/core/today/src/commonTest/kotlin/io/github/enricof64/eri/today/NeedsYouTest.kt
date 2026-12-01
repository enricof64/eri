// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import io.github.enricof64.eri.shared.needsyou.NeedsYouAction
import io.github.enricof64.eri.shared.needsyou.NeedsYouItem
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class NeedsYouTest {
    private val job = SupervisorJob()
    @AfterTest fun stop() { job.cancel() }

    private fun item(id: String, title: String = "Title $id", severity: String = "normal") =
        NeedsYouItem(id = id, kind = "approval", title = title, since = 1, severity = severity, action = NeedsYouAction(target = "approvals", id = id))

    private fun card(count: Int, vararg ids: String, degraded: List<String> = emptyList()) =
        NeedsYou(count = count, items = ids.map { item(it) }, degraded = degraded)

    private class Fake : TodayBackend {
        var answer: Result<NeedsYou?> = Result.success(null)
        override suspend fun day(): AgendaWidgetDay = AgendaWidgetDay(date = "2026-11-19")
        override suspend fun setTaskDone(id: String, done: Boolean) {}
        override suspend fun needsYou(): NeedsYou? = answer.getOrThrow()
    }

    private fun TestScope.controller(b: TodayBackend) = TodayController(b, CoroutineScope(StandardTestDispatcher(testScheduler) + job), nowSec = { 1_000L })

    @Test fun theCardIsLoadedBesideTheDayAndCleared() = runTest {
        val b = Fake().apply { answer = Result.success(card(1, "a")) }
        val c = controller(b)
        assertNull(c.extras.value.needsYou)
        c.refresh(); advanceUntilIdle()
        assertEquals(card(1, "a"), c.extras.value.needsYou)
        b.answer = Result.success(null)                                             // the server stopped offering it: gone
        c.refresh(); advanceUntilIdle()
        assertNull(c.extras.value.needsYou)
    }

    @Test fun aFailedReadKeepsTheCardAndNeverBreaksTheDay() = runTest {
        val b = Fake().apply { answer = Result.success(card(2, "a", "b")) }
        val c = controller(b)
        c.refresh(); advanceUntilIdle()
        b.answer = Result.failure(BrainApiException(0, "network", "offline"))
        c.refresh(); advanceUntilIdle()
        assertEquals(card(2, "a", "b"), c.extras.value.needsYou)
        assertTrue(c.state.value is TodayUi.Loaded)
    }

    @Test fun anOldBackendWithoutTheCardLeavesTodayAsItWas() = runTest {
        val c = controller(object : TodayBackend {
            override suspend fun day() = AgendaWidgetDay(date = "2026-11-19")
            override suspend fun setTaskDone(id: String, done: Boolean) {}
        })
        c.refresh(); advanceUntilIdle()
        assertNull(c.extras.value.needsYou)
        assertTrue(c.state.value is TodayUi.Loaded)
    }
}
