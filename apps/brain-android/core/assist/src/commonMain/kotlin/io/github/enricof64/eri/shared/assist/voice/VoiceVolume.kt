// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

/**
 * Which Android volume slider the pill's voice answers to (SPEC brain-assist §897).
 *
 * - [ASSISTANT] (default): ALL of ERI's voice (the opening cue, the earcons, the spoken answers) plays as the
 *   assistant stream and the phone is NOT put in communication mode, so the volume keys always move the
 *   «digital assistant» slider.
 * - [CALL]: what the pill did before: while the microphone is open the phone is in communication mode and the
 *   answers play as a call (the hardware echo canceller needs that pairing), and the cues use the same call
 *   stream as the answers, so the volume is one and the same.
 */
enum class VoiceVolume(val key: String) {
    ASSISTANT("assistant"),
    CALL("call"),
    ;

    companion object {
        /** Anything unknown (a missing or garbled setting) is the default. */
        fun from(key: String?): VoiceVolume = entries.firstOrNull { it.key == key } ?: ASSISTANT
    }
}

/** The platform-independent name of the stream ERI's voice is played on. */
enum class VoiceStream { ASSISTANT, COMMUNICATION }

object VoiceVolumePolicy {
    /** The stream for the answers AND the cues: always the same, so there is one volume. */
    fun stream(volume: VoiceVolume): VoiceStream = when (volume) {
        VoiceVolume.ASSISTANT -> VoiceStream.ASSISTANT
        VoiceVolume.CALL -> VoiceStream.COMMUNICATION
    }

    /** Only the call setting switches the phone to communication mode (what moves the volume keys to the call slider). */
    fun usesCommunicationMode(volume: VoiceVolume): Boolean = volume == VoiceVolume.CALL
}
