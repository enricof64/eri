// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.voice

import android.content.Context
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import android.util.Log
import io.github.enricof64.eri.assist.voice.CommunicationRoute
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.MicCapture
import io.github.enricof64.eri.assist.voice.TrackPlayback
import io.github.enricof64.eri.assist.voice.WavFileCapture
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.chat.BuildConfig
import io.github.enricof64.eri.chat.ChatContainer
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import io.github.enricof64.eri.shared.assist.voice.DictationState
import io.github.enricof64.eri.shared.assist.voice.ServerLiveDictation
import io.github.enricof64.eri.shared.assist.voice.VoiceConfig
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.map
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.flow.merge
import kotlinx.coroutines.launch
import java.io.File
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

private const val TAG = "ChatVoice"

/**
 * TEST HOOK (debug builds only), the same as Second Brain's: a WAV in the app's
 * external files dir replaces the microphone, played in real time. The headless
 * emulator has no microphone. `adb push q.wav /sdcard/Android/data/<app id>/files/voice-test.wav`.
 */
internal fun testWav(context: Context): File? = if (BuildConfig.DEBUG) {
    context.getExternalFilesDir(null)?.let { File(it, "voice-test.wav") }?.takeIf { it.isFile }
} else null

/** The microphone, or (debug) the WAV hook — a fresh reading of it every time the mic opens. */
private fun chatCapture(context: Context, source: Int): AudioCapture {
    val wav = testWav(context)
    if (wav != null) {
        Log.i(TAG, "TEST HOOK: microphone replaced by ${wav.path}")
        return object : AudioCapture {
            override fun frames() = WavFileCapture(wav).frames()
        }
    }
    return MicCapture(context, source)
}

fun Context.canRecord(): Boolean = testWav(this) != null || hasMicPermission()

/**
 * Dictation into a composer with OUR speech-to-text ([ChatTranscriber]): the
 * server's when reachable, Second Brain's on-device offline. One per composer.
 * [onText] runs on the main thread.
 *
 * SPEC §91: online, the audio also streams to `/v1/app/transcribe/ws` while
 * the person speaks; [state]`.partial` is the tentative text and the
 * socket's final replaces it. Offline (or a server without the socket) the
 * dictation works as before, text at the end.
 */
class ChatDictation(context: Context, app: ChatContainer, onText: (String) -> Unit) {
    private val appContext = context.applicationContext
    private val main = Handler(Looper.getMainLooper())

    @OptIn(ExperimentalCoroutinesApi::class)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))

    private val lang = { Locale.getDefault().language.takeIf { it.length == 2 } }

    private val transcriber = ChatTranscriber(
        online = { app.reachability.online() },
        server = { wav, lang -> app.repository.transcribe().transcribe(wav, lang) },
        local = { pcm, lang -> app.localBrain.transcribe(pcm, lang) },
        lang = lang,
        onServerUnreachable = { app.reachability.markServerFailure() },
    )

    /**
     * The composer's view of the session, written ONLY on the main thread: the
     * final text and the end of the partial land in the same frame (see onText).
     */
    private val ui = MutableStateFlow(DictationState())

    private val session = DictationSession(
        scope = scope,
        // VOICE_RECOGNITION: no echo canceller needed (nothing plays), the cleanest signal for the STT
        capture = chatCapture(appContext, MediaRecorder.AudioSource.VOICE_RECOGNITION),
        vad = LazySileroVad(appContext),
        transcribe = transcriber::transcribe,
        // the partial goes in the same main-thread step as the final: never both, never neither
        onText = { t -> main.post { ui.value = ui.value.copy(partial = ""); onText(t) } },
        log = { Log.i(TAG, it) },
        live = ServerLiveDictation.opener(scope) {
            if (!app.reachability.online()) null
            else try {
                app.repository.transcribe().openLive(lang())
            } catch (e: BrainApiException) {
                // an older server without the socket, or no network: the dictation goes on without partials
                Log.i(TAG, "live dictation off: ${e.code}")
                null
            }
        },
    )

    init {
        scope.launch { session.state.collect { s -> main.post { ui.value = s } } }
    }

    val state: StateFlow<DictationState> = ui.asStateFlow()

    fun toggle() = session.toggle()
    fun clearError() = session.clearError()

    fun close() {
        session.cancel()
        scope.launch { scope.cancel() }
    }
}

/**
 * A hands-free spoken conversation INSIDE the open chat, like the Assist pill:
 * the same [AssistVoiceSession] (VAD turn-taking over `/v1/assist/ws`, STT →
 * ERI → TTS, barge-in with [io.github.enricof64.eri.shared.assist.voice.BargeInGate],
 * echo handled with the communication mode) and the same Android audio
 * (jitter buffer and presented-frame wait in [TrackPlayback]). Its turns go to
 * this conversation with its model (`audio_end.conversation_id/model`) and are
 * shown as normal messages ([VoiceChatBridge]).
 */
class ChatVoiceChat(context: Context, private val app: ChatContainer, private val conversation: ConversationViewModel) : io.github.enricof64.eri.chat.ui.VoiceChatSession {
    private val appContext = context.applicationContext

    private val _state = MutableStateFlow<VoiceChatUiState?>(null)
    /** null = no voice chat. */
    override val state: StateFlow<VoiceChatUiState?> = _state.asStateFlow()

    private var scope: CoroutineScope? = null
    private var session: AssistVoiceSession? = null
    private var route: CommunicationRoute? = null
    private var playback: TrackPlayback? = null
    private var runner: Job? = null

    /** What ERI is saying right now, 0..1 (the bar's meter). */
    override fun outputLevel(): Float = playback?.level() ?: 0f

    val active: Boolean get() = _state.value != null

    /** Starts on [uiScope] (the screen's): the conversation first, then the socket and the microphone. */
    @OptIn(ExperimentalCoroutinesApi::class)
    override fun start(uiScope: CoroutineScope, onError: (String) -> Unit) {
        if (active) return
        _state.value = VoiceChatUiState()
        // an answered urgent call hangs up when this voice chat ends (from the system's call UI or a headset too)
        io.github.enricof64.eri.chat.urgentcall.UrgentCallManager.voiceEnder = { end() }
        runner = uiScope.launch {
            // SPEC §713.8: a temporary chat has no conversation to create: its voice takes up the chat's own session, and only once the
            // server has said `ephemeral: true` on the voice socket too (an older one would store what is said)
            val tempSession = if (conversation.isTemporaryChat) try {
                conversation.voiceTemporarySession()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "temporary voice chat: no session")
                _state.value = null
                onError(e.message ?: e::class.simpleName.orEmpty())
                return@launch
            } else null
            val cid = if (tempSession != null) null else try {
                conversation.voiceChatConversation()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "voice chat: no conversation: ${e.message}")
                _state.value = null
                onError(e.message ?: e::class.simpleName.orEmpty())
                return@launch
            }
            val s = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))
            val prefs = appContext.getSharedPreferences("voice_route", Context.MODE_PRIVATE)
            val r = CommunicationRoute(appContext, preferEarpiece = prefs.getBoolean("earpiece", false), takeFocus = true)
            val usingWav = testWav(appContext) != null
            val out = TrackPlayback()
            val sess = AssistVoiceSession(
                scope = s,
                connect = { hello ->
                    if (tempSession != null) io.github.enricof64.eri.chat.voice.connectTemporaryVoice(hello, { h -> app.repository.assistSocket().connect(h) })
                    else app.repository.assistSocket().connect(hello)
                },
                hello = ClientMessage.Hello(
                    deviceId = app.deviceId,
                    appVersion = BuildConfig.VERSION_NAME,
                    lang = Locale.getDefault().language.ifBlank { "it" },
                    mode = AssistMode.APP,
                    tts = true,
                    client = ConversationViewModel.CHAT_CLIENT,
                    conversationId = cid,
                ).let { h -> if (tempSession != null) io.github.enricof64.eri.chat.voice.temporaryVoiceHello(h, tempSession) else h },
                capture = chatCapture(appContext, MediaRecorder.AudioSource.VOICE_COMMUNICATION),
                vad = LazySileroVad(appContext),
                playback = out,
                // a chat has time: wait longer for the next sentence than the pill does
                config = VoiceConfig(firstListenMs = 10_000, followupMs = 12_000, followupQuestionMs = 15_000),
                onMicActive = { on -> if (!usingWav) { if (on) r.enter() else r.exit() } },
                log = { Log.i(TAG, it) },
                contextProvider = {
                    ClientMessage.Context(
                        localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
                        timezone = ZoneId.systemDefault().id,
                    )
                },
                turnOptions = conversation::voiceTurnOptions,
            )
            scope = s; session = sess; route = r; playback = out
            if (!appContext.canRecord()) sess.setMicAvailable(false)
            val bridge = VoiceChatBridge(conversation.voiceSink)
            launch {
                r.state.collect { rs -> _state.value = _state.value?.copy(routeToggle = rs.toggleAvailable, earpiece = rs.earpiece) }
            }
            launch {
                sess.state.collect { v -> _state.value = _state.value?.copy(voice = v, starting = false) }
            }
            launch {
                merge(sess.state.map { Either.State(it) }, sess.events.map { Either.Event(it) }).collect { x ->
                    when (x) {
                        is Either.State -> bridge.onState(x.s)
                        is Either.Event -> {
                            bridge.onEvent(x.e)
                            if (x.e is VoiceEvent.ApprovalRequested) conversation.voiceApproval(x.e.approval)
                        }
                    }
                }
            }
            sess.start(listenNow = true)
        }
    }

    private sealed interface Either {
        class State(val s: VoiceState) : Either
        class Event(val e: VoiceEvent) : Either
    }

    /** Mute / unmute the microphone; unmuting with nothing going on listens again. */
    override fun toggleMute() {
        val st = _state.value ?: return
        val sess = session ?: return
        val muted = !st.muted
        _state.value = st.copy(muted = muted)
        sess.setMicAvailable(!muted && appContext.canRecord())
        // unmuted while ERI speaks: the microphone opens again after her answer, without cutting it
        if (!muted && st.voice.phase in setOf(VoicePhase.IDLE, VoicePhase.ERROR)) sess.toggleMic()
    }

    /** The voice bar's main button: listen again / close the sentence / interrupt ERI, by phase. */
    override fun tapMic() {
        val st = _state.value ?: return
        if (st.muted) return toggleMute()
        session?.toggleMic()
    }

    /** Loudspeaker <-> earpiece; the choice is remembered for the next voice chat. */
    override fun toggleSpeaker() {
        val r = route ?: return
        val on = !r.state.value.earpiece
        r.setEarpiece(on)
        appContext.getSharedPreferences("voice_route", Context.MODE_PRIVATE).edit().putBoolean("earpiece", on).apply()
    }

    /** Stop ERI's answer (and keep the conversation going). */
    override fun stopAnswer() {
        val p = _state.value?.voice?.phase ?: return
        if (p == VoicePhase.THINKING || p == VoicePhase.SPEAKING) session?.toggleMic()
    }

    /** End the voice chat (button, screen left, other chat). */
    override fun end() {
        if (!active) return
        io.github.enricof64.eri.chat.urgentcall.UrgentCallManager.onVoiceEnded(appContext)
        _state.value = null
        runner?.cancel()
        runner = null
        val s = scope
        val sess = session
        val r = route
        scope = null; session = null; route = null; playback = null
        r?.exit()
        if (sess != null && s != null) sess.close { s.cancel() } else s?.cancel()
        // started from another app's «call the assistant»: hanging up goes back there, not to a chat page nobody asked for
        VoiceDoor.shared.ended()
    }
}
