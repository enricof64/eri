package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.voice.ChatTranscriber
import io.github.enricof64.eri.chat.voice.CodeComposerAction
import io.github.enricof64.eri.chat.voice.ComposerVoice
import io.github.enricof64.eri.chat.voice.PrimaryAction
import io.github.enricof64.eri.chat.voice.TentativeSuffix
import io.github.enricof64.eri.chat.voice.VoiceChatBridge
import io.github.enricof64.eri.chat.voice.VoiceChatSink
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import io.github.enricof64.eri.shared.assist.voice.DictationUnavailableException
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.font.FontStyle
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
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The composer's voice: send ↔ voice chat morph, dictation, our STT routing, the voice chat's turns as messages. */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatVoiceTest {
    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    // ── composer state machine ──────────────────────────────────────────────

    @Test fun emptyComposerOffersVoiceChatAndTextTurnsItIntoSend() {
        assertEquals(PrimaryAction.VOICE_CHAT, ComposerVoice.primary("", false, busy = false, voiceChatOffered = true).action)
        assertEquals(PrimaryAction.VOICE_CHAT, ComposerVoice.primary("   ", false, busy = false, voiceChatOffered = true).action)
        // the user types: the same button sends
        val typed = ComposerVoice.primary("c", false, busy = false, voiceChatOffered = true)
        assertEquals(PrimaryAction.SEND, typed.action)
        assertTrue(typed.enabled)
        // an attachment alone is something to send too
        assertEquals(PrimaryAction.SEND, ComposerVoice.primary("", true, busy = false, voiceChatOffered = true).action)
        // erasing brings the voice chat back
        assertEquals(PrimaryAction.VOICE_CHAT, ComposerVoice.primary("", false, busy = false, voiceChatOffered = true).action)
        // an answer being written: stop
        assertEquals(PrimaryAction.STOP, ComposerVoice.primary("", false, busy = true, voiceChatOffered = true).action)
        // voice chat not offered (offline…): a disabled send
        val off = ComposerVoice.primary("", false, busy = false, voiceChatOffered = false)
        assertEquals(PrimaryAction.SEND, off.action)
        assertFalse(off.enabled)
    }

    @Test fun voiceChatNeedsTheServerAndAWritableChat() {
        assertTrue(ComposerVoice.voiceChatOffered(online = true, localRoute = false, canSend = true, editing = false, paidPending = false))
        assertFalse(ComposerVoice.voiceChatOffered(online = false, localRoute = false, canSend = true, editing = false, paidPending = false))
        assertFalse(ComposerVoice.voiceChatOffered(online = true, localRoute = true, canSend = true, editing = false, paidPending = false))
        assertFalse(ComposerVoice.voiceChatOffered(online = true, localRoute = false, canSend = false, editing = false, paidPending = false))
        assertFalse(ComposerVoice.voiceChatOffered(online = true, localRoute = false, canSend = true, editing = true, paidPending = false))
        assertFalse(ComposerVoice.voiceChatOffered(online = true, localRoute = false, canSend = true, editing = false, paidPending = true))
    }

    @Test fun codeComposerMorphsBetweenDictationAndSendOnly() {
        assertEquals(CodeComposerAction.DICTATE, ComposerVoice.code("", active = false, canResume = false))
        assertEquals(CodeComposerAction.SEND, ComposerVoice.code("fix the test", active = false, canResume = false))
        assertEquals(CodeComposerAction.STOP, ComposerVoice.code("", active = true, canResume = false))
        assertEquals(CodeComposerAction.RESUME, ComposerVoice.code("", active = false, canResume = true))
        assertEquals(CodeComposerAction.SEND, ComposerVoice.code("steer", active = true, canResume = false))
    }

    @Test fun dictationIsInsertedIntoTheComposerNotSent() {
        var field = ""
        field = DictationSession.insert(field, "Scrivi a Bianca")
        field = DictationSession.insert(field, "che arrivo alle otto")
        assertEquals("Scrivi a Bianca che arrivo alle otto", field)
        // still a text to send: the button is «send», nothing went out
        assertEquals(PrimaryAction.SEND, ComposerVoice.primary(field, false, busy = false, voiceChatOffered = true).action)
    }

    // ── transcription routing ───────────────────────────────────────────────

    private class Calls {
        var server = 0
        var local = 0
        var wav: ByteArray? = null
        var lang: String? = null
    }

    private fun transcriber(c: Calls, online: Boolean, server: () -> String = { "dal server" }, local: () -> String? = { "dal telefono" }) =
        ChatTranscriber(
            online = { online },
            server = { wav, lang -> c.server++; c.wav = wav; c.lang = lang; server() },
            local = { _, _ -> c.local++; local() },
            lang = { "it" },
        )

    @Test fun onlineDictationGoesToTheServerAsWav() = runTest {
        val c = Calls()
        assertEquals("dal server", transcriber(c, online = true).transcribe(ShortArray(1600), 16_000))
        assertEquals(1, c.server)
        assertEquals(0, c.local)
        assertEquals("RIFF", c.wav!!.copyOfRange(0, 4).decodeToString())
        assertEquals(44 + 3200, c.wav!!.size)
        assertEquals("it", c.lang)
    }

    @Test fun unreachableServerFallsBackToSecondBrainsLocalStt() = runTest {
        val c = Calls()
        var marked = false
        val t = ChatTranscriber(
            online = { true },
            server = { _, _ -> c.server++; throw BrainApiException(0, "network", "down") },
            local = { _, _ -> c.local++; "dal telefono" },
            onServerUnreachable = { marked = true },
        )
        assertEquals("dal telefono", t.transcribe(ShortArray(16), 16_000))
        assertTrue(marked)
        // offline: the server is not even tried
        val o = Calls()
        assertEquals("dal telefono", transcriber(o, online = false).transcribe(ShortArray(16), 16_000))
        assertEquals(0, o.server)
    }

    @Test fun offlineWithoutLocalSttIsUnavailableAndServerErrorsAreNotHidden() = runTest {
        assertFailsWith<DictationUnavailableException> {
            transcriber(Calls(), online = false, local = { null }).transcribe(ShortArray(16), 16_000)
        }
        val c = Calls()
        assertFailsWith<BrainApiException> {
            transcriber(c, online = true, server = { throw BrainApiException(502, "stt.error", "x") }).transcribe(ShortArray(16), 16_000)
        }
        assertEquals(0, c.local, "a server error is not a reason to use the phone")
    }

    // ── voice chat turns as chat messages ───────────────────────────────────

    private class Sink : VoiceChatSink {
        val log = mutableListOf<String>()
        override fun heard(turnId: String, text: String) { log += "heard $turnId $text" }
        override fun answer(turnId: String, text: String) { log += "answer $turnId $text" }
        override fun finished(turnId: String) { log += "finished $turnId" }
    }

    private fun done(id: String, user: String = "", answer: String = "", cancelled: Boolean = false) =
        VoiceEvent.TurnCompleted(id, user, answer, null, null, emptyList(), cancelled)

    @Test fun bridgeTurnsTranscriptAndAnswerIntoMessagesOnce() {
        val sink = Sink()
        val b = VoiceChatBridge(sink)
        b.onState(VoiceState(phase = VoicePhase.HEARING, turnId = "t1"))
        b.onState(VoiceState(phase = VoicePhase.THINKING, turnId = "t1", transcript = "Che tempo fa?"))
        b.onState(VoiceState(phase = VoicePhase.THINKING, turnId = "t1", transcript = "Che tempo fa?", answer = "Sole"))
        b.onState(VoiceState(phase = VoicePhase.SPEAKING, turnId = "t1", transcript = "Che tempo fa?", answer = "Sole"))
        b.onState(VoiceState(phase = VoicePhase.SPEAKING, turnId = "t1", transcript = "Che tempo fa?", answer = "Sole e 20 gradi."))
        b.onEvent(done("t1", "Che tempo fa?", "Sole e 20 gradi."))
        // a late snapshot of a finished turn changes nothing
        b.onState(VoiceState(phase = VoicePhase.LISTENING, turnId = "t1", transcript = "Che tempo fa?", answer = "Sole e 20 gradi."))
        assertEquals(listOf(
            "heard t1 Che tempo fa?", "answer t1 Sole", "answer t1 Sole e 20 gradi.",
            "answer t1 Sole e 20 gradi.", "finished t1",
        ), sink.log)
    }

    @Test fun bridgeIgnoresEmptyTurnsAndRecoversAMissedTranscript() {
        val sink = Sink()
        val b = VoiceChatBridge(sink)
        b.onState(VoiceState(phase = VoicePhase.THINKING, turnId = "t1"))
        b.onEvent(done("t1"))                    // done.empty: nobody spoke
        b.onEvent(done("t2", "Spegni la luce", "Fatto."))   // never seen in a snapshot
        assertEquals(listOf("heard t2 Spegni la luce", "answer t2 Fatto.", "finished t2"), sink.log)
    }

    @Test fun spokenTurnsBecomeMessagesOfTheOpenConversation() = runTest {
        val history = FakeHistory()
        val v = ConversationViewModel(
            source = history, cache = InMemoryChatCache(), bus = ConversationBus(),
            connect = { h -> FakeSocket().also { it.send(h) } },
            hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", sessionId = sid) },
            readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
            reasoningModel = "model-deep",
            texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
            describe = { it.message ?: "error" },
        )
        // a new chat: the voice chat creates the conversation first
        val cid = v.voiceChatConversation()
        assertEquals(cid, v.state.value.conversation?.id)
        assertEquals(TurnOptionsView(cid, null), v.voiceTurnOptions().let { TurnOptionsView(it.conversationId, it.model) })
        v.setReasoning(true)
        assertEquals("model-deep", v.voiceTurnOptions().model)

        v.voiceSink.heard("t1", "Ricordami il pane")
        v.voiceSink.answer("t1", "Va bene,")
        val live = v.state.value.messages
        assertEquals(listOf(Role.USER, Role.ASSISTANT), live.map { it.role })
        assertEquals("Ricordami il pane", live[0].text)
        assertEquals("Va bene,", live[1].text)
        assertTrue(v.state.value.busy)

        // stored on the server: the end of the turn shows the archived copy
        history.pages[cid] = listOf(
            HistoryMessage(id = "m1", role = "user", content = "Ricordami il pane", seq = 1),
            HistoryMessage(id = "m2", role = "assistant", content = "Va bene, te lo ricordo.", parentId = "m1", seq = 2),
        )
        v.voiceSink.finished("t1")
        val stored = v.state.value.messages
        assertEquals(listOf("m1", "m2"), stored.map { it.id })
        assertFalse(v.state.value.busy)
        assertNull(stored.firstOrNull { it.streaming })
    }

    @Test fun tentativeDictationIsDrawnAfterTheTextAndTheFinalLandsThere() {
        // SPEC §91: the partial is only drawn; the field's own text and cursor stay as they are
        val style = SpanStyle(fontStyle = FontStyle.Italic)
        val t = TentativeSuffix("che arrivo alle otto", style).filter(AnnotatedString("Scrivi a Bianca"))
        assertEquals("Scrivi a Bianca che arrivo alle otto", t.text.text)
        assertEquals(15, t.text.spanStyles.single().start)
        assertEquals(15, t.offsetMapping.transformedToOriginal(30), "a tap on the partial puts the cursor at the end of the text")
        assertEquals(7, t.offsetMapping.originalToTransformed(7))
        // the final goes exactly where the partial was drawn: nothing moves
        assertEquals(t.text.text, DictationSession.insert("Scrivi a Bianca", "che arrivo alle otto"))
        assertEquals("ciao", TentativeSuffix("ciao", style).filter(AnnotatedString("")).text.text)
        assertEquals("riga\nciao", TentativeSuffix("ciao", style).filter(AnnotatedString("riga\n")).text.text)
    }

    private data class TurnOptionsView(val conversationId: String?, val model: String?)
}
