// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Handler
import android.os.Looper
import android.telecom.DisconnectCause
import android.util.Log
import io.github.enricof64.eri.phone.assistantcall.AssistantCallHost
import io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle
import io.github.enricof64.eri.phone.data.PersistentAssistantSeen
import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.phone.phoneContainerOrNull
import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.shared.push.AssistantCallPush
import io.github.enricof64.eri.shared.push.AssistantCalls
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.UrgentCallMachine
import io.github.enricof64.eri.shared.push.UrgentCallState
import io.github.enricof64.eri.shared.push.UrgentCallVerdict
import kotlinx.coroutines.launch

/**
 * The assistant phones this person (SPEC 1006), phone side. A push gets in only through [AssistantCalls.evaluate] (encrypted, the person's
 * «Let <name> call me» on, not expired, never seen). A ring goes to Telecom ([AssistantCarCall.addIncoming]); Telecom asks for a
 * connection, whose `onShowIncomingCallUi` draws the full-screen call notification ([AssistantRingNotifier]). Each ring is one
 * [UrgentCallMachine] (the urgent call's: ringing to answered / declined / missed / cancelled, reported once).
 *
 * Answer = the voice session opens with `hello.call_id` (nothing is posted). Decline or miss = `POST /v1/app/assistant-call/{id}/result`.
 * A cancel push reports nothing. The phone's Do Not Disturb is honoured by Android (the channel does not bypass it). Everything runs on
 * the main thread (push callbacks, notification actions, Telecom callbacks), so the state needs no lock. Logcat tag `EriCarCall`.
 */
object AssistantIncoming {
    private const val TAG = "EriCarCall"
    /** Slack past `expires_s` before the phone gives up on a ring that nothing ended (the server also expires it). */
    private const val GRACE_MS = 1_000L

    private val main = Handler(Looper.getMainLooper())

    private class Ring(val push: AssistantCallPush, val profileId: String, val name: String, val machine: UrgentCallMachine, val expiresAtMs: Long) {
        var connection: AssistantConnection? = null
        var expiry: Runnable? = null
    }

    private val rings = LinkedHashMap<String, Ring>()
    private val watchers = HashMap<String, () -> Unit>()

    fun watch(callId: String, onEnd: () -> Unit) { watchers[callId] = onEnd }
    fun unwatch(callId: String) { watchers.remove(callId) }
    fun isRinging(callId: String): Boolean = rings[callId]?.machine?.state == UrgentCallState.RINGING

    /** The name and reason of a ring still going, for the full screen; null when it is over or unknown. */
    fun describe(callId: String): Pair<String, String>? = rings[callId]?.takeIf { it.machine.state == UrgentCallState.RINGING }?.let { it.name to it.push.reason }

    // ── a push arrives ─────────────────────────────────────────────────────

    fun onPush(context: Context, msg: PushMessage, instance: String, decrypted: Boolean) {
        val app = context.applicationContext
        val container = app.phoneContainerOrNull
        val now = System.currentTimeMillis()
        val on = container?.assistantCalls?.callsOn?.value == true
        val verdict = AssistantCalls.evaluate(msg, decrypted, on, now, PersistentAssistantSeen(app))
        Log.i(TAG, "assistant call push: $verdict")
        val c = msg.assistantCall ?: return
        when (verdict) {
            UrgentCallVerdict.RING -> main.post { ring(app, c, instance, now) }
            UrgentCallVerdict.CANCEL -> main.post { cancel(app, c.callId) }
            // the person turned it off here but the server still thinks it is on: say no, so it does not retry or message
            UrgentCallVerdict.SWITCH_OFF -> report(app, instance, c.callId, "declined")
            else -> Unit
        }
    }

    private fun ring(app: Context, c: AssistantCallPush, profileId: String, now: Long) {
        if (rings.containsKey(c.callId)) return
        val container = app.phoneContainerOrNull
        val name = AssistantFavourite.displayName(container?.profiles?.assistantName(profileId))
        // a ring that cannot be seen or answered is a miss: tell the server, which leaves the person one text
        val busy = AssistantCallLifecycle.busy(AssistantCarCall.connection != null, AssistantCallHost.current.value != null)
        val micOk = app.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        if (busy || !micOk || !AssistantRingNotifier.canNotify(app)) {
            Log.i(TAG, "cannot ring: busy=$busy mic=$micOk notifications=${AssistantRingNotifier.canNotify(app)}")
            if (!micOk) AssistantCarNotifications.needsSetup(app, name)
            report(app, profileId, c.callId, if (busy) "declined" else "missed")
            return
        }
        val expiresAt = AssistantCalls.expiresAtMs(c, now)
        val ring = Ring(c, profileId, name, UrgentCallMachine(c.callId, expiresAt), expiresAt)
        rings[c.callId] = ring
        while (rings.size > 8) rings.remove(rings.keys.first())
        val expire = Runnable { expire(app, c.callId) }
        ring.expiry = expire
        main.postDelayed(expire, (expiresAt - now + GRACE_MS).coerceAtLeast(1_000L))
        if (!AssistantCarCall.addIncoming(app, c.callId)) {
            AssistantRingNotifier.showIncoming(app, c.callId, name, c.reason, expiresAt)
        } else {
            // Telecom normally asks for the connection within a moment; if it never does, the ring still reaches the person
            main.postDelayed({
                val r = rings[c.callId]
                if (r != null && r.connection == null && !r.machine.finished) AssistantRingNotifier.showIncoming(app, c.callId, name, c.reason, expiresAt)
            }, 2_500L)
        }
    }

    // ── Telecom ────────────────────────────────────────────────────────────

    /** The connection Telecom asked for; null when no such ring is waiting (the request is refused). */
    internal fun createConnection(context: Context, callId: String): AssistantConnection? {
        val r = rings[callId] ?: return null
        if (r.machine.finished) return null
        return AssistantConnection(context.applicationContext, callId).also { it.setRinging(); r.connection = it }
    }

    fun showIncomingUi(context: Context, callId: String) {
        val r = rings[callId] ?: return
        AssistantRingNotifier.showIncoming(context.applicationContext, callId, r.name, r.push.reason, r.expiresAtMs)
    }

    fun onTelecomRefused(context: Context, callId: String) = showIncomingUi(context, callId)

    fun answerFromSystem(context: Context, callId: String) { main.post { answer(context.applicationContext, callId) } }
    fun declineFromSystem(context: Context, callId: String) { main.post { decline(context.applicationContext, callId) } }

    // ── what the person does ───────────────────────────────────────────────

    /** True when the ring is now answered and the voice session is being opened. */
    fun answer(app: Context, callId: String): Boolean {
        val r = rings[callId] ?: return false
        if (!r.machine.answer(System.currentTimeMillis())) {
            if (r.machine.state == UrgentCallState.MISSED) end(app, r, DisconnectCause.MISSED)
            return false
        }
        r.expiry?.let { main.removeCallbacks(it) }
        AssistantRingNotifier.cancelIncoming(app, callId)
        r.machine.outcomeToReport() // answered: nothing is posted, `hello.call_id` is the answer
        rings.remove(callId)
        watchers.remove(callId)?.invoke()
        val conn = r.connection
        if (conn != null) {
            conn.setActive()
            AssistantCarCall.onAnswered(app, conn, callId)
        } else {
            // no Telecom connection (the platform refused it): the call still runs, without the car and Bluetooth integration
            AssistantCarCall.onAnsweredWithoutTelecom(app, callId)
        }
        return true
    }

    fun decline(app: Context, callId: String) {
        val r = rings[callId] ?: return
        if (r.machine.decline()) end(app, r, DisconnectCause.REJECTED)
    }

    private fun expire(app: Context, callId: String) {
        val r = rings[callId] ?: return
        if (r.machine.expire()) end(app, r, DisconnectCause.MISSED)
    }

    /** The server stopped the ring. Nothing is reported back. */
    fun cancel(app: Context, callId: String) {
        val r = rings[callId] ?: return
        if (r.machine.cancel()) end(app, r, DisconnectCause.CANCELED)
    }

    private fun end(app: Context, r: Ring, cause: Int) {
        r.expiry?.let { main.removeCallbacks(it) }
        r.connection?.let { it.setDisconnected(DisconnectCause(cause)); it.destroy() }
        r.connection = null
        AssistantRingNotifier.cancelIncoming(app, r.push.callId)
        r.machine.outcomeToReport()?.let { outcome ->
            report(app, r.profileId, r.push.callId, outcome)
            if (outcome == "missed") AssistantRingNotifier.showMissed(app, r.push.callId, r.name, r.push.reason)
        }
        watchers.remove(r.push.callId)?.invoke()
        rings.remove(r.push.callId)
    }

    private fun report(app: Context, profileId: String, callId: String, outcome: String) {
        val c = app.phoneContainerOrNull ?: return
        c.scope.launch {
            runCatching { c.repository.apiFor(profileId).assistantCallResult(callId, outcome) }
                .onFailure { Log.w(TAG, "outcome not reported: ${it.javaClass.simpleName}") }
        }
    }
}
