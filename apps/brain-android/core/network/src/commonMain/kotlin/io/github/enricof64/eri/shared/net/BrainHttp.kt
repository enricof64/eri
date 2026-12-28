// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.engine.HttpClientEngine
import io.ktor.client.plugins.HttpTimeout
import io.ktor.client.plugins.contentnegotiation.ContentNegotiation
import io.ktor.client.plugins.api.SendingRequest
import io.ktor.client.plugins.api.createClientPlugin
import io.ktor.client.plugins.websocket.WebSockets
import io.ktor.http.HttpHeaders
import io.ktor.http.encodedPath
import io.ktor.serialization.kotlinx.json.json

/**
 * Il motore HTTP della piattaforma. Su Android è OkHttp (androidMain).
 *
 * Nota (lezione di apps/care-android): `java.net.http` NON esiste su Android.
 * Compilava e passava i test sulla JVM, e l'app moriva al primo avvio. Qui il
 * motore è scelto per piattaforma, e commonMain non nomina nessuna classe JVM.
 */
expect fun platformHttpEngine(): HttpClientEngine

/**
 * Sees every response that carried a bearer token: (token, HTTP status).
 * Used by `SessionWatch` to notice a revoked token anywhere in the app.
 */
typealias ResponseObserver = suspend (token: String, status: Int) -> Unit

/**
 * The active work space of an authenticated request: (bearer token, path) →
 * `X-Brain-Space` value, null = no header (SPEC §56; `SpaceStore.headerFor`).
 */
typealias SpaceSelector = suspend (token: String, path: String) -> String?

/**
 * Costruisce il client HTTP dell'app. In test si passa un MockEngine.
 * [observer] (optional) is told the status of every authenticated response.
 * [spaces] (optional) adds `X-Brain-Space` to the REST requests of a profile
 * whose active space is a work space; without it nothing changes.
 */
fun brainHttpClient(
    engine: HttpClientEngine = platformHttpEngine(),
    observer: ResponseObserver? = null,
    spaces: SpaceSelector? = null,
    lanOnlyCleartext: Boolean = false,
): HttpClient =
    HttpClient(engine) {
        expectSuccess = false
        if (lanOnlyCleartext) install(LanOnlyCleartext)
        install(ContentNegotiation) { json(BrainJson) }
        install(HttpTimeout) {
            connectTimeoutMillis = 10_000
            // Un turno con strumenti e `eri-high` può durare: il limite è largo
            // di proposito, la UI mostra comunque che sta aspettando.
            requestTimeoutMillis = 90_000
            socketTimeoutMillis = 90_000
        }
        install(WebSockets) {
            pingIntervalMillis = 20_000
        }
        if (spaces != null) {
            install(
                createClientPlugin("BrainSpaceHeader") {
                    onRequest { request, _ ->
                        // The WebSocket picks its space in `hello.space_id` (SPEC §53.1): a header on
                        // the handshake too would narrow the principal twice.
                        val proto = request.url.protocol.name
                        if (proto == "ws" || proto == "wss") return@onRequest
                        if (request.headers.contains(SPACE_HEADER)) return@onRequest
                        val auth = request.headers[HttpHeaders.Authorization] ?: return@onRequest
                        if (!auth.startsWith("Bearer ", ignoreCase = true)) return@onRequest
                        val space = runCatching { spaces(auth.substring(7).trim(), request.url.encodedPath) }.getOrNull()
                        if (space != null) request.headers.append(SPACE_HEADER, space)
                    }
                },
            )
        }
        if (observer != null) {
            install(
                createClientPlugin("BrainResponseObserver") {
                    onResponse { response ->
                        val auth = response.call.request.headers[HttpHeaders.Authorization] ?: return@onResponse
                        if (!auth.startsWith("Bearer ", ignoreCase = true)) return@onResponse
                        runCatching { observer(auth.substring(7).trim(), response.status.value) }
                    }
                },
            )
        }
    }

private const val SPACE_HEADER = "X-Brain-Space"

/**
 * Thrown before a plain `http://` (or `ws://`) request leaves the device towards a host that is not on the LAN or VPN. The message
 * starts with `CLEARTEXT` on purpose: the screens already turn the platform's own cleartext refusal into "this server needs https".
 */
class CleartextRefused(host: String) : IllegalStateException("CLEARTEXT communication to $host refused: plain http is for the LAN only")

/**
 * For an app whose manifest allows cleartext (ERI Files: network scanners and printers speak plain http on the home network, and
 * Android cannot allow "private addresses only" in its network security config). Every request of the client, redirects included
 * (`SendingRequest` runs for each hop), is checked against [ServerUrlPolicy.isPrivateHost]: plain http to any other host is refused
 * before a byte is sent, so a bearer token never travels in clear to the internet. https is never touched.
 */
internal val LanOnlyCleartext = createClientPlugin("LanOnlyCleartext") {
    on(SendingRequest) { request, _ ->
        val proto = request.url.protocol.name.lowercase()
        if (proto != "http" && proto != "ws") return@on
        val host = request.url.host.removePrefix("[").removeSuffix("]")
        if (!ServerUrlPolicy.isPrivateHost(host)) throw CleartextRefused(host)
    }
}

/** Normalizza l'URL del server: niente `/` finale, schema obbligatorio. */
fun normalizeServerUrl(raw: String): String {
    val t = raw.trim().trimEnd('/')
    require(t.isNotEmpty()) { "URL del server vuoto" }
    // a phone keyboard may capitalise the first letter («Https://…»): the scheme is not case-sensitive
    val withScheme = when {
        t.startsWith("http://", ignoreCase = true) -> "http://" + t.substring(7)
        t.startsWith("https://", ignoreCase = true) -> "https://" + t.substring(8)
        else -> "https://$t"
    }
    return withScheme
}

/** `https://host` → `wss://host/v1/assist/ws` (SPEC §1.3). */
fun assistWebSocketUrl(serverUrl: String): String {
    val base = normalizeServerUrl(serverUrl)
    val ws = when {
        base.startsWith("https://") -> "wss://" + base.removePrefix("https://")
        else -> "ws://" + base.removePrefix("http://")
    }
    return "$ws/v1/assist/ws"
}
