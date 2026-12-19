// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.ServerUrlPolicy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull

/** `http://` only towards LAN / Tailscale (multi-user audit, finding 21). */
class ServerUrlPolicyTest {
    @Test fun theReasonsAreNeutralEnglishNotItalian() {
        assertEquals("Invalid server address: ftp://x", ServerUrlPolicy.problem("ftp://x"))
        assertEquals("http:// is allowed only on a LAN or VPN: use https:// for example.com", ServerUrlPolicy.problem("http://example.com"))
    }

    @Test fun httpsIsAlwaysFine() {
        assertNull(ServerUrlPolicy.problem("https://assist.example.com"))
        assertNull(ServerUrlPolicy.problem("https://8.8.8.8:443"))
    }

    @Test fun httpOnPrivateAddresses() {
        listOf(
            "http://192.168.0.10:8790", "http://10.0.0.2", "http://172.16.5.1:80", "http://172.31.255.255",
            "http://127.0.0.1:8000", "http://localhost:8000", "http://100.101.102.103:8790", "http://169.254.1.1",
            "http://eri:8790", "http://eri.local", "http://nas.lan/x", "http://box.home.arpa",
            "http://[fd7a:115c:a1e0::1]:8790", "http://[fe80::1]", "http://[::1]:8000",
        ).forEach { assertNull(ServerUrlPolicy.problem(it), it) }
    }

    @Test fun httpOnPublicAddressesIsRefused() {
        listOf(
            "http://assist.example.com", "http://8.8.8.8", "http://172.32.0.1", "http://100.128.0.1",
            "http://192.169.1.1", "http://[2001:db8::1]", "http://evil.example:8790", "http://user@evil.example",
            "ftp://x.y", "http://",
        ).forEach { assertNotNull(ServerUrlPolicy.problem(it), it) }
        assertFailsWith<IllegalArgumentException> { ServerUrlPolicy.require("http://assist.example.com") }
    }
}
