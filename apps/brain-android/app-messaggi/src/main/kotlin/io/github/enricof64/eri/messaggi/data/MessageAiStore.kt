// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer

/** A transcript and/or summary already produced for one message (what «Trascrivi»/«Riassumi» returned). */
@Serializable
data class StoredAiResult(val transcript: String? = null, val summary: String? = null)

/** Pure part of [MessageAiStore]: encoding and the size cap, testable without Android. */
object MessageAiCodec {
    /** Newest results win: past this many messages the oldest entries are dropped. */
    const val MAX_ENTRIES = 300

    private val serializer = MapSerializer(String.serializer(), StoredAiResult.serializer())

    fun encode(results: Map<String, StoredAiResult>): String =
        BrainJson.encodeToString(serializer, results.entries.toList().takeLast(MAX_ENTRIES).associate { it.key to it.value })

    /** Never throws: a corrupt or older blob is simply «nothing cached». Empty results are dropped. */
    fun decode(json: String?): Map<String, StoredAiResult> {
        if (json.isNullOrBlank()) return emptyMap()
        return runCatching { BrainJson.decodeFromString(serializer, json) }.getOrDefault(emptyMap())
            .filterValues { it.transcript != null || it.summary != null }
    }

    /** [results] with [eventId] set to [result] and moved last (= newest), then capped. */
    fun put(results: Map<String, StoredAiResult>, eventId: String, result: StoredAiResult): Map<String, StoredAiResult> {
        val next = LinkedHashMap(results)
        next.remove(eventId)
        next[eventId] = result
        while (next.size > MAX_ENTRIES) next.remove(next.keys.first())
        return next
    }
}

/**
 * Keeps the transcripts and summaries of voice notes/long messages on the device, so reopening a chat
 * (the ViewModel, and with it the in-memory state, is gone) still shows them and «Riassumi» is still
 * there. App-private storage, same place and trust level as the message cache; deliberately NOT in the
 * Matrix cache schema (no migration, nothing to do with sync).
 */
class MessageAiStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_ai_results", Context.MODE_PRIVATE)

    fun loadAll(): Map<String, StoredAiResult> = MessageAiCodec.decode(prefs.getString(KEY, null))

    @Synchronized
    fun save(eventId: String, result: StoredAiResult) {
        if (result.transcript == null && result.summary == null) return
        val next = MessageAiCodec.put(loadAll(), eventId, result)
        prefs.edit { putString(KEY, MessageAiCodec.encode(next)) }
    }

    /** Sign-out: another account's transcripts must not stay on the device (like the message cache). */
    fun clear() {
        prefs.edit { clear() }
    }

    private companion object {
        const val KEY = "results"
    }
}
