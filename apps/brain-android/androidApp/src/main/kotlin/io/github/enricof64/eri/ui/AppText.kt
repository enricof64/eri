// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import android.content.Context
import androidx.annotation.PluralsRes
import androidx.annotation.StringRes

/**
 * Localised strings for code that has no Compose scope or Context at hand (view models, formatters).
 * [install] runs in `BrainApplication.attachBaseContext`; the application context follows the app's locale.
 */
object AppText {
    @Volatile private var app: Context? = null

    fun install(context: Context) { app = context.applicationContext ?: context }

    fun s(@StringRes id: Int, vararg args: Any): String =
        app?.getString(id, *args) ?: error("AppText.install was not called") // i18n-ok: programming error

    fun n(@PluralsRes id: Int, quantity: Int, vararg args: Any): String =
        app?.resources?.getQuantityString(id, quantity, *args) ?: error("AppText.install was not called") // i18n-ok: programming error
}
