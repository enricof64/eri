// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import kotlin.concurrent.Volatile

/**
 * What kind of failure an ERI Chat request had: the one classification every client of the chat shares
 * (the web twin is `mem0-dashboard/js/chat/errors-model.js`, same kinds, same codes). Each kind has ONE sentence
 * per client saying the most likely cause and what to do; the screen adds WHAT failed ([ChatErrorWhat]) and the
 * code ([ChatErrorInfo.code]) to quote. Pure: no strings here, no exception text ever reaches the person.
 */
enum class ChatErrorKind {
    /** No answer from the server at all (request did not get through). */
    NETWORK,
    /** Same, but the server lives on a LAN / Tailscale address: the VPN is the first suspect. */
    NETWORK_VPN,
    /** The server's name did not resolve. */
    DNS,
    /** The TLS handshake failed: certificate expired, untrusted, wrong name, or the phone's clock. */
    TLS,
    TIMEOUT,
    AUTH,
    FORBIDDEN,
    BUDGET,
    MODEL_UNAVAILABLE,
    NOT_FOUND,
    CONFLICT,
    /** A chat cannot be filed in that project: it was deleted, or it is not one the person can reach (not the generic «not found»). */
    PROJECT_UNAVAILABLE,
    /** The person is not a member of the space whose project the chat was moved to. */
    MOVE_SPACE_FORBIDDEN,
    /** ERI is still answering in the chat: moving it would split the answer between two spaces. */
    MOVE_TURN_RUNNING,
    /** This chat cannot be moved now or at all (work still tied to its space, a shared account's chat, a Code session). */
    MOVE_BLOCKED,
    READ_ONLY,
    TOO_LARGE,
    TOO_MANY_FILES,
    FILE_EMPTY,
    FILE_UNSUPPORTED,
    FILE_NOT_CONFIGURED,
    FILE_INCOMPLETE,
    FILE_REJECTED,
    RATE,
    BUSY,
    CONTEXT_FULL,
    UNAVAILABLE,
    /** The chat server itself did not answer (502/503 with no API code from the proxy): restarting or updating. */
    SERVER_DOWN,
    RESTARTING,
    SERVER,
    BAD_REQUEST,
    UNKNOWN,
}

/** The action that failed, said as a noun phrase in front of the cause («Invio del messaggio: …»). */
enum class ChatErrorWhat { SEND, REGENERATE, LOAD, OPEN, UPLOAD, LOGIN, SAVE, SHARE }

/**
 * [code]: the API's `code`, else `HTTP <status>`, else blank: what to quote to the administrator.
 * [retry]: waiting or trying again can help; [relogin]: only signing in again can.
 */
data class ChatErrorInfo(val kind: ChatErrorKind, val code: String, val retry: Boolean, val relogin: Boolean)

object ChatErrorKinds {
    /**
     * Does the configured server's address resolve to a Tailscale / private IP? Set by the app (Android resolves the
     * profile's host in the background); null = not known. Only a `true` earns the «turn on Tailscale» hint.
     */
    @Volatile var serverResolvesPrivate: Boolean? = null

    private val BY_CODE: Map<String, ChatErrorKind> = mapOf(
        "models.budget_exceeded" to ChatErrorKind.BUDGET,
        "models.unavailable" to ChatErrorKind.MODEL_UNAVAILABLE,
        "models.forbidden" to ChatErrorKind.MODEL_UNAVAILABLE,
        "models.upstream" to ChatErrorKind.UNAVAILABLE,
        "models.litellm" to ChatErrorKind.UNAVAILABLE,
        "models.provider_error" to ChatErrorKind.UNAVAILABLE,
        "models.provider_down" to ChatErrorKind.UNAVAILABLE,
        "llm.unreachable" to ChatErrorKind.UNAVAILABLE,
        "llm.model_unavailable" to ChatErrorKind.MODEL_UNAVAILABLE,
        "llm.error" to ChatErrorKind.UNAVAILABLE,
        "llm.context" to ChatErrorKind.CONTEXT_FULL,
        "llm.busy" to ChatErrorKind.BUSY,
        "llm.busy_offer" to ChatErrorKind.BUSY,
        "context.busy" to ChatErrorKind.BUSY,
        "llm.timeout" to ChatErrorKind.TIMEOUT,
        "upstream.timeout" to ChatErrorKind.TIMEOUT,
        "upstream.unreachable" to ChatErrorKind.UNAVAILABLE,
        "upstream.error" to ChatErrorKind.UNAVAILABLE,
        "unavailable" to ChatErrorKind.SERVER_DOWN,
        "server.restarting" to ChatErrorKind.RESTARTING,
        "history.read_only" to ChatErrorKind.READ_ONLY,
        "history.forbidden" to ChatErrorKind.FORBIDDEN,
        "history.cannot_regenerate" to ChatErrorKind.CONFLICT,
        "history.project_not_found" to ChatErrorKind.PROJECT_UNAVAILABLE,
        "history.project_other_space" to ChatErrorKind.PROJECT_UNAVAILABLE,       // servers before the cross-space move
        "history.space_forbidden" to ChatErrorKind.MOVE_SPACE_FORBIDDEN,
        "history.turn_running" to ChatErrorKind.MOVE_TURN_RUNNING,
        "history.move_blocked" to ChatErrorKind.MOVE_BLOCKED,
        "history.move_unsupported" to ChatErrorKind.MOVE_BLOCKED,
        "file.too_large" to ChatErrorKind.TOO_LARGE,
        "image.too_large" to ChatErrorKind.TOO_LARGE,
        "file.too_many" to ChatErrorKind.TOO_MANY_FILES,
        "file.empty" to ChatErrorKind.FILE_EMPTY,
        "image.empty" to ChatErrorKind.FILE_EMPTY,
        "file.invalid" to ChatErrorKind.FILE_UNSUPPORTED,
        "file.not_pdf" to ChatErrorKind.FILE_UNSUPPORTED,
        "image.invalid" to ChatErrorKind.FILE_UNSUPPORTED,
        "image.unsupported" to ChatErrorKind.FILE_UNSUPPORTED,
        "file.not_configured" to ChatErrorKind.FILE_NOT_CONFIGURED,
        "file.incomplete" to ChatErrorKind.FILE_INCOMPLETE,
        "file.no_start" to ChatErrorKind.FILE_INCOMPLETE,
        "attachment.rate_limited" to ChatErrorKind.RATE,
        "auth.rate_limited" to ChatErrorKind.RATE,
        "auth.unavailable" to ChatErrorKind.SERVER_DOWN,
        "auth.group_denied" to ChatErrorKind.FORBIDDEN,
        "auth.admin" to ChatErrorKind.FORBIDDEN,
        "auth.no_scope" to ChatErrorKind.FORBIDDEN,
        "auth.narrowed_token" to ChatErrorKind.FORBIDDEN,
        "internal" to ChatErrorKind.SERVER,
    )

    private val BY_STATUS: Map<Int, ChatErrorKind> = mapOf(
        400 to ChatErrorKind.BAD_REQUEST, 401 to ChatErrorKind.AUTH, 402 to ChatErrorKind.BUDGET,
        403 to ChatErrorKind.FORBIDDEN, 404 to ChatErrorKind.NOT_FOUND, 408 to ChatErrorKind.TIMEOUT,
        409 to ChatErrorKind.CONFLICT, 413 to ChatErrorKind.TOO_LARGE, 422 to ChatErrorKind.BAD_REQUEST,
        429 to ChatErrorKind.RATE, 502 to ChatErrorKind.SERVER_DOWN, 503 to ChatErrorKind.SERVER_DOWN,
        504 to ChatErrorKind.TIMEOUT,
    )

    private val RETRY = setOf(
        ChatErrorKind.NETWORK, ChatErrorKind.NETWORK_VPN, ChatErrorKind.DNS, ChatErrorKind.TIMEOUT,
        ChatErrorKind.UNAVAILABLE, ChatErrorKind.SERVER_DOWN, ChatErrorKind.BUSY, ChatErrorKind.RESTARTING, ChatErrorKind.SERVER,
        ChatErrorKind.FILE_INCOMPLETE, ChatErrorKind.RATE, ChatErrorKind.UNKNOWN,
    )

    /** The kind of a server answer: by exact code, then code prefix, then HTTP status (0 = none). */
    fun ofCode(code: String, status: Int = 0): ChatErrorKind {
        BY_CODE[code]?.let { return it }
        if (code.startsWith("auth.")) return ChatErrorKind.AUTH
        if (code.startsWith("file.") || code.startsWith("image.")) return ChatErrorKind.FILE_REJECTED
        BY_STATUS[status]?.let { return it }
        if (status >= 500) return ChatErrorKind.SERVER
        return ChatErrorKind.UNKNOWN
    }

    /**
     * Classifies [e] (a [BrainApiException] or the I/O failure under it). [serverUrl]: the profile's address, for the
     * LAN / Tailscale hint; [resolvesPrivate]: see [serverResolvesPrivate].
     */
    fun of(
        e: Throwable,
        serverUrl: String? = null,
        resolvesPrivate: Boolean? = serverResolvesPrivate,
    ): ChatErrorInfo {
        val api = e as? BrainApiException
        val failure = if (api == null || api.isNetwork && api.code == "network") networkFailure(e) else null
        val kind = when {
            failure != null -> {
                val vpn = failure != NetFailure.TLS && privateHint(e, serverUrl, resolvesPrivate) &&
                    (failure != NetFailure.TIMEOUT || connectLevel(e))
                when (failure) {
                    NetFailure.TLS -> ChatErrorKind.TLS
                    NetFailure.TIMEOUT -> if (vpn) ChatErrorKind.NETWORK_VPN else ChatErrorKind.TIMEOUT
                    NetFailure.DNS -> if (vpn) ChatErrorKind.NETWORK_VPN else ChatErrorKind.DNS
                    NetFailure.OTHER -> if (vpn) ChatErrorKind.NETWORK_VPN else ChatErrorKind.NETWORK
                }
            }
            api != null -> ofCode(api.code, api.status)
            else -> ChatErrorKind.UNKNOWN
        }
        val code = when {
            api == null -> ""
            api.status > 0 -> api.code.takeIf { it.isNotBlank() && !it.startsWith("http_") } ?: "HTTP ${api.status}"
            failure == null -> api.code
            else -> "network." + failureTag(failure)
        }
        return ChatErrorInfo(kind, code, kind in RETRY, kind == ChatErrorKind.AUTH)
    }

    /** The code a turn's `error` frame carries, as a [ChatErrorInfo] (no HTTP status on a WebSocket frame). */
    fun ofFrame(code: String): ChatErrorInfo {
        val kind = ofCode(code)
        return ChatErrorInfo(kind, code, kind in RETRY, kind == ChatErrorKind.AUTH)
    }

    private enum class NetFailure { DNS, TLS, TIMEOUT, OTHER }

    private fun failureTag(f: NetFailure?): String = when (f) {
        NetFailure.TLS -> "tls"
        NetFailure.DNS -> "dns"
        NetFailure.TIMEOUT -> "timeout"
        NetFailure.OTHER, null -> "unreachable"
    }

    private fun chain(e: Throwable): List<Throwable> {
        val out = ArrayList<Throwable>(4)
        var c: Throwable? = e
        while (c != null && out.size < 6) {
            val cur: Throwable = c
            if (out.any { it === cur }) break
            out += cur
            c = cur.cause
        }
        return out
    }

    private fun nameOf(t: Throwable): String = t::class.simpleName ?: ""

    /** Looks at the exception chain by class NAME (common code has no `java.net` / `javax.net.ssl`). */
    private fun networkFailure(e: Throwable): NetFailure? {
        val names = chain(e).map { nameOf(it) }
        return when {
            names.any { it.contains("SSL") || it.contains("Certificate") || it.contains("CertPath") || it.contains("TrustAnchor") } -> NetFailure.TLS
            names.any { it.contains("UnknownHost") } -> NetFailure.DNS
            names.any { it.contains("Timeout") } -> NetFailure.TIMEOUT
            (e as? BrainApiException)?.let { it.isNetwork && it.code == "network" } == true -> NetFailure.OTHER
            names.any { n -> NET_NAMES.any { n.contains(it) } } -> NetFailure.OTHER
            else -> null
        }
    }

    /** A connect that never completed (as opposed to a request that went out and was too slow to answer). */
    private fun connectLevel(e: Throwable): Boolean =
        chain(e).any { nameOf(it).contains("Connect") || (it.message ?: "").contains("connect", ignoreCase = true) }

    private fun privateHint(e: Throwable, serverUrl: String?, resolvesPrivate: Boolean?): Boolean {
        if (resolvesPrivate == true) return true
        val host = serverUrl?.let { hostOf(it) }
        if (host != null && (ServerUrlPolicy.isPrivateHost(host) || host.lowercase().endsWith(".ts.net"))) return true
        // a connect failure names the address it tried: «Failed to connect to host/address:443»
        return chain(e).any { t -> IPV4.findAll(t.message ?: "").any { ServerUrlPolicy.isPrivateHost(it.value) } }
    }

    /** Class-name fragments of platform I/O failures (OkHttp, java.net, Darwin, Ktor sockets) that carry no BrainApiException. */
    private val NET_NAMES = listOf(
        "IOException", "ConnectException", "SocketException", "EOFException", "HttpRequestException", "WebSocketException",
        "NoRouteToHost", "UnresolvedAddress", "ProtocolException", "ClosedReceiveChannel",
    )

    private val IPV4 = Regex("""\b\d{1,3}(?:\.\d{1,3}){3}\b""")

    private fun hostOf(url: String): String? =
        ServerUrlPolicy.hostOf(url.trim().substringAfter("://", url.trim()))
}
