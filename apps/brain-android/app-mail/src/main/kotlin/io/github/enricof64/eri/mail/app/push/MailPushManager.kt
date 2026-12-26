// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.push

import io.github.enricof64.eri.core.push.PushConfig
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.mail.app.mailContainer
import io.github.enricof64.eri.shared.push.PushApp

/**
 * ERI Mail's own UnifiedPush registration (the shared plumbing is :core:push): one instance per profile, registered on the server with
 * `app = "mail"`, so the «new mail» alert (a count, nothing else) arrives HERE. Off until the person switches it on in Settings; the
 * server falls back to Second Brain while this app is not registered.
 */
object MailPushManager : PushController({ ctx ->
    val app = ctx.mailContainer
    PushConfig(
        app = PushApp.MAIL, label = "ERI Mail", prefsName = "mail_push", logTag = "MailPush",
        profiles = app.profiles, http = app.http, scope = app.scope, deviceId = { app.deviceId },
    )
})
