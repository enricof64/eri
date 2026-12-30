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

/**
 * The rules of the in-phone assistant call now that its owner is a foreground service ([AssistantCallHost]) and the screen only
 * renders it. A call ends ONLY on: the hang-up button, the notification's hang-up, the assistant/server ending it, the existing
 * idle watchdog, or the connection lost for good (after the session's own reconnect window). Pure, tested.
 */
object AssistantCallLifecycle {
    enum class OnCreate { START, ATTACH, CLOSE }

    /**
     * What a freshly created call screen does. A call already alive (rotation never gets here, but a tap on the notification or
     * a ring's callback does) is attached to, never duplicated. A screen restored by the system with no live call behind it
     * (the process died, so the call died too) closes instead of sitting with a dead hang-up.
     */
    fun onCreate(liveCall: Boolean, restored: Boolean): OnCreate = when {
        liveCall -> OnCreate.ATTACH
        restored -> OnCreate.CLOSE
        else -> OnCreate.START
    }

    /** Leaving the screen (Home, another app, screen off, config change) never ends the call. Kept as a rule so a test pins it. */
    fun endOnStop(): Boolean = false

    /** The screen stops itself when the call it was showing is gone (hang-up from the notification, the assistant, a lost link). */
    fun closeScreen(sawCall: Boolean, callNow: Boolean): Boolean = sawCall && !callNow

    /** A screen that asked for a call and never saw it appear gives up after [START_GRACE_MS] (service refused, permission revoked). */
    fun startTimedOut(sawCall: Boolean, waitedMs: Long): Boolean = !sawCall && waitedMs >= START_GRACE_MS
    const val START_GRACE_MS = 6_000L

    /** The screen is kept on only while it is visible. */
    fun keepScreenOn(visible: Boolean): Boolean = visible

    /**
     * A second start request while a call runs: the same in-app call is left alone; a different kind (a Telecom answer, a ring's
     * call id) or a call whose session is gone replaces it, so a stuck state never blocks the next attempt.
     */
    fun replaceOnStart(existingActive: Boolean, sameKind: Boolean, hasCallId: Boolean): Boolean = !existingActive || !sameKind || hasCallId

    /**
     * Is the phone already in a call with the assistant? A Telecom connection OR an in-app call counts: a ring that comes in
     * during either one is declined (the person is talking to the assistant already), instead of replacing the running call.
     */
    fun busy(hasTelecomConnection: Boolean, hasInAppCall: Boolean): Boolean = hasTelecomConnection || hasInAppCall
}
