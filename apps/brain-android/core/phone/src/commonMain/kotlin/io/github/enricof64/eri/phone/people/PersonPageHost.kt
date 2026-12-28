// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import io.github.enricof64.eri.shared.net.PeopleTransport
import io.github.enricof64.eri.shared.profile.SecretStorage
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/**
 * What a host app gives the person page: the way to the server, where the saved copy of a card is kept, the language the summary is
 * written in, and what «edit name and numbers» does on this platform (Android: the phone's own contact editor; iOS: its contact
 * view controller; null hides the button). The page itself is written once, in common code.
 */
class PersonPageHost(
    val transport: PeopleTransport,
    val cache: PersonPageCache? = null,
    val lang: String = "en",
    /** Opens the phone's own editor for the person called [name] (and the numbers the page knows); null = this host has none. */
    val editContact: ((name: String) -> Unit)? = null,
)

/**
 * The saved cards, kept on the phone so the page still opens offline. A card holds private text (the summary, the notes marked
 * important), so it lives ONLY in the encrypted secret storage, never in plain preferences; one blob, at most [MAX] cards, newest first,
 * keyed by profile so another profile never reads this one's cards. A blob that cannot be read is no cache.
 */
class SecretPersonPageCache(
    private val secrets: SecretStorage,
    private val profileId: String?,
    private val now: () -> Long,
    private val json: Json = Json { ignoreUnknownKeys = true },
) : PersonPageCache {
    @Serializable private data class Entry(val key: String, val at: Long, val card: String)
    @Serializable private data class Blob(val entries: List<Entry> = emptyList())

    private fun load(): List<Entry> {
        val raw = secrets.get(SLOT) ?: return emptyList()
        return runCatching { json.decodeFromString(Blob.serializer(), raw).entries }.getOrDefault(emptyList())
    }

    override fun get(personId: Long): Pair<String, Long>? {
        val p = profileId ?: return null
        val k = "$p|$personId"
        return load().firstOrNull { it.key == k }?.let { it.card to it.at }
    }

    override fun put(personId: Long, cardJson: String) {
        val p = profileId ?: return
        val k = "$p|$personId"
        val next = (listOf(Entry(k, now(), cardJson)) + load().filter { it.key != k }).take(MAX)
        runCatching { secrets.put(SLOT, json.encodeToString(Blob.serializer(), Blob(next))) }
    }

    fun clear() = secrets.remove(SLOT)

    companion object {
        const val SLOT = "phone.person_page.v1"
        const val MAX = 20
    }
}
