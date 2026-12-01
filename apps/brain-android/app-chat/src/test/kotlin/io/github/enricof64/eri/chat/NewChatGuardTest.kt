// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The exported activity ignores a new-chat request that does not carry this install's secret (audit 2026-11-29). */
class NewChatGuardTest {
    private val secret = "x".repeat(8) + "-nonce-" + "y".repeat(24)

    @Test fun theOwnSecretMatches() = assertTrue(NewChatGuard.matches(secret, secret))

    @Test fun anotherAppWithoutOrWithAWrongSecretIsIgnored() {
        assertFalse(NewChatGuard.matches(secret, null))
        assertFalse(NewChatGuard.matches(secret, ""))
        assertFalse(NewChatGuard.matches(secret, secret.dropLast(1) + "0"))
        assertFalse(NewChatGuard.matches("", ""))
    }
}
