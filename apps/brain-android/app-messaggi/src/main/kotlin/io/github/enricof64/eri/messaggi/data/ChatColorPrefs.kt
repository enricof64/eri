// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.edit
import io.github.enricof64.eri.messaggi.ui.ChatColorPreset
import io.github.enricof64.eri.messaggi.ui.ChatColorPresets

/** Which bubble-colour preset is in force (SPEC §411): a local appearance choice, never uploaded. Observable by Compose. */
class ChatColorPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_appearance", Context.MODE_PRIVATE)
    private var current by mutableStateOf(ChatColorPresets.byId(prefs.getString(KEY, null)))

    var preset: ChatColorPreset
        get() = current
        set(value) {
            current = value
            prefs.edit { putString(KEY, value.id) }
        }

    private companion object { const val KEY = "chat_color_preset" }
}
