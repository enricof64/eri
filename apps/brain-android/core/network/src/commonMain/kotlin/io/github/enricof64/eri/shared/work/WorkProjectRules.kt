// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.work

import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.nav.BrainUri
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive

data class UpstreamState(val fullName: String?, val ahead: Int?, val behind: Int?)

/**
 * Pure functions for the work project hub's UI (SPEC §61–§63): colors, visibility rules, link formatting.
 * No IO, no dependencies on Android or platform APIs.
 */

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

/** What the Architettura tab says when there is no diagram, in words chosen by the app. */
enum class ArchNotice { NOT_READY, NO_REPO, NO_PERMISSION, NOT_CONFIGURED, EMPTY_SCOPE, UNAVAILABLE }

object WorkProjectRules {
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
        // Use regex instead of Integer.parseUnsignedInt (no java.* in commonMain)
        return Regex("^#[0-9A-Fa-f]{6}$").matches(s)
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
            val prNumber = session["pr"]?.let { (it as? JsonObject)?.get("number")?.jsonPrimitive?.intOrNull }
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
                val merged = pr?.get("merged")?.jsonPrimitive?.booleanOrNull ?: false
                val ready = pr?.get("merge_ready")?.jsonPrimitive?.booleanOrNull ?: false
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
     * Map ArchitectureView.reason to ArchNotice:
     * - no_graph, no_compose → NOT_READY
     * - no_repo → NO_REPO
     * - no_code_permission → NO_PERMISSION
     * - not_configured → NOT_CONFIGURED
     * - empty_scope, bad_scope → EMPTY_SCOPE
     * - anything else (incl. null, unavailable) → UNAVAILABLE
     */
    fun archNotice(reason: String?): ArchNotice = when (reason) {
        "no_graph", "no_compose" -> ArchNotice.NOT_READY
        "no_repo" -> ArchNotice.NO_REPO
        "no_code_permission" -> ArchNotice.NO_PERMISSION
        "not_configured" -> ArchNotice.NOT_CONFIGURED
        "empty_scope", "bad_scope" -> ArchNotice.EMPTY_SCOPE
        else -> ArchNotice.UNAVAILABLE
    }

    /**
     * `brain://work/<space>/projects/<project>` (ids percent-encoded with BrainUri.percentEncode).
     */
    fun workProjectUri(spaceId: String, projectId: String): String {
        val encodedSpace = BrainUri.percentEncode(spaceId)
        val encodedProject = BrainUri.percentEncode(projectId)
        return "brain://work/$encodedSpace/projects/$encodedProject"
    }

    /**
     * The dashboard page of the project: `<serverUrl without trailing slashes>/?space=<enc>&project=<enc>`.
     */
    fun webUrl(serverUrl: String, spaceId: String, projectId: String): String {
        val url = serverUrl.trim().trimEnd('/')
        val encodedSpace = BrainUri.percentEncode(spaceId)
        val encodedProject = BrainUri.percentEncode(projectId)
        return "$url/?space=$encodedSpace&project=$encodedProject"
    }

    /**
     * Builds a folder path for browsing: nextcloud parent "/" → "/name", else "$parent/name";
     * notes parent "" → "name", else "$parent/name". Returns null if the name is blank,
     * contains '/', '\\', or is "." or "..".
     */
    fun newFolderPath(kind: String, parent: String, name: String): String? {
        val trimmed = name.trim()
        if (trimmed.isEmpty() || trimmed.contains('/') || trimmed.contains('\\') || trimmed == "." || trimmed == "..") {
            return null
        }
        return when (kind) {
            "nextcloud_folder" -> if (parent == "/") "/$trimmed" else "$parent/$trimmed"
            "note_folder" -> if (parent.isEmpty()) trimmed else "$parent/$trimmed"
            else -> null
        }
    }

    /**
     * Whether a folder path is pickable (can be linked). False at the root ("/" or "").
     */
    fun canPick(kind: String, path: String): Boolean {
        return when (kind) {
            "nextcloud_folder" -> path != "/"
            "note_folder" -> path.isNotEmpty()
            else -> false
        }
    }

    /**
     * Extracts upstream state from ForgeUpstream: full_name, ahead, behind, or null if upstream is absent.
     */
    fun upstreamLine(upstream: ForgeUpstream?): UpstreamState? {
        return upstream?.let { UpstreamState(it.fullName, it.aheadBy, it.behindBy) }
    }

    /**
     * Extracts node/edge stats from ArchSummary's JsonObject stats: returns Pair(nodes, edges) if both
     * are present as integers, else null.
     */
    fun archStats(arch: ArchSummary?): Pair<Int, Int>? {
        val stats = arch?.stats ?: return null
        val nodes = (stats["nodes"] as? JsonObject)?.let { it.jsonPrimitive.intOrNull } ?: stats["nodes"]?.jsonPrimitive?.intOrNull
        val edges = (stats["edges"] as? JsonObject)?.let { it.jsonPrimitive.intOrNull } ?: stats["edges"]?.jsonPrimitive?.intOrNull
        return if (nodes != null && edges != null) Pair(nodes, edges) else null
    }

    /**
     * Categorize an activity item by kind: "ticket" for ticket_*, "commit", "pr", "ci", "code", "routine", else "other".
     */
    fun activityGroup(kind: String): String = when {
        kind.startsWith("ticket_") -> "ticket"
        kind == "commit" -> "commit"
        kind == "pr_open" || kind == "pr" -> "pr"
        kind == "ci" -> "ci"
        kind == "code_session" -> "code"
        kind == "routine_run" -> "routine"
        else -> "other"
    }

    /**
     * Merge new activity items with old ones: append new items, drop duplicates by (kind, at, ref),
     * then sort newest-first (by at descending).
     */
    fun mergeActivity(old: List<ActivityItem>, new: List<ActivityItem>): List<ActivityItem> {
        val seen = mutableSetOf<Triple<String, String?, String?>>()
        val result = mutableListOf<ActivityItem>()

        // Add old items (they are already in order newest-first)
        for (item in old) {
            val key = Triple(item.kind, item.at, item.ref)
            if (seen.add(key)) result.add(item)
        }

        // Add new items that are not duplicates, maintaining newest-first order
        for (item in new) {
            val key = Triple(item.kind, item.at, item.ref)
            if (seen.add(key)) result.add(0, item)  // Insert at beginning to keep newest-first
        }

        // Final sort by at descending to ensure correct order
        return result.sortedByDescending { it.at }
    }

    /**
     * Goal progress fraction: done / total, or 0 when total is 0.
     */
    fun goalFraction(goal: Goal?): Float {
        if (goal == null) return 0f
        return if (goal.progress.total == 0) 0f else goal.progress.done.toFloat() / goal.progress.total
    }

    /**
     * Goal label: "done/total".
     */
    fun goalLabel(goal: Goal?): String {
        if (goal == null) return "0/0"
        return "${goal.progress.done}/${goal.progress.total}"
    }

    /**
     * Budget fraction: max of tokens/limit and amount/limit (for the progress bar).
     * Returns null if no limit is set.
     */
    fun budgetFraction(view: BudgetView?): Float? {
        if (view == null) return null
        val fractions = listOfNotNull(
            view.limits.monthlyTokens?.takeIf { it > 0 }?.let { limit -> view.usage.tokens.toFloat() / limit },
            view.limits.monthlyAmount?.takeIf { it > 0 }?.let { limit -> (view.usage.amount / limit).toFloat() },
        )
        return fractions.maxOrNull()
    }

    /**
     * Format tokens: "950", "12,3k", "1,2M" with Italian decimal comma.
     */
    /** "%.1f" without the JVM-only String.format (half-up, always a dot). */
    private fun oneDecimal(x: Double): String {
        val t = kotlin.math.round(x * 10).toLong()
        return "${t / 10}.${t % 10}"
    }

    fun formatTokens(n: Long): String {
        return when {
            n < 1000 -> n.toString()
            n < 1_000_000 -> {
                val k = n / 1000.0
                oneDecimal(k).replace(".", ",").removeSuffix(",0") + "k"
            }
            else -> {
                val m = n / 1_000_000.0
                oneDecimal(m).replace(".", ",").removeSuffix(",0") + "M"
            }
        }
    }

    /**
     * Schedule summary line: brief description of the schedule (cron, daily, weekly, etc.).
     * Used in the UI to show when a routine runs next.
     */
    fun scheduleLine(schedule: io.github.enricof64.eri.shared.work.ScheduleSpecDto?): String {
        if (schedule == null) return ""
        return when (schedule.kind) {
            "daily" -> schedule.time ?: "daily"
            "weekly" -> {
                val days = (schedule.days ?: emptyList()).joinToString(", ").takeIf { it.isNotEmpty() } ?: "weekly"
                "$days ${schedule.time ?: ""}"
            }
            "cron" -> schedule.cron ?: "cron"
            else -> schedule.kind
        }
    }
}
