// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.push

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.mail.InboxFilter
import io.github.enricof64.eri.mail.NativeMailBackend
import io.github.enricof64.eri.mail.app.mailContainer
import io.github.enricof64.eri.mail.app.sync.MailAlertPrefs
import kotlinx.coroutines.withTimeoutOrNull

/**
 * The wake-up push arrived: build the notification. With the preview on, this phone asks the server for the unread mail of that mailbox
 * (its own request, its own token) and shows sender, subject and first line; on any failure, and when the preview is off, it shows the count
 * only. Nothing from a mail is logged.
 */
object MailPreviewFetcher {
    private const val TAG = "MailPush"
    private const val TIMEOUT_MS = 15_000L

    suspend fun run(ctx: Context, mailbox: String?, count: Int?) {
        if (!MailNotifier.canNotify(ctx)) { Log.i(TAG, "notification dropped: no permission or notifications off"); return }
        if (!MailAlertPrefs(ctx).showPreview) { MailNotifier.show(ctx, count); return }
        val shown = try { withTimeoutOrNull(TIMEOUT_MS) { preview(ctx, mailbox, count) } ?: false } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) {
            Log.i(TAG, "preview not fetched: ${e::class.java.simpleName}")
            false
        }
        if (!shown) MailNotifier.show(ctx, count)
    }

    private suspend fun preview(ctx: Context, mailbox: String?, count: Int?): Boolean {
        val app = ctx.mailContainer
        val profile = app.profiles.state.value.active ?: return false
        val token = app.profiles.token(profile.id) ?: return false
        val backend = NativeMailBackend(profile.serverUrl, token, app.http)
        val page = backend.inbox(InboxFilter(accounts = listOfNotNull(mailbox), unreadOnly = true), null, limit = 20)
        val picked = MailPreviewLogic.pick(page.items, count)
        if (picked.isEmpty()) return false
        // an older server names no mailbox: group by the mailbox each conversation lives in
        var any = false
        for ((box, items) in picked.groupBy { it.mailbox.id }) {
            if (box.isBlank()) continue
            val writable = runCatching { backend.mailboxes().firstOrNull { it.id == box }?.canWrite }.getOrNull() ?: false
            MailNotifier.showPreviews(ctx, box, items.first().mailbox.label, items, MailPreviewLogic.more(count, picked.size).takeIf { mailbox != null } ?: 0, writable)
            any = true
        }
        return any
    }
}
