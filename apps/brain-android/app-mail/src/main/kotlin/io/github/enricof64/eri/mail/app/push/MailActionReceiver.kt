// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.push

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationManagerCompat
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mail.NativeMailBackend
import io.github.enricof64.eri.mail.OutOp
import io.github.enricof64.eri.mail.app.mailContainer
import io.github.enricof64.eri.shared.nav.MailLink
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * The buttons of a new-mail notification (Mark read, Archive). Not exported: only a PendingIntent of this app reaches it. It applies the
 * change on the server for that one conversation and removes the notification; a failure leaves the notification where it is, so the person
 * can retry or open the message. The ids in the intent are opaque; nothing from the message is in it.
 */
class MailActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val op = when (intent.action) { ACTION_READ -> MailOp.READ; ACTION_ARCHIVE -> MailOp.ARCHIVE; else -> return }
        val mailbox = intent.getStringExtra(EXTRA_MAILBOX)?.takeIf(MailLink::isValidId) ?: return
        val cid = intent.getStringExtra(EXTRA_CID)?.takeIf(MailLink::isValidId) ?: return
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                val ok = withTimeoutOrNull(20_000) { apply(context.applicationContext, mailbox, cid, op) } ?: false
                if (ok) NotificationManagerCompat.from(context).cancel(MailPreviewLogic.notificationId(mailbox, cid))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w("MailPush", "action ${op.wire} failed: ${e::class.java.simpleName}")
            } finally {
                pending.finish()
            }
        }
    }

    private suspend fun apply(ctx: Context, mailbox: String, cid: String, op: MailOp): Boolean {
        val app = ctx.mailContainer
        val profile = app.profiles.state.value.active ?: return false
        val token = app.profiles.token(profile.id) ?: return false
        val backend = NativeMailBackend(profile.serverUrl, token, app.http)
        val ids = backend.conversation(mailbox, cid).messages.let { m -> if (op == MailOp.READ) m.filter { !it.seen } else m }.map { it.id }
        if (ids.isEmpty()) return true
        val r = backend.actions(mailbox, listOf(OutOp(op, ids)), "n-" + op.wire + "-" + kotlin.random.Random.nextLong().toULong().toString(16))
        return r.failed.isEmpty()
    }

    companion object {
        const val ACTION_READ = "io.github.enricof64.eri.mail.NOTIF_READ"
        const val ACTION_ARCHIVE = "io.github.enricof64.eri.mail.NOTIF_ARCHIVE"
        const val EXTRA_MAILBOX = "mailbox"
        const val EXTRA_CID = "cid"
    }
}
