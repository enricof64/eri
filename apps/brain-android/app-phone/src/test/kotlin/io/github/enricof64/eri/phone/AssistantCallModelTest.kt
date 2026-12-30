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
    private val rules = io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle
    private object on { val START = io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle.OnCreate.START; val ATTACH = io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle.OnCreate.ATTACH; val CLOSE = io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle.OnCreate.CLOSE }

    @Test fun leavingTheScreenNeverHangsUp() = assertEquals(false, rules.endOnStop())
    @Test fun aFreshScreenStartsTheCall() = assertEquals(on.START, rules.onCreate(liveCall = false, restored = false))
    @Test fun aScreenWithALiveCallAttachesToIt() {
        assertEquals(on.ATTACH, rules.onCreate(liveCall = true, restored = false))
        // restored after the UI was trimmed while the service kept the call: still attaches
        assertEquals(on.ATTACH, rules.onCreate(liveCall = true, restored = true))
    }
    @Test fun aRestoredScreenWithNoCallCloses() = assertEquals(on.CLOSE, rules.onCreate(liveCall = false, restored = true))
    @Test fun theScreenClosesOnlyWhenAShownCallIsGone() {
        assertEquals(true, rules.closeScreen(sawCall = true, callNow = false))
        assertEquals(false, rules.closeScreen(sawCall = true, callNow = true))
        assertEquals(false, rules.closeScreen(sawCall = false, callNow = false)) // still connecting
    }
    @Test fun aStartThatNeverShowsUpTimesOut() {
        assertEquals(false, rules.startTimedOut(false, rules.START_GRACE_MS - 1))
        assertEquals(true, rules.startTimedOut(false, rules.START_GRACE_MS))
        assertEquals(false, rules.startTimedOut(true, 60_000))
    }
    @Test fun screenStaysOnOnlyWhileVisible() {
        assertEquals(true, rules.keepScreenOn(true))
        assertEquals(false, rules.keepScreenOn(false))
    }
    @Test fun aSecondStartNeverDuplicatesARunningCall() {
        assertEquals(false, rules.replaceOnStart(existingActive = true, sameKind = true, hasCallId = false))
    }
    @Test fun aStuckOrDifferentCallIsReplaced() {
        assertEquals(true, rules.replaceOnStart(existingActive = false, sameKind = true, hasCallId = false)) // stuck state
        assertEquals(true, rules.replaceOnStart(existingActive = true, sameKind = false, hasCallId = false)) // Telecom answer over an in-app call
        assertEquals(true, rules.replaceOnStart(existingActive = true, sameKind = true, hasCallId = true)) // the assistant's ring answered
    }
    @Test fun aRingDuringAnyAssistantCallIsBusy() {
        assertEquals(false, rules.busy(hasTelecomConnection = false, hasInAppCall = false))
        assertEquals(true, rules.busy(hasTelecomConnection = true, hasInAppCall = false))
        assertEquals(true, rules.busy(hasTelecomConnection = false, hasInAppCall = true))
    }
}
