// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.FinanceController
import io.github.enricof64.eri.brainshell.sections.FinancePeriod
import io.github.enricof64.eri.brainshell.sections.HEALTH_DAYS
import io.github.enricof64.eri.brainshell.sections.HealthController
import io.github.enricof64.eri.brainshell.sections.LifeBackend
import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.brainshell.sections.SystemController
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.SystemStatus
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull

@OptIn(ExperimentalCoroutinesApi::class)
class LifeControllersTest {
    private class Fake : LifeBackend {
        val financeDays = mutableListOf<Int>()
        var healthLimit = 0
        var integrationsFail = false
        var fail: Exception? = null
        override suspend fun finance(days: Int): Finance { fail?.let { throw it }; financeDays += days; return Finance(total = days.toDouble()) }
        override suspend fun health(limit: Int): Health { healthLimit = limit; return Health() }
        override suspend fun system() = SystemStatus(null, emptyList(), null, null, emptyList(), null, emptyMap())
        override suspend fun integrations(): Integrations? =
            if (integrationsFail) throw IllegalStateException("no") else Integrations(1, null, emptyList(), emptyList())
    }

    private fun TestScope.scope() = TestScope(StandardTestDispatcher(testScheduler))

    @Test fun financeAsksTheDefaultPeriodOnceAndKeepsAnswerPerPeriod() = runTest {
        val f = Fake(); val c = FinanceController(f, this)
        c.start(); c.start(); testScheduler.advanceUntilIdle()
        assertEquals(listOf(183), f.financeDays)
        c.setPeriod(FinancePeriod.M1); testScheduler.advanceUntilIdle()
        c.setPeriod(FinancePeriod.M6); testScheduler.advanceUntilIdle() // cached: no call
        assertEquals(listOf(183, 31), f.financeDays)
        assertEquals(183.0, ((c.state.value.data as Load.Loaded).value).total)
    }

    @Test fun financeFailureWithNothingOnScreenFailsAndKeepsRowsOtherwise() = runTest {
        val f = Fake(); val c = FinanceController(f, this)
        f.fail = IllegalStateException("x")
        c.start(); testScheduler.advanceUntilIdle()
        assertIs<Load.Failed>(c.state.value.data)
        f.fail = null; c.reload(); testScheduler.advanceUntilIdle()
        f.fail = IllegalStateException("x"); c.reload(); testScheduler.advanceUntilIdle()
        assertIs<Load.Loaded<Finance>>(c.state.value.data)
    }

    @Test fun financeResetDropsTheCache() = runTest {
        val f = Fake(); val c = FinanceController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        c.reset(); testScheduler.advanceUntilIdle()
        assertEquals(listOf(183, 183), f.financeDays)
    }

    @Test fun financePreviewShowsTheSample() = runTest {
        val c = FinanceController(Fake(), this)
        c.preview(Finance(total = 5.0))
        assertEquals(5.0, ((c.state.value.data as Load.Loaded).value).total)
    }

    @Test fun healthAsksTheLongHistory() = runTest {
        val f = Fake(); val c = HealthController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        assertEquals(HEALTH_DAYS, f.healthLimit)
        assertIs<Load.Loaded<Health>>(c.state.value)
    }

    @Test fun systemIntegrationsFailQuietly() = runTest {
        val f = Fake(); val c = SystemController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        assertIs<Integrations>(c.integrations.value)
        f.integrationsFail = true; c.reload(); testScheduler.advanceUntilIdle()
        assertNull(c.integrations.value)
        assertIs<Load.Loaded<SystemStatus>>(c.state.value)
    }
}
