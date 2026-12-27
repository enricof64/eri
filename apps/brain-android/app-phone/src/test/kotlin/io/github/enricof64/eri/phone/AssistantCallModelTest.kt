// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.assistantcall.AssistantCallModel
import io.github.enricof64.eri.phone.assistantcall.AssistantCallStatus
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.components.OrbMode
import kotlin.test.Test
import kotlin.test.assertEquals

class AssistantCallModelTest {
    private fun st(p: VoicePhase, muted: Boolean = false, mic: Boolean = true) = AssistantCallModel.status(p, muted, mic)

    @Test fun connectingUntilTheSocketIsUp() {
        assertEquals(AssistantCallStatus.CONNECTING, st(VoicePhase.IDLE))
        assertEquals(AssistantCallStatus.CONNECTING, st(VoicePhase.CONNECTING))
    }

    @Test fun phasesMapToWhatThePersonSees() {
        assertEquals(AssistantCallStatus.LISTENING, st(VoicePhase.LISTENING))
        assertEquals(AssistantCallStatus.LISTENING, st(VoicePhase.HEARING))
        assertEquals(AssistantCallStatus.THINKING, st(VoicePhase.THINKING))
        assertEquals(AssistantCallStatus.THINKING, st(VoicePhase.CONFIRMING))
        assertEquals(AssistantCallStatus.SPEAKING, st(VoicePhase.SPEAKING))
        assertEquals(AssistantCallStatus.FAILED, st(VoicePhase.ERROR))
    }

    @Test fun mutedOrNoMicrophoneShowsMutedOnlyWhileListening() {
        assertEquals(AssistantCallStatus.MUTED, st(VoicePhase.LISTENING, muted = true))
        assertEquals(AssistantCallStatus.MUTED, st(VoicePhase.LISTENING, mic = false))
        // the answer is still shown while muted
        assertEquals(AssistantCallStatus.SPEAKING, st(VoicePhase.SPEAKING, muted = true))
    }

    @Test fun orbFollowsTheStatus() {
        assertEquals(OrbMode.LISTENING, AssistantCallModel.orb(AssistantCallStatus.LISTENING))
        assertEquals(OrbMode.THINKING, AssistantCallModel.orb(AssistantCallStatus.THINKING))
        assertEquals(OrbMode.SPEAKING, AssistantCallModel.orb(AssistantCallStatus.SPEAKING))
        assertEquals(OrbMode.ERROR, AssistantCallModel.orb(AssistantCallStatus.FAILED))
        assertEquals(OrbMode.IDLE, AssistantCallModel.orb(AssistantCallStatus.MUTED))
    }
}

class AssistantCallLifecycleTest {
    @Test fun leavingTheScreenHangsUp() = assertEquals(true, io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle.endOnStop(false, true))
    @Test fun aRotationIsNotAHangUp() = assertEquals(false, io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle.endOnStop(true, true))
    @Test fun nothingToEndBeforeTheCallBegan() = assertEquals(false, io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle.endOnStop(false, false))
    @Test fun aRestoredScreenHasNoCall() {
        assertEquals(false, io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle.showsCall(true))
        assertEquals(true, io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle.showsCall(false))
    }
}
