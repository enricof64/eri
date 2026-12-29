// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app.push

import io.github.enricof64.eri.core.push.PushConfig
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.finance.app.financeContainer
import io.github.enricof64.eri.shared.push.PushApp

/**
 * ERI Finance's own UnifiedPush registration (the shared plumbing is :core:push): one instance per profile, registered on the server with
 * `app = "finance"`, so this app's alerts (budget, tax deadline, sync problem: a kind and a count) arrive HERE and nowhere else.
 */
object FinancePushManager : PushController({ ctx ->
    val app = ctx.financeContainer
    PushConfig(
        app = PushApp.FINANCE, label = "ERI Finance", prefsName = "finance_push", logTag = "FinancePush",
        profiles = app.profiles, http = app.http, scope = app.scope, deviceId = { app.deviceId },
    )
})
