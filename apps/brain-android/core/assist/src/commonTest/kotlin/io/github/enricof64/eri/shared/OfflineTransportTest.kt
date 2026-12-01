// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.offline.ActionOutcome
import io.github.enricof64.eri.shared.assist.voice.offline.FailoverTransport
import io.github.enricof64.eri.shared.assist.voice.offline.HybridAssistConnector
import io.github.enricof64.eri.shared.assist.voice.offline.LocalAssistTransport
import io.github.enricof64.eri.shared.assist.voice.offline.NetworkHealth
import io.github.enricof64.eri.shared.assist.voice.offline.NetworkThresholds
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineBrain
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineReplySink
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineTurn
import io.github.enricof64.eri.shared.assist.voice.offline.RouteDecision
import io.github.enricof64.eri.shared.assist.voice.offline.RouteReason
import io.github.enricof64.eri.shared.assist.voice.offline.SpeechToText
import io.github.enricof64.eri.shared.assist.voice.offline.SttResult
import io.github.enricof64.eri.shared.assist.voice.offline.TextToSpeech
import io.github.enricof64.eri.shared.assist.voice.offline.TtsChunk
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePreference
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceRoute
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

// ── Finti ────────────────────────────────────────────────────────────────

private class FakeStt(var text: String = "che ore sono adesso a Torino", var available: Boolean = true) : SpeechToText {
    var heard = 0
    override fun isAvailable() = available
    override suspend fun transcribe(pcm: ShortArray, sampleRate: Int, hint: VoiceLang?): SttResult {
        heard = pcm.size
        delay(300) // «tempo di calcolo» virtuale
        return SttResult(text)
    }
}

private class FakeTts(override val name: String, private val langs: Set<VoiceLang> = VoiceLang.entries.toSet(), var fail: Boolean = false) : TextToSpeech {
    val said = mutableListOf<String>()
    override fun supports(lang: VoiceLang) = lang in langs
    override fun synthesize(text: String, lang: VoiceLang): Flow<TtsChunk> = flow {
        if (fail) throw IllegalStateException("modello rotto")
        said += text
        delay(50)
        emit(TtsChunk(ShortArray(2205) { 1000 }, 22_050)) // 100 ms
        emit(TtsChunk(ShortArray(2205) { -1000 }, 22_050))
    }
}

private class ScriptBrain(private val parts: List<String>, private val pause: Long = 10) : OfflineBrain {
    var lastTurn: OfflineTurn? = null
    override suspend fun reply(turn: OfflineTurn, sink: OfflineReplySink) {
        lastTurn = turn
        sink.engine("locale:test")
        for (p in parts) { delay(pause); sink.delta(p) }
    }
}

/**
 * Scope per il lavoro dei trasporti: sullo scheduler del test ma NON in
 * backgroundScope, perché advanceUntilIdle non aspetta i compiti di quello.
 * Non è figlio del test: runTest non ne attende la fine (i collettori sono infiniti).
 */
private val TestScope.work: CoroutineScope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + SupervisorJob())

private fun messages(frames: List<AssistFrame>) = frames.filterIsInstance<AssistFrame.Message>().map { it.message }

private fun TestScope.collect(t: AssistTransport): MutableList<AssistFrame> {
    val frames = mutableListOf<AssistFrame>()
    work.launch { t.incoming.collect { frames += it } }
    return frames
}

private suspend fun AssistTransport.voiceTurn(id: String, ms: Int = 1000) {
    send(ClientMessage.AudioStart(id))
    sendAudio(Pcm.toBytes(ShortArray(ms * 16) { 500 }))
    send(ClientMessage.AudioEnd(id))
}

private fun local(
    scope: CoroutineScope, stt: SpeechToText? = FakeStt(), tts: List<TextToSpeech> = listOf(FakeTts("piper")),
    brain: OfflineBrain = ScriptBrain(listOf("Sono le ", "dieci. ", "Altro?")),
    decision: RouteDecision = RouteDecision(VoiceRoute.LOCAL, RouteReason.NO_NETWORK),
    lang: String = "it",
) = LocalAssistTransport(scope, stt, tts, brain, decision, ClientMessage.Hello(deviceId = "d", appVersion = "t", lang = lang), clock = { 0L })

class OfflineTransportTest {

    @Test fun voiceTurnOnThePhoneSpeaksTheSameProtocolAsTheServer() = runTest {
        val stt = FakeStt()
        val tts = FakeTts("piper")
        val brain = ScriptBrain(listOf("Sono le ", "dieci. ", "Altro?"))
        val t = local(work, stt, listOf(tts), brain)
        val frames = collect(t)
        t.voiceTurn("t1", ms = 1000)
        advanceUntilIdle()

        assertEquals(16_000, stt.heard)
        val m = messages(frames)
        assertIs<ServerMessage.Ready>(m.first())
        assertEquals(ServerMessage.Transcript("t1", "che ore sono adesso a Torino", final = true), m[1])
        // dichiarato a schermo e a voce, una volta
        assertEquals(ServerMessage.Status("t1", "Sono offline, rispondo dal telefono."), m[2])
        assertEquals(listOf("Sono offline, rispondo dal telefono.", "Sono le dieci.", "Altro?"), tts.said)
        assertEquals("Sono le dieci. Altro?", m.filterIsInstance<ServerMessage.TextDone>().single().text)
        assertEquals(24_000, m.filterIsInstance<ServerMessage.AudioStart>().single().sampleRate)
        // ordine: audio_start prima dei frame, audio_end prima di done, done per ultimo
        val iStart = frames.indexOfFirst { it is AssistFrame.Message && it.message is ServerMessage.AudioStart }
        val iFirstAudio = frames.indexOfFirst { it is AssistFrame.Audio }
        val iEnd = frames.indexOfFirst { it is AssistFrame.Message && it.message is ServerMessage.AudioEnd }
        assertTrue(iStart in 0 until iFirstAudio, "audio_start $iStart, primo audio $iFirstAudio")
        assertTrue(iEnd > iFirstAudio)
        val done = m.last()
        assertIs<ServerMessage.Done>(done)
        assertTrue(done.timings!!.model!!.startsWith("locale:test|stt:locale|tts:piper"), done.timings!!.model)
        assertEquals(0.0, done.timings!!.stt) // clock finto fermo: qui conta che il campo ci sia
    }

    @Test fun audioIsResampledTo24kHz() = runTest {
        val t = local(work, brain = ScriptBrain(listOf("Ciao a tutti.")), decision = RouteDecision(VoiceRoute.LOCAL, RouteReason.ONLINE))
        val frames = collect(t)
        t.send(ClientMessage.Text("t1", "ciao come va oggi"))
        advanceUntilIdle()
        val samples = frames.filterIsInstance<AssistFrame.Audio>().sumOf { it.pcm.size / 2 }
        assertEquals(2 * 2400, samples) // 2 pezzi da 100 ms a 22 050 Hz → 2 × 2400 a 24 kHz
        // ONLINE (nessun motivo da dichiarare): niente status né frase in più
        assertTrue(messages(frames).none { it is ServerMessage.Status })
    }

    @Test fun announcementOnlyOnTheFirstTurn() = runTest {
        val tts = FakeTts("piper")
        val t = local(work, tts = listOf(tts), brain = ScriptBrain(listOf("Fatto.")))
        collect(t)
        t.send(ClientMessage.Text("t1", "accendi la torcia per favore"))
        advanceUntilIdle()
        t.send(ClientMessage.Text("t2", "spegni la torcia per favore"))
        advanceUntilIdle()
        assertEquals(listOf("Sono offline, rispondo dal telefono.", "Fatto.", "Fatto."), tts.said)
    }

    @Test fun answersInTheLanguageOfTheQuestion() = runTest {
        val brain = ScriptBrain(listOf("D'accord."))
        val tts = FakeTts("piper")
        val t = local(work, FakeStt("quelle heure est-il à Paris maintenant"), listOf(tts), brain, lang = "it")
        collect(t)
        t.voiceTurn("t1")
        advanceUntilIdle()
        assertEquals(VoiceLang.FR, brain.lastTurn!!.lang)
        assertEquals("Je suis hors ligne, je réponds depuis le téléphone.", tts.said.first())
    }

    @Test fun missingSttModelIsAnHonestError() = runTest {
        val t = local(work, stt = FakeStt(available = false))
        val frames = collect(t)
        t.voiceTurn("t1")
        advanceUntilIdle()
        val err = messages(frames).filterIsInstance<ServerMessage.Error>().single()
        assertEquals("offline.no_stt", err.code)
        assertTrue(err.message.contains("Voce offline"))
    }

    @Test fun emptyTranscriptIsDoneEmpty() = runTest {
        val t = local(work, stt = FakeStt(text = "  "))
        val frames = collect(t)
        t.voiceTurn("t1")
        advanceUntilIdle()
        assertTrue((messages(frames).last() as ServerMessage.Done).empty)
    }

    @Test fun brokenVoiceFallsBackToTheNextOne() = runTest {
        val piper = FakeTts("piper", fail = true)
        val system = FakeTts("sistema")
        val t = local(work, tts = listOf(piper, system), brain = ScriptBrain(listOf("Ecco.")))
        val frames = collect(t)
        t.send(ClientMessage.Text("t1", "dimmi qualcosa di bello"))
        advanceUntilIdle()
        assertEquals(listOf("Sono offline, rispondo dal telefono.", "Ecco."), system.said)
        assertTrue((messages(frames).last() as ServerMessage.Done).timings!!.model!!.endsWith("tts:sistema"))
    }

    @Test fun voiceWithoutTheLanguageIsSkippedForThatLanguage() = runTest {
        val itOnly = FakeTts("piper-it", setOf(VoiceLang.IT))
        val system = FakeTts("sistema")
        val t = local(work, FakeStt("what is the time in London now"), listOf(itOnly, system), ScriptBrain(listOf("It is ten.")))
        collect(t)
        t.voiceTurn("t1")
        advanceUntilIdle()
        assertTrue(itOnly.said.isEmpty())
        assertEquals("It is ten.", system.said.last())
    }

    @Test fun cancelStopsTheTurn() = runTest {
        val t = local(work, brain = ScriptBrain(listOf("Uno. ", "Due. ", "Tre. ", "Quattro."), pause = 1_000))
        val frames = collect(t)
        t.send(ClientMessage.Text("t1", "conta fino a quattro per favore"))
        advanceTimeBy(1_500)
        t.send(ClientMessage.Cancel("t1"))
        advanceUntilIdle()
        val m = messages(frames)
        assertTrue((m.last() as ServerMessage.Done).cancelled)
        assertTrue(m.filterIsInstance<ServerMessage.TextDelta>().size < 4)
        assertTrue(m.none { it is ServerMessage.TextDone })
    }

    @Test fun deviceActionsGoThroughTheSessionLikeOnTheServer() = runTest {
        val brain = object : OfflineBrain {
            override suspend fun reply(turn: OfflineTurn, sink: OfflineReplySink) {
                val r: ActionOutcome = sink.deviceAction("set_timer", JsonObject(mapOf("seconds" to JsonPrimitive(180))))
                sink.delta(if (r.ok) "Timer di tre minuti." else "Non ci riesco.")
            }
        }
        val t = local(work, brain = brain)
        val frames = collect(t)
        t.send(ClientMessage.Text("t1", "metti un timer di tre minuti"))
        advanceUntilIdle()
        val req = messages(frames).filterIsInstance<ServerMessage.DeviceActionRequest>().single()
        assertEquals("set_timer", req.name)
        t.send(ClientMessage.ActionResult(req.id, ok = true))
        advanceUntilIdle()
        assertEquals("Timer di tre minuti.", messages(frames).filterIsInstance<ServerMessage.TextDone>().single().text)
    }

    // ── Online → telefono ───────────────────────────────────────────────────

    /** Un server finto: registra ciò che riceve, risponde solo se glielo si dice. */
    private class FakeServer(val failConnect: Boolean = false) : AssistTransport {
        val inbox = Channel<AssistFrame>(Channel.UNLIMITED)
        val sent = mutableListOf<ClientMessage>()
        var closed = false
        override val incoming: Flow<AssistFrame> = inbox.receiveAsFlow()
        override suspend fun send(message: ClientMessage) { sent += message }
        override suspend fun sendAudio(pcm: ByteArray) {}
        override suspend fun close() { closed = true; inbox.close() }
    }

    private val hello = ClientMessage.Hello(deviceId = "d", appVersion = "t")

    private fun TestScope.connector(
        server: FakeServer?, pref: VoicePreference = VoicePreference.AUTO, net: Boolean = true,
        health: NetworkHealth = NetworkHealth(NetworkThresholds(firstReplyTimeoutMs = 6_000)),
        stt: FakeStt = FakeStt(), tts: FakeTts = FakeTts("piper"),
    ) = HybridAssistConnector(
        scope = work,
        preference = { pref },
        networkAvailable = { net },
        health = health,
        server = { server?.takeUnless { it.failConnect } ?: throw IllegalStateException("connessione rifiutata") },
        local = { d, h, ready ->
            LocalAssistTransport(work, stt, listOf(tts), ScriptBrain(listOf("Risposta locale.")), d, h, emitReady = ready, clock = { 0L })
        },
        clock = { currentTime },
    )

    @Test fun privateModeNeverTouchesTheServer() = runTest {
        val srv = FakeServer()
        val c = connector(srv, pref = VoicePreference.PRIVATE)
        val t = c.connect(hello)
        assertIs<LocalAssistTransport>(t)
        assertEquals(RouteReason.PRIVATE_MODE, c.decision.value.reason)
        assertTrue(srv.sent.isEmpty())
    }

    @Test fun noNetworkGoesLocalWithoutWaiting() = runTest {
        val c = connector(FakeServer(), net = false)
        assertIs<LocalAssistTransport>(c.connect(hello))
        assertEquals(0L, currentTime)
        assertEquals(RouteReason.NO_NETWORK, c.decision.value.reason)
    }

    @Test fun failedConnectionFallsBackAndIsRemembered() = runTest {
        val health = NetworkHealth()
        val c = connector(FakeServer(failConnect = true), health = health)
        assertIs<LocalAssistTransport>(c.connect(hello))
        assertEquals(RouteReason.CONNECT_FAILED, c.decision.value.reason)
        // all'apertura successiva non si riprova il server finché dura la pausa
        assertEquals(RouteReason.CONNECT_FAILED, health.badReason(currentTime))
    }

    @Test fun healthyServerIsUsedAndRepliesDisarmTheWatchdog() = runTest {
        val srv = FakeServer()
        val c = connector(srv)
        val t = c.connect(hello)
        assertIs<FailoverTransport>(t)
        val frames = collect(t)
        t.voiceTurn("t1")
        srv.inbox.send(AssistFrame.Message(ServerMessage.Transcript("t1", "ciao", final = true)))
        advanceTimeBy(10_000)
        runCurrent()
        assertFalse(t.isLocal)
        assertEquals(ServerMessage.Transcript("t1", "ciao", final = true), messages(frames).single())
        assertEquals(listOf(ClientMessage.AudioStart("t1"), ClientMessage.AudioEnd("t1")), srv.sent)
    }

    @Test fun silentServerMidTurnReplaysTheTurnOnThePhone() = runTest {
        val srv = FakeServer()
        val stt = FakeStt()
        val c = connector(srv, stt = stt)
        val t = c.connect(hello)
        val frames = collect(t)
        t.send(ClientMessage.Context(localTime = "2026-10-06T20:00:00+02:00"))
        t.voiceTurn("t1", ms = 1500)
        advanceTimeBy(6_001)
        advanceUntilIdle()
        assertTrue((t as FailoverTransport).isLocal)
        assertTrue(srv.sent.any { it is ClientMessage.Cancel && it.turnId == "t1" }, "cancel al server: ${srv.sent}")
        assertTrue(srv.closed)
        assertEquals(24_000, stt.heard) // l'audio registrato è stato rigiocato tutto sul telefono
        val m = messages(frames)
        assertTrue(m.none { it is ServerMessage.Ready }, "il ready del locale non deve arrivare alla sessione")
        assertEquals("La rete è lenta, rispondo dal telefono.", m.filterIsInstance<ServerMessage.Status>().single().text)
        assertEquals("Risposta locale.", m.filterIsInstance<ServerMessage.TextDone>().single().text)
        assertIs<ServerMessage.Done>(m.last())
        assertEquals(RouteReason.TURN_TIMEOUT, c.health.badReason(currentTime))
    }

    @Test fun droppedConnectionMidTurnAlsoFailsOver() = runTest {
        val srv = FakeServer()
        val c = connector(srv)
        val t = c.connect(hello)
        val frames = collect(t)
        t.send(ClientMessage.Text("t1", "che tempo fa a Torino domani"))
        runCurrent()
        srv.inbox.close() // il WebSocket cade
        advanceUntilIdle()
        assertTrue((t as FailoverTransport).isLocal)
        assertEquals("Risposta locale.", messages(frames).filterIsInstance<ServerMessage.TextDone>().single().text)
    }

    @Test fun idleDisconnectDoesNotPoisonTheNextAssist() = runTest {
        // Il WebSocket cade A RIPOSO (schermo spento, timeout del server): nessun turno
        // aperto, quindi nessuna prova che il server non risponda. Prima si passava al
        // telefono e si segnava la rete guasta per un minuto (il «Ciao» del 07/10 su Gemma).
        val srv = FakeServer()
        val c = connector(srv)
        val t = c.connect(hello)
        val frames = collect(t)
        srv.inbox.close()
        advanceUntilIdle()
        assertFalse((t as FailoverTransport).isLocal)
        assertNull(c.health.badReason(currentTime))
        assertTrue(messages(frames).none { it is ServerMessage.TextDone })
        // la riconnessione successiva torna sul server
        assertIs<FailoverTransport>(c.connect(hello))
        assertEquals(RouteReason.ONLINE, c.decision.value.reason)
    }

    @Test fun serverOnlyReconnectFailsFastAndIsNotRemembered() = runTest {
        // a restart of brain-assist: the session retries the server alone, without
        // locking the next minute onto the phone
        val health = NetworkHealth()
        val c = connector(FakeServer(failConnect = true), health = health)
        assertFailsWith<HybridAssistConnector.ServerUnavailable> { c.connectServer(hello) }
        assertNull(health.badReason(currentTime))
        assertFailsWith<HybridAssistConnector.ServerUnavailable> { connector(FakeServer(), net = false).connectServer(hello) }
    }

    @Test fun serverOnlyReconnectUsesTheServerWhenItIsBack() = runTest {
        val c = connector(FakeServer())
        assertIs<FailoverTransport>(c.connectServer(hello))
        assertEquals(RouteReason.ONLINE, c.decision.value.reason)
        // private mode has no server to wait for
        assertIs<LocalAssistTransport>(connector(FakeServer(), pref = VoicePreference.PRIVATE).connectServer(hello))
    }
}
