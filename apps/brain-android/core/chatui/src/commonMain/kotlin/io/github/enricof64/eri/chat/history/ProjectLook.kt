// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.history

import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.ProjectPatch

/** The icons and colours a project can take (SPEC §21.8), and the rules to pick, clear and send them. */
object ProjectLook {
    val ICONS = listOf("📁", "💼", "🏠", "✈️", "💡", "📚", "🛠️", "🎯", "🧪", "💰", "❤️", "🎨")
    val COLORS = listOf("#f4b860", "#7fd6c8", "#b3a6ff", "#ff8a80", "#8ab4f8", "#a5d6a7", "#f48fb1", "#cfd8dc")

    /** Tapping the picked one again clears it (null); any other tap picks it. Colours compare case-insensitively. */
    fun toggle(current: String?, tapped: String): String? = if (same(current, tapped)) null else tapped

    fun same(a: String?, b: String?): Boolean = a != null && b != null && a.equals(b, ignoreCase = true)

    /**
     * The body of the edit. The wire format (`BrainJson`, explicitNulls = false) drops nulls, so a cleared icon or
     * colour has to travel as `""` — which the server reads as «no icon / no colour» — or a pick could never be undone.
     */
    fun patch(
        existing: HistoryProject, name: String, description: String, instructions: String, icon: String?, color: String?,
        knowledgeFolders: List<KnowledgeFolder>?, defaultAgentId: String?,
    ): ProjectPatch = ProjectPatch(
        name, description.trim(),
        instructions.trim().takeUnless { existing.system },
        icon = icon ?: if (existing.icon.isNullOrEmpty()) null else "",
        color = color ?: if (existing.color.isNullOrEmpty()) null else "",
        knowledgeFolders = knowledgeFolders.takeUnless { existing.system },
        // "" clears it on the server; unchanged = not sent
        defaultAgentId = if (defaultAgentId == existing.defaultAgentId) null else defaultAgentId.orEmpty(),
    )
}
