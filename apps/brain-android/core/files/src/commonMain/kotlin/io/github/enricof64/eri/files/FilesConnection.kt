// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.github.enricof64.eri.shared.net.ServerUrlPolicy
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import kotlinx.coroutines.CancellationException

/** What the person typed in the "files server address" field, judged. */
sealed interface FilesAddress {
    /** Empty: the profile has no address of its own and the one derived from the brain-assist address is used. */
    data object Unset : FilesAddress
    /** [url] has a scheme, no trailing slash and passed [ServerUrlPolicy]. */
    data class Valid(val url: String) : FilesAddress
    data class Invalid(val problem: AddressProblem) : FilesAddress
}

enum class AddressProblem {
    /** Not an address (no host, spaces, a sign-in inside the URL). */
    NOT_AN_ADDRESS,
    /** `http://` towards a host that is not on a LAN or VPN: the token would travel in clear. */
    PLAIN_HTTP_OUTSIDE_LAN,
}

object FilesAddressRules {
    /** Same rule as every other place an address enters the app ([ServerUrlPolicy]): HTTPS always, plain HTTP only on a LAN, VPN or loopback. */
    fun check(input: String): FilesAddress {
        if (input.isBlank()) return FilesAddress.Unset
        val t = input.trim()
        if (t.any { it.isWhitespace() }) return FilesAddress.Invalid(AddressProblem.NOT_AN_ADDRESS)
        val url = runCatching { normalizeServerUrl(t) }.getOrNull() ?: return FilesAddress.Invalid(AddressProblem.NOT_AN_ADDRESS)
        val rest = url.substringAfter("://")
        val authority = rest.substringBefore('/').substringBefore('?').substringBefore('#')
        // no credentials in the address: they would end up in logs and in the saved profile
        if (!plausibleAuthority(authority)) return FilesAddress.Invalid(AddressProblem.NOT_AN_ADDRESS)
        if (ServerUrlPolicy.problem(url) != null) {
            return FilesAddress.Invalid(if (url.startsWith("http://")) AddressProblem.PLAIN_HTTP_OUTSIDE_LAN else AddressProblem.NOT_AN_ADDRESS)
        }
        return FilesAddress.Valid(url)
    }

    /** `host` or `host:port` (a name, an IPv4 address or a bracketed IPv6 one); no credentials. */
    private fun plausibleAuthority(a: String): Boolean {
        if (a.isEmpty() || '@' in a) return false
        val (host, port) = if (a.startsWith("[")) {
            val end = a.indexOf(']'); if (end < 0) return false
            a.substring(1, end) to a.substring(end + 1)
        } else a.substringBefore(':') to (if (':' in a) ":" + a.substringAfter(':') else "")
        if (port.isNotEmpty() && (!port.startsWith(":") || port.length < 2 || !port.drop(1).all { it.isDigit() })) return false
        if (a.startsWith("[")) return host.isNotEmpty() && host.all { it.isDigit() || it in 'a'..'f' || it in 'A'..'F' || it == ':' || it == '.' }
        return host.isNotEmpty() && host.all { it.isLetterOrDigit() || it == '.' || it == '-' } && !host.startsWith(".")
    }
}

/** The outcome of asking an address "are you an ERI Files server, and do you take this token?". */
sealed interface ConnectionResult {
    /** `GET /v1/files/spaces` answered with the token: this is the files server. */
    data class Ok(val spaces: Int) : ConnectionResult
    /** Something answered, but not as the files server: a 404 (the route does not exist: another service, or the brain-assist address) or a page that is not JSON. NEVER treated as success. */
    data object WrongHost : ConnectionResult
    /** 401 / 403: the right server, the token is not accepted. */
    data object TokenRejected : ConnectionResult
    /** No answer (offline, DNS, a timeout, a refused connection or a certificate that does not match). */
    data object Unreachable : ConnectionResult
    /** The phone itself refused plain http (Android: "CLEARTEXT communication ... not permitted"): the address needs https, it is not a network problem. */
    data object PlainHttpBlocked : ConnectionResult
    /** The server answered with an error of its own. */
    data class ServerError(val status: Int) : ConnectionResult
    /** The profile has no address to ask. */
    data object NoAddress : ConnectionResult
}

object FilesConnectionTest {
    /**
     * Asks [backend] for the spaces. The files server has no `/v1/me` (that route belongs to brain-assist), so the question is a
     * route only the files server answers: a 404 or an answer that is not the files server's JSON means "wrong host", a 200 is the
     * only success.
     */
    suspend fun run(backend: FilesBackend): ConnectionResult = try {
        ConnectionResult.Ok(backend.spaces().size)
    } catch (e: CancellationException) {
        throw e
    } catch (e: FilesError) {
        when (e) {
            is FilesError.NotFound, is FilesError.Decode, is FilesError.Unsupported -> ConnectionResult.WrongHost
            is FilesError.Unauthorized, is FilesError.Forbidden -> ConnectionResult.TokenRejected
            is FilesError.Unreachable, is FilesError.Timeout ->
                if (generateSequence<Throwable>(e) { it.cause }.any { it.message.orEmpty().contains("CLEARTEXT", ignoreCase = true) }) ConnectionResult.PlainHttpBlocked else ConnectionResult.Unreachable
            is FilesError.Server -> ConnectionResult.ServerError(e.status)
            is FilesError.Other -> if (e.status == 404) ConnectionResult.WrongHost else ConnectionResult.ServerError(e.status)
            else -> ConnectionResult.ServerError(0)
        }
    }

    /** Asks the files server at [base] (as [FilesEndpoint] resolved it) with [token]. */
    suspend fun run(base: String?, token: suspend () -> String, http: HttpClient): ConnectionResult =
        if (base == null) ConnectionResult.NoAddress else run(NativeBackend(base, token, http))
}
