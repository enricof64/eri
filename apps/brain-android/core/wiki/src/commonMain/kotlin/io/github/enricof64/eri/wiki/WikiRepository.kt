// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException

/** A value and whether it came from the offline cache instead of the server. */
data class Loaded<T>(val value: T, val offline: Boolean = false)

/** Whether the wiki exists on this server for this person. */
enum class WikiAvailability { Enabled, Disabled, Unknown }

/**
 * The wiki's data layer: the [WikiApi] of the host's profile with a small offline cache under it (read-only offline:
 * pages opened recently, with their links, the list of wikis and the trees that were opened). Writes always go to the
 * server; the server stays the only writer (SPEC §806.5, §806.6).
 */
class WikiRepository(private val identity: WikiIdentity, val cache: WikiCache) {

    /** Asks the server, and remembers the answer so the section keeps its state offline. */
    suspend fun availability(): WikiAvailability = try {
        identity.api().status()
        cache.setEnabled(true)
        WikiAvailability.Enabled
    } catch (e: CancellationException) {
        throw e
    } catch (e: BrainApiException) {
        when {
            e.code == WIKI_DISABLED -> { cache.setEnabled(false); WikiAvailability.Disabled }
            // offline, or a server that has no such route yet: keep what we last knew
            else -> when (cache.enabled()) { true -> WikiAvailability.Enabled; false -> WikiAvailability.Disabled; null -> WikiAvailability.Unknown }
        }
    }

    suspend fun wikis(): Loaded<List<WikiInfo>> {
        val project = identity.projectId
        return try {
            val all = identity.api().wikis()
            cache.putWikis(all)
            Loaded(narrow(all, project))
        } catch (e: BrainApiException) {
            if (!e.isOffline()) throw e
            Loaded(narrow(cache.wikis() ?: throw e, project), offline = true)
        }
    }

    private fun narrow(all: List<WikiInfo>, project: String?) = if (project == null) all else all.filter { it.projectId == project }

    suspend fun tree(w: WikiInfo): Loaded<List<TreeNode>> = try {
        val t = identity.api().tree(w.space, w.slug)
        cache.putTree(w.space, w.slug, t)
        Loaded(t)
    } catch (e: BrainApiException) {
        if (!e.isOffline()) throw e
        Loaded(cache.tree(w.space, w.slug) ?: throw e, offline = true)
    }

    /**
     * A page with its links. Online: asks with the cached etag (a 304 keeps the cached body), refreshes the links and the
     * cache. Offline: the cached copy, or the error when the page was never opened.
     */
    suspend fun page(id: String): Loaded<CachedPage> {
        val cached = cache.page(id)
        return try {
            val api = identity.api()
            val fresh = api.page(id, cached?.page?.etag?.takeIf { it.isNotBlank() })
            val page = fresh ?: cached!!.page
            val out = runCatching { api.outgoing(id) }.getOrNull() ?: cached?.outgoing.orEmpty()
            val back = runCatching { api.backlinks(id) }.getOrNull() ?: cached?.backlinks.orEmpty()
            val entry = CachedPage(page, out, back, rendered(api, page, cached?.rendered))
            cache.putPage(entry)
            Loaded(entry)
        } catch (e: BrainApiException) {
            if (e.status == 404) cache.forget(id)         // gone or no longer shared: do not keep showing it
            if (!e.isOffline() || cached == null) throw e
            Loaded(cached, offline = true)
        }
    }

    /** Search on the server; offline, a plain match over the cached pages (title, tags, body). */
    suspend fun search(q: String): Loaded<List<SearchHit>> {
        val query = q.trim()
        if (query.isEmpty()) return Loaded(emptyList())
        return try {
            Loaded(identity.api().search(query, project = identity.projectId))
        } catch (e: BrainApiException) {
            if (!e.isOffline()) throw e
            Loaded(searchCached(query), offline = true)
        }
    }

    internal fun searchCached(q: String): List<SearchHit> {
        val needle = q.lowercase()
        return cache.recent().filter { p ->
            p.title.lowercase().contains(needle) || p.tags.any { it.lowercase().contains(needle) } || p.body.lowercase().contains(needle)
        }.map { p ->
            val at = p.body.lowercase().indexOf(needle)
            val snippet = if (at >= 0) p.body.substring((at - 40).coerceAtLeast(0), (at + 100).coerceAtMost(p.body.length)).replace(Regex("\\s+"), " ").trim() else ""
            SearchHit(p.id, p.title, p.space, p.wiki, p.path, p.tags, 0.0, snippet)
        }
    }

    /** Saves the text of [id] on top of [rev]; a [WikiStaleException] leaves the server untouched. */
    suspend fun save(id: String, write: PageWrite, rev: Long): CachedPage {
        val api = identity.api()
        val saved = api.update(id, write, rev)
        val before = cache.page(id)
        // the links and embeds changed with the text; refresh them if we can, never fail the save over it
        val out = runCatching { api.outgoing(id) }.getOrNull() ?: before?.outgoing.orEmpty()
        val back = runCatching { api.backlinks(id) }.getOrNull() ?: before?.backlinks.orEmpty()
        return CachedPage(saved, out, back, rendered(api, saved, null)).also { cache.putPage(it) }
    }

    /** The server's expansion of embeds (`![[x]]`) for a page that has some; nothing for a page without. */
    private suspend fun rendered(api: WikiApi, page: WikiPage, fallback: String?): String? =
        if (!page.body.contains("![[")) null else runCatching { api.render(page.id).body }.getOrNull() ?: fallback

    suspend fun create(write: PageWrite): CachedPage {
        val saved = identity.api().create(write)
        return CachedPage(saved).also { cache.putPage(it) }
    }

    /**
     * The bytes of one image of a wiki (`path` under its `_assets/`), or null when it is not available. Fetched through [WikiApi]
     * (bearer token; the route is authenticated), at most [WikiAssets.PARALLEL] at a time and kept in a bounded in-memory cache,
     * so a long page with many pictures neither floods the server nor refetches on every scroll. Not stored on disk: offline, a
     * picture that was not seen this session shows its «not available» row.
     */
    suspend fun asset(space: String, slug: String, path: String): ByteArray? =
        WikiAssets.fetch("${identity.profileId}|$space|$slug|$path") { runCatching { identity.api().asset(space, slug, path) }.getOrNull() }

    /** Uploads one picture to [space]/[slug]; the new picture is cached so the page shows it at once. */
    suspend fun uploadAsset(space: String, slug: String, picked: WikiPicked, filename: String): WikiUpload {
        val up = identity.api().uploadAsset(space, slug, picked.bytes, filename, picked.mime)
        WikiAssets.remember("${identity.profileId}|$space|$slug|${up.path}", picked.bytes)
        return up
    }

    /** The spaces this person may name when creating a wiki (the server's own list). */
    suspend fun status(): WikiStatus = identity.api().status()

    /** The page templates of [w]; never fails the sheet: an unreachable list means «blank only». */
    suspend fun templates(w: WikiInfo): List<WikiTemplate> = runCatching { identity.api().templates(w.space, w.slug) }.getOrDefault(emptyList())

    suspend fun createWiki(w: WikiCreate): WikiInfo = identity.api().createWiki(w)

    /** The project this host is narrowed to (`pr_…`), or null. */
    val projectId: String? get() = identity.projectId

    /** The wiki a page was last created in: the default of the «New page» sheet. */
    fun lastWiki(): String? = cache.lastWiki()
    fun setLastWiki(key: String) = cache.setLastWiki(key)

    suspend fun delete(id: String) {
        identity.api().delete(id)
        cache.forget(id)
    }

    /** Cached pages, most recent first (works offline). */
    fun recent(): List<WikiPage> = cache.recent()

    private fun BrainApiException.isOffline() = isNetwork || status >= 500 && status != 501 || code == "no_profile"
}

/** The repository of this host's profile (API + offline cache). */
fun WikiHost.repository(): WikiRepository = WikiRepository(identity, WikiCache(storage.cache, identity.profileId))

/** Last known answer to «is the wiki on?», readable without the network: false until the server has said yes once. */
fun WikiHost.wikiEnabledCached(): Boolean = WikiCache(storage.cache, identity.profileId).enabled() == true

/** Asks the server (`wiki.disabled` = off); offline, the last known answer. The host hides its Wiki section when false. */
suspend fun WikiHost.wikiEnabled(): Boolean = repository().availability() == WikiAvailability.Enabled
