// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.call.body
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.http.contentType
import io.ktor.http.isSuccess

/**
 * Fetches a public static-map PNG for [io.github.enricof64.eri.messaggi.ui.LocationBubble]'s map
 * thumbnail — a plain, unauthenticated `GET` of a third-party URL (feature request, 2026-11-11,
 * the product owner, explicit and verbatim: "per vedere la mappa usa pure openstreetmap" — no
 * internal/private map server, public OpenStreetMap tiles/services are fine to call directly).
 *
 * Deliberately its OWN [brainHttpClient] instance, never [MessaggiContainer]'s Matrix `http` (nor
 * [MatrixApi]/[MatrixSession] at all, unlike every OTHER loader in this package): that client
 * installs a bearer-token response observer and an `X-Brain-Space` selector keyed off an
 * `Authorization` header (see [brainHttpClient]'s own doc) — nothing a request to a random
 * map-tile vendor should ever carry, and routing it through the Matrix client would be the wrong
 * coupling even though no observer/space callback is actually passed in here today.
 *
 * Same bounded-LRU-cache shape [ImageThumbnailLoader] already uses: one entry per distinct map
 * URL (i.e. per distinct lat/lon this session has scrolled past), capped well below any real
 * memory concern.
 */
class StaticMapLoader {
    private val client = brainHttpClient()
    private val cache = object : LinkedHashMap<String, ByteArray>(MAX_ENTRIES, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, ByteArray>?): Boolean = size > MAX_ENTRIES
    }
    private val lock = Any()

    /** `null` on any network failure, a non-2xx response, or a response whose `Content-Type` is
     * not an `image` subtype — [LocationBubble] then falls back to its plain icon+text rendering,
     * never a crash or a blank broken-image box (the same contract [ImageThumbnailLoader.load]
     * makes). */
    suspend fun load(url: String): ByteArray? {
        synchronized(lock) { cache[url] }?.let { return it }
        return runCatching {
            val response = client.get(url) { header("User-Agent", USER_AGENT) }
            if (!response.status.isSuccess()) return@runCatching null
            if (response.contentType()?.contentType != "image") return@runCatching null
            response.body<ByteArray>()
        }.getOrNull()?.also { synchronized(lock) { cache[url] = it } }
    }

    private companion object {
        // A named UA rather than whatever ktor/OkHttp send by default — the norm for anyone
        // embedding OSM-derived map data (same spirit as the OSM tile usage policy, even though
        // this hits a static-map renderer, not a raw tile server). Not load-bearing for the
        // service this round actually uses (verified live: it answers an anonymous UA fine too),
        // kept anyway so a future provider that DOES care never silently 403s.
        const val USER_AGENT = "ERI-Messaggi/1.0 (+https://github.com/enricof64/eri)"
        const val MAX_ENTRIES = 40
    }
}
