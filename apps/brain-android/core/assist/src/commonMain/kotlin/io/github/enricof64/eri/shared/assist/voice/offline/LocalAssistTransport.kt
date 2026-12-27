// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.offline

import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlin.time.TimeSource

/**
 * Il «server» dell'Assist quando il server non c'è: parla lo STESSO protocollo
 * del WebSocket (SPEC §1.3) ma gira tutto sul telefono — STT locale, risposta
 * dall'[OfflineBrain] (router di P4a), TTS locale a frasi.
 *
 * Perché un trasporto e non un'altra sessione: [io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession]
 * (VAD, fine del parlato, barge-in, conferme, chat) resta identica e già
 * provata; cambia solo chi sta dall'altra parte del filo. Il microfono manda
 * gli stessi `audio_start` / frame / `audio_end`, e riceve gli stessi
 * `transcript` / `text_delta` / `audio` / `done`.
 *
 * L'audio in uscita è sempre PCM16 mono a [outputRate] (24 kHz come il server):
 * Piper produce 22 050 Hz e il TTS di sistema quello che vuole, e il turno ha
 * un solo `audio_start` con una sola frequenza — quindi si ricampiona qui.
 */
class LocalAssistTransport(
    private val scope: CoroutineScope,
    private val stt: SpeechToText?,
    /** Voci in ordine di preferenza (Piper, poi TTS di sistema): la prima che sa la lingua e non fallisce. */
    private val tts: List<TextToSpeech>,
    private val brain: OfflineBrain,
    private val decision: RouteDecision,
    hello: ClientMessage.Hello? = null,
    /** false quando sostituisce un server già connesso (ripiego a metà sessione): il `ready` c'è già stato. */
    emitReady: Boolean = true,
    private val outputRate: Int = 24_000,
    private val clock: () -> Long = monotonic(),
    private val log: (String) -> Unit = {},
) : AssistTransport {
    private val out = Channel<AssistFrame>(Channel.UNLIMITED)
    override val incoming: Flow<AssistFrame> = out.receiveAsFlow()

    private val profileLang: VoiceLang? = VoiceLang.fromCode(hello?.lang)
    private var lastContext: ClientMessage.Context? = null
    private var recordingTurn: String? = null
    private var recording = ShortArrayBuilder()
    private val jobs = mutableMapOf<String, Job>()
    private val pendingActions = mutableMapOf<String, CompletableDeferred<ActionOutcome>>()
    private var actionSeq = 0
    private var announced = false
    private val history = mutableListOf<Pair<String, String>>()
    private var closed = false

    init {
        if (emitReady) emit(ServerMessage.Ready(sessionId = "local-${clock() % 1_000_000}", profile = null, serverVersion = "telefono"))
    }

    override suspend fun send(message: ClientMessage) {
        if (closed) return
        when (message) {
            is ClientMessage.Hello -> Unit
            is ClientMessage.Context -> lastContext = message
            is ClientMessage.AudioStart -> {
                recordingTurn = message.turnId
                recording = ShortArrayBuilder()
            }
            is ClientMessage.AudioEnd -> {
                if (recordingTurn == message.turnId) {
                    val pcm = recording.toArray()
                    recordingTurn = null
                    recording = ShortArrayBuilder()
                    startTurn(message.turnId, audio = pcm, text = null)
                }
            }
            is ClientMessage.Text -> startTurn(message.turnId, audio = null, text = message.text)
            is ClientMessage.Screenshot -> log("offline: screenshot ignorato (niente visione sul telefono)")
            is ClientMessage.ActionResult -> pendingActions.remove(message.id)?.complete(ActionOutcome(message.ok, message.result, message.error))
            is ClientMessage.Cancel -> jobs[message.turnId]?.cancel()
            ClientMessage.Ping -> emit(ServerMessage.Pong)
            // Chat-only messages (files, history): no meaning for the local model.
            is ClientMessage.File, is ClientMessage.FileStart, is ClientMessage.FileChunk,
            is ClientMessage.FileEnd, ClientMessage.EndSession, is ClientMessage.Attach, is ClientMessage.View -> Unit
            // SPEC §161: server-side hints (the local Ready announces no features)
            is ClientMessage.AudioPause, is ClientMessage.AudioResume, is ClientMessage.Played, is ClientMessage.FirstAudio, is ClientMessage.Greet -> Unit
        }
    }

    override suspend fun sendAudio(pcm: ByteArray) {
        if (recordingTurn != null) recording.append(Pcm.toShorts(pcm))
    }

    override suspend fun close() {
        closed = true
        jobs.values.forEach { it.cancel() }
        pendingActions.values.forEach { it.cancel() }
        out.close()
    }

    private fun emit(m: ServerMessage) {
        out.trySend(AssistFrame.Message(m))
    }

    // ── Un turno ────────────────────────────────────────────────────────────

    private fun startTurn(turnId: String, audio: ShortArray?, text: String?) {
        jobs.values.forEach { it.cancel() } // un turno alla volta, come il server (audio_start = barge-in)
        val job = scope.launch { runTurn(turnId, audio, text) }
        jobs[turnId] = job
        job.invokeOnCompletion { jobs.remove(turnId) }
    }

    private class TurnClock(val start: Long) {
        var stt: Long? = null
        var firstDelta: Long? = null
        var brainEnd: Long? = null
        var ttsFirst: Long? = null
        var firstAudio: Long? = null
    }

    private suspend fun runTurn(turnId: String, audio: ShortArray?, text: String?) {
        val tc = TurnClock(clock())
        val speaker = Speaker(turnId, tc)
        var engine = "locale"
        var followup = false
        try {
            // 1. Trascrizione (solo per i turni a voce)
            val userText = if (audio != null) {
                val s = stt
                if (s == null || !s.isAvailable()) {
                    emit(ServerMessage.Error(turnId, "offline.no_stt", noSttMessage(profileLang ?: VoiceLang.IT)))
                    return
                }
                val r = s.transcribe(audio, 16_000, profileLang)
                tc.stt = clock() - tc.start
                log("MISURA offline stt=${tc.stt} ms per ${audio.size / 16} ms di audio: «${r.text}»")
                emit(ServerMessage.Transcript(turnId, r.text, final = true))
                r.text
            } else {
                text.orEmpty()
            }
            if (userText.isBlank()) {
                emit(ServerMessage.Done(turnId, timings = Timings(stt = tc.stt?.toDouble(), model = "locale"), empty = true))
                return
            }
            val lang = LanguagePick.choose(userText, profileLang)

            // 2. Dichiarazione «sono offline» (una volta per sessione locale), detta e mostrata
            if (!announced) {
                announced = true
                decision.announcement(lang)?.let { a ->
                    emit(ServerMessage.Status(turnId, a))
                    speaker.say(a, lang)
                }
            }

            // 3. Risposta dal cervello locale, detta frase per frase mentre arriva
            val answer = StringBuilder()
            val splitter = SentenceSplitter()
            val sink = object : OfflineReplySink {
                override suspend fun delta(text: String) {
                    if (text.isEmpty()) return
                    if (tc.firstDelta == null) tc.firstDelta = clock()
                    answer.append(text)
                    emit(ServerMessage.TextDelta(turnId, text))
                    splitter.push(text).forEach { speaker.say(it, lang) }
                }

                override suspend fun status(text: String) = emit(ServerMessage.Status(turnId, text))

                override suspend fun deviceAction(name: String, args: JsonObject, risk: Risk, confirmText: String?): ActionOutcome {
                    val id = "local-a${++actionSeq}"
                    val d = CompletableDeferred<ActionOutcome>()
                    pendingActions[id] = d
                    emit(ServerMessage.DeviceActionRequest(id, turnId, name, args, risk, confirmText))
                    return try { d.await() } finally { pendingActions.remove(id) }
                }

                override fun expectFollowup(value: Boolean) { followup = value }
                override fun engine(name: String) { engine = name }
            }
            brain.reply(OfflineTurn(turnId, userText, lang, decision.reason, lastContext, history.toList()), sink)
            tc.brainEnd = clock()
            splitter.flush().forEach { speaker.say(it, lang) }
            speaker.finish()
            val full = answer.toString()
            emit(ServerMessage.TextDone(turnId, full))
            history += userText to full
            while (history.size > 6) history.removeAt(0)
            speaker.end()
            val timings = Timings(
                stt = tc.stt?.toDouble(),
                llmFirstToken = tc.firstDelta?.let { (it - tc.start).toDouble() },
                llmTotal = tc.brainEnd?.let { b -> (b - (tc.start + (tc.stt ?: 0))).toDouble() },
                ttsFirstAudio = tc.ttsFirst?.toDouble(),
                total = (clock() - tc.start).toDouble(),
                model = "$engine|stt:${if (audio != null) "locale" else "-"}|tts:${speaker.engineName ?: "-"}",
            )
            log("MISURA offline turno=$turnId stt=${tc.stt} 1°testo=${timings.llmFirstToken} tts_1°audio=${tc.ttsFirst} " +
                "fine→1°audio=${tc.firstAudio?.let { it - tc.start }} totale=${timings.total} motore=${timings.model}")
            emit(ServerMessage.Done(turnId, expectFollowup = followup, timings = timings))
        } catch (e: CancellationException) {
            withContext(NonCancellable) {
                speaker.abort()
                emit(ServerMessage.Done(turnId, cancelled = true))
            }
            throw e
        } catch (e: Exception) {
            log("offline: turno $turnId fallito: ${e.message}")
            speaker.abort()
            emit(ServerMessage.Error(turnId, "offline.error", e.message ?: e::class.simpleName ?: "errore"))
        } finally {
            speaker.abort() // no-op dopo un turno finito bene; chiude il consumatore nei ritorni anticipati
        }
    }

    /**
     * Le frasi vengono sintetizzate in ordine, ma senza fermare il cervello:
     * mentre Piper dice la frase 1 il modello scrive la 2. Un canale e un solo
     * consumatore per turno.
     */
    private inner class Speaker(private val turnId: String, private val tc: TurnClock) {
        private val queue = Channel<Pair<String, VoiceLang>>(Channel.UNLIMITED)
        private var audioOpen = false
        var engineName: String? = null
        private val failed = mutableSetOf<String>()
        private val job = scope.launch {
            for ((sentence, lang) in queue) speak(sentence, lang)
        }

        fun say(sentence: String, lang: VoiceLang) {
            if (sentence.isNotBlank()) queue.trySend(sentence to lang)
        }

        suspend fun finish() {
            queue.close()
            job.join()
        }

        fun end() {
            if (audioOpen) emit(ServerMessage.AudioEnd(turnId))
            audioOpen = false
        }

        fun abort() {
            queue.close()
            job.cancel()
            end()
        }

        private suspend fun speak(sentence: String, lang: VoiceLang) {
            for (engine in tts) {
                if (engine.name in failed || !engine.supports(lang)) continue
                val t0 = clock()
                var got = false
                try {
                    engine.synthesize(sentence, lang).collect { chunk ->
                        if (!got) {
                            got = true
                            if (tc.ttsFirst == null) tc.ttsFirst = clock() - t0
                            if (engineName == null) engineName = engine.name
                        }
                        play(chunk)
                    }
                    return
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    log("offline: voce ${engine.name} fallita (${e.message})" + if (got) "" else ", passo alla prossima")
                    if (got) return // metà frase detta: non la si ripete con un'altra voce
                    failed += engine.name
                }
            }
            log("offline: nessuna voce per ${lang.code}, solo testo")
        }

        private fun play(chunk: TtsChunk) {
            if (chunk.pcm.isEmpty()) return
            if (!audioOpen) {
                audioOpen = true
                emit(ServerMessage.AudioStart(turnId, outputRate))
            }
            if (tc.firstAudio == null) tc.firstAudio = clock()
            val pcm = Resample.linear(chunk.pcm, chunk.sampleRate, outputRate)
            out.trySend(AssistFrame.Audio(Pcm.toBytes(pcm)))
        }
    }

    companion object {
        fun noSttMessage(lang: VoiceLang): String = when (lang) {
            VoiceLang.IT -> "Sono offline e la trascrizione sul telefono non è scaricata (Profili → Voce offline)."
            VoiceLang.FR -> "Je suis hors ligne et la transcription sur le téléphone n'est pas téléchargée."
            VoiceLang.EN -> "I'm offline and on-device transcription isn't downloaded yet."
        }

        fun monotonic(): () -> Long {
            val mark = TimeSource.Monotonic.markNow()
            return { mark.elapsedNow().inWholeMilliseconds }
        }
    }
}

/** Accumula frame PCM16 senza ricopiare tutto a ogni frame. */
internal class ShortArrayBuilder {
    private var data = ShortArray(16_000)
    private var size = 0

    fun append(s: ShortArray) {
        if (size + s.size > data.size) data = data.copyOf(maxOf(data.size * 2, size + s.size))
        s.copyInto(data, size)
        size += s.size
    }

    fun toArray(): ShortArray = data.copyOf(size)
}

object Resample {
    /** Ricampionamento lineare PCM16 mono. Per la voce (banda < 8 kHz) basta e avanza. */
    fun linear(pcm: ShortArray, from: Int, to: Int): ShortArray {
        if (from == to || pcm.isEmpty()) return pcm
        val n = (pcm.size.toLong() * to / from).toInt().coerceAtLeast(1)
        val step = from.toDouble() / to
        return ShortArray(n) { i ->
            val x = i * step
            val j = x.toInt().coerceAtMost(pcm.size - 1)
            val f = x - j
            val a = pcm[j].toInt()
            val b = if (j + 1 < pcm.size) pcm[j + 1].toInt() else a
            (a + (b - a) * f).toInt().toShort()
        }
    }

    /** Float [-1, 1] (sherpa-onnx) → PCM16. */
    fun floatToPcm16(samples: FloatArray): ShortArray = ShortArray(samples.size) { i ->
        (samples[i].coerceIn(-1f, 1f) * 32767f).toInt().toShort()
    }

    /** PCM16 → float [-1, 1] (ingresso di sherpa-onnx). */
    fun pcm16ToFloat(pcm: ShortArray): FloatArray = FloatArray(pcm.size) { pcm[it] / 32768f }
}
