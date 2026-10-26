package io.github.enricof64.eri.chat.projects

import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.ProjectCode
import io.github.enricof64.eri.shared.work.ProjectLink
import io.github.enricof64.eri.shared.work.Ticket
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.boolean

enum class WorkTab { CHAT, CODE, ARCHITECTURE, TICKETS, FOLDERS, SETTINGS }

data class Loadable<T>(val loading: Boolean = true, val value: T? = null, val error: String? = null)

/** One open PR of the «Codice» tab with its CI and, when an ERI Code session opened it, «Mergia». */
data class PrRow(
    val number: Int,
    val title: String,
    val url: String?,
    val draft: Boolean,
    val head: String?,
    val ci: String, /* success|failure|pending|none */
    val sessionId: String?,
    val mergeReady: Boolean,
)

data class FolderLinkRow(
    val kind: String, /* nextcloud_folder|note_folder|code_path|knowledge */
    val ref: String,
    val provider: String? = null,
)

object WorkProjectModel {
    val PROJECT_COLORS = listOf(
        "#e5484d",  // rose
        "#f76b15",  // orange
        "#ffc53d",  // amber
        "#30a46c",  // aqua
        "#12a594",  // teal
        "#0090ff",  // blue
        "#6e56cf",  // purple
        "#d6409f",  // magenta
    )

    fun isColor(s: String?): Boolean {
        if (s == null || s.isEmpty()) return false
        if (!s.startsWith("#")) return false
        if (s.length != 7) return false
        return runCatching { Integer.parseUnsignedInt(s.substring(1), 16); true }.getOrDefault(false)
    }

    /**
     * PR rows: CI from the matching session's pr (same number), else the latest
     * forge run on the PR's head branch (conclusion success→success,
     * failure|cancelled|timed_out→failure, status not completed→pending),
     * else none.
     */
    fun prRows(code: ProjectCode?): List<PrRow> {
        if (code == null || !code.available) return emptyList()

        val pulls = code.forge?.pulls.orEmpty()
        if (pulls.isEmpty()) return emptyList()

        // Map: PR number -> session ID (if a session opened that PR)
        val sessionByPrNumber = mutableMapOf<Int, String>()
        for (session in code.sessions) {
            val prNumber = session["pr"]?.let { (it as? JsonObject)?.get("number")?.jsonPrimitive?.int }
            if (prNumber != null) {
                val sessionId = session["id"]?.jsonPrimitive?.content
                if (sessionId != null) {
                    sessionByPrNumber[prNumber] = sessionId
                }
            }
        }

        return pulls.map { pull ->
            val sessionId = sessionByPrNumber[pull.number]
            val ciStatus = if (sessionId != null) {
                // Find the session and get its CI status
                val session = code.sessions.find { it["id"]?.jsonPrimitive?.content == sessionId }
                val pr = session?.get("pr") as? JsonObject
                pr?.get("ci")?.let { (it as? JsonObject)?.get("state")?.jsonPrimitive?.content } ?: "none"
            } else {
                // Use the latest forge run on the PR's head branch
                val headBranch = pull.head
                val runOnBranch = code.forge?.ci.orEmpty().find { it.branch == headBranch }
                when {
                    runOnBranch == null -> "none"
                    runOnBranch.conclusion == "success" -> "success"
                    runOnBranch.conclusion in listOf("failure", "cancelled", "timed_out") -> "failure"
                    runOnBranch.status != "completed" -> "pending"
                    else -> "none"
                }
            }

            val mergeReady = if (sessionId != null) {
                val session = code.sessions.find { it["id"]?.jsonPrimitive?.content == sessionId }
                val pr = session?.get("pr") as? JsonObject
                val merged = pr?.get("merged")?.jsonPrimitive?.boolean ?: false
                val ready = pr?.get("merge_ready")?.jsonPrimitive?.boolean ?: false
                !merged && ready
            } else {
                false
            }

            PrRow(
                number = pull.number,
                title = pull.title,
                url = pull.url,
                draft = pull.draft,
                head = pull.head,
                ci = ciStatus,
                sessionId = sessionId,
                mergeReady = mergeReady,
            )
        }
    }

    /** The project's local folders: `code_path` link refs. */
    fun localFolders(links: List<ProjectLink>): List<String> {
        return links
            .filter { it.kind == "code_path" }
            .map { it.ref }
    }

    /**
     * «Cartelle»: nextcloud_folder and note_folder links of the project,
     * then the chat folder's knowledge folders (kind "knowledge", provider = KnowledgeFolder.provider, ref = path).
     */
    fun folderRows(links: List<ProjectLink>, knowledge: List<KnowledgeFolder>): List<FolderLinkRow> {
        val result = mutableListOf<FolderLinkRow>()

        // Add nextcloud_folder and note_folder links
        links
            .filter { it.kind in listOf("nextcloud_folder", "note_folder") }
            .mapTo(result) { FolderLinkRow(kind = it.kind, ref = it.ref) }

        // Add knowledge folders
        knowledge
            .mapTo(result) { FolderLinkRow(kind = "knowledge", ref = it.path, provider = it.provider) }

        return result
    }

    /**
     * Split for «Progetti»: first = «Progetti di lavoro» (managed, or space_id and brain_project_id both set),
     * second = «Cartelle mie» (the rest, system folders last). Order kept otherwise.
     */
    fun split(projects: List<HistoryProject>): Pair<List<HistoryProject>, List<HistoryProject>> {
        val work = mutableListOf<HistoryProject>()
        val mine = mutableListOf<HistoryProject>()

        for (project in projects) {
            val isWork = project.managed || (project.spaceId != null && project.brainProjectId != null)
            if (isWork) {
                work.add(project)
            } else {
                mine.add(project)
            }
        }

        // System folders last in mine
        val (nonSystem, system) = mine.partition { !it.system }
        return work to (nonSystem + system)
    }

    /**
     * Work spaces where the person may convert a folder (owner/admin):
     * from a list of `Space` (`isWork && canManage`).
     */
    fun convertTargets(spaces: List<Space>): List<Space> {
        return spaces.filter { it.isWork && it.canManage }
    }

    /**
     * Managed folders to merge into: folders where the person is admin,
     * not archived, in work spaces the person can manage.
     */
    fun mergeTargets(folders: List<HistoryProject>, adminSpaces: List<Space>): List<HistoryProject> {
        val adminSpaceIds = adminSpaces.map { it.id }.toSet()
        return folders.filter { it.managed && !it.archived && !it.brainProjectId.isNullOrBlank() && it.spaceId in adminSpaceIds }.sortedBy { it.name.lowercase() }
    }
}
