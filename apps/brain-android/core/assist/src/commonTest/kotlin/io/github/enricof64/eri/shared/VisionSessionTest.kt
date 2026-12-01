// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)

package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.assist.vision.ImageChoice
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import io.github.enricof64.eri.shared.assist.vision.ImageStage
import io.github.enricof64.eri.shared.assist.vision.TurnImageProvider
import io.github.enricof64.eri.shared.assist.vision.VisionInputs
import io.github.enricof64.eri.shared.assist.vision.VisionPolicy
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.model.AssistRequest
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.http.HttpHeaders
import io.ktor.http.headersOf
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
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Finti minimi (stessa idea di VoiceSessionTest, che li tiene privati).
private val VOICE = ShortArray(512) { if (it % 2 == 0) 8000 else -8000 }
private val QUIET = ShortArray(512)

private class Mic(private val speaking: () -> Boolean) : AudioCapture {
    override fun frames(): Flow<ShortArray> = flow {
        while (true) { delay(32); emit(if (speaking()) VOICE.copyOf() else QUIET.copyOf()) }
    }
}

private class Wire : AssistTransport {
    val toClient = Channel<AssistFrame>(Channel.UNLIMITED)
    val sent = mutableListOf<ClientMessage>()
    override val incoming: Flow<AssistFrame> = toClient.consumeAsFlow()
    override suspend fun send(message: ClientMessage) { sent += message }
    override suspend fun sendAudio(pcm: ByteArray) = Unit
    override suspend fun close() { toClient.close() }
    fun server(m: ServerMessage) { toClient.trySend(AssistFrame.Message(WsCodec.decodeServer(WsCodec.encodeServer(m)))) }
    /** I tipi dei messaggi mandati, nell'ordine (senza hello). */
    fun kinds() = sent.drop(1).map { it::class.simpleName }
}

private class Speaker : AudioPlayback {
    override fun start(sampleRate: Int) = Unit
    override fun write(pcm: ByteArray) = Unit
    override suspend fun drain() = Unit
    override fun stop() = Unit
}

/** L'«occhio» finto: stessa [VisionPolicy] dell'app vera, immagini finte. */
private class Eyes(var inputs: VisionInputs) : TurnImageProvider {
    val asked = mutableListOf<ImageStage>()
    override suspend fun imageFor(stage: ImageStage, text: String?): ImageAttachment? {
        asked += stage
        val source = when (VisionPolicy.choose(stage, text, inputs)) {
            ImageChoice.NONE -> return null
            ImageChoice.SCREEN -> ImageSource.SCREEN
            ImageChoice.CAMERA -> ImageSource.CAMERA
            ImageChoice.PENDING -> ImageSource.GALLERY
        }
        return ImageAttachment(byteArrayOf(1, 2, 3), source, 896, 403)
    }
}

private class VisionRig(test: TestScope, speech: (Long) -> Boolean, val eyes: Eyes) {
    val wire = Wire()
    var contexts = 0
    val session = AssistVoiceSession(
        scope = test.backgroundScope,
        connect = { hello -> wire.sent += hello; wire },
        hello = ClientMessage.Hello("test", "dev"),
        capture = Mic { speech(test.testScheduler.currentTime) },
        vad = EnergyVad(),
        playback = Speaker(),
        clock = { test.testScheduler.currentTime },
        contextProvider = { contexts++; ClientMessage.Context(foregroundApp = "com.android.chrome", screenText = "Titolo della pagina") },
        contextEveryTurn = true,
        images = eyes,
    )
    val events = mutableListOf<VoiceEvent>()
    init { test.backgroundScope.launch { session.events.collect { events += it } } }
}

class VisionSessionTest {

    @Test fun cameraFrameGoesBeforeAudioEnd() = runTest {
        val r = VisionRig(this, { it in 500..1500 }, Eyes(VisionInputs(cameraOn = true)))
        r.session.start()
        advanceTimeBy(2400)
        // contesto per turno, poi audio, poi il fotogramma, poi audio_end
        assertEquals(listOf("Context", "Context", "AudioStart", "Screenshot", "AudioEnd"), r.wire.kinds())
        val shot = r.wire.sent.filterIsInstance<ClientMessage.Screenshot>().single()
        val end = r.wire.sent.filterIsInstance<ClientMessage.AudioEnd>().single()
        assertEquals(end.turnId, shot.turnId)
        assertEquals("camera", shot.source)
        val ctx = r.wire.sent.filterIsInstance<ClientMessage.Context>().last()
        assertEquals("Titolo della pagina", ctx.screenText)

        r.wire.server(ServerMessage.TextDone(end.turnId, "Vedo una tazza."))
        r.wire.server(ServerMessage.Done(end.turnId))
        runCurrent()
        val done = r.events.filterIsInstance<VoiceEvent.TurnCompleted>().single()
        assertEquals(ImageSource.CAMERA, done.image?.source)
    }

    @Test fun textTurnAttachesScreenOnlyWhenAsked() = runTest {
        val r = VisionRig(this, { false }, Eyes(VisionInputs(screenAvailable = true)))
        r.session.start(listenNow = false)
        runCurrent()
        r.session.sendText("Che tempo fa?")
        runCurrent()
        assertTrue(r.wire.sent.none { it is ClientMessage.Screenshot }, "nessuna immagine senza richiesta")
        val first = r.wire.sent.filterIsInstance<ClientMessage.Text>().single()
        r.wire.server(ServerMessage.Done(first.turnId))
        runCurrent()

        r.session.sendText("Di cosa parla questa pagina?")
        runCurrent()
        val tail = r.wire.kinds().takeLast(3)
        assertEquals(listOf("Context", "Screenshot", "Text"), tail)
        val shot = r.wire.sent.filterIsInstance<ClientMessage.Screenshot>().single()
        assertEquals("screen", shot.source)
        assertEquals(r.wire.sent.filterIsInstance<ClientMessage.Text>().last().turnId, shot.turnId)
    }

    @Test fun spokenLookRequestIsRedoneAsTextWithTheScreenshot() = runTest {
        val r = VisionRig(this, { it in 500..1500 }, Eyes(VisionInputs(screenAvailable = true)))
        r.session.start()
        advanceTimeBy(2400)
        val first = r.wire.sent.filterIsInstance<ClientMessage.AudioStart>().single().turnId
        assertTrue(r.wire.sent.none { it is ClientMessage.Screenshot }, "a fine parlato non si sa ancora cosa ha detto")

        r.wire.server(ServerMessage.Transcript(first, "Cosa vedi sullo schermo?", final = true))
        runCurrent()
        // annullato il turno a voce, rifatto come testo con lo screenshot davanti
        assertEquals(first, r.wire.sent.filterIsInstance<ClientMessage.Cancel>().single().turnId)
        val shot = r.wire.sent.filterIsInstance<ClientMessage.Screenshot>().single()
        val text = r.wire.sent.filterIsInstance<ClientMessage.Text>().single()
        assertEquals(shot.turnId, text.turnId)
        assertTrue(shot.turnId != first)
        assertEquals("Cosa vedi sullo schermo?", text.text)
        assertEquals(listOf("Cancel", "Screenshot", "Text"), r.wire.kinds().takeLast(3))

        // il `done {cancelled}` del turno vecchio non chiude quello nuovo e non fa eventi
        r.wire.server(ServerMessage.Done(first, cancelled = true))
        runCurrent()
        assertEquals(VoicePhase.THINKING, r.session.state.value.phase)
        assertTrue(r.events.isEmpty())

        r.wire.server(ServerMessage.TextDone(text.turnId, "Un articolo sul meteo."))
        r.wire.server(ServerMessage.Done(text.turnId))
        runCurrent()
        val done = assertIs<VoiceEvent.TurnCompleted>(r.events.single())
        assertEquals("Cosa vedi sullo schermo?", done.userText)
        assertEquals(ImageSource.SCREEN, done.image?.source)
        // la misura parte ancora dalla fine del parlato del turno a voce
        assertNotNull(done.latency?.audioEndToTranscriptMs)
    }

    @Test fun ordinarySpokenTurnIsNotRedone() = runTest {
        val r = VisionRig(this, { it in 500..1500 }, Eyes(VisionInputs(screenAvailable = true)))
        r.session.start()
        advanceTimeBy(2400)
        val id = r.wire.sent.filterIsInstance<ClientMessage.AudioStart>().single().turnId
        r.wire.server(ServerMessage.Transcript(id, "Timer di tre minuti", final = true))
        runCurrent()
        assertTrue(r.wire.sent.none { it is ClientMessage.Cancel || it is ClientMessage.Screenshot })
        r.wire.server(ServerMessage.Done(id))
        runCurrent()
        assertNull((r.events.single() as VoiceEvent.TurnCompleted).image)
    }

    @Test fun multipartTurnCarriesImageSourceAndJson() = runTest {
        var body = ""
        var ctype = ""
        val engine = MockEngine { req ->
            body = req.body.toByteArray().decodeToString()
            ctype = req.body.contentType.toString()
            respond("""{"session_id":"s1","text":"Vedo un grafico."}""", headers = headersOf(HttpHeaders.ContentType, "application/json"))
        }
        val api = BrainApi("https://assist.example", "sbmcp_x", brainHttpClient(engine))
        val img = ImageAttachment("JPEGDATA".encodeToByteArray(), ImageSource.GALLERY, 10, 10)
        val resp = api.assistWithImage(AssistRequest(sessionId = "s0", text = "cos'è?"), img)
        assertEquals("Vedo un grafico.", resp.text)
        assertTrue(ctype.startsWith("multipart/form-data"), ctype)
        // Ktor scrive `name=image` senza virgolette: python-multipart (Starlette) accetta entrambe le forme.
        fun part(name: String) = Regex("name=\"?$name\"?[;\r]").containsMatchIn(body)
        assertTrue(part("image") && "filename=\"gallery.jpg\"" in body, body)
        assertTrue("Content-Type: image/jpeg" in body)
        assertTrue("JPEGDATA" in body)
        assertTrue(part("source") && "gallery" in body)
        assertTrue(part("json") && "\"session_id\":\"s0\"" in body)
        assertTrue(part("text"))
    }
}
