package io.github.enricof64.eri.chat.settings

import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.IntegrationState

/** Pure logic for the Impostazioni page: no Android imports except R. */
object ChatSettings {

    /** Links (kind "personal" or "space"), in server order. */
    fun links(items: List<Integration>): List<Integration> =
        items.filter { it.kind == "personal" || it.kind == "space" }

    /** Server functions (kind "addon"), in server order. */
    fun serverFunctions(items: List<Integration>): List<Integration> =
        items.filter { it.kind == "addon" }

    /** String resource id for an integration state. */
    fun stateRes(s: IntegrationState): Int = when (s) {
        IntegrationState.CONNECTED -> R.string.integration_state_connected
        IntegrationState.NEEDS_ACTION -> R.string.integration_state_needs_action
        IntegrationState.OFF -> R.string.integration_state_off
        IntegrationState.PROVIDED_BY_SERVER -> R.string.integration_state_provided_by_server
        IntegrationState.UNAVAILABLE -> R.string.integration_state_unavailable
    }

    /** String resource id for an integration reason code, or null to show the server message. */
    fun reasonRes(reason: String): Int? = when (reason) {
        "registry" -> R.string.integration_reason_registry
        "server_env" -> R.string.integration_reason_server_env
        "server_declared" -> R.string.integration_reason_server_declared
        "ingest_ran" -> R.string.integration_reason_ingest_ran
        "ingest_error" -> R.string.integration_reason_ingest_error
        "not_set" -> R.string.integration_reason_not_set
        "not_installed" -> R.string.integration_reason_not_installed
        "no_github_app" -> R.string.integration_reason_no_github_app
        "broken" -> R.string.integration_reason_broken
        "disabled" -> R.string.integration_reason_disabled
        "token_ok" -> R.string.integration_reason_token_ok
        "token_failed" -> R.string.integration_reason_token_failed
        "token_unchecked" -> R.string.integration_reason_token_unchecked
        "tools_ok" -> R.string.integration_reason_tools_ok
        "tool_error" -> R.string.integration_reason_tool_error
        "probe_ok" -> R.string.integration_reason_probe_ok
        "probe_failed" -> R.string.integration_reason_probe_failed
        "default" -> R.string.integration_reason_default
        else -> null  // missing_fields and unknown codes: show server message
    }

    /** String resource id for a settings page place, or null for unknown routes. */
    fun placeRes(route: String): Int? = when (route) {
        "settings.links" -> R.string.settings_place_links
        "settings.connectors" -> R.string.settings_place_connectors
        "settings.models" -> R.string.settings_place_models
        "settings.tools" -> R.string.settings_place_tools
        "settings.github_app" -> R.string.settings_place_links
        "settings.spaces" -> R.string.settings_place_spaces
        "server.env" -> R.string.settings_place_server_env
        else -> null
    }

    /**
     * The reasoning level to push once to the server: null if already migrated,
     * or the server is newer (has reasoningDefault), or already has a level, or
     * the device has no levels stored. Otherwise the most frequent level in
     * deviceLevels (ties go to the first occurrence).
     */
    fun levelToMigrate(
        server: io.github.enricof64.eri.shared.history.ChatPrefs,
        alreadyMigrated: Boolean,
        deviceLevels: List<String>,
    ): String? {
        if (alreadyMigrated) return null
        if (server.reasoningDefault == null) return null  // older server
        if (server.reasoningLevel != null) return null    // server already has one
        if (deviceLevels.isEmpty()) return null           // no device levels to migrate

        // Most frequent level, ties go to first occurrence
        return deviceLevels
            .groupingBy { it }
            .eachCount()
            .maxByOrNull { it.value }
            ?.key
    }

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
