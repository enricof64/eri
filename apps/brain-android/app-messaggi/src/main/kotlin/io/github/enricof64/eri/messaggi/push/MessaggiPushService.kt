// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import android.util.Log
import io.github.enricof64.eri.messaggi.messaggiContainer
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage

/**
 * ERI Messaggi's UnifiedPush receiver. Deliberately NOT `:core:push`'s `AppPushService`: that
 * base class hands every message to the brain-assist family's `PushMessage.parse`
 * (`{title, body, deep_link, ...}`), which would decode Synapse's own payload — neither field
 * present — as "empty or unreadable" and silently drop it (see [PushGatewayPayload]'s doc for
 * the actual wire shape). Only the Service/receiver *shape* is the same as the other apps'.
 */
class MessaggiPushService : PushService() {
    private val tag = "MessaggiPush"

    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val ctx = applicationContext
        ctx.messaggiContainer.scope.launch { MessaggiPushManager.onNewEndpoint(ctx, endpoint.url) }
    }

    override fun onMessage(message: PushMessage, instance: String) {
        // Synapse -> ntfy's Matrix gateway is plain HTTPS server-to-server, not Web Push: this
        // instance was never given encryption keys, so `decrypted == false` is the EXPECTED case
        // here (unlike the brain-assist family's own encrypted messages) — logged once to make
        // that visible instead of assumed.
        Log.i(tag, "push received (decrypted=${message.decrypted})")
        val notification = PushGatewayPayload.parse(message.content.decodeToString())
        if (notification == null) {
            Log.i(tag, "badge-only or unreadable push: nothing to show")
            return
        }
        val ctx = applicationContext
        ctx.messaggiContainer.scope.launch { MessaggiNotifier.show(ctx, notification) }
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        Log.w(tag, "UnifiedPush registration failed: $reason")
        MessaggiPushManager.onFailed(applicationContext, reason.name)
    }

    override fun onUnregistered(instance: String) {
        Log.i(tag, "instance $instance unregistered by the distributor")
        MessaggiPushManager.onUnregistered(applicationContext)
    }
}
