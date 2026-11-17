package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.chatui.ChatController
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.shared.model.ClientMessage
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
class ComposerControllerTest {
    private val job = SupervisorJob()
    @AfterTest fun stop() { job.cancel() }

    /** Records every turn the controller sends, on top of the scripted fixture. */
    private class Spy : io.github.enricof64.eri.chatui.ChatBackend by FixtureChatBackend(pieceDelayMs = 0) {
        val sent = mutableListOf<ClientMessage.Text>()
        val regenerated = mutableListOf<Triple<String?, Boolean?, String?>>()
        private val inner = FixtureChatBackend(pieceDelayMs = 0)
        override suspend fun connect(hello: ClientMessage.Hello) = inner.connect(hello).let { t ->
            object : io.github.enricof64.eri.shared.net.AssistTransport by t {
                override suspend fun send(message: ClientMessage) { if (message is ClientMessage.Text) sent += message; t.send(message) }
            }
        }
        override suspend fun create() = inner.create()
        override suspend fun page(id: String) = inner.page(id)
        override suspend fun regenerate(id: String, model: String?, thinking: Boolean?, reasoningLevel: String?) { regenerated += Triple(model, thinking, reasoningLevel) }
    }

    private fun TestScope.controller(backend: io.github.enricof64.eri.chatui.ChatBackend, prefs: ComposerPrefs = MemoryComposerPrefs()) =
        ChatController(
            backend = backend, scope = CoroutineScope(StandardTestDispatcher(testScheduler) + job),
            hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") }, describe = { it.message ?: "failed" },
            connectionLost = "lost", composerPrefs = prefs, newTurnId = { "t1" },
        )

    @Test fun noPrefsMeansNoComposerControls() = runTest {
        val c = ChatController(FixtureChatBackend(), CoroutineScope(StandardTestDispatcher(testScheduler) + job),
            { ClientMessage.Hello(deviceId = "d", appVersion = "1") }, { "x" }, "lost")
        assertNull(c.composer)
    }

    @Test fun thePickerListsOnlyWhatThePersonMayUse() = runTest {
        val c = controller(Spy())
        advanceUntilIdle()
        val ids = c.composer!!.state.value.models.map { it.id }
        assertEquals(listOf("main-27b", "vision-31b", "api-large"), ids)
        assertTrue(c.composer!!.state.value.hasPicker)
    }

    @Test fun modelThinkingAndDeepSearchGoOutWithTheTurn() = runTest {
        val spy = Spy()
        val c = controller(spy)
        advanceUntilIdle()
        c.newChat()
        c.composer!!.selectModel("main-27b")
        c.composer!!.setOption("high")
        c.composer!!.setDeepSearch(true)
        assertTrue(c.send("hello"))
        advanceUntilIdle()
        val m = spy.sent.single()
        assertEquals("main-27b", m.model)
        assertEquals(true, m.thinking)
        assertEquals("high", m.reasoningLevel)
        assertEquals(ClientMessage.Text.MODE_DEEP_RESEARCH, m.mode)
        assertFalse(c.composer!!.state.value.deepSearch, "Deep Search turns itself off after the message")
    }

    @Test fun anAutomaticTurnSendsNoModelAndTheOffOption() = runTest {
        val spy = Spy()
        val c = controller(spy)
        advanceUntilIdle()
        c.newChat()
        c.send("hi")
        advanceUntilIdle()
        val m = spy.sent.single()
        assertNull(m.model); assertNull(m.mode)
        assertEquals(false, m.thinking)
        assertNull(m.reasoningLevel)
    }

    @Test fun aPaidModelAsksOnceThenTheTurnGoes() = runTest {
        val spy = Spy()
        val c = controller(spy)
        advanceUntilIdle()
        c.newChat()
        c.composer!!.selectModel("api-large")
        assertFalse(c.send("question"))
        assertEquals("api-large", c.composer!!.state.value.confirm?.model?.id)
        assertTrue(spy.sent.isEmpty())
        assertTrue(c.confirmPaid())
        advanceUntilIdle()
        assertEquals("api-large", spy.sent.single().model)
        // the field is emptied through the hand-back path, and the conversation is not asked again
        assertEquals("", c.state.value.handBack)
        assertNull(c.composer!!.paidToConfirm())
    }

    @Test fun theChoiceIsRememberedPerConversation() = runTest {
        val prefs = MemoryComposerPrefs()
        val c = controller(Spy(), prefs)
        advanceUntilIdle()
        c.open("fx-long")
        advanceUntilIdle()
        c.composer!!.selectModel("vision-31b")
        c.composer!!.setOption("on")
        c.open("fx-trip")
        advanceUntilIdle()
        assertNull(c.composer!!.state.value.selected)
        c.open("fx-long")
        advanceUntilIdle()
        assertEquals("vision-31b", c.composer!!.state.value.selected)
        assertEquals(StoredChoice("vision-31b", "on"), prefs.get("fx-long"))
    }

    @Test fun theRingFollowsTheContextAndCondenseUpdatesIt() = runTest {
        val c = controller(Spy())
        advanceUntilIdle()
        c.open("fx-long")
        advanceUntilIdle()
        assertEquals(86_400L, c.state.value.conversation.context?.usedTokens)
        c.condense()
        advanceUntilIdle()
        assertEquals(21_300L, c.state.value.conversation.context?.usedTokens)
        assertFalse(c.composer!!.state.value.condensing)
        assertNull(c.composer!!.state.value.condenseFailure)
    }

    @Test fun theSessionCostComesFromTheUsageCall() = runTest {
        val c = controller(Spy())
        advanceUntilIdle()
        c.open("fx-long")
        advanceUntilIdle()
        assertNotNull(c.composer!!.state.value.total)
        assertEquals(0.0124, c.composer!!.state.value.total!!.amount)
    }

    @Test fun regenerateCarriesTheComposersChoiceToo() = runTest {
        val spy = Spy()
        val c = controller(spy)
        advanceUntilIdle()
        c.open("fx-long")
        advanceUntilIdle()
        c.composer!!.selectModel("main-27b")
        c.composer!!.setOption("medium")
        c.regenerate(c.state.value.conversation.messages.last { it.role == io.github.enricof64.eri.chat.conversation.Role.ASSISTANT })
        advanceUntilIdle()
        assertEquals(Triple<String?, Boolean?, String?>("main-27b", true, "medium"), spy.regenerated.single())
    }
}
