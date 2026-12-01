// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.work

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

// The data of the Lavoro shell (SPEC §58–§63, §68–§71, §77): tickets, «my work»,
// the project hub and its «Codice» section. Every field has a default, so an
// older server (or a section that failed) decodes to an empty value, never a crash.

/** A ticket as the lists and the detail return it (SPEC §58.2). */
@Serializable
data class Ticket(
    val id: String = "",
    val key: String = "",
    val number: Int? = null,
    val type: String = "task",
    val title: String = "",
    val body: String = "",
    val status: String = "",
    @SerialName("status_category") val statusCategory: String = "unstarted",
    val priority: String = "none",
    val assignee: String? = null,
    @SerialName("assignee_external") val assigneeExternal: String? = null,
    val reporter: String? = null,
    val labels: List<String> = emptyList(),
    val due: String? = null,
    val trust: String? = null,
    val origin: String? = null,
    val version: Int = 1,
    @SerialName("space_id") val spaceId: String? = null,
    val project: TicketProject? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    val comments: List<TicketComment> = emptyList(),
    /** SPEC §61.2, §84: the ticket's files and its comments' (with `comment_id`). */
    val attachments: List<TicketAttachment> = emptyList(),
    /** SPEC §58.3: PRs, the ERI Code session working on it (`code_session`, §85)… */
    val links: List<TicketLink> = emptyList(),
    val can: TicketCan? = null,
    @SerialName("goal_id") val goalId: String? = null,
    val goal: GoalBrief? = null,
    /** SPEC §778.3: extra instructions for the agent; absent on a server without the board. */
    @SerialName("agent_prompt") val agentPrompt: String? = null,
) {
    val open: Boolean get() = statusCategory !in WorkRules.CLOSED
}

/** A file of a ticket or of one of its comments (metadata only; bytes through [io.github.enricof64.eri.shared.net.WorkApi.attachment]). */
@Serializable
data class TicketAttachment(
    val id: String = "",
    @SerialName("ticket_id") val ticketId: String? = null,
    @SerialName("comment_id") val commentId: String? = null,
    val name: String = "",
    val mime: String = "application/octet-stream",
    val size: Long = 0,
    @SerialName("uploaded_by") val uploadedBy: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
) {
    /** A raster image the server shows in place (`?inline=1`). */
    val isImage: Boolean get() = WorkRules.isImage(mime)
}

@Serializable
data class TicketLink(val kind: String = "", val ref: String = "", val meta: JsonObject? = null)

/**
 * `GET …/tickets/{ref}/eri` (SPEC §85): may ERI work on the ticket (else
 * [reason]), the session working on it, the PR to suggest when closing.
 */
@Serializable
data class EriStatus(
    @SerialName("ticket_id") val ticketId: String = "",
    val key: String? = null,
    val assigned: Boolean = false,
    val available: Boolean = false,
    /** `closed` · `read_only` · `not_configured` · `no_code_permission` · `client` · `no_repo` · `no_checkout` · `unavailable`. */
    val reason: String? = null,
    val working: Boolean = false,
    val session: EriSession? = null,
    /** The PR to suggest in «Chiudi con PR» (the session's, else the ticket's latest). */
    val pr: String? = null,
    val repo: CodePrimary? = null,
)

/** The session as the ticket shows it: its id and link only to whom may open it. */
@Serializable
data class EriSession(
    val id: String? = null,
    val title: String? = null,
    val status: String = "",
    val working: Boolean = false,
    @SerialName("pr_url") val prUrl: String? = null,
    @SerialName("can_open") val canOpen: Boolean = false,
    @SerialName("deep_link") val deepLink: String? = null,
    /** `plan` while ERI prepares a plan («Prepara un piano»), else `classic`. */
    @SerialName("session_mode") val sessionMode: String = "classic",
    @SerialName("plan_state") val planState: String? = null,
    /** A proposed plan the person may run: «Esegui il piano». */
    @SerialName("can_execute") val canExecute: Boolean = false,
)

/** `POST …/tickets/{ref}/eri`: a new session (`started`) or the one already on the ticket. */
@Serializable
data class EriStart(val started: Boolean = false, val session: EriSession? = null, val ticket: Ticket? = null)

@Serializable
data class TicketProject(val id: String = "", val key: String? = null, val slug: String? = null, val name: String? = null)

@Serializable
data class TicketCan(val edit: Boolean = false, val close: Boolean = false, val delete: Boolean = false, val comment: Boolean = false)

@Serializable
data class TicketComment(
    val id: String = "",
    val author: String? = null,
    @SerialName("author_external") val authorExternal: String? = null,
    val body: String = "",
    @SerialName("created_at") val createdAt: String? = null,
    val mine: Boolean = false,
    val trust: String? = null,
)

@Serializable
data class TicketList(val tickets: List<Ticket> = emptyList(), @SerialName("next_cursor") val nextCursor: String? = null)

/** `POST …/projects/{pid}/tickets` and the fields of `PATCH` (only the ones set are sent). */
@Serializable
data class TicketDraft(
    val title: String? = null,
    val body: String? = null,
    val type: String? = null,
    val priority: String? = null,
    val status: String? = null,
    val assignee: String? = null,
    val due: String? = null,
    val version: Int? = null,
    @SerialName("goal_id") val goalId: String? = null,
    @SerialName("agent_prompt") val agentPrompt: String? = null,
)

@Serializable
data class WorkflowStatus(val id: String = "", val name: String = "", val category: String = "unstarted")

@Serializable
data class Workflow(val statuses: List<WorkflowStatus> = emptyList())

/** `GET /v1/app/me/work` (SPEC §59.2): per work space, what is the person's. */
@Serializable
data class MyWork(val spaces: List<MyWorkSpace> = emptyList())

@Serializable
data class MyWorkSpace(
    val space: WorkSpaceRef = WorkSpaceRef(),
    val counts: MyWorkCounts = MyWorkCounts(),
    val assigned: List<Ticket> = emptyList(),
    @SerialName("due_soon") val dueSoon: List<Ticket> = emptyList(),
    @SerialName("in_review") val inReview: List<Ticket> = emptyList(),
)

@Serializable
data class WorkSpaceRef(val id: String = "", val name: String = "")

@Serializable
data class MyWorkCounts(
    val assigned: Int = 0,
    val urgent: Int = 0,
    @SerialName("due_soon") val dueSoon: Int = 0,
    @SerialName("in_review") val inReview: Int = 0,
    val more: Boolean = false,
)

/** A link of a project (SPEC §51.2, §52, §62): repo (primary/mirror), folders, tracker… */
@Serializable
data class ProjectLink(
    val kind: String = "",
    val ref: String = "",
    val role: String? = null,
    val meta: JsonObject? = null,
)

/** `GET /v1/app/spaces/{sid}/projects/{pid}/hub` (SPEC §61.3): sections fail one by one. */
@Serializable
data class ProjectHub(
    @SerialName("space_id") val spaceId: String = "",
    val project: HubProject = HubProject(),
    val sections: HubSections = HubSections(),
    val errors: Map<String, String> = emptyMap(),
    val partial: Boolean = false,
)

@Serializable
data class HubProject(
    val id: String = "",
    val name: String = "",
    val slug: String? = null,
    val key: String? = null,
    val description: String? = null,
    val status: String = "active",
    @SerialName("has_repo") val hasRepo: Boolean = false,
    val links: List<ProjectLink> = emptyList(),
    val color: String? = null,
)

@Serializable
data class ArchSummary(
    val available: Boolean = false,
    val reason: String? = null,
    val repo: String? = null,
    val stats: JsonObject? = null,
    @SerialName("generated_at") val generatedAt: String? = null,
    val fallback: String? = null,
)

@Serializable
data class HubSections(
    val tickets: HubTickets? = null,
    val decisions: HubDocs? = null,
    val docs: HubDocs? = null,
    val activity: HubActivity? = null,
    val chats: HubChats? = null,
    val code: ProjectCode? = null,
    val architecture: ArchSummary? = null,
)

@Serializable
data class HubTickets(
    val open: Int = 0,
    val more: Boolean = false,
    @SerialName("by_category") val byCategory: Map<String, Int> = emptyMap(),
    @SerialName("assigned_to_me") val assignedToMe: List<Ticket> = emptyList(),
    val recent: List<Ticket> = emptyList(),
)

@Serializable
data class HubDocs(val items: List<ProjectDoc> = emptyList(), @SerialName("can_write") val canWrite: Boolean = false)

@Serializable
data class ProjectDoc(
    val id: String = "",
    val key: String? = null,
    val kind: String = "doc",
    val title: String = "",
    val status: String? = null,
    val excerpt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

@Serializable
data class HubActivity(val events: List<TicketEvent> = emptyList())

@Serializable
data class TicketEvent(
    val seq: Long = 0,
    val kind: String = "",
    val actor: String? = null,
    val via: String? = null,
    @SerialName("ticket_id") val ticketId: String? = null,
    val key: String? = null,
    val title: String? = null,
    val at: String? = null,
    val diff: JsonObject? = null,
)

@Serializable
data class HubChats(@SerialName("folder_id") val folderId: String? = null, val conversations: List<HubChat> = emptyList())

@Serializable
data class HubChat(
    val id: String = "",
    val title: String = "",
    val visibility: String? = null,
    val author: String? = null,
    @SerialName("updated_at") val updatedAt: Double? = null,
)

/** The «Codice» section (SPEC §63): the primary repo through the space's connection, ERI Code sessions. */
@Serializable
data class ProjectCode(
    val available: Boolean = false,
    @SerialName("eri_code") val eriCode: Boolean = false,
    val primary: CodePrimary? = null,
    val sessions: List<JsonObject> = emptyList(),
    val forge: ForgeView? = null,
)

@Serializable
data class CodePrimary(val url: String? = null, val provider: String? = null, val owner: String? = null, val repo: String? = null)

@Serializable
data class ForgeView(
    val available: Boolean = false,
    val reason: String? = null,
    val provider: String? = null,
    val repo: ForgeRepo? = null,
    val pulls: List<ForgePull> = emptyList(),
    val ci: List<ForgeRun> = emptyList(),
    @SerialName("ci_available") val ciAvailable: Boolean? = null,
    val branches: List<JsonObject> = emptyList(),
    val commits: List<ForgeCommit> = emptyList(),
    val forks: List<ForgeFork> = emptyList(),
    val upstream: ForgeUpstream? = null,
    val errors: Map<String, String> = emptyMap(),
    val stale: Boolean = false,
)

@Serializable
data class ForgeParent(
    @SerialName("full_name") val fullName: String? = null,
    val url: String? = null,
    @SerialName("default_branch") val defaultBranch: String? = null,
)

@Serializable
data class ForgeRepo(
    @SerialName("full_name") val fullName: String? = null,
    @SerialName("default_branch") val defaultBranch: String? = null,
    val private: Boolean = false,
    val url: String? = null,
    @SerialName("open_issues") val openIssues: Int? = null,
    val fork: Boolean = false,
    @SerialName("forks_count") val forksCount: Int? = null,
    val stars: Int? = null,
    val parent: ForgeParent? = null,
)

@Serializable
data class ForgeCommit(
    val sha: String = "",
    val short: String = "",
    val message: String = "",
    val author: String? = null,
    val date: String? = null,
    val url: String? = null,
)

@Serializable
data class ForgeFork(
    @SerialName("full_name") val fullName: String? = null,
    val url: String? = null,
    val owner: String? = null,
    @SerialName("default_branch") val defaultBranch: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

@Serializable
data class ForgeUpstream(
    @SerialName("full_name") val fullName: String? = null,
    val url: String? = null,
    @SerialName("default_branch") val defaultBranch: String? = null,
    @SerialName("ahead_by") val aheadBy: Int? = null,
    @SerialName("behind_by") val behindBy: Int? = null,
    val status: String? = null,
)

@Serializable
data class ForgePull(
    val number: Int = 0,
    val title: String = "",
    val draft: Boolean = false,
    val author: String? = null,
    val url: String? = null,
    val head: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    val ci: JsonObject? = null,
)

@Serializable
data class ForgeRun(
    val name: String? = null,
    val status: String? = null,
    val conclusion: String? = null,
    val branch: String? = null,
    val url: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
)

/** `GET …/links/check` (SPEC §62). */
@Serializable
data class LinkCheck(
    val ok: Boolean = false,
    val kind: String? = null,
    val ref: String? = null,
    val reason: String? = null,
    val exists: Boolean? = null,
    val notes: Int? = null,
    val link: String? = null,
)

/** `GET …/tracker` (SPEC §68.3). */
@Serializable
data class TrackerStatus(
    val trackers: List<JsonObject> = emptyList(),
    @SerialName("sync_enabled") val syncEnabled: Boolean = false,
    @SerialName("can_manage") val canManage: Boolean = false,
)

/** `GET …/tracker/webhook` (SPEC §70.3): never the secret. */
@Serializable
data class WebhookStatus(
    val configured: Boolean = false,
    val installed: Boolean = false,
    val deliveries: Int? = null,
    @SerialName("last_delivery") val lastDelivery: JsonElement? = null,
    @SerialName("last_event") val lastEvent: String? = null,
)

/** `GET /v1/app/spaces/{sid}/sync/held` (SPEC §69): agent comments waiting for a person. */
@Serializable
data class HeldComments(val held: List<HeldComment> = emptyList())

@Serializable
data class HeldComment(
    @SerialName("comment_id") val commentId: String = "",
    @SerialName("ticket_id") val ticketId: String? = null,
    @SerialName("project_id") val projectId: String? = null,
    val key: String? = null,
    val title: String? = null,
    val body: String? = null,
    val author: String? = null,
)

/** `GET …/projects/{pid}/links/browse` (SPEC §62): folder picker browsing. */
@Serializable
data class FolderEntry(
    val name: String = "",
    val path: String = "",
    val notes: Int? = null,
)

@Serializable
data class FolderBrowse(
    val kind: String = "",
    val path: String = "",
    val parent: String? = null,
    val ok: Boolean = false,
    val reason: String? = null,
    val folders: List<FolderEntry> = emptyList(),
)

/** `GET …/projects/{pid}/architecture` (ticket #10): one layer of the diagram, or why not. */
@Serializable
data class ArchitectureView(
    val available: Boolean = false,
    val reason: String? = null,
    val level: String? = null,
    val repo: String? = null,
    val mermaid: String? = null,
    val fallback: String? = null,
)

/** `GET {sp}/projects/{pid}/status` (SPEC §105): one-sentence project state, or why none. */
@Serializable
data class ProjectStatus(
    @SerialName("space_id") val spaceId: String = "",
    @SerialName("project_id") val projectId: String = "",
    val available: Boolean = false,
    val text: String? = null,
    @SerialName("generated_at") val generatedAt: String? = null,
    val stale: Boolean = false,
    val refreshing: Boolean = false,
    val error: String? = null,
)

/** One row of activity: ticket, commit, PR, CI, code session, routine run, or other event. */
@Serializable
data class ActivityItem(
    val kind: String = "", // ticket_created|ticket_comment|ticket_status|ticket_link|ticket_sync_in|ticket_*|commit|pr_open|ci|code_session|routine_run|other
    val at: String? = null,
    val actor: String? = null,
    @SerialName("actor_kind") val actorKind: String? = null, // "person"|"agent"
    @SerialName("for") val forWhom: String? = null,
    val title: String? = null,
    val ref: String? = null,
    val url: String? = null,
)

/** `GET {sp}/projects/{pid}/activity?limit=30&before=<iso>`: the project's timeline. */
@Serializable
data class ProjectActivity(
    @SerialName("space_id") val spaceId: String = "",
    @SerialName("project_id") val projectId: String = "",
    val items: List<ActivityItem> = emptyList(),
    val next: String? = null,
    val errors: Map<String, String> = emptyMap(),
    val partial: Boolean = false,
)

// ── Goals (SPEC §105) ──────────────────────────────────────────────────────
@Serializable
data class GoalProgress(val done: Int = 0, val total: Int = 0)

@Serializable
data class Goal(
    val id: String = "",
    @SerialName("project_id") val projectId: String = "",
    val title: String = "",
    val description: String = "",
    @SerialName("target_date") val targetDate: String? = null,
    val status: String = "active", // active | done | dropped
    val position: Int = 0,
    @SerialName("created_by") val createdBy: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    val progress: GoalProgress = GoalProgress(),
)

@Serializable
data class GoalBrief(
    val id: String = "",
    val title: String = "",
    val description: String = "",
    @SerialName("target_date") val targetDate: String? = null,
    val status: String = "active",
)

@Serializable
data class GoalList(
    @SerialName("project_id") val projectId: String = "",
    val goals: List<Goal> = emptyList(),
    @SerialName("can_edit") val canEdit: Boolean = false,
    @SerialName("can_delete") val canDelete: Boolean = false,
    @SerialName("max_goals") val maxGoals: Int = 5,
)

@Serializable
data class GoalDraft(
    val title: String? = null,
    val description: String? = null,
    @SerialName("target_date") val targetDate: String? = null,
    val status: String? = null,
    val position: Int? = null,
)

// ── Routines (SPEC §105) ───────────────────────────────────────────────────
@Serializable
data class ScheduleSpecDto(
    val kind: String = "", // daily | weekly | cron | ...
    val time: String? = null, // HH:MM for daily/weekly
    val days: List<String>? = null, // [mon, tue, ...] for weekly
    @SerialName("every_hours") val everyHours: Int? = null,
    val minute: Int? = null,
    val cron: String? = null,
)

@Serializable
data class RoutineTemplate(
    val title: String = "",
    val body: String = "",
    val labels: List<String> = emptyList(),
    @SerialName("goal_id") val goalId: String? = null,
    val assignee: String? = null,
    @SerialName("agent_id") val agentId: String? = null,
)

@Serializable
data class Routine(
    val id: String = "",
    val name: String = "",
    val schedule: ScheduleSpecDto = ScheduleSpecDto(),
    val cron: String = "",
    val enabled: Boolean = true,
    @SerialName("next_run") val nextRun: String? = null,
    @SerialName("last_run_at") val lastRunAt: String? = null,
    @SerialName("last_status") val lastStatus: String? = null,
    @SerialName("last_error") val lastError: String? = null,
    @SerialName("last_ticket") val lastTicket: String? = null,
    val template: RoutineTemplate = RoutineTemplate(),
    @SerialName("run_as") val runAs: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
)

@Serializable
data class RoutineRun(
    val id: String = "",
    val status: String = "", // success | error | skipped
    val created: String? = null,
    val finished: String? = null,
    val ticket: String? = null,
    val error: String? = null,
)

@Serializable
data class RoutineRuns(
    val runs: List<RoutineRun> = emptyList(),
)

@Serializable
data class RoutineList(
    val routines: List<Routine> = emptyList(),
    @SerialName("can_edit") val canEdit: Boolean = false,
)

@Serializable
data class RoutineDraft(
    val name: String? = null,
    val schedule: ScheduleSpecDto? = null,
    val template: RoutineTemplate? = null,
    val enabled: Boolean? = null,
)

// ── Budget (SPEC §105) ─────────────────────────────────────────────────────
@Serializable
data class BudgetUsage(
    val input: Int = 0,
    val output: Int = 0,
    val tokens: Int = 0,
    val amount: Double = 0.0,
    val currency: String? = null,
    val seconds: Double = 0.0,
    val runs: Int = 0,
)

@Serializable
data class BudgetModel(
    val model: String = "",
    val paid: Boolean = false,
    val input: Int = 0,
    val output: Int = 0,
    val tokens: Int = 0,
    val amount: Double = 0.0,
    val seconds: Double = 0.0,
)

@Serializable
data class BudgetLimits(
    @SerialName("monthly_tokens") val monthlyTokens: Int? = null,
    @SerialName("monthly_amount") val monthlyAmount: Double? = null,
    val currency: String = "",
    @SerialName("alert_pct") val alertPct: Int = 80,
    @SerialName("hard_stop") val hardStop: Boolean = false,
)

@Serializable
data class BudgetLimitsDraft(
    @SerialName("monthly_tokens") val monthlyTokens: Int? = null,
    @SerialName("monthly_amount") val monthlyAmount: Double? = null,
    val currency: String? = null,
    @SerialName("alert_pct") val alertPct: Int? = null,
    @SerialName("hard_stop") val hardStop: Boolean? = null,
)

@Serializable
data class BudgetView(
    @SerialName("space_id") val spaceId: String = "",
    @SerialName("project_id") val projectId: String = "",
    val month: String = "", // YYYY-MM
    val usage: BudgetUsage = BudgetUsage(),
    @SerialName("by_model") val byModel: List<BudgetModel> = emptyList(),
    @SerialName("by_source") val bySource: Map<String, Int> = emptyMap(), // code, routine, schedule -> tokens
    val limits: BudgetLimits = BudgetLimits(),
    val state: String = "ok", // ok | alert | over | paused
    val override: Boolean = false,
    @SerialName("can_manage") val canManage: Boolean = false,
    val attribution: JsonObject? = null,
)
