// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.push

import io.github.enricof64.eri.core.push.PushConfig
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushApp
import io.github.enricof64.eri.tasks.tasksContainer

/**
 * ERI Task's own UnifiedPush registration (SPEC §4.A.3, §36.9): one instance
 * per profile, registered on the server with `app = "tasks"` and the
 * profile's token, so shared-list notifications arrive HERE instead of in
 * Second Brain (the server falls back to Second Brain while this is off).
 * The logic is shared (:core:push).
 */
object TasksPushManager : PushController({ ctx ->
    val app = ctx.tasksContainer
    PushConfig(
        app = PushApp.TASKS, label = "ERI Task", prefsName = "tasks_push", logTag = "TasksPush",
        profiles = app.profiles, http = app.http, scope = app.scope, deviceId = { app.deviceId },
    )
})
