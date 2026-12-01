// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the voice screen binds to: the session's [voice] state plus what only the screen knows. */
data class VoiceChatState(
    val voice: VoiceState = VoiceState(),
    /** The person muted the microphone. */
    val muted: Boolean = false,
    /** The system took the audio (a call): nothing is heard or said until it gives it back. */
    val interrupted: Boolean = false,
) {
    /** The orb's mode, a function of the phase (and idle while the system holds the audio). */
    val orb: VoiceOrbMode get() = if (interrupted) VoiceOrbMode.IDLE else voice.phase.orb()

    /** 0..1: the microphone's volume, for `rememberVoiceVisuals(inputLevel, …)`. */
    val inputLevel: Float get() = voice.inputLevel
}

/**
 * A hands-free spoken conversation, platform-free: the part of Android's
 * `ChatVoiceChat` that has nothing to do with Android, over the same
 * [AssistVoiceSession] (VAD turn-taking on `/v1/assist/ws`, STT → ERI → TTS,
 * barge-in). The platform brings the [VoiceAudioKit]. Not started until [start];
 * [end] closes everything and the object is not reused.
 *
 * The orb: `mode = state.value.orb`, input level `{ state.value.inputLevel }`,
 * output level `::outputLevel`.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class VoiceChatSession(
    private val connect: suspend (ClientMessage.Hello) -> AssistTransport,
    private val hello: ClientMessage.Hello,
    private val kit: VoiceAudioKit,
    private val config: VoiceConfig = VoiceConfig(firstListenMs = 10_000, followupMs = 12_000, followupQuestionMs = 15_000),
    private val contextProvider: (() -> ClientMessage.Context?)? = null,
    private val turnOptions: (() -> TurnOptions)? = null,
    private val log: (String) -> Unit = {},
    /** One thread (the session's state, frames and messages need no lock); tests pass theirs. */
    private val dispatcher: CoroutineDispatcher = Dispatchers.Default.limitedParallelism(1),
) {
    private val _state = MutableStateFlow(VoiceChatState())
    val state: StateFlow<VoiceChatState> = _state.asStateFlow()

    private var scope: CoroutineScope? = null
    private var session: AssistVoiceSession? = null

    /** Turns and approvals of the conversation (null until [start]). */
    val events: SharedFlow<VoiceEvent>? get() = session?.events

    val active: Boolean get() = session != null

    /** What ERI is saying right now, 0..1. */
    fun outputLevel(): Float = kit.playback.level()

    fun inputLevel(): Float = _state.value.inputLevel

    fun start() {
        if (active) return
        val s = CoroutineScope(SupervisorJob() + dispatcher)
        val sess = AssistVoiceSession(
            scope = s,
            connect = connect,
            hello = hello,
            capture = kit.capture,
            vad = kit.vad,
            playback = kit.playback,
            config = config,
            log = log,
            contextProvider = contextProvider,
            turnOptions = turnOptions,
        )
        scope = s
        session = sess
        s.launch { sess.state.collect { v -> _state.update { it.copy(voice = v) } } }
        s.launch { kit.system.collect { onSystem(it) } }
        micPermissionChanged()
        sess.start(listenNow = true)
    }

    private fun onSystem(e: AudioSystemEvent) {
        val sess = session ?: return
        when (e) {
            AudioSystemEvent.Interrupted -> {
                log("audio: interrotto dal sistema")
                _state.update { it.copy(interrupted = true) }
                sess.interrupt()
                sess.setMicAvailable(false)
            }
            is AudioSystemEvent.Resumed -> {
                _state.update { it.copy(interrupted = false) }
                // the microphone stays closed: the person taps to talk again (a call just ended)
                sess.setMicAvailable(!_state.value.muted && kit.canRecord())
            }
            AudioSystemEvent.RouteLost -> {
                // headphones out: do not suddenly speak out loud
                log("audio: uscita persa, tolgo la voce")
                sess.interrupt()
            }
        }
    }

    /** The permission dialog came back (or was changed in Settings): re-reads it. */
    fun micPermissionChanged() {
        val st = _state.value
        session?.setMicAvailable(!st.muted && !st.interrupted && kit.canRecord())
    }

    /** Mute / unmute the microphone; unmuting with nothing going on listens again. */
    fun toggleMute() {
        val sess = session ?: return
        val muted = !_state.value.muted
        _state.update { it.copy(muted = muted) }
        sess.setMicAvailable(!muted && !_state.value.interrupted && kit.canRecord())
        if (!muted && _state.value.voice.phase in setOf(VoicePhase.IDLE, VoicePhase.ERROR)) sess.toggleMic()
    }

    /** The main button: listen again / close the sentence / interrupt ERI, by phase. */
    fun tapMic() {
        if (_state.value.muted) return toggleMute()
        session?.toggleMic()
    }

    /** Stop ERI's answer and keep the conversation going. */
    fun stopAnswer() {
        val p = _state.value.voice.phase
        if (p == VoicePhase.THINKING || p == VoicePhase.SPEAKING) session?.toggleMic()
    }

    /** End the conversation (button, screen left): microphone, voice, socket, audio engine. */
    fun end() {
        val s = scope ?: return
        val sess = session
        scope = null; session = null
        _state.value = VoiceChatState()
        if (sess != null) {
            sess.close { kit.release(); s.cancel() }
        } else {
            kit.release(); s.cancel()
        }
    }
}
