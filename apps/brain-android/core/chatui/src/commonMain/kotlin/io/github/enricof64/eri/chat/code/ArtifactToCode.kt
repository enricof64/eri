// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

import io.github.enricof64.eri.shared.history.CodeCheckout
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject

/**
 * SPEC §145: «Manda a ERI Code» on an artifact — pure rules (same as the web's
 * `artifacts.js`): the chat's project, the first message, the folder of the form.
 */
object ArtifactToCode {
    private val ART_ID = Regex("^art_[0-9a-f]{1,32}$")
    private val PROJECT_ID = Regex("^[A-Za-z0-9_-]{1,64}$")

    /** A well-formed artifact id, else null. */
    fun validId(id: String?): String? = id?.takeIf { ART_ID.matches(it) }

    /** The Brain project of the chat: its work label, else its chat folder's link; null = no project. */
    fun brainProject(conv: HistoryConversation?, folders: List<HistoryProject>): String? {
        conv ?: return null
        val pid = conv.project?.brainProjectId
            ?: conv.projectId?.let { f -> folders.firstOrNull { it.id == f }?.brainProjectId }
        return pid?.takeIf { PROJECT_ID.matches(it) }
    }

    /** The first message ([template]: `%1$s` the title, `%2$s` the id); the person finishes it. */
    fun task(template: String, title: String, id: String): String {
        val clean = title.split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ").take(120)
        val aid = validId(id).orEmpty()
        val first = clean.ifEmpty { aid }
        // String.format is JVM-only: the two positional conversions (and %%) are all the template uses
        return Regex("%(?:([12])\\\$s|%)").replace(template) { m -> if (m.groupValues[1].isEmpty()) "%" else if (m.groupValues[1] == "1") first else aid }
    }

    /**
     * The folder of the new-session form for [projectId]: a work row names its project;
     * a personal one is the [checkout]'s folder. null = the person picks it.
     */
    fun folderFor(projects: List<CodeProject>, projectId: String?, checkout: CodeCheckout?): String? {
        if (projectId.isNullOrEmpty()) return null
        projects.firstOrNull { it.projectId == projectId || it.project?.id == projectId }?.let { return it.path }
        val path = checkout?.takeIf { it.mode == CodeSessionSource.WORKTREE || it.mode == CodeSessionSource.DIRECT }?.path
            ?: return null
        return projects.firstOrNull { it.path == path }?.path
    }
}
