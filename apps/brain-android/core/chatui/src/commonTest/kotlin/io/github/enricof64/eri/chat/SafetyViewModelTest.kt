// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.SafetyViewModel
import io.github.enricof64.eri.chat.data.SafetySource
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.safety.SafetyValues
import io.github.enricof64.eri.shared.safety.SafetyView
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
import kotlin.test.assertTrue

private class FakeSafety : SafetySource {
    var view = SafetyView()
    var refuse: BrainApiException? = null
    val sent = mutableListOf<Pair<String, Any>>()
    override suspend fun get() = view
    override suspend fun set(field: String, value: Any): SafetyView {
        sent += field to value
        refuse?.let { throw it }
        view = SafetyView(settings = when (field) {
            "relaxed" -> view.settings.copy(relaxed = value as Boolean)
            "default_autonomy" -> view.settings.copy(defaultAutonomy = value as String)
            "known_hosts_extra" -> view.settings.copy(knownHostsExtra = (value as List<*>).map { it.toString() })
            "own_toolchain" -> view.settings.copy(ownToolchain = (value as List<*>).map { it.toString() })
            else -> view.settings
        })
        return view
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class SafetyViewModelTest {
    private val source = FakeSafety()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = SafetyViewModel(source) { it.message ?: "error" }

    @Test fun oneFieldAtATimeAndTheServersViewComesBack() = runTest {
        val v = vm()
        v.refresh()
        v.setRelaxed(false)
        assertEquals(listOf<Pair<String, Any>>("relaxed" to false), source.sent)
        assertEquals(false, v.state.value.view.settings.relaxed)
        v.setTool("go", false)
        assertEquals("own_toolchain", source.sent.last().first)
        assertTrue("go" !in v.state.value.view.settings.ownToolchain && "pytest" in v.state.value.view.settings.ownToolchain)
        v.setAutonomy("plan")
        assertEquals("plan", v.state.value.view.settings.defaultAutonomy)
    }

    @Test fun hostsAreCheckedBeforeTheRequest() = runTest {
        val v = vm()
        v.refresh()
        var bad = emptyList<String>()
        v.saveHosts("localhost\ndocs.example.org") { bad = it }
        assertEquals(listOf("localhost"), bad)
        assertTrue(source.sent.isEmpty())
        v.saveHosts("Docs.Example.org") { bad = it }
        assertEquals(listOf<Pair<String, Any>>("known_hosts_extra" to listOf("docs.example.org")), source.sent)
    }

    @Test fun aRefusalIsANoticeAndTheViewIsReadAgain() = runTest {
        val seen = mutableListOf<String>()
        val v = vm()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { v.notices.collect { seen += it } }
        v.refresh()
        source.refuse = BrainApiException(403, "safety.not_allowed", "not from this client")
        v.setRelaxed(false)
        assertTrue(seen.contains("not from this client"))
        assertEquals(true, v.state.value.view.settings.relaxed)         // unchanged
        assertEquals(false, v.state.value.busy)
    }
}
