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

    /** `010.0.0.1` is 8.0.0.1 (octal) for the system resolver and for WHATWG: public. Not decimal 10.x. */
    @Test fun leadingZeroOctetsAreNotReadAsDecimalPrivate() {
        listOf(
            "http://010.0.0.1", "http://192.168.001.010", "http://127.000.000.001", "http://172.016.0.1",
            "http://0127.0.0.1", "http://100.064.0.1", "http://00.0.0.0",
        ).forEach { assertNotNull(ServerUrlPolicy.problem(it), it) }
        assertNull(ServerUrlPolicy.problem("https://010.0.0.1"))        // https is not affected
        assertNull(ServerUrlPolicy.problem("http://10.0.0.1"))          // the canonical private forms still work
        assertNull(ServerUrlPolicy.problem("http://192.168.0.10"))
        assertNull(ServerUrlPolicy.problem("http://10.0.0.0"))          // a lone 0 is fine
    }

    /** A number that is not a dotted quad is not a "single-label LAN name": it may be a public IPv4 address. */
    @Test fun numericSingleLabelHostsAreNotLanNames() {
        listOf("http://134744072", "http://2130706433", "http://0x08080808", "http://0x7f000001", "http://17179869185")
            .forEach { assertNotNull(ServerUrlPolicy.problem(it), it) }
        assertNull(ServerUrlPolicy.problem("http://eri:8790"))          // real single-label names keep working
        assertNull(ServerUrlPolicy.problem("http://nas-2"))
        assertNull(ServerUrlPolicy.problem("http://0xnas"))
    }

    @Test fun parserDifferentialBypassesAreRefused() {
        listOf(
            "http://8.8.8.8\\@localhost",            // `\` ends the authority for WHATWG/OkHttp/Ktor: really 8.8.8.8
            "http://localhost\\@8.8.8.8", "http://8.8.8.8\\localhost", "http://a@b\\@10.0.0.2",
            "http://\uFF10\uFF58\uFF10\uFF18\uFF10\uFF18\uFF10\uFF18\uFF10\uFF18", // fullwidth 0x08080808
            "http://\uFF18.\uFF18.\uFF18.\uFF18",                // fullwidth 8.8.8.8
            "http://8\u30028\u30028\u30028",                  // ideographic full stop = dot
            "http://eri\u00e9", "http://[fe80::1%25eth0]", "http://[::1]x", "http://10.0.0.2:80x", "http://10.0.0.2:\uFF18\uFF10",
        ).forEach { assertNotNull(ServerUrlPolicy.problem(it), it) }
    }

    @Test fun legitimateFormsStillAccepted() {
        listOf(
            "http://user@10.0.0.2", "http://user:pw@192.168.1.5:8790/x?y=1#z", "http://HOST.Local:8790", "http://my-nas:80",
            "http://eri.home.arpa./", "http://[FD7A:115C:A1E0::1]:8790/path",
        ).forEach { assertNull(ServerUrlPolicy.problem(it), it) }
        assertEquals("eri.local", ServerUrlPolicy.hostOf("ERI.Local:8790"))
        assertNull(ServerUrlPolicy.problem("http://x_y.lan"))
        assertEquals("localhost", ServerUrlPolicy.hostOf("localhost:8000/x"))
        assertEquals("::1", ServerUrlPolicy.hostOf("[::1]:8000"))
    }
}
