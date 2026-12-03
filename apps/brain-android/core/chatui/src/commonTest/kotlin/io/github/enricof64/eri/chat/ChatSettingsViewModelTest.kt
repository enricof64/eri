// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.settings.ApiChatSettingsSource
import io.github.enricof64.eri.chat.settings.ChatSettingsState
import io.github.enricof64.eri.chat.settings.ChatSettingsViewModel
import io.github.enricof64.eri.chat.settings.ContentLanguage
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull

class ChatSettingsViewModelTest {
    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    @Test fun loadFillsAllThreePartIndependently() = runTest {
        val source = TestSource()
        val vm = ChatSettingsViewModel(source, ::describe)
        vm.load()
        advanceUntilIdle()
        val state = vm.state.value
        assertNotNull(state.prefs)
        assertNotNull(state.integrations)
        assertNotNull(state.models)
    }

    @Test fun loadFailureOnOnePart() = runTest {
        val source = TestSource(integrationsError = true)
        val vm = ChatSettingsViewModel(source, ::describe)
        vm.load()
        advanceUntilIdle()
        val state = vm.state.value
        assertNotNull(state.prefs)
        assertNull(state.prefsError)
        assertNotNull(state.integrationsError)
        assertNull(state.integrations)
        assertNotNull(state.models)
    }

    @Test fun setIronicOptimisticUpdateAndRevert() = runTest {
        val prefs = ChatPrefs(showThinking = true, ironicTone = false)
        val source = TestSource(prefs = prefs)
        val vm = ChatSettingsViewModel(source, ::describe)
        vm.load()
        advanceUntilIdle()
        assertEquals(false, vm.state.value.prefs?.ironicTone)

        vm.setIronic(true)
        // Optimistic update
        assertEquals(true, vm.state.value.prefs?.ironicTone)
        advanceUntilIdle()
        // After save
        assertEquals(true, vm.state.value.prefs?.ironicTone)
        assertEquals(1, source.prefsSetCalls)
    }

    @Test fun setIronicRevertOnError() = runTest {
        val prefs = ChatPrefs(showThinking = true, ironicTone = false)
        val source = TestSource(prefs = prefs, setPrefsError = true)
        val vm = ChatSettingsViewModel(source, ::describe)
        vm.load()
        advanceUntilIdle()

        vm.setIronic(true)
        advanceUntilIdle()
        // Reverted after error
        assertEquals(false, vm.state.value.prefs?.ironicTone)
        assertNotNull(vm.state.value.prefsError)
    }

    @Test fun setReasoningLevelNullSendsEmptyString() = runTest {
        val prefs = ChatPrefs(showThinking = true, reasoningLevel = "high")
        val source = TestSource(prefs = prefs)
        val vm = ChatSettingsViewModel(source, ::describe)
        vm.load()
        advanceUntilIdle()

        vm.setReasoningLevel(null)
        advanceUntilIdle()
        // Server returns the cleared level
        val savedPrefs = source.lastSetPrefs
        assertNotNull(savedPrefs)
        assertEquals("", savedPrefs.reasoningLevel)
    }

    @Test fun setPinnedModelsSendsTheWholeOrderedListAndOnlyThat() = runTest {
        val source = TestSource(prefs = ChatPrefs(showThinking = false))
        val vm = ChatSettingsViewModel(source, ::describe)
        vm.load()
        advanceUntilIdle()

        vm.setPinnedModels(listOf("b", "a"))
        assertEquals(listOf("b", "a"), vm.state.value.prefs?.pinnedModels)     // shown at once
        advanceUntilIdle()
        val sent = assertNotNull(source.lastSetPrefs)
        assertEquals(listOf("b", "a"), sent.pinnedModels)
        assertEquals(false, sent.showThinking, "the person's own «show thinking» goes along, not the default")
        assertNull(sent.ironicTone)
    }

    @Test fun contentLanguageIsNormalisedSeededOnceAndSentAlone() = runTest {
        val source = TestSource(prefs = ChatPrefs(showThinking = true))
        val vm = ChatSettingsViewModel(source, ::describe)
        vm.load()
        advanceUntilIdle()
        vm.seedContentLanguage("fr")                 // never chosen: the device language, saved once
        advanceUntilIdle()
        assertEquals("fr", source.lastSetPrefs?.contentLanguage)
        vm.seedContentLanguage("it")                 // seeded already: nothing more
        advanceUntilIdle()
        assertEquals(1, source.prefsSetCalls)
        vm.setContentLanguage("de-DE")               // unsupported -> English, never sent raw (the server refuses it)
        advanceUntilIdle()
        assertEquals("en", vm.state.value.prefs?.contentLanguage)
        assertEquals("it", ContentLanguage.of("IT_ch"))
        assertEquals("fr", ContentLanguage.of("fr-FR"))
        assertEquals("en", ContentLanguage.of(null))
    }

    private class TestSource(
        private val prefs: ChatPrefs = ChatPrefs(),
        private val integrationsError: Boolean = false,
        private val setPrefsError: Boolean = false,
    ) : io.github.enricof64.eri.chat.settings.ChatSettingsSource {
        var prefsSetCalls = 0
        var lastSetPrefs: ChatPrefs? = null

        override suspend fun prefs(): ChatPrefs = prefs

        override suspend fun setPrefs(p: ChatPrefs): ChatPrefs {
            prefsSetCalls++
            lastSetPrefs = p
            if (setPrefsError) throw BrainApiException(500, "error", "Error")
            return p
        }

        override suspend fun integrations(): Integrations {
            if (integrationsError) throw BrainApiException(500, "error", "Error")
            return Integrations(1, "https://example.com", emptyList(), emptyList())
        }

        override suspend fun chatModels(): CodeModelList = CodeModelList()
    }

    private fun describe(e: Throwable) = e.message ?: "Error"
}
