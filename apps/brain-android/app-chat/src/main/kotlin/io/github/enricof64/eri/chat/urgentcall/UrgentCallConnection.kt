// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.content.Context
import android.telecom.Connection
import android.telecom.TelecomManager

/**
 * One ringing call as Telecom sees it. It only forwards what the system or a headset does (answer, reject, hang up) to
 * [UrgentCallManager], which owns the state; the ringing screen is the manager's notification, not this class's.
 */
class UrgentCallConnection(private val context: Context, val callId: String, name: String) : Connection() {
    init {
        setConnectionProperties(PROPERTY_SELF_MANAGED)
        setAudioModeIsVoip(true)
        setAddress(UrgentCallTelecom.address(), TelecomManager.PRESENTATION_ALLOWED)
        setCallerDisplayName(name, TelecomManager.PRESENTATION_ALLOWED)
        setRinging()
    }

    /** Telecom wants the incoming call UI: for a self-managed call that is a full-screen notification. */
    override fun onShowIncomingCallUi() = UrgentCallManager.showIncomingUi(context, callId)

    override fun onAnswer() { UrgentCallManager.answerFromSystem(context, callId) }

    override fun onAnswer(videoState: Int) { onAnswer() }

    override fun onReject() { UrgentCallManager.declineFromSystem(context, callId) }

    override fun onDisconnect() { UrgentCallManager.hangUpFromSystem(context, callId) }

    override fun onAbort() { UrgentCallManager.hangUpFromSystem(context, callId) }
}
