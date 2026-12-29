// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.IntegrationState
import io.github.enricof64.eri.shared.model.IntegrationsParser
import io.github.enricof64.eri.shared.model.IntegrationsUi
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class IntegrationsModelTest {

    @Test
    fun parseFullSample() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{
            "version": 1,
            "web_base": "https://brain.example",
            "items": [
                {
                    "id": "nextcloud",
                    "name": "Nextcloud",
                    "kind": "personal",
                    "state": "connected",
                    "reason": "registry",
                    "message": "Collegato",
                    "configure_at": {"route": "settings.links", "web": "/?settings=collegamenti&focus=nextcloud"},
                    "provided_by": "registry",
                    "verified": true,
                    "checked_at": "2026-10-27T01:10:00Z",
                    "note": ""
                },
                {
                    "id": "github_app",
                    "name": "GitHub",
                    "kind": "personal",
                    "state": "needs_action",
                    "reason": "missing_config",
                    "message": "Da sistemare",
                    "configure_at": {"route": "settings.github_app", "web": "/?settings=collegamenti&focus=github"},
                    "provided_by": "",
                    "verified": true,
                    "checked_at": null,
                    "note": "Ricollega il tuo account"
                },
                {
                    "id": "tool:chef",
                    "name": "Chef",
                    "kind": "tool_server",
                    "state": "off",
                    "reason": "unavailable",
                    "message": "Spento",
                    "configure_at": {"route": "settings.tools", "web": "/?studio=tools&focus=chef"},
                    "provided_by": "",
                    "verified": false,
                    "checked_at": null,
                    "note": null
                },
                {
                    "id": "kiwix",
                    "name": "Kiwix",
                    "kind": "addon",
                    "state": "connected",
                    "reason": "server",
                    "message": "Collegato",
                    "configure_at": {"route": "server.env", "web": null},
                    "provided_by": "server:brain-assist",
                    "verified": false,
                    "checked_at": null,
                    "note": null
                }
            ],
            "errors": []
        }""")
        val d = IntegrationsParser.parse(root)
        assertEquals(1, d.version)
        assertEquals("https://brain.example", d.webBase)
        assertEquals(4, d.items.size)
        assertEquals(emptyList(), d.errors)

        val nextcloud = d.items[0]
        assertEquals("nextcloud", nextcloud.id)
        assertEquals("Nextcloud", nextcloud.name)
        assertEquals("personal", nextcloud.kind)
        assertEquals(IntegrationState.CONNECTED, nextcloud.state)
        assertEquals("settings.links", nextcloud.route)
        assertEquals("/?settings=collegamenti&focus=nextcloud", nextcloud.webPath)
        assertEquals("registry", nextcloud.providedBy)
        assertTrue(nextcloud.verified)
        assertEquals("https://brain.example/?settings=collegamenti&focus=nextcloud", IntegrationsUi.webLink(d.webBase, nextcloud))

        val github = d.items[1]
        assertEquals("github_app", github.id)
        assertEquals(IntegrationState.NEEDS_ACTION, github.state)
        assertEquals("Ricollega il tuo account", github.note)

        val tool = d.items[2]
        assertEquals("tool:chef", tool.id)
        assertEquals(IntegrationState.OFF, tool.state)
        assertNull(tool.note)

        val kiwix = d.items[3]
        assertEquals("kiwix", kiwix.id)
        assertEquals("addon", kiwix.kind)
        assertEquals("server.env", kiwix.route)
        assertNull(kiwix.webPath)
        assertNull(IntegrationsUi.webLink(d.webBase, kiwix))
    }

    @Test
    fun unknownStateDefaultsToOff() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{
            "items": [{
                "id": "test",
                "state": "unknown_state",
                "configure_at": {}
            }]
        }""")
        val d = IntegrationsParser.parse(root)
        assertEquals(IntegrationState.OFF, d.items.single().state)
    }

    @Test
    fun itemWithoutIdSkipped() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{
            "items": [
                {"id": "a", "configure_at": {}},
                {"name": "noId", "configure_at": {}},
                {"id": "b", "configure_at": {}}
            ]
        }""")
        val d = IntegrationsParser.parse(root)
        assertEquals(2, d.items.size)
        assertEquals(listOf("a", "b"), d.items.map { it.id })
    }

    @Test
    fun nonHttpsWebBaseIgnored() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{
            "web_base": "http://brain.example",
            "items": [{
                "id": "a",
                "configure_at": {"web": "/?x"}
            }]
        }""")
        val d = IntegrationsParser.parse(root)
        assertNull(d.webBase)
    }

    @Test
    fun webPathMustStartWithSlash() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{
            "web_base": "https://brain.example",
            "items": [{
                "id": "a",
                "configure_at": {"web": "?x"}
            }]
        }""")
        val d = IntegrationsParser.parse(root)
        assertNull(d.items.single().webPath)
    }

    @Test
    fun webLinkNullForServerEnv() {
        val integration = Integration(
            id = "test",
            name = "Test",
            kind = "addon",
            state = IntegrationState.CONNECTED,
            reason = "server",
            message = "ok",
            route = "server.env",
            webPath = null,
            providedBy = "server:brain-assist",
            verified = false,
            checkedAt = null,
            note = null,
        )
        assertNull(IntegrationsUi.webLink("https://brain.example", integration))
    }

    @Test
    fun webLinkNullWhenNoWebBase() {
        val integration = Integration(
            id = "test",
            name = "Test",
            kind = "personal",
            state = IntegrationState.CONNECTED,
            reason = "registry",
            message = "ok",
            route = "settings.links",
            webPath = "/?settings=collegamenti",
            providedBy = "registry",
            verified = true,
            checkedAt = null,
            note = null,
        )
        assertNull(IntegrationsUi.webLink(null, integration))
    }

    @Test
    fun placeLabelUnknownReturnsNull() {
        assertNull(IntegrationsUi.placeLabel("unknown.route"))
        assertNull(IntegrationsUi.placeLabel(""))
    }

    @Test
    fun placeLabelKnownRoutes() {
        assertEquals("Impostazioni › Collegamenti", IntegrationsUi.placeLabel("settings.links"))
        assertEquals("Impostazioni › Servizi", IntegrationsUi.placeLabel("settings.connectors"))
        assertEquals("Impostazioni › Modelli", IntegrationsUi.placeLabel("settings.models"))
        assertEquals("Studio › Strumenti", IntegrationsUi.placeLabel("settings.tools"))
        assertEquals("Impostazioni › Collegamenti", IntegrationsUi.placeLabel("settings.github_app"))
        assertEquals("Impostazioni › Spazi", IntegrationsUi.placeLabel("settings.spaces"))
        assertEquals("ambiente del server", IntegrationsUi.placeLabel("server.env"))
    }

    @Test
    fun groupsOrderAndEmptyGroupsDropped() {
        val items = listOf(
            Integration(
                id = "a",
                name = "A",
                kind = "personal",
                state = IntegrationState.CONNECTED,
                reason = "registry",
                message = "ok",
                route = "",
                webPath = null,
                providedBy = "registry",
                verified = true,
                checkedAt = null,
                note = null,
            ),
            Integration(
                id = "b",
                name = "B",
                kind = "addon",
                state = IntegrationState.OFF,
                reason = "unavailable",
                message = "Spento",
                route = "server.env",
                webPath = null,
                providedBy = "",
                verified = false,
                checkedAt = null,
                note = null,
            ),
        )
        val groups = IntegrationsUi.groups(items)
        assertEquals(2, groups.size)
        assertEquals("Account personali", groups[0].first)
        assertEquals("Funzioni del server", groups[1].first)
    }

    @Test
    fun stateLabelItalian() {
        assertEquals("Collegato", IntegrationsUi.stateLabel(IntegrationState.CONNECTED))
        assertEquals("Da sistemare", IntegrationsUi.stateLabel(IntegrationState.NEEDS_ACTION))
        assertEquals("Spento", IntegrationsUi.stateLabel(IntegrationState.OFF))
        assertEquals("Fornito dal server", IntegrationsUi.stateLabel(IntegrationState.PROVIDED_BY_SERVER))
        assertEquals("Non disponibile su questo server", IntegrationsUi.stateLabel(IntegrationState.UNAVAILABLE))
    }

    @Test
    fun errorsArray() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{
            "items": [],
            "errors": ["registry", "ingest"]
        }""")
        val d = IntegrationsParser.parse(root)
        assertEquals(listOf("registry", "ingest"), d.errors)
    }

    @Test
    fun templateParsedBlankIsNull() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{"items": [
            {"id": "home_assistant", "kind": "server", "state": "provided_by_server", "template": "home-assistant"},
            {"id": "kiwix", "kind": "addon", "state": "provided_by_server", "template": null},
            {"id": "x", "kind": "addon", "state": "off", "template": ""}
        ]}""")
        val items = IntegrationsParser.parse(root).items
        assertEquals("home-assistant", items[0].template)
        assertNull(items[1].template)
        assertNull(items[2].template)
    }

    @Test
    fun studioPathBasic() {
        assertEquals("/?studio=agents", IntegrationsUi.studioPath("agents"))
    }

    @Test
    fun studioPathWithFocus() {
        assertEquals("/?studio=catalog&focus=github%3Aagent%3Ax", IntegrationsUi.studioPath("catalog", "github:agent:x"))
    }

    @Test
    fun studioPathWithSpace() {
        assertEquals("/?space=ws_1&studio=agents", IntegrationsUi.studioPath("agents", null, "ws_1"))
    }

    @Test
    fun studioPathWithFocusAndSpace() {
        assertEquals("/?space=ws_1&studio=catalog&focus=key", IntegrationsUi.studioPath("catalog", "key", "ws_1"))
    }

    @Test
    fun studioPathEncodesSpecialChars() {
        val path = IntegrationsUi.studioPath("skills", "test key", null)
        assertTrue(path.contains("test%20key"))
    }

    @Test
    fun settingsPathBasic() {
        assertEquals("/?settings=collegamenti", IntegrationsUi.settingsPath("collegamenti"))
    }

    @Test
    fun settingsPathWithSpace() {
        assertEquals("/?space=ws_1&settings=spazi", IntegrationsUi.settingsPath("spazi", "ws_1"))
    }

    @Test
    fun linkNullForNullWebBase() {
        assertNull(IntegrationsUi.link(null, "/?x"))
    }

    @Test
    fun linkNullForHttpWebBase() {
        assertNull(IntegrationsUi.link("http://example.com", "/?x"))
    }

    @Test
    fun linkBuildsHttpsUrl() {
        assertEquals("https://brain.example/?x", IntegrationsUi.link("https://brain.example", "/?x"))
    }

    @Test
    fun linkTrimsTrailingSlash() {
        assertEquals("https://brain.example/?x", IntegrationsUi.link("https://brain.example/", "/?x"))
    }

    @Test
    fun summaryCountsConnected() {
        val items = listOf(
            Integration("a", "A", "personal", IntegrationState.CONNECTED, "", "", "", null, "", false, null, null),
            Integration("b", "B", "personal", IntegrationState.PROVIDED_BY_SERVER, "", "", "", null, "", false, null, null),
        )
        val (connected, needs) = IntegrationsUi.summary(items)
        assertEquals(2, connected)
        assertEquals(0, needs)
    }

    @Test
    fun summaryCountsNeedsAction() {
        val items = listOf(
            Integration("a", "A", "personal", IntegrationState.NEEDS_ACTION, "", "", "", null, "", false, null, null),
            Integration("b", "B", "personal", IntegrationState.OFF, "", "", "", null, "", false, null, null),
        )
        val (connected, needs) = IntegrationsUi.summary(items)
        assertEquals(0, connected)
        assertEquals(1, needs)
    }

    @Test
    fun summaryEmpty() {
        val (connected, needs) = IntegrationsUi.summary(emptyList())
        assertEquals(0, connected)
        assertEquals(0, needs)
    }

    @Test
    fun cardContractFieldsAreParsedAndAnOlderServerStillWorks() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{
            "version": 1, "web_base": "https://brain.example",
            "items": [
                {"id": "bank:aaaaaaaaaaaa", "name": "Example Bank", "kind": "bank", "state": "needs_action", "reason": "consent_expired",
                 "reason_code": "consent_expired", "message": "x", "last_ok_at": "2026-12-01T08:00:00+00:00",
                 "actions": [{"id": "reconnect", "web": "/?tab=finanza"}, {"id": "delete"}, {"id": "configure"}],
                 "configure_at": {"route": "finance.connections", "web": "/?tab=finanza"}},
                {"id": "old", "name": "Old", "kind": "personal", "state": "connected", "reason": "registry", "message": "Collegato",
                 "configure_at": {"route": "settings.links", "web": "/?settings=collegamenti"}}
            ], "errors": []}""")
        val items = IntegrationsParser.parse(root).items
        val bank = items[0]
        assertEquals("consent_expired", bank.code)
        assertEquals("2026-12-01T08:00:00+00:00", bank.lastOkAt)
        assertEquals(listOf("reconnect", "configure"), bank.actions)       // an unknown action id is dropped
        assertTrue(bank.canReconnect)
        val old = items[1]
        assertEquals("registry", old.code)                                  // no reason_code: the old field is the code
        assertNull(old.lastOkAt)
        assertTrue(old.actions.isEmpty() && !old.canReconnect)
    }

    @Test
    fun bankFeedsHaveTheirOwnGroup() {
        val bank = Integration("bank:a", "B", "bank", IntegrationState.CONNECTED, "registry", "", "finance.connections", "/?tab=finanza", "finance", true, null, null)
        val addon = Integration("k", "K", "addon", IntegrationState.OFF, "", "", "", null, "", false, null, null)
        assertEquals(listOf("Conti bancari", "Funzioni del server"), IntegrationsUi.groups(listOf(addon, bank)).map { it.first })
    }
}
