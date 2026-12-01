// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import android.content.Context
import io.github.enricof64.eri.chat.conversation.PendingClockTimer
import io.github.enricof64.eri.chat.conversation.PendingClockTimerStore
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.builtins.ListSerializer

/**
 * The deferred Clock timers of a profile (SPEC §33.4), on the device: they
 * survive the process being killed in the background, so the «tap to start»
 * notification still works. Only ids, labels and end times.
 */
class PrefsPendingClockTimerStore(context: Context, profileId: String) : PendingClockTimerStore {
    private val prefs = context.getSharedPreferences(
        "chat-clock-timers-" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_"), Context.MODE_PRIVATE,
    )
    private val serializer = ListSerializer(PendingClockTimer.serializer())

    override fun load(): List<PendingClockTimer> =
        prefs.getString(KEY, null)?.let { runCatching { BrainJson.decodeFromString(serializer, it) }.getOrNull() }
            ?: emptyList()

    override fun save(timers: List<PendingClockTimer>) {
        prefs.edit().apply { if (timers.isEmpty()) remove(KEY) else putString(KEY, BrainJson.encodeToString(serializer, timers)) }.apply()
    }

    private companion object { const val KEY = "pending" }
}
