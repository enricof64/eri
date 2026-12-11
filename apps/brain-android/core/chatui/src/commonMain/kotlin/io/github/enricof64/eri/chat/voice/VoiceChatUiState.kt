// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.voice

import io.github.enricof64.eri.shared.assist.voice.VoiceState

/** What the in-chat voice bar shows. */
data class VoiceChatUiState(
    val voice: VoiceState = VoiceState(),
    /** The user muted the microphone (ERI may still be speaking). */
    val muted: Boolean = false,
    /** Opening: the conversation is being created / the socket opened. */
    val starting: Boolean = true,
    /** The speaker/earpiece button is offered (false on iOS, and while a headset or Bluetooth device is in use). */
    val routeToggle: Boolean = false,
    /** The audio goes to the earpiece (phone to the ear); false = loudspeaker. */
    val earpiece: Boolean = false,
    /** When the voice chat started (epoch ms): the voice mode's timer. */
    val startedAt: Long = kotlin.time.Clock.System.now().toEpochMilliseconds(),
)
