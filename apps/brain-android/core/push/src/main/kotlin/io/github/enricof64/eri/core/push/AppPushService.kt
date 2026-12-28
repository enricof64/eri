// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.push

import android.util.Log
import io.github.enricof64.eri.shared.push.NotificationSweep
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.PushSyncPolicy
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage as UpMessage

/**
 * Base of every app's UnifiedPush receiver (instance = profile id): new
 * endpoints go to the app's [PushController], messages are parsed and handed
 * to [onPush]. Each app keeps its own subclass (its manifest names it).
 * Network work runs in the app's scope: the service may be unbound as soon
 * as a callback returns.
 */
abstract class AppPushService : PushService() {
    protected abstract val push: PushController
    protected abstract val logTag: String

    /** A parsed server message for [instance] (the profile that received it). */
    protected abstract fun onPush(msg: PushMessage, instance: String)

    /**
     * The assistant ringing the person (`type` = `urgent_call`, docs/operate/urgent-call.md). Only ERI Chat takes calls; every other
     * app ignores them, so a call never turns into a plain notification. [decrypted]: it arrived through the encrypted channel.
     */
    protected open fun onUrgentCall(msg: PushMessage, instance: String, decrypted: Boolean) {
        Log.i(logTag, "urgent call push ignored: this app does not take calls")
    }

    /**
     * The assistant phoning the person (`type` = `incoming_assistant_call`, SPEC 1006). Only ERI Phone takes these (the server rings only
     * registrations of the app `phone`); every other app ignores them, so a call never turns into a plain notification.
     */
    protected open fun onAssistantCall(msg: PushMessage, instance: String, decrypted: Boolean) {
        Log.i(logTag, "assistant call push ignored: this app does not take calls")
    }

    /** The text stored as the profile's error when the distributor refuses a registration. */
    protected open fun failureText(reason: FailedReason): String = reason.name

    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val ctx = applicationContext
        push.scope(ctx).launch {
            push.onNewEndpoint(ctx, instance, endpoint.url, endpoint.pubKeySet?.pubKey, endpoint.pubKeySet?.auth)
        }
    }

    override fun onMessage(message: UpMessage, instance: String) {
        // The instance registered encryption keys, so the server always encrypts: a clear message is not from it.
        if (!PushSyncPolicy.acceptMessage(message.decrypted, push.hasKeys(applicationContext, instance))) {
            Log.w(logTag, "unencrypted message dropped for an instance that registered keys")
            return
        }
        val msg = PushMessage.parse(message.content.decodeToString())
        if (msg == null) {
            Log.i(logTag, "empty or unreadable message dropped (decrypted=${message.decrypted})")
            return
        }
        if (msg.type == "dismiss") {
            // read on another device (SPEC §775): the ids are in the body; only what carries an archive id is touched
            dismissRead(applicationContext, msg.body)
            return
        }
        if (msg.type == "urgent_call") {
            // a call is never a notification of the generic path: the app that takes calls overrides this, the others drop it
            onUrgentCall(msg, instance, message.decrypted)
            return
        }
        if (msg.type == "incoming_assistant_call") {
            onAssistantCall(msg, instance, message.decrypted)
            return
        }
        onPush(msg, instance)
        // the delivery measure (SPEC §775): this phone got it. Data pushes carry no archive id.
        val nid = msg.notificationId
        if (nid != null && msg.type != "refresh") {
            val ctx = applicationContext
            push.scope(ctx).launch { push.ackReceived(ctx, instance, listOf(nid)) }
        }
    }

    /** Removes from the drawer the notifications of the archive rows listed in [ids] (comma separated). */
    protected open fun dismissRead(ctx: android.content.Context, ids: String) {
        val set = ids.split(',').map { it.trim() }.filter { it.isNotEmpty() }.toSet()
        if (set.isEmpty()) return
        val n = AppNotifications.sweep(ctx) { NotificationSweep.archiveRead(it, set, Long.MAX_VALUE) }
        Log.i(logTag, "dismissed $n notification(s) read on another device")
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        Log.w(logTag, "UnifiedPush registration failed ($instance): $reason")
        push.onFailed(applicationContext, instance, failureText(reason))
    }

    override fun onUnregistered(instance: String) {
        Log.i(logTag, "instance $instance unregistered by the distributor")
        push.onUnregistered(applicationContext, instance)
    }
}
