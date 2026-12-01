// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.RemoteInput
import io.github.enricof64.eri.messaggi.messaggiContainer
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * "Segna come letto" / "Risposta rapida" on a Matrix push notification (Element comparison,
 * [MessaggiNotifier]'s own class doc) — acts without ever opening the app, same pattern as
 * [io.github.enricof64.eri.core.push.BaseApprovalDenyReceiver]/[io.github.enricof64.eri.calls.
 * CallUndoReceiver] elsewhere in this family: `goAsync()` to keep the process alive past
 * `onReceive` returning, the actual work on [io.github.enricof64.eri.messaggi.MessaggiContainer.
 * scope] (this receiver is NOT exported — [android.content.Intent]s only ever arrive from this
 * app's own `PendingIntent`s, see `AndroidManifest.xml`), `finish()` in a `finally` so a slow or
 * unreachable homeserver never leaks the broadcast lease. Each network call carries its OWN
 * [withTimeoutOrNull] ([ACTION_TIMEOUT_MS]) rather than one `withTimeout` around the whole
 * handler: wrapping the whole thing would also cancel the FAILURE re-post
 * ([MessaggiNotifier.showQuickReplyFailed]) the moment the send itself times out, leaving the
 * RemoteInput spinner stuck with nothing ever shown — exactly what the task rules out.
 *
 * All the actual decision-making ([MessaggiNotifier.notificationActionFrom]/
 * [MessaggiNotifier.dispatch]/[MessaggiNotifier.sendQuickReply]) is pure/testable-with-fakes and
 * lives on [MessaggiNotifier] instead of here, for the same "pure core + thin Android wrapper"
 * reason [MessaggiNotifier.notificationBodyFor]/`resolve` already split that way: extracting a
 * [RemoteInput] result from an [Intent] touches real Android framework classes this module
 * cannot construct in a plain JVM unit test (no Robolectric — see that object's class doc), so
 * this `onReceive` does only that extraction, then hands off plain values.
 */
class MessaggiNotificationActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        // «Copia codice»: a clipboard write needs no network and no coroutine, so it skips `goAsync()` altogether.
        if (intent.action == MessaggiNotifier.ACTION_COPY_CODE) {
            val copy = MessaggiNotifier.notificationActionFrom(
                action = intent.action,
                roomId = intent.getStringExtra(MessaggiNotifier.EXTRA_ROOM_ID),
                lastEventId = null,
                replyText = null,
                code = intent.getStringExtra(MessaggiNotifier.EXTRA_OTP_CODE),
            ) as? MessaggiNotifier.NotificationAction.CopyCode ?: return
            OtpClipboard.copy(context, copy.code)
            return
        }
        val replyText = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(MessaggiNotifier.KEY_QUICK_REPLY)?.toString()
        val action = MessaggiNotifier.notificationActionFrom(
            action = intent.action,
            roomId = intent.getStringExtra(MessaggiNotifier.EXTRA_ROOM_ID),
            lastEventId = intent.getStringExtra(MessaggiNotifier.EXTRA_EVENT_ID),
            replyText = replyText,
        ) ?: return

        val pending = goAsync()
        val ctx = context.applicationContext
        ctx.messaggiContainer.scope.launch {
            try {
                MessaggiNotifier.dispatch(
                    action,
                    onMarkRead = { roomId, lastEventId -> handleMarkRead(ctx, roomId, lastEventId) },
                    onReply = { roomId, text, lastEventId -> handleQuickReply(ctx, roomId, text, lastEventId) },
                )
            } finally {
                pending.finish()
            }
        }
    }

    /** Sends the actual `m.read` receipt straight through [io.github.enricof64.eri.messaggi.data.
     * MatrixApi.sendReadReceipt] — deliberately NOT [io.github.enricof64.eri.messaggi.data.
     * MatrixSyncEngine.markRead] (see [MessaggiNotifier]'s `markAsReadAction`'s own doc: that one
     * silently no-ops with no running sync accumulator, the expected state for a process just
     * woken from nothing by this very broadcast). [lastEventId] is only ever absent for a
     * notification that predates this round's "mark as read" button (no event id extra to
     * carry) — nothing to receipt for in that case, so this just clears the notification, same as
     * before this feature existed. Also opportunistically nudges
     * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.markRead] in case sync IS already
     * running (keeps the in-memory room list / any manual "mark unread" flag in sync too) — best
     * effort, failure/no-op is fine either way, [MessaggiNotifier.cancelFor] below is what
     * actually matters for the visible result. */
    private suspend fun handleMarkRead(context: Context, roomId: String, lastEventId: String?) {
        val container = context.messaggiContainer
        val account = container.session.current()
        val token = container.session.accessToken()
        if (account != null && token != null && lastEventId != null) {
            withTimeoutOrNull(ACTION_TIMEOUT_MS) {
                runCatching { container.api.sendReadReceipt(account.homeserverUrl, token, roomId, lastEventId) }
                    .onFailure { Log.w(TAG, "mark-as-read receipt for $roomId: ${it.message}") }
            }
        }
        runCatching { container.engine.markRead(roomId) }
        MessaggiNotifier.cancelFor(context, roomId)
    }

    /** Sends through [io.github.enricof64.eri.messaggi.data.MatrixApi.sendText] directly — same
     * reasoning as [handleMarkRead]: [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.send]
     * silently returns with NOTHING sent when there is no session/token (`?: return`, meant for a
     * UI call site that already gates on being signed in), which must not be mistaken for
     * success here. [MessaggiNotifier.sendQuickReply] is the actual pure-ish core (bounded by
     * [ACTION_TIMEOUT_MS], never mistaking "not signed in" for "sent" either — a `null` `send`
     * lambda below). */
    private suspend fun handleQuickReply(context: Context, roomId: String, text: String, lastEventId: String?) {
        val container = context.messaggiContainer
        val account = container.session.current()
        val token = container.session.accessToken()
        val send: (suspend () -> String)? = if (account != null && token != null) {
            { container.api.sendText(account.homeserverUrl, token, roomId, text).eventId }
        } else {
            null
        }
        when (val outcome = MessaggiNotifier.sendQuickReply(send, ACTION_TIMEOUT_MS)) {
            is MessaggiNotifier.ReplyOutcome.Sent -> MessaggiNotifier.showQuickReplySent(context, roomId, text, outcome.eventId)
            is MessaggiNotifier.ReplyOutcome.Failed -> {
                Log.w(TAG, "quick reply to $roomId failed or timed out")
                MessaggiNotifier.showQuickReplyFailed(context, roomId, text, lastEventId)
            }
        }
    }

    private companion object {
        const val TAG = "MessaggiPush"
        const val ACTION_TIMEOUT_MS = 8_000L
    }
}
