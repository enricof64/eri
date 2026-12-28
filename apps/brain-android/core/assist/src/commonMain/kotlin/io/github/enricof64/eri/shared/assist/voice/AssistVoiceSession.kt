// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice

import io.github.enricof64.eri.shared.assist.ExecutedAction
import io.github.enricof64.eri.shared.assist.ToolLog
import io.github.enricof64.eri.shared.assist.local.LocalReply
import io.github.enricof64.eri.shared.assist.local.LocalSpeaker
import io.github.enricof64.eri.shared.assist.local.LocalTurnHandler
import io.github.enricof64.eri.shared.assist.local.Tier
import io.github.enricof64.eri.shared.assist.local.TurnOrigin
import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.assist.vision.ImageStage
import io.github.enricof64.eri.shared.assist.vision.TurnImageProvider
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.device.ConfirmEdits
import io.github.enricof64.eri.shared.assist.car.CarDisplay
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerGate
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerVerdict
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.model.WsProtocol
import io.github.enricof64.eri.shared.net.Backoff
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlin.time.TimeSource

/** In che fase è la conversazione a voce. La UI (pillola + bagliore) ne è una funzione. */
enum class VoicePhase {
    /** Niente microfono, niente turno in corso. */
    IDLE,
    /** Apertura del WebSocket. */
    CONNECTING,
    /** Microfono aperto, in attesa che l'utente parli. */
    LISTENING,
    /** L'utente sta parlando: l'audio va al server. */
    HEARING,
    /** Fine del parlato → aspettiamo trascrizione/modello. */
    THINKING,
    /** ERI parla (audio in riproduzione). */
    SPEAKING,
    /** Una device_action aspetta il sì dell'utente. */
    CONFIRMING,
    /** Errore che ferma la conversazione (connessione, autenticazione). */
    ERROR,
}

data class VoiceConfig(
    val endpointer: EndpointerConfig = EndpointerConfig(),
    /** Prima apertura: quanto si aspetta che l'utente cominci a parlare. */
    val firstListenMs: Long = 8_000,
    /** Dopo una risposta la conversazione resta in ascolto per un seguito. */
    val followupMs: Long = 6_000,
    /** Se il server dice `expect_followup` (ERI ha fatto una domanda) si aspetta di più. */
    val followupQuestionMs: Long = 9_000,
    /** Continuare ad ascoltare dopo la risposta (conversazione continua). */
    val continuous: Boolean = true,
    /** Parlare sopra ERI la interrompe. */
    val bargeIn: Boolean = true,
    /**
     * Voce continua necessaria per interrompere ERI. Più alta dell'apertura
     * normale: col vivavoce l'eco della voce di ERI, se l'AEC del telefono non
     * la toglie tutta, non deve bastare a farla tacere.
     */
    val bargeInSpeechMs: Int = 320,
    /** Voce continua necessaria per interrompere ERI MENTRE l'altoparlante suona (vedi [BargeInGate]). */
    val bargeInEchoSpeechMs: Int = 560,
    /** Quanto la voce dell'utente deve superare l'eco stimata (scala di Pcm.level, 0,18 ≈ 7 dB). */
    val bargeInEchoMargin: Float = 0.18f,
    /**
     * Ambienti rumorosi: per la FINE del turno la voce più debole di questi dB
     * rispetto a quella dell'utente è di qualcun altro e vale come silenzio
     * (vedi [NearFieldGate]). 0 = solo VAD.
     */
    val nearFieldDropDb: Double = 20.0,
    /**
     * Voce continua per aprire un turno quando la conversazione resta in
     * ascolto da sola dopo una risposta: lì un rumore che apre il turno diventa
     * un "Grazie." inventato da Whisper. Il pre-roll tiene comunque l'inizio.
     */
    val followupSpeechStartMs: Int = 160,
    /**
     * Voce vera (Silero + voce vicina + sopra il fondo, vedi [SpeechEvidence])
     * necessaria perché un turno chiuso dalla VAD vada a Whisper. Sotto, il
     * turno è rumore: si scarta senza dire nulla (niente "Grazie." inventati).
     * 0 = spento.
     */
    val minTurnSpeechMs: Int = 192,
    /** Di quanti dB la voce vera deve superare il rumore di fondo stimato. */
    val speechMarginDb: Double = 10.0,
    /**
     * Dopo una risposta, per questi ms la voce non apre un turno: è la coda
     * della voce di ERI (riverbero, AEC che si riassesta). Il pre-roll tiene
     * comunque l'inizio di chi parla subito.
     */
    val echoTailMs: Int = 256,
    /** Turni scartati di fila (solo rumore) prima di chiudere il microfono. */
    val maxDiscardedTurns: Int = 4,
    /**
     * SPEC §161: silence after the voice at which the phone tells the server
     * «the user paused» (`audio_pause`): the server transcribes now and says
     * whether the sentence reads finished. 0 = off. Only with a server that
     * lists `audio_pause` in `ready.features`.
     */
    val pauseHintMs: Int = 160,
    /**
     * SPEC §174: `audio_pause` only after this much of the user's own voice in
     * the turn (near-field, while streaming; the pre-roll does not count): a
     * pause before the user really spoke would have the server transcribe
     * the leading silence.
     */
    val pauseMinVoiceMs: Int = 256,
    /** SPEC §161: the server read the sentence as finished: the turn closes after this silence. */
    val completeEndSilenceMs: Int = 416,
    /** SPEC §161: the sentence is clearly unfinished («…e», «della…»): wait this long instead. */
    val incompleteEndSilenceMs: Int = 960,
    /**
     * The connection to ERI dropped with no turn open (a deploy restarting
     * brain-assist, an idle timeout, a network switch): for this long the
     * session quietly retries the SERVER (`reconnect`) before it accepts the
     * phone's path (`connect`, which in the Assist falls back to the phone) or,
     * when even that fails, reports the error. A restart of brain-assist takes
     * 15-20 s (real phone, 14/10).
     */
    val reconnectWindowMs: Long = 20_000,
    /**
     * A request made while reconnecting waits at most this long for the server;
     * then it goes the phone's way (`connect`): the user is not kept waiting
     * for the whole [reconnectWindowMs].
     */
    val reconnectTurnWaitMs: Long = 4_000,
    /** Pauses between reconnection attempts (the last one repeats). */
    val reconnectDelaysMs: List<Long> = listOf(250, 500, 1_000, 1_500, 2_000, 3_000),
    /** The most audio a request made while reconnecting keeps for the server (16 kHz PCM16). */
    val reconnectMaxAudioBytes: Int = 60 * 32_000,
    /**
     * SPEC §217: the server said it is restarting (`error server.restarting`, close 1012):
     * the session keeps trying the SERVER this long (a restart takes 15-20 s, a slow
     * host more) with a jittered exponential back-off between [restartBackoffBaseMs] and
     * [restartBackoffCapMs], instead of [reconnectWindowMs] with its fixed pauses.
     */
    val restartWindowMs: Long = 90_000,
    val restartBackoffBaseMs: Long = 1_000,
    val restartBackoffCapMs: Long = 30_000,
)

/**
 * Tempi di un turno misurati sul telefono, in ms.
 * `audioEnd*` partono dall'invio di `audio_end` (come `ws_client.py` del server);
 * [speechEndToFirstAudioMs] parte dall'ultimo frame con voce, quindi include
 * anche l'attesa della VAD ([EndpointerConfig.endSilenceMs]): è quello che
 * sente davvero l'utente.
 */
data class VoiceLatency(
    val turnId: String,
    val audioEndToTranscriptMs: Long? = null,
    val audioEndToFirstTextMs: Long? = null,
    val audioEndToFirstAudioMs: Long? = null,
    val speechEndToFirstAudioMs: Long? = null,
    val server: Timings? = null,
)

data class VoiceState(
    val phase: VoicePhase = VoicePhase.IDLE,
    val connected: Boolean = false,
    val micAvailable: Boolean = true,
    val profileName: String? = null,
    /** Ciò che il server ha capito (o il testo scritto). */
    val transcript: String = "",
    /**
     * SPEC §91: what the server understood SO FAR while the user still speaks
     * (tentative, `transcript` final=false, only with `hello.partials`). The
     * final [transcript] replaces it; empty outside a spoken turn.
     */
    val partialTranscript: String = "",
    /** La risposta di ERI, che si allunga coi `text_delta`. */
    val answer: String = "",
    /** Riga breve del server, es. «Cerco sul web…». */
    val status: String? = null,
    /** Volume del microfono 0..1, per il bagliore che respira. */
    val inputLevel: Float = 0f,
    val pendingAction: DeviceAction? = null,
    /** SPEC §82: the microphone is open for the spoken answer to [pendingAction]. */
    val confirmListening: Boolean = false,
    /** Cresce a ogni device_action riuscita: la UI fa il lampo. */
    val actionsDone: Int = 0,
    val lastAction: ExecutedAction? = null,
    /** Ascolto aperto dopo una risposta (non la prima domanda). */
    val followup: Boolean = false,
    val error: String? = null,
    /** The spoken answer could not be heard (code from the player, e.g. `stalled`, `write_failed`): the card offers «play». */
    val audioTrouble: String? = null,
    val latency: VoiceLatency? = null,
    /** P4: livello del routing dell'ultimo turno (0 regole, 1 locale, 2 cloud, 3 ragiona). */
    val tier: Int? = null,
    /** P4: l'ultimo turno è stato servito offline (solo telefono). */
    val offline: Boolean = false,
    /**
     * The server conversation that holds this Assist's turns (SPEC §16.2, from
     * `done.conversation_id`): known after the first answered server turn.
     */
    val conversationId: String? = null,
    /**
     * Stored answers (`done.message_id`) of the first and last turn of THIS
     * Assist in [conversationId]: the range a hand-off moves into a real chat
     * (SPEC §16.5 promote), leaving the rest of the day's quick requests alone.
     */
    val firstMessageId: String? = null,
    val lastMessageId: String? = null,
    /** A turn is open (sent, not yet `done`/cancelled): handing off now would cancel it. */
    val turnActive: Boolean = false,
    /**
     * The turn [transcript] and [answer] belong to (null before the first).
     * Changes in the same update that resets them, so a snapshot never pairs a
     * new turn with the previous turn's text (the chat's voice mode relies on it).
     */
    val turnId: String? = null,
    /**
     * Text mode of the pill (the user chose to type): microphone and ERI's voice
     * stay off, answers arrive as text only and listening never reopens by
     * itself. Ends with [AssistVoiceSession.exitTextMode] or the mic button.
     */
    val textMode: Boolean = false,
    /** The finished exchanges of this session, oldest first (at most [MAX_HISTORY]): the pill's chat. */
    val history: List<VoiceExchange> = emptyList(),
    /**
     * The connection to ERI dropped and the session is getting it back by
     * itself ([VoiceConfig.reconnectWindowMs]): not an error, the microphone
     * stays open and a request made meanwhile waits for the server (or goes
     * the phone's way).
     */
    val reconnecting: Boolean = false,
    /**
     * The answer in progress (or the last one) comes from the PHONE, not from
     * the server: the rules or the on-device model ([tryLocal][AssistVoiceSession]),
     * or the phone's own transport (offline voice, failover). The orb shows a
     * discreet cue for it.
     */
    val onDevice: Boolean = false,
    /**
     * SPEC §217: the server is restarting (it said so, or closed with 1012) and the
     * session is getting it back by itself, with [reconnecting] and a calm
     * [RESTARTING_STATUS] line: not an error, the conversation is kept.
     */
    val restarting: Boolean = false,
    /**
     * The turn the restart cut, offered as «Riprova» ([AssistVoiceSession.retryInterrupted]):
     * the same `turn_id` is sent again with the same text (SPEC §218: the key of a
     * server effect is `<turn_id>:<texthash>`, so a repeated request cannot repeat an effect).
     */
    val interrupted: InterruptedTurn? = null,
) {
    /** "Continue in the chat app": at least one exchange is stored and nothing is in flight. */
    val canContinueInChat: Boolean
        get() = conversationId != null && !turnActive && pendingAction == null
}

/**
 * A turn the server restart cut (SPEC §217). [text] is what the person asked
 * (typed, or the final transcript of a spoken turn); null = the words never
 * reached a transcript, so there is nothing to send again: only «parla di nuovo».
 */
data class InterruptedTurn(val turnId: String, val text: String?) {
    val canRetry: Boolean get() = !text.isNullOrBlank()
}

/** One finished exchange of the session (a voice or typed question and ERI's answer). */
data class VoiceExchange(
    val turnId: String,
    val userText: String,
    val answer: String,
    val cancelled: Boolean = false,
    val error: String? = null,
)

/** How many exchanges [VoiceState.history] keeps. */
const val MAX_HISTORY = 50

/**
 * Where a turn goes, read at every turn (a voice chat inside ERI Chat): its
 * conversation and the model asked for ("Reason" toggle, model selector).
 */
data class TurnOptions(
    val conversationId: String? = null,
    val model: String? = null,
    val thinking: Boolean? = null,
    val reasoningLevel: String? = null,
    /** A temporary chat (SPEC §713.15): the answer the next spoken turn continues; null = the connection's. */
    val parentId: String? = null,
)

sealed class VoiceEvent {
    /** Un turno chiuso: serve alla chat in-app per aggiungere i due messaggi. */
    data class TurnCompleted(
        val turnId: String,
        val userText: String,
        val answer: String,
        val timings: Timings?,
        val latency: VoiceLatency?,
        val actions: List<ExecutedAction>,
        val cancelled: Boolean = false,
        val error: String? = null,
        /** P3: l'immagine partita con il turno (schermo, fotocamera, galleria). */
        val image: ImageAttachment? = null,
        /** The server's id of the stored answer (a temporary chat's is its own `e-…`); null = none. */
        val messageId: String? = null,
    ) : VoiceEvent()

    /**
     * ERI asked for an approval during this conversation (SPEC §26.3): the
     * platform shows it right away (Second Brain: the approval screen over the
     * pill) when [io.github.enricof64.eri.shared.model.ApprovalCard.actionable].
     */
    data class ApprovalRequested(val approval: io.github.enricof64.eri.shared.model.ApprovalCard) : VoiceEvent()

    /**
     * SPEC §224.5: the server expects [tool] to make turn [turnId] slow and suggests
     * waiting [afterMs] before the «one moment» cue. Once per turn; the platform's
     * [EarconPolicy] decides whether a cue plays at all.
     */
    data class AckHint(val turnId: String, val afterMs: Long, val tool: String?) : VoiceEvent()
}

/**
 * La conversazione a voce col WebSocket `/v1/assist/ws` (SPEC §1.3), senza
 * nulla di Android: microfono, VAD e altoparlante arrivano dalle [AudioCapture],
 * [VoiceActivityDetector], [AudioPlayback] della piattaforma.
 *
 * Ciclo di un turno:
 * LISTENING → (VAD: voce) `audio_start` + pre-roll + frame → (VAD: silenzio)
 * `audio_end` → THINKING → `transcript`/`text_delta` → audio → SPEAKING →
 * `done` → fine della riproduzione → LISTENING per [VoiceConfig.followupMs]
 * → IDLE se nessuno parla.
 *
 * Barge-in: in THINKING/SPEAKING il microfono resta aperto; se la VAD sente
 * voce per [VoiceConfig.bargeInSpeechMs] si manda `cancel`, si ferma l'audio e
 * si apre subito un nuovo turno col pre-roll (la frase che ha interrotto non si
 * perde).
 *
 * CONCORRENZA: tutto gira nello [scope] passato, che DEVE avere un dispatcher a
 * un solo thread (Android: `Dispatchers.Default.limitedParallelism(1)`; nei test
 * quello di `runTest`). Così stato, frame e messaggi non hanno bisogno di lock.
 * I metodi pubblici si limitano ad accodare lavoro in quello scope.
 */
class AssistVoiceSession(
    private val scope: CoroutineScope,
    private val connect: suspend (ClientMessage.Hello) -> AssistTransport,
    private val hello: ClientMessage.Hello,
    private val capture: AudioCapture?,
    private val vad: VoiceActivityDetector,
    private val playback: AudioPlayback,
    private val agent: DeviceAgent? = null,
    private val config: VoiceConfig = VoiceConfig(),
    private val clock: () -> Long = monotonicMs(),
    /** Il microfono si apre/chiude: Android ci avvia e ferma il servizio in primo piano. */
    private val onMicActive: (Boolean) -> Unit = {},
    private val log: (String) -> Unit = {},
    /** Messaggio `context` (ora locale, batteria, app in primo piano) mandato a ogni connessione. */
    private val contextProvider: (() -> ClientMessage.Context?)? = null,
    /**
     * P3: rimanda il `context` anche all'inizio di OGNI turno (prima di
     * `audio_start`/`text`), così `screen_text` e ora locale sono quelli del
     * momento e non quelli dell'apertura del WebSocket.
     */
    private val contextEveryTurn: Boolean = false,
    /** P3: immagine da allegare al turno (`screenshot` prima di `audio_end`/`text`), se ce n'è. */
    private val images: TurnImageProvider? = null,
    /**
     * P4: livelli 0-1 sul telefono, PRIMA del server (SPEC §4.B). Testo scritto:
     * prima ancora di aprire il WebSocket (offline funziona). Voce con STT del
     * server: dopo la trascrizione, e solo il livello 0 (vedi [TurnOrigin]).
     */
    private val local: LocalTurnHandler? = null,
    /** P4: voce delle risposte locali (il TTS del server non c'è). */
    private val speaker: LocalSpeaker? = null,
    /**
     * P4: il server è raggiungibile? Offline la sessione non prova nemmeno a
     * connettersi all'apertura (niente errore rosso): scrive «offline» e i
     * turni scritti passano dai livelli 0-1.
     */
    private val online: () -> Boolean = { true },
    /** Conversation and model of each turn (`audio_end`/`text`); null = the connection's. */
    private val turnOptions: (() -> TurnOptions)? = null,
    /**
     * Reconnecting after a drop ([VoiceConfig.reconnectWindowMs]): the SERVER
     * only, failing fast instead of falling back to the phone. Null = [connect].
     * The Assist passes the hybrid connector's server-only path, so a restart
     * of brain-assist is waited out instead of locking the opening onto the phone.
     */
    private val reconnect: (suspend (ClientMessage.Hello) -> AssistTransport)? = null,
    /** The transport in use answers from the phone (offline voice, failover): for [VoiceState.onDevice]. */
    private val transportLocal: () -> Boolean = { false },
    /**
     * SPEC §82: the confirmation card of a SPOKEN turn is also answered by
     * voice (question said, answer heard, buttons kept). Null = buttons only.
     */
    private val voiceConfirm: VoiceConfirmPort? = null,
    /**
     * Voice recognition (docs/design/2026-12-08-voice-in-noise.md): "is this the owner's voice?"
     * for the end of the turn, the discard of a turn made of other people's voices, and the
     * barge-in. Null (the default, and whenever the person did not turn it on) = exactly the
     * behaviour without it. It never sits on the audio path: it reads its latest score.
     */
    private val speakerGate: SpeakerGate? = null,
) {
    private val _state = MutableStateFlow(VoiceState(micAvailable = capture != null))

    init {
        // the player says when an answer it was given cannot be heard: the card shows a hint and a «play» button
        // (called from the player's thread: onto the session's single thread)
        playback.setTroubleListener { why ->
            post {
                log("voce: la risposta non si sente ($why)")
                _state.update { it.copy(audioTrouble = why) }
            }
        }
    }

    /** The «play» button of the audio-trouble hint: the last answer again; the hint goes away when it starts. */
    fun replayAnswer() = post {
        if (playback.replayLast()) _state.update { it.copy(audioTrouble = null) }
    }
    val state: StateFlow<VoiceState> = _state.asStateFlow()

    private val _events = MutableSharedFlow<VoiceEvent>(extraBufferCapacity = 16)
    val events: SharedFlow<VoiceEvent> = _events.asSharedFlow()

    private enum class Listen { OFF, WAITING, STREAMING, BARGE_WATCH, PAUSED, CONFIRM }

    // SPEC §82: the spoken answer to a confirmation, heard here (never sent as a turn)
    private var confirmAnswer: CompletableDeferred<ShortArray?>? = null
    private var confirmPcm: MutableList<ShortArray>? = null
    /** Who the gate says spoke the last confirmation answer (UNKNOWN without voice recognition). */
    private var confirmVerdict: SpeakerVerdict = SpeakerVerdict.UNKNOWN

    private class Turn(val id: String, val voice: Boolean) {
        var userText = ""
        val answer = StringBuilder()
        val actions = mutableListOf<ExecutedAction>()
        var audioEndAt: Long? = null
        var lastSpeechAt: Long? = null
        var transcriptAt: Long? = null
        var firstTextAt: Long? = null
        var firstAudioAt: Long? = null
        var audioOpen = false
        var hadAudio = false
        var finished = false
        /** P3: immagine mandata con questo turno. */
        var image: ImageAttachment? = null
        /** P3: turno annullato e rifatto come testo con lo screenshot (niente evento). */
        var retried = false
        /** SPEC §161: `audio_pause` sent and no voice since. */
        var paused = false
        /** SPEC §174: the user's own voice streamed in this turn, in ms (pre-roll excluded). */
        var voiceMs = 0
        /** SPEC §161: `done` arrived and its voice is still playing (drain). */
        var draining = false
        /** SPEC §224.2: `first_audio` was sent for this turn (once). */
        var firstAudioSent = false
        /** SPEC §224.5: an `ack_hint` was taken for this turn (once). */
        var hinted = false
        /** `done.message_id` of this turn. */
        var messageId: String? = null
    }

    private var transport: AssistTransport? = null
    /** SPEC §161: `ready.features` of the server on the other side. */
    private var serverFeatures: Set<String> = emptySet()
    /** A call asked for its spoken opening ([startCall]) and `ready` has not said yet whether the server gives one. */
    private var greetPending = false
    private var readySeen = false
    private var greetHour: Int? = null
    /** The opening was asked in this session: never again, a reconnect included. */
    private var greeted = false
    private var readerJob: Job? = null
    private var micJob: Job? = null
    private var sessionId: String? = null
    private var turn: Turn? = null
    private var turnSeq = 0
    private var listen = Listen.OFF
    private val endpointer = Endpointer(config.endpointer)
    private val nearField = NearFieldGate(dropDb = config.nearFieldDropDb)
    private val preRoll = ArrayDeque<ShortArray>()
    /** Per ogni frame del pre-roll: era voce vera? (vedi [SpeechEvidence]) */
    private val preRollStrong = ArrayDeque<Boolean>()
    private val evidence = SpeechEvidence(
        frameMs = config.endpointer.frameMs,
        minSpeechMs = config.minTurnSpeechMs,
        marginDb = config.speechMarginDb,
    )
    private var listeningFollowup = false
    private var deafFrames = 0
    /** Until this instant (clock) the phone is playing a cue ([cuePlaying]). */
    private var cueUntil = 0L
    /**
     * A cue played while listening: the pre-roll keeps growing (up to
     * [MAX_HELD_PRE_ROLL_MS]) instead of sliding, until the cue is over and
     * nobody is talking, so a voice clearly heard over a cue keeps its start.
     */
    private var holdPreRoll = false
    /** Frames heard since the microphone opened: the last frame of [preRoll] has this number. */
    private var frameNo = 0L
    /**
     * First frame of the utterance heard AFTER the cue while [holdPreRoll]
     * (null = no voice yet). What the VAD hears during the cue is the cue.
     */
    private var heldSpeechFrom: Long? = null
    private var lastSpeechFrame = Long.MIN_VALUE / 2
    /** Last frame heard while a cue was playing: nothing up to it goes to the server... */
    private var lastCueFrame = Long.MIN_VALUE / 2
    /**
     * ...unless the user's voice was clearly heard over the cue (louder than
     * its echo for [VoiceConfig.bargeInSpeechMs], see [BargeInGate]): the turn
     * then starts from this frame (null = not heard).
     */
    private var voiceOverCueFrom: Long? = null
    private var discardedTurns = 0
    private val bargeGate = BargeInGate(
        frameMs = config.endpointer.frameMs,
        speechMs = config.bargeInSpeechMs,
        echoSpeechMs = config.bargeInEchoSpeechMs,
        margin = config.bargeInEchoMargin,
    )
    private var lastSpeechAt: Long? = null
    private var confirmation: CompletableDeferred<Boolean>? = null
    private var closed = false

    /** A dropped connection being recovered (see [VoiceConfig.reconnectWindowMs]); null = none. */
    private class Outage(val since: Long) {
        /** The last attempt (the phone's path, [connect]) was made: a new drop without any frame ends it. */
        var finalTried = false
        /**
         * Attempts so far, across reconnections that dropped again before any
         * frame: every attempt but the first waits its pause, so a server that
         * accepts and closes at once is never hammered in a loop.
         */
        var attempts = 0
        /** SPEC §217: the server announced a restart: longer window, back-off with jitter. */
        var restart = false
    }
    private var outage: Outage? = null
    /** The server said «restarting» (error or close 1012) and has not been reached again yet. */
    private var restartSeen = false
    private val restartBackoff = Backoff(config.restartBackoffBaseMs, config.restartBackoffCapMs)
    private var reconnectJob: Job? = null
    /** What a request made while reconnecting sends, in order (ClientMessage or ByteArray audio): one turn at most. */
    private val outbox = mutableListOf<Any>()
    private var outboxAudioBytes = 0
    /** The turn whose messages wait in [outbox], and since when it waits for an answer (AudioEnd/Text queued). */
    private var outboxTurn: String? = null
    private var waitingSince: Long? = null

    // ── API pubblica (thread qualsiasi) ─────────────────────────────────────

    /** Apre il WebSocket (prewarm del server) e, se c'è il microfono, comincia ad ascoltare. */
    fun start(listenNow: Boolean = true) = post {
        if (local != null && !online()) {
            _state.update { it.copy(phase = VoicePhase.IDLE, offline = true, status = OFFLINE_STATUS) }
            return@post
        }
        if (!ensureConnected()) return@post
        if (listenNow && capture != null) beginListening(config.firstListenMs, followup = false)
    }

    /**
     * A voice CALL: open the socket and, once the server says it can (`ready.features` lists `greet`), ask for its spoken
     * opening so the person hears the line is open, then listen when it ends (a turn like any other: the usual
     * follow-up listening). The greeting is asked ONCE per session: a reconnect inside the call never greets again.
     * A server without the feature, or a call without a microphone, just listens (or waits) as [start] does.
     * [hour] is the phone's local hour (0..23), for a time-of-day greeting.
     */
    fun startCall(hour: Int? = null) = post {
        if (local != null && !online()) {
            _state.update { it.copy(phase = VoicePhase.IDLE, offline = true, status = OFFLINE_STATUS) }
            return@post
        }
        if (greeted) {
            if (ensureConnected() && capture != null) beginListening(config.firstListenMs, followup = false)
            return@post
        }
        greetHour = hour
        greetPending = true
        if (!ensureConnected()) { greetPending = false; return@post }
        // `ready` decides (onMessage); a server that stays silent must not leave the call deaf, so after a short wait it just listens
        if (readySeen) settleGreeting() else scope.launch { delay(GREET_READY_WAIT_MS); post { settleGreeting() } }
    }

    /** The opening of a call is decided once the server's features are known (`ready`). */
    private suspend fun settleGreeting() {
        if (!greetPending) return
        greetPending = false
        if (WsProtocol.FEATURE_GREET in serverFeatures && !greeted && !transportLocal()) {
            greeted = true
            val turn = newTurn(voice = true)
            _state.update { it.copy(answer = "", status = null, phase = VoicePhase.THINKING, followup = false, error = null) }
            out(ClientMessage.Greet(turn.id, greetHour))
        } else if (capture != null) {
            beginListening(config.firstListenMs, followup = false)
        }
    }

    /** Tasto del microfono: ascolta / chiudi la frase / interrompi ERI, secondo la fase. */
    fun toggleMic() = post {
        when (_state.value.phase) {
            VoicePhase.HEARING -> closeVoiceTurn()
            VoicePhase.LISTENING -> stopMic(VoicePhase.IDLE)
            VoicePhase.THINKING, VoicePhase.SPEAKING -> {
                interruptCurrent()
                beginListening(config.followupMs, followup = true)
            }
            VoicePhase.CONFIRMING, VoicePhase.CONNECTING -> Unit
            VoicePhase.IDLE, VoicePhase.ERROR -> {
                if (local != null && !online()) {
                    // La voce offline ha bisogno dello STT sul telefono (P4b): per ora si scrive.
                    _state.update { it.copy(offline = true, status = OFFLINE_STATUS) }
                    return@post
                }
                if (!ensureConnected()) return@post
                beginListening(config.firstListenMs, followup = false)
            }
        }
    }

    /**
     * The user switched the pill to typing: the microphone closes right away (a
     * sentence being heard is dropped), ERI stops talking (the answer keeps
     * arriving as text) and, until [exitTextMode] or the mic button, no answer
     * reopens the microphone or plays audio.
     */
    fun enterTextMode() = post {
        _state.update { it.copy(textMode = true) }
        val t = turn?.takeIf { !it.finished }
        if (listen == Listen.STREAMING && t != null) interruptCurrent()
        turn?.audioOpen = false
        playback.stop()
        speaker?.stop()
        val p = _state.value.phase
        val active = turn?.finished == false
        stopMic(
            when (p) {
                VoicePhase.SPEAKING -> if (active) VoicePhase.THINKING else VoicePhase.IDLE
                VoicePhase.LISTENING, VoicePhase.HEARING -> VoicePhase.IDLE
                else -> p
            },
        )
    }

    /** Back to voice mode without opening the microphone (the mic button opens it: [toggleMic]). */
    fun exitTextMode() = post { _state.update { it.copy(textMode = false) } }

    /** Un turno scritto sullo stesso WebSocket (tastiera dell'overlay o chat). */
    fun sendText(text: String) = post {
        val t = text.trim()
        if (t.isEmpty()) return@post
        // P4: regole e modello locale prima del server (e senza rete).
        if (tryLocal(t, voice = false, origin = TurnOrigin.TYPED, replaces = null)) return@post
        if (!ensureConnected()) return@post
        interruptCurrent()
        val turn = newTurn(voice = false, transcript = t).also { it.userText = t }
        _state.update { it.copy(transcript = t, answer = "", status = null, phase = VoicePhase.THINKING, followup = false, error = null) }
        listen = if (micJob != null) watchOrPause() else Listen.OFF
        sendTurnContext()
        attachImage(turn, ImageStage.TEXT, t)
        out(textMessage(turn.id, t))
    }

    /** Ferma ERI (audio e modello) senza aprire un nuovo turno. */
    fun interrupt() = post {
        interruptCurrent()
        stopMic(VoicePhase.IDLE)
    }

    /**
     * Earcons (SPEC brain-assist §41): the phone is playing a cue for the next
     * [ms]. The microphone is never ignored (a cue must not cost the user a
     * word), but while the cue plays:
     * - the cue's echo does not open a turn: only a voice clearly louder than
     *   it does, with the same echo gate as a barge-in over ERI ([BargeInGate]);
     *   the platform stops the cue as soon as the turn opens (HEARING);
     * - the cue's audio never reaches the server (the echo canceller does not
     *   always remove it, and Whisper then transcribes the cue as the user's
     *   words): the turn starts after the cue, or, when the user's voice was
     *   clearly louder than the cue's echo, from where that voice began (the
     *   pre-roll grows instead of sliding while a cue plays, so that start is
     *   still there when the turn opens);
     * - the frames stay out of the noise estimate.
     * A voice turn already streaming (the user is talking) is never affected:
     * the platform does not play cues then.
     */
    fun cuePlaying(ms: Long) = post {
        if (ms <= 0) return@post
        val now = clock()
        if (now >= cueUntil && listen == Listen.WAITING) bargeGate.reset()
        cueUntil = maxOf(cueUntil, now + ms)
    }

    /** Risposta della scheda di conferma per una device_action rischiosa. */
    fun resolveConfirmation(ok: Boolean) {
        confirmation?.complete(ok)
    }

    /**
     * L'utente ha corretto gli argomenti nella scheda di conferma (P2: il testo
     * dell'SMS, vedi ConfirmEdits). Se poi conferma, si esegue con questi.
     */
    fun editPendingAction(args: JsonObject) = post {
        _state.update { s -> s.copy(pendingAction = s.pendingAction?.copy(args = args)) }
    }

    /** Il permesso del microfono è arrivato (o è stato tolto) mentre la sessione era viva. */
    fun setMicAvailable(available: Boolean) = post {
        _state.update { it.copy(micAvailable = available && capture != null) }
        if (!available) {
            val p = _state.value.phase
            stopMic(if (p == VoicePhase.THINKING || p == VoicePhase.SPEAKING || p == VoicePhase.CONFIRMING) p else VoicePhase.IDLE)
        }
    }

    /**
     * Chiude tutto (microfono, audio, WebSocket). [onClosed] gira alla fine,
     * nello scope della sessione: è lì che chi l'ha creato può cancellare lo scope.
     */
    fun close(onClosed: () -> Unit = {}) = post {
        if (closed) return@post
        closeNow()
        onClosed()
    }

    private suspend fun closeNow() {
        closed = true
        confirmation?.complete(false)
        reconnectJob?.cancel()
        clearOutbox()
        turn?.let { t -> if (!t.finished) runCatching { transport?.send(ClientMessage.Cancel(t.id)) } }
        stopMic(VoicePhase.IDLE)
        speaker?.stop()
        playback.stop()
        playback.release()
        readerJob?.cancel()
        runCatching { transport?.close() }
        transport = null
        vad.close()
    }

    // ── Connessione ─────────────────────────────────────────────────────────

    private suspend fun ensureConnected(): Boolean {
        if (closed) return false
        if (transport != null) return true
        // a dropped connection is being recovered: the request waits in the outbox
        if (outage != null) return true
        _state.update { it.copy(phase = VoicePhase.CONNECTING, error = null) }
        val t = try {
            connect(reconnectHello())
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            log("connessione fallita: ${e.message}")
            _state.update { it.copy(phase = VoicePhase.ERROR, connected = false, error = "Non riesco a raggiungere ERI: ${e.message ?: e::class.simpleName}") }
            return false
        }
        if (closed) { runCatching { t.close() }; return false }
        attach(t)
        _state.update { it.copy(phase = VoicePhase.IDLE) }
        return true
    }

    /** [t] becomes the session's transport: context first, then whatever waited in the outbox. */
    private suspend fun attach(t: AssistTransport) {
        transport = t
        contextProvider?.invoke()?.let { runCatching { t.send(it) } }
        _state.update { it.copy(connected = true) }
        readerJob = scope.launch {
            try {
                t.incoming.collect { onFrame(it) }
                onDisconnected(t, null)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                onDisconnected(t, e.message ?: e::class.simpleName)
            }
        }
        flushOutbox(t)
    }

    private suspend fun onDisconnected(t: AssistTransport, reason: String?) {
        if (closed || transport !== t) return
        log("WebSocket chiuso: $reason")
        transport = null
        val open = turn?.takeIf { !it.finished }
        val o = outage
        // No turn open (a deploy restarting brain-assist, an idle timeout, a network
        // switch): nothing was lost, so the session gets the connection back by
        // itself, microphone open, no error. 14/10: brain-assist restarted while the
        // pill listened and the pill showed «Connessione con ERI persa» and stopped.
        if (open == null && (o == null || !o.finalTried)) {
            startReconnect()
            return
        }
        playback.stop()
        if (open != null) finishTurn(open, null, error = "connessione persa")
        lostForGood("Connessione con ERI persa" + (reason?.let { r -> " ($r)" } ?: ""))
    }

    /** Nothing more to try: the error the pill shows (the user taps the mic to try again). */
    private fun lostForGood(message: String) {
        outage = null
        reconnectJob = null
        clearOutbox()
        stopMic(VoicePhase.ERROR)
        _state.update {
            it.copy(connected = false, reconnecting = false, restarting = false, phase = VoicePhase.ERROR, error = message, status = null)
        }
    }

    /**
     * The hello of a new connection after a drop: the same session and, after a
     * restart, the same conversation (known from `done`) so the server keeps filing
     * the turns where they were. A conversation the hello names itself wins.
     */
    private fun reconnectHello(): ClientMessage.Hello {
        val cid = hello.conversationId ?: _state.value.conversationId?.takeIf { restartSeen && it.isNotBlank() }
        return hello.copy(sessionId = sessionId, conversationId = cid)
    }

    private fun startReconnect() {
        if (closed) return
        if (outage == null) outage = Outage(clock())
        if (restartSeen) outage?.restart = true
        _state.update { it.copy(connected = false, reconnecting = true, status = if (restartSeen) RESTARTING_STATUS else it.status) }
        if (reconnectJob?.isActive == true) return
        log("connessione persa senza turni aperti: riconnessione")
        reconnectJob = scope.launch { reconnectLoop() }
    }

    /**
     * Gets the connection back after a drop: the server ([reconnect]) with short
     * pauses while [VoiceConfig.reconnectWindowMs] lasts, then (or as soon as a
     * request has waited [VoiceConfig.reconnectTurnWaitMs]) one last try with
     * [connect], which in the Assist falls back to the phone. Only when that fails
     * too does the pill show an error, and only if something was waiting.
     */
    private suspend fun reconnectLoop() {
        while (!closed) {
            val o = outage ?: return
            if (restartSeen) o.restart = true
            val window = if (o.restart) config.restartWindowMs else config.reconnectWindowMs
            if (o.attempts > 0) {
                val pause = if (o.restart) restartBackoff.next()
                else config.reconnectDelaysMs.getOrElse(o.attempts - 1) { config.reconnectDelaysMs.lastOrNull() ?: 1_000 }
                // never sleep past the moment a waiting request must go the phone's way
                val untilTurn = waitingSince?.let { config.reconnectTurnWaitMs - (clock() - it) } ?: Long.MAX_VALUE
                val untilWindow = window - (clock() - o.since)
                delay(minOf(pause, untilTurn, untilWindow).coerceAtLeast(0))
                if (closed || outage !== o) return
            }
            o.attempts++
            val now = clock()
            val waited = waitingSince?.let { now - it } ?: 0L
            val last = now - o.since >= window || waited >= config.reconnectTurnWaitMs
            val via = if (last) connect else (reconnect ?: connect)
            if (last) o.finalTried = true
            val t = try {
                via(reconnectHello())
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log("riconnessione ${o.attempts} fallita: ${e.message}")
                null
            }
            if (closed) { t?.let { runCatching { it.close() } }; return }
            if (t != null) {
                log("riconnesso dopo ${clock() - o.since} ms (${o.attempts} tentativi)")
                reconnectJob = null
                restartSeen = false
                restartBackoff.reset()
                _state.update {
                    it.copy(
                        reconnecting = false, restarting = false,
                        status = if (it.status == RECONNECTING_STATUS || it.status == RESTARTING_STATUS) null else it.status,
                    )
                }
                attach(t)
                return
            }
            if (last) {
                reconnectJob = null
                giveUp()
                return
            }
        }
    }

    /** The server did not come back and the phone's path failed too. */
    private fun giveUp() {
        val pending = outboxTurn
        if (pending == null && turn?.finished != false) {
            // nobody is waiting: no error. The next request starts over (ensureConnected).
            log("riconnessione abbandonata a riposo")
            outage = null
            clearOutbox()
            _state.update { it.copy(connected = false, reconnecting = false, restarting = false, status = null) }
            return
        }
        log("riconnessione fallita con una richiesta in attesa")
        turn?.takeIf { !it.finished }?.let { finishTurn(it, null, error = "connessione persa") }
        lostForGood("Non riesco a raggiungere ERI")
    }

    /**
     * Sends [m] on the transport, or, while a dropped connection is being
     * recovered (or once it dropped), keeps it for the new one ([outbox]).
     */
    private suspend fun out(m: ClientMessage) {
        val t = transport
        if (t != null) {
            t.send(m)
            return
        }
        if (closed) return
        when (m) {
            is ClientMessage.Cancel -> {
                // the waiting request was cancelled: it never reaches the server
                if (m.turnId == outboxTurn) clearOutbox()
                return
            }
            is ClientMessage.Context -> {
                // only the newest context matters
                outbox.removeAll { it is ClientMessage.Context }
                outbox += m
                return
            }
            is ClientMessage.AudioStart -> startOutboxTurn(m.turnId)
            is ClientMessage.Text -> {
                if (outboxTurn != m.turnId) startOutboxTurn(m.turnId)
                waitingSince = clock()
            }
            is ClientMessage.AudioEnd -> if (m.turnId == outboxTurn) waitingSince = clock() else return
            is ClientMessage.Screenshot -> Unit
            // results of actions, pings: meaningless on a new connection
            else -> return
        }
        outbox += m
        if (waitingSince != null) _state.update { it.copy(status = RECONNECTING_STATUS) }
        startReconnect()
    }

    private suspend fun outAudio(pcm: ByteArray) {
        val t = transport
        if (t != null) {
            t.sendAudio(pcm)
            return
        }
        if (closed || outboxTurn == null || waitingSince != null) return
        if (outboxAudioBytes + pcm.size > config.reconnectMaxAudioBytes) return
        outboxAudioBytes += pcm.size
        outbox += pcm
    }

    private fun startOutboxTurn(turnId: String) {
        // one request at most: the newer one replaced the older (the session cancelled it)
        val ctx = outbox.filterIsInstance<ClientMessage.Context>()
        val shots = outbox.filter { it is ClientMessage.Screenshot && it.turnId == turnId }
        outbox.clear(); outbox.addAll(ctx); outbox.addAll(shots)
        outboxAudioBytes = 0
        outboxTurn = turnId
        waitingSince = null
    }

    private fun clearOutbox() {
        val ctx = outbox.filterIsInstance<ClientMessage.Context>()
        outbox.clear(); outbox.addAll(ctx)
        outboxAudioBytes = 0
        outboxTurn = null
        waitingSince = null
        _state.update { if (it.status == RECONNECTING_STATUS) it.copy(status = null) else it }
    }

    private suspend fun flushOutbox(t: AssistTransport) {
        if (outbox.isEmpty()) return
        val items = outbox.toList()
        val turnId = outboxTurn
        outbox.clear()
        outboxAudioBytes = 0
        outboxTurn = null
        waitingSince = null
        if (turnId != null) log("mando il turno $turnId rimasto in attesa (${items.size} pezzi)")
        for (x in items) when (x) {
            // the transport's own context went first (attach): an older one would overwrite it
            is ClientMessage.Context -> Unit
            is ClientMessage -> t.send(x)
            is ByteArray -> t.sendAudio(x)
        }
        _state.update { if (it.status == RECONNECTING_STATUS) it.copy(status = null) else it }
    }

    // ── Microfono ───────────────────────────────────────────────────────────

    private fun beginListening(timeoutMs: Long, followup: Boolean) {
        if (capture == null || !_state.value.micAvailable) {
            _state.update { it.copy(phase = VoicePhase.IDLE) }
            return
        }
        endpointer.arm(timeoutMs, if (followup) config.followupSpeechStartMs else null)
        listen = Listen.WAITING
        listeningFollowup = followup
        deafFrames = if (followup) config.echoTailMs / config.endpointer.frameMs else 0
        bargeGate.reset()
        _state.update { it.copy(phase = VoicePhase.LISTENING, followup = followup, error = null, status = null, textMode = false) }
        if (micJob == null) {
            onMicActive(true)
            micJob = scope.launch {
                try {
                    capture.frames().collect { onAudioFrame(it) }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    log("microfono: ${e.message}")
                    micJob = null
                    onMicActive(false)
                    listen = Listen.OFF
                    _state.update { it.copy(phase = VoicePhase.IDLE, inputLevel = 0f, error = "Microfono non disponibile: ${e.message ?: "errore"}") }
                }
            }
        }
    }

    private fun stopMic(phase: VoicePhase) {
        listen = Listen.OFF
        preRoll.clear()
        preRollStrong.clear()
        releaseHeldPreRoll()
        micJob?.let {
            it.cancel()
            micJob = null
            onMicActive(false)
        }
        _state.update { it.copy(phase = phase, inputLevel = 0f, followup = false) }
    }

    private fun watchOrPause() = if (config.bargeIn) Listen.BARGE_WATCH else Listen.PAUSED

    private suspend fun onAudioFrame(frame: ShortArray) {
        val now = clock()
        frameNo++
        // a cue of the phone is playing (cuePlaying): its echo is not the user,
        // but the user may well be talking over it
        val cue = listen != Listen.STREAMING && now < cueUntil
        val speech = vad.isSpeech(frame)
        // voice recognition: copies the frame into its ring buffer, never waits for the verifier
        if (!cue) speakerGate?.onFrame(frame, speech)
        if (speech && !cue) lastSpeechAt = now
        val db = Pcm.dbfs(frame)
        val level = Pcm.level(frame)
        if (!cue) evidence.observe(db, speech)
        _state.update { it.copy(inputLevel = level) }
        if (cue) lastCueFrame = frameNo
        if (listen != Listen.STREAMING) {
            preRoll.addLast(frame)
            preRollStrong.addLast(evidence.isStrong(speech, db))
            holdForCue(cue, speech)
            val keep = if (holdPreRoll) maxOf(config.endpointer.preRollFrames, MAX_HELD_PRE_ROLL_MS / config.endpointer.frameMs)
            else config.endpointer.preRollFrames
            while (preRoll.size > keep) preRoll.removeFirst()
            while (preRollStrong.size > keep) preRollStrong.removeFirst()
        }
        when (listen) {
            Listen.OFF, Listen.PAUSED -> Unit
            Listen.CONFIRM -> onConfirmFrame(frame, speech, cue)
            Listen.WAITING -> {
                if (cue) {
                    // only a voice clearly louder than the cue's echo opens the turn
                    // now (the platform then stops the cue); anything else waits for
                    // the cue to end, with every frame kept in the pre-roll
                    if (deafFrames > 0) deafFrames--
                    val opens = bargeGate.onFrame(speech, level, CUE_OUT_LEVEL)
                    val run = bargeGate.runFrames
                    if (voiceOverCueFrom == null && run > 0 && run * config.endpointer.frameMs >= config.bargeInSpeechMs) {
                        voiceOverCueFrom = frameNo - run + 1
                    }
                    if (opens) {
                        log("voce sopra il segnale vocale: turno aperto")
                        openVoiceTurn(overCueFrom = frameNo - run + 1)
                        endpointer.forceSpeech()
                    } else if (endpointer.onFrame(false) == EndpointEvent.NO_SPEECH_TIMEOUT) {
                        stopMic(VoicePhase.IDLE)
                    }
                    return
                }
                // coda della voce di ERI appena finita: non apre un turno
                val opens = if (deafFrames > 0) { deafFrames--; false } else speech
                when (endpointer.onFrame(opens)) {
                    EndpointEvent.SPEECH_START -> openVoiceTurn()
                    EndpointEvent.NO_SPEECH_TIMEOUT -> stopMic(VoicePhase.IDLE)
                    else -> Unit
                }
            }
            Listen.STREAMING -> {
                outAudio(Pcm.toBytes(frame))
                val near = nearField.onFrame(speech, db, strong = evidence.isStrong(speech, db))
                val user = speakerGate?.frameIsUser(speech, near) ?: near
                evidence.count(evidence.isStrong(user, db))
                if (user) turn?.let { it.voiceMs += config.endpointer.frameMs }
                when (endpointer.onFrame(user)) {
                    EndpointEvent.SPEECH_END, EndpointEvent.MAX_LENGTH ->
                        if (turnIsReal()) closeVoiceTurn() else discardVoiceTurn()
                    else -> pauseHint(user)
                }
            }
            Listen.BARGE_WATCH -> {
                // a cue over ERI's thinking/speaking counts as the speaker playing
                val out = if (cue) maxOf(playback.level(), CUE_OUT_LEVEL) else playback.level()
                // SPEC §174: a voice far below the user's own (a TV, people in
                // the room) never cancels the turn ERI is answering
                if (bargeGate.onFrame(speech && nearField.isNear(db) && (speakerGate?.allowsBargeIn() ?: true), level, out)) {
                    log("barge-in")
                    interruptCurrent()
                    openVoiceTurn(overCueFrom = if (cue) frameNo - bargeGate.runFrames + 1 else null)
                    endpointer.forceSpeech()
                }
            }
        }
    }

    /**
     * Pre-roll bookkeeping around a cue ([cuePlaying]): from the first frame of
     * a cue the pre-roll is held; it is let go once the cue is over and no
     * voice was heard for [EndpointerConfig.endSilenceMs] (nobody was talking
     * over it). [heldSpeechFrom] marks where the utterance being held began.
     */
    private fun holdForCue(cue: Boolean, speech: Boolean) {
        if (cue) holdPreRoll = true
        if (!holdPreRoll) return
        val gap = config.endpointer.endSilenceMs / config.endpointer.frameMs
        if (speech) {
            // the VAD hears the cue as voice: the utterance starts after it
            if (!cue && (heldSpeechFrom == null || frameNo - lastSpeechFrame > gap)) heldSpeechFrom = frameNo
            lastSpeechFrame = frameNo
        } else if (!cue && frameNo - lastSpeechFrame > gap) {
            releaseHeldPreRoll()
        }
    }

    private fun releaseHeldPreRoll() {
        holdPreRoll = false
        heldSpeechFrom = null
        voiceOverCueFrom = null
    }

    /**
     * A turn opens: the pre-roll is cut so that no audio of a cue reaches
     * Whisper (on a real phone the greeting's echo, not removed by the
     * echo canceller, became «Bentornato, signore. Lumus.»):
     * - the user's voice clearly heard over the cue ([overCueFrom], or
     *   [voiceOverCueFrom]): from its first frame;
     * - otherwise from the first voice frame after the cue (minus the normal
     *   pre-roll), and never from a frame heard while the cue played, held
     *   pre-roll or not.
     */
    private fun trimPreRoll(overCueFrom: Long?) {
        val pre = config.endpointer.preRollFrames
        val over = overCueFrom ?: voiceOverCueFrom
        val held = heldSpeechFrom
        val start = when {
            over != null -> over
            holdPreRoll && held != null -> maxOf(held - pre, lastCueFrame + 1)
            else -> maxOf(frameNo - pre + 1, lastCueFrame + 1)
        }
        val first = frameNo - preRoll.size + 1
        val drop = (start - first).coerceIn(0L, preRoll.size.toLong()).toInt()
        val cueFrames = (minOf(lastCueFrame, frameNo) - first + 1).coerceIn(0L, drop.toLong())
        if (cueFrames > 0 && over == null) {
            log("pre-roll: tolti ${cueFrames * config.endpointer.frameMs} ms del segnale vocale")
        }
        repeat(drop) { preRoll.removeFirst(); preRollStrong.removeFirst() }
        releaseHeldPreRoll()
    }

    private suspend fun openVoiceTurn(overCueFrom: Long? = null) {
        val t = newTurn(voice = true)
        listen = Listen.STREAMING
        bargeGate.reset()
        nearField.reset()
        speakerGate?.beginTurn()
        trimPreRoll(overCueFrom)
        evidence.startTurn(preRollStrong.count { it })
        preRollStrong.clear()
        _state.update { it.copy(phase = VoicePhase.HEARING, transcript = "", partialTranscript = "", answer = "", status = null, error = null, latency = null) }
        sendTurnContext()
        out(ClientMessage.AudioStart(t.id))
        if (preRoll.isNotEmpty()) {
            val joined = ShortArray(preRoll.sumOf { it.size })
            var o = 0
            for (f in preRoll) { f.copyInto(joined, o); o += f.size }
            preRoll.clear()
            outAudio(Pcm.toBytes(joined))
        }
    }

    /**
     * SPEC §161: the user stopped for [VoiceConfig.pauseHintMs]: `audio_pause`
     * (the server transcribes now and may answer [ServerMessage.Endpoint]);
     * voice again: `audio_resume` and the normal end silence again.
     */
    private suspend fun pauseHint(user: Boolean) {
        val t = turn ?: return
        if (config.pauseHintMs <= 0 || "audio_pause" !in serverFeatures) return
        if (user) {
            if (!t.paused) return
            t.paused = false
            endpointer.setEndSilence(null)
            runCatching { out(ClientMessage.AudioResume(t.id)) }
        } else if (!t.paused && endpointer.silenceMs >= config.pauseHintMs && turnIsReal() &&
            t.voiceMs >= config.pauseMinVoiceMs
        ) {
            t.paused = true
            runCatching { out(ClientMessage.AudioPause(t.id)) }
        }
    }

    /**
     * SPEC §161: the server's reading of what the user said up to the pause.
     * Finished: the turn closes after [VoiceConfig.completeEndSilenceMs] (now,
     * if that much silence is already there); clearly unfinished: after
     * [VoiceConfig.incompleteEndSilenceMs]. A hint for an older pause (the user
     * spoke again since) is ignored.
     */
    private suspend fun onEndpoint(m: ServerMessage.Endpoint) {
        val t = turn ?: return
        if (t.id != m.turnId || listen != Listen.STREAMING || !t.paused) return
        val complete = m.complete ?: return
        val ms = if (complete) config.completeEndSilenceMs else config.incompleteEndSilenceMs
        endpointer.setEndSilence(ms)
        log("fine frase ${if (complete) "probabile" else "improbabile"} (stt ${m.sttMs} ms): silenzio di chiusura $ms ms, già ${endpointer.silenceMs} ms")
        if (endpointer.silenceMs >= ms) {
            if (turnIsReal()) closeVoiceTurn() else discardVoiceTurn()
        }
    }

    /**
     * Il turno chiuso dalla VAD era solo rumore (troppa poca voce vera, vedi
     * [SpeechEvidence]): non va a Whisper, che ci inventerebbe "Grazie.". Il
     * server riceve `cancel` (butta l'audio), il turno non produce eventi e si
     * torna in ascolto come prima, senza "Non ho sentito".
     */
    private suspend fun discardVoiceTurn() {
        val t = turn ?: return
        if (listen != Listen.STREAMING) return
        speakerGate?.let { g -> log("turno ${t.id}: ${if (g.turnAccepted()) "voce utente" else "solo voci di altri"}; ${g.logLine()}") }
        log("turno ${t.id} scartato: ${evidence.speechMs} ms di voce vicina sopra il fondo (${evidence.floorDb?.toInt()} dBFS), servono ${evidence.minSpeechMs}")
        t.retried = true     // nessun evento: per la chat questo turno non c'è
        t.finished = true
        t.audioOpen = false
        runCatching { out(ClientMessage.Cancel(t.id)) }
        _state.update { it.copy(turnActive = if (turn === t) false else it.turnActive, transcript = "", partialTranscript = "", inputLevel = 0f) }
        if (++discardedTurns >= config.maxDiscardedTurns) {
            log("$discardedTurns turni di solo rumore di fila: microfono chiuso")
            discardedTurns = 0
            stopMic(VoicePhase.IDLE)
            return
        }
        beginListening(if (listeningFollowup) config.followupMs else config.firstListenMs, followup = listeningFollowup)
    }

    /** Enough real voice, and (with voice recognition on) not only other people's voices. */
    private fun turnIsReal(): Boolean = evidence.enough && (speakerGate?.turnAccepted() ?: true)

    private suspend fun closeVoiceTurn() {
        val t = turn ?: return
        if (listen != Listen.STREAMING) return
        speakerGate?.let { log("turno ${t.id}: ${it.logLine()}") }
        discardedTurns = 0
        t.audioEndAt = clock()
        t.lastSpeechAt = lastSpeechAt
        if (nearField.dropped > 0) {
            log("turno ${t.id}: voce utente ~${nearField.userLevelDb?.toInt()} dBFS, ${nearField.dropped} frame di voce lontana ignorati per la fine del turno")
        }
        listen = watchOrPause()
        bargeGate.reset()
        _state.update { it.copy(phase = VoicePhase.THINKING, inputLevel = 0f) }
        // P3: il fotogramma (videochiamata) o lo screenshot («Guarda») parte PRIMA di audio_end.
        attachImage(t, ImageStage.VOICE_END, null)
        val o = turnOptions?.invoke()
        out(ClientMessage.AudioEnd(t.id, conversationId = o?.conversationId, model = o?.model, thinking = o?.thinking, reasoningLevel = o?.reasoningLevel, parentId = o?.parentId,
            speaker = speakerGate?.turnVerdict()?.name?.lowercase()))
    }

    // ── P3 «Occhi»: contesto per turno e immagini ───────────────────────────

    private suspend fun sendTurnContext() {
        if (!contextEveryTurn) return
        val c = contextProvider?.invoke() ?: return
        runCatching { out(c) }
    }

    /** Chiede alla piattaforma un'immagine per il turno e, se c'è, la manda come `screenshot`. */
    private suspend fun attachImage(t: Turn, stage: ImageStage, text: String?): Boolean {
        val provider = images ?: return false
        val img = try {
            provider.imageFor(stage, text)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            log("immagine non pronta (${stage.name}): ${e.message}")
            null
        } ?: return false
        t.image = img
        out(img.toMessage(t.id))
        log("immagine allegata al turno ${t.id}: $img")
        return true
    }

    /**
     * La frase a voce chiedeva di guardare lo schermo («cosa vedi qui?») ma il
     * turno è partito senza immagine: lo STT si conosce solo ora. Si annulla il
     * turno (`cancel`, il server ferma il modello) e lo si rifà come TESTO con
     * lo screenshot davanti — lo STT non si ripete, si perde solo l'inizio del
     * modello. Il turno annullato non produce eventi: per la chat è un turno solo.
     */
    private suspend fun retryWithScreen(old: Turn, text: String): Boolean {
        val provider = images ?: return false
        val img = try {
            provider.imageFor(ImageStage.TRANSCRIPT, text)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            log("screenshot non pronto: ${e.message}")
            null
        } ?: return false
        old.retried = true
        old.finished = true
        old.audioOpen = false
        playback.stop()
        runCatching { out(ClientMessage.Cancel(old.id)) }
        val t = newTurn(voice = old.voice, transcript = text).also {
            it.userText = text
            it.audioEndAt = old.audioEndAt
            it.lastSpeechAt = old.lastSpeechAt
            it.transcriptAt = old.transcriptAt
            it.image = img
        }
        log("turno ${old.id} rifatto come ${t.id} con lo screenshot")
        _state.update { it.copy(answer = "", status = "Guardo lo schermo…") }
        out(img.toMessage(t.id))
        out(textMessage(t.id, text))
        return true
    }

    // ── P4: livelli 0-1 sul telefono ────────────────────────────────────────

    /**
     * Prova a chiudere il turno sul telefono. true = fatto (risposta, azione,
     * voce locale); false = va al server. [replaces]: il turno a voce del server
     * da annullare (la trascrizione era un comando di livello 0).
     */
    private suspend fun tryLocal(text: String, voice: Boolean, origin: TurnOrigin, replaces: Turn?): Boolean {
        val handler = local ?: return false
        if (replaces == null) {
            _state.update { it.copy(transcript = text, answer = "", status = null, phase = VoicePhase.THINKING, error = null) }
        }
        val reply: LocalReply = try {
            handler.handle(text, origin, localPrompt())
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            log("livello locale fallito: ${e.message}")
            null
        } ?: return false
        if (replaces != null) {
            replaces.retried = true // nessun evento per il turno del server: per la chat il turno è uno solo
            replaces.finished = true
            replaces.audioOpen = false
            playback.stop()
            runCatching { out(ClientMessage.Cancel(replaces.id)) }
        } else {
            interruptCurrent()
        }
        val t = newTurn(voice, transcript = text).also {
            it.userText = text
            it.audioEndAt = replaces?.audioEndAt
            it.lastSpeechAt = replaces?.lastSpeechAt
            it.transcriptAt = replaces?.transcriptAt
            val now = clock()
            it.firstTextAt = now
            if (speaker != null) it.firstAudioAt = now
            it.actions += reply.actions
            it.answer.append(reply.text)
        }
        log("turno ${t.id} chiuso sul telefono: livello ${reply.tier.level} (${reply.reason}) in ${reply.ms} ms")
        val ok = reply.actions.count { it.ok }
        _state.update {
            it.copy(
                transcript = text, answer = reply.text, status = null, error = null, followup = false,
                phase = if (speaker != null && !it.textMode) VoicePhase.SPEAKING else VoicePhase.THINKING,
                actionsDone = it.actionsDone + ok, lastAction = reply.actions.lastOrNull() ?: it.lastAction,
                offline = reply.offline, onDevice = true,
            )
        }
        finishTurn(t, reply.timings())
        speaker?.takeIf { !_state.value.textMode }?.let { sp ->
            try {
                sp.speak(reply.text, reply.lang)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log("voce locale: ${e.message}")
            }
        }
        if (turn !== t || closed) return true // un barge-in ha aperto un altro turno
        afterTurn(expectFollowup = false, wasVoice = voice)
        return true
    }

    /** Conferme dei turni locali: stessa scheda (CONFIRMING) delle device_action del server. */
    private fun localPrompt() = object : ConfirmationPrompt {
        override suspend fun confirm(action: DeviceAction): Boolean = review(action) != null

        override suspend fun review(action: DeviceAction): JsonObject? {
            val before = listen
            listen = if (micJob != null) Listen.PAUSED else Listen.OFF
            _state.update { it.copy(phase = VoicePhase.CONFIRMING, pendingAction = action) }
            val d = CompletableDeferred<Boolean>()
            confirmation = d
            val ok = try { d.await() } finally { confirmation = null }
            val args = if (ok) (_state.value.pendingAction?.args ?: action.args) else null
            listen = if (before == Listen.OFF || micJob == null) Listen.OFF else watchOrPause()
            _state.update { it.copy(phase = VoicePhase.THINKING, pendingAction = null) }
            return args
        }
    }

    /** A new turn; its id, [transcript] and an empty answer go in ONE state update (see [VoiceState.turnId]). */
    private fun newTurn(voice: Boolean, transcript: String = "", id: String? = null): Turn {
        turnSeq++
        val t = Turn(id ?: "t$turnSeq-${clock() % 100_000}", voice)
        _state.update {
            it.copy(
                turnActive = true, turnId = t.id, transcript = transcript, partialTranscript = "", answer = "",
                onDevice = transportLocal(), interrupted = null,
            )
        }
        return t.also { turn = it }
    }

    private fun textMessage(turnId: String, text: String): ClientMessage.Text {
        val o = turnOptions?.invoke()
        return ClientMessage.Text(turnId, text, conversationId = o?.conversationId, parentId = o?.parentId, model = o?.model, thinking = o?.thinking, reasoningLevel = o?.reasoningLevel)
    }

    /** Annulla il turno in corso (barge-in, nuovo testo, tasto stop). */
    private suspend fun interruptCurrent() {
        val t = turn ?: return
        speaker?.stop()
        if (t.finished) {
            // SPEC §161: `done` already arrived but ERI is still speaking (the
            // voice is made faster than it plays): stop it now, and tell the
            // server how much was heard, so the answer is stored as cut short.
            if (t.draining) {
                val played = playback.playedMs()
                playback.stop()
                t.draining = false
                if (played != null && "played" in serverFeatures) runCatching { out(ClientMessage.Played(t.id, played)) }
                log("voce interrotta dopo ${played ?: "?"} ms (turno ${t.id} già chiuso dal server)")
            }
            return
        }
        t.audioOpen = false
        playback.stop()
        confirmation?.complete(false)
        runCatching { out(ClientMessage.Cancel(t.id)) }
        finishTurn(t, null, cancelled = true)
    }

    // ── Messaggi dal server ─────────────────────────────────────────────────

    private suspend fun onFrame(frame: AssistFrame) {
        // the other side talks: a recovered connection is a working one again
        if (outage != null && reconnectJob == null) outage = null
        when (frame) {
            is AssistFrame.Audio -> onAudio(frame.pcm)
            is AssistFrame.Message -> onMessage(frame.message)
        }
    }

    private fun current(turnId: String?): Turn? = turn?.takeIf { !it.finished && (turnId == null || it.id == turnId) }

    private fun onAudio(pcm: ByteArray) {
        // Frame di un turno annullato o non ancora annunciato da `audio_start`: si buttano.
        val t = turn ?: return
        if (!t.audioOpen || _state.value.textMode) return
        if (t.firstAudioAt == null) {
            t.firstAudioAt = clock()
            t.hadAudio = true
            log("primo audio del turno ${t.id}: ${latencyOf(t, null).audioEndToFirstAudioMs} ms da audio_end")
            _state.update { it.copy(phase = if (it.phase == VoicePhase.THINKING) VoicePhase.SPEAKING else it.phase, latency = latencyOf(t, null)) }
        }
        playback.write(pcm)
        reportFirstAudio(t)
    }

    /**
     * SPEC §224.2: the first sample of this turn's answer went to the audio output; tell the
     * server how long after the end of the user's speech (the instant the VAD closed it, the
     * one `audio_end` is sent at). Once per turn, only for a spoken turn, only when the server
     * listed `first_audio` and is the one answering: an older server (feature absent), the
     * phone's own transport (features of a server no longer in use) and a typed turn (no VAD
     * close to measure from) get nothing.
     */
    private fun reportFirstAudio(t: Turn) {
        if (t.firstAudioSent || !t.voice || WsProtocol.FEATURE_FIRST_AUDIO !in serverFeatures || transportLocal()) return
        val end = t.audioEndAt ?: return
        t.firstAudioSent = true
        val ms = (clock() - end).coerceAtLeast(0)
        scope.launch { runCatching { out(ClientMessage.FirstAudio(t.id, ms)) } }
    }

    private suspend fun onMessage(m: ServerMessage) {
        // a failover moves the turn to the phone mid-way (FailoverTransport): the orb follows
        if (turn?.finished == false && !_state.value.onDevice && transportLocal()) _state.update { it.copy(onDevice = true) }
        when (m) {
            is ServerMessage.Ready -> {
                sessionId = m.sessionId
                serverFeatures = m.features.toSet()
                readySeen = true
                settleGreeting()
                _state.update { it.copy(connected = true, profileName = m.profile?.displayName ?: m.profile?.userId) }
            }
            is ServerMessage.Transcript -> current(m.turnId)?.let { t ->
                if (!m.final) {
                    // SPEC §91: tentative only, never the turn's text (a late one after the final is ignored)
                    if (t.transcriptAt == null && m.text.isNotBlank()) _state.update { it.copy(partialTranscript = m.text) }
                    return@let
                }
                t.userText = m.text
                if (t.transcriptAt == null) t.transcriptAt = clock()
                _state.update { it.copy(transcript = m.text, partialTranscript = "") }
                // P4: «timer di 3 minuti» detto a voce: livello 0 sul telefono, il turno del server si annulla.
                if (m.final && t.voice && !t.retried && t.image == null && local != null &&
                    tryLocal(m.text, voice = true, origin = TurnOrigin.VOICE_SERVER_STT, replaces = t)
                ) return@let
                if (m.final && t.voice && t.image == null && !t.retried) retryWithScreen(t, m.text)
            }
            is ServerMessage.Status -> if (current(m.turnId) != null) _state.update { it.copy(status = m.text) }
            is ServerMessage.TextDelta -> current(m.turnId)?.let { t ->
                if (t.firstTextAt == null) t.firstTextAt = clock()
                t.answer.append(m.delta)
                _state.update { it.copy(answer = t.answer.toString(), status = null) }
            }
            is ServerMessage.TextDone -> current(m.turnId)?.let { t ->
                t.answer.clear(); t.answer.append(m.text)
                _state.update { it.copy(answer = m.text, status = null) }
            }
            is ServerMessage.AudioStart -> current(m.turnId)?.takeIf { !_state.value.textMode }?.let { t ->
                t.audioOpen = true
                if (_state.value.audioTrouble != null) _state.update { it.copy(audioTrouble = null) }
                playback.start(m.sampleRate)
            }
            is ServerMessage.AudioEnd -> turn?.takeIf { it.id == m.turnId }?.audioOpen = false
            is ServerMessage.DeviceActionRequest -> current(m.turnId)?.let { t -> scope.launch { runAction(t, m.toDeviceAction()) } }
            is ServerMessage.Done -> current(m.turnId)?.let { t -> onDone(t, m) }
            is ServerMessage.Endpoint -> onEndpoint(m)
            is ServerMessage.AckHint -> current(m.turnId)?.takeIf { !it.hinted }?.let { t ->
                t.hinted = true
                _events.tryEmit(VoiceEvent.AckHint(t.id, m.afterMs, m.tool))
            }
            is ServerMessage.Error -> {
                // SPEC §217: a restart is not a failure: calm state, reconnect, «riprova»
                if (WsProtocol.isRestart(m.code)) { onRestarting(m.turnId); return }
                val t = current(m.turnId)
                log("errore dal server: ${m.code} ${m.message}")
                if (t != null) {
                    playback.stop()
                    finishTurn(t, null, error = m.message.ifBlank { m.code })
                    _state.update { it.copy(error = humanError(m.code, m.message)) }
                    afterTurn(expectFollowup = false, wasVoice = t.voice)
                } else if (turn == null || turn?.finished == true) {
                    _state.update { it.copy(error = humanError(m.code, m.message)) }
                }
            }
            is ServerMessage.ApprovalRequested -> _events.tryEmit(VoiceEvent.ApprovalRequested(m.approval))
            // the outcome reaches the approval screen / the notification
            is ServerMessage.ApprovalUpdated -> Unit
            ServerMessage.Pong, is ServerMessage.SessionEnded, is ServerMessage.Unknown, is ServerMessage.ConversationUpdated,
            // artifacts are offered to chat clients only (SPEC §18.1), never to the voice Assist;
            // re-attaching (§16.8) is for chat clients too: a voice turn is cancelled on disconnect
            is ServerMessage.ArtifactStored, is ServerMessage.TimerUpdated, is ServerMessage.ContextCondensed, is ServerMessage.TurnStarted, is ServerMessage.TurnState,
            // the step timeline (SPEC §23) and its reasoning (SPEC §37.2) are shown by the chat app only
            is ServerMessage.Step, is ServerMessage.ReasoningDelta -> Unit
        }
    }

    /**
     * SPEC §217: `error server.restarting` (or the close with 1012, which the transport
     * turns into the same message). The conversation stays: no error line, no error
     * cue, the turn it cut becomes [VoiceState.interrupted] («Riprova» sends the same
     * `turn_id` and text again) and the microphone goes on listening while the session
     * reconnects (the close that follows takes the no-turn-open path of [onDisconnected]).
     */
    private fun onRestarting(turnId: String?) {
        // the error and the 1012 close both say it, back to back: the second, with no turn id,
        // must not cut a turn the person started in between
        val first = !restartSeen
        restartSeen = true
        log("server in riavvio")
        val t = turn?.takeIf { !it.finished && (it.id == turnId || (turnId.isNullOrBlank() && first)) }
        if (t != null) {
            playback.stop()
            t.audioOpen = false
            val text = t.userText.takeIf { it.isNotBlank() }
            _state.update { it.copy(interrupted = InterruptedTurn(t.id, text)) }
            // cancelled: no error cue, no error in the pill
            finishTurn(t, null, cancelled = true)
            afterTurn(expectFollowup = false, wasVoice = t.voice)
        }
        _state.update { it.copy(restarting = true, error = null, status = RESTARTING_STATUS) }
    }

    /**
     * «Riprova» after a restart cut a turn: the same `turn_id` and the same words are sent
     * again (typed, or the final transcript of the spoken turn). While the session is still
     * reconnecting the request waits in the outbox like any other. Nothing to send for a
     * spoken turn that never got a transcript.
     */
    fun retryInterrupted() = post {
        val i = _state.value.interrupted ?: return@post
        val text = i.text?.takeIf { it.isNotBlank() } ?: return@post
        if (!ensureConnected()) return@post
        interruptCurrent()
        val retry = newTurn(voice = false, transcript = text, id = i.turnId).also { it.userText = text }
        _state.update { it.copy(transcript = text, answer = "", phase = VoicePhase.THINKING, followup = false, error = null) }
        listen = if (micJob != null) watchOrPause() else Listen.OFF
        sendTurnContext()
        out(textMessage(retry.id, text))
    }

    private fun humanError(code: String, message: String): String = when {
        code.startsWith("auth") || code == "unauthorized" -> "Token non valido per ERI"
        code == "audio.too_long" -> "Frase troppo lunga"
        else -> message.ifBlank { code }
    }

    // ── SPEC §82: answering a confirmation by voice ─────────────────────────

    /** Only for a spoken turn, with a microphone, not in text mode, and when the platform can say and hear. */
    private fun confirmsByVoice(spoken: Boolean): Boolean =
        voiceConfirm != null && spoken && capture != null && _state.value.micAvailable && !_state.value.textMode

    /** The micJob this confirmation opened (the turn had none): closed when it ends. */
    private var confirmOpenedMic = false

    /**
     * Says the question, hears the answer, decides: yes → run, no → drop,
     * «cambia il testo in …» → new text and the question again. Two answers it
     * cannot read and it stops: the buttons decide. A tap meanwhile cancels this.
     */
    private suspend fun confirmByVoice(d: CompletableDeferred<Boolean>) {
        val port = voiceConfirm ?: return
        playback.drain()     // ERI finishes what it was saying first
        var unclear = 0
        var question = _state.value.pendingAction?.let { CarDisplay.confirmQuestion(it) } ?: return
        while (!d.isCompleted && unclear < MAX_UNCLEAR_CONFIRM) {
            port.say(question)
            if (d.isCompleted) return
            val pcm = hearConfirmAnswer(config.followupQuestionMs) ?: return     // silence: the buttons decide
            if (d.isCompleted) return
            val heard = runCatching { port.transcribe(Pcm.toWav(pcm)) }.getOrDefault(emptyList())
            val action = _state.value.pendingAction ?: return
            val gate = speakerGate
            // with voice recognition on, a voice that is not the owner's never answers (see onConfirmFrame); a
            // spoken edit of the text needs the gate to say USER, not just "not someone else"
            val editable = ConfirmEdits.editableArg(action.name) != null &&
                (gate == null || confirmVerdict == SpeakerVerdict.USER)
            val reply = ConfirmReplies.parse(heard, editable = editable)
            // never the words heard: they can be the text of a message
            log("conferma a voce: ${reply::class.simpleName}")
            when (reply) {
                ConfirmReply.Yes -> { d.complete(true); return }
                ConfirmReply.No -> { d.complete(false); return }
                is ConfirmReply.Edit -> {
                    val edited = action.copy(args = ConfirmEdits.withEdit(action, reply.text))
                    _state.update { it.copy(pendingAction = edited) }
                    question = CarDisplay.confirmQuestion(edited)
                }
                ConfirmReply.Unknown -> { unclear++; question = ConfirmReplies.RETRY }
            }
        }
    }

    /** One utterance after the question, kept here (null = nothing said in [timeoutMs]). */
    private suspend fun hearConfirmAnswer(timeoutMs: Long): ShortArray? {
        if (capture == null || !_state.value.micAvailable) return null
        val d = CompletableDeferred<ShortArray?>()
        confirmAnswer = d
        confirmPcm = null
        confirmVerdict = SpeakerVerdict.UNKNOWN
        speakerGate?.beginTurn()
        endpointer.arm(timeoutMs, null)
        // the phone's own voice has just stopped: its tail is not the answer
        deafFrames = config.echoTailMs / config.endpointer.frameMs
        listen = Listen.CONFIRM
        _state.update { it.copy(confirmListening = true) }
        if (micJob == null) {
            confirmOpenedMic = true
            onMicActive(true)
            micJob = scope.launch {
                try {
                    capture.frames().collect { onAudioFrame(it) }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    log("microfono (conferma): ${e.message}")
                    confirmAnswer?.complete(null)
                }
            }
        }
        return try { d.await() } finally {
            confirmAnswer = null
            confirmPcm = null
            if (listen == Listen.CONFIRM) listen = Listen.PAUSED
            _state.update { it.copy(confirmListening = false) }
        }
    }

    private fun onConfirmFrame(frame: ShortArray, speech: Boolean, cue: Boolean) {
        val d = confirmAnswer ?: return
        val voiced = if (deafFrames > 0) { deafFrames--; false } else speech && !cue
        if (voiced) speakerGate?.frameIsUser(true, true)     // counts owner / other frames of this answer
        confirmPcm?.add(frame)
        when (endpointer.onFrame(voiced)) {
            // the pre-roll (this frame included) is where the answer began
            EndpointEvent.SPEECH_START -> confirmPcm = preRoll.toMutableList()
            EndpointEvent.SPEECH_END, EndpointEvent.MAX_LENGTH -> {
                val verdict = speakerGate?.turnVerdict() ?: SpeakerVerdict.UNKNOWN
                confirmVerdict = verdict
                if (verdict == SpeakerVerdict.OTHER) {
                    // somebody else's voice (a TV, a passenger) does not confirm anything: the buttons decide
                    log("conferma a voce: voce di altri, ignorata")
                    d.complete(null)
                    return
                }
                val parts = confirmPcm.orEmpty()
                val joined = ShortArray(parts.sumOf { it.size })
                var o = 0
                for (f in parts) { f.copyInto(joined, o); o += f.size }
                d.complete(joined.takeIf { it.isNotEmpty() })
            }
            EndpointEvent.NO_SPEECH_TIMEOUT -> d.complete(null)
            EndpointEvent.NONE -> Unit
        }
    }

    /** The card is answered (voice, tap, or the turn ended): the microphone goes back to how it was. */
    private fun endConfirmListening() {
        confirmAnswer?.complete(null)
        if (listen == Listen.CONFIRM) listen = Listen.PAUSED
        if (confirmOpenedMic) {
            confirmOpenedMic = false
            micJob?.cancel()
            micJob = null
            onMicActive(false)
            listen = Listen.OFF
        }
        _state.update { it.copy(confirmListening = false, inputLevel = 0f) }
    }

    private suspend fun runAction(t: Turn, action: DeviceAction) {
        val before = listen
        // La scheda compare solo se il Device Agent chiede davvero conferma, DOPO
        // la preparazione (contatto risolto, permessi): un errore di preparazione
        // (permesso mancante, nome ambiguo) torna subito al server senza scheda.
        var asked = false
        val prompt = object : ConfirmationPrompt {
            override suspend fun confirm(action: DeviceAction): Boolean = review(action) != null

            override suspend fun review(action: DeviceAction): JsonObject? {
                asked = true
                listen = if (micJob != null) Listen.PAUSED else Listen.OFF
                _state.update { it.copy(phase = VoicePhase.CONFIRMING, pendingAction = action) }
                val d = CompletableDeferred<Boolean>()
                confirmation = d
                val byVoice = if (confirmsByVoice(t.voice)) scope.launch { confirmByVoice(d) } else null
                val ok = try { d.await() } finally {
                    confirmation = null
                    byVoice?.cancel()
                    endConfirmListening()
                }
                // Gli argomenti eventualmente corretti con editPendingAction.
                return if (ok) (_state.value.pendingAction?.args ?: action.args) else null
            }
        }
        val r: DeviceToolResult = agent?.execute(action, prompt) ?: DeviceToolResult.fail("nessun device agent")
        val executed = ExecutedAction(action, r.ok, r.error ?: r.result?.toString())
        t.actions += executed
        if (asked) {
            listen = if (before == Listen.OFF || micJob == null) Listen.OFF else watchOrPause()
            _state.update { it.copy(phase = if (t.finished) it.phase else VoicePhase.THINKING, pendingAction = null) }
        }
        _state.update { it.copy(actionsDone = it.actionsDone + if (r.ok) 1 else 0, lastAction = executed) }
        if (!t.finished) transport?.send(ClientMessage.ActionResult(action.id, r.ok, r.result, r.error))
    }

    private suspend fun onDone(t: Turn, d: ServerMessage.Done) {
        if (d.empty) {
            finishTurn(t, d.timings)
            _state.update { it.copy(transcript = "", status = "Non ho sentito, ripeti?") }
            if (micJob != null) beginListening(config.followupMs, followup = true) else _state.update { it.copy(phase = VoicePhase.IDLE) }
            return
        }
        // the exchange is stored on the server: the chat app can continue it
        if (!d.cancelled) d.conversationId?.takeIf { it.isNotBlank() }?.let { cid ->
            val mid = d.messageId?.takeIf { it.isNotBlank() }
            _state.update {
                if (it.conversationId != cid) it.copy(conversationId = cid, firstMessageId = mid, lastMessageId = mid)
                else it.copy(firstMessageId = it.firstMessageId ?: mid, lastMessageId = mid ?: it.lastMessageId)
            }
        }
        t.messageId = d.messageId?.takeIf { it.isNotBlank() }
        finishTurn(t, d.timings, cancelled = d.cancelled)
        ToolLog.server(d.timings, if (t.voice) "voce" else "testo")
        if (d.cancelled) return
        // La riproduzione può durare ancora secondi dopo `done`: si riapre il
        // microfono per il seguito solo quando ERI ha finito di parlare.
        if (t.hadAudio) {
            t.draining = true
            try {
                playback.drain()
            } finally {
                t.draining = false
            }
        }
        if (turn !== t || closed) return // nel frattempo un barge-in ha aperto un altro turno
        afterTurn(d.expectFollowup, t.voice)
    }

    /**
     * Dopo la risposta: si torna in ascolto se la conversazione era a voce (o
     * il microfono era già aperto); dopo una domanda scritta no — chi scrive
     * non vuole il microfono che si apre da solo. In text mode never.
     */
    private fun afterTurn(expectFollowup: Boolean, wasVoice: Boolean) {
        val canListen = config.continuous && capture != null && _state.value.micAvailable && !_state.value.textMode
        if (canListen && (micJob != null || wasVoice)) {
            beginListening(if (expectFollowup) config.followupQuestionMs else config.followupMs, followup = true)
        } else {
            stopMic(VoicePhase.IDLE)
        }
    }

    private fun finishTurn(t: Turn, timings: Timings?, cancelled: Boolean = false, error: String? = null) {
        if (t.finished) return
        t.finished = true
        val exchange = VoiceExchange(t.id, t.userText, t.answer.toString(), cancelled, error)
            .takeIf { it.userText.isNotBlank() || it.answer.isNotBlank() }
        // ONE update: the pill never shows the turn both live and in the history
        _state.update {
            it.copy(
                turnActive = if (turn === t) false else it.turnActive,
                history = if (exchange == null) it.history else (it.history + exchange).takeLast(MAX_HISTORY),
            )
        }
        val lat = latencyOf(t, timings)
        if (!cancelled) _state.update { it.copy(latency = lat) }
        if (!cancelled && timings != null) {
            val tier = Tier.ofServer(timings)
            _state.update {
                it.copy(
                    tier = tier.level, offline = it.offline && timings.tier in setOf(0, 1),
                    onDevice = it.onDevice || tier == Tier.RULES || tier == Tier.LOCAL_MODEL,
                )
            }
        }
        if (lat.audioEndToFirstAudioMs != null) {
            log("MISURA turno=${t.id} audio_end→transcript=${lat.audioEndToTranscriptMs} audio_end→1°testo=${lat.audioEndToFirstTextMs} " +
                "audio_end→1°audio=${lat.audioEndToFirstAudioMs} fine_parlato→1°audio=${lat.speechEndToFirstAudioMs} " +
                "server_stt=${timings?.stt} server_1°token=${timings?.llmFirstToken} server_tts=${timings?.ttsFirstAudio} server_total=${timings?.total}")
        }
        _events.tryEmit(
            VoiceEvent.TurnCompleted(t.id, t.userText, t.answer.toString(), timings, lat, t.actions.toList(), cancelled, error, t.image, t.messageId),
        )
    }

    private fun latencyOf(t: Turn, timings: Timings?): VoiceLatency {
        val end = t.audioEndAt
        fun since(x: Long?) = if (end != null && x != null) x - end else null
        return VoiceLatency(
            turnId = t.id,
            audioEndToTranscriptMs = since(t.transcriptAt),
            audioEndToFirstTextMs = since(t.firstTextAt),
            audioEndToFirstAudioMs = since(t.firstAudioAt),
            speechEndToFirstAudioMs = t.lastSpeechAt?.let { s -> t.firstAudioAt?.let { it - s } },
            server = timings,
        )
    }

    private fun post(block: suspend () -> Unit) {
        scope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log("errore nella sessione voce: ${e.message}")
                _state.update { it.copy(error = e.message ?: e::class.simpleName) }
            }
        }
    }
}

/** How long a call waits for the server's `ready` before it stops waiting for a greeting and just listens. */
private const val GREET_READY_WAIT_MS = 4_000L

/** Longest pre-roll kept while a cue plays (a cue is a second or two). */
private const val MAX_HELD_PRE_ROLL_MS = 6_000

/** What [BargeInGate] sees as "the speaker is playing" while a cue plays (any level above its quiet threshold). */
private const val CUE_OUT_LEVEL = 1f

/** SPEC §82: spoken answers to «Confermi?» it could not read before the buttons are left to decide. */
private const val MAX_UNCLEAR_CONFIRM = 2

/** The pill's line while a request waits for the connection to come back. */
const val RECONNECTING_STATUS = "Mi ricollego a ERI…"

/** SPEC §217: the pill's line while the server restarts: calm, the conversation is kept. */
const val RESTARTING_STATUS = "Il server si riavvia, mi ricollego…"

/** P4: riga di stato quando il server non c'è. */
const val OFFLINE_STATUS = "Sei offline: scrivi la richiesta, rispondo dal telefono"

/** Orologio monotono in ms, indipendente dalla piattaforma. */
fun monotonicMs(): () -> Long {
    val origin = TimeSource.Monotonic.markNow()
    return { origin.elapsedNow().inWholeMilliseconds }
}
