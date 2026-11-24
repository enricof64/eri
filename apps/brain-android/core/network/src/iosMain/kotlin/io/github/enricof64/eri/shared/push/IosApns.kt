package io.github.enricof64.eri.shared.push

import io.github.enricof64.eri.shared.profile.ProfileStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.filterNotNull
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
    private const val N_TOKEN = "ERIApnsTokenChanged"
    private const val N_LINK = "ERIPushOpenLink"
    private const val N_DENY = "ERIPushDeny"
    private const val N_DENY_DONE = "ERIPushDenyDone"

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
    ) {
        if (started) return
        started = true
        val doorbell = MutableStateFlow(0)
        observe(N_TOKEN) { doorbell.value += 1 }
        observe(N_LINK) { takeLink() }
        observe(N_DENY) { scope.launch { runDeny(deny) } }
        takeLink()                                           // a tap that launched the app cold
        scope.launch { combine(profiles.state, doorbell) { _, _ -> }.collect { sync.sync(currentToken()) } }
        if (onLink != null) {
            scope.launch { PushLinkInbox.pending.filterNotNull().collect { PushLinkInbox.take(nowMs())?.let(onLink) } }
        }
        scope.launch { runDeny(deny) }                       // a Deny that launched the app cold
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
