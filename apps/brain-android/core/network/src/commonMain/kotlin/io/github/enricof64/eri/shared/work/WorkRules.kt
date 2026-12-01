// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.work

import kotlin.math.roundToLong
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * The pure rules of the Lavoro shell (SPEC §77): the default workflow, the
 * board columns, what «due» means today, which errors the person is told
 * about in words. No I/O: unit-tested in commonTest.
 */
object WorkRules {
    /** Categories whose tickets are not «open» (SPEC §58.2). */
    val CLOSED = setOf("done", "cancelled")

    /** The label an agent's «proposed done» leaves on a ticket (brain-assist SPEC §423.3). */
    const val PROPOSED_DONE_LABEL = "proposed-done"

    /**
     * An agent asked to close this ticket and a person has not yet (SPEC §423.3): the server moved it to `review`
     * (or to the first started status when the project has none) with the label and a `proposed done: <note>` comment.
     * Only an open ticket can be «proposed done»; the label alone is enough, the comment only backs up a `review` ticket.
     * Nothing is inferred when none of these is present, so a server without the flag shows nothing.
     */
    fun proposedDone(t: Ticket): Boolean = t.open && (
        t.labels.any { it.equals(PROPOSED_DONE_LABEL, ignoreCase = true) } ||
            (t.statusCategory == "review" && t.comments.any { it.body.trimStart().startsWith("proposed done:", ignoreCase = true) })
        )

    /** The agent's own note of a «proposed done» (the text after `proposed done:` of the newest such comment), or "". */
    fun proposedDoneNote(t: Ticket): String =
        t.comments.lastOrNull { it.body.trimStart().startsWith("proposed done:", ignoreCase = true) }
            ?.body?.trimStart()?.drop("proposed done:".length)?.trim().orEmpty().take(500)

    /** The default workflow of a project that never customised it (design §2). */
    val DEFAULT_WORKFLOW = listOf(
        WorkflowStatus("backlog", "Backlog", "backlog"),
        WorkflowStatus("todo", "Da fare", "unstarted"),
        WorkflowStatus("in_progress", "In corso", "started"),
        WorkflowStatus("in_review", "In revisione", "review"),
        WorkflowStatus("done", "Fatto", "done"),
        WorkflowStatus("cancelled", "Annullato", "cancelled"),
    )

    /** The board's columns, left to right: what is moving first. */
    val BOARD = listOf("started", "unstarted", "review", "backlog")

    val TYPES = listOf("task", "bug", "feature", "chore", "question")

    /** ERI as an assignee and as the author of its replies (SPEC §85): not a person. */
    const val ERI = "agent:eri"

    fun isEri(who: String?): Boolean = who == ERI

    /**
     * What the person typed in «Chiudi con PR», cleaned for the server (which
     * checks it against the project's repository): a number (`12`, `#12`) or
     * an https link to a pull request; null when it is neither.
     */
    fun prInput(raw: String?): String? {
        val v = raw?.trim().orEmpty()
        if (PR_NUMBER.matches(v)) return v.trimStart('#').takeIf { it.trimStart('0').isNotEmpty() }
        if (PR_LINK.matches(v)) return v
        return null
    }

    private val PR_NUMBER = Regex("^#?\\d{1,9}$")
    private val PR_LINK = Regex("^https?://[^\\s/@]+/[^\\s/]+/[^\\s/]+/pulls?/\\d{1,9}(/\\S*)?$")
    val PRIORITIES = listOf("none", "low", "medium", "high", "urgent")

    /** The workflow to show: the server's when it has one, else the default. */
    fun workflow(w: Workflow?): List<WorkflowStatus> = w?.statuses?.takeIf { it.isNotEmpty() } ?: DEFAULT_WORKFLOW

    /** Open tickets grouped by board column (only categories of [BOARD]), each column newest first. */
    fun board(tickets: List<Ticket>): List<Pair<String, List<Ticket>>> =
        BOARD.map { cat -> cat to tickets.filter { it.statusCategory == cat }.sortedByDescending { it.updatedAt.orEmpty() } }

    enum class Due { OVERDUE, TODAY, TOMORROW, SOON, LATER, NONE }

    /** Where `due` (`YYYY-MM-DD`) falls against [today] (`YYYY-MM-DD`). ISO dates compare as strings. */
    fun due(due: String?, today: String, tomorrow: String, inThreeDays: String): Due {
        val d = due?.take(10)?.takeIf { ISO_DATE.matches(it) } ?: return Due.NONE
        return when {
            d < today -> Due.OVERDUE
            d == today -> Due.TODAY
            d == tomorrow -> Due.TOMORROW
            d <= inThreeDays -> Due.SOON
            else -> Due.LATER
        }
    }

    private val ISO_DATE = Regex("^\\d{4}-\\d{2}-\\d{2}$")

    /**
     * «Assegnati a me» of Oggi: every work space's assigned tickets of [space]
     * (or all when null), no duplicates, due first (overdue on top), then the
     * most recently touched.
     */
    fun assignedToMe(work: MyWork, space: String?): List<Ticket> =
        work.spaces.filter { space == null || it.space.id == space }
            .flatMap { s -> s.assigned.map { it.copy(spaceId = it.spaceId ?: s.space.id) } }
            .distinctBy { it.id }
            .sortedWith(compareBy<Ticket> { it.due?.take(10) ?: "9999" }.thenByDescending { it.updatedAt.orEmpty() })

    /** The tickets of the person's work spaces that wait on their review. */
    fun inReview(work: MyWork, space: String?): List<Ticket> =
        work.spaces.filter { space == null || it.space.id == space }.flatMap { it.inReview }.distinctBy { it.id }

    /** Error codes said in words (strings live in the app); null = show the server's message. */
    enum class Problem { CONFLICT, FORBIDDEN, NOT_FOUND, ARCHIVED, BAD_ASSIGNEE, NOT_CONFIGURED, OFFLINE, SPACES_OFF, FILE_TOO_LARGE, TOO_MANY_FILES }

    fun problem(status: Int, code: String?): Problem? = when {
        status == 0 -> Problem.OFFLINE
        code == "tickets.file_too_large" || status == 413 -> Problem.FILE_TOO_LARGE
        code == "tickets.too_many_attachments" -> Problem.TOO_MANY_FILES
        code == "tickets.conflict" || code == "docs.conflict" || code == "tickets.version_required" -> Problem.CONFLICT
        code == "tickets.project_archived" -> Problem.ARCHIVED
        code == "tickets.bad_assignee" -> Problem.BAD_ASSIGNEE
        code == "spaces.disabled" -> Problem.SPACES_OFF
        code == "not_configured" -> Problem.NOT_CONFIGURED
        code == "space.forbidden" || code == "tickets.not_author" || code == "sync.person_only" || status == 403 -> Problem.FORBIDDEN
        code == "tickets.not_found" || code == "project.not_found" || code == "space.not_found" || status == 404 -> Problem.NOT_FOUND
        else -> null
    }

    /** The project's primary repo and its mirrors (SPEC §52). */
    fun repos(links: List<ProjectLink>): Pair<ProjectLink?, List<ProjectLink>> {
        val repos = links.filter { it.kind == "repo" }
        val primary = repos.firstOrNull { it.role == "primary" } ?: repos.firstOrNull { it.role == null }
        return primary to repos.filter { it !== primary }
    }

    /** The linked ERI Note folder / Nextcloud folder (SPEC §62). */
    fun folder(links: List<ProjectLink>, kind: String): String? = links.firstOrNull { it.kind == kind }?.ref?.takeIf { it.isNotBlank() }

    /** A short CI state of the latest run: `ok`, `failed`, `running` or null. */
    fun ciState(forge: ForgeView?): String? {
        val run = forge?.ci?.firstOrNull() ?: return null
        return when {
            run.status != null && run.status != "completed" -> "running"
            run.conclusion == "success" -> "ok"
            run.conclusion in setOf("failure", "cancelled", "timed_out", "startup_failure", "failed") -> "failed"
            else -> null
        }
    }

    /** A string field of a free-form JSON row (sessions, trackers…). */
    fun str(o: kotlinx.serialization.json.JsonObject?, key: String): String? =
        (o?.get(key) as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }

    // ── attachments (SPEC §61.2, §84) ────────────────────────────────────────

    /** The server's cap per file (`TICKET_FILE_MAX_BYTES`, 20 MB by default): checked before sending. */
    const val MAX_FILE_BYTES: Long = 20L * 1024 * 1024

    /** Types the server shows in place; anything else (SVG, PDF…) is a file to open. */
    private val IMAGE_TYPES = setOf("image/png", "image/jpeg", "image/gif", "image/webp")

    fun isImage(mime: String?): Boolean = mime?.lowercase()?.substringBefore(';')?.trim() in IMAGE_TYPES

    /** The ticket's own files (not a comment's), in upload order. */
    fun ownFiles(t: Ticket): List<TicketAttachment> = t.attachments.filter { it.commentId.isNullOrBlank() }

    /** The files of one comment. */
    fun commentFiles(t: Ticket, commentId: String): List<TicketAttachment> = t.attachments.filter { it.commentId == commentId }

    /** «2,4 MB», «320 KB», «12 B». */
    fun size(bytes: Long): String = when {
        bytes >= 1024L * 1024 -> ((bytes * 10.0 / (1024 * 1024)).roundToLong() / 10.0).toString().replace('.', ',') + " MB"
        bytes >= 1024 -> "${bytes / 1024} KB"
        else -> "$bytes B"
    }

    /** A name for a file without one (camera shot, a picker that gives none): never a path. */
    fun fileName(raw: String?, mime: String?, fallbackStem: String): String {
        val base = raw?.replace('\\', '/')?.substringAfterLast('/')?.filter { it >= ' ' && it !in "\"<>|:*?" }?.trim()?.trimStart('.')
        if (!base.isNullOrBlank()) return base.take(120)
        val ext = when (mime?.lowercase()) {
            "image/png" -> "png"; "image/jpeg" -> "jpg"; "image/gif" -> "gif"; "image/webp" -> "webp"
            "application/pdf" -> "pdf"; "text/plain" -> "txt"; else -> "bin"
        }
        return "$fallbackStem.$ext"
    }

    /** Initials for a comment's avatar: «Alice Rossi» → «AR», «bob» → «BO». */
    fun initials(name: String?): String {
        val w = name.orEmpty().split(' ', '.', '-', '_', '@').filter { it.isNotBlank() }
        return when {
            w.size >= 2 -> "${w[0].first()}${w[1].first()}".uppercase()
            w.size == 1 -> w[0].take(2).uppercase()
            else -> "?"
        }
    }
}

/**
 * The «Nuovo ticket» form the person was filling (ticket #46), kept on the
 * device only: survives an accidental dismiss (back, outside tap, ✕) and is
 * offered back («Riprendi la bozza» / «Nuovo») the next time the same sheet
 * opens. Only the fields the create form has — never sent to the server.
 */
@Serializable
data class TicketDraftSnapshot(
    val projectId: String? = null,
    val title: String = "",
    val body: String = "",
    val type: String = "task",
    val priority: String = "none",
    val assignToMe: Boolean = true,
    val due: String = "",
)

/** Pure rules of [TicketDraftSnapshot]: no I/O, unit-tested in commonTest. */
object TicketDraftRules {
    /** Nothing worth keeping: an empty title and body (the rest are just picker defaults). */
    fun isBlank(d: TicketDraftSnapshot): Boolean = d.title.isBlank() && d.body.isBlank()

    /** One slot per where the sheet was opened: a project fixed by the caller, or the picker. */
    fun key(spaceId: String, fixedProjectId: String?): String = "draft:$spaceId:${fixedProjectId ?: "picker"}"
}
