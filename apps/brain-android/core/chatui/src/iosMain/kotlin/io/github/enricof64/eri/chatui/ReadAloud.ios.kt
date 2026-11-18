@file:OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)

package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.ObjCObjectVar
import kotlinx.cinterop.ObjCSignatureOverride
import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import platform.AVFAudio.AVAudioSession
import platform.AVFAudio.AVAudioSessionCategoryOptionInterruptSpokenAudioAndMixWithOthers
import platform.AVFAudio.AVAudioSessionCategoryPlayback
import platform.AVFAudio.AVAudioSessionModeSpokenAudio
import platform.AVFAudio.AVAudioSessionSetActiveOptionNotifyOthersOnDeactivation
import platform.AVFAudio.AVSpeechBoundary
import platform.AVFAudio.setActive
import platform.AVFAudio.AVSpeechSynthesisVoice
import platform.AVFAudio.AVSpeechSynthesizer
import platform.AVFAudio.AVSpeechSynthesizerDelegateProtocol
import platform.AVFAudio.AVSpeechUtterance
import platform.Foundation.NSError
import platform.NaturalLanguage.NLLanguageRecognizer
import platform.darwin.NSObject

@Composable
actual fun rememberReadAloud(): ReadAloud? = IosReadAloud

/**
 * `AVSpeechSynthesizer` with the spoken-content audio session (Apple's guidance): category `playback` + mode
 * `spokenAudio`, so it is heard with the silent switch on and other spoken audio (podcast, audiobook) pauses while
 * ERI reads and resumes after. The voice follows the language of the answer (`NLLanguageRecognizer`); when it
 * cannot tell, the system voice of the device is used. One shared instance: only one answer plays at a time.
 */
private object IosReadAloud : ReadAloud {
    // The delegate is a separate NSObject (Kotlin/Native cannot mix a Kotlin supertype and an Objective-C one); `delegate` is a weak
    // property on the synthesizer, so this field is what keeps it alive.
    private val delegate = object : NSObject(), AVSpeechSynthesizerDelegateProtocol {
        @ObjCSignatureOverride
        override fun speechSynthesizer(synthesizer: AVSpeechSynthesizer, didFinishSpeechUtterance: AVSpeechUtterance) = ended(didFinishSpeechUtterance)

        @ObjCSignatureOverride
        override fun speechSynthesizer(synthesizer: AVSpeechSynthesizer, didCancelSpeechUtterance: AVSpeechUtterance) = ended(didCancelSpeechUtterance)
    }
    private val synth = AVSpeechSynthesizer().also { it.delegate = delegate }
    private val state = MutableStateFlow<String?>(null)
    private var current: AVSpeechUtterance? = null
    override val playing: StateFlow<String?> get() = state

    override fun toggle(id: String, text: String) {
        if (state.value == id) { stop(); return }
        halt()
        val spoken = SpeechText.plain(text)
        if (spoken.isEmpty()) return
        activateSession()
        val u = AVSpeechUtterance.speechUtteranceWithString(spoken)
        NLLanguageRecognizer.dominantLanguageForString(spoken)?.let { code ->
            AVSpeechSynthesisVoice.voiceWithLanguage(code)?.let { u.voice = it }
        }
        current = u
        state.value = id
        synth.speakUtterance(u)
    }

    override fun stop() {
        if (state.value == null) return // nothing of ours is playing: leave the audio session to whoever holds it
        halt()
        deactivateSession()
    }

    private fun halt() {
        current = null
        state.value = null
        if (synth.speaking) synth.stopSpeakingAtBoundary(AVSpeechBoundary.AVSpeechBoundaryImmediate)
    }

    // Natural end or cancellation: only the utterance still current may clear the state (a replaced one must not).
    private fun ended(u: AVSpeechUtterance) {
        if (u !== current) return
        current = null
        state.value = null
        deactivateSession()
    }

    private fun activateSession() = runCatching {
        memScoped {
            val err = alloc<ObjCObjectVar<NSError?>>()
            val s = AVAudioSession.sharedInstance()
            s.setCategory(AVAudioSessionCategoryPlayback, AVAudioSessionModeSpokenAudio, AVAudioSessionCategoryOptionInterruptSpokenAudioAndMixWithOthers, err.ptr)
            s.setActive(true, err.ptr)
        }
    }

    // Best effort: it fails harmlessly while the dictation or the voice chat holds the session.
    private fun deactivateSession() = runCatching {
        memScoped {
            val err = alloc<ObjCObjectVar<NSError?>>()
            AVAudioSession.sharedInstance().setActive(false, AVAudioSessionSetActiveOptionNotifyOthersOnDeactivation, err.ptr)
        }
    }
}
