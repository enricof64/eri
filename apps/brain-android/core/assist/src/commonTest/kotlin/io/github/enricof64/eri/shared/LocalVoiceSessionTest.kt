// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.local.LocalAssistant
import io.github.enricof64.eri.shared.assist.local.LocalFirst
import io.github.enricof64.eri.shared.assist.local.LocalSpeaker
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.consumeAsFlow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** P4: i ganci dei livelli 0-1 dentro la sessione voce (testo e voce). */
class LocalVoiceSessionTest {

    private class Transport : AssistTransport {
        val toClient = Channel<AssistFrame>(Channel.UNLIMITED)
        val sent = mutableListOf<ClientMessage>()
        override val incoming: Flow<AssistFrame> = toClient.consumeAsFlow()
        override suspend fun send(message: ClientMessage) { sent += message }
        override suspend fun sendAudio(pcm: ByteArray) {}
        override suspend fun close() { toClient.close() }
        fun server(m: ServerMessage) { toClient.trySend(AssistFrame.Message(WsCodec.decodeServer(WsCodec.encodeServer(m)))) }
    }

    private class Playback : AudioPlayback {
        override fun start(sampleRate: Int) {}
        override fun write(pcm: ByteArray) {}
        override suspend fun drain() {}
        override fun stop() {}
    }

    private class Torch : DeviceTool {
        var on: Boolean? = null
        override val name = "flashlight"
        override val description = name
        override val risk = Risk.LOW
        override val parameters = buildJsonObject { put("type", "object") }
        override suspend fun execute(args: JsonObject): DeviceToolResult {
            on = (args["on"] as? kotlinx.serialization.json.JsonPrimitive)?.content?.toBoolean()
            return DeviceToolResult.ok("ok")
        }
    }

    private class Speaker : LocalSpeaker {
        val said = mutableListOf<String>()
        override suspend fun speak(text: String, lang: String) { said += text; delay(500) }
    }

    private class Rig(test: TestScope, online: Boolean, mic: Boolean = false) {
        val transport = Transport()
        var connects = 0
        val torch = Torch()
        val agent = DeviceAgent(listOf(torch))
        val speaker = Speaker()
        private val SPEECH = ShortArray(512) { if (it % 2 == 0) 8000 else -8000 }
        val capture = object : AudioCapture {
            override fun frames(): Flow<ShortArray> = flow {
                while (true) {
                    delay(32)
                    val t = test.testScheduler.currentTime
                    emit(if (t in 300..1200) SPEECH.copyOf() else ShortArray(512))
                }
            }
        }
        val session = AssistVoiceSession(
            scope = test.backgroundScope,
            connect = { connects++; if (!online) error("offline"); transport },
            hello = ClientMessage.Hello("test", "dev"),
            capture = if (mic) capture else null,
            vad = EnergyVad(),
            playback = Playback(),
            agent = agent,
            clock = { test.testScheduler.currentTime },
            local = LocalFirst(LocalAssistant(agent, null), online = { online }),
            speaker = speaker,
        )
        val events = mutableListOf<VoiceEvent.TurnCompleted>()
        init { test.backgroundScope.launch { session.events.collect { if (it is VoiceEvent.TurnCompleted) events += it } } }
    }

    @Test fun typedTier0NeverOpensTheWebSocket() = runTest {
        val rig = Rig(this, online = false)
        rig.session.sendText("accendi la torcia")
        advanceTimeBy(1_000); runCurrent()
        assertEquals(0, rig.connects) // offline: nessun tentativo di rete, nessun errore
        assertEquals(true, rig.torch.on)
        val e = rig.events.single()
        assertEquals("Torcia accesa", e.answer)
        assertEquals(0, e.timings?.tier)
        assertEquals(listOf("Torcia accesa"), rig.speaker.said)
        assertEquals(0, rig.session.state.value.tier)
        assertTrue(rig.session.state.value.error == null)
        // the phone answered: the orb shows it
        assertTrue(rig.session.state.value.onDevice)
    }

    @Test fun typedNonLocalStillGoesToTheServer() = runTest {
        val rig = Rig(this, online = true)
        rig.session.sendText("che tempo fa domani?")
        runCurrent()
        assertEquals(1, rig.connects)
        assertTrue(rig.transport.sent.any { it is ClientMessage.Text && it.text == "che tempo fa domani?" })
        assertTrue(rig.events.isEmpty())
        assertTrue(!rig.session.state.value.onDevice)
    }

    @Test fun voiceTranscriptOfARuleCancelsTheServerTurn() = runTest {
        val rig = Rig(this, online = true, mic = true)
        rig.session.start()
        advanceTimeBy(2_500); runCurrent() // parla 300-1200 ms, poi silenzio → audio_end
        val start = rig.transport.sent.filterIsInstance<ClientMessage.AudioStart>().single()
        assertTrue(rig.transport.sent.any { it is ClientMessage.AudioEnd })
        rig.transport.server(ServerMessage.Transcript(start.turnId, "spegni la torcia", true))
        runCurrent()
        assertEquals(false, rig.torch.on)
        assertTrue(rig.transport.sent.any { it is ClientMessage.Cancel && it.turnId == start.turnId }) // il cloud si ferma
        // il server conferma l'annullamento: per la chat resta UN turno, quello locale
        rig.transport.server(ServerMessage.Done(start.turnId, cancelled = true))
        advanceTimeBy(1_000); runCurrent()
        val e = rig.events.single()
        assertEquals("spegni la torcia", e.userText)
        assertEquals("Torcia spenta", e.answer)
        assertEquals(0, e.timings?.tier)
        rig.session.close()
        runCurrent()
    }
}
