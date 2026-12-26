// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.push

import io.github.enricof64.eri.core.push.AppPushService
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushMessage

/** ERI Mail's UnifiedPush receiver (the plumbing is in [AppPushService]). */
class MailPushService : AppPushService() {
    override val push: PushController get() = MailPushManager
    override val logTag = "MailPush"

    override fun onPush(msg: PushMessage, instance: String) {
        MailNotifier.show(applicationContext, MailAlertLogic.count(msg.body))
    }
}
