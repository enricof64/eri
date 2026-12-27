// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.push

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// The assistant calls the person (brain-assist `urgent_call.py`, docs/operate/urgent-call.md). Everything here is plain
// Kotlin with no Android types, so the rules a phone must keep are unit-tested on the JVM: which push may ring, what a
// replay is, and how one call moves from ringing to its end. The Telecom plumbing that uses them is in `:app-chat`.

/** The `urgent_call` block of a push: `{call_id, reason, expires_at, attempt}` for a ring, `{call_id, cancel: true}` to stop it. */
@Serializable
data class UrgentCallPush(
    @SerialName("call_id") val callId: String = "",
    val reason: String = "",
    /** Epoch SECONDS: after it the ring is worthless and is dropped. */
    @SerialName("expires_at") val expiresAt: Long = 0,
    val attempt: Int = 0,
    val cancel: Boolean = false,
) {
    /** A well-formed id and a plain short reason survive; anything else makes the whole block unusable (null). */
    fun clean(): UrgentCallPush? {
        if (!UrgentCall.validId(callId)) return null
        return copy(reason = UrgentCall.cleanReason(reason), attempt = attempt.coerceIn(0, 1))
    }

    val expiresAtMs: Long get() = expiresAt * 1000L
}

object UrgentCall {
    const val TYPE = "urgent_call"

    /** A ring lives 90 seconds (the server's push TTL and `expires_at`). */
    const val TTL_MS = 90_000L

    /** Clock difference tolerated between server and phone before a ring counts as expired. */
    const val SKEW_MS = 5_000L

    /** An `expires_at` further ahead than this is not from our server (its clock is the phone's within seconds). */
    const val MAX_AHEAD_MS = 120_000L

    const val REASON_MAX = 80

    /** How long a seen call id is remembered against replays. */
    const val SEEN_FOR_MS = 24L * 60 * 60 * 1000
    const val SEEN_MAX = 64

    private val ID = Regex("^uc_[0-9a-f]{24}$")
    private val CONTROL = Regex("[\\u0000-\\u001f\\u007f]+")

    fun validId(id: String): Boolean = ID.matches(id)

    /** The reason as shown and spoken: control characters out, spaces collapsed, at most [REASON_MAX] characters. */
    fun cleanReason(raw: String): String = raw.replace(CONTROL, " ").trim().replace(Regex("\\s+"), " ").take(REASON_MAX)
}

/** The place a seen call id is remembered; [claim] is atomic: true only the first time an id is offered. */
interface SeenCalls {
    fun claim(callId: String, nowMs: Long): Boolean
}

/** For tests and previews; single-threaded. The phone's own store (`:app-chat`) locks. */
class InMemorySeenCalls : SeenCalls {
    private val seen = LinkedHashMap<String, Long>()

    override fun claim(callId: String, nowMs: Long): Boolean {
        seen.entries.removeAll { nowMs - it.value > UrgentCall.SEEN_FOR_MS }
        if (seen.containsKey(callId)) return false
        seen[callId] = nowMs
        while (seen.size > UrgentCall.SEEN_MAX) seen.remove(seen.keys.first())
        return true
    }
}

/** What to do with an `urgent_call` push. Only [RING] and [CANCEL] act; the rest are dropped (and logged by reason, never by text). */
enum class UrgentCallVerdict { RING, CANCEL, NOT_ENCRYPTED, SWITCH_OFF, MALFORMED, EXPIRED, TOO_FAR, REPLAY }

object UrgentCallGate {
    /**
     * [decrypted]: the push arrived through the encrypted channel the app registered keys for (RFC 8291 is the signature: a
     * message that did not come decrypted is not from our server). [switchOn]: the person's «let the assistant call me»
     * switch. A cancel only needs the first (it can do nothing but stop a ring), never the switch or the clock.
     */
    fun evaluate(msg: PushMessage, decrypted: Boolean, switchOn: Boolean, nowMs: Long, seen: SeenCalls): UrgentCallVerdict {
        val uc = msg.urgentCall
        if (msg.type != UrgentCall.TYPE || uc == null) return UrgentCallVerdict.MALFORMED
        if (!decrypted) return UrgentCallVerdict.NOT_ENCRYPTED
        if (uc.cancel) return UrgentCallVerdict.CANCEL
        if (!switchOn) return UrgentCallVerdict.SWITCH_OFF
        if (uc.reason.isBlank() || uc.expiresAt <= 0) return UrgentCallVerdict.MALFORMED
        if (nowMs > uc.expiresAtMs + UrgentCall.SKEW_MS) return UrgentCallVerdict.EXPIRED
        if (uc.expiresAtMs - nowMs > UrgentCall.MAX_AHEAD_MS) return UrgentCallVerdict.TOO_FAR
        if (!seen.claim(uc.callId, nowMs)) return UrgentCallVerdict.REPLAY
        return UrgentCallVerdict.RING
    }
}

enum class UrgentCallState { RINGING, ANSWERED, DECLINED, MISSED, CANCELLED }

/**
 * One call from ringing to its end. Every transition is allowed once and only from RINGING; a second answer, or an answer after
 * the ring expired, changes nothing. [outcomeToReport] is what the server is told, once (`answered`, `declined`, `missed`); a
 * call the server itself cancelled reports nothing.
 */
class UrgentCallMachine(val callId: String, private val expiresAtMs: Long) {
    var state: UrgentCallState = UrgentCallState.RINGING
        private set
    private var reported = false

    /** True when the call is now answered. An answer that comes after the expiry turns the call into a miss instead. */
    fun answer(nowMs: Long): Boolean {
        if (state != UrgentCallState.RINGING) return false
        if (nowMs > expiresAtMs + UrgentCall.SKEW_MS) { state = UrgentCallState.MISSED; return false }
        state = UrgentCallState.ANSWERED
        return true
    }

    fun decline(): Boolean = move(UrgentCallState.DECLINED)

    /** The ring ran out (the timer fired, or the system ended it unanswered). */
    fun expire(): Boolean = move(UrgentCallState.MISSED)

    /** The server (or the person, from the notification) stopped the ring. */
    fun cancel(): Boolean = move(UrgentCallState.CANCELLED)

    private fun move(to: UrgentCallState): Boolean {
        if (state != UrgentCallState.RINGING) return false
        state = to
        return true
    }

    val finished: Boolean get() = state != UrgentCallState.RINGING

    /** `answered` | `declined` | `missed` the first time it is asked after the call ended; null before, afterwards, and for a cancel. */
    fun outcomeToReport(): String? {
        if (reported) return null
        val o = when (state) {
            UrgentCallState.ANSWERED -> "answered"
            UrgentCallState.DECLINED -> "declined"
            UrgentCallState.MISSED -> "missed"
            else -> null
        } ?: return null
        reported = true
        return o
    }
}
