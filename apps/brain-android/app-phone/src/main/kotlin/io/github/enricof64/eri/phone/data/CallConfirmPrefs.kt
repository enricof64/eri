// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** «Confirm before calling from Recents» (this phone only, off by default: a tap calls at once). */
class CallConfirmPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_recents", Context.MODE_PRIVATE)
    private val _on = MutableStateFlow(prefs.getBoolean(K, false))
    val on: StateFlow<Boolean> = _on.asStateFlow()
    fun set(v: Boolean) { prefs.edit { putBoolean(K, v) }; _on.value = v }
    private companion object { const val K = "confirm_call" }
}
