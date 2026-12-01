// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context

/** The in-app Google re-link is an EXPERIMENT (SPEC §352): off by default, switched on from
 * Settings › Links. While off, «Ricollega» only explains the computer route. */
class RelinkPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_relink", Context.MODE_PRIVATE)
    var inAppEnabled: Boolean
        get() = prefs.getBoolean(KEY, false)
        set(value) { prefs.edit().putBoolean(KEY, value).apply() }

    private companion object { const val KEY = "in_app_enabled" }
}
