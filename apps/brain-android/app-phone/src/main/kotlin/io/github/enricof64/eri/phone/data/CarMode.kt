// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.app.UiModeManager
import android.content.Context
import android.content.res.Configuration

/**
 * SPEC §189.31: the phone is in car mode (Android Auto, or a car launcher). In Android Auto,
 * Telecom binds Android Auto's own in-call UI instead of the default dialer's, so ERI is not
 * even bound; with any other car mode ERI stays bound and must stay out of the way: no screen
 * of its own (G21), no full-screen or heads-up alert, no audio routing of its own.
 */
object CarMode {
    fun active(context: Context): Boolean = runCatching {
        context.getSystemService(UiModeManager::class.java)?.currentModeType == Configuration.UI_MODE_TYPE_CAR
    }.getOrDefault(false)
}
