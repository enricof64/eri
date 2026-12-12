// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.automation

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/*
 * Connected MCP servers (SPEC, `/v1/mcp`) and scheduled tasks (SPEC,
 * `/v1/schedules`). Shapes mirror brain-assist/assist/mcp_client/routes.py and
 * brain-assist/assist/schedules/routes.py; unknown fields are ignored
 * (BrainJson), so newer servers do not break older apps.
 */

// ── MCP ─────────────────────────────────────────────────────────────────────

/** Tool-server types (SPEC §19.7): MCP, or an HTTP API described by OpenAPI. */
object McpServerType {
    const val MCP = "mcp"
    const val OPENAPI = "openapi"
    val ALL = listOf(MCP, OPENAPI)
}

object McpTransport {
    const val AUTO = "auto"
    const val STREAMABLE_HTTP = "streamable_http"
    const val SSE = "sse"
    val ALL = listOf(AUTO, STREAMABLE_HTTP, SSE)
}

@Serializable
data class McpOverview(
    val enabled: Boolean = true,
    @SerialName("can_manage") val canManage: Boolean = false,
    @SerialName("approvals_available") val approvalsAvailable: Boolean = false,
    @SerialName("encryption_available") val encryptionAvailable: Boolean = false,
    @SerialName("max_servers") val maxServers: Int = 0,
    val transports: List<String> = McpTransport.ALL,
    val types: List<String> = listOf(McpServerType.MCP),
)

@Serializable
data class McpAuthInfo(
    val header: String = "Authorization",
    /** Whether a secret is stored: the value itself is never returned. */
    val configured: Boolean = false,
)

@Serializable
data class McpToolSetting(
    val enabled: Boolean? = null,
    /** read | write */
    val risk: String? = null,
    val trusted: Boolean? = null,
)

@Serializable
data class McpServerInfo(
    val name: String? = null,
    val version: String? = null,
    @SerialName("protocol_version") val protocolVersion: String? = null,
)

@Serializable
data class McpServer(
    val id: String,
    val owner: String = "",
    val shared: Boolean = false,
    val slug: String = "",
    val name: String = "",
    /** mcp | openapi (servers older than §19.7 do not send it: mcp). */
    val type: String = McpServerType.MCP,
    val url: String = "",
    /** OpenAPI only: the document URL actually used. */
    @SerialName("spec_url") val specUrl: String? = null,
    val transport: String = McpTransport.AUTO,
    @SerialName("detected_transport") val detectedTransport: String? = null,
    val enabled: Boolean = true,
    @SerialName("offer_to_eri") val offerToEri: Boolean = true,
    @SerialName("tool_allow") val toolAllow: List<String> = emptyList(),
    @SerialName("tool_deny") val toolDeny: List<String> = emptyList(),
    @SerialName("tool_settings") val toolSettings: Map<String, McpToolSetting> = emptyMap(),
    @SerialName("timeout_s") val timeoutS: Double = 15.0,
    val auth: McpAuthInfo = McpAuthInfo(),
    @SerialName("tools_count") val toolsCount: Int = 0,
    @SerialName("tools_available") val toolsAvailable: Int = 0,
    @SerialName("tools_fetched_at") val toolsFetchedAt: Double? = null,
    @SerialName("last_error") val lastError: String? = null,
    @SerialName("last_ok_at") val lastOkAt: Double? = null,
    @SerialName("server_info") val serverInfo: McpServerInfo = McpServerInfo(),
    @SerialName("can_manage") val canManage: Boolean = false,
    /** The template it was added from (SPEC §19.8); null = added by hand. */
    val template: String? = null,
)

@Serializable
data class McpServerList(
    val servers: List<McpServer> = emptyList(),
    @SerialName("can_manage") val canManage: Boolean = false,
)

@Serializable
data class McpTool(
    val name: String,
    val title: String? = null,
    val description: String? = null,
    @SerialName("exposed_name") val exposedName: String = "",
    val selector: String = "",
    /** read | write */
    val risk: String = "write",
    @SerialName("risk_source") val riskSource: String = "annotations",
    val trusted: Boolean = false,
    val enabled: Boolean = true,
    @SerialName("needs_approval") val needsApproval: Boolean = false,
    val available: Boolean = true,
    /** not_in_allowlist | denied | disabled | approvals_unavailable */
    val reason: String? = null,
    /** OpenAPI operations only: HTTP method and path. */
    val method: String? = null,
    val path: String? = null,
) {
    val isWrite: Boolean get() = risk == "write"
}

@Serializable
data class McpErrorInfo(val code: String = "", val message: String = "")

@Serializable
data class McpToolList(
    @SerialName("server_id") val serverId: String = "",
    val tools: List<McpTool> = emptyList(),
    @SerialName("fetched_at") val fetchedAt: Double? = null,
    val error: McpErrorInfo? = null,
    @SerialName("approvals_available") val approvalsAvailable: Boolean = false,
)

@Serializable
data class McpProbe(
    val ok: Boolean = false,
    val ms: Long = 0,
    val transport: String? = null,
    @SerialName("protocol_version") val protocolVersion: String? = null,
    @SerialName("server_info") val serverInfo: McpServerInfo? = null,
    @SerialName("tools_count") val toolsCount: Int = 0,
    val error: McpErrorInfo? = null,
)

@Serializable
data class McpAuthIn(
    val header: String = "Authorization",
    /** null in a PATCH = remove the stored secret. */
    val value: String? = null,
)

@Serializable
data class McpServerCreate(
    val name: String,
    val type: String = McpServerType.MCP,
    val url: String,
    /** OpenAPI only; null = `<url>/openapi.json`. */
    @SerialName("spec_url") val specUrl: String? = null,
    val transport: String = McpTransport.AUTO,
    val auth: McpAuthIn? = null,
    val enabled: Boolean = true,
    @SerialName("offer_to_eri") val offerToEri: Boolean = true,
    @SerialName("timeout_s") val timeoutS: Double = 15.0,
    val owner: String? = null,
)

@Serializable
data class McpProbeIn(
    val type: String = McpServerType.MCP,
    val url: String,
    @SerialName("spec_url") val specUrl: String? = null,
    val transport: String = McpTransport.AUTO,
    val auth: McpAuthIn? = null,
    @SerialName("timeout_s") val timeoutS: Double = 15.0,
)

/**
 * PATCH of a server: only the fields set travel (see AutomationApi). [auth]:
 * null = untouched; [AuthChange.Remove] removes the secret; [AuthChange.Set]
 * stores a new one (and its header).
 */
data class McpServerPatch(
    val name: String? = null,
    val url: String? = null,
    val transport: String? = null,
    val enabled: Boolean? = null,
    val offerToEri: Boolean? = null,
    val timeoutS: Double? = null,
    val auth: AuthChange? = null,
)

sealed interface AuthChange {
    data object Remove : AuthChange
    data class Set(val header: String, val value: String) : AuthChange
}

// ── tool-source templates (Agent Studio, SPEC §19.8) ────────────────────────

object McpFieldKind {
    const val URL = "url"
    const val TEXT = "text"
    /** A token or password: typed, sent once, never shown or prefilled. */
    const val SECRET = "secret"
}

@Serializable
data class McpTemplateField(
    val key: String,
    /** url | text | secret */
    val kind: String = McpFieldKind.TEXT,
    val label: String = "",
    val placeholder: String = "",
    val required: Boolean = false,
    val help: String = "",
    val default: String = "",
)

/** A ready-made tool server: fields to fill, never a secret in it. */
@Serializable
data class McpTemplate(
    val id: String,
    /** eri | home | remote | custom */
    val group: String = "custom",
    val emoji: String? = null,
    val name: String = "",
    val slug: String = "",
    /** mcp | openapi */
    val type: String = McpServerType.MCP,
    val transport: String? = null,
    /** The fixed URL, when the template has one (null when it is a field). */
    val url: String? = null,
    val description: String = "",
    /** «Any MCP» / «any OpenAPI»: the full manual form. */
    val custom: Boolean = false,
    @SerialName("auth_header") val authHeader: String? = null,
    @SerialName("offer_to_eri") val offerToEri: Boolean = false,
    /** ERI's own agents: the packaged preset that uses this server. */
    @SerialName("agent_preset") val agentPreset: String? = null,
    val fields: List<McpTemplateField> = emptyList(),
    /** The user already has a server from it. */
    val added: Boolean = false,
)

@Serializable
data class McpTemplateList(
    val groups: List<String> = emptyList(),
    @SerialName("can_manage") val canManage: Boolean = false,
    val templates: List<McpTemplate> = emptyList(),
)

/**
 * «Crea agente» from a server: [preset] = a packaged preset to install (or
 * open when installed); otherwise [agent] pre-fills the builder.
 */
@Serializable
data class McpAgentDraft(
    val preset: String? = null,
    val agent: io.github.enricof64.eri.shared.history.AgentPreset = io.github.enricof64.eri.shared.history.AgentPreset(),
)

// ── schedules ───────────────────────────────────────────────────────────────

object ScheduleKind {
    const val DAILY = "daily"
    const val WEEKLY = "weekly"
    const val HOURLY = "hourly"
    const val CRON = "cron"
}

object NotifyPolicy {
    const val ALWAYS = "always"
    const val FAILURE = "failure"
    const val NEVER = "never"
    val ALL = listOf(ALWAYS, FAILURE, NEVER)
}

/** The schedule as the UI presets describe it (`schedule` in the API). */
@Serializable
data class ScheduleSpec(
    val kind: String = ScheduleKind.DAILY,
    val time: String? = null,
    val days: List<String>? = null,
    @SerialName("every_hours") val everyHours: Int? = null,
    val minute: Int? = null,
    val cron: String? = null,
) {
    companion object {
        /** Weekday keys in display order (Monday first), as the server wants them. */
        val DAY_KEYS = listOf("mon", "tue", "wed", "thu", "fri", "sat", "sun")
        private val HHMM = Regex("^([01]?\\d|2[0-3]):([0-5]\\d)$")

        fun daily(time: String) = ScheduleSpec(ScheduleKind.DAILY, time = normalizeTime(time))
        fun weekly(days: Collection<String>, time: String) =
            ScheduleSpec(ScheduleKind.WEEKLY, time = normalizeTime(time), days = DAY_KEYS.filter { it in days })
        fun hourly(every: Int, minute: Int = 0) = ScheduleSpec(ScheduleKind.HOURLY, everyHours = every, minute = minute)
        fun cron(expr: String) = ScheduleSpec(ScheduleKind.CRON, cron = expr.trim().split(Regex("\\s+")).joinToString(" "))

        /** "8:5" -> null, "8:05" -> "08:05"; null when not a valid HH:MM. */
        fun normalizeTime(raw: String?): String? {
            val m = HHMM.matchEntire(raw?.trim().orEmpty()) ?: return null
            return m.groupValues[1].padStart(2, '0') + ":" + m.groupValues[2]
        }
    }

    /** Client-side check before sending (the server validates again). */
    val isValid: Boolean
        get() = when (kind) {
            ScheduleKind.DAILY -> normalizeTime(time) != null
            ScheduleKind.WEEKLY -> normalizeTime(time) != null && !days.isNullOrEmpty() && days.all { it in DAY_KEYS }
            ScheduleKind.HOURLY -> (everyHours ?: 0) in 1..24 && (minute ?: 0) in 0..59
            ScheduleKind.CRON -> cron?.trim()?.split(Regex("\\s+"))?.size == 5
            else -> false
        }
}

/**
 * Short human description of a schedule, built from translated pieces so
 * that the logic stays testable without Android resources.
 */
data class ScheduleWords(
    val daily: String = "Every day at %s",
    val weekly: String = "%s at %s",
    val everyHour: String = "Every hour at :%s",
    val everyHours: String = "Every %d hours",
    val cron: String = "Cron: %s",
    val dayNames: Map<String, String> = mapOf(
        "mon" to "Mon", "tue" to "Tue", "wed" to "Wed", "thu" to "Thu", "fri" to "Fri", "sat" to "Sat", "sun" to "Sun",
    ),
    val everyDay: String = "Every day",
    val weekdays: String = "Weekdays",
)

/** `String.format` is JVM-only: the templates only use `%s`, `%d` and positional `%1$s` / `%2$d`. */
internal fun fmt(template: String, vararg args: Any?): String {
    var next = 0
    return Regex("%(?:(\\d+)\\$)?[sd]").replace(template) { m ->
        val i = m.groupValues[1].toIntOrNull()?.minus(1) ?: next++
        args.getOrNull(i)?.toString().orEmpty()
    }
}

fun ScheduleSpec.summary(w: ScheduleWords = ScheduleWords()): String = when (kind) {
    ScheduleKind.DAILY -> fmt(w.daily, time.orEmpty())
    ScheduleKind.WEEKLY -> {
        val d = days.orEmpty()
        val label = when {
            d.toSet() == ScheduleSpec.DAY_KEYS.toSet() -> w.everyDay
            d.toSet() == ScheduleSpec.DAY_KEYS.take(5).toSet() -> w.weekdays
            else -> ScheduleSpec.DAY_KEYS.filter { it in d }.joinToString(", ") { w.dayNames[it] ?: it }
        }
        fmt(w.weekly, label, time.orEmpty())
    }
    ScheduleKind.HOURLY -> if ((everyHours ?: 1) <= 1) fmt(w.everyHour, (minute ?: 0).toString().padStart(2, '0'))
        else fmt(w.everyHours, everyHours ?: 1)
    else -> fmt(w.cron, cron.orEmpty())
}

@Serializable
data class Schedule(
    val id: String,
    val name: String = "",
    val prompt: String = "",
    val schedule: ScheduleSpec = ScheduleSpec(),
    val cron: String = "",
    val timezone: String = "",
    @SerialName("agent_id") val agentId: String = "eri",
    @SerialName("conversation_id") val conversationId: String? = null,
    @SerialName("deep_link") val deepLink: String? = null,
    val notify: String = NotifyPolicy.ALWAYS,
    @SerialName("max_runtime_s") val maxRuntimeS: Double = 300.0,
    val enabled: Boolean = true,
    @SerialName("next_run") val nextRun: Double? = null,
    @SerialName("next_run_local") val nextRunLocal: String? = null,
    @SerialName("last_run_at") val lastRunAt: Double? = null,
    /** ok | failed | interrupted | missed */
    @SerialName("last_status") val lastStatus: String? = null,
    @SerialName("last_error") val lastError: String? = null,
    val running: Boolean = false,
)

@Serializable
data class ScheduleLimits(
    @SerialName("max_per_user") val maxPerUser: Int = 0,
    @SerialName("min_interval_s") val minIntervalS: Double = 0.0,
    @SerialName("max_runtime_s") val maxRuntimeS: Double = 0.0,
    @SerialName("default_runtime_s") val defaultRuntimeS: Double = 300.0,
)

@Serializable
data class ScheduleList(
    val schedules: List<Schedule> = emptyList(),
    val timezone: String = "",
    val limits: ScheduleLimits = ScheduleLimits(),
    @SerialName("agents_available") val agentsAvailable: Boolean = false,
    /** Kept raw: the UI has its own presets. */
    val presets: List<JsonObject> = emptyList(),
)

@Serializable
data class ScheduleCreate(
    val name: String,
    val prompt: String,
    val schedule: ScheduleSpec,
    @SerialName("agent_id") val agentId: String? = null,
    val notify: String = NotifyPolicy.ALWAYS,
    @SerialName("max_runtime_s") val maxRuntimeS: Double? = null,
    val enabled: Boolean = true,
)

/** PATCH: null = unchanged. */
@Serializable
data class SchedulePatch(
    val name: String? = null,
    val prompt: String? = null,
    val schedule: ScheduleSpec? = null,
    val notify: String? = null,
    @SerialName("max_runtime_s") val maxRuntimeS: Double? = null,
    val enabled: Boolean? = null,
)

@Serializable
data class SchedulePreviewIn(val schedule: ScheduleSpec, val count: Int = 5)

@Serializable
data class SchedulePreview(
    val cron: String = "",
    val timezone: String = "",
    @SerialName("next_runs") val nextRuns: List<Double> = emptyList(),
    @SerialName("next_runs_local") val nextRunsLocal: List<String> = emptyList(),
)

@Serializable
data class ScheduleRun(
    val id: String,
    @SerialName("schedule_id") val scheduleId: String = "",
    /** cron | manual */
    val trigger: String = "cron",
    /** queued | running | ok | failed | interrupted | missed */
    val status: String = "queued",
    @SerialName("scheduled_for") val scheduledFor: Double? = null,
    val created: Double? = null,
    val started: Double? = null,
    val finished: Double? = null,
    @SerialName("conversation_id") val conversationId: String? = null,
    val result: String? = null,
    val error: String? = null,
    val notified: Boolean? = null,
    val tools: List<String> = emptyList(),
    @SerialName("deep_link") val deepLink: String? = null,
)

@Serializable
data class ScheduleRunList(val runs: List<ScheduleRun> = emptyList())

@Serializable
data class ScheduleRunNow(val run: ScheduleRun? = null, val schedule: Schedule? = null)

/**
 * One line of `GET /v1/automations` (SPEC §876.1, §895): anything that runs by itself for the person, in one shape.
 * Only what the list shows is read; unknown fields are ignored. `edit` is kept raw (its keys differ by kind).
 */
@Serializable
data class AutomationItem(
    val id: String,
    /** system | schedule | routine | code_schedule */
    val kind: String = "",
    /** person | operator (an install-wide job, shown to an administrator) */
    val scope: String = "person",
    val name: String = "",
    val description: String = "",
    val enabled: Boolean? = null,
    @SerialName("read_only") val readOnly: Boolean = false,
    /** A cron expression for a stored row, a sentence for a host job. */
    val cadence: String? = null,
    @SerialName("next_run") val nextRun: Double? = null,
    @SerialName("next_run_local") val nextRunLocal: String? = null,
    @SerialName("last_run_at") val lastRunAt: Double? = null,
    @SerialName("last_status") val lastStatus: String? = null,
    /** Channels the result can reach (push, chat, whatsapp, mail). */
    val delivery: List<String> = emptyList(),
    val edit: JsonObject? = null,
    /** Stable codes, e.g. `time_after_last_tick`. */
    val warnings: List<String> = emptyList(),
) {
    /** Where the job is edited (`settings`, `tab`, `panel`, `api`, `operator`), when the server says. */
    val editWhere: String? get() = (edit?.get("where") as? JsonPrimitive)?.takeIf { it.isString }?.content
    /** True for the rows the Schedules screen already edits itself (kind `schedule`). */
    val isEditableSchedule: Boolean get() = kind == "schedule"
}

@Serializable
data class AutomationList(
    val automations: List<AutomationItem> = emptyList(),
    val timezone: String = "",
)
