// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.localbrain

import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.CacheSnippet
import io.github.enricof64.eri.shared.localbrain.LocalGenerateRequest

/**
 * Who may talk to [LocalBrainService], and how much it may take (security audit
 * V7-C2). Pure functions, unit-tested without Android.
 *
 * The `signature` permission alone is NOT enough: the debug signing key of the
 * old repository was public, so any APK signed with it holds the permission of a
 * debug build. Three independent layers now:
 *  1. debug builds do not enable the service at all (manifest placeholder);
 *  2. the calling uid must belong ONLY to packages on an explicit allowlist (ERI
 *     Chat of the same build type, or this app) AND carry the same signing
 *     certificate as this app;
 *  3. what is returned is bounded (kinds, snippet count, snippet size).
 */
object LocalBrainCallerPolicy {
    /** Largest number of snippets one search may return (the cache holds ~500 in total). */
    const val MAX_SNIPPETS = 12
    const val MAX_SNIPPET_CHARS = 1_200
    const val MAX_TITLE_CHARS = 200
    const val MAX_QUERY_CHARS = 512
    const val MAX_GENERATE_MESSAGES = 40
    const val MAX_GENERATE_CHARS = 60_000

    /**
     * [packagesOfCaller]: every package that shares the caller's uid
     * (`getPackagesForUid`). A shared uid mixing an allowed and a foreign package
     * is refused. [sameSignature]: `checkSignatures(ourUid, callerUid) == MATCH`.
     */
    fun allowed(uid: Int, ownUid: Int, packagesOfCaller: List<String>?, allowedPackages: Set<String>, sameSignature: Boolean): Boolean {
        if (uid == ownUid) return true
        if (!sameSignature) return false
        val pkgs = packagesOfCaller.orEmpty()
        return pkgs.isNotEmpty() && pkgs.all { it in allowedPackages }
    }

    fun bound(r: CacheSearchRequest): CacheSearchRequest = r.copy(
        query = r.query.take(MAX_QUERY_CHARS),
        kinds = r.kinds.take(8),
        limit = r.limit.coerceIn(1, MAX_SNIPPETS),
    )

    fun bound(found: List<CacheSnippet>): List<CacheSnippet> = found.take(MAX_SNIPPETS).map {
        it.copy(title = it.title.take(MAX_TITLE_CHARS), text = it.text.take(MAX_SNIPPET_CHARS))
    }

    /** False when a generate request is larger than anything ERI Chat sends. */
    fun withinBudget(r: LocalGenerateRequest): Boolean =
        r.messages.size <= MAX_GENERATE_MESSAGES && r.messages.sumOf { it.text.length } <= MAX_GENERATE_CHARS
}
