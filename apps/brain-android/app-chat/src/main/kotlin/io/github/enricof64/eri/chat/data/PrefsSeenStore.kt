// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import android.content.Context
import io.github.enricof64.eri.chat.history.SeenStore

/**
 * Last-seen times of the conversations ("unread" dots), one preferences file
 * per profile. Only the device knows them: they are a per-device convenience,
 * not something the server tracks.
 */
class PrefsSeenStore(context: Context, profileId: String) : SeenStore {
    private val prefs = context.getSharedPreferences(
        "chat-seen-" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_"), Context.MODE_PRIVATE,
    )

    override val baseline: Double = prefs.getString(KEY_BASELINE, null)?.toDoubleOrNull()
        ?: (System.currentTimeMillis() / 1000.0).also { prefs.edit().putString(KEY_BASELINE, it.toString()).apply() }

    override fun all(): Map<String, Double> = prefs.all.mapNotNull { (k, v) ->
        if (k == KEY_BASELINE) null else (v as? String)?.toDoubleOrNull()?.let { k to it }
    }.toMap()

    override fun markSeen(id: String, at: Double) {
        val cur = prefs.getString(id, null)?.toDoubleOrNull() ?: 0.0
        if (at > cur) prefs.edit().putString(id, at.toString()).apply()
    }

    private companion object {
        const val KEY_BASELINE = "__baseline"
    }
}
