package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.chatui.ChatVoiceHook
import io.github.enricof64.eri.shared.assist.voice.VoiceChatSession
import kotlinx.coroutines.flow.StateFlow

/** A [ChatVoiceHook] the app can show: the open voice conversation (null = none), why it could not open, and how to end it. */
interface ChatVoiceHost : ChatVoiceHook {
    val session: StateFlow<VoiceChatSession?>

    /** The microphone permission was refused: the screen says where to allow it. */
    val denied: StateFlow<Boolean>

    fun end()
    fun dismissDenied()
}

/** DEBUG SEAM (the fixture has no audio): shows the microphone button; tapping it shows the «allow the microphone» notice. */
class FixtureVoiceHost : ChatVoiceHost {
    private val _denied = kotlinx.coroutines.flow.MutableStateFlow(false)
    override val session: StateFlow<VoiceChatSession?> = kotlinx.coroutines.flow.MutableStateFlow(null)
    override val denied: StateFlow<Boolean> = _denied
    override fun start(conversationId: String?) { _denied.value = true }
    override fun end() = Unit
    override fun dismissDenied() { _denied.value = false }
}
