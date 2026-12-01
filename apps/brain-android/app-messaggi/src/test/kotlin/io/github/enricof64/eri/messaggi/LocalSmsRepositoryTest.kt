// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.sms.LocalSmsRepository
import io.github.enricof64.eri.messaggi.data.sms.LocalSmsSettings
import io.github.enricof64.eri.messaggi.data.sms.ProviderChangeSource
import io.github.enricof64.eri.messaggi.data.sms.SmsProviderReader
import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runCurrent
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

private fun sms(n: Long, body: String = "hi", ts: Long = n * 1000, threadId: Long = 1) = LocalSmsMessage(
    id = "sms:$n", threadId = threadId, address = "+33612345678", key = "612345678", body = body, timestampMillis = ts, outgoing = false,
)

private class FakeReader : SmsProviderReader {
    var recent: List<LocalSmsMessage> = emptyList()
    val threads = HashMap<Long, List<LocalSmsMessage>>()
    var readCount = 0
    override fun readRecent(smsLimit: Int, mmsLimit: Int): List<LocalSmsMessage> { readCount++; return recent }
    override fun readThread(threadId: Long): List<LocalSmsMessage> = threads[threadId].orEmpty()
}

private class FakeChanges : ProviderChangeSource {
    var listener: (() -> Unit)? = null
    var registrations = 0
    override fun register(onChange: () -> Unit): () -> Unit { registrations++; listener = onChange; return { listener = null } }
    fun fire() = listener?.invoke()
}

private class FakeSettings(override var enabled: Boolean = false) : LocalSmsSettings

@OptIn(ExperimentalCoroutinesApi::class)
class LocalSmsRepositoryTest {
    private val scope = TestScope()
    private val dispatcher = StandardTestDispatcher(scope.testScheduler)
    private val reader = FakeReader()
    private val changes = FakeChanges()
    private var permission = true
    private val settings = FakeSettings()

    private fun repo() = LocalSmsRepository(scope, dispatcher, reader, changes, settings, { permission }, debounceMillis = 1000)

    @Test fun offByDefaultReadsNothingAndRegistersNothing() = scope.run {
        val r = repo()
        r.reevaluate()
        advanceUntilIdle()
        assertFalse(r.state.value.active)
        assertEquals(0, reader.readCount)
        assertEquals(0, changes.registrations)
        assertTrue(r.state.value.messages.isEmpty())
    }

    @Test fun enablingWithPermissionReadsAndObserves() = scope.run {
        reader.recent = listOf(sms(2), sms(1))
        val r = repo()
        r.setEnabled(true)
        advanceUntilIdle()
        assertTrue(r.state.value.active && r.state.value.loaded)
        assertEquals(listOf("sms:1", "sms:2"), r.state.value.messages.map { it.id }) // oldest first
        assertEquals(1, changes.registrations)
        assertTrue(settings.enabled)
    }

    @Test fun observerPathNewSmsAppearsAfterDebounceAndBurstsCoalesce() = scope.run {
        reader.recent = listOf(sms(1))
        val r = repo()
        r.setEnabled(true)
        advanceUntilIdle()
        val before = reader.readCount
        reader.recent = listOf(sms(1), sms(2, "new"))
        changes.fire(); changes.fire(); changes.fire() // a row written, then `read`/`seen` flipped...
        advanceTimeBy(500); runCurrent()
        assertEquals(1, r.state.value.messages.size) // still inside the debounce
        advanceTimeBy(1500); runCurrent()
        assertEquals(listOf("sms:1", "sms:2"), r.state.value.messages.map { it.id })
        assertEquals(before + 1, reader.readCount) // one read for the whole burst
    }

    @Test fun permissionDeniedNeverEnables() = scope.run {
        permission = false
        val r = repo()
        r.setEnabled(true) // the person flipped it but the system said no
        advanceUntilIdle()
        assertFalse(r.state.value.active)
        assertTrue(r.state.value.enabled && !r.state.value.permissionGranted)
        assertEquals(0, reader.readCount)
        assertEquals(0, changes.registrations)
    }

    @Test fun permissionRevokedDropsMessagesAndStopsObserving() = scope.run {
        reader.recent = listOf(sms(1))
        val r = repo()
        r.setEnabled(true)
        advanceUntilIdle()
        permission = false // revoked from system settings; noticed on the next foreground
        r.reevaluate()
        advanceUntilIdle()
        assertFalse(r.state.value.active)
        assertTrue(r.state.value.messages.isEmpty())
        assertEquals(null, changes.listener)
    }

    @Test fun disablingDropsTheMirror() = scope.run {
        reader.recent = listOf(sms(1))
        val r = repo()
        r.setEnabled(true)
        advanceUntilIdle()
        r.setEnabled(false)
        advanceUntilIdle()
        assertTrue(r.state.value.messages.isEmpty())
        assertFalse(settings.enabled)
    }

    @Test fun pauseStopsObservingButKeepsMessagesAndResumeCatchesUp() = scope.run {
        reader.recent = listOf(sms(1))
        val r = repo()
        r.setEnabled(true)
        advanceUntilIdle()
        r.pause()
        assertEquals(null, changes.listener)
        assertEquals(1, r.state.value.messages.size)
        reader.recent = listOf(sms(1), sms(2))
        r.reevaluate() // app foreground
        advanceUntilIdle()
        assertEquals(2, r.state.value.messages.size)
    }

    @Test fun openingAThreadBringsItsFullHistoryIn() = scope.run {
        reader.recent = listOf(sms(10, threadId = 7))
        reader.threads[7] = listOf(sms(1, threadId = 7), sms(10, threadId = 7))
        val r = repo()
        r.setEnabled(true)
        advanceUntilIdle()
        r.loadThread(7)
        advanceUntilIdle()
        assertEquals(listOf("sms:1", "sms:10"), r.state.value.messages.map { it.id })
    }

    @Test fun identicalReReadDoesNotRepublish() = scope.run {
        reader.recent = listOf(sms(1))
        val r = repo()
        r.setEnabled(true)
        advanceUntilIdle()
        val first = r.state.value
        changes.fire()
        advanceTimeBy(2500); runCurrent()
        assertTrue(first === r.state.value)
    }
}
