// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.serialization.Serializable

/** What the cache keeps for one opened page: the page itself and the links read with it, so it reads fully offline. */
@Serializable
data class CachedPage(
    val page: WikiPage,
    val outgoing: List<OutgoingLink> = emptyList(),
    val backlinks: List<Backlink> = emptyList(),
    /** The body with the embeds (`![[page]]`) expanded by the server, read-only; null when the page has none. */
    val rendered: String? = null,
)

@Serializable
private data class RecentIndex(val ids: List<String> = emptyList())

/**
 * The offline cache of the wiki (SPEC §806.5 «Sync»: apps cache pages and the server stays the writer): the last
 * [maxPages] pages opened with their links, the list of wikis and the tree of each wiki that was opened. Backed by the host's
 * [KeyValueStorage]; every read tolerates damage (a bad entry is treated as absent). A page whose body is larger than
 * [maxBodyChars] is not cached (the server's own limit is 512 KiB; the cache stays small on purpose).
 */
class WikiCache(
    private val kv: KeyValueStorage,
    private val profileId: String,
    private val maxPages: Int = 15,
    private val maxBodyChars: Int = 100_000,
) {
    private fun k(name: String) = "wiki.$profileId.$name"

    // ── feature flag, as last seen ───────────────────────────────────────────
    /** The last answer about the flag (null = never asked): offline, the section stays as it was. */
    fun enabled(): Boolean? = kv.getString(k("enabled"))?.let { it == "1" }
    fun setEnabled(on: Boolean) = kv.putString(k("enabled"), if (on) "1" else "0")

    /** `space/slug` of the wiki a page was last created in. */
    fun lastWiki(): String? = kv.getString(k("lastwiki"))
    fun setLastWiki(key: String) = kv.putString(k("lastwiki"), key)

    // ── wikis and trees ──────────────────────────────────────────────────────
    fun wikis(): List<WikiInfo>? = read(k("wikis"), WikisBody.serializer())?.wikis
    fun putWikis(list: List<WikiInfo>) = write(k("wikis"), WikisBody.serializer(), WikisBody(list))

    fun tree(space: String, slug: String): List<TreeNode>? = read(k("tree.$space/$slug"), TreeBody.serializer())?.tree
    fun putTree(space: String, slug: String, tree: List<TreeNode>) = write(k("tree.$space/$slug"), TreeBody.serializer(), TreeBody(tree))

    // ── pages ────────────────────────────────────────────────────────────────
    fun page(id: String): CachedPage? = if (WikiLogic.isPageId(id)) read(k("page.$id"), CachedPage.serializer()) else null

    /** Most recent first. */
    fun recentIds(): List<String> = read(k("recent"), RecentIndex.serializer())?.ids.orEmpty()

    fun recent(): List<WikiPage> = recentIds().mapNotNull { page(it)?.page }

    /** Stores [entry] as the most recent; evicts the oldest beyond [maxPages]. Returns false when the page is too big to keep. */
    fun putPage(entry: CachedPage): Boolean {
        if (!WikiLogic.isPageId(entry.page.id) || entry.page.body.length > maxBodyChars) return false
        if (!write(k("page.${entry.page.id}"), CachedPage.serializer(), entry)) return false
        val ids = (listOf(entry.page.id) + recentIds().filter { it != entry.page.id })
        for (old in ids.drop(maxPages)) kv.putString(k("page.$old"), null)
        write(k("recent"), RecentIndex.serializer(), RecentIndex(ids.take(maxPages)))
        return true
    }

    fun forget(id: String) {
        kv.putString(k("page.$id"), null)
        write(k("recent"), RecentIndex.serializer(), RecentIndex(recentIds().filter { it != id }))
    }

    /** Drops everything of this profile (sign-out). */
    fun clear() {
        wikis()?.forEach { kv.putString(k("tree.${it.space}/${it.slug}"), null) }
        recentIds().forEach { kv.putString(k("page.$it"), null) }
        for (n in listOf("recent", "wikis", "enabled", "lastwiki")) kv.putString(k(n), null)
    }

    private fun <T> read(key: String, ser: kotlinx.serialization.KSerializer<T>): T? =
        runCatching { kv.getString(key)?.let { BrainJson.decodeFromString(ser, it) } }.getOrNull()

    private fun <T> write(key: String, ser: kotlinx.serialization.KSerializer<T>, v: T): Boolean =
        runCatching { kv.putString(key, BrainJson.encodeToString(ser, v)) }.isSuccess
}
