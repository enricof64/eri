// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import android.content.Context
import io.github.enricof64.eri.chat.conversation.ChatPrefsStore

/** The device copy of the user's chat preferences (SPEC §37.3), one preferences file per profile. */
class PrefsChatPrefsStore(context: Context, profileId: String) : ChatPrefsStore {
    private val prefs = context.getSharedPreferences(
        "chat-prefs-" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_"), Context.MODE_PRIVATE,
    )

    override fun showThinking(): Boolean? =
        if (prefs.contains(SHOW_THINKING)) prefs.getBoolean(SHOW_THINKING, true) else null

    override fun setShowThinking(on: Boolean) {
        prefs.edit().putBoolean(SHOW_THINKING, on).apply()
    }

    private companion object {
        const val SHOW_THINKING = "show_thinking"
    }
}
