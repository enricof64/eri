// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.push

import io.github.enricof64.eri.core.push.AppPushService
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.tasks.tasksContainer

/** ERI Task's UnifiedPush receiver (the plumbing is in [AppPushService]). */
class TasksPushService : AppPushService() {
    override val push: PushController get() = TasksPushManager
    override val logTag = "TasksPush"

    override fun onPush(msg: PushMessage, instance: String) {
        TasksNotifier.show(applicationContext, msg, instance, TasksPushManager.profileName(applicationContext, instance))
        // what the others changed: pull it now, so the tap finds it
        applicationContext.tasksContainer.activeSync()?.requestSoon()
    }
}
