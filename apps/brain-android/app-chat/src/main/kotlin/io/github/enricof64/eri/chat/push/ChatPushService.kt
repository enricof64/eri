package io.github.enricof64.eri.chat.push

import android.util.Log
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.shared.push.PushMessage
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage as UpMessage

/** ERI Chat's UnifiedPush receiver: endpoints, messages, errors (instance = profile id). */
class ChatPushService : PushService() {

    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val ctx = applicationContext
        ctx.chatContainer.appScope.launch {
            ChatPushManager.onNewEndpoint(ctx, instance, endpoint.url, endpoint.pubKeySet?.pubKey, endpoint.pubKeySet?.auth)
        }
    }

    override fun onMessage(message: UpMessage, instance: String) {
        val msg = PushMessage.parse(message.content.decodeToString())
        if (msg == null) {
            Log.i(TAG, "empty or unreadable message dropped (decrypted=${message.decrypted})")
            return
        }
        ChatNotifier.show(applicationContext, msg, instance, ChatPushManager.profileName(applicationContext, instance))
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        Log.w(TAG, "UnifiedPush registration failed ($instance): $reason")
        ChatPushManager.onFailed(applicationContext, instance, reason.name)
    }

    override fun onUnregistered(instance: String) {
        ChatPushManager.onUnregistered(applicationContext, instance)
    }

    private companion object { const val TAG = "ChatPush" }
}
