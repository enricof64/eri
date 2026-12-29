// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app.push

import io.github.enricof64.eri.core.push.AppPushService
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushMessage

/** ERI Finance's UnifiedPush receiver (the plumbing is in [AppPushService]). Not exported. */
class FinancePushService : AppPushService() {
    override val push: PushController get() = FinancePushManager
    override val logTag = "FinancePush"

    override fun onPush(msg: PushMessage, instance: String) {
        FinanceNotifier.show(applicationContext, msg)
    }
}
