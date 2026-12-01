// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow

/** What the operating system does to the phone's audio while a conversation is open. */
sealed interface AudioSystemEvent {
    /** A call, an alarm or another app took the audio: microphone and voice stop. */
    data object Interrupted : AudioSystemEvent

    /** The interruption is over. [canResume]: the system says the audio may start again. */
    data class Resumed(val canResume: Boolean) : AudioSystemEvent

    /** The output the voice was using went away (headphones unplugged): stop talking out loud. */
    data object RouteLost : AudioSystemEvent
}

/** Microphone permission, as the screen needs it. */
enum class MicPermissionState { GRANTED, DENIED, UNDETERMINED }

interface MicPermission {
    fun state(): MicPermissionState

    /** Asks the person (system dialog) if it was never asked; returns whether it is granted. */
    suspend fun request(): Boolean
}

/**
 * The platform's audio, bundled for [VoiceChatSession]: microphone, VAD, speaker
 * and what the OS says about them. Android builds it from `MicCapture` +
 * `LazySileroVad` + `TrackPlayback`, iOS from `IosVoiceAudio`.
 */
class VoiceAudioKit(
    val capture: AudioCapture?,
    val vad: VoiceActivityDetector,
    val playback: AudioPlayback,
    val system: Flow<AudioSystemEvent> = emptyFlow(),
    /** The permission is there (re-read when the person comes back from the dialog). */
    val canRecord: () -> Boolean = { true },
    /** Releases the audio engine, the observers. Called once by [VoiceChatSession.end]. */
    val release: () -> Unit = {},
)

/**
 * The look of the voice orb for a phase. Same five names as the design system's
 * `OrbMode` (which common code cannot import): the screen maps it by name.
 */
enum class VoiceOrbMode { IDLE, LISTENING, THINKING, SPEAKING, ERROR }

/** Same mapping as the Android pill (AssistOverlayPanel). */
fun VoicePhase.orb(): VoiceOrbMode = when (this) {
    VoicePhase.LISTENING, VoicePhase.HEARING -> VoiceOrbMode.LISTENING
    VoicePhase.THINKING, VoicePhase.CONFIRMING, VoicePhase.CONNECTING -> VoiceOrbMode.THINKING
    VoicePhase.SPEAKING -> VoiceOrbMode.SPEAKING
    VoicePhase.ERROR -> VoiceOrbMode.ERROR
    VoicePhase.IDLE -> VoiceOrbMode.IDLE
}

/** Raw values of Apple's `AVAudioSessionInterruptionType` and `AVAudioSessionRouteChangeReason`. */
object AppleAudioNotifications {
    const val INTERRUPTION_BEGAN = 1L
    const val INTERRUPTION_ENDED = 2L
    const val OPTION_SHOULD_RESUME = 1L
    const val ROUTE_OLD_DEVICE_UNAVAILABLE = 2L

    fun interruption(type: Long, options: Long): AudioSystemEvent? = when (type) {
        INTERRUPTION_BEGAN -> AudioSystemEvent.Interrupted
        INTERRUPTION_ENDED -> AudioSystemEvent.Resumed(canResume = options and OPTION_SHOULD_RESUME != 0L)
        else -> null
    }

    /** Only the loss of the device in use matters; every other change is the system rerouting by itself. */
    fun routeChange(reason: Long): AudioSystemEvent? =
        if (reason == ROUTE_OLD_DEVICE_UNAVAILABLE) AudioSystemEvent.RouteLost else null
}
