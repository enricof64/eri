// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.studio.Catalog
import io.github.enricof64.eri.chat.studio.CatalogAction
import io.github.enricof64.eri.chat.studio.CatalogRow
import io.github.enricof64.eri.chat.studio.Studio
import io.github.enricof64.eri.shared.history.AgentHubRef
import io.github.enricof64.eri.shared.history.AgentPresetCard
import io.github.enricof64.eri.shared.history.AgentTemplate
import io.github.enricof64.eri.shared.history.AgentTemplates
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HubCatalog
import io.github.enricof64.eri.shared.history.HubCatalogHub
import io.github.enricof64.eri.shared.history.HubCatalogItem
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.IntegrationState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

// Catalog rows for the Catalogo tab and integratedFor. Fictional data only.

class CatalogTest {
    @Test fun templatesFirst() {
        val templates = AgentTemplates(
            templates = listOf(
                AgentTemplate("tpl1", name = "Template 1", description = "A template"),
                AgentTemplate("tpl2", name = "Template 2", description = "Another template"),
            ),
            presets = emptyList(),
        )
        val rows = Catalog.rows(templates, null, emptyList())
        assertEquals(2, rows.size)
        assertEquals("tpl:tpl1", rows[0].key)
        assertEquals(CatalogAction.USE_TEMPLATE, rows[0].action)
        assertEquals(rows[0].template, templates.templates[0])
        assertEquals("tpl:tpl2", rows[1].key)
    }

    @Test fun bundledNotInstalledGetsActionInstall() {
        val templates = AgentTemplates(
            templates = emptyList(),
            presets = listOf(AgentPresetCard("chef", name = "ERI Chef")),
        )
        val rows = Catalog.rows(templates, null, emptyList())
        val chef = rows.single()
        assertEquals("bundled:chef", chef.key)
        assertEquals(CatalogAction.INSTALL, chef.action)
        assertNull(chef.origin)
    }

    @Test fun bundledInstalledGetsActionOpen() {
        val templates = AgentTemplates(
            templates = emptyList(),
            presets = listOf(AgentPresetCard("chef", name = "ERI Chef", installedId = "my-chef")),
        )
        val agents = listOf(ChatAgent("my-chef", name = "ERI Chef"))
        val rows = Catalog.rows(templates, null, agents)
        assertEquals(CatalogAction.OPEN, rows.single().action)
    }

    @Test fun hubItemNotInstalledGetsActionInstallOnWeb() {
        val catalog = HubCatalog(
            hubs = emptyList(),
            items = listOf(
                HubCatalogItem(key = "hub1:agent1", hub = "hub1", id = "agent1", name = "Agent 1"),
            ),
        )
        val rows = Catalog.rows(null, catalog, emptyList())
        assertEquals(CatalogAction.INSTALL_ON_WEB, rows.single().action)
    }

    @Test fun hubItemInstalledWithSameShaGetsActionOpen() {
        val catalog = HubCatalog(
            hubs = listOf(HubCatalogHub("hub1", name = "Hub 1")),
            items = listOf(
                HubCatalogItem(
                    key = "hub1:agent1", hub = "hub1", id = "agent1", name = "Agent 1",
                    installedId = "my-agent", sha256 = "abc123",
                ),
            ),
        )
        val agents = listOf(ChatAgent("my-agent", name = "Agent 1", hub = AgentHubRef(sha256 = "abc123")))
        val rows = Catalog.rows(null, catalog, agents)
        assertEquals(CatalogAction.OPEN, rows.single().action)
    }

    @Test fun hubItemInstalledWithDifferentShaGetsActionUpdateOnWeb() {
        val catalog = HubCatalog(
            hubs = listOf(HubCatalogHub("hub1", name = "Hub 1")),
            items = listOf(
                HubCatalogItem(
                    key = "hub1:agent1", hub = "hub1", id = "agent1", name = "Agent 1",
                    installedId = "my-agent", sha256 = "newsha",
                ),
            ),
        )
        val agents = listOf(ChatAgent("my-agent", name = "Agent 1", hub = AgentHubRef(sha256 = "oldsha")))
        val rows = Catalog.rows(null, catalog, agents)
        assertEquals(CatalogAction.UPDATE_ON_WEB, rows.single().action)
    }

    @Test fun installedWithNullShaGetsActionOpen() {
        val catalog = HubCatalog(
            hubs = emptyList(),
            items = listOf(
                HubCatalogItem(
                    key = "hub1:agent1", hub = "hub1", id = "agent1", name = "Agent 1",
                    installedId = "my-agent", sha256 = null,
                ),
            ),
        )
        val agents = listOf(ChatAgent("my-agent", name = "Agent 1", hub = AgentHubRef(sha256 = "oldsha")))
        val rows = Catalog.rows(null, catalog, agents)
        assertEquals(CatalogAction.OPEN, rows.single().action)
    }

    @Test fun originIsHubNameOrIdWhenNotBundled() {
        val catalog = HubCatalog(
            hubs = listOf(HubCatalogHub("h1", name = "My Hub")),
            items = listOf(
                HubCatalogItem(key = "h1:a1", hub = "h1", id = "a1", name = "A1"),
                HubCatalogItem(key = "h2:a2", hub = "h2", id = "a2", name = "A2"),
            ),
        )
        val rows = Catalog.rows(null, catalog, emptyList())
        assertEquals("My Hub", rows[0].origin)
        assertEquals("h2", rows[1].origin) // hub not in hubs list
    }

    @Test fun originIsNullForBundled() {
        val catalog = HubCatalog(
            hubs = emptyList(),
            items = listOf(HubCatalogItem(key = "bundled:a1", hub = "bundled", id = "a1", name = "A1")),
        )
        val rows = Catalog.rows(null, catalog, emptyList())
        assertNull(rows.single().origin)
        // a bundled item of the hub catalog installs natively: it needs its preset id
        assertEquals(CatalogAction.INSTALL, rows.single().action)
        assertEquals("a1", rows.single().presetId)
    }

    @Test fun catalogFallsBackToBundledPresetsWhenNull() {
        val templates = AgentTemplates(
            templates = emptyList(),
            presets = listOf(AgentPresetCard("chef", name = "Chef", description = "Cook")),
        )
        val rows = Catalog.rows(templates, null, emptyList())
        assertEquals(1, rows.size)
        assertEquals("bundled:chef", rows[0].key)
        assertEquals("Chef", rows[0].name)
    }

    @Test fun hubErrorsAreNamesOrIds() {
        val catalog = HubCatalog(
            hubs = listOf(
                HubCatalogHub("h1", name = "Hub One", error = null),
                HubCatalogHub("h2", name = "Hub Two", error = "unreachable"),
                HubCatalogHub("h3", name = null, error = "oops"),
            ),
        )
        val errors = Catalog.hubErrors(catalog)
        assertEquals(listOf("Hub Two", "h3"), errors)
    }

    @Test fun hubErrorsEmptyWhenCatalogNull() {
        val errors = Catalog.hubErrors(null)
        assertEquals(emptyList(), errors)
    }

    @Test fun integratedForReturnsItemWhenConnected() {
        val items = listOf(
            Integration(id = "g1", name = "GitHub", kind = "tool_server", state = IntegrationState.CONNECTED,
                reason = "", message = "", route = "", webPath = null, providedBy = "", verified = false, checkedAt = null, note = null, template = "github"),
        )
        val result = Studio.integratedFor("github", items)
        assertEquals("g1", result?.id)
    }

    @Test fun integratedForReturnsItemWhenProvidedByServer() {
        val items = listOf(
            Integration(id = "g1", name = "GitHub", kind = "tool_server", state = IntegrationState.PROVIDED_BY_SERVER,
                reason = "", message = "", route = "", webPath = null, providedBy = "", verified = false, checkedAt = null, note = null, template = "github"),
        )
        val result = Studio.integratedFor("github", items)
        assertEquals("g1", result?.id)
    }

    @Test fun integratedForReturnsNullWhenOtherTemplate() {
        val items = listOf(
            Integration(id = "g1", name = "GitHub", kind = "tool_server", state = IntegrationState.CONNECTED,
                reason = "", message = "", route = "", webPath = null, providedBy = "", verified = false, checkedAt = null, note = null, template = "github"),
        )
        val result = Studio.integratedFor("gitlab", items)
        assertNull(result)
    }

    @Test fun integratedForReturnsNullWhenOff() {
        val items = listOf(
            Integration(id = "g1", name = "GitHub", kind = "tool_server", state = IntegrationState.OFF,
                reason = "", message = "", route = "", webPath = null, providedBy = "", verified = false, checkedAt = null, note = null, template = "github"),
        )
        val result = Studio.integratedFor("github", items)
        assertNull(result)
    }

    @Test fun integratedForReturnsNullWhenNeedsAction() {
        val items = listOf(
            Integration(id = "g1", name = "GitHub", kind = "tool_server", state = IntegrationState.NEEDS_ACTION,
                reason = "", message = "", route = "", webPath = null, providedBy = "", verified = false, checkedAt = null, note = null, template = "github"),
        )
        val result = Studio.integratedFor("github", items)
        assertNull(result)
    }

    @Test fun webPathBuildsStudioPath() {
        val row = CatalogRow(key = "github:agent:x", name = "GitHub Agent", description = "test", emoji = null, origin = null, action = CatalogAction.INSTALL)
        val path = Catalog.webPath(row)
        assertEquals("/?studio=catalog&focus=github%3Aagent%3Ax", path)
    }
}
