// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient

/**
 * "Paste a token": the way in for a self-hosted install, a service account or a Mac mount, with no ERI profile. The token is the Files server's own
 * (`erif_...`, made with `eri-files device-add` or by its owner) and goes to the Files host as it is. Nothing is saved here: the screen saves a
 * profile only when this says [Result.Ok], that is when the files server at the address answered the token with its list of spaces.
 */
class FilesTokenSignIn(private val http: HttpClient) {
    sealed interface Result {
        data class Ok(val url: String, val spaces: Int) : Result
        data class BadAddress(val problem: AddressProblem?) : Result
        data object BadToken : Result
        data class Refused(val why: ConnectionResult) : Result
    }

    suspend fun check(address: String, token: String): Result {
        val t = token.trim()
        if (!tokenOk(t)) return Result.BadToken
        val a = FilesAddressRules.check(address)
        val url = (a as? FilesAddress.Valid)?.url ?: return Result.BadAddress((a as? FilesAddress.Invalid)?.problem)
        return when (val r = FilesConnectionTest.run(url, { t }, http)) {
            is ConnectionResult.Ok -> Result.Ok(url, r.spaces)
            else -> Result.Refused(r)
        }
    }

    companion object {
        /** `erif_` and what the server makes of it: letters and digits, never a space or a quote. A long-lived ERI token is NOT one (it never goes to the Files host). */
        fun tokenOk(t: String): Boolean = t.length in 12..160 && t.startsWith(FilesSessionProvider.DEVICE_PREFIX) && t.drop(5).all { it.isLetterOrDigit() }
    }
}
