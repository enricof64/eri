// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// Custom agents API v1 (`/v1/agents`, SPEC §17). Every field the server may
// omit has a default, like the history models.

/** A reference document of an agent: a document id of the archive, or a Nextcloud folder/file. */
@Serializable
data class AgentKnowledge(
    /** `document` | `nextcloud`. */
    val type: String = "document",
    val id: String? = null,
    val path: String? = null,
    val title: String? = null,
) {
    /** One line of the editor: the path for Nextcloud, the id otherwise. */
    val line: String get() = if (type == "nextcloud") path.orEmpty() else id.orEmpty()

    companion object {
        /** `/Folder/sub` = a Nextcloud path, anything else a document id. */
        fun fromLine(line: String): AgentKnowledge? {
            val t = line.trim()
            return when {
                t.isEmpty() -> null
                t.startsWith("/") -> AgentKnowledge(type = "nextcloud", path = t)
                else -> AgentKnowledge(type = "document", id = t)
            }
        }
    }
}

@Serializable
data class ChatAgent(
    val id: String,
    val owner: String? = null,
    val name: String = "",
    val description: String = "",
    val emoji: String? = null,
    /** `#rrggbb` or null. */
    val color: String? = null,
    val instructions: String = "",
    /** One of the server's allowed models; null = the server decides. */
    val model: String? = null,
    /** null = every tool of the user's role; empty = none; names or patterns (`web_*`, `device:*`). */
    val tools: List<String>? = null,
    val knowledge: List<AgentKnowledge> = emptyList(),
    val starters: List<String> = emptyList(),
    /** `private` | `everyone` | `people` (SPEC §447; an older server never sends the last). */
    val visibility: String = "private",
    /** SPEC §447: the persons a `people` agent is shared with (editors only; empty otherwise). */
    @SerialName("shared_with") val sharedWith: List<String> = emptyList(),
    /** SPEC §446/§447: what a save that published the agent did with the services it uses; null = not published/applicable. */
    val publish: AgentPublish? = null,
    val archived: Boolean = false,
    /** Belongs to someone else (a shared account, or published to everyone). */
    val shared: Boolean = false,
    val editable: Boolean = true,
    /** May be deleted by this user (owner, shared-account member, or an admin for a public agent); null = [editable]. */
    val deletable: Boolean? = null,
    /** Hidden from THIS user's gallery (per person, SPEC §17.6). */
    val hidden: Boolean = false,
    /** When this user last talked to it (epoch seconds); null = never. */
    @SerialName("last_used_at") val lastUsedAt: Double? = null,
    /** This user's last conversation with it (to resume it from the gallery). */
    @SerialName("last_conversation_id") val lastConversationId: String? = null,
    /** `openwebui` for imported agents. */
    val source: String? = null,
    @SerialName("unmapped_tools") val unmappedTools: List<String> = emptyList(),
    /** Where it was installed from (SPEC §42.12): a hub or a packaged preset; null = made here. */
    val hub: AgentHubRef? = null,
    /** SPEC §425: the autonomy level (`off|read|propose|act`) and, when the server has caps on and some are set, the caps. */
    val autonomy: String = "off",
    val caps: AgentCaps? = null,
)

/** Per-agent caps (SPEC §425): they stop only UNATTENDED work, before it starts; a person's message always runs. */
@Serializable
data class AgentCaps(
    @SerialName("daily_runs") val dailyRuns: Int? = null,
    @SerialName("monthly_tokens") val monthlyTokens: Long? = null,
    @SerialName("monthly_amount") val monthlyAmount: Double? = null,
    val stops: String = "unattended",
)

/** `hub` of an agent: the catalog item it came from and the sha256 of what was installed. */
@Serializable
data class AgentHubRef(
    val ref: String? = null,
    val version: String? = null,
    val sha256: String? = null,
    val base: String? = null,
)

/** One agent of `GET /v1/hub/catalog?kind=agent` (SPEC §42): bundled presets and every hub's agents. */
@Serializable
data class HubCatalogItem(
    val key: String = "",
    /** `bundled` or the hub's id. */
    val hub: String = "",
    val kind: String = "agent",
    val id: String,
    val name: String = "",
    val description: String = "",
    val emoji: String? = null,
    val color: String? = null,
    val version: String? = null,
    val sha256: String? = null,
    @SerialName("installed_id") val installedId: String? = null,
    @SerialName("missing_servers") val missingServers: List<String> = emptyList(),
    val verified: Boolean = false,
) {
    val bundled: Boolean get() = hub == HubCatalog.BUNDLED
}

@Serializable
data class HubCatalogHub(
    val id: String,
    val name: String? = null,
    val official: Boolean = false,
    val error: String? = null,
    val count: Int = 0,
)

@Serializable
data class HubCatalog(
    val hubs: List<HubCatalogHub> = emptyList(),
    val items: List<HubCatalogItem> = emptyList(),
) {
    companion object { const val BUNDLED = "bundled" }
}

@Serializable
data class AgentList(val results: List<ChatAgent> = emptyList())

/**
 * A tool the agent editor offers (`kind`: `server` | `mcp` | `device`). The
 * Agent Studio (SPEC §17.7) groups them by [group] (`builtin` ·
 * `<protocol>:<slug>` · `device`); a tool of a connected MCP/OpenAPI server
 * also says which server it comes from and its approval state.
 */
@Serializable
data class AgentTool(
    val name: String,
    val description: String = "",
    val kind: String = "server",
    val group: String? = null,
    /** Server tools: the server's display name. */
    val server: String? = null,
    /** Server tools: `mcp` | `openapi`. */
    val protocol: String? = null,
    @SerialName("server_id") val serverId: String? = null,
    @SerialName("server_slug") val serverSlug: String? = null,
    /** Server tools: the tool's own name on its server. */
    val tool: String? = null,
    /** Server tools: `read` | `write`. */
    val risk: String? = null,
    @SerialName("needs_approval") val needsApproval: Boolean = false,
    val trusted: Boolean = false,
)

/** A model an agent can pin (`kind`: `fast` | `reasoning` | `other`), as the
 *  composer lists it (the server's model registry; `label` = its display name). */
@Serializable
data class AgentModel(val id: String, val kind: String = "other", val label: String? = null,
                      val paid: Boolean = false, val cloud: Boolean = false) {
    /** Where it runs: an API model (cloud or paid) or the owner's server (SPEC §197). */
    val location: ModelLocation get() = if (cloud || paid) ModelLocation.API else ModelLocation.SERVER
}

@Serializable
data class AgentCatalogue(
    val tools: List<AgentTool> = emptyList(),
    val models: List<AgentModel> = emptyList(),
    val autonomy: AgentAutonomyCaps = AgentAutonomyCaps(),
)

/** What the server offers for autonomous agents (SPEC §264, §423). A flag is the server's, never inferred by the app. */
@Serializable
data class AgentAutonomyCaps(
    val levels: List<String> = emptyList(),
    @SerialName("proposals_inbox") val proposalsInbox: Boolean = false,
    /** SPEC §425: the agent roster, the home channel and the per-agent caps (a flag is the server's, never inferred). */
    val roster: Boolean = false,
    @SerialName("home_channel") val homeChannel: Boolean = false,
    val caps: Boolean = false,
    @SerialName("caps_enforced") val capsEnforced: Boolean = false,
    /** SPEC §427/§434: the hand-off record (agent board) is on. */
    @SerialName("handoff_record") val handoffRecord: Boolean = false,
    /** brain-assist SPEC §854: crews (teams of agents) are on; a flag is the server's, never inferred. */
    val crews: Boolean = false,
)

/**
 * Create/update body. [tools] must be able to say "all tools" (JSON null), so
 * the client builds the body by hand: see `AgentsApi.body`.
 */
data class AgentWrite(
    val name: String,
    val description: String = "",
    val emoji: String? = null,
    val color: String? = null,
    val instructions: String = "",
    val model: String? = null,
    val tools: List<String>? = null,
    val knowledge: List<AgentKnowledge> = emptyList(),
    val starters: List<String> = emptyList(),
    val visibility: String = "private",
    /** SPEC §447: sent only with visibility `people`. */
    val sharedWith: List<String> = emptyList(),
    /** SPEC §447: services (slugs) the administrator confirmed to share on their own access. */
    val shareHousehold: List<String> = emptyList(),
    /** A shared account the user belongs to (create only); null = the user. */
    val owner: String? = null,
)

// ── Sharing with chosen people (SPEC §447) ──────────────────────────────────

/** A person the administrator may choose (`people` of `POST /v1/agents/share-plan`). */
@Serializable
data class SharePerson(val id: String, val name: String = "")

/** One service (tool server) the agent uses and its state: `per_person` | `household_unmarked` | `household` | `admin_only` | `shared`. */
@Serializable
data class ShareServer(val slug: String, val state: String = "")

/** What would happen (share-plan) or what happened (`publish` of a create/patch) to the services of a shared agent. */
@Serializable
data class AgentPublish(
    val group: String? = null,
    val shared: List<String> = emptyList(),
    val pending: List<String> = emptyList(),
    @SerialName("household_pending") val householdPending: List<String> = emptyList(),
    @SerialName("admin_only") val adminOnly: List<String> = emptyList(),
    val refused: List<String> = emptyList(),
    val held: List<String> = emptyList(),
    @SerialName("not_members") val notMembers: List<String> = emptyList(),
    val servers: List<ShareServer> = emptyList(),
) {
    /** What did not happen after a save, in a fixed order; empty = all went as asked. */
    fun issues(): List<ShareIssue> = listOf(
        ShareIssueKind.REFUSED to refused,
        ShareIssueKind.HELD to held,
        ShareIssueKind.NOT_MEMBERS to notMembers,
        ShareIssueKind.HOUSEHOLD_PENDING to householdPending,
    ).filter { it.second.isNotEmpty() }.map { ShareIssue(it.first, it.second) }
}

enum class ShareIssueKind { REFUSED, HELD, NOT_MEMBERS, HOUSEHOLD_PENDING }

/** One thing that did not happen: [kind] and the slugs / person ids concerned. */
data class ShareIssue(val kind: ShareIssueKind, val items: List<String>)

/** Answer of `POST /v1/agents/share-plan` (administrator only; 403 for everybody else). */
@Serializable
data class SharePlan(
    val people: List<SharePerson> = emptyList(),
    /** The server runs the agent catalogue (sharing is possible at all). */
    val catalog: Boolean = true,
    val plan: AgentPublish = AgentPublish(),
)

// ── Agent Studio (SPEC §17.7) ───────────────────────────────────────────────

/**
 * The portable preset of an agent: exactly the JSON of the packaged agents
 * (`eri-chef.json` …) and of export/import. [tools] null = every tool.
 */
@Serializable
data class AgentPreset(
    val name: String = "",
    val emoji: String? = null,
    val color: String? = null,
    val description: String = "",
    val visibility: String = "private",
    val model: String? = null,
    val tools: List<String>? = null,
    val starters: List<String> = emptyList(),
    val instructions: String = "",
    val knowledge: List<AgentKnowledge> = emptyList(),
)

/** An instruction template of the builder (`{name}` in the text = the agent's name). */
@Serializable
data class AgentTemplate(
    val id: String,
    val emoji: String? = null,
    val name: String = "",
    val description: String = "",
    val instructions: String = "",
    val starters: List<String> = emptyList(),
    /** Empty = the template does not choose tools (except the `writer`, which wants none). */
    val tools: List<String> = emptyList(),
)

/** A packaged agent of the «Agenti pronti» shelf. */
@Serializable
data class AgentPresetCard(
    val id: String,
    val name: String = "",
    val emoji: String? = null,
    val color: String? = null,
    val description: String = "",
    val tools: List<String>? = null,
    val starters: List<String> = emptyList(),
    /** Tool servers (slugs) the preset needs … */
    val servers: List<String> = emptyList(),
    /** … and those the user has not connected. */
    @SerialName("missing_servers") val missingServers: List<String> = emptyList(),
    /** The user's agent installed from it; null = not installed. */
    @SerialName("installed_id") val installedId: String? = null,
)

@Serializable
data class AgentTemplates(
    val templates: List<AgentTemplate> = emptyList(),
    val presets: List<AgentPresetCard> = emptyList(),
)

/** A stored version of an agent (every save is kept, the last 30). */
@Serializable
data class AgentVersion(
    val n: Int,
    @SerialName("created_at") val createdAt: Double? = null,
    @SerialName("created_by") val createdBy: String? = null,
    val note: String? = null,
    val name: String? = null,
    val snapshot: AgentPreset = AgentPreset(),
)

@Serializable
data class AgentVersionList(val versions: List<AgentVersion> = emptyList())

/** «Aiutami a scriverle»: the fields the model drafts the instructions from (nothing is saved). */
@Serializable
data class InstructionsRequest(
    val name: String? = null,
    val description: String? = null,
    val instructions: String? = null,
    val goal: String? = null,
    val tools: List<String>? = null,
    val starters: List<String>? = null,
    val lang: String = "en",
)

@Serializable
data class InstructionsResult(val instructions: String = "")

// Proposals of unattended agent runs (SPEC §264, §423). Nothing here runs a proposal: the server executes it only
// when the owner approves from the app or the web. A status this build does not know is shown as «open» ([ProposalState]).

@Serializable
data class AgentProposal(
    val id: String,
    @SerialName("agent_id") val agentId: String = "",
    @SerialName("agent_name") val agentName: String = "",
    val label: String = "",
    val tool: String = "",
    /** The frozen call, already redacted by the server. */
    val params: JsonObject = JsonObject(emptyMap()),
    val status: String = "pending",
    val created: Double = 0.0,
    @SerialName("decided_at") val decidedAt: Double? = null,
    val result: String = "",
    /** Seconds since it was proposed, when the inbox flag is on. */
    @SerialName("age_s") val ageSeconds: Long? = null,
) {
    val state: ProposalState get() = ProposalState.of(status)
    val canDecide: Boolean get() = state == ProposalState.Pending
}

@Serializable
data class AgentProposalList(val results: List<AgentProposal> = emptyList())

enum class ProposalState {
    Pending, Approved, Rejected, Executed, Failed, Open;

    companion object {
        fun of(status: String?): ProposalState = when (status) {
            "pending" -> Pending
            "approved" -> Approved
            "rejected" -> Rejected
            "executed" -> Executed
            "failed" -> Failed
            else -> Open
        }
    }
}

@Serializable
data class ProposalAgentCount(
    @SerialName("agent_id") val agentId: String = "",
    val name: String = "",
    val pending: Int = 0,
    val oldest: Long? = null,
)

/** `GET /v1/agents/proposals/summary`: 404 `agents.proposals_inbox_off` when the server has the inbox off. */
@Serializable
data class ProposalSummary(
    val pending: Int = 0,
    @SerialName("by_agent") val byAgent: List<ProposalAgentCount> = emptyList(),
)

// Agent roster with live status (SPEC §425). The state is the server's, derived from schedules, runs, proposals and
// approvals; a state this build does not know is shown as idle ([RosterState]). Caps are read-only in the apps:
// settings are edited on the web.

@Serializable
data class RosterPending(val approvals: Int = 0, val proposals: Int = 0) {
    val total: Int get() = approvals + proposals
}

@Serializable
data class RosterLastRun(val status: String = "", val at: Double? = null)

@Serializable
data class RosterUsage(
    @SerialName("runs_today") val runsToday: Int = 0,
    @SerialName("cap_runs") val capRuns: Int? = null,
    @SerialName("month_tokens") val monthTokens: Long = 0,
    @SerialName("cap_tokens") val capTokens: Long? = null,
    @SerialName("cap_amount") val capAmount: Double? = null,
    val warn: Boolean = false,
    val blocked: Boolean = false,
) {
    /** 0..100 of the daily runs, null without a cap. */
    val runsPercent: Int? get() = percent(runsToday.toLong(), capRuns?.toLong())

    /** 0..100 of the monthly tokens, null without a cap. */
    val tokensPercent: Int? get() = percent(monthTokens, capTokens)

    private fun percent(used: Long, cap: Long?): Int? =
        if (cap == null || cap <= 0) null else (100L * used / cap).coerceIn(0L, 100L).toInt()
}

@Serializable
data class AgentRosterEntry(
    val id: String,
    val name: String = "",
    val emoji: String? = null,
    val color: String? = null,
    val state: String = "idle",
    val detail: String = "",
    val autonomy: String = "off",
    val pending: RosterPending = RosterPending(),
    @SerialName("last_run") val lastRun: RosterLastRun? = null,
    @SerialName("last_error") val lastError: String? = null,
    @SerialName("next_run") val nextRun: Double? = null,
    @SerialName("home_conversation") val homeConversation: String? = null,
    val usage: RosterUsage = RosterUsage(),
    /** SPEC §434: this agent's board on the web, only with the hand-off record on and in a work space (see [BoardLink]). */
    @SerialName("board_url") val boardUrl: String? = null,
) {
    /** [boardUrl] if it is the exact shape the server sends, else null (no link is drawn). */
    val boardLink: String? get() = BoardLink.safe(boardUrl)

    val rosterState: RosterState get() = RosterState.of(state)
}

@Serializable
data class AgentRoster(val agents: List<AgentRosterEntry> = emptyList())

/** `POST /v1/agents/{id}/home`: the agent's home conversation, created and pinned if it did not exist. */
@Serializable
data class AgentHome(
    @SerialName("conversation_id") val conversationId: String = "",
    val pinned: Boolean = false,
)

/** In display order: what needs a look first. An unknown state is [Idle]. */
enum class RosterState {
    Working, WaitingForYou, Idle, Paused;

    companion object {
        fun of(state: String?): RosterState = when (state) {
            "working" -> Working
            "waiting_for_you" -> WaitingForYou
            "paused" -> Paused
            else -> Idle
        }

        /** Working first, then waiting for you, idle, paused; by name inside a state. Never mutates [rows]. */
        fun sorted(rows: List<AgentRosterEntry>): List<AgentRosterEntry> =
            rows.sortedWith(compareBy<AgentRosterEntry>({ of(it.state).ordinal }, { it.name.lowercase() }))

        /** How many agents wait for the person (the badge). */
        fun waiting(rows: List<AgentRosterEntry>): Int = rows.count { of(it.state) == WaitingForYou }
    }
}
