// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import java.net.URI
import java.net.URISyntaxException

/**
 * The only network a `map` artifact (SPEC §102) gets in the viewer, as a pure,
 * unit-tested decision. The type comes from the server's artifact metadata
 * (never from the page). For that type alone, three GET requests are fetched
 * by the app itself (ArtifactMapNet) and handed to the WebView; everything else
 * keeps the empty 403 of [ArtifactWebViewPolicy]:
 *
 * - the pinned MapLibre GL script and stylesheet, by exact URL (the page also
 *   checks them with SRI);
 * - vector tiles: the page asks its own (opaque) origin for
 *   `/v1/map/tiles/{z}/{x}/{y}.mvt`, and the app forwards that to the SAME path
 *   on the active profile's server. The page cannot name a host: the target is
 *   built from the configured server URL and three validated integers.
 *
 * Nothing of the user's is attached: no token (the tile proxy is
 * unauthenticated), no cookies, no request headers from the page.
 */
object ArtifactMapNetPolicy {
    const val TYPE = "map"
    const val MAPLIBRE_JS = "https://cdn.jsdelivr.net/npm/maplibre-gl@5.24.0/dist/maplibre-gl.js"
    const val MAPLIBRE_CSS = "https://cdn.jsdelivr.net/npm/maplibre-gl@5.24.0/dist/maplibre-gl.css"
    /** Same ceiling as the server's proxy (maptiles.py). */
    const val MAX_ZOOM = 15
    const val CDN_MAX_BYTES = 4 * 1024 * 1024
    const val TILE_MAX_BYTES = 2 * 1024 * 1024

    private val TILE = Regex("""https://artifact\.invalid/v1/map/tiles/(0|[1-9][0-9]?)/(0|[1-9][0-9]{0,5})/(0|[1-9][0-9]{0,5})\.mvt""")

    enum class Kind(val mime: String, val encoding: String?, val maxBytes: Int) {
        SCRIPT("application/javascript", "utf-8", CDN_MAX_BYTES),
        STYLE("text/css", "utf-8", CDN_MAX_BYTES),
        TILE("application/x-protobuf", null, TILE_MAX_BYTES),
    }

    /** What the app fetches instead of the page's request. */
    data class Fetch(val url: String, val kind: Kind)

    /** null = blocked (the caller answers 403). */
    fun decide(artifactType: String?, method: String?, url: String?, serverBaseUrl: String?): Fetch? {
        if (artifactType != TYPE || method != "GET" || url == null) return null
        if (url == MAPLIBRE_JS) return Fetch(url, Kind.SCRIPT)
        if (url == MAPLIBRE_CSS) return Fetch(url, Kind.STYLE)
        val m = TILE.matchEntire(url) ?: return null
        val z = m.groupValues[1].toInt()
        val x = m.groupValues[2].toLong()
        val y = m.groupValues[3].toLong()
        if (z > MAX_ZOOM) return null
        val n = 1L shl z
        if (x >= n || y >= n) return null
        val base = serverBase(serverBaseUrl) ?: return null
        return Fetch("$base/v1/map/tiles/$z/$x/$y.mvt", Kind.TILE)
    }

    /** The configured server URL if it is a plain http(s) base: a host, no user info, query, fragment or dot segments. */
    internal fun serverBase(raw: String?): String? {
        val t = raw?.trim()?.trimEnd('/')?.takeIf { it.isNotEmpty() } ?: return null
        val u = try { URI(t) } catch (e: URISyntaxException) { return null }
        val scheme = u.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        if (u.host.isNullOrBlank() || u.rawUserInfo != null || u.rawQuery != null || u.rawFragment != null) return null
        val path = u.rawPath.orEmpty()
        if (path.split('/').any { it == "." || it == ".." || it.contains('%') }) return null
        return t
    }
}
