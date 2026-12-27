// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.telecom.DisconnectCause
import android.util.Log
import io.github.enricof64.eri.chat.MainActivity
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.chat.chatContainerOrNull
import io.github.enricof64.eri.chat.push.ChatNotifier
import io.github.enricof64.eri.chat.push.ChatPushManager
import io.github.enricof64.eri.chat.settings.ChatUiPrefs
import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.UrgentCallGate
import io.github.enricof64.eri.shared.push.UrgentCallMachine
import io.github.enricof64.eri.shared.push.UrgentCallPush
import io.github.enricof64.eri.shared.push.UrgentCallState
import io.github.enricof64.eri.shared.push.UrgentCallVerdict
import kotlinx.coroutines.launch

/**
 * The assistant calls the person (brain-assist `urgent_call.py`, docs/operate/urgent-call.md), phone side.
 *
 * A push is let through only by [UrgentCallGate] (decrypted, the person's switch on, not expired, never seen before). A ring
 * goes to Telecom ([UrgentCallTelecom]); Telecom answers with a [UrgentCallConnection], whose `onShowIncomingCallUi` draws the
 * full-screen call notification ([UrgentCallNotifier]). Each call is one [UrgentCallMachine]; whatever ends it (answer, decline,
 * the 90 s running out, the server cancelling) is reported to the server once.
 *
 * Everything here runs on the main thread (push service callbacks, notification actions, Telecom callbacks, one Handler), so the
 * state needs no lock; the network report runs on the app's scope.
 */
object UrgentCallManager {
    private const val TAG = "UrgentCall"
    const val EXTRA_CALL_ID = "io.github.enricof64.eri.chat.extra.URGENT_CALL_ID"
    /** An answered call that nobody hung up (the voice chat never started, e.g. the phone stayed locked) ends by itself. */
    private const val MAX_ANSWERED_MS = 15L * 60 * 1000

    private val main = Handler(Looper.getMainLooper())

    private class Call(val push: UrgentCallPush, val profileId: String, val name: String, val machine: UrgentCallMachine) {
        var connection: UrgentCallConnection? = null
        var expiry: Runnable? = null
        var guard: Runnable? = null
    }

    private val calls = LinkedHashMap<String, Call>()

    /** Set by the voice chat while it runs: how a hang-up from the system's call UI or a headset ends it. */
    @Volatile var voiceEnder: (() -> Unit)? = null

    /** Called by the screen of a ringing call so it closes when the call ends. */
    private val watchers = HashMap<String, () -> Unit>()

    fun watch(callId: String, onEnd: () -> Unit) { watchers[callId] = onEnd }
    fun unwatch(callId: String) { watchers.remove(callId) }

    /** The name and reason of a call still ringing, for the full screen; null when it is over or unknown. */
    fun describe(callId: String): Pair<String, String>? =
        calls[callId]?.takeIf { it.machine.state == UrgentCallState.RINGING }?.let { it.name to it.push.reason }

    // ── a push arrives ─────────────────────────────────────────────────────

    fun onPush(context: Context, msg: PushMessage, instance: String, decrypted: Boolean) {
        val app = context.applicationContext
        val now = System.currentTimeMillis()
        val verdict = UrgentCallGate.evaluate(msg, decrypted, ChatUiPrefs.urgentCallEnabled(app), now, PersistentSeenCalls.of(app))
        Log.i(TAG, "urgent call push: $verdict")
        val uc = msg.urgentCall ?: return
        when (verdict) {
            UrgentCallVerdict.RING -> main.post { ring(app, uc, instance, now) }
            UrgentCallVerdict.CANCEL -> main.post { cancel(app, uc.callId) }
            // the person turned it off here but the server still thinks it is on: say no, so it does not retry or message
            UrgentCallVerdict.SWITCH_OFF -> report(app, instance, uc.callId, "declined")
            else -> Unit
        }
    }

    private fun ring(app: Context, uc: UrgentCallPush, profileId: String, now: Long) {
        if (calls.containsKey(uc.callId)) return
        val name = app.chatContainerOrNull?.profiles?.assistantName(profileId) ?: "ERI"
        if (!ChatNotifier.canNotify(app)) {
            // a ring nobody can see is a miss: tell the server, which retries or leaves a message
            Log.i(TAG, "no notification permission: the call cannot be shown")
            report(app, profileId, uc.callId, "missed")
            return
        }
        val call = Call(uc, profileId, name, UrgentCallMachine(uc.callId, uc.expiresAtMs))
        calls[uc.callId] = call
        while (calls.size > 8) calls.remove(calls.keys.first())
        val expire = Runnable { expire(app, uc.callId) }
        call.expiry = expire
        main.postDelayed(expire, (uc.expiresAtMs - now).coerceIn(1_000L, 95_000L))
        if (!UrgentCallTelecom.addIncoming(app, uc.callId, name)) {
            UrgentCallNotifier.showIncoming(app, uc.callId, name, uc.reason, uc.expiresAtMs)
        } else {
            // Telecom normally asks for the connection within a moment; if it never does, the ring still reaches the person
            main.postDelayed({
                val c = calls[uc.callId]
                if (c != null && c.connection == null && !c.machine.finished) UrgentCallNotifier.showIncoming(app, uc.callId, name, uc.reason, uc.expiresAtMs)
            }, 2_500L)
        }
    }

    // ── Telecom ────────────────────────────────────────────────────────────

    /** The connection Telecom asked for; null when no such ring is waiting (the request is refused). */
    fun createConnection(context: Context, callId: String): UrgentCallConnection? {
        val c = calls[callId] ?: return null
        if (c.machine.finished) return null
        return UrgentCallConnection(context.applicationContext, callId, c.name).also { c.connection = it }
    }

    fun showIncomingUi(context: Context, callId: String) {
        val c = calls[callId] ?: return
        UrgentCallNotifier.showIncoming(context.applicationContext, callId, c.name, c.push.reason, c.push.expiresAtMs)
    }

    fun onTelecomRefused(context: Context, callId: String) {
        val c = calls[callId] ?: return
        UrgentCallNotifier.showIncoming(context.applicationContext, callId, c.name, c.push.reason, c.push.expiresAtMs)
    }

    fun answerFromSystem(context: Context, callId: String) { main.post { answer(context.applicationContext, callId) } }
    fun declineFromSystem(context: Context, callId: String) { main.post { decline(context.applicationContext, callId) } }

    /** A hang-up from the system's call UI, a headset or the car: before the answer it is a decline, after it ends the call. */
    fun hangUpFromSystem(context: Context, callId: String) {
        main.post {
            val app = context.applicationContext
            val c = calls[callId] ?: return@post
            if (c.machine.state == UrgentCallState.ANSWERED) hangUp(app, callId)
            else decline(app, callId)
        }
    }

    // ── what the person does ───────────────────────────────────────────────

    /** True when the call is now answered and the voice chat is being opened. */
    fun answer(app: Context, callId: String): Boolean {
        val c = calls[callId] ?: return false
        if (!c.machine.answer(System.currentTimeMillis())) {
            // the answer came after the ring ended: it is a miss
            if (c.machine.state == UrgentCallState.MISSED) end(app, c, DisconnectCause.MISSED)
            return false
        }
        c.expiry?.let { main.removeCallbacks(it) }
        c.connection?.setActive()
        UrgentCallNotifier.cancelIncoming(app, callId)
        c.machine.outcomeToReport()?.let { report(app, c.profileId, callId, it) }
        UrgentCallNotifier.showOngoing(app, callId, c.profileId, c.name, c.push.reason)
        val guard = Runnable { hangUp(app, callId) }
        c.guard = guard
        main.postDelayed(guard, MAX_ANSWERED_MS)
        startVoice(app, c.profileId, app.getString(R.string.urgent_call_answer_seed, c.push.reason))
        watchers.remove(callId)?.invoke()
        return true
    }

    fun decline(app: Context, callId: String) {
        val c = calls[callId] ?: return
        if (c.machine.decline()) end(app, c, DisconnectCause.REJECTED)
    }

    /** The ring ran out. */
    private fun expire(app: Context, callId: String) {
        val c = calls[callId] ?: return
        if (c.machine.expire()) end(app, c, DisconnectCause.MISSED)
    }

    /** The server stopped the ring (or the person did, from the notification). Nothing is reported back. */
    fun cancel(app: Context, callId: String) {
        val c = calls[callId] ?: return
        if (c.machine.cancel()) end(app, c, DisconnectCause.CANCELED)
    }

    /** Ends the ring: Telecom, the notification, the screen; and tells the server once what happened. */
    private fun end(app: Context, c: Call, cause: Int) {
        c.expiry?.let { main.removeCallbacks(it) }
        c.connection?.let { it.setDisconnected(DisconnectCause(cause)); it.destroy() }
        c.connection = null
        UrgentCallNotifier.cancelIncoming(app, c.push.callId)
        c.machine.outcomeToReport()?.let { outcome ->
            report(app, c.profileId, c.push.callId, outcome)
            // a missed ring is one the person should see now; the server adds the chat message and its own notification
            // after the retry, and at once for a decline
            if (outcome == "missed") UrgentCallNotifier.showMissed(app, c.push.callId, c.profileId, c.name, c.push.reason)
        }
        watchers.remove(c.push.callId)?.invoke()
        calls.remove(c.push.callId)
    }

    // ── an answered call ───────────────────────────────────────────────────

    /** Hangs up an answered call: Telecom, the ongoing notification and (if it still runs) the voice chat. */
    fun hangUp(app: Context, callId: String) {
        val c = calls.remove(callId) ?: return
        c.guard?.let { main.removeCallbacks(it) }
        c.connection?.let { it.setDisconnected(DisconnectCause(DisconnectCause.LOCAL)); it.destroy() }
        UrgentCallNotifier.cancelOngoing(app, callId)
        voiceEnder?.let { ender -> voiceEnder = null; ender() }
    }

    /** The voice chat ended: an answered urgent call ends with it. Safe to call for any voice chat. */
    fun onVoiceEnded(app: Context) {
        main.post {
            val answered = calls.values.filter { it.machine.state == UrgentCallState.ANSWERED }
            answered.forEach { c ->
                voiceEnder = null
                hangUp(app, c.push.callId)
            }
        }
    }

    /** Opens ERI Chat's voice mode with [seed] as the first thing said. May be refused by Android from the background: the ongoing notification offers the same tap. */
    fun startVoice(app: Context, profileId: String, seed: String) {
        try {
            app.startActivity(MainActivity.newChatIntent(app, profileId, voice = true, seedText = seed))
        } catch (e: Exception) {
            Log.w(TAG, "voice chat not opened from here: ${e.javaClass.simpleName}")
        }
    }

    private fun report(app: Context, profileId: String, callId: String, outcome: String) {
        ChatPushManager.scope(app).launch {
            runCatching { app.chatContainer.repository.apiFor(profileId).urgentCallResult(callId, outcome) }
                .onFailure { Log.w(TAG, "outcome not reported: ${it.javaClass.simpleName}") }
        }
    }
}
