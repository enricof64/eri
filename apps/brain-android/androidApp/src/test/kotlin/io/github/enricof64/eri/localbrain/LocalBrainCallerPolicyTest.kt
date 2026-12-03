// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.localbrain

import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.CacheSnippet
import io.github.enricof64.eri.shared.localbrain.LocalChatMessage
import io.github.enricof64.eri.shared.localbrain.LocalGenerateRequest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class LocalBrainCallerPolicyTest {
    private val allow = setOf("io.github.enricof64.eri", "io.github.enricof64.eri.chat")
    private fun ok(uid: Int, pkgs: List<String>?, same: Boolean) =
        LocalBrainCallerPolicy.allowed(uid, ownUid = 10_100, packagesOfCaller = pkgs, allowedPackages = allow, sameSignature = same)

    @Test fun ourOwnUidIsAlwaysAllowed() = assertTrue(ok(10_100, null, false))
    @Test fun chatWithOurSignatureIsAllowed() = assertTrue(ok(10_200, listOf("io.github.enricof64.eri.chat"), true))

    @Test fun aForeignPackageWithOurKeyIsRefused() {
        // The leaked-key case: same certificate, another package name.
        assertFalse(ok(10_300, listOf("com.evil.spy"), true))
    }

    @Test fun anAllowedNameWithAnotherSignatureIsRefused() =
        assertFalse(ok(10_200, listOf("io.github.enricof64.eri.chat"), false))

    @Test fun aSharedUidMixingForeignPackagesIsRefused() =
        assertFalse(ok(10_200, listOf("io.github.enricof64.eri.chat", "com.evil.spy"), true))

    @Test fun anUnknownUidIsRefused() {
        assertFalse(ok(10_400, null, true))
        assertFalse(ok(10_400, emptyList(), true))
    }

    @Test fun searchRequestsAreBounded() {
        val r = LocalBrainCallerPolicy.bound(CacheSearchRequest(query = "q".repeat(5_000), kinds = List(30) { "k$it" }, limit = 10_000))
        assertEquals(LocalBrainCallerPolicy.MAX_QUERY_CHARS, r.query.length)
        assertEquals(8, r.kinds.size)
        assertEquals(LocalBrainCallerPolicy.MAX_SNIPPETS, r.limit)
        assertEquals(1, LocalBrainCallerPolicy.bound(CacheSearchRequest(query = "x", limit = -3)).limit)
    }

    @Test fun searchResultsAreBounded() {
        val many = List(300) { CacheSnippet(kind = "contacts", title = "t".repeat(900), text = "x".repeat(9_000)) }
        val out = LocalBrainCallerPolicy.bound(many)
        assertEquals(LocalBrainCallerPolicy.MAX_SNIPPETS, out.size)
        assertTrue(out.all { it.text.length == LocalBrainCallerPolicy.MAX_SNIPPET_CHARS && it.title.length == LocalBrainCallerPolicy.MAX_TITLE_CHARS })
    }

    @Test fun generateBudget() {
        fun req(n: Int, len: Int) = LocalGenerateRequest(List(n) { LocalChatMessage("user", "a".repeat(len)) })
        assertTrue(LocalBrainCallerPolicy.withinBudget(req(5, 1_000)))
        assertFalse(LocalBrainCallerPolicy.withinBudget(req(100, 1)))
        assertFalse(LocalBrainCallerPolicy.withinBudget(req(2, 40_000)))
    }
}
