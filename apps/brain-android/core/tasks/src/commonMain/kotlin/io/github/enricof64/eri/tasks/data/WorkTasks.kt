// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// ERI Task's «Lavoro: assegnati a me» (SPEC §71.2, §79): a READ-ONLY list of the
// open tickets assigned to the person in their work spaces. Nothing here is
// stored on the phone or synced into a personal list: it is read when shown.

@Serializable
data class WorkTasks(
    val list: WorkListInfo = WorkListInfo(),
    /** The person turned the list on (`PUT /v1/tasks/work/settings`); off by default. */
    val enabled: Boolean = false,
    /** The work spaces it covers (empty = all of the person's). */
    val spaces: List<String> = emptyList(),
    /** Only when [enabled]: true = spaces are on and «my work» answered; false = not on this server; null = not asked. */
    val available: Boolean? = null,
    val items: List<WorkTask> = emptyList(),
)

@Serializable
data class WorkListInfo(
    val id: String = "work:assigned",
    val name: String = "",
    @SerialName("read_only") val readOnly: Boolean = true,
)

@Serializable
data class WorkTask(
    val id: String = "",
    val key: String = "",
    val title: String = "",
    val status: String = "",
    @SerialName("status_category") val statusCategory: String = "",
    val priority: String = "none",
    val due: String? = null,
    @SerialName("due_soon") val dueSoon: Boolean = false,
    val trust: String? = null,
    val project: WorkTaskProject? = null,
    val space: WorkTaskSpace? = null,
    /** `brain://work/<space>/tickets/<id>`: opens the ticket in the Second Brain app. */
    @SerialName("deep_link") val deepLink: String? = null,
    /** SPEC §434: who this ticket was handed to (the hand-off record). Absent = no record, the row is as before. */
    val handoff: WorkHandoff? = null,
)

/** The hand-off record of a ticket, as the server sends it for the row's chip (SPEC §427, §434). */
@Serializable
data class WorkHandoff(
    val agent: String = "",
    /** The agent's name; null when the person may not see that agent (the chip then says «an agent»). */
    val name: String? = null,
    val mode: String? = null,
    val status: String? = null,
    @SerialName("requester_agent") val requesterAgent: String? = null,
    @SerialName("board_url") val boardUrl: String? = null,
)

/** `GET /v1/tasks/work/projects` (SPEC §778.5): the work projects the person can open as an editable board. */
@Serializable
data class WorkProjects(
    val enabled: Boolean = false,
    val available: Boolean? = null,
    val projects: List<WorkProjectRef> = emptyList(),
)

@Serializable
data class WorkProjectRef(
    val id: String = "",
    val key: String? = null,
    val name: String? = null,
    val space: WorkTaskSpace = WorkTaskSpace(),
)

enum class HandoffStatus { Queued, Running, Blocked, Done, Failed }

@Serializable
data class WorkTaskProject(val id: String = "", val key: String? = null, val slug: String? = null, val name: String? = null)

@Serializable
data class WorkTaskSpace(val id: String = "", val name: String = "")

/** The pure rules of the list (unit-tested). */
object WorkTaskRules {
    /** The drawer shows the list only when the person turned it on and the server could answer. */
    fun inDrawer(w: WorkTasks?): Boolean = w != null && w.enabled && w.available == true

    private val LINK = Regex("^brain://work/(ws_[0-9A-HJKMNP-TV-Z]{26}/)?tickets/tk_[0-9A-HJKMNP-TV-Z]{26}(\\?space=ws_[0-9A-HJKMNP-TV-Z]{26})?$")

    /** Due first (earliest on top), then by key; tickets without a due date last. */
    fun sorted(items: List<WorkTask>): List<WorkTask> =
        items.sortedWith(compareBy<WorkTask> { it.due?.take(10) ?: "9999-99-99" }.thenBy { it.key })

    /** The «Progetti» section is offered only when the work list is on and the server answered. */
    fun projectsInDrawer(p: WorkProjects?): Boolean = p != null && p.enabled && p.available == true && p.projects.isNotEmpty()

    /** `brain://work/<space>/tickets/<id>` for a card: the full ticket sheet stays in ERI Brain (SPEC §778.2). */
    fun cardLink(spaceId: String, cardId: String): String? =
        "brain://work/$spaceId/tickets/$cardId".takeIf { LINK.matches(it) }

    /** Only a well-formed work-ticket link leaves the app (to Second Brain, never anything else). */
    fun safeLink(t: WorkTask): String? = safeLink(t.deepLink)

    /** The same rule for any ticket row (the «All» list): only the exact `brain://work/…/tickets/…` shape. */
    fun safeLink(link: String?): String? = link?.takeIf { LINK.matches(it) }

    /** The chip of a row: only when the record names an agent. */
    fun chip(t: WorkTask): WorkHandoff? = t.handoff?.takeIf { it.agent.isNotBlank() }

    /** A status this build does not know is shown as waiting (never as finished). */
    fun handoffStatus(h: WorkHandoff): HandoffStatus = when (h.status) {
        "running" -> HandoffStatus.Running
        "blocked" -> HandoffStatus.Blocked
        "done" -> HandoffStatus.Done
        "failed" -> HandoffStatus.Failed
        else -> HandoffStatus.Queued
    }

    /** Where the chip leads: that agent's board on the web, only in the exact shape the server sends. */
    fun boardLink(h: WorkHandoff): String? = io.github.enricof64.eri.shared.history.BoardLink.safe(h.boardUrl)

    /** «ACME-12 · Acme Care · Lavoro». */
    fun meta(t: WorkTask): String = listOfNotNull(
        t.key.ifBlank { null }, t.project?.name ?: t.project?.slug ?: t.project?.key, t.space?.name?.ifBlank { null },
    ).joinToString(" · ")
}
