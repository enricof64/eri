package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.MemoryReasoningStore
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The share sheet / widget hand-over: a new chat with an agent, attachments, sent or left in the composer. */
@OptIn(ExperimentalCoroutinesApi::class)
class ShareChatTest {
    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> FakeSocket().also { sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray((a.size ?: 0).toInt()) { 1 }) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
        reasoningStore = MemoryReasoningStore(),
    )

    private val pdf = PendingAttachment("1", "content://me.files/shared/x/0-menu.pdf", "menu.pdf", "application/pdf", 10)

    @Test fun withAPromptTheChatStartsWithTheAgentAndTheFile() = runTest {
        val v = vm()
        v.newChatWith("chef", "fammi la lista della spesa", listOf(pdf), sendNow = true)
        assertEquals("chef", history.created.single().agentId)
        val sent = sockets.flatMap { it.sent }
        assertEquals("fammi la lista della spesa", sent.filterIsInstance<ClientMessage.Text>().single().text)
        assertTrue(sent.any { it is ClientMessage.File && it.name == "menu.pdf" }, "the shared file goes with the turn")
        assertTrue(v.attachments.value.isEmpty())
    }

    @Test fun withoutAPromptEverythingWaitsInTheComposer() = runTest {
        val v = vm()
        v.newChatWith("fin", "Condiviso da un'altra app: https://example.org", listOf(pdf), sendNow = false)
        assertTrue(history.created.isEmpty(), "nothing is created before the user sends")
        assertEquals("fin", v.state.value.newChatAgentId)
        assertEquals(listOf(pdf), v.attachments.value)
        assertEquals("Condiviso da un'altra app: https://example.org", v.draft.value)
    }

    @Test fun theWidgetOpensAnEmptyChatWithThePlainAssistant() = runTest {
        val v = vm()
        v.selectAgent("old")
        v.newChatWith(null, "", emptyList(), sendNow = false)
        assertNull(v.state.value.newChatAgentId)
        assertEquals("", v.draft.value, "an empty draft still brings the keyboard up")
    }
}
