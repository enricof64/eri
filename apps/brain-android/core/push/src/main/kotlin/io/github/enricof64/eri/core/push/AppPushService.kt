package io.github.enricof64.eri.core.push

import android.util.Log
import io.github.enricof64.eri.shared.push.PushMessage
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

    /** The text stored as the profile's error when the distributor refuses a registration. */
    protected open fun failureText(reason: FailedReason): String = reason.name

    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val ctx = applicationContext
        push.scope(ctx).launch {
            push.onNewEndpoint(ctx, instance, endpoint.url, endpoint.pubKeySet?.pubKey, endpoint.pubKeySet?.auth)
        }
    }

    override fun onMessage(message: UpMessage, instance: String) {
        val msg = PushMessage.parse(message.content.decodeToString())
        if (msg == null) {
            Log.i(logTag, "empty or unreadable message dropped (decrypted=${message.decrypted})")
            return
        }
        onPush(msg, instance)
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
