// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.chat.conversation.ChatPrefsStore
import io.github.enricof64.eri.chat.conversation.OutboxEntry
import io.github.enricof64.eri.chat.conversation.OutboxStore
import io.github.enricof64.eri.chat.conversation.ReasoningStore
import io.github.enricof64.eri.chat.history.SeenStore
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer

/**
 * The device stores the shared chat view models need, over the platform's [KeyValueStorage] (UserDefaults on iOS).
 * Android keeps its SharedPreferences ones (`Prefs*Store`); these hold the same data in the same meaning, one
 * JSON value per store, so a platform with only a string store can run the same view models. [prefix] keeps the
 * stores of two profiles apart (the app passes the profile id).
 */
private fun key(prefix: String, name: String) = "chat-$name-" + prefix.replace(Regex("[^A-Za-z0-9_-]"), "_")

/** Messages sent and not yet stored by the server (SPEC §16.8.1). A damaged value reads as empty. */
class KvOutboxStore(private val storage: KeyValueStorage, prefix: String) : OutboxStore {
    private val k = key(prefix, "outbox")
    private val serializer = ListSerializer(OutboxEntry.serializer())

    override fun load(): List<OutboxEntry> =
        storage.getString(k)?.let { runCatching { BrainJson.decodeFromString(serializer, it) }.getOrNull() } ?: emptyList()

    override fun save(entries: List<OutboxEntry>) {
        storage.putString(k, if (entries.isEmpty()) null else BrainJson.encodeToString(serializer, entries))
    }
}

/** Last-seen times of the chats (the «unread» dot); the baseline is the first time the store was opened. */
class KvSeenStore(private val storage: KeyValueStorage, prefix: String, now: () -> Double) : SeenStore {
    private val kSeen = key(prefix, "seen")
    private val kBase = key(prefix, "seen-baseline")
    private val serializer = MapSerializer(String.serializer(), Double.serializer())

    override val baseline: Double = storage.getString(kBase)?.toDoubleOrNull()
        ?: now().also { storage.putString(kBase, it.toString()) }

    override fun all(): Map<String, Double> =
        storage.getString(kSeen)?.let { runCatching { BrainJson.decodeFromString(serializer, it) }.getOrNull() } ?: emptyMap()

    override fun markSeen(id: String, at: Double) {
        val cur = all()
        if (at <= (cur[id] ?: 0.0)) return
        // the oldest entries go first: a chat last seen long ago is below the baseline of nobody
        val next = (cur + (id to at)).entries.sortedByDescending { it.value }.take(MAX_KEPT).associate { it.key to it.value }
        storage.putString(kSeen, BrainJson.encodeToString(serializer, next))
    }

    private companion object { const val MAX_KEPT = 500 }
}

/** The «Reason» toggle and level of each conversation. */
class KvReasoningStore(private val storage: KeyValueStorage, prefix: String) : ReasoningStore {
    private val kOn = key(prefix, "reason")
    private val kLevel = key(prefix, "reason-level")
    private val kMigrated = key(prefix, "reason-migrated")
    private val on = MapSerializer(String.serializer(), Boolean.serializer())
    private val levels = MapSerializer(String.serializer(), String.serializer())

    private fun <T> read(k: String, s: kotlinx.serialization.KSerializer<Map<String, T>>): Map<String, T> =
        storage.getString(k)?.let { runCatching { BrainJson.decodeFromString(s, it) }.getOrNull() } ?: emptyMap()

    override fun get(conversationId: String): Boolean? = read(kOn, on)[conversationId]

    override fun set(conversationId: String, on: Boolean) {
        storage.putString(kOn, BrainJson.encodeToString(this.on, read(kOn, this.on) + (conversationId to on)))
    }

    override fun level(conversationId: String): String? = read(kLevel, levels)[conversationId]

    override fun setLevel(conversationId: String, level: String) {
        storage.putString(kLevel, BrainJson.encodeToString(levels, read(kLevel, levels) + (conversationId to level)))
    }

    override fun allLevels(): List<String> = read(kLevel, levels).values.toList()

    override fun levelMigrated(): Boolean = storage.getString(kMigrated) == "1"

    override fun setLevelMigrated() { storage.putString(kMigrated, "1") }
}

/** The device copy of the user's chat preferences (SPEC §37.3). */
class KvChatPrefsStore(private val storage: KeyValueStorage, prefix: String) : ChatPrefsStore {
    private val k = key(prefix, "prefs-show-thinking")

    override fun showThinking(): Boolean? = storage.getString(k)?.let { it == "1" }

    override fun setShowThinking(on: Boolean) { storage.putString(k, if (on) "1" else "0") }
}
