// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.push

import io.github.enricof64.eri.core.push.AppPushService
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushMessage

/** ERI Chat's UnifiedPush receiver (the plumbing is in [AppPushService]). */
class ChatPushService : AppPushService() {
    override val push: PushController get() = ChatPushManager
    override val logTag = "ChatPush"

    override fun onPush(msg: PushMessage, instance: String) {
        ChatNotifier.show(applicationContext, msg, instance, ChatPushManager.profileName(applicationContext, instance))
    }
}
