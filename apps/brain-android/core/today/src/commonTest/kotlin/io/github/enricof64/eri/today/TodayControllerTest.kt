// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetTask
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CompletableDeferred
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
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class TodayControllerTest {
    private val job = SupervisorJob()
    @AfterTest fun stop() { job.cancel() }

    private class Fake : TodayBackend {
        val days = ArrayDeque<Result<AgendaWidgetDay>>()
        var gate: CompletableDeferred<Unit>? = null
        var calls = 0
        val ticks = mutableListOf<Pair<String, Boolean>>()
        var tickError: Exception? = null
        var weatherAnswer: Result<Weather?> = Result.success(null)
        var journalAnswer: Result<JournalEntry?> = Result.success(null)
        override suspend fun weather(): Weather? = weatherAnswer.getOrThrow()
        override suspend fun journal(): JournalEntry? = journalAnswer.getOrThrow()
        override suspend fun day(): AgendaWidgetDay { calls++; gate?.await(); return days.removeFirst().getOrThrow() }
        override suspend fun setTaskDone(id: String, done: Boolean) { tickError?.let { throw it }; ticks += id to done }
    }

    private var clock = 1_000L
    private fun TestScope.controller(b: Fake) =
        TodayController(b, CoroutineScope(StandardTestDispatcher(testScheduler) + job), nowSec = { clock })

    private val day = AgendaWidgetDay(date = "2026-11-16", tasks = listOf(AgendaWidgetTask("t1", "Pay")))

    @Test fun loadsThenShowsTheDay() = runTest {
        val b = Fake().apply { days += Result.success(day) }
        val c = controller(b)
        assertIs<TodayUi.Loading>(c.state.value)
        c.refreshIfStale(); advanceUntilIdle()
        val s = assertIs<TodayUi.Loaded>(c.state.value)
        assertEquals(day, s.day); assertEquals(1_000L, s.loadedAtSec)
    }

    @Test fun aFailureWithoutADayIsAFailedStateAndAuthIsKept() = runTest {
        val b = Fake().apply {
            days += Result.failure(BrainApiException(401, "unauthorized", "no"))
            days += Result.failure(BrainApiException(0, "network", "offline"))
        }
        val c = controller(b)
        c.refreshIfStale(); advanceUntilIdle()
        assertEquals(TodayUi.Failed(ErrorKind.AUTH), c.state.value)
        c.refresh(); advanceUntilIdle()
        assertEquals(TodayUi.Failed(ErrorKind.OFFLINE), c.state.value)
    }

    @Test fun aFailedRefreshKeepsTheOldDayAndSaysWhy() = runTest {
        val b = Fake().apply { days += Result.success(day); days += Result.failure(BrainApiException(0, "network", "offline")) }
        val c = controller(b)
        c.refresh(); advanceUntilIdle()
        c.refresh(); advanceUntilIdle()
        val s = assertIs<TodayUi.Loaded>(c.state.value)
        assertEquals(day, s.day); assertEquals(ErrorKind.OFFLINE, s.refreshError); assertFalse(s.refreshing)
    }

    @Test fun freshDataIsNotReloadedStaleDataIs() = runTest {
        val b = Fake().apply { days += Result.success(day); days += Result.success(day.copy(date = "2026-11-17")) }
        val c = controller(b)
        c.refreshIfStale(); advanceUntilIdle()
        clock += 299; c.refreshIfStale(); advanceUntilIdle()
        assertEquals(1, b.calls)
        clock += 1; c.refreshIfStale(); advanceUntilIdle()
        assertEquals(2, b.calls)
        assertEquals("2026-11-17", (c.state.value as TodayUi.Loaded).day.date)
    }

    @Test fun aLoadInFlightIsNotStartedTwice() = runTest {
        val b = Fake().apply { gate = CompletableDeferred(); days += Result.success(day) }
        val c = controller(b)
        c.refreshIfStale(); advanceUntilIdle()
        c.refreshIfStale(); advanceUntilIdle()
        assertEquals(1, b.calls)
        b.gate!!.complete(Unit); advanceUntilIdle()
        assertIs<TodayUi.Loaded>(c.state.value)
    }

    @Test fun ticksAnswerAtOnceAndAReloadDropsThem() = runTest {
        val b = Fake().apply { days += Result.success(day); days += Result.success(day) }
        val c = controller(b)
        c.refresh(); advanceUntilIdle()
        c.toggleTask("t1")
        assertEquals(setOf("t1"), c.done.value)
        advanceUntilIdle()
        assertEquals(listOf("t1" to true), b.ticks)
        c.toggleTask("t1"); advanceUntilIdle()           // second tap reopens it
        assertEquals(listOf("t1" to true, "t1" to false), b.ticks)
        c.toggleTask("t1"); c.refresh(); advanceUntilIdle()
        assertTrue(c.done.value.isEmpty())
    }

    @Test fun aRefusedTickIsRevertedAndReported() = runTest {
        val b = Fake().apply { tickError = BrainApiException(500, "boom", "server said no") }
        val c = controller(b)
        c.toggleTask("t1"); advanceUntilIdle()
        assertTrue(c.done.value.isEmpty())
        assertEquals(ErrorKind.SERVER, c.taskError.value)
        c.consumeTaskError(); assertNull(c.taskError.value)
    }

    @Test fun aTaskWithoutAnIdCannotBeTicked() = runTest {
        val b = Fake()
        val c = controller(b)
        c.toggleTask(""); advanceUntilIdle()
        assertTrue(c.done.value.isEmpty()); assertTrue(b.ticks.isEmpty())
    }

    @Test fun theExtraCardsLoadBesideTheDayAndAFailingOneIsLeftOut() = runTest {
        val b = Fake().apply {
            days += Result.success(day)
            weatherAnswer = Result.success(Weather(place = "Home"))
            journalAnswer = Result.failure(BrainApiException(500, "boom", "x"))
        }
        val c = controller(b)
        c.refresh(); advanceUntilIdle()
        assertEquals("Home", c.extras.value.weather?.place)
        assertFalse(c.extras.value.journalLoaded, "a failed journal leaves its card out")
        assertNull(c.extras.value.finance)
        b.journalAnswer = Result.success(null)
        c.refresh(); advanceUntilIdle()
        assertTrue(c.extras.value.journalLoaded)
        assertNull(c.extras.value.journal)
    }
}
