package io.github.enricof64.eri.tasks.push

import android.util.Log
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.tasks.tasksContainer
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage as UpMessage

/** ERI Task's UnifiedPush receiver: endpoints, messages, errors (instance = profile id). */
class TasksPushService : PushService() {

    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val ctx = applicationContext
        ctx.tasksContainer.scope.launch {
            TasksPushManager.onNewEndpoint(ctx, instance, endpoint.url, endpoint.pubKeySet?.pubKey, endpoint.pubKeySet?.auth)
        }
    }

    override fun onMessage(message: UpMessage, instance: String) {
        val msg = PushMessage.parse(message.content.decodeToString())
        if (msg == null) {
            Log.i(TAG, "empty or unreadable message dropped (decrypted=${message.decrypted})")
            return
        }
        TasksNotifier.show(applicationContext, msg, instance, TasksPushManager.profileName(applicationContext, instance))
        // what the others changed: pull it now, so the tap finds it
        applicationContext.tasksContainer.activeSync()?.requestSoon()
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        Log.w(TAG, "UnifiedPush registration failed ($instance): $reason")
        TasksPushManager.onFailed(applicationContext, instance, reason.name)
    }

    override fun onUnregistered(instance: String) {
        TasksPushManager.onUnregistered(applicationContext, instance)
    }

    private companion object { const val TAG = "TasksPush" }
}
