// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.assistantcall

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.assist.voice.CommunicationRoute
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.MicCapture
import io.github.enricof64.eri.assist.voice.TrackPlayback
import io.github.enricof64.eri.phone.BuildConfig
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.VoiceConfig
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.assist.lowdata.AndroidOpusCodecs
import io.github.enricof64.eri.assist.lowdata.LinkProbe
import io.github.enricof64.eri.phone.data.PhoneDeviceId
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.lowdata.LowDataTransport
import io.github.enricof64.eri.shared.net.lowdata.VoiceProfilePolicy
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * A hands-free VOICE call with the assistant, run inside ERI Phone: the same [AssistVoiceSession] ERI Chat's voice
 * mode and the Assist pill use (VAD turn-taking over the assistant socket, STT -> assistant -> TTS, barge-in), on the
 * same Android audio (communication mode, jitter-buffered playback). The turns go to the person's daily assistant
 * conversation (no `client` in the hello, like the pill), so they show up in the assistant's history.
 *
 * Lives as long as the call screen: [end] (hang up, screen left) closes the socket and gives the audio back.
 */
class AssistantCall(
    private val context: Context,
    private val app: PhoneContainer,
    /** True when Telecom owns the audio (the call started from the car): see [CommunicationRoute]. */
    private val telecomManaged: Boolean = false,
    /** SPEC 1006: the assistant's incoming call this session answers (`ac_…`); sent once, in the first `hello`. Null for a call the person started. */
    private val callId: String? = null,
) {
    private val appContext = context.applicationContext

    data class UiState(val voice: VoiceState = VoiceState(), val muted: Boolean = false, val earpiece: Boolean = false, val routeToggle: Boolean = false)

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()

    private var scope: CoroutineScope? = null
    private var session: AssistVoiceSession? = null
    private var route: CommunicationRoute? = null
    private var playback: TrackPlayback? = null

    val active: Boolean get() = session != null

    /** What the assistant is saying right now, 0..1 (drives the level of the screen if wanted). */
    fun outputLevel(): Float = playback?.level() ?: 0f

    @OptIn(ExperimentalCoroutinesApi::class)
    fun start() {
        if (active) return
        val s = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))
        val prefs = appContext.getSharedPreferences("assistant_call", Context.MODE_PRIVATE)
        val r = CommunicationRoute(appContext, preferEarpiece = prefs.getBoolean("earpiece", false), takeFocus = true, telecomManaged = telecomManaged)
        val out = TrackPlayback()
        val sess = AssistVoiceSession(
            scope = s,
            connect = { hello -> connectSocket(hello) },
            hello = ClientMessage.Hello(
                deviceId = deviceId(),
                appVersion = BuildConfig.VERSION_NAME,
                lang = Locale.getDefault().language.ifBlank { "it" },
                mode = AssistMode.APP,
                tts = true,
            ),
            capture = MicCapture(appContext),
            vad = LazySileroVad(appContext),
            playback = out,
            // a call has time: wait longer for the next sentence than the pill does
            config = VoiceConfig(firstListenMs = 10_000, followupMs = 12_000, followupQuestionMs = 15_000),
            onMicActive = { on -> if (on) r.enter() else r.exit() },
            log = { Log.i(TAG, it) },
            contextProvider = {
                ClientMessage.Context(
                    localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
                    timezone = ZoneId.systemDefault().id,
                )
            },
        )
        scope = s; session = sess; route = r; playback = out
        s.launch { r.state.collect { rs -> _state.value = _state.value.copy(routeToggle = rs.toggleAvailable, earpiece = rs.earpiece) } }
        s.launch { sess.state.collect { v -> _state.value = _state.value.copy(voice = v) } }
        // the line is open: the server says hello (the person's greeting setting), then the call listens
        sess.startCall(hour = java.time.LocalTime.now().hour)
    }

    /** Mute / unmute the microphone; unmuting while nothing goes on listens again. */
    fun toggleMute() {
        val st = _state.value
        val sess = session ?: return
        val muted = !st.muted
        _state.value = st.copy(muted = muted)
        sess.setMicAvailable(!muted)
        if (!muted && st.voice.phase in setOf(VoicePhase.IDLE, VoicePhase.ERROR)) sess.toggleMic()
    }

    /** Mute state asked from outside (the car's or the headset's mute button, through Telecom). */
    fun setMuted(muted: Boolean) { if (muted != _state.value.muted) toggleMute() }

    /** Loudspeaker <-> earpiece; remembered for the next call. */
    fun toggleSpeaker() {
        val r = route ?: return
        val on = !r.state.value.earpiece
        r.setEarpiece(on)
        appContext.getSharedPreferences("assistant_call", Context.MODE_PRIVATE).edit().putBoolean("earpiece", on).apply()
    }

    /** Hang up: socket closed, audio mode and focus given back. */
    fun end() {
        val s = scope
        val sess = session
        val r = route
        scope = null; session = null; route = null; playback = null
        _state.value = UiState()
        r?.exit()
        if (sess != null && s != null) sess.close { s.cancel() } else s?.cancel()
    }

    private fun deviceId(): String = PhoneDeviceId.get(appContext)

    private val codecs by lazy { AndroidOpusCodecs(appContext) }
    @Volatile private var firstHello = true

    /**
     * Opens the assistant socket. `hello.call_id` goes only in the first hello (a reconnect resumes by `session_id`: the ring is over by then).
     * `hello.profile: "low"` is asked on a cellular, metered or roaming link (or always, if the person chose so) and only when this phone's Opus
     * codecs work; the socket is then wrapped so the voice session above keeps seeing PCM. If the server answers `standard` the wrapper
     * stays out of the way (SPEC 1004.4).
     */
    private suspend fun connectSocket(hello: ClientMessage.Hello): AssistTransport {
        val profile = VoiceProfilePolicy.choose(app.assistantCalls.dataSaver.value, LinkProbe.read(appContext), codecs.available())
        val low = profile == VoiceProfilePolicy.LOW
        val id = if (firstHello) callId else null
        firstHello = false
        Log.i(TAG, "hello: profile=$profile call=${id != null}")
        val conn = app.repository.assistSocket().connect(hello.copy(profile = if (low) VoiceProfilePolicy.LOW else null, callId = id))
        return if (low) LowDataTransport(conn, codecs) { Log.i(TAG, it) } else conn
    }

    private companion object {
        const val TAG = "AssistantCall"
    }
}
