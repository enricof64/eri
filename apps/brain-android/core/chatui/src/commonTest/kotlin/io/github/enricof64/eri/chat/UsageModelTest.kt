// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.usage.UsageModel
import io.github.enricof64.eri.chat.usage.UsageSource
import io.github.enricof64.eri.shared.history.UsageReport
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class UsageModelTest {
    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    @Test fun eachChoiceReloadsWithTheNewParameters() = runTest {
        val asked = mutableListOf<Triple<Int, String, String>>()
        val m = UsageModel(UsageSource { d, g, s -> asked += Triple(d, g, s); UsageReport(days = d, group = g, scope = s) }, this) { it.message ?: "" }
        m.load(); advanceUntilIdle()
        m.setDays(7); m.setGroup("model"); m.setScope("system"); advanceUntilIdle()
        assertEquals(listOf(Triple(30, "day", "me"), Triple(7, "day", "me"), Triple(7, "model", "me"), Triple(7, "model", "system")), asked)
        assertEquals("model", m.state.value.report?.group)
        assertFalse(m.state.value.loading)
    }

    @Test fun aServerWithoutThePageSaysSoWithoutAnError() = runTest {
        val m = UsageModel(UsageSource { _, _, _ -> null }, this) { it.message ?: "" }
        m.load(); advanceUntilIdle()
        assertTrue(m.state.value.unavailable)
        assertNull(m.state.value.error)
    }

    @Test fun aFailureKeepsWhatWasShownAndNamesTheCause() = runTest {
        var fail = false
        val m = UsageModel(UsageSource { _, _, _ -> if (fail) throw BrainApiException(500, "boom", "down") else UsageReport(days = 30) }, this) { "cause: ${it.message}" }
        m.load(); advanceUntilIdle()
        fail = true
        m.setDays(90); advanceUntilIdle()
        assertNotNull(m.state.value.report)
        assertTrue(m.state.value.error!!.startsWith("cause:"))
        assertFalse(m.state.value.unavailable)
    }

    @Test fun theMetricStaysTheOneThePersonChose() = runTest {
        val m = UsageModel(UsageSource { _, _, _ -> UsageReport() }, this) { "" }
        assertNull(m.state.value.tokensMetric)
        m.setTokensMetric(false)
        assertEquals(false, m.state.value.tokensMetric)
    }
}
