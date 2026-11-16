package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.assist.voice.IosVoiceAudio
import io.github.enricof64.eri.shared.assist.voice.VoiceChatSession
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * The microphone button of ERI Chat on iOS: asks for the microphone once, then opens a hands-free [VoiceChatSession] on the
 * open conversation (null = a new chat, which the server creates and names). The audio is `IosVoiceAudio` (AVAudioEngine,
 * voice processing, energy VAD); the protocol is the same `hello` as the typed chat (`client = "chat"`), with the voice on.
 */
class IosChatVoice(
    private val connect: suspend (ClientMessage.Hello) -> AssistTransport,
    private val hello: () -> ClientMessage.Hello,
    private val onEnded: () -> Unit = {},
    private val audio: IosVoiceAudio = IosVoiceAudio(),
) : ChatVoiceHost {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val _session = MutableStateFlow<VoiceChatSession?>(null)
    private val _denied = MutableStateFlow(false)
    override val session: StateFlow<VoiceChatSession?> = _session.asStateFlow()
    override val denied: StateFlow<Boolean> = _denied.asStateFlow()

    override fun start(conversationId: String?) {
        if (_session.value != null) return
        scope.launch {
            if (!audio.permission.request()) { _denied.value = true; return@launch }
            if (_session.value != null) return@launch
            val h = hello().copy(client = "chat", conversationId = conversationId, tts = true)
            val s = VoiceChatSession(connect, h, audio.kit())
            _session.value = s
            s.start()
        }
    }

    override fun end() {
        val s = _session.value ?: return
        _session.value = null
        s.end()
        onEnded()
    }

    override fun dismissDenied() { _denied.value = false }
}
