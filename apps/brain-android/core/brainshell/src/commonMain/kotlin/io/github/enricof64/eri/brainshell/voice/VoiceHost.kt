// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.voice

import io.github.enricof64.eri.chatui.ChatVoiceHook
import io.github.enricof64.eri.shared.assist.voice.MicPermission
import io.github.enricof64.eri.shared.assist.voice.VoiceAudioKit
import io.github.enricof64.eri.shared.assist.voice.VoiceChatSession
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

/** What the platform gives the voice: a fresh audio kit per conversation (a released one is dead) and the microphone permission. */
class VoicePlatform(val newKit: () -> VoiceAudioKit, val permission: MicPermission)

/** Why a voice conversation did not open. */
enum class VoiceProblem { MIC_DENIED }

/**
 * Starts and ends the hands-free voice conversation of ERI Brain on iOS: the long-press of the orb and the microphone button of the
 * chat both come here ([ChatVoiceHook]). One conversation at a time; [session] is non-null while it is open (the overlay shows then).
 * iOS has no side-key assistant, so this is the in-app equivalent of Android's Assist pill.
 */
class VoiceHost(
    private val platform: VoicePlatform,
    private val connect: suspend (ClientMessage.Hello) -> AssistTransport,
    private val hello: () -> ClientMessage.Hello,
    private val scope: CoroutineScope,
) : ChatVoiceHook {
    private val _session = MutableStateFlow<VoiceChatSession?>(null)
    val session: StateFlow<VoiceChatSession?> = _session.asStateFlow()
    private val _problem = MutableStateFlow<VoiceProblem?>(null)
    val problem: StateFlow<VoiceProblem?> = _problem.asStateFlow()

    override fun start(conversationId: String?) = start(conversationId, null) { _, _ -> }

    override fun start(
        conversationId: String?,
        turnOptions: (() -> io.github.enricof64.eri.shared.assist.voice.TurnOptions)?,
        onVoice: (
            kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceState>,
            kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceEvent>?,
        ) -> Unit,
    ) {
        if (_session.value != null) return
        _problem.value = null
        scope.launch {
            // the system dialog on first use; denied = say so instead of opening a mute orb
            if (!platform.permission.request()) { _problem.value = VoiceProblem.MIC_DENIED; return@launch }
            val h = hello().copy(tts = true, conversationId = conversationId)
            val s = VoiceChatSession(connect = connect, hello = h, kit = platform.newKit(), turnOptions = turnOptions)
            _session.value = s
            s.start()
            onVoice(s.state.map { it.voice }, s.events)
        }
    }

    /** SPEC §713.8: the voice of a temporary chat: its own session, and nothing starts unless the server confirms `ephemeral` on this socket too. */
    override fun startTemporary(
        sessionId: String,
        turnOptions: () -> io.github.enricof64.eri.shared.assist.voice.TurnOptions,
        onVoice: (
            kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceState>,
            kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceEvent>?,
        ) -> Unit,
    ) {
        if (_session.value != null) return
        _problem.value = null
        scope.launch {
            if (!platform.permission.request()) { _problem.value = VoiceProblem.MIC_DENIED; return@launch }
            val h = io.github.enricof64.eri.chat.voice.temporaryVoiceHello(hello(), sessionId)
            val gated: suspend (ClientMessage.Hello) -> AssistTransport = { hh -> io.github.enricof64.eri.chat.voice.connectTemporaryVoice(hh, connect) }
            val s = VoiceChatSession(connect = gated, hello = h, kit = platform.newKit(), turnOptions = turnOptions)
            _session.value = s
            s.start()
            onVoice(s.state.map { it.voice }, s.events)
        }
    }

    /** The close button, or leaving the screen: microphone, voice, socket and audio engine are released. */
    override fun end() {
        _session.value?.end()
        _session.value = null
    }

    fun problemShown() { _problem.value = null }
}
