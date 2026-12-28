// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.push

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// The assistant phones the person (brain-assist `assistant_call.py`, SPEC 1006). Plain Kotlin, no Android types: which push may ring
// and what a replay is are unit-tested here; the Telecom plumbing that uses them is in `:app-phone`. The state machine and the
// seen-ids store are the urgent call's ([UrgentCallMachine], [SeenCalls]): same transitions, same «report once» rule.

/** The `incoming_assistant_call` block of a push: `{call_id, expires_s, reason?}` to ring, `{call_id, cancel: true}` to stop. */
@Serializable
data class AssistantCallPush(
    @SerialName("call_id") val callId: String = "",
    /** SECONDS the ring lives, counted from when the push arrives (the server sends no absolute clock). */
    @SerialName("expires_s") val expiresS: Int = 0,
    val reason: String = "",
    val cancel: Boolean = false,
) {
    /** A well-formed id and a plain short reason survive; anything else makes the whole block unusable (null). */
    fun clean(): AssistantCallPush? {
        if (!AssistantCalls.validId(callId)) return null
        return copy(reason = UrgentCall.cleanReason(reason), expiresS = expiresS.coerceIn(0, AssistantCalls.MAX_EXPIRES_S))
    }
}

object AssistantCalls {
    const val TYPE = "incoming_assistant_call"

    /** The server clamps a ring to 15..120 s; anything longer is not from it. */
    const val MAX_EXPIRES_S = 120
    const val MIN_EXPIRES_S = 5

    private val ID = Regex("^ac_[0-9a-f]{24}$")

    fun validId(id: String): Boolean = ID.matches(id)

    /** Epoch ms when the ring ends, from the moment the push was received. */
    fun expiresAtMs(push: AssistantCallPush, receivedAtMs: Long): Long = receivedAtMs + push.expiresS * 1000L

    /**
     * What to do with an `incoming_assistant_call` push. Same verdicts as the urgent call. [decrypted]: it came through the encrypted
     * channel the app registered keys for (a clear message is not from our server). [switchOn]: this phone's copy of
     * `assistant_calls_enabled`. A cancel only stops a ring, so it needs neither the switch nor the clock.
     */
    fun evaluate(msg: PushMessage, decrypted: Boolean, switchOn: Boolean, nowMs: Long, seen: SeenCalls): UrgentCallVerdict {
        val c = msg.assistantCall
        if (msg.type != TYPE || c == null) return UrgentCallVerdict.MALFORMED
        if (!decrypted) return UrgentCallVerdict.NOT_ENCRYPTED
        if (c.cancel) return UrgentCallVerdict.CANCEL
        if (!switchOn) return UrgentCallVerdict.SWITCH_OFF
        if (c.expiresS < MIN_EXPIRES_S) return UrgentCallVerdict.EXPIRED
        if (!seen.claim(c.callId, nowMs)) return UrgentCallVerdict.REPLAY
        return UrgentCallVerdict.RING
    }
}
