// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.HubCatalog
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class HubCatalogModelTest {
    @Test
    fun catalogDecodes() {
        val c = BrainJson.decodeFromString(HubCatalog.serializer(), """{
            "hubs": [{"id": "bundled", "name": null, "official": true, "count": 2}, {"id": "h1", "error": "hub.unreachable"}],
            "items": [
                {"key": "bundled:agent:eri-chef", "hub": "bundled", "kind": "agent", "id": "eri-chef", "name": "Chef",
                 "sha256": "aa", "installed_id": "ag_1", "missing_servers": [], "badge": "official", "licence": null},
                {"key": "h1:agent:acme", "hub": "h1", "kind": "agent", "id": "acme", "missing_servers": ["acme-api"]}
            ],
            "unverified_writes_allowed": false
        }""")
        assertEquals(2, c.items.size)
        assertTrue(c.items[0].bundled)
        assertEquals("ag_1", c.items[0].installedId)
        assertFalse(c.items[1].bundled)
        assertEquals(listOf("acme-api"), c.items[1].missingServers)
        assertEquals("hub.unreachable", c.hubs[1].error)
    }

    @Test
    fun agentHubRef() {
        val a = BrainJson.decodeFromString(ChatAgent.serializer(), """{"id": "ag_1", "hub": {"ref": "bundled/eri-chef", "sha256": "aa"}}""")
        assertEquals("aa", a.hub?.sha256)
        assertNull(BrainJson.decodeFromString(ChatAgent.serializer(), """{"id": "ag_2"}""").hub)
    }

    @Test
    fun chatPrefsNewFields() {
        val p = BrainJson.decodeFromString(ChatPrefs.serializer(), """{"show_thinking": false, "ironic_tone": true,
            "reasoning_default": true, "reasoning_level": "high", "default_model": null}""")
        assertEquals(true, p.reasoningDefault)
        assertEquals("high", p.reasoningLevel)
        assertNull(p.defaultModel)
        val old = BrainJson.decodeFromString(ChatPrefs.serializer(), """{"show_thinking": true}""")
        assertNull(old.reasoningDefault)
        // a PUT of one field: the others are not encoded
        val body = BrainJson.encodeToString(ChatPrefs.serializer(), ChatPrefs(showThinking = true, reasoningLevel = ""))
        assertTrue("\"reasoning_level\":\"\"" in body)
        assertFalse("default_model" in body)
    }
}
