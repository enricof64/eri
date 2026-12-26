// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.chatui.ChatVoiceHook
import io.github.enricof64.eri.shared.assist.voice.VoiceChatSession
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

/** A [ChatVoiceHook] the app can show: the open voice conversation (null = none), why it could not open, and how to end it. */
interface ChatVoiceHost : ChatVoiceHook {
    val session: StateFlow<VoiceChatSession?>

    /** The microphone permission was refused: the screen says where to allow it. */
    val denied: StateFlow<Boolean>

    /** The loudspeaker/earpiece choice (Android's `CommunicationRoute`); null = the host has none, the button is hidden. */
    val route: io.github.enricof64.eri.shared.assist.voice.VoiceRouteControl? get() = null

    override fun end()
    fun dismissDenied()
}

/** DEBUG SEAM (the fixture has no audio): shows the microphone button; tapping it shows the «allow the microphone» notice. */
class FixtureVoiceHost(
    /** `-eriDevVoice`: [start] with the open chat also plays one scripted spoken turn (heard, answered) and one approval, as the server would send them. */
    private val scripted: Boolean = false,
) : ChatVoiceHost {
    private val _denied = kotlinx.coroutines.flow.MutableStateFlow(false)
    override val session: StateFlow<VoiceChatSession?> = kotlinx.coroutines.flow.MutableStateFlow(null)
    override val denied: StateFlow<Boolean> = _denied
    override fun start(conversationId: String?) { _denied.value = true }

    override fun start(
        conversationId: String?,
        turnOptions: (() -> io.github.enricof64.eri.shared.assist.voice.TurnOptions)?,
        onVoice: (
            kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceState>,
            kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceEvent>?,
        ) -> Unit,
    ) {
        if (!scripted) return start(conversationId)
        val state = kotlinx.coroutines.flow.MutableStateFlow(io.github.enricof64.eri.shared.assist.voice.VoiceState(turnId = "fx-v1"))
        val events = kotlinx.coroutines.flow.MutableSharedFlow<io.github.enricof64.eri.shared.assist.voice.VoiceEvent>(extraBufferCapacity = 8)
        onVoice(state, events)
        kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.Default).launch {
            kotlinx.coroutines.delay(800)
            state.value = state.value.copy(phase = io.github.enricof64.eri.shared.assist.voice.VoicePhase.THINKING, transcript = "What is the weather tomorrow?")
            kotlinx.coroutines.delay(800)
            state.value = state.value.copy(phase = io.github.enricof64.eri.shared.assist.voice.VoicePhase.SPEAKING, answer = "Tomorrow it will be sunny, with a light wind from the west.")
            kotlinx.coroutines.delay(800)
            events.emit(io.github.enricof64.eri.shared.assist.voice.VoiceEvent.ApprovalRequested(
                io.github.enricof64.eri.chatui.FixtureChatBackend.FIXTURE_APPROVAL_SINGLE.copy(conversationId = null)))
        }
    }
    override fun end() = Unit
    override fun dismissDenied() { _denied.value = false }
}
