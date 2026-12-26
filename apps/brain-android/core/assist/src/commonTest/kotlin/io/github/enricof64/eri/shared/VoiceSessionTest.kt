// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.car.CarPhoneTools
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.EndpointEvent
import io.github.enricof64.eri.shared.assist.voice.Endpointer
import io.github.enricof64.eri.shared.assist.voice.EndpointerConfig
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.VoiceConfig
import io.github.enricof64.eri.shared.assist.voice.VoiceConfirmPort
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.TurnOptions
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerGate
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerGateConfig
import io.github.enricof64.eri.shared.device.ConfirmEdits
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.Prepared
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CompletableDeferred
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
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

// ── Finti: microfono a copione, server a copione, altoparlante che registra ──

private val SPEECH = ShortArray(512) { if (it % 2 == 0) 8000 else -8000 }
private val SILENCE = ShortArray(512)

/** Il microfono: un frame ogni 32 ms (tempo virtuale), voce dove dice il copione. */
private class ScriptedMic(private val script: () -> Boolean) : AudioCapture {
    var opened = 0
    override fun frames(): Flow<ShortArray> = flow {
        opened++
        while (true) {
            delay(32)
            emit(if (script()) SPEECH.copyOf() else SILENCE.copyOf())
        }
    }
}

/** Un microfono a livelli: il copione dà il frame (voce forte, brusio, silenzio). */
private class FrameMic(private val script: () -> ShortArray) : AudioCapture {
    override fun frames(): Flow<ShortArray> = flow {
        while (true) {
            delay(32)
            emit(script().copyOf())
        }
    }
}

/** Brusio di un bar: voci lontane a ~-32 dBFS (per la VAD a energia, -38 dB, sono "voce")... */
private val CHATTER = ShortArray(512) { if (it % 2 == 0) 800 else -800 }
/** ...e le pause fra le voci a ~-40 dBFS (non voce): da qui il telefono impara il fondo. */
private val CHATTER_GAP = ShortArray(512) { if (it % 2 == 0) 330 else -330 }

private class FakeTransport : AssistTransport {
    val toClient = Channel<AssistFrame>(Channel.UNLIMITED)
    val sent = mutableListOf<ClientMessage>()
    var audioBytes = 0
    /** Every audio byte sent, in order (SPEC §174: what reaches the server's STT). */
    val audio = mutableListOf<Byte>()
    override val incoming: Flow<AssistFrame> = toClient.consumeAsFlow()
    override suspend fun send(message: ClientMessage) { sent += message }
    override suspend fun sendAudio(pcm: ByteArray) { audioBytes += pcm.size; audio += pcm.toList() }
    override suspend fun close() { toClient.close() }
    fun server(m: ServerMessage) { toClient.trySend(AssistFrame.Message(WsCodec.decodeServer(WsCodec.encodeServer(m)))) }
    fun audio(bytes: Int) { toClient.trySend(AssistFrame.Audio(ByteArray(bytes))) }
    inline fun <reified T : ClientMessage> all(): List<T> = sent.filterIsInstance<T>()
}

private class FakePlayback : AudioPlayback {
    var written = 0
    var stops = 0
    var started = 0
    var drained = CompletableDeferred<Unit>().also { it.complete(Unit) }
    /** SPEC §161: what [playedMs] answers (null = unknown, like a device without a position). */
    var played: Long? = null
    override fun start(sampleRate: Int) { started++ }
    override fun write(pcm: ByteArray) { written += pcm.size }
    override suspend fun drain() = drained.await()
    override fun stop() { stops++; drained.complete(Unit) }
    override fun playedMs(): Long? = played
}

private class Tool(override val name: String, override val risk: Risk, private val missing: DevicePermission? = null) : DeviceTool {
    var runs = 0
    var lastArgs: JsonObject? = null
    override val description = name
    override val parameters = buildJsonObject { put("type", "object") }
    override suspend fun prepare(args: JsonObject): Prepared =
        missing?.let { Prepared.Done(DeviceErrors.permissionRequired(it)) } ?: Prepared.Ready(args)
    override suspend fun execute(args: JsonObject): DeviceToolResult { runs++; lastArgs = args; return DeviceToolResult.ok("ok") }
}

private class Rig(
    val test: TestScope,
    speech: (Long) -> Boolean,
    agent: DeviceAgent? = null,
    config: VoiceConfig = VoiceConfig(),
    turnOptions: (() -> TurnOptions)? = null,
    frames: ((Long) -> ShortArray)? = null,
    voiceConfirm: VoiceConfirmPort? = null,
    speakerGate: SpeakerGate? = null,
) {
    val logLines = mutableListOf<String>()
    val transport = FakeTransport()
    val playback = FakePlayback()
    val mic = ScriptedMic { speech(test.testScheduler.currentTime) }
    private val capture: AudioCapture = frames?.let { f -> FrameMic { f(test.testScheduler.currentTime) } } ?: mic
    var micActive = false
    val session = AssistVoiceSession(
        scope = test.backgroundScope,
        connect = { hello -> transport.sent += hello; transport },
        hello = ClientMessage.Hello("test", "dev"),
        capture = capture,
        vad = EnergyVad(),
        playback = playback,
        agent = agent,
        config = config,
        clock = { test.testScheduler.currentTime },
        onMicActive = { micActive = it },
        turnOptions = turnOptions,
        voiceConfirm = voiceConfirm,
        speakerGate = speakerGate,
        log = { logLines += it },
    )
    val events = mutableListOf<VoiceEvent>()
    init { test.backgroundScope.launch { session.events.collect { events += it } } }
    val phase get() = session.state.value.phase
}

/** SPEC §82: says nothing aloud, «hears» the scripted answers in order. */
private class FakeConfirmPort(vararg answers: List<String>) : VoiceConfirmPort {
    val said = mutableListOf<String>()
    var heardWavs = 0
    private val queue = ArrayDeque(answers.toList())
    override suspend fun say(text: String) { said += text }
    override suspend fun transcribe(wav: ByteArray): List<String> { heardWavs++; return queue.removeFirstOrNull().orEmpty() }
}

/** Parla da 500 ms a 1500 ms dopo l'apertura, poi silenzio. */
private fun oneUtterance(t: Long) = t in 500..1500

class VoiceSessionTest {

    @Test fun endpointerOpensAfterSustainedSpeechAndClosesAfterSilence() {
        val e = Endpointer(EndpointerConfig(frameMs = 32, speechStartMs = 96, endSilenceMs = 640))
        e.arm(null)
        assertEquals(EndpointEvent.NONE, e.onFrame(true))
        assertEquals(EndpointEvent.NONE, e.onFrame(false)) // un clic isolato non apre
        assertEquals(EndpointEvent.NONE, e.onFrame(true))
        assertEquals(EndpointEvent.NONE, e.onFrame(true))
        assertEquals(EndpointEvent.SPEECH_START, e.onFrame(true))
        repeat(19) { assertEquals(EndpointEvent.NONE, e.onFrame(false)) }
        assertEquals(EndpointEvent.SPEECH_END, e.onFrame(false))
    }

    @Test fun endpointerTimesOutWithoutSpeech() {
        val e = Endpointer()
        e.arm(320)
        repeat(9) { assertEquals(EndpointEvent.NONE, e.onFrame(false)) }
        assertEquals(EndpointEvent.NO_SPEECH_TIMEOUT, e.onFrame(false))
    }

    @Test fun pcmIsLittleEndianAndLevelsAreSane() {
        val b = Pcm.toBytes(shortArrayOf(0x1234, -2))
        assertEquals(listOf(0x34, 0x12, 0xFE, 0xFF), b.map { it.toInt() and 0xFF })
        assertEquals(listOf<Short>(0x1234, -2), Pcm.toShorts(b).toList())
        assertEquals(0f, Pcm.level(SILENCE))
        assertTrue(Pcm.level(SPEECH) > 0.9f)
        assertTrue(EnergyVad().isSpeech(SPEECH))
    }

    @Test fun voiceTurnStreamsAudioThenPlaysAnswerAndListensAgain() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        runCurrent()
        assertEquals(VoicePhase.LISTENING, r.phase)
        assertTrue(r.micActive)
        assertIs<ClientMessage.Hello>(r.transport.sent.first())

        advanceTimeBy(700)
        assertEquals(VoicePhase.HEARING, r.phase)
        val start = r.transport.all<ClientMessage.AudioStart>().single()

        // 1,0 s di voce + 640 ms di silenzio della VAD
        advanceTimeBy(1600)
        assertEquals(VoicePhase.THINKING, r.phase)
        val end = r.transport.all<ClientMessage.AudioEnd>().single()
        assertEquals(start.turnId, end.turnId)
        // pre-roll (480 ms) + voce: almeno un secondo di audio a 16 kHz
        assertTrue(r.transport.audioBytes >= 32_000, "audio inviato: ${r.transport.audioBytes}")

        val id = start.turnId
        r.transport.server(ServerMessage.Transcript(id, "Quali luci sono accese?", final = true))
        advanceTimeBy(300)
        r.transport.server(ServerMessage.TextDelta(id, "Nessuna luce "))
        r.transport.server(ServerMessage.AudioStart(id, 24_000))
        advanceTimeBy(500)
        r.transport.audio(4800)
        runCurrent()
        assertEquals(VoicePhase.SPEAKING, r.phase)
        assertEquals("Quali luci sono accese?", r.session.state.value.transcript)
        r.transport.server(ServerMessage.TextDone(id, "Nessuna luce è accesa."))
        r.transport.server(ServerMessage.AudioEnd(id))
        r.transport.server(ServerMessage.Done(id, expectFollowup = false, timings = Timings(stt = 290.0, total = 1200.0)))
        runCurrent()

        val done = r.events.filterIsInstance<VoiceEvent.TurnCompleted>().single()
        assertEquals("Quali luci sono accese?", done.userText)
        assertEquals("Nessuna luce è accesa.", done.answer)
        val lat = assertNotNull(done.latency)
        val firstAudio = assertNotNull(lat.audioEndToFirstAudioMs)
        assertEquals(800L, firstAudio - assertNotNull(lat.audioEndToTranscriptMs))
        // dall'ultimo frame con voce c'è in più l'attesa della VAD (640 ms)
        assertEquals(640L, assertNotNull(lat.speechEndToFirstAudioMs) - firstAudio)
        assertEquals(290.0, lat.server?.stt)
        assertEquals(4800, r.playback.written)
        // conversazione continua: di nuovo in ascolto per il seguito
        assertEquals(VoicePhase.LISTENING, r.phase)
        assertTrue(r.session.state.value.followup)

        // nessuno parla per 6 s → si chiude il microfono
        advanceTimeBy(6_200)
        assertEquals(VoicePhase.IDLE, r.phase)
        assertTrue(!r.micActive)
    }

    @Test fun chatVoiceModeNamesConversationAndModelOnEveryTurn() = runTest {
        var model: String? = null
        val r = Rig(this, { t -> t in 500..1500 || t in 4000..5000 }, turnOptions = { TurnOptions("conv-7", model) })
        val seen = mutableListOf<VoiceState>()
        backgroundScope.launch { r.session.state.collect { seen += it } }
        r.session.start()
        advanceTimeBy(2400)
        val first = r.transport.all<ClientMessage.AudioEnd>().single()
        assertEquals("conv-7", first.conversationId)
        assertNull(first.model)
        assertEquals(first.turnId, r.session.state.value.turnId)
        r.transport.server(ServerMessage.Transcript(first.turnId, "Prima domanda", final = true))
        r.transport.server(ServerMessage.TextDone(first.turnId, "Prima risposta"))
        r.transport.server(ServerMessage.Done(first.turnId, expectFollowup = false))
        runCurrent()
        // the «Reason» toggle turned on meanwhile: the next turn asks for it
        model = "eri-high"
        advanceTimeBy(3600)
        val second = r.transport.all<ClientMessage.AudioEnd>().last()
        assertTrue(second.turnId != first.turnId)
        assertEquals("eri-high", second.model)
        // a snapshot never pairs the new turn with the previous turn's text
        assertTrue(seen.none { it.turnId == second.turnId && (it.transcript == "Prima domanda" || it.answer == "Prima risposta") })
        // the encoded message carries both (absent ones do not travel)
        val wire = WsCodec.encode(second)
        assertTrue(wire.contains("\"conversation_id\":\"conv-7\"") && wire.contains("\"model\":\"eri-high\""), wire)
        assertFalse(WsCodec.encode(ClientMessage.AudioEnd("t")).contains("model"))
    }

    @Test fun bargeInCancelsErisTurnAndOpensANewOne() = runTest {
        // prima frase 0,5-1,5 s; poi l'utente parla sopra ERI da 4,0 s
        val r = Rig(this, { t -> t in 500..1500 || t in 4000..5000 })
        r.session.start()
        advanceTimeBy(2400)
        val first = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.AudioStart(first, 24_000))
        r.transport.audio(9600)
        advanceTimeBy(500)
        assertEquals(VoicePhase.SPEAKING, r.phase)

        advanceTimeBy(1500) // 4,4 s: 400 ms di voce sopra ERI
        val cancel = r.transport.all<ClientMessage.Cancel>().single()
        assertEquals(first, cancel.turnId)
        assertTrue(r.playback.stops >= 1)
        val starts = r.transport.all<ClientMessage.AudioStart>()
        assertEquals(2, starts.size)
        assertEquals(VoicePhase.HEARING, r.phase)
        // l'audio del turno annullato che arriva in ritardo non suona più
        val before = r.playback.written
        r.transport.audio(4800)
        runCurrent()
        assertEquals(before, r.playback.written)
        // e il `done {cancelled}` del vecchio turno non tocca quello nuovo
        r.transport.server(ServerMessage.Done(first, cancelled = true))
        advanceTimeBy(1400)
        assertEquals(VoicePhase.THINKING, r.phase)
        assertEquals(starts[1].turnId, r.transport.all<ClientMessage.AudioEnd>().last().turnId)
        assertTrue(r.events.filterIsInstance<VoiceEvent.TurnCompleted>().single().cancelled)
    }

    @Test fun riskyDeviceActionWaitsForConfirmation() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val timer = Tool("set_timer", Risk.LOW)
        val r = Rig(this, ::oneUtterance, DeviceAgent(listOf(sms, timer)))
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId

        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "set_timer", risk = Risk.LOW))
        runCurrent()
        assertEquals(1, timer.runs) // basso rischio: niente conferma
        assertEquals(1, r.session.state.value.actionsDone)

        r.transport.server(ServerMessage.DeviceActionRequest("a2", id, "send_sms", risk = Risk.HIGH, confirmText = "Mando a Bob «arrivo»?"))
        runCurrent()
        assertEquals(VoicePhase.CONFIRMING, r.phase)
        assertEquals("a2", r.session.state.value.pendingAction?.id)
        assertEquals(0, sms.runs)
        r.session.resolveConfirmation(true)
        runCurrent()
        assertEquals(1, sms.runs)
        assertEquals(VoicePhase.THINKING, r.phase)
        val results = r.transport.all<ClientMessage.ActionResult>()
        assertEquals(listOf("a1" to true, "a2" to true), results.map { it.id to it.ok })
    }

    @Test fun refusedConfirmationReportsFailure() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val r = Rig(this, ::oneUtterance, DeviceAgent(listOf(sms)))
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", risk = Risk.HIGH))
        runCurrent()
        r.session.resolveConfirmation(false)
        runCurrent()
        assertEquals(0, sms.runs)
        val res = r.transport.all<ClientMessage.ActionResult>().single()
        assertEquals(false, res.ok)
    }

    @Test fun editedArgumentsAreExecuted() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val r = Rig(this, ::oneUtterance, DeviceAgent(listOf(sms)))
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        val args = buildJsonObject { put("to", "Bob"); put("text", "arrivo") }
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", args, Risk.HIGH))
        runCurrent()
        val pending = assertNotNull(r.session.state.value.pendingAction)
        r.session.editPendingAction(ConfirmEdits.withEdit(pending, "arrivo tra 5 minuti"))
        runCurrent()
        r.session.resolveConfirmation(true)
        runCurrent()
        assertEquals("arrivo tra 5 minuti", (sms.lastArgs?.get("text") as? JsonPrimitive)?.content)
    }

    // ── SPEC §82: answering the confirmation by voice ───────────────────────

    private fun smsArgs() = buildJsonObject { put("to", "Bob"); put("text", "arrivo") }

    @Test fun spokenYesRunsTheActionAndIsNeverATurn() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("sì"))
        val r = Rig(this, { t -> t in 500..1500 || t in 3000..3400 }, DeviceAgent(listOf(sms)), voiceConfirm = port)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", smsArgs(), Risk.HIGH))
        runCurrent()
        assertEquals(VoicePhase.CONFIRMING, r.phase)
        // ERI says what will really happen, then listens
        assertEquals(listOf("Mando a Bob: arrivo. Confermi?"), port.said)
        assertTrue(r.session.state.value.confirmListening)
        advanceTimeBy(2500)
        assertEquals(1, sms.runs)
        assertEquals(1, port.heardWavs)
        assertEquals(true, r.transport.all<ClientMessage.ActionResult>().single().ok)
        // the answer never went to the server as a new turn
        assertEquals(1, r.transport.all<ClientMessage.AudioStart>().size)
        assertFalse(r.session.state.value.confirmListening)
    }

    @Test fun spokenNoDropsTheAction() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("no, lascia stare"))
        val r = Rig(this, { t -> t in 500..1500 || t in 3000..3400 }, DeviceAgent(listOf(sms)), voiceConfirm = port)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", smsArgs(), Risk.HIGH))
        advanceTimeBy(2500)
        assertEquals(0, sms.runs)
        assertEquals(false, r.transport.all<ClientMessage.ActionResult>().single().ok)
    }

    @Test fun spokenEditChangesTheTextAndAsksAgain() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("cambia il testo in arrivo tra 5 minuti"), listOf("manda"))
        val r = Rig(this, { t -> t in 500..1500 || t in 3000..3400 || t in 5000..5400 }, DeviceAgent(listOf(sms)), voiceConfirm = port)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", smsArgs(), Risk.HIGH))
        advanceTimeBy(5000)
        assertEquals(listOf("Mando a Bob: arrivo. Confermi?", "Mando a Bob: arrivo tra 5 minuti. Confermi?"), port.said)
        assertEquals(1, sms.runs)
        assertEquals("arrivo tra 5 minuti", (sms.lastArgs?.get("text") as? JsonPrimitive)?.content)
    }

    @Test fun unclearAnswersLeaveTheButtonsAndATapStillDecides() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("boh forse più tardi"), listOf("mmm"))
        val r = Rig(this, { t -> t in 500..1500 || t in 3000..3400 || t in 5000..5400 }, DeviceAgent(listOf(sms)), voiceConfirm = port)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", smsArgs(), Risk.HIGH))
        advanceTimeBy(6000)
        // two unclear answers: nothing runs, the card waits for a tap
        assertEquals(0, sms.runs)
        assertEquals(VoicePhase.CONFIRMING, r.phase)
        assertEquals("Non ho capito. Sì o no?", port.said.last())
        r.session.resolveConfirmation(true)
        runCurrent()
        assertEquals(1, sms.runs)
    }

    @Test fun typedTurnKeepsButtonsOnly() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("sì"))
        val r = Rig(this, { false }, DeviceAgent(listOf(sms)), voiceConfirm = port)
        r.session.start(listenNow = false)
        runCurrent()
        r.session.sendText("scrivi a Bob arrivo")
        runCurrent()
        val id = r.transport.all<ClientMessage.Text>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", smsArgs(), Risk.HIGH))
        advanceTimeBy(3000)
        assertTrue(port.said.isEmpty())
        assertEquals(VoicePhase.CONFIRMING, r.phase)
        r.session.resolveConfirmation(false)
        runCurrent()
        assertEquals(0, sms.runs)
    }

    @Test fun missingPermissionAnswersWithoutConfirmationCard() = runTest {
        val sms = Tool("send_sms", Risk.HIGH, missing = DevicePermission.SMS)
        val r = Rig(this, ::oneUtterance, DeviceAgent(listOf(sms)))
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", risk = Risk.HIGH))
        runCurrent()
        assertEquals(VoicePhase.THINKING, r.phase) // nessuna scheda
        val res = r.transport.all<ClientMessage.ActionResult>().single()
        assertEquals(false, res.ok)
        assertEquals(DevicePermission.SMS, DeviceErrors.missingPermission(res.error))
        assertEquals(DevicePermission.SMS, DeviceErrors.missingPermission(r.session.state.value.lastAction?.detail))
        assertEquals(0, sms.runs)
    }

    // ── SPEC §172: the phone tools of ERI Chat's car call ───────────────────

    @Test fun carCallReadsTheMessagesWithoutAskingAndConfirmsAnSmsByVoice() = runTest {
        val read = Tool("read_notifications", Risk.MEDIUM)
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("sì"))
        val agent = CarPhoneTools.agent(listOf(read, sms))
        val r = Rig(this, { t -> t in 500..1500 || t in 3000..3400 }, agent, voiceConfirm = port)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        // «leggimi i messaggi»: announced LOW in the car, runs at once
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "read_notifications", risk = Risk.LOW))
        runCurrent()
        assertEquals(1, read.runs)
        assertTrue(port.said.isEmpty())
        // «scrivi a Anna che arrivo tra 10 minuti»: said, heard, then sent
        val args = buildJsonObject { put("to", "Anna"); put("text", "arrivo tra 10 minuti") }
        r.transport.server(ServerMessage.DeviceActionRequest("a2", id, "send_sms", args, Risk.HIGH))
        runCurrent()
        assertEquals(listOf("Mando a Anna: arrivo tra 10 minuti. Confermi?"), port.said)
        assertEquals(0, sms.runs)
        advanceTimeBy(2500)
        assertEquals(1, sms.runs)
        assertEquals(listOf("a1" to true, "a2" to true), r.transport.all<ClientMessage.ActionResult>().map { it.id to it.ok })
    }

    @Test fun carCallMissingPermissionTellsWhatToEnableWithoutACard() = runTest {
        val call = Tool("call", Risk.HIGH, missing = DevicePermission.PHONE)
        val port = FakeConfirmPort(listOf("sì"))
        val r = Rig(this, ::oneUtterance, CarPhoneTools.agent(listOf(call)), voiceConfirm = port)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "call", buildJsonObject { put("to", "Anna") }, Risk.HIGH))
        runCurrent()
        assertEquals(VoicePhase.THINKING, r.phase)        // no «Confermi?» for a call that cannot start
        assertTrue(port.said.isEmpty())
        val res = r.transport.all<ClientMessage.ActionResult>().single()
        assertFalse(res.ok)
        assertEquals(DevicePermission.PHONE, DeviceErrors.missingPermission(res.error))
        assertTrue(CarPhoneTools.SETUP_PAGE in res.error.orEmpty())
        assertEquals(0, call.runs)
    }

    @Test fun carCallSpokenNoPlacesNoCall() = runTest {
        val call = Tool("call", Risk.HIGH)
        val port = FakeConfirmPort(listOf("no"))
        val r = Rig(this, { t -> t in 500..1500 || t in 3000..3400 }, CarPhoneTools.agent(listOf(call)), voiceConfirm = port)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "call", buildJsonObject { put("to", "Anna"); put("name", "Anna") }, Risk.HIGH))
        runCurrent()
        assertEquals(listOf("Chiamo Anna. Confermi?"), port.said)
        advanceTimeBy(2500)
        assertEquals(0, call.runs)
        assertEquals(false, r.transport.all<ClientMessage.ActionResult>().single().ok)
    }

    @Test fun textTurnDoesNotOpenTheMicrophoneAfterwards() = runTest {
        val r = Rig(this, { false })
        r.session.start(listenNow = false)
        runCurrent()
        r.session.sendText("Che tempo fa?")
        runCurrent()
        val t = r.transport.all<ClientMessage.Text>().single()
        assertEquals(VoicePhase.THINKING, r.phase)
        r.transport.server(ServerMessage.TextDone(t.turnId, "Sole."))
        r.transport.server(ServerMessage.Done(t.turnId))
        runCurrent()
        assertEquals(VoicePhase.IDLE, r.phase)
        assertEquals(0, r.mic.opened)
    }

    @Test fun textModeSilencesERIAndClosesTheMicrophoneWhileTheAnswerKeepsComing() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.Transcript(id, "Che ore sono?", final = true))
        r.transport.server(ServerMessage.TextDelta(id, "Sono "))
        r.transport.server(ServerMessage.AudioStart(id, 24_000))
        r.transport.audio(4800)
        runCurrent()
        assertEquals(VoicePhase.SPEAKING, r.phase)
        assertTrue(r.micActive)
        val stopsBefore = r.playback.stops

        // the user taps the text field: mic and voice off at once, the turn goes on as text
        r.session.enterTextMode()
        runCurrent()
        assertTrue(r.session.state.value.textMode)
        assertFalse(r.micActive)
        assertTrue(r.playback.stops > stopsBefore)
        assertEquals(VoicePhase.THINKING, r.phase)
        r.transport.audio(4800)
        r.transport.server(ServerMessage.AudioStart(id, 24_000))
        r.transport.audio(4800)
        r.transport.server(ServerMessage.TextDelta(id, "le dieci."))
        runCurrent()
        assertEquals(4800, r.playback.written) // nothing more played
        assertEquals("Sono le dieci.", r.session.state.value.answer)
        r.transport.server(ServerMessage.Done(id))
        runCurrent()
        // no follow-up listening in text mode
        assertEquals(VoicePhase.IDLE, r.phase)
        assertFalse(r.micActive)
        assertEquals(1, r.mic.opened)
        assertTrue(r.transport.all<ClientMessage.Cancel>().isEmpty())

        // a typed turn: answered as text only, the microphone stays shut
        r.session.sendText("E domani?")
        runCurrent()
        val t = r.transport.all<ClientMessage.Text>().single()
        r.transport.server(ServerMessage.AudioStart(t.turnId, 24_000))
        r.transport.audio(4800)
        r.transport.server(ServerMessage.TextDone(t.turnId, "Pioggia."))
        r.transport.server(ServerMessage.Done(t.turnId))
        runCurrent()
        assertEquals(VoicePhase.IDLE, r.phase)
        assertEquals(4800, r.playback.written)
        assertEquals(1, r.mic.opened)
        assertEquals(
            listOf("Che ore sono?" to "Sono le dieci.", "E domani?" to "Pioggia."),
            r.session.state.value.history.map { it.userText to it.answer },
        )

        // the mic button goes back to voice mode explicitly
        r.session.toggleMic()
        runCurrent()
        assertFalse(r.session.state.value.textMode)
        assertEquals(VoicePhase.LISTENING, r.phase)
        assertTrue(r.micActive)
    }

    @Test fun textModeWhileTheUserIsSpeakingDropsTheSentence() = runTest {
        val r = Rig(this, { t -> t >= 500 })
        r.session.start()
        advanceTimeBy(800)
        assertEquals(VoicePhase.HEARING, r.phase)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.session.enterTextMode()
        runCurrent()
        assertEquals(VoicePhase.IDLE, r.phase)
        assertFalse(r.micActive)
        assertEquals(id, r.transport.all<ClientMessage.Cancel>().single().turnId)
        assertTrue(r.transport.all<ClientMessage.AudioEnd>().isEmpty())
        advanceTimeBy(3000)
        assertEquals(VoicePhase.IDLE, r.phase)
        assertTrue(r.session.state.value.history.isEmpty())
    }

    @Test fun historyKeepsTheFinishedExchangesAndNeverTheLiveTurn() = runTest {
        val r = Rig(this, { false })
        val seen = mutableListOf<VoiceState>()
        backgroundScope.launch { r.session.state.collect { seen += it } }
        r.session.start(listenNow = false)
        runCurrent()
        r.session.sendText("Ciao")
        runCurrent()
        val t = r.transport.all<ClientMessage.Text>().single()
        r.transport.server(ServerMessage.TextDelta(t.turnId, "Ciao "))
        runCurrent()
        assertTrue(r.session.state.value.turnActive)
        assertTrue(r.session.state.value.history.isEmpty())
        r.transport.server(ServerMessage.TextDone(t.turnId, "Ciao Alice!"))
        r.transport.server(ServerMessage.Done(t.turnId))
        runCurrent()
        val h = r.session.state.value.history.single()
        assertEquals("Ciao" to "Ciao Alice!", h.userText to h.answer)
        // no snapshot shows the turn as live AND in the history
        assertTrue(seen.none { s -> s.turnActive && s.history.any { it.turnId == s.turnId } })
    }

    @Test fun continueInChatIsOfferedOnlyAfterAStoredExchangeAndOutsideATurn() = runTest {
        val r = Rig(this, { false })
        r.session.start(listenNow = false)
        runCurrent()
        assertFalse(r.session.state.value.canContinueInChat)
        r.session.sendText("Che tempo fa?")
        runCurrent()
        val t1 = r.transport.all<ClientMessage.Text>().single()
        assertTrue(r.session.state.value.turnActive)
        assertFalse(r.session.state.value.canContinueInChat)
        r.transport.server(ServerMessage.TextDone(t1.turnId, "Sole."))
        r.transport.server(ServerMessage.Done(t1.turnId, conversationId = "conv1", messageId = "m1"))
        runCurrent()
        assertEquals("conv1", r.session.state.value.conversationId)
        assertEquals("m1", r.session.state.value.firstMessageId)
        assertEquals("m1", r.session.state.value.lastMessageId)
        assertFalse(r.session.state.value.turnActive)
        assertTrue(r.session.state.value.canContinueInChat)
        // a second question in flight: no hand-off (it would cancel the turn)
        r.session.sendText("E domani?")
        runCurrent()
        assertFalse(r.session.state.value.canContinueInChat)
        val t2 = r.transport.all<ClientMessage.Text>().last()
        r.transport.server(ServerMessage.Done(t2.turnId, cancelled = true, conversationId = "other"))
        runCurrent()
        // a cancelled turn does not move the conversation
        assertEquals("conv1", r.session.state.value.conversationId)
        assertTrue(r.session.state.value.canContinueInChat)
        // a third answered turn extends the range of this Assist's turns
        r.session.sendText("E sabato?")
        runCurrent()
        val t3 = r.transport.all<ClientMessage.Text>().last()
        r.transport.server(ServerMessage.Done(t3.turnId, conversationId = "conv1", messageId = "m3"))
        runCurrent()
        assertEquals("m1", r.session.state.value.firstMessageId)
        assertEquals("m3", r.session.state.value.lastMessageId)
    }

    @Test fun answersWithoutAConversationDoNotOfferTheChat() = runTest {
        val r = Rig(this, { false })
        r.session.start(listenNow = false)
        runCurrent()
        r.session.sendText("Ciao")
        runCurrent()
        val t = r.transport.all<ClientMessage.Text>().single()
        r.transport.server(ServerMessage.Done(t.turnId))
        runCurrent()
        assertNull(r.session.state.value.conversationId)
        assertFalse(r.session.state.value.canContinueInChat)
    }

    @Test fun emptyTranscriptGoesBackToListening() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.Done(id, empty = true))
        runCurrent()
        assertEquals(VoicePhase.LISTENING, r.phase)
    }

    // ── Turni di solo rumore (13/10: un "Grazie." inventato da Whisper) ────

    @Test fun shortNoiseBurstIsDiscardedWithoutReachingWhisper() = runTest {
        // un colpo di 100 ms apre il turno (96 ms di "voce"), poi più niente; dopo, una frase vera
        val r = Rig(this, { t -> t in 500..600 || t in 3000..4000 })
        r.session.start()
        advanceTimeBy(1600)
        val noise = r.transport.all<ClientMessage.AudioStart>().single().turnId
        // niente audio_end: il server riceve cancel e butta l'audio
        assertTrue(r.transport.all<ClientMessage.AudioEnd>().isEmpty())
        assertEquals(noise, r.transport.all<ClientMessage.Cancel>().single().turnId)
        assertEquals(VoicePhase.LISTENING, r.phase)
        assertTrue(r.micActive)
        assertEquals("", r.session.state.value.transcript)
        // la frase vera dopo il rumore passa normalmente (fine a ~4,64 s)
        advanceTimeBy(3400)
        val end = r.transport.all<ClientMessage.AudioEnd>().single()
        assertTrue(end.turnId != noise)
        r.transport.server(ServerMessage.Done(noise, cancelled = false))
        r.transport.server(ServerMessage.Done(end.turnId, empty = true))
        runCurrent()
        // il turno scartato non produce eventi né storia
        assertTrue(r.events.filterIsInstance<VoiceEvent.TurnCompleted>().none { it.turnId == noise })
        assertTrue(r.session.state.value.history.isEmpty())
    }

    @Test fun steadyChatterAroundIsNotATurnButTheNearVoiceIs() = runTest {
        // 3 s di brusio (la VAD dice voce), poi silenzio, poi l'utente vicino al telefono
        val r = Rig(this, { false }, frames = { t ->
            when (t) {
                in 0..3000 -> if ((t / 32) % 4 == 3L) CHATTER_GAP else CHATTER
                in 4000..5000 -> SPEECH
                else -> SILENCE
            }
        })
        r.session.start()
        advanceTimeBy(6000)
        val starts = r.transport.all<ClientMessage.AudioStart>()
        assertEquals(2, starts.size)
        assertEquals(starts[0].turnId, r.transport.all<ClientMessage.Cancel>().single().turnId)
        assertEquals(starts[1].turnId, r.transport.all<ClientMessage.AudioEnd>().single().turnId)
    }

    @Test fun manyNoiseTurnsInARowCloseTheMicrophone() = runTest {
        // un colpo ogni secondo, per sempre: dopo 4 turni scartati il microfono si chiude
        val r = Rig(this, { t -> t % 1000 in 500..600 })
        r.session.start()
        advanceTimeBy(6000)
        assertEquals(4, r.transport.all<ClientMessage.Cancel>().size)
        assertTrue(r.transport.all<ClientMessage.AudioEnd>().isEmpty())
        assertEquals(VoicePhase.IDLE, r.phase)
        assertFalse(r.micActive)
    }

    @Test fun theTailOfErisVoiceDoesNotOpenTheFollowUpTurn() = runTest {
        // risposta finita a 2,4 s; 220 ms di "voce" subito dopo (coda/eco di ERI)
        val r = Rig(this, { t -> t in 500..1500 || t in 2400..2620 })
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioEnd>().single().turnId
        r.transport.server(ServerMessage.TextDone(id, "Fatto."))
        r.transport.server(ServerMessage.Done(id, expectFollowup = false))
        runCurrent()
        assertEquals(VoicePhase.LISTENING, r.phase)
        advanceTimeBy(1000)
        assertEquals(1, r.transport.all<ClientMessage.AudioStart>().size)
        assertEquals(VoicePhase.LISTENING, r.phase)
    }

    @Test fun lostConnectionThatNeverComesBackIsReported() = runTest {
        // the same dead transport every time: each "reconnection" drops at once, without a frame
        val r = Rig(this, { false })
        r.session.start()
        runCurrent()
        r.transport.toClient.close()
        runCurrent()
        // first the session tries to get it back, quietly
        assertTrue(r.session.state.value.reconnecting)
        assertTrue(r.phase != VoicePhase.ERROR)
        advanceTimeBy(VoiceConfig().reconnectWindowMs + 1_000)
        assertEquals(VoicePhase.ERROR, r.phase)
        assertTrue(!r.micActive)
        assertTrue(!r.session.state.value.reconnecting)
    }

    @Test fun helloCarriesSessionIdOnReconnectAndDoneDecodesExtras() {
        val d = WsCodec.decodeServer("""{"type":"done","turn_id":"t1","expect_followup":false,"cancelled":true,"timings":{}}""")
        assertTrue((d as ServerMessage.Done).cancelled)
        val e = WsCodec.decodeServer("""{"type":"done","turn_id":"t1","empty":true,"timings":{"stt":12}}""")
        assertTrue((e as ServerMessage.Done).empty)
        val h = WsCodec.encode(ClientMessage.Hello("d", "v", sessionId = "s9"))
        assertTrue("\"session_id\":\"s9\"" in h, h)
        assertTrue("session_id" !in WsCodec.encode(ClientMessage.Hello("d", "v")))
    }

    @Test fun earconPlayingIsNotHeardAsTheUser() = runTest {
        // the phone plays a cue from 0 to 1,2 s (it sounds like speech to the VAD);
        // the user really speaks from 2,0 s
        val r = Rig(this, { t -> t in 100..1200 || t in 2000..3000 })
        r.session.start()
        r.session.cuePlaying(1_300)
        runCurrent()
        advanceTimeBy(1_500)
        assertEquals(VoicePhase.LISTENING, r.phase)
        assertTrue(r.transport.all<ClientMessage.AudioStart>().isEmpty())
        advanceTimeBy(700) // 2,2 s
        assertEquals(VoicePhase.HEARING, r.phase)
        assertEquals(1, r.transport.all<ClientMessage.AudioStart>().size)
    }

    @Test fun earconDoesNotBargeIn() = runTest {
        val r = Rig(this, { t -> t in 500..1500 || t in 3000..3600 })
        r.session.start()
        advanceTimeBy(2400)
        val first = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.AudioStart(first, 24_000))
        r.transport.audio(9600)
        advanceTimeBy(500) // 2,9 s: ERI speaks, a cue is about to play over the mic
        r.session.cuePlaying(1_000)
        advanceTimeBy(800)
        assertTrue(r.transport.all<ClientMessage.Cancel>().isEmpty())
        assertEquals(1, r.transport.all<ClientMessage.AudioStart>().size)
    }

    @Test fun theCuesEchoRunningIntoTheUsersVoiceIsNotSent() = runTest {
        // seen on a real phone: the greeting's echo (as loud as the user, the echo
        // canceller left it) ran straight into «Lumos» and Whisper heard
        // «Bentornato, signore. Lumus.». Cue 0..1,3 s, voice-like from 0,3 s
        // to 3,0 s: the server gets the audio from the end of the cue only.
        val r = Rig(this, { t -> t in 300..3000 })
        r.session.start()
        r.session.cuePlaying(1_300)
        runCurrent()
        advanceTimeBy(1_250)
        assertTrue(r.transport.all<ClientMessage.AudioStart>().isEmpty())
        advanceTimeBy(250) // 1,5 s
        assertEquals(VoicePhase.HEARING, r.phase)
        advanceTimeBy(2_500) // 4,0 s: the turn ended
        assertEquals(1, r.transport.all<ClientMessage.AudioEnd>().size)
        // from 1,3 s to 3,0 s, plus the closing silence: not a frame of the cue
        val frames = r.transport.audioBytes / 1024
        assertTrue(frames <= (3_000 - 1_300 + 640) / 32 + 2, "$frames frames: the cue went to the server")
        assertTrue(frames >= (3_000 - 1_300) / 32, "only $frames frames sent")
    }

    @Test fun theNormalPreRollNeverReachesBackIntoTheCue() = runTest {
        // real phone, 14/10: «Fatto, signore.» ended, the user said «Che ore
        // sono?» a moment later and Whisper heard «Chiare sono?». The cue's echo
        // is silence for the VAD here (the canceller removed most of it), so the
        // held pre-roll is let go when the cue ends; the 480 ms pre-roll of the
        // turn opened at ~1,2 s must still stop at the end of the cue (1,0 s).
        val r = Rig(this, { t -> t in 1_100..2_000 })
        r.session.start()
        r.session.cuePlaying(1_000)
        runCurrent()
        advanceTimeBy(3_500)
        assertEquals(1, r.transport.all<ClientMessage.AudioEnd>().size)
        val frames = r.transport.audioBytes / 1024
        assertTrue(frames <= (2_000 - 1_000 + 640) / 32 + 2, "$frames frames: the pre-roll reached into the cue")
        assertTrue(frames >= (2_000 - 1_100 + 640) / 32, "only $frames frames sent")
    }

    @Test fun aVoiceClearlyOverTheCueKeepsItsStartEvenIfTheCueEndsFirst() = runTest {
        // the cue's echo is quiet (0..1,0 s); the user, near the phone, from
        // 0,6 s: louder than the echo for 0,4 s, not long enough to open the turn
        // over the cue (0,56 s), which then opens when the cue ends. The voice
        // heard over the cue is the user's: it is sent from 0,6 s.
        val r = Rig(this, { false }, frames = { t ->
            when {
                t in 600..2000 -> SPEECH
                t < 1000 -> CHATTER
                else -> SILENCE
            }
        })
        r.session.start()
        r.session.cuePlaying(1_000)
        runCurrent()
        advanceTimeBy(3_500)
        assertEquals(1, r.transport.all<ClientMessage.AudioEnd>().size)
        assertTrue(r.transport.audioBytes / 1024 >= (2_000 - 600) / 32, "the start of the sentence was lost")
    }

    @Test fun aVoiceLouderThanTheCueOpensTheTurnRightAway() = runTest {
        // the cue's echo (quiet after the echo canceller) from 0 to 1,5 s; the
        // user, near the phone, from 0,6 s: the turn opens while the cue still
        // plays (the platform then stops it), from the first syllable
        val r = Rig(this, { false }, frames = { t ->
            when {
                t in 600..2500 -> SPEECH
                t < 1500 -> CHATTER
                else -> SILENCE
            }
        })
        r.session.start()
        r.session.cuePlaying(1_600)
        runCurrent()
        advanceTimeBy(1_300)
        assertEquals(VoicePhase.HEARING, r.phase)
        assertEquals(1, r.transport.all<ClientMessage.AudioStart>().size)
        advanceTimeBy(2_000) // 3,3 s
        assertEquals(1, r.transport.all<ClientMessage.AudioEnd>().size)
        assertTrue(r.transport.audioBytes / 1024 >= (2_500 - 600) / 32, "the start of the sentence was lost")
    }

    @Test fun aCueHeardBeforeTheUserSpeaksIsNotSent() = runTest {
        // the cue's echo is loud (no echo canceller) 0..1,0 s, silence, then the
        // user from 2,0 s: the turn carries the normal pre-roll, not the cue
        val r = Rig(this, { t -> t in 100..1000 || t in 2000..2600 })
        r.session.start()
        r.session.cuePlaying(1_100)
        runCurrent()
        advanceTimeBy(4_000)
        assertEquals(1, r.transport.all<ClientMessage.AudioStart>().size)
        val frames = r.transport.audioBytes / 1024
        // 0,48 s of pre-roll + 0,6 s of voice + 0,64 s of closing silence, give or take a frame
        assertTrue(frames <= (480 + 600 + 640) / 32 + 3, "$frames frames: the cue went to the server")
    }

    @Test fun partialTranscriptsAreTentativeAndTheFinalReplacesThem() = runTest {
        // SPEC §91: final=false only fills partialTranscript, never the turn text
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        advanceTimeBy(700)
        assertEquals(VoicePhase.HEARING, r.phase)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.Transcript(id, "Quali luci", final = false))
        runCurrent()
        assertEquals("Quali luci", r.session.state.value.partialTranscript)
        assertEquals("", r.session.state.value.transcript)
        advanceTimeBy(1600)
        r.transport.server(ServerMessage.Transcript(id, "Quali luci sono accese?", final = true))
        runCurrent()
        assertEquals("Quali luci sono accese?", r.session.state.value.transcript)
        assertEquals("", r.session.state.value.partialTranscript)
        r.transport.server(ServerMessage.Transcript(id, "Quali luci sono", final = false))
        runCurrent()
        assertEquals("", r.session.state.value.partialTranscript, "a late partial after the final is ignored")
    }

    // ── SPEC §161: real-time voice ──────────────────────────────────────────

    private fun features(r: Rig, vararg f: String = arrayOf("audio_pause", "played")) {
        r.transport.server(ServerMessage.Ready("s1", features = f.toList()))
    }

    @Test fun pauseHintAndCompleteEndpointCloseTheTurnSooner() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        features(r)
        // voice until 1,5 s; 160 ms of silence later the phone tells the server
        advanceTimeBy(1_720)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        assertEquals(id, r.transport.all<ClientMessage.AudioPause>().single().turnId)
        assertTrue(r.transport.all<ClientMessage.AudioEnd>().isEmpty())
        // the server read a finished sentence: the turn closes at 416 ms of silence, not 640
        r.transport.server(ServerMessage.Endpoint(id, complete = true, sttMs = 210))
        advanceTimeBy(250)
        assertEquals(id, r.transport.all<ClientMessage.AudioEnd>().single().turnId)
        assertEquals(VoicePhase.THINKING, r.phase)
        assertTrue(testScheduler.currentTime < 1_500 + 640, "closed at ${testScheduler.currentTime}")
    }

    @Test fun unfinishedSentenceWaitsLonger() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        features(r)
        advanceTimeBy(1_720)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.Endpoint(id, complete = false))
        // the normal 640 ms would have closed it by 2,15 s
        advanceTimeBy(600)
        assertTrue(r.transport.all<ClientMessage.AudioEnd>().isEmpty())
        advanceTimeBy(400)
        assertEquals(id, r.transport.all<ClientMessage.AudioEnd>().single().turnId)
    }

    @Test fun talkingAgainAfterThePauseResumes() = runTest {
        val r = Rig(this, { t -> t in 500..1500 || t in 1800..2600 })
        r.session.start()
        features(r)
        advanceTimeBy(1_720)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        assertEquals(1, r.transport.all<ClientMessage.AudioPause>().size)
        advanceTimeBy(200)          // voice again at 1,8 s
        assertEquals(id, r.transport.all<ClientMessage.AudioResume>().single().turnId)
        // the hint of the old pause arrives late: ignored, the turn stays open
        r.transport.server(ServerMessage.Endpoint(id, complete = true))
        advanceTimeBy(400)
        assertTrue(r.transport.all<ClientMessage.AudioEnd>().isEmpty())
        // the second pause is announced again, and with no hint the normal 640 ms close it
        advanceTimeBy(700)
        assertEquals(2, r.transport.all<ClientMessage.AudioPause>().size)
        advanceTimeBy(400)
        assertEquals(id, r.transport.all<ClientMessage.AudioEnd>().single().turnId)
        assertEquals(1, r.transport.all<ClientMessage.AudioStart>().size)
    }

    @Test fun noPauseHintForAnOlderServer() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        features(r, *emptyArray())
        advanceTimeBy(2_400)
        assertTrue(r.transport.all<ClientMessage.AudioPause>().isEmpty())
        assertEquals(1, r.transport.all<ClientMessage.AudioEnd>().size)
    }

    @Test fun bargeInAfterDoneStopsTheVoiceAndSaysHowMuchWasHeard() = runTest {
        // the server finished (`done`) while the phone still plays the answer
        val r = Rig(this, { t -> t in 500..1500 || t in 4000..5000 })
        r.session.start()
        features(r)
        advanceTimeBy(2_400)
        val first = r.transport.all<ClientMessage.AudioEnd>().single().turnId
        r.playback.drained = CompletableDeferred()
        r.playback.played = 1_250
        r.transport.server(ServerMessage.AudioStart(first, 24_000))
        r.transport.audio(96_000)
        r.transport.server(ServerMessage.TextDone(first, "Domani a Parigi sarà coperto, con sette gradi."))
        r.transport.server(ServerMessage.AudioEnd(first))
        r.transport.server(ServerMessage.Done(first, conversationId = "c1", messageId = "m1"))
        advanceTimeBy(500)
        assertEquals(0, r.playback.stops)
        // the user talks over the end of the answer
        advanceTimeBy(1_900)
        assertTrue(r.playback.stops >= 1, "the voice keeps playing over the user")
        assertEquals(listOf(first to 1_250L), r.transport.all<ClientMessage.Played>().map { it.turnId to it.playedMs })
        // the finished turn is not cancelled again; a new one is open
        assertTrue(r.transport.all<ClientMessage.Cancel>().isEmpty())
        assertEquals(2, r.transport.all<ClientMessage.AudioStart>().size)
        assertEquals(VoicePhase.HEARING, r.phase)
    }

    // ── SPEC §174: leading silence, a too-short voice, far voices ───────────

    @Test fun noPauseHintBeforeTheUserReallySpoke() = runTest {
        // 260 ms of «voice» (a syllable, a click): enough to open and keep
        // the turn, not enough to have the server transcribe it at a pause
        val r = Rig(this, { t -> t in 500..760 })
        r.session.start()
        features(r)
        advanceTimeBy(2_000)
        assertTrue(r.transport.all<ClientMessage.AudioPause>().isEmpty())
        assertEquals(1, r.transport.all<ClientMessage.AudioEnd>().size)
    }

    @Test fun leadingSilenceThenSpeechSendsTheSpeechAndPausesAfterIt() = runTest {
        // the mic gives 1,2 s of silence, then the user speaks for a second
        val r = Rig(this, { t -> t in 1_200..2_200 })
        r.session.start()
        features(r)
        advanceTimeBy(1_100)
        assertTrue(r.transport.all<ClientMessage.AudioStart>().isEmpty(), "silence opens no turn")
        advanceTimeBy(1_300)
        // the pause came after the speech, never over the leading silence
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        assertEquals(id, r.transport.all<ClientMessage.AudioPause>().single().turnId)
        val pcm = Pcm.toShorts(r.transport.audio.toByteArray())
        val firstVoice = pcm.indexOfFirst { it.toInt() != 0 }
        assertTrue(firstVoice in 0..(480 * 16), "at most the pre-roll of silence before the voice: $firstVoice samples")
        // the whole second of voice reached the server, unchanged
        assertTrue(pcm.count { it.toInt() == 8000 || it.toInt() == -8000 } >= 900 * 16)
    }

    @Test fun aFarVoiceWhileEriThinksDoesNotCancelTheTurn() = runTest {
        // the user asks (near, -12 dBFS); while ERI thinks a TV talks (-36 dBFS:
        // «voice» for the VAD, 24 dB below the user)
        val tv = ShortArray(512) { if (it % 2 == 0) 500 else -500 }
        val r = Rig(this, { false }, frames = { t ->
            when {
                t in 500..1500 -> SPEECH
                t in 2_400..4_000 -> tv
                t in 5_000..5_600 -> SPEECH
                else -> SILENCE
            }
        })
        r.session.start()
        advanceTimeBy(2_400)
        val first = r.transport.all<ClientMessage.AudioEnd>().single().turnId
        assertEquals(VoicePhase.THINKING, r.phase)
        advanceTimeBy(1_800)
        assertTrue(r.transport.all<ClientMessage.Cancel>().isEmpty(), "the TV cancelled the turn")
        assertEquals(VoicePhase.THINKING, r.phase)
        // the user's own voice still interrupts
        advanceTimeBy(1_200)
        assertEquals(first, r.transport.all<ClientMessage.Cancel>().single().turnId)
        assertEquals(2, r.transport.all<ClientMessage.AudioStart>().size)
    }

    // ── SPEC §224.2: first_audio ────────────────────────────────────────────

    private fun firstAudios(r: Rig) = r.transport.all<ClientMessage.FirstAudio>()

    @Test fun firstAudioIsSentOncePerTurnMeasuredFromTheVadClose() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        features(r, "audio_pause", "played", "first_audio")
        advanceTimeBy(2_400)
        val id = r.transport.all<ClientMessage.AudioEnd>().single().turnId
        val endAt = testScheduler.currentTime
        // the server answers 1,3 s after the turn closed
        advanceTimeBy(1_300)
        r.transport.server(ServerMessage.AudioStart(id, 24_000))
        r.transport.audio(4_800)
        runCurrent()
        val sent = firstAudios(r).single()
        assertEquals(id, sent.turnId)
        // from audio_end (the VAD close) to the first sample: the 1,3 s, never the server's own clock
        assertTrue(sent.speechEndToFirstSampleMs in 1_300..1_900, "ms: ${sent.speechEndToFirstSampleMs} (closed before $endAt)")
        // more audio of the same turn: still one
        r.transport.audio(4_800)
        r.transport.audio(4_800)
        advanceTimeBy(200)
        assertEquals(1, firstAudios(r).size)
        assertEquals(14_400, r.playback.written)
    }

    @Test fun firstAudioIsNeverSentToAServerThatDoesNotListIt() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        features(r, "audio_pause", "played")            // an older server
        advanceTimeBy(2_400)
        val id = r.transport.all<ClientMessage.AudioEnd>().single().turnId
        r.transport.server(ServerMessage.AudioStart(id, 24_000))
        r.transport.audio(4_800)
        advanceTimeBy(500)
        assertTrue(firstAudios(r).isEmpty())
        assertEquals(4_800, r.playback.written)
    }

    @Test fun firstAudioIsNotSentForATypedTurnOrForAudioThatNeverPlayed() = runTest {
        val r = Rig(this, { false })
        r.session.start(listenNow = false)
        features(r, "first_audio")
        runCurrent()
        r.session.sendText("Che ore sono?")
        runCurrent()
        val id = r.transport.all<ClientMessage.Text>().single().turnId
        r.transport.server(ServerMessage.AudioStart(id, 24_000))
        r.transport.audio(4_800)
        advanceTimeBy(500)
        // no VAD close to measure from
        assertTrue(firstAudios(r).isEmpty())
        // a voice turn the user cancelled: its late audio is dropped and never reported
        val v = Rig(this, ::oneUtterance)
        v.session.start()
        features(v, "first_audio")
        advanceTimeBy(2_400)
        val vid = v.transport.all<ClientMessage.AudioEnd>().single().turnId
        v.session.interrupt()
        runCurrent()
        v.transport.server(ServerMessage.AudioStart(vid, 24_000))
        v.transport.audio(4_800)
        advanceTimeBy(500)
        assertTrue(firstAudios(v).isEmpty())
    }

    // ── SPEC §224.5: ack_hint and unknown messages ──────────────────────────

    @Test fun ackHintReachesThePlatformOncePerTurnAndOnlyForTheTurnOnScreen() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        features(r)
        advanceTimeBy(2_400)
        val id = r.transport.all<ClientMessage.AudioEnd>().single().turnId
        r.transport.server(ServerMessage.AckHint("other", 900, "web_search"))
        r.transport.server(ServerMessage.AckHint(id, 900, "web_search"))
        r.transport.server(ServerMessage.AckHint(id, 300, "web_search"))
        runCurrent()
        assertEquals(listOf(VoiceEvent.AckHint(id, 900, "web_search")), r.events.filterIsInstance<VoiceEvent.AckHint>())
        // the orb stays in THINKING: a hint changes nothing the user sees
        assertEquals(VoicePhase.THINKING, r.phase)
    }

    @Test fun unknownServerMessagesAreIgnoredAndTheTurnGoesOn() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        features(r)
        advanceTimeBy(2_400)
        val id = r.transport.all<ClientMessage.AudioEnd>().single().turnId
        val before = r.session.state.value
        r.transport.toClient.trySend(AssistFrame.Message(WsCodec.decodeServer("""{"type":"from_the_future","turn_id":"$id","x":1}""")))
        r.transport.toClient.trySend(AssistFrame.Message(WsCodec.decodeServer("not json at all")))
        runCurrent()
        assertEquals(before, r.session.state.value)
        r.transport.server(ServerMessage.TextDone(id, "Fatto."))
        r.transport.server(ServerMessage.Done(id))
        runCurrent()
        assertEquals("Fatto.", r.events.filterIsInstance<VoiceEvent.TurnCompleted>().single().answer)
    }

    // ── Voice recognition (docs/design/2026-12-08-voice-in-noise.md) ────────────────

    private val OWNER_FRAME = ShortArray(512) { if (it % 2 == 0) 8000 else -8000 }
    private val NEIGHBOUR_FRAME = ShortArray(512) { if (it % 2 == 0) 3000 else -3000 }

    /** The owner speaks 0.5-1.5 s, then a neighbour keeps talking near the phone, close in level (within 20 dB). */
    private fun ownerThenNeighbour(t: Long): ShortArray = when {
        t in 500..1500 -> OWNER_FRAME
        t in 1501..12_000 -> NEIGHBOUR_FRAME
        else -> SILENCE
    }

    @Test fun withoutVoiceRecognitionANeighbourKeepsTheTurnOpen() = runTest {
        val r = Rig(this, { true }, frames = ::ownerThenNeighbour)
        r.session.start()
        runCurrent()
        advanceTimeBy(6_000)
        assertTrue(r.transport.all<ClientMessage.AudioStart>().isNotEmpty())
        assertTrue(r.transport.all<ClientMessage.AudioEnd>().isEmpty(), "the level-based gate cannot tell the neighbour from the owner")
    }

    @Test fun withVoiceRecognitionTheTurnClosesWhenOnlyAnotherVoiceIsLeft() = runTest {
        val gate = SpeakerGate(SpeakerGateConfig(), GATE_PROFILE, FakeVerifier(), submit = { it() })
        val r = Rig(this, { true }, frames = ::ownerThenNeighbour, speakerGate = gate)
        r.session.start()
        runCurrent()
        advanceTimeBy(6_000)
        assertEquals(1, r.transport.all<ClientMessage.AudioEnd>().size, "closed although the neighbour is still talking")
        assertTrue(r.transport.all<ClientMessage.Cancel>().isEmpty(), "the owner did speak: the turn is real, not discarded")
    }

    @Test fun audioEndCarriesTheSpeakerCheckVerdict() = runTest {
        val gate = SpeakerGate(SpeakerGateConfig(), GATE_PROFILE, FakeVerifier(), submit = { it() })
        val r = Rig(this, { true }, frames = ::ownerThenNeighbour, speakerGate = gate)
        r.session.start()
        runCurrent()
        advanceTimeBy(6_000)
        assertEquals("user", r.transport.all<ClientMessage.AudioEnd>().single().speaker)
    }

    @Test fun audioEndSaysNothingWithoutAVoiceProfile() = runTest {
        val r = Rig(this, ::oneUtterance)
        r.session.start()
        advanceTimeBy(3_000)
        assertEquals(null, r.transport.all<ClientMessage.AudioEnd>().single().speaker)
    }

    // ── SPEC §82 + voice recognition: who answers a confirmation ────────────

    private fun confirmFrames(answer: ShortArray): (Long) -> ShortArray = { t ->
        when {
            t in 500..1500 -> OWNER_FRAME
            t in 3000..3800 -> answer
            else -> SILENCE
        }
    }

    private fun smsRig(scope: TestScope, answer: ShortArray, port: FakeConfirmPort, sms: Tool) =
        Rig(scope, { true }, DeviceAgent(listOf(sms)), voiceConfirm = port, frames = confirmFrames(answer),
            speakerGate = SpeakerGate(SpeakerGateConfig(), GATE_PROFILE, FakeVerifier(), submit = { it() }))

    private suspend fun TestScope.openConfirmation(r: Rig) {
        r.session.start()
        advanceTimeBy(2400)
        val id = r.transport.all<ClientMessage.AudioStart>().single().turnId
        r.transport.server(ServerMessage.DeviceActionRequest("a1", id, "send_sms", smsArgs(), Risk.HIGH))
    }

    @Test fun anotherVoiceSayingYesDoesNotConfirm() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("sì"))
        val r = smsRig(this, NEIGHBOUR_FRAME, port, sms)
        openConfirmation(r)
        advanceTimeBy(4000)
        assertEquals(0, sms.runs)
        assertEquals(0, port.heardWavs, "the answer of another voice is not even transcribed")
        assertEquals(VoicePhase.CONFIRMING, r.phase)       // the buttons still decide
        r.session.resolveConfirmation(true)
        runCurrent()
        assertEquals(1, sms.runs)
    }

    @Test fun theOwnersYesStillConfirmsWithVoiceRecognition() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("sì"))
        val r = smsRig(this, OWNER_FRAME, port, sms)
        openConfirmation(r)
        advanceTimeBy(4000)
        assertEquals(1, sms.runs)
    }

    @Test fun aSpokenEditNeedsTheOwnersVoice() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("cambia il testo in arrivo tra 5 minuti"))
        val r = smsRig(this, NEIGHBOUR_FRAME, port, sms)
        openConfirmation(r)
        advanceTimeBy(4000)
        assertEquals("arrivo", (r.session.state.value.pendingAction?.args?.get("text") as? JsonPrimitive)?.content)
        assertEquals(0, sms.runs)
    }

    @Test fun theOwnerMayStillEditTheText() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("cambia il testo in arrivo tra 5 minuti"), listOf("manda"))
        val r = smsRig(this, OWNER_FRAME, port, sms)
        openConfirmation(r)
        advanceTimeBy(4000)
        assertEquals("arrivo tra 5 minuti", (r.session.state.value.pendingAction?.args?.get("text") as? JsonPrimitive)?.content)
    }

    @Test fun theConfirmationLogNeverContainsTheHeardWords() = runTest {
        val sms = Tool("send_sms", Risk.HIGH)
        val port = FakeConfirmPort(listOf("cambia il testo in parola segreta"), listOf("manda"))
        val r = smsRig(this, OWNER_FRAME, port, sms)
        openConfirmation(r)
        advanceTimeBy(6000)
        assertTrue(r.logLines.any { it.startsWith("conferma a voce") })
        assertTrue(r.logLines.none { it.contains("segreta") }, r.logLines.toString())
    }
}
