// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

/** The kinds of audio output a live voice conversation can use, platform-independent. */
enum class VoiceOutput { WIRED, BLUETOOTH, EARPIECE, SPEAKER }

/**
 * Which output the live voice conversation uses, given what is connected and whether the person
 * chose the earpiece. A headset (wired, USB, BLE or Bluetooth hands-free) always wins: someone who
 * plugged it in wants it, so the toggle never fights it. Otherwise the earpiece when chosen and
 * present, else the loudspeaker (the default), else whatever is left. null = nothing usable.
 */
fun pickVoiceOutput(available: Set<VoiceOutput>, preferEarpiece: Boolean): VoiceOutput? = when {
    VoiceOutput.WIRED in available -> VoiceOutput.WIRED
    VoiceOutput.BLUETOOTH in available -> VoiceOutput.BLUETOOTH
    preferEarpiece && VoiceOutput.EARPIECE in available -> VoiceOutput.EARPIECE
    VoiceOutput.SPEAKER in available -> VoiceOutput.SPEAKER
    VoiceOutput.EARPIECE in available -> VoiceOutput.EARPIECE
    else -> null
}

/** The speaker/earpiece toggle is offered only when both are really there and no headset has taken over. */
fun voiceRouteToggleAvailable(available: Set<VoiceOutput>): Boolean =
    VoiceOutput.SPEAKER in available && VoiceOutput.EARPIECE in available &&
        VoiceOutput.WIRED !in available && VoiceOutput.BLUETOOTH !in available
