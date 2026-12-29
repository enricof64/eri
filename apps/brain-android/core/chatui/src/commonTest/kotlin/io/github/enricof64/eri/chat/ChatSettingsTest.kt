// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.integration_reason_bank_error
import io.github.enricof64.eri.chatui.resources.integration_reason_consent_expired
import io.github.enricof64.eri.chatui.resources.integration_reason_registry
import io.github.enricof64.eri.chatui.resources.integration_reason_token_ok
import io.github.enricof64.eri.chatui.resources.settings_place_links
import io.github.enricof64.eri.chatui.resources.settings_place_tools
import io.github.enricof64.eri.chat.settings.ChatSettings
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.IntegrationState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ChatSettingsTest {
    @Test fun linksFiltersToPersonalAndSpace() {
        val items = listOf(
            Integration("id1", "name1", "personal", IntegrationState.CONNECTED, "", "", "", null, "", false, null, null),
            Integration("id2", "name2", "addon", IntegrationState.OFF, "", "", "", null, "", false, null, null),
            Integration("id3", "name3", "space", IntegrationState.CONNECTED, "", "", "", null, "", false, null, null),
        )
        val links = ChatSettings.links(items)
        assertEquals(2, links.size)
        assertEquals("id1", links[0].id)
        assertEquals("id3", links[1].id)
    }

    @Test fun serverFunctionsFiltersToAddon() {
        val items = listOf(
            Integration("id1", "name1", "personal", IntegrationState.CONNECTED, "", "", "", null, "", false, null, null),
            Integration("id2", "name2", "addon", IntegrationState.OFF, "", "", "", null, "", false, null, null),
            Integration("id3", "name3", "addon", IntegrationState.CONNECTED, "", "", "", null, "", false, null, null),
        )
        val funcs = ChatSettings.serverFunctions(items)
        assertEquals(2, funcs.size)
        assertEquals("id2", funcs[0].id)
        assertEquals("id3", funcs[1].id)
    }

    @Test fun reasonResReturnsStringResourceForKnownCodes() {
        assertEquals(Res.string.integration_reason_registry, ChatSettings.reasonRes("registry"))
        assertEquals(Res.string.integration_reason_token_ok, ChatSettings.reasonRes("token_ok"))
    }

    @Test fun reasonResReturnsNullForUnknownCodes() {
        assertNull(ChatSettings.reasonRes("missing_fields"))
        assertNull(ChatSettings.reasonRes("unknown"))
    }

    @Test fun placeResReturnsStringResourceForKnownRoutes() {
        assertEquals(Res.string.settings_place_links, ChatSettings.placeRes("settings.links"))
        assertEquals(Res.string.settings_place_tools, ChatSettings.placeRes("settings.tools"))
    }

    @Test fun placeResReturnsNullForUnknownRoutes() {
        assertNull(ChatSettings.placeRes("unknown"))
        assertNull(ChatSettings.placeRes(""))
    }

    @Test fun levelToMigrateReturnsNullIfAlreadyMigrated() {
        val server = ChatPrefs(showThinking = true, reasoningDefault = true)
        assertNull(ChatSettings.levelToMigrate(server, alreadyMigrated = true, emptyList()))
    }

    @Test fun levelToMigrateReturnsNullIfServerIsOlder() {
        val server = ChatPrefs(showThinking = true, reasoningDefault = null)
        assertNull(ChatSettings.levelToMigrate(server, alreadyMigrated = false, listOf("high")))
    }

    @Test fun levelToMigrateReturnsNullIfServerHasLevel() {
        val server = ChatPrefs(showThinking = true, reasoningDefault = true, reasoningLevel = "high")
        assertNull(ChatSettings.levelToMigrate(server, alreadyMigrated = false, listOf("low")))
    }

    @Test fun levelToMigrateReturnsNullIfNoDeviceLevels() {
        val server = ChatPrefs(showThinking = true, reasoningDefault = true)
        assertNull(ChatSettings.levelToMigrate(server, alreadyMigrated = false, emptyList()))
    }

    @Test fun levelToMigrateReturnsMostFrequentLevel() {
        val server = ChatPrefs(showThinking = true, reasoningDefault = true)
        val result = ChatSettings.levelToMigrate(server, alreadyMigrated = false, listOf("low", "high", "high"))
        assertEquals("high", result)
    }

    @Test fun levelToMigrateReturnFirstOnTie() {
        val server = ChatPrefs(showThinking = true, reasoningDefault = true)
        val result = ChatSettings.levelToMigrate(server, alreadyMigrated = false, listOf("low", "high"))
        assertEquals("low", result)
    }

    @Test fun linksIncludeTheBankFeeds() {
        val items = listOf(
            Integration("bank:a", "Example Bank", "bank", IntegrationState.NEEDS_ACTION, "consent_expired", "", "finance.connections", null, "finance", true, null, null),
            Integration("kiwix", "Kiwix", "addon", IntegrationState.OFF, "", "", "", null, "", false, null, null),
        )
        assertEquals(listOf("bank:a"), ChatSettings.links(items).map { it.id })
    }

    @Test fun theNewReasonCodesHaveSentences() {
        assertEquals(Res.string.integration_reason_consent_expired, ChatSettings.reasonRes("consent_expired"))
        assertEquals(Res.string.integration_reason_bank_error, ChatSettings.reasonRes("bank_error"))
    }

    @Test fun updatedEpochPrefersLastOkAndIgnoresAFailingCheckTime() {
        val base = Integration("a", "A", "personal", IntegrationState.CONNECTED, "registry", "", "", null, "", true, "2026-12-01T08:00:00Z", null)
        assertEquals(1796112000.0, ChatSettings.updatedEpoch(base.copy(lastOkAt = "2026-12-01T08:00:00Z", checkedAt = "2026-12-09T08:00:00Z")))
        assertEquals(1796112000.0, ChatSettings.updatedEpoch(base))                                    // working: the check time counts
        assertNull(ChatSettings.updatedEpoch(base.copy(state = IntegrationState.NEEDS_ACTION)))        // failing and no last_ok_at: unknown
        assertNull(ChatSettings.updatedEpoch(base.copy(lastOkAt = "not a date")))
    }
}
