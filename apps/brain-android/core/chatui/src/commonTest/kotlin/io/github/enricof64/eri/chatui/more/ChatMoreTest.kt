// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.more

import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ChatErrorWhat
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
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class ChatMoreTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private val say: (Throwable, ChatErrorWhat) -> String = { e, at -> "${at.name}: ${e.message}" }

    private fun backend() = FixtureChatBackend(pieceDelayMs = 0, filters = true)

    private fun TestScope.controller(b: ChatBackend) = ChatHost(
        backend = b, scope = scope, hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost",
    )

    // ── rules ──

    private val models = CodeModelList(
        results = listOf(
            CodeModelInfo(id = "a", label = "A", supportsThinking = true, reasoningLevels = listOf("low", "high")),
            CodeModelInfo(id = "b", label = "B"),
            CodeModelInfo(id = "gone", label = "Gone", available = false),
        ),
        auto = ModelThinking(reasoningLevels = listOf("low", "medium")),
    )

    @Test fun onlyAvailableModelsAreOffered() {
        assertEquals(listOf("a", "b"), ChatSettingsRules.modelChoices(models).map { it.id })
    }

    @Test fun levelsFollowTheChosenModelOrTheAutomaticOne() {
        assertEquals(listOf("low", "high"), ChatSettingsRules.levelChoices(models, "a"))
        assertEquals(emptyList(), ChatSettingsRules.levelChoices(models, "b"))
        assertEquals(listOf("low", "medium"), ChatSettingsRules.levelChoices(models, null))
        assertEquals(listOf("low", "medium"), ChatSettingsRules.levelChoices(models, ""))
    }

    @Test fun anEditSendsOnlyTheChangedFieldAndKeepsShowThinking() {
        val p = ChatPrefs(showThinking = false, reasoningDefault = false, defaultModel = "a")
        val t = ChatSettingsRules.setThinking(p, true)
        assertEquals(true, t.shown.reasoningDefault)
        assertEquals(ChatPrefs(showThinking = false, reasoningDefault = true), t.body)
        assertNull(t.body.defaultModel)
        // «Automatic» and «model default» are sent as "" (the server clears the field)
        assertEquals("", ChatSettingsRules.setModel(p, null).body.defaultModel)
        assertNull(ChatSettingsRules.setModel(p, null).shown.defaultModel)
        assertEquals("", ChatSettingsRules.setLevel(p, null).body.reasoningLevel)
        assertEquals("high", ChatSettingsRules.setLevel(p, "high").body.reasoningLevel)
    }

    @Test fun anOlderServerThatDoesNotStoreDefaultsIsRecognised() {
        assertFalse(ChatSettingsRules.storesDefaults(ChatPrefs()))
        assertTrue(ChatSettingsRules.storesDefaults(ChatPrefs(reasoningDefault = false)))
    }

    @Test fun theWebLinkPointsAtTheChatSettingsOfTheServer() {
        assertEquals("https://eri.example/?settings=chat", ChatSettingsRules.webSettingsUrl("https://eri.example/"))
        assertNull(ChatSettingsRules.webSettingsUrl(null))
        assertNull(ChatSettingsRules.webSettingsUrl("javascript:alert(1)"))
        assertNull(ChatSettingsRules.webSettingsUrl("eri.example"))
    }

    // ── settings model ──

    @Test fun settingsLoadAndSaveThroughTheBackend() = runTest {
        val m = ChatSettingsModel(backend(), scope, say)
        m.load(); advanceUntilIdle()
        assertNotNull(m.state.value.prefs)
        assertNotNull(m.state.value.models)
        assertEquals("https://eri.example/?settings=chat", m.state.value.webUrl)
        m.setThinking(true); advanceUntilIdle()
        assertEquals(true, m.state.value.prefs?.reasoningDefault)
        m.setDefaultModel("main-27b"); advanceUntilIdle()
        assertEquals("main-27b", m.state.value.prefs?.defaultModel)
        m.setDefaultModel(null); advanceUntilIdle()
        assertNull(m.state.value.prefs?.defaultModel)
        assertNull(m.state.value.saveError)
    }

    private class FailingSave(inner: ChatBackend) : ChatBackend by inner {
        override suspend fun setChatPrefs(prefs: ChatPrefs): ChatPrefs = throw BrainApiException(0, "network", "no route")
    }

    @Test fun aFailedSaveRestoresTheStoredValueAndSaysWhy() = runTest {
        val m = ChatSettingsModel(FailingSave(backend()), scope, say)
        m.load(); advanceUntilIdle()
        m.setThinking(true)
        assertEquals(true, m.state.value.prefs?.reasoningDefault) // shown at once
        advanceUntilIdle()
        assertEquals(false, m.state.value.prefs?.reasoningDefault)
        assertTrue(m.state.value.saveError.orEmpty().startsWith("SAVE"), m.state.value.saveError)
    }

    private class Named(inner: ChatBackend, var info: io.github.enricof64.eri.shared.model.AssistantNameInfo? = io.github.enricof64.eri.shared.model.AssistantNameInfo("ERI", "default")) : ChatBackend by inner {
        val sent = mutableListOf<String?>()
        override suspend fun assistantName() = info
        override suspend fun setAssistantName(name: String?): io.github.enricof64.eri.shared.model.AssistantNameInfo? {
            sent += name
            if (name == "Refused") throw BrainApiException(422, "assistant_name.invalid", "no")
            info = io.github.enricof64.eri.shared.model.AssistantNameInfo(name ?: "ERI", if (name == null) "default" else "user")
            return info
        }
    }

    @Test fun theAssistantNameLoadsSavesAndResets() = runTest {
        val b = Named(backend())
        val m = ChatSettingsModel(b, scope, say)
        m.load(); advanceUntilIdle()
        assertEquals("ERI", m.state.value.assistantName?.name)
        m.setAssistantName("  Nova "); advanceUntilIdle()
        assertEquals(listOf<String?>("Nova"), b.sent)
        assertEquals("Nova", m.state.value.assistantName?.name)
        assertTrue(m.state.value.assistantName!!.isOwn)
        m.setAssistantName(null); advanceUntilIdle()
        assertEquals("ERI", m.state.value.assistantName?.name)
    }

    @Test fun anInvalidNameIsRefusedOnThePhoneAndTheServersRefusalIsShown() = runTest {
        val b = Named(backend())
        val m = ChatSettingsModel(b, scope, say)
        m.load(); advanceUntilIdle()
        m.setAssistantName("1234"); advanceUntilIdle()
        assertNotNull(m.state.value.assistantNameError?.problem)
        assertTrue(b.sent.isEmpty())
        m.setAssistantName("Refused"); advanceUntilIdle()
        assertEquals("assistant_name.invalid", m.state.value.assistantNameError?.serverCode)
        assertEquals("ERI", m.state.value.assistantName?.name)
    }

    @Test fun aBackendWithoutANameShowsNoField() = runTest {
        val m = ChatSettingsModel(backend(), scope, say)
        m.load(); advanceUntilIdle()
        assertNull(m.state.value.assistantName)
    }

    // ── archive and trash ──

    @Test fun archiveThenUnarchiveBringsTheChatBack() = runTest {
        val c = controller(backend())
        c.refreshList(); advanceUntilIdle()
        val cv = c.state.value.list.items.first { it.id == "fx-trip" }
        c.archive(cv); advanceUntilIdle()
        assertFalse(c.state.value.list.items.any { it.id == "fx-trip" })
        val lib = c.more!!.library
        lib.loadArchived(); advanceUntilIdle()
        val archived = lib.archived.value.items.first { it.id == "fx-trip" }
        lib.unarchive(archived); advanceUntilIdle()
        assertFalse(lib.archived.value.items.any { it.id == "fx-trip" })
        assertTrue(c.state.value.list.items.any { it.id == "fx-trip" }, "the main list reloads")
    }

    @Test fun aDeletedChatIsInTheTrashAndRestoreReturnsItToTheList() = runTest {
        val c = controller(backend())
        c.refreshList(); advanceUntilIdle()
        c.delete(c.state.value.list.items.first { it.id == "fx-trip" }); advanceUntilIdle()
        val lib = c.more!!.library
        lib.loadTrash(); advanceUntilIdle()
        val item = lib.trash.value.items.first { it.id == "fx-trip" }
        lib.restore(item); advanceUntilIdle()
        assertFalse(lib.trash.value.items.any { it.id == "fx-trip" })
        assertTrue(c.state.value.list.items.any { it.id == "fx-trip" })
    }

    @Test fun purgeAndEmptyTrashRemoveForGood() = runTest {
        val lib = ChatLibraryModel(backend(), scope, say, onListChanged = {})
        lib.loadTrash(); advanceUntilIdle()
        val first = lib.trash.value.items.first()
        lib.purge(first); advanceUntilIdle(); lib.loadTrash(); advanceUntilIdle()
        assertFalse(lib.trash.value.items.any { it.id == first.id })
        lib.emptyTrash(); advanceUntilIdle(); lib.loadTrash(); advanceUntilIdle()
        assertTrue(lib.trash.value.items.isEmpty())
    }

    private class FailingRestore(inner: ChatBackend) : ChatBackend by inner {
        override suspend fun restoreFromTrash(id: String) = throw BrainApiException(404, "not_found", "gone")
    }

    @Test fun aFailedRestoreReloadsTheTrashAndKeepsTheReason() = runTest {
        val lib = ChatLibraryModel(FailingRestore(backend()), scope, say, onListChanged = {})
        lib.loadTrash(); advanceUntilIdle()
        val n = lib.trash.value.items.size
        lib.restore(lib.trash.value.items.first()); advanceUntilIdle()
        assertEquals(n, lib.trash.value.items.size)
        assertTrue(lib.trash.value.actionError.orEmpty().startsWith("SAVE"))
    }

    @Test fun aBackendWithoutTheLibraryHasNoMenuModels() = runTest {
        assertNull(controller(FixtureChatBackend(pieceDelayMs = 0)).more)
        assertNotNull(controller(backend()).more)
    }

    // ── move to project ──

    @Test fun moveToProjectUpdatesTheRowAndCanTakeItOut() = runTest {
        val c = controller(backend())
        c.refreshList(); advanceUntilIdle()
        val choices = c.projectChoices()
        val target = choices.targets.first()
        c.moveToProject(c.state.value.list.items.first { it.id == "fx-trip" }, target.id); advanceUntilIdle()
        assertEquals(target.id, c.state.value.list.items.first { it.id == "fx-trip" }.projectId)
        c.moveToProject(c.state.value.list.items.first { it.id == "fx-trip" }, null); advanceUntilIdle()
        assertNull(c.state.value.list.items.first { it.id == "fx-trip" }.projectId)
        assertNull(c.state.value.list.actionError)
    }

    @Test fun theProjectsToMoveToLeaveOutSystemAndArchivedOnes() {
        val p = io.github.enricof64.eri.shared.history.HistoryProject(id = "1", name = "A")
        val sys = io.github.enricof64.eri.shared.history.HistoryProject(id = "2", name = "S", system = true)
        val arch = io.github.enricof64.eri.shared.history.HistoryProject(id = "3", name = "Z", archived = true)
        assertEquals(listOf("1"), ProjectChoices(listOf(p, sys, arch)).targets.map { it.id })
    }
}
