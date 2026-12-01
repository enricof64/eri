// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.artifacts.ArtifactMapNetPolicy
import io.github.enricof64.eri.chat.artifacts.ArtifactMapNetPolicy.Kind
import io.github.enricof64.eri.chat.artifacts.ArtifactWebViewPolicy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull

/** The map artifact's network policy (SPEC §102): pinned MapLibre, server tiles only. */
class ArtifactMapNetPolicyTest {

    companion object {
        const val SERVER = "https://brain.example.org"
    }

    @Test fun mapAllowsThePinnedLibrary() {
        val jsResult = ArtifactMapNetPolicy.decide("map", "GET", ArtifactMapNetPolicy.MAPLIBRE_JS, SERVER)
        assertEquals(ArtifactMapNetPolicy.Fetch(ArtifactMapNetPolicy.MAPLIBRE_JS, Kind.SCRIPT), jsResult)

        val cssResult = ArtifactMapNetPolicy.decide("map", "GET", ArtifactMapNetPolicy.MAPLIBRE_CSS, SERVER)
        assertEquals(ArtifactMapNetPolicy.Fetch(ArtifactMapNetPolicy.MAPLIBRE_CSS, Kind.STYLE), cssResult)
    }

    @Test fun mapForwardsTilesToTheServer() {
        // Basic tile: z=3, x=4, y=5
        val result = ArtifactMapNetPolicy.decide("map", "GET", "https://artifact.invalid/v1/map/tiles/3/4/5.mvt", SERVER)
        assertEquals(ArtifactMapNetPolicy.Fetch("$SERVER/v1/map/tiles/3/4/5.mvt", Kind.TILE), result)

        // z=0: minimum zoom
        val z0 = ArtifactMapNetPolicy.decide("map", "GET", "https://artifact.invalid/v1/map/tiles/0/0/0.mvt", SERVER)
        assertEquals(ArtifactMapNetPolicy.Fetch("$SERVER/v1/map/tiles/0/0/0.mvt", Kind.TILE), z0)

        // z=15: maximum zoom
        val z15 = ArtifactMapNetPolicy.decide("map", "GET", "https://artifact.invalid/v1/map/tiles/15/32767/32767.mvt", SERVER)
        assertEquals(ArtifactMapNetPolicy.Fetch("$SERVER/v1/map/tiles/15/32767/32767.mvt", Kind.TILE), z15)

        // Server with trailing slash
        val slashResult = ArtifactMapNetPolicy.decide("map", "GET", "https://artifact.invalid/v1/map/tiles/3/4/5.mvt", "https://brain.example.org/")
        assertEquals(ArtifactMapNetPolicy.Fetch("https://brain.example.org/v1/map/tiles/3/4/5.mvt", Kind.TILE), slashResult)

        // Server with path prefix
        val prefixResult = ArtifactMapNetPolicy.decide("map", "GET", "https://artifact.invalid/v1/map/tiles/3/4/5.mvt", "http://192.0.2.10:8790/eri/")
        assertEquals(ArtifactMapNetPolicy.Fetch("http://192.0.2.10:8790/eri/v1/map/tiles/3/4/5.mvt", Kind.TILE), prefixResult)
    }

    @Test fun otherTypesGetNothing() {
        val types = listOf("html", "svg", "mermaid", "markdown", "code", "chart", "pdf", "ui", "", "MAP", " map", "map ", null)
        val js = ArtifactMapNetPolicy.MAPLIBRE_JS
        val css = ArtifactMapNetPolicy.MAPLIBRE_CSS
        val tile = "https://artifact.invalid/v1/map/tiles/1/0/0.mvt"

        for (type in types) {
            assertNull(ArtifactMapNetPolicy.decide(type, "GET", js, SERVER), "type=$type, JS should be blocked")
            assertNull(ArtifactMapNetPolicy.decide(type, "GET", css, SERVER), "type=$type, CSS should be blocked")
            assertNull(ArtifactMapNetPolicy.decide(type, "GET", tile, SERVER), "type=$type, tile should be blocked")
        }
    }

    @Test fun onlyGet() {
        val js = ArtifactMapNetPolicy.MAPLIBRE_JS
        val tile = "https://artifact.invalid/v1/map/tiles/1/0/0.mvt"
        val methods = listOf("POST", "HEAD", "PUT", "OPTIONS", "get", null)

        for (method in methods) {
            assertNull(ArtifactMapNetPolicy.decide("map", method, js, SERVER), "method=$method, JS should be blocked")
            assertNull(ArtifactMapNetPolicy.decide("map", method, tile, SERVER), "method=$method, tile should be blocked")
        }
    }

    @Test fun everythingElseIsBlocked() {
        val blocked = listOf(
            null, "", "https://cdn.jsdelivr.net/npm/maplibre-gl@5.24.1/dist/maplibre-gl.js", // version mismatch
            "http://cdn.jsdelivr.net/npm/maplibre-gl@5.24.0/dist/maplibre-gl.js", // http not https
            "https://cdn.jsdelivr.net.evil.example.com/npm/maplibre-gl@5.24.0/dist/maplibre-gl.js", // subdomain forgery
            "https://evil.example.com/cdn.jsdelivr.net/npm/maplibre-gl@5.24.0/dist/maplibre-gl.js", // path forgery
            "https://user@cdn.jsdelivr.net/npm/maplibre-gl@5.24.0/dist/maplibre-gl.js", // userinfo
            "https://cdn.jsdelivr.net:443/npm/maplibre-gl@5.24.0/dist/maplibre-gl.js", // explicit port
            ArtifactMapNetPolicy.MAPLIBRE_JS + "?v=1", // query string
            ArtifactMapNetPolicy.MAPLIBRE_JS + "#x", // fragment
            "https://cdn.jsdelivr.net/npm/maplibre-gl@5.24.0/dist/../dist/maplibre-gl.js", // dot segment
            "https://cdn.jsdelivr.net/npm/maplibre-gl@5.24.0/dist/maplibre-gl.js.map", // different file
            "https://cdn.jsdelivr.net/npm/other@1.0.0/x.js", // wrong package
            "https://CDN.JSDELIVR.NET/npm/maplibre-gl@5.24.0/dist/maplibre-gl.js", // uppercase
            "https://artifact.invalid/v1/map/tiles/../x", // dot segment in path
            "//brain.example.org/v1/map/tiles/../x", // protocol relative
            "https://artifact.invalid/v1/map/tiles/1/0/0.mvt/../../../v1/artifacts", // dot segment in tile
            "https://artifact.invalid/v1/map/tiles/%2e%2e/1/0/0.mvt", // percent-encoded dot segment
            "https://artifact.invalid/v1/map/tiles/16/0/0.mvt", // zoom too high
            "https://artifact.invalid/v1/map/tiles/2/4/0.mvt", // x out of range for zoom
            "https://artifact.invalid/v1/map/tiles/2/0/4.mvt", // y out of range for zoom
            "https://artifact.invalid/v1/map/tiles/01/0/0.mvt", // leading zero
            "https://artifact.invalid/v1/map/tiles/-1/0/0.mvt", // negative zoom
            "https://artifact.invalid/v1/map/tiles/1/0/0.mvt?token=x", // query string
            "https://artifact.invalid/v1/map/tiles/1/0/0.mvt#x", // fragment
            "https://artifact.invalid/v1/map/tiles/1/0/0.png", // wrong extension
            "https://artifact.invalid/v1/map/tiles/1/0/0", // no extension
            "https://artifact.invalid/v1/map/tiles/1/99999999999/0.mvt", // huge x
            "http://artifact.invalid/v1/map/tiles/1/0/0.mvt", // http not https
            "https://artifact.invalid:443/v1/map/tiles/1/0/0.mvt", // explicit port
            "https://artifact.invalid.evil.example.com/v1/map/tiles/1/0/0.mvt", // subdomain forgery
            "https://evil.example.com/v1/map/tiles/1/0/0.mvt", // wrong host
            "https://brain.example.org/v1/map/tiles/1/0/0.mvt", // direct server URL (not the page's opaque origin)
            "https://brain.example.org/v1/artifacts/a/render",
            "https://artifact.invalid/v1/artifacts", "data:text/html,x", "javascript:alert(1)", "file:///etc/hosts", "wss://brain.example.org/v1/assist/ws",
        )

        for (url in blocked) {
            assertNull(ArtifactMapNetPolicy.decide("map", "GET", url, SERVER), "blocked URL: $url")
        }
    }

    @Test fun badServerMeansNoTiles() {
        val badServers = listOf(null, "", "   ", "ftp://brain.example.org", "https://user:pw@brain.example.org",
            "https://brain.example.org?x=1", "https://brain.example.org/#f", "javascript:alert(1)", "https:///nohost",
            "brain.example.org", "https://brain.example.org/a/../b", "https://brain.example.org/%2e%2e")

        val tile = "https://artifact.invalid/v1/map/tiles/1/0/0.mvt"
        for (server in badServers) {
            assertNull(ArtifactMapNetPolicy.decide("map", "GET", tile, server), "bad server: $server should block tiles")
        }

        // But the JS/CSS URLs still work with null server
        assertEquals(ArtifactMapNetPolicy.Fetch(ArtifactMapNetPolicy.MAPLIBRE_JS, Kind.SCRIPT),
            ArtifactMapNetPolicy.decide("map", "GET", ArtifactMapNetPolicy.MAPLIBRE_JS, null),
            "JS library does not depend on server")
    }

    @Test fun theDefaultPolicyIsUnchanged() {
        // The generic WebView policy still blocks map URLs
        assertFalse(ArtifactWebViewPolicy.isAllowedRequest(ArtifactMapNetPolicy.MAPLIBRE_JS), "generic policy blocks JS library")
        assertFalse(ArtifactWebViewPolicy.isAllowedRequest("https://artifact.invalid/v1/map/tiles/1/0/0.mvt"), "generic policy blocks tiles")
    }
}
