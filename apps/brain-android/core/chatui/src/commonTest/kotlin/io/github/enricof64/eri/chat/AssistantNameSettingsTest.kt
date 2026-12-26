// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.settings.ChatSettingsSource
import io.github.enricof64.eri.chat.settings.ChatSettingsViewModel
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.model.AssistantNameInfo
import io.github.enricof64.eri.shared.model.AssistantNames
import io.github.enricof64.eri.shared.model.Integrations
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
import kotlin.test.assertNull
import kotlin.test.assertTrue

// The settings field for the person's assistant name (fictional names only).
class AssistantNameSettingsTest {
    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private class Source(var info: AssistantNameInfo? = AssistantNameInfo("ERI", "default"), val refuse: Boolean = false) : ChatSettingsSource {
        val sent = mutableListOf<String?>()
        override suspend fun prefs() = ChatPrefs()
        override suspend fun setPrefs(p: ChatPrefs) = p
        override suspend fun integrations() = Integrations(1, "https://example.com", emptyList(), emptyList())
        override suspend fun chatModels() = CodeModelList()
        override suspend fun assistantName() = info
        override suspend fun setAssistantName(name: String?): AssistantNameInfo? {
            sent += name
            if (refuse) throw BrainApiException(422, "assistant_name.invalid", "no")
            info = if (name == null) AssistantNameInfo("ERI", "default") else AssistantNameInfo(name, "user")
            return info
        }
    }

    private fun describe(e: Throwable) = e.message ?: "Error"

    @Test fun loadsTheNameAndSavesAnother() = runTest {
        val src = Source()
        val vm = ChatSettingsViewModel(src, ::describe)
        vm.load(); advanceUntilIdle()
        assertEquals("ERI", vm.state.value.assistantName?.name)
        vm.setAssistantName("  Nova ")
        advanceUntilIdle()
        assertEquals(listOf<String?>("Nova"), src.sent)
        assertEquals(AssistantNameInfo("Nova", "user"), vm.state.value.assistantName)
        assertTrue(vm.state.value.assistantName!!.isOwn)
        vm.setAssistantName(null)
        advanceUntilIdle()
        assertEquals("ERI", vm.state.value.assistantName?.name)
    }

    @Test fun anInvalidNameNeverLeavesThePhone() = runTest {
        val src = Source()
        val vm = ChatSettingsViewModel(src, ::describe)
        vm.load(); advanceUntilIdle()
        vm.setAssistantName("<b>x</b>")
        assertEquals(AssistantNames.Problem.BAD_CHAR, vm.state.value.assistantNameError?.problem)
        vm.setAssistantName("12345")
        assertEquals(AssistantNames.Problem.NO_LETTER, vm.state.value.assistantNameError?.problem)
        assertTrue(src.sent.isEmpty())
        vm.dismissAssistantNameError()
        assertNull(vm.state.value.assistantNameError)
    }

    @Test fun theServerHasTheLastWord() = runTest {
        val vm = ChatSettingsViewModel(Source(refuse = true), ::describe)
        vm.load(); advanceUntilIdle()
        vm.setAssistantName("Luna")
        advanceUntilIdle()
        assertEquals("assistant_name.invalid", vm.state.value.assistantNameError?.serverCode)
        assertEquals("ERI", vm.state.value.assistantName?.name)
        assertEquals(false, vm.state.value.assistantNameSaving)
    }

    @Test fun anOlderServerShowsNoField() = runTest {
        val vm = ChatSettingsViewModel(Source(info = null), ::describe)
        vm.load(); advanceUntilIdle()
        assertNull(vm.state.value.assistantName)
    }
}
