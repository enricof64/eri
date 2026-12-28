// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.push

import io.github.enricof64.eri.core.push.AppPushService
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushMessage
import kotlinx.coroutines.launch

/** ERI Mail's UnifiedPush receiver (the plumbing is in [AppPushService]). */
class MailPushService : AppPushService() {
    override val push: PushController get() = MailPushManager
    override val logTag = "MailPush"

    override fun onPush(msg: PushMessage, instance: String) {
        val ctx = applicationContext
        val count = MailAlertLogic.count(msg.body)
        val mailbox = MailPreviewLogic.mailboxOf(msg.deepLink)
        // the push is a wake-up: the preview is fetched by this phone, from the server, with its own token (never carried by the push)
        push.scope(ctx).launch { MailPreviewFetcher.run(ctx, mailbox, count) }
    }
}
