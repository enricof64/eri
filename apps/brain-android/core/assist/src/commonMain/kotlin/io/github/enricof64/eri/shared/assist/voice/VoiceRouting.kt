// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice

import kotlinx.coroutines.flow.StateFlow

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

/** What the speaker/earpiece button shows: offered or not, and which of the two the audio goes to. */
data class VoiceRouteState(val available: Boolean = false, val earpiece: Boolean = false)

/**
 * The loudspeaker/earpiece choice of a live voice conversation for a host that offers it (iOS; Android's is `CommunicationRoute`).
 * [state] follows the system (a headset taking over hides the button); [setEarpiece] is the person's choice.
 */
interface VoiceRouteControl {
    val state: StateFlow<VoiceRouteState>
    fun setEarpiece(on: Boolean)
}
