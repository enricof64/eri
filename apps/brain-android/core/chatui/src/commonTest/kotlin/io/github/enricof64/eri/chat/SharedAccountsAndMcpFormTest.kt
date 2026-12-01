// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.automation.McpServerForm
import io.github.enricof64.eri.chat.studio.SharedAccounts
import io.github.enricof64.eri.shared.automation.McpServerType
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC 502: «Belongs to» and the tool-source form, now shared with iOS. */
class SharedAccountsAndMcpFormTest {
    @Test fun theSharedAccountsAreTheScopeMinusThePerson() {
        assertEquals(listOf("family"), SharedAccounts.of(listOf("alice", "family"), "alice", inWorkSpace = false))
        // the profile's own account is unknown: the first user of the scope is the person
        assertEquals(listOf("family"), SharedAccounts.of(listOf("alice", "family"), null, inWorkSpace = false))
        assertEquals(emptyList(), SharedAccounts.of(listOf("alice"), "alice", inWorkSpace = false))
        assertEquals(emptyList(), SharedAccounts.of(emptyList(), null, inWorkSpace = false))
    }

    @Test fun aWorkSpaceHasNoSharedAccounts() {
        assertEquals(emptyList(), SharedAccounts.of(listOf("alice", "family"), "alice", inWorkSpace = true))
    }

    @Test fun aSourceFormNeedsANameAndAnHttpAddress() {
        assertTrue(McpServerForm(name = "Notes", url = " https://mcp.example.org/mcp ").isValid)
        assertTrue(McpServerForm(name = "Lan", url = "http://192.0.2.10:8000/mcp").isValid)
        assertFalse(McpServerForm(name = "", url = "https://mcp.example.org/mcp").isValid)
        assertFalse(McpServerForm(name = "x", url = "ftp://x").isValid)
    }

    @Test fun theSecretIsSentOnlyWhenTypedAndTheHeaderDefaultsToAuthorization() {
        val f = McpServerForm(name = "Notes", url = "https://mcp.example.org/mcp")
        assertNull(f.toCreate().auth)
        assertNull(f.toProbe().auth)
        val a = f.copy(authHeader = " ", secret = " Bearer t ").toCreate().auth
        assertEquals("Authorization", a?.header)
        assertEquals("Bearer t", a?.value)
    }

    @Test fun aDocumentAddressTravelsOnlyWithAnOpenApiSource() {
        val f = McpServerForm(name = "Pantry", url = "http://pantry.example:8000", type = McpServerType.OPENAPI, specUrl = " /docs/openapi.json ")
        assertEquals("/docs/openapi.json", f.toCreate().specUrl)
        assertEquals("/docs/openapi.json", f.toProbe().specUrl)
        assertNull(f.copy(type = McpServerType.MCP).toCreate().specUrl)
    }
}
