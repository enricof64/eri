package io.github.enricof64.eri.notes.push

import android.util.Log
import io.github.enricof64.eri.notes.notesContainer
import io.github.enricof64.eri.notes.widget.NotesWidget
import io.github.enricof64.eri.shared.push.PushMessage
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage as UpMessage

/** ERI Note's UnifiedPush receiver: endpoints, messages, errors (instance = profile id). */
class NotesPushService : PushService() {

    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val ctx = applicationContext
        ctx.notesContainer.scope.launch {
            NotesPushManager.onNewEndpoint(ctx, instance, endpoint.url, endpoint.pubKeySet?.pubKey, endpoint.pubKeySet?.auth)
        }
    }

    override fun onMessage(message: UpMessage, instance: String) {
        val ctx = applicationContext
        val msg = PushMessage.parse(message.content.decodeToString())
        if (msg == null) {
            Log.i(TAG, "empty or unreadable message dropped (decrypted=${message.decrypted})")
            return
        }
        if (NotesPushAction.of(msg.type) == NotesPushAction.NOTIFY) {
            NotesNotifier.show(ctx, msg, instance, NotesPushManager.profileName(ctx, instance))
        }
        // what changed elsewhere: pull it now (the widget redraws after the sync)
        ctx.notesContainer.activeSync()?.requestSoon()
        ctx.notesContainer.scope.launch { NotesWidget.refresh(ctx) }
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        Log.w(TAG, "UnifiedPush registration failed ($instance): $reason")
        NotesPushManager.onFailed(applicationContext, instance, reason.name)
    }

    override fun onUnregistered(instance: String) {
        NotesPushManager.onUnregistered(applicationContext, instance)
    }

    private companion object { const val TAG = "NotesPush" }
}
