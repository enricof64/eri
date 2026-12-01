// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import android.content.Context
import io.github.enricof64.eri.chat.conversation.ReasoningStore

/** The «Reason» toggle of each conversation, one preferences file per profile (device-local). */
class PrefsReasoningStore(context: Context, profileId: String) : ReasoningStore {
    private val prefs = context.getSharedPreferences(
        "chat-reason-" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_"), Context.MODE_PRIVATE,
    )

    override fun get(conversationId: String): Boolean? =
        if (prefs.contains(conversationId)) prefs.getBoolean(conversationId, false) else null

    override fun set(conversationId: String, on: Boolean) {
        prefs.edit().putBoolean(conversationId, on).apply()
    }

    override fun level(conversationId: String): String? {
        val key = "level:" + conversationId
        return if (prefs.contains(key)) prefs.getString(key, null) else null
    }

    override fun setLevel(conversationId: String, level: String) {
        val key = "level:" + conversationId
        prefs.edit().putString(key, level).apply()
    }

    override fun allLevels(): List<String> =
        prefs.all.entries
            .filter { it.key.startsWith("level:") && it.value is String }
            .mapNotNull { it.value as? String }

    override fun levelMigrated(): Boolean =
        prefs.getBoolean("_migrated_level", false)

    override fun setLevelMigrated() {
        prefs.edit().putBoolean("_migrated_level", true).apply()
    }
}
