// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.safety.SafetyRules
import io.github.enricof64.eri.shared.safety.SafetyView
import io.github.enricof64.eri.shared.safety.TOOLCHAIN
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class SafetyTest {
    @Test
    fun anEmptyAnswerIsTheShippedDefaults() {
        val v = BrainJson.decodeFromString(SafetyView.serializer(), "{}")
        assertTrue(v.settings.relaxed && v.settings.humanGateDefault)
        assertEquals("classic", v.settings.defaultAutonomy)
        assertEquals(TOOLCHAIN, v.settings.ownToolchain)
        assertEquals(20, v.limits.maxHosts)
    }

    @Test
    fun parsesTheServersView() {
        val v = BrainJson.decodeFromString(SafetyView.serializer(), """{"settings":{"relaxed":false,"known_hosts_extra":["docs.example.org"],
            "own_toolchain":["pytest"],"default_autonomy":"plan","human_gate_default":false},"stored":["relaxed"],"defaults":{},
            "locked":{"guard_armed_by":["host_read"],"guard_not_armed_by":["code_graph"],"hard_denies":["secret_scan"]},"limits":{"max_hosts":20},
            "audit":[{"at":5,"by":"web","fields":["relaxed"]}],"extra":1}""")
        assertEquals(false, v.settings.relaxed)
        assertEquals(listOf("docs.example.org"), v.settings.knownHostsExtra)
        assertEquals(listOf("secret_scan"), v.locked.hardDenies)
        assertEquals("web", v.audit.single().by)
    }

    @Test
    fun hostsAreCheckedLikeTheServer() {
        assertEquals(listOf("docs.example.org", "pypi.org") to emptyList(), SafetyRules.parseHosts("Docs.Example.org\n docs.example.org, pypi.org;"))
        for (bad in listOf("localhost", "10.0.0.1", "nas.local", "a.example", "x", "exa mple.org", "https://a.org")) {
            assertEquals(listOf(bad), SafetyRules.parseHosts(bad).second, bad)
        }
        assertTrue(SafetyRules.parseHosts((0..20).joinToString("\n") { "h$it.example.org" }).second.isNotEmpty())
    }

    @Test
    fun theToolchainKeepsTheShippedOrder() {
        assertEquals(listOf("pytest", "go", "cargo"), SafetyRules.toggled(listOf("pytest", "go"), "cargo", true))
        assertEquals(listOf("go"), SafetyRules.toggled(listOf("pytest", "go"), "pytest", false))
    }
}
