// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.auth.AuthProvider
import io.github.enricof64.eri.shared.auth.AuthProviders
import io.github.enricof64.eri.shared.auth.ProviderLookup
import io.github.enricof64.eri.shared.auth.lookupProviders
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs

class ProviderLookupTest {
    private val pocket = AuthProvider(id = "pocket-id", type = "oidc", issuer = "https://auth.example.org", clientId = "abc", flows = listOf("device", "pkce"))
    private val ok = AuthProviders(listOf(pocket), default = "pocket-id")

    @Test fun answersAtOnce() = runTest {
        var calls = 0
        val r = lookupProviders("https://assist.example.org", { calls++; ok })
        assertEquals(ProviderLookup.Found(listOf(pocket)), r)
        assertEquals(1, calls)
    }

    @Test fun aStalledFirstAttemptDoesNotLeaveTheButtonGrey() = runTest {
        // the first request hangs (as the 24 s cancelled calls seen on the server), the second answers
        var calls = 0
        val r = lookupProviders("https://assist.example.org", { calls++; if (calls == 1) awaitCancellation() else ok })
        assertEquals(ProviderLookup.Found(listOf(pocket)), r)
        assertEquals(2, calls)
    }

    @Test fun aFailedAttemptIsRetried() = runTest {
        var calls = 0
        val r = lookupProviders("https://assist.example.org", { calls++; if (calls < 3) throw BrainApiException(0, "network", "down") else ok })
        assertIs<ProviderLookup.Found>(r)
        assertEquals(3, calls)
    }

    @Test fun givesUpVisiblyAfterTheLastAttempt() = runTest {
        var calls = 0
        val r = lookupProviders("https://assist.example.org", { calls++; throw BrainApiException(0, "network", "down") })
        assertEquals(ProviderLookup.Unreachable, r)
        assertEquals(3, calls)
    }

    @Test fun anEmptyAnswerIsNotAFailure() = runTest {
        assertEquals(ProviderLookup.Found(emptyList()), lookupProviders("https://assist.example.org", { AuthProviders() }))
    }

    @Test fun aBadAddressIsNeverAsked() = runTest {
        var calls = 0
        assertEquals(ProviderLookup.BadAddress, lookupProviders("http://example.org", { calls++; ok }))
        assertEquals(0, calls)
    }

    @Test fun aCapitalisedSchemeIsStillTheSameAddress() {
        assertEquals("https://assist.example.org", normalizeServerUrl("Https://assist.example.org"))
        assertEquals("http://192.168.1.5:8790", normalizeServerUrl("HTTP://192.168.1.5:8790/"))
        assertEquals("https://Assist.example.org", normalizeServerUrl("Assist.example.org"))
    }
}
