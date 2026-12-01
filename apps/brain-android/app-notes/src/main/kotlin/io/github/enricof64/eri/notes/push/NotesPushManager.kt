// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.push

import io.github.enricof64.eri.core.push.PushConfig
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.notes.notesContainer
import io.github.enricof64.eri.shared.push.PushApp

/**
 * ERI Note's own UnifiedPush registration (SPEC §26.1, §185): one instance
 * per profile, registered on the server with `app = "notes"` and the
 * profile's token, so notifications about notes arrive HERE instead of in
 * ERI Brain (the server falls back to ERI Brain while this is off).
 * The logic is shared (:core:push).
 */
object NotesPushManager : PushController({ ctx ->
    val app = ctx.notesContainer
    PushConfig(
        app = PushApp.NOTES, label = "ERI Note", prefsName = "notes_push", logTag = "NotesPush",
        profiles = app.profiles, http = app.http, scope = app.scope, deviceId = { app.deviceId },
    )
})
