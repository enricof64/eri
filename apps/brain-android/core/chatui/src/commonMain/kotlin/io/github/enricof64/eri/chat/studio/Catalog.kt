// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.studio

import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.shared.history.AgentTemplate
import io.github.enricof64.eri.shared.history.AgentTemplates
import io.github.enricof64.eri.shared.history.AgentHubRef
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HubCatalog
import io.github.enricof64.eri.shared.model.IntegrationsUi

enum class CatalogAction { USE_TEMPLATE, INSTALL, INSTALL_ON_WEB, OPEN, UPDATE_ON_WEB }

data class CatalogRow(
    val key: String,
    val name: String,
    val description: String,
    val emoji: String?,
    val origin: String?,
    val action: CatalogAction,
    val installedId: String? = null,
    val missingServers: List<String> = emptyList(),
    val template: AgentTemplate? = null,
    val presetId: String? = null,
)

object Catalog {
    /** Web path for a catalog row: `/?studio=catalog&focus=key` */
    fun webPath(row: CatalogRow): String = IntegrationsUi.studioPath("catalog", row.key)

    /**
     * Rows for the Catalogo tab: templates first, then agents from catalog or bundled presets.
     * - Templates: key "tpl:<id>", action USE_TEMPLATE, template set
     * - Agents from catalog.items (if catalog != null) or templates.presets (bundled):
     *   - installed null & bundled → action INSTALL
     *   - installed null & !bundled → action INSTALL_ON_WEB
     *   - installed != null & sha256 differ → action UPDATE_ON_WEB
     *   - installed != null & sha256 same → action OPEN
     * - origin: null for bundled, else hub name (or hub id if name not found)
     */
    fun rows(templates: AgentTemplates?, catalog: HubCatalog?, agents: List<ChatAgent>): List<CatalogRow> {
        val rows = mutableListOf<CatalogRow>()

        // 1. Templates first
        val templatesList = templates?.templates.orEmpty()
        for (tp in templatesList) {
            rows += CatalogRow(
                key = "tpl:${tp.id}",
                name = tp.name,
                description = tp.description,
                emoji = null,
                origin = null,
                action = CatalogAction.USE_TEMPLATE,
                template = tp,
            )
        }

        // 2. Agents: from catalog or bundled presets
        if (catalog != null) {
            // Use catalog items
            for (item in catalog.items) {
                val installed = agents.firstOrNull { it.id == item.installedId }
                val installedSha = installed?.hub?.sha256
                val action = when {
                    item.installedId == null -> {
                        if (item.bundled) CatalogAction.INSTALL else CatalogAction.INSTALL_ON_WEB
                    }
                    installedSha != null && item.sha256 != null && installedSha != item.sha256 -> {
                        CatalogAction.UPDATE_ON_WEB
                    }
                    else -> CatalogAction.OPEN
                }
                val origin = if (item.bundled) null else {
                    catalog.hubs.firstOrNull { it.id == item.hub }?.name ?: item.hub
                }
                rows += CatalogRow(
                    key = item.key,
                    name = item.name,
                    description = item.description,
                    emoji = item.emoji,
                    origin = origin,
                    action = action,
                    installedId = item.installedId,
                    missingServers = item.missingServers,
                    presetId = item.id.takeIf { item.bundled },
                )
            }
        } else {
            // Fallback to bundled presets
            val presets = templates?.presets.orEmpty()
            for (preset in presets) {
                val installed = agents.firstOrNull { it.id == preset.installedId }
                rows += CatalogRow(
                    key = "bundled:${preset.id}",
                    name = preset.name,
                    description = preset.description,
                    emoji = preset.emoji,
                    origin = null,
                    action = if (preset.installedId == null) CatalogAction.INSTALL else CatalogAction.OPEN,
                    installedId = preset.installedId,
                    missingServers = preset.missingServers,
                    presetId = preset.id,
                )
            }
        }

        return rows
    }

    /**
     * Hub error names/ids to display: each hub with error != null.
     */
    fun hubErrors(catalog: HubCatalog?): List<String> {
        if (catalog == null) return emptyList()
        return catalog.hubs.filter { it.error != null }.map { it.name ?: it.id }
    }
}
