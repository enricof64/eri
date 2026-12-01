// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationArtifacts
import io.github.enricof64.eri.chat.conversation.ConversationEvent
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.toList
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

/** Artifact refs on messages: from the archive, live from the `artifact` event, and in `done` (SPEC §18.1). */
@OptIn(ExperimentalCoroutinesApi::class)
class ArtifactReducerTest {

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun ref(id: String, v: Int, type: String = "chart", cid: String? = "c1") = ArtifactRef(id, v, type, "Title $id", conversationId = cid)
    private fun ConversationState.apply(vararg m: ServerMessage) = m.fold(this) { s, msg -> ConversationReducer.onServer(s, msg) }

    @Test fun archivedAnswerKeepsOneCardPerArtifactAtItsNewestVersion() {
        val m = msg("a1", "assistant", "Here").copy(artifacts = listOf(ref("x", 1, cid = null), ref("y", 1, "code", null), ref("x", 2, cid = null)))
        val page = ConversationPage(conv("c1"), listOf(msg("u1", "user", "draw"), m))
        val s = ConversationReducer.loaded(ConversationState(), page)
        assertEquals(listOf("x" to 2, "y" to 1), s.messages.last().artifacts.map { it.id to it.version })
        assertTrue(s.messages.first().artifacts.isEmpty())
    }

    @Test fun liveEventShowsTheCardBeforeTheTextThenDoneMerges() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "plot rainfall")
            .apply(
                WsCodec.decodeServer("""{"type":"artifact","turn_id":"t1","artifact":{"id":"x","version":1,"type":"chart","title":"Rainfall","conversation_id":"c1"}}"""),
            )
        val live = s.messages.last()
        assertTrue(live.streaming)
        assertEquals(listOf("x"), live.artifacts.map { it.id })

        val done = s.apply(
            ServerMessage.ArtifactStored("t1", ref("x", 2)),
            ServerMessage.TextDone("t1", "Done."),
            ServerMessage.Done("t1", messageId = "m9", artifacts = listOf(ref("x", 2), ref("z", 1, "mermaid"))),
        ).messages.last()
        assertEquals(listOf("x" to 2, "z" to 1), done.artifacts.map { it.id to it.version })
    }

    @Test fun eventsOfAnotherTurnAreIgnored() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "q").apply(ServerMessage.ArtifactStored("other", ref("x", 1)))
        assertTrue(s.messages.last().artifacts.isEmpty())
    }

    @Test fun mergeNeverGoesBackToAnOlderVersion() {
        val merged = ConversationArtifacts.merge(listOf(ref("x", 3)), listOf(ref("x", 2), ref("w", 1)))
        assertEquals(listOf("x" to 3, "w" to 1), merged.map { it.id to it.version })
    }

    @Test fun viewModelAnnouncesStoredArtifactsWithTheirConversation() = runTest {
        val history = FakeHistory()
        val socket = FakeSocket().apply { autoAnswer = false }
        val v = ConversationViewModel(
            source = history, cache = InMemoryChatCache(), bus = ConversationBus(),
            connect = { h -> socket.also { it.send(h) } },
            hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
            readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
            reasoningModel = null,
            texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
            describe = { it.message ?: "error" },
        )
        val events = mutableListOf<ConversationEvent>()
        val job = launch(UnconfinedTestDispatcher(testScheduler)) { v.events.toList(events) }
        v.send("make a diagram")
        val turn = socket.sent.filterIsInstance<ClientMessage.Text>().single().turnId
        // the server omits conversation_id here: the view model fills in the open one
        socket.emit(ServerMessage.ArtifactStored(turn, ArtifactRef("x", 1, "mermaid", "Flow")))
        val stored = events.filterIsInstance<ConversationEvent.ArtifactStored>().single().artifact
        assertEquals("x", stored.id)
        assertEquals(v.state.value.conversation?.id, stored.conversationId)
        assertEquals(listOf("x"), v.state.value.messages.last().artifacts.map { it.id })
        job.cancel()
    }
}
