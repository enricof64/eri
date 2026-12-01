// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import android.content.Context
import io.github.enricof64.eri.chat.conversation.OutboxEntry
import io.github.enricof64.eri.chat.conversation.OutboxStore
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.builtins.ListSerializer

/**
 * The messages of a profile sent but not yet stored by the server (SPEC
 * §16.8.1), on the device: they survive the process being killed in the
 * background. Each one is removed as soon as the conversation shows it (the
 * app's backup is disabled, like the chat cache that holds the same text).
 */
class PrefsOutboxStore(context: Context, profileId: String) : OutboxStore {
    private val prefs = context.getSharedPreferences(
        "chat-outbox-" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_"), Context.MODE_PRIVATE,
    )
    private val serializer = ListSerializer(OutboxEntry.serializer())

    override fun load(): List<OutboxEntry> =
        prefs.getString(KEY, null)?.let { runCatching { BrainJson.decodeFromString(serializer, it) }.getOrNull() }
            ?: emptyList()

    override fun save(entries: List<OutboxEntry>) {
        // apply(): Android flushes pending writes before the activity stops, so a
        // message sent right before leaving the app is on disk when it is killed
        prefs.edit().apply { if (entries.isEmpty()) remove(KEY) else putString(KEY, BrainJson.encodeToString(serializer, entries)) }.apply()
    }

    private companion object { const val KEY = "pending" }
}
