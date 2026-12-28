// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.push

import io.github.enricof64.eri.shared.profile.ProfileStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import platform.Foundation.NSDate
import platform.Foundation.NSNotificationCenter
import platform.Foundation.NSOperationQueue
import platform.Foundation.NSUserDefaults
import platform.Foundation.timeIntervalSince1970

/**
 * The Kotlin half of the iOS push notifications (SPEC §460). The Swift half is `apps/brain-ios/Shared/EriPush.swift`:
 * it only talks to the system and leaves what it learned in `NSUserDefaults` plus an `NSNotification` as a doorbell, so no
 * Kotlin symbol has to be exported to Swift. Here that becomes: the token registered on every profile ([ApnsSync]),
 * a tapped notification's `brain://` link handed to [PushLinkInbox], and «Deny» from the lock screen sent to the server.
 *
 * NEVER run on a device or compiled by CI yet (no Mac): the logic worth testing is in common code ([ApnsSync], [PushLinkInbox]).
 */
object IosApns {
    private const val TOKEN = "eri.apns.token"
    private const val ENVIRONMENT = "eri.apns.environment"
    private const val PENDING_LINK = "eri.push.pendingLink"
    private const val PENDING_DENY = "eri.push.pendingDeny"
    private const val PENDING_CHECKIN = "eri.push.pendingCheckin"       // {id, answer}: Sì / Rimanda tapped on a check-in
    private const val PENDING_ACKS = "eri.push.pendingAcks"             // "nid@epoch,nid@epoch": pushes the app saw, to confirm to the server
    private const val RECONCILE_IDS = "eri.push.unreadIds"              // "nid,nid": what Kotlin learned from the server, for Swift to apply
    private const val RECONCILE_BADGE = "eri.push.badge"
    private const val N_REQUEST_PERMISSION = "ERIPushRequestPermission" // Kotlin asks Swift to explain and ask (once)
    private const val N_TOKEN = "ERIApnsTokenChanged"
    private const val N_LINK = "ERIPushOpenLink"
    private const val N_DENY = "ERIPushDeny"
    private const val N_DENY_DONE = "ERIPushDenyDone"
    private const val N_CHECKIN = "ERIPushCheckin"
    private const val N_CHECKIN_DONE = "ERIPushCheckinDone"
    private const val N_ACK = "ERIPushAck"
    private const val N_ACK_DONE = "ERIPushAckDone"
    private const val N_RECONCILE = "ERIPushReconcile"                  // Swift asks (the app became active)
    private const val N_RECONCILED = "ERIPushReconciled"                // Kotlin answers

    private var started = false
    private val defaults get() = NSUserDefaults.standardUserDefaults

    /** The token the system gave this install, or null (permission refused, simulator, free Apple account). */
    fun currentToken(): ApnsToken? {
        val hex = defaults.stringForKey(TOKEN)?.takeIf { it.isNotBlank() } ?: return null
        return ApnsToken(hex, defaults.stringForKey(ENVIRONMENT) ?: "production")
    }

    private fun nowMs(): Long = (NSDate().timeIntervalSince1970 * 1000).toLong()

    private fun observe(name: String, block: () -> Unit) {
        NSNotificationCenter.defaultCenter.addObserverForName(name, null, NSOperationQueue.mainQueue) { _ -> block() }
    }

    private fun takeLink() {
        val link = defaults.stringForKey(PENDING_LINK) ?: return
        defaults.removeObjectForKey(PENDING_LINK)
        PushLinkInbox.post(link, nowMs())
    }

    /**
     * Starts once per process. [onLink]: where a tapped notification's link goes in an app with a router (ERI Brain);
     * null in an app whose screen reads [PushLinkInbox] itself (ERI Chat). [deny]: sends «Deny» for an approval.
     */
    fun start(
        scope: CoroutineScope,
        sync: ApnsSync,
        profiles: ProfileStore,
        onLink: ((String) -> Unit)?,
        deny: suspend (id: String, nonce: String) -> Unit,
        checkin: (suspend (id: String, answer: String) -> Unit)? = null,
        ack: (suspend (ids: List<String>) -> Unit)? = null,
        reconcile: (suspend () -> PushActions.Reconcile?)? = null,
    ) {
        if (started) return
        started = true
        val doorbell = MutableStateFlow(0)
        observe(N_TOKEN) { doorbell.value += 1 }
        observe(N_LINK) { takeLink() }
        observe(N_DENY) { scope.launch { runDeny(deny) } }
        if (checkin != null) {
            observe(N_CHECKIN) { scope.launch { runCheckin(checkin) } }
            scope.launch { runCheckin(checkin) }                 // an answer that launched the app cold
        }
        if (ack != null) {
            observe(N_ACK) { scope.launch { runAck(ack) } }
            scope.launch { runAck(ack) }
        }
        if (reconcile != null) observe(N_RECONCILE) { scope.launch { runReconcile(reconcile) } }
        takeLink()                                           // a tap that launched the app cold
        // Notifications are asked for only when they make sense: once a server profile exists, never on the very first start.
        scope.launch {
            profiles.state.first { it.active != null }
            delay(2_000)
            NSNotificationCenter.defaultCenter.postNotificationName(N_REQUEST_PERMISSION, null)
        }
        scope.launch { combine(profiles.state, doorbell) { _, _ -> }.collect { sync.sync(currentToken()) } }
        if (onLink != null) {
            scope.launch { PushLinkInbox.pending.filterNotNull().collect { PushLinkInbox.take(nowMs())?.let(onLink) } }
        }
        scope.launch { runDeny(deny) }                       // a Deny that launched the app cold
    }

    /** A «Sì» / «Rimanda» from a check-in notification (SPEC §792). A failure stays quiet: the check-in re-asks by itself. */
    private suspend fun runCheckin(answer: suspend (String, String) -> Unit) {
        val m = defaults.dictionaryForKey(PENDING_CHECKIN) ?: return
        defaults.removeObjectForKey(PENDING_CHECKIN)
        val id = m["id"] as? String
        val a = m["answer"] as? String
        try {
            if (id != null && a != null) answer(id, a)
        } catch (_: Exception) {
        } finally {
            NSNotificationCenter.defaultCenter.postNotificationName(N_CHECKIN_DONE, null)
        }
    }

    /** The pushes the app saw (foreground, tap, background wake): confirmed to the server for the delivery measure. */
    private suspend fun runAck(ack: suspend (List<String>) -> Unit) {
        val ids = (defaults.stringForKey(PENDING_ACKS) ?: "").split(',').filter { it.isNotBlank() }
        if (ids.isEmpty()) {
            NSNotificationCenter.defaultCenter.postNotificationName(N_ACK_DONE, null)
            return
        }
        defaults.removeObjectForKey(PENDING_ACKS)
        try {
            ack(ids)
        } catch (_: Exception) {
        } finally {
            NSNotificationCenter.defaultCenter.postNotificationName(N_ACK_DONE, null)
        }
    }

    /** The app became active: what is unread on the server, for Swift to take the read ones off the lock screen and set the badge. */
    private suspend fun runReconcile(reconcile: suspend () -> PushActions.Reconcile?) {
        val r = try { reconcile() } catch (_: Exception) { null } ?: return
        defaults.setObject(r.unreadIds.joinToString(","), forKey = RECONCILE_IDS)
        defaults.setInteger(r.badge.toLong(), forKey = RECONCILE_BADGE)
        NSNotificationCenter.defaultCenter.postNotificationName(N_RECONCILED, null)
    }

    private suspend fun runDeny(deny: suspend (String, String) -> Unit) {
        val m = defaults.dictionaryForKey(PENDING_DENY) ?: return
        defaults.removeObjectForKey(PENDING_DENY)
        val id = m["id"] as? String
        val nonce = m["nonce"] as? String
        try {
            if (id != null && nonce != null) deny(id, nonce)
        } catch (_: Exception) {
            // the request stays open in the app; nothing more to do from a lock-screen button
        } finally {
            NSNotificationCenter.defaultCenter.postNotificationName(N_DENY_DONE, null)
        }
    }
}
