// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.shared.profile.SecretStorage
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/**
 * The last person cards, kept on the phone so a call made offline still shows what ERI knew (and how old it is). A card holds
 * private text (the summary, the notes marked important), so it lives ONLY in the encrypted secret storage (the Keystore-backed
 * one every app uses for its tokens), never in plain preferences or in the system contacts.
 *
 * One blob, at most [MAX] cards, newest first, keyed by the profile that fetched it and the number's match key: another profile
 * never reads this one's cards. A blob that cannot be read (a key that was invalidated, a format that changed) is no cache.
 */
class CardCache(
    private val secrets: SecretStorage,
    private val json: Json = Json { ignoreUnknownKeys = true; coerceInputValues = true },
    private val now: () -> Long,
) {
    @Serializable private data class Entry(val key: String, val at: Long, val info: CallerInfo)
    @Serializable private data class Blob(val entries: List<Entry> = emptyList())

    private fun load(): List<Entry> {
        val raw = secrets.get(SLOT) ?: return emptyList()
        return runCatching { json.decodeFromString(Blob.serializer(), raw).entries }.getOrDefault(emptyList())
    }

    /** Remembers [info] for [number]'s card of [profileId] (a card of nobody is not worth keeping). */
    fun put(profileId: String?, matchKey: String, info: CallerInfo) {
        if (profileId == null || info.contact == null) return
        val k = "$profileId|$matchKey"
        val next = (listOf(Entry(k, now(), info)) + load().filter { it.key != k }).take(MAX)
        runCatching { secrets.put(SLOT, json.encodeToString(Blob.serializer(), Blob(next))) }
    }

    /** The saved card and when it was saved, or null. */
    fun get(profileId: String?, matchKey: String): Pair<CallerInfo, Long>? {
        if (profileId == null) return null
        val k = "$profileId|$matchKey"
        return load().firstOrNull { it.key == k }?.let { it.info to it.at }
    }

    fun clear() = secrets.remove(SLOT)

    companion object {
        const val SLOT = "phone.person_cards.v1"
        const val MAX = 40
    }
}
