// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.settings

import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.IntegrationState
import org.jetbrains.compose.resources.StringResource
import io.github.enricof64.eri.chatui.resources.*

/** Pure logic for the Impostazioni page. */
object ChatSettings {

    /** Links (kind "personal" or "space"), in server order. */
    fun links(items: List<Integration>): List<Integration> =
        items.filter { it.kind == "personal" || it.kind == "space" || it.kind == "bank" }

    /** Server functions (kind "addon"), in server order. */
    fun serverFunctions(items: List<Integration>): List<Integration> =
        items.filter { it.kind == "addon" }

    /** String resource id for an integration state. */
    fun stateRes(s: IntegrationState): StringResource = when (s) {
        IntegrationState.CONNECTED -> Res.string.integration_state_connected
        IntegrationState.NEEDS_ACTION -> Res.string.integration_state_needs_action
        IntegrationState.OFF -> Res.string.integration_state_off
        IntegrationState.PROVIDED_BY_SERVER -> Res.string.integration_state_provided_by_server
        IntegrationState.UNAVAILABLE -> Res.string.integration_state_unavailable
    }

    /** [Integration.lastOkAt] (or the check time while it works) as epoch seconds; null when absent or not a date. */
    fun updatedEpoch(item: Integration): Double? {
        val iso = item.lastOkAt ?: item.checkedAt.takeIf {
            item.state == IntegrationState.CONNECTED || item.state == IntegrationState.PROVIDED_BY_SERVER
        } ?: return null
        return runCatching { kotlin.time.Instant.parse(iso).toEpochMilliseconds() / 1000.0 }.getOrNull()
    }

    /** String resource id for an integration reason code, or null to show the server message. */
    fun reasonRes(reason: String): StringResource? = when (reason) {
        "registry" -> Res.string.integration_reason_registry
        "server_env" -> Res.string.integration_reason_server_env
        "server_declared" -> Res.string.integration_reason_server_declared
        "ingest_ran" -> Res.string.integration_reason_ingest_ran
        "ingest_error" -> Res.string.integration_reason_ingest_error
        "not_set" -> Res.string.integration_reason_not_set
        "not_installed" -> Res.string.integration_reason_not_installed
        "no_github_app" -> Res.string.integration_reason_no_github_app
        "broken" -> Res.string.integration_reason_broken
        "disabled" -> Res.string.integration_reason_disabled
        "token_ok" -> Res.string.integration_reason_token_ok
        "token_failed" -> Res.string.integration_reason_token_failed
        "token_unchecked" -> Res.string.integration_reason_token_unchecked
        "tools_ok" -> Res.string.integration_reason_tools_ok
        "tool_error" -> Res.string.integration_reason_tool_error
        "probe_ok" -> Res.string.integration_reason_probe_ok
        "probe_failed" -> Res.string.integration_reason_probe_failed
        "default" -> Res.string.integration_reason_default
        "needs_reauth" -> Res.string.integration_reason_needs_reauth
        "sync_errors" -> Res.string.integration_reason_sync_errors
        "consent_expired" -> Res.string.integration_reason_consent_expired
        "consent_expiring" -> Res.string.integration_reason_consent_expiring
        "bank_error" -> Res.string.integration_reason_bank_error
        "bank_stale" -> Res.string.integration_reason_bank_stale
        "bank_paused" -> Res.string.integration_reason_bank_paused
        else -> null  // missing_fields and unknown codes: show server message
    }

    /** String resource id for a settings page place, or null for unknown routes. */
    fun placeRes(route: String): StringResource? = when (route) {
        "settings.links" -> Res.string.settings_place_links
        "settings.connectors" -> Res.string.settings_place_connectors
        "settings.models" -> Res.string.settings_place_models
        "settings.tools" -> Res.string.settings_place_tools
        "settings.github_app" -> Res.string.settings_place_links
        "settings.spaces" -> Res.string.settings_place_spaces
        "server.env" -> Res.string.settings_place_server_env
        else -> null
    }

    /** See [ReasoningMigration.levelToMigrate] (shared with ERI Chat's view model in :core:chatui). */
    fun levelToMigrate(
        server: io.github.enricof64.eri.shared.history.ChatPrefs,
        alreadyMigrated: Boolean,
        deviceLevels: List<String>,
    ): String? = ReasoningMigration.levelToMigrate(server, alreadyMigrated, deviceLevels)

    /** Available models (available = true), in list order. */
    fun modelChoices(list: CodeModelList): List<CodeModelInfo> =
        list.results.filter { it.available }

    /**
     * Reasoning levels for a specific model, or the auto/default model levels if modelId is null/blank.
     * Empty if none configured.
     */
    fun levelChoices(list: CodeModelList, modelId: String?): List<String> {
        if (modelId?.isNotBlank() != true) {
            return list.defaultModel?.thinking?.reasoningLevels ?: list.auto?.reasoningLevels ?: emptyList()
        }
        return list.results.firstOrNull { it.id == modelId }?.thinking?.reasoningLevels ?: emptyList()
    }
}
