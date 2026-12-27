// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.assistantcall

import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.components.OrbMode

/** What the in-phone call screen says about the call, derived from the voice session's phase (pure, unit-tested). */
enum class AssistantCallStatus { CONNECTING, LISTENING, THINKING, SPEAKING, MUTED, FAILED }

object AssistantCallModel {
    fun status(phase: VoicePhase, muted: Boolean, micAvailable: Boolean): AssistantCallStatus = when {
        phase == VoicePhase.ERROR -> AssistantCallStatus.FAILED
        phase == VoicePhase.IDLE || phase == VoicePhase.CONNECTING -> AssistantCallStatus.CONNECTING
        phase == VoicePhase.THINKING || phase == VoicePhase.CONFIRMING -> AssistantCallStatus.THINKING
        phase == VoicePhase.SPEAKING -> AssistantCallStatus.SPEAKING
        muted || !micAvailable -> AssistantCallStatus.MUTED
        else -> AssistantCallStatus.LISTENING // LISTENING and HEARING
    }

    fun orb(status: AssistantCallStatus): OrbMode = when (status) {
        AssistantCallStatus.CONNECTING, AssistantCallStatus.MUTED -> OrbMode.IDLE
        AssistantCallStatus.LISTENING -> OrbMode.LISTENING
        AssistantCallStatus.THINKING -> OrbMode.THINKING
        AssistantCallStatus.SPEAKING -> OrbMode.SPEAKING
        AssistantCallStatus.FAILED -> OrbMode.ERROR
    }
}
