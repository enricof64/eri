package io.github.enricof64.eri.chat.automation

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.automation.AuthChange
import io.github.enricof64.eri.shared.automation.McpAuthIn
import io.github.enricof64.eri.shared.automation.McpOverview
import io.github.enricof64.eri.shared.automation.McpProbe
import io.github.enricof64.eri.shared.automation.McpProbeIn
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.McpServerCreate
import io.github.enricof64.eri.shared.automation.McpServerList
import io.github.enricof64.eri.shared.automation.McpServerPatch
import io.github.enricof64.eri.shared.automation.McpServerType
import io.github.enricof64.eri.shared.automation.McpTemplate
import io.github.enricof64.eri.shared.automation.McpTemplateList
import io.github.enricof64.eri.shared.automation.McpTool
import io.github.enricof64.eri.shared.automation.McpToolList
import io.github.enricof64.eri.shared.automation.McpToolSetting
import io.github.enricof64.eri.shared.automation.McpTransport
import io.github.enricof64.eri.shared.automation.NotifyPolicy
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.ScheduleCreate
import io.github.enricof64.eri.shared.automation.ScheduleKind
import io.github.enricof64.eri.shared.automation.ScheduleLimits
import io.github.enricof64.eri.shared.automation.ScheduleList
import io.github.enricof64.eri.shared.automation.SchedulePatch
import io.github.enricof64.eri.shared.automation.SchedulePreview
import io.github.enricof64.eri.shared.automation.ScheduleRun
import io.github.enricof64.eri.shared.automation.ScheduleRunNow
import io.github.enricof64.eri.shared.automation.ScheduleSpec
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the MCP and schedule screens need; an interface so the view models are tested with a fake. */
interface AutomationSource {
    suspend fun mcpOverview(): McpOverview
    suspend fun mcpServers(): McpServerList
    suspend fun createMcpServer(body: McpServerCreate): McpServer
    suspend fun patchMcpServer(id: String, patch: McpServerPatch): McpServer
    suspend fun deleteMcpServer(id: String)
    suspend fun mcpTools(id: String, refresh: Boolean): McpToolList
    suspend fun patchMcpTool(id: String, tool: String, setting: McpToolSetting): McpTool
    suspend fun testMcpServer(id: String): McpProbe
    suspend fun probeMcp(body: McpProbeIn): McpProbe
    // tool-source templates (Agent Studio, SPEC §19.8)
    suspend fun mcpTemplates(lang: String): McpTemplateList
    suspend fun testTemplate(id: String, values: Map<String, String>): McpProbe
    suspend fun addFromTemplate(id: String, values: Map<String, String>, name: String?, offerToEri: Boolean?): McpServer

    suspend fun schedules(): ScheduleList
    suspend fun createSchedule(body: ScheduleCreate): Schedule
    suspend fun patchSchedule(id: String, patch: SchedulePatch): Schedule
    suspend fun deleteSchedule(id: String)
    suspend fun previewSchedule(spec: ScheduleSpec): SchedulePreview
    suspend fun runScheduleNow(id: String): ScheduleRunNow
    suspend fun scheduleRuns(id: String): List<ScheduleRun>
}

/** The real one: the API of the ACTIVE profile. */
class ApiAutomationSource(private val repository: BrainRepository) : AutomationSource {
    private suspend fun api() = repository.automation()
    override suspend fun mcpOverview() = api().mcpOverview()
    override suspend fun mcpServers() = api().mcpServers()
    override suspend fun createMcpServer(body: McpServerCreate) = api().createMcpServer(body)
    override suspend fun patchMcpServer(id: String, patch: McpServerPatch) = api().patchMcpServer(id, patch)
    override suspend fun deleteMcpServer(id: String) = api().deleteMcpServer(id)
    override suspend fun mcpTools(id: String, refresh: Boolean) = api().mcpTools(id, refresh)
    override suspend fun patchMcpTool(id: String, tool: String, setting: McpToolSetting) = api().patchMcpTool(id, tool, setting)
    override suspend fun testMcpServer(id: String) = api().testMcpServer(id)
    override suspend fun probeMcp(body: McpProbeIn) = api().probeMcp(body)
    override suspend fun mcpTemplates(lang: String) = api().mcpTemplates(lang)
    override suspend fun testTemplate(id: String, values: Map<String, String>) = api().testTemplate(id, values)
    override suspend fun addFromTemplate(id: String, values: Map<String, String>, name: String?, offerToEri: Boolean?) =
        api().addFromTemplate(id, values, name = name, offerToEri = offerToEri)
    override suspend fun schedules() = api().schedules()
    override suspend fun createSchedule(body: ScheduleCreate) = api().createSchedule(body)
    override suspend fun patchSchedule(id: String, patch: SchedulePatch) = api().patchSchedule(id, patch)
    override suspend fun deleteSchedule(id: String) = api().deleteSchedule(id)
    override suspend fun previewSchedule(spec: ScheduleSpec) = api().previewSchedule(spec)
    override suspend fun runScheduleNow(id: String) = api().runScheduleNow(id)
    override suspend fun scheduleRuns(id: String) = api().scheduleRuns(id)
}

// ── MCP ─────────────────────────────────────────────────────────────────────

/** The «add server» form. The secret is typed here and never read back from the server. */
data class McpServerForm(
    val name: String = "",
    val url: String = "",
    val transport: String = McpTransport.AUTO,
    val authHeader: String = "Authorization",
    val secret: String = "",
    val offerToEri: Boolean = true,
    /** mcp | openapi */
    val type: String = McpServerType.MCP,
    /** OpenAPI only: document URL (blank = `<url>/openapi.json`). */
    val specUrl: String = "",
) {
    val isValid: Boolean get() = name.isNotBlank() && (url.trim().startsWith("https://") || url.trim().startsWith("http://"))

    private fun auth(): McpAuthIn? = secret.trim().takeIf { it.isNotEmpty() }?.let { McpAuthIn(authHeader.trim().ifEmpty { "Authorization" }, it) }

    private fun spec(): String? = specUrl.trim().takeIf { type == McpServerType.OPENAPI && it.isNotEmpty() }

    fun toCreate() = McpServerCreate(name = name.trim(), type = type, url = url.trim(), specUrl = spec(),
        transport = transport, auth = auth(), offerToEri = offerToEri)
    fun toProbe() = McpProbeIn(type = type, url = url.trim(), specUrl = spec(), transport = transport, auth = auth())
}

data class McpState(
    val loading: Boolean = true,
    val overview: McpOverview? = null,
    val servers: List<McpServer> = emptyList(),
    val canManage: Boolean = false,
    val error: String? = null,
    /** Tools of the server open in the detail, by server id. */
    val tools: Map<String, McpToolList> = emptyMap(),
    val toolsLoading: Set<String> = emptySet(),
    /** Last test result: by server id, or [FORM_KEY] for the unsaved form. */
    val probes: Map<String, McpProbe> = emptyMap(),
    val testing: Set<String> = emptySet(),
    val saving: Boolean = false,
    /** Ready-made tool servers (Agent Studio, SPEC §19.8); null = not loaded yet. */
    val templates: McpTemplateList? = null,
) {
    companion object {
        const val FORM_KEY = "_form"
        /** Probe key of the template form. */
        const val TEMPLATE_KEY = "_template"
    }
}

class McpViewModel(
    private val source: AutomationSource,
    private val describe: (Throwable) -> String,
) : ViewModel() {
    private val _state = MutableStateFlow(McpState())
    val state: StateFlow<McpState> = _state.asStateFlow()
    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 4)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    init { refresh() }

    private fun fail(e: Throwable) {
        if (e is CancellationException) throw e
        _notices.tryEmit(describe(e))
    }

    fun refresh() = viewModelScope.launch {
        _state.update { it.copy(loading = true, error = null) }
        try {
            val ov = source.mcpOverview()
            val list = source.mcpServers()
            _state.update { it.copy(loading = false, overview = ov, servers = list.servers, canManage = list.canManage && ov.canManage) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(loading = false, error = describe(e)) }
        }
    }

    private fun replace(s: McpServer) = _state.update { st -> st.copy(servers = st.servers.map { if (it.id == s.id) s else it }) }

    fun setEnabled(server: McpServer, enabled: Boolean) = viewModelScope.launch {
        replace(server.copy(enabled = enabled))
        try { replace(source.patchMcpServer(server.id, McpServerPatch(enabled = enabled))) } catch (e: Exception) { replace(server); fail(e) }
    }

    fun setOfferToEri(server: McpServer, offer: Boolean) = viewModelScope.launch {
        replace(server.copy(offerToEri = offer))
        try { replace(source.patchMcpServer(server.id, McpServerPatch(offerToEri = offer))) } catch (e: Exception) { replace(server); fail(e) }
    }

    /** Replace or remove the stored secret (write-only). */
    fun changeSecret(server: McpServer, header: String, value: String?) = viewModelScope.launch {
        val change = if (value.isNullOrBlank()) AuthChange.Remove else AuthChange.Set(header.ifBlank { "Authorization" }, value.trim())
        try { replace(source.patchMcpServer(server.id, McpServerPatch(auth = change))) } catch (e: Exception) { fail(e) }
    }

    fun create(form: McpServerForm, onDone: (McpServer) -> Unit) = viewModelScope.launch {
        _state.update { it.copy(saving = true) }
        try {
            val s = source.createMcpServer(form.toCreate())
            _state.update { it.copy(saving = false, servers = it.servers + s, probes = it.probes - McpState.FORM_KEY) }
            onDone(s)
        } catch (e: Exception) {
            _state.update { it.copy(saving = false) }
            fail(e)
        }
    }

    fun probe(form: McpServerForm) = testing(McpState.FORM_KEY) { source.probeMcp(form.toProbe()) }

    fun loadTemplates(lang: String, force: Boolean = false) {
        if (_state.value.templates != null && !force) return
        viewModelScope.launch {
            try {
                val t = source.mcpTemplates(lang)
                _state.update { it.copy(templates = t) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    /** «Prova e scopri gli strumenti» of a template form (nothing stored). */
    fun probeTemplate(t: McpTemplate, values: Map<String, String>) =
        testing(McpState.TEMPLATE_KEY) { source.testTemplate(t.id, values) }

    fun clearTemplateProbe() = _state.update { it.copy(probes = it.probes - McpState.TEMPLATE_KEY) }

    /** Adds the server of a template; [onDone] gets it (to open its detail). */
    fun addFromTemplate(t: McpTemplate, values: Map<String, String>, name: String?, offerToEri: Boolean, lang: String,
                        onDone: (McpServer) -> Unit) = viewModelScope.launch {
        if (_state.value.saving) return@launch
        _state.update { it.copy(saving = true) }
        try {
            val s = source.addFromTemplate(t.id, values, name?.trim()?.ifEmpty { null }, offerToEri)
            _state.update { it.copy(saving = false, servers = it.servers.filterNot { x -> x.id == s.id } + s,
                probes = it.probes - McpState.TEMPLATE_KEY) }
            onDone(s)
            loadTemplates(lang, force = true)
        } catch (e: Exception) {
            _state.update { it.copy(saving = false) }
            fail(e)
        }
    }

    fun test(server: McpServer) = testing(server.id) {
        source.testMcpServer(server.id).also { if (it.ok) loadTools(server.id) }
    }

    private fun testing(key: String, block: suspend () -> McpProbe) = viewModelScope.launch {
        _state.update { it.copy(testing = it.testing + key, probes = it.probes - key) }
        try {
            val p = block()
            _state.update { it.copy(testing = it.testing - key, probes = it.probes + (key to p)) }
        } catch (e: Exception) {
            _state.update { it.copy(testing = it.testing - key) }
            fail(e)
        }
    }

    fun loadTools(id: String, refresh: Boolean = false) = viewModelScope.launch {
        _state.update { it.copy(toolsLoading = it.toolsLoading + id) }
        try {
            val l = source.mcpTools(id, refresh)
            _state.update { it.copy(toolsLoading = it.toolsLoading - id, tools = it.tools + (id to l)) }
            if (refresh) refresh()
        } catch (e: Exception) {
            _state.update { it.copy(toolsLoading = it.toolsLoading - id) }
            fail(e)
        }
    }

    fun setTool(serverId: String, tool: McpTool, setting: McpToolSetting) = viewModelScope.launch {
        try {
            val t = source.patchMcpTool(serverId, tool.name, setting)
            _state.update { st ->
                val l = st.tools[serverId] ?: return@update st
                st.copy(tools = st.tools + (serverId to l.copy(tools = l.tools.map { if (it.name == t.name) t else it })))
            }
        } catch (e: Exception) {
            fail(e)
        }
    }

    fun delete(server: McpServer, onDone: () -> Unit) = viewModelScope.launch {
        try {
            source.deleteMcpServer(server.id)
            _state.update { st -> st.copy(servers = st.servers.filter { it.id != server.id }, tools = st.tools - server.id) }
            onDone()
        } catch (e: Exception) {
            fail(e)
        }
    }
}

// ── schedules ───────────────────────────────────────────────────────────────

/** The create/edit form of a scheduled task; pure, so it is unit-tested. */
data class ScheduleForm(
    val name: String = "",
    val prompt: String = "",
    val kind: String = ScheduleKind.WEEKLY,
    val time: String = "08:00",
    val days: Set<String> = setOf("mon"),
    val everyHours: Int = 4,
    val minute: Int = 0,
    val cron: String = "0 8 * * 1",
    val notify: String = NotifyPolicy.ALWAYS,
    val enabled: Boolean = true,
) {
    fun spec(): ScheduleSpec = when (kind) {
        ScheduleKind.DAILY -> ScheduleSpec.daily(time)
        ScheduleKind.WEEKLY -> ScheduleSpec.weekly(days, time)
        ScheduleKind.HOURLY -> ScheduleSpec.hourly(everyHours, minute)
        else -> ScheduleSpec.cron(cron)
    }

    val isValid: Boolean get() = name.isNotBlank() && prompt.isNotBlank() && spec().isValid

    fun toCreate() = ScheduleCreate(name = name.trim(), prompt = prompt.trim(), schedule = spec(), notify = notify, enabled = enabled)

    /** Only what changed with respect to [s]. */
    fun toPatch(s: Schedule): SchedulePatch = SchedulePatch(
        name = name.trim().takeIf { it != s.name },
        prompt = prompt.trim().takeIf { it != s.prompt },
        schedule = spec().takeIf { it != s.schedule },
        notify = notify.takeIf { it != s.notify },
        enabled = enabled.takeIf { it != s.enabled },
    )

    companion object {
        fun from(s: Schedule): ScheduleForm {
            val sp = s.schedule
            return ScheduleForm(
                name = s.name, prompt = s.prompt, kind = sp.kind,
                time = ScheduleSpec.normalizeTime(sp.time) ?: "08:00",
                days = sp.days?.toSet()?.takeIf { it.isNotEmpty() } ?: setOf("mon"),
                everyHours = sp.everyHours ?: 4, minute = sp.minute ?: 0,
                cron = sp.cron ?: s.cron.ifBlank { "0 8 * * 1" },
                notify = s.notify, enabled = s.enabled,
            )
        }
    }
}

data class SchedulesState(
    val loading: Boolean = true,
    val schedules: List<Schedule> = emptyList(),
    val timezone: String = "",
    val limits: ScheduleLimits = ScheduleLimits(),
    val error: String? = null,
    val runs: Map<String, List<ScheduleRun>> = emptyMap(),
    val preview: SchedulePreview? = null,
    val previewError: String? = null,
    val saving: Boolean = false,
)

class SchedulesViewModel(
    private val source: AutomationSource,
    private val describe: (Throwable) -> String,
) : ViewModel() {
    private val _state = MutableStateFlow(SchedulesState())
    val state: StateFlow<SchedulesState> = _state.asStateFlow()
    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 4)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    init { refresh() }

    private fun fail(e: Throwable) {
        if (e is CancellationException) throw e
        _notices.tryEmit(describe(e))
    }

    fun refresh() = viewModelScope.launch {
        _state.update { it.copy(loading = true, error = null) }
        try {
            val l = source.schedules()
            _state.update { it.copy(loading = false, schedules = l.schedules, timezone = l.timezone, limits = l.limits) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(loading = false, error = describe(e)) }
        }
    }

    private fun replace(s: Schedule) = _state.update { st -> st.copy(schedules = st.schedules.map { if (it.id == s.id) s else it }) }

    fun setEnabled(s: Schedule, enabled: Boolean) = viewModelScope.launch {
        replace(s.copy(enabled = enabled))
        try { replace(source.patchSchedule(s.id, SchedulePatch(enabled = enabled))) } catch (e: Exception) { replace(s); fail(e) }
    }

    fun save(existing: Schedule?, form: ScheduleForm, onDone: () -> Unit) = viewModelScope.launch {
        _state.update { it.copy(saving = true) }
        try {
            if (existing == null) {
                val s = source.createSchedule(form.toCreate())
                _state.update { it.copy(schedules = it.schedules + s) }
            } else {
                replace(source.patchSchedule(existing.id, form.toPatch(existing)))
            }
            _state.update { it.copy(saving = false, preview = null) }
            onDone()
        } catch (e: Exception) {
            _state.update { it.copy(saving = false) }
            fail(e)
        }
    }

    fun preview(spec: ScheduleSpec) = viewModelScope.launch {
        if (!spec.isValid) {
            _state.update { it.copy(preview = null, previewError = null) }
            return@launch
        }
        try {
            val p = source.previewSchedule(spec)
            _state.update { it.copy(preview = p, previewError = null) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(preview = null, previewError = describe(e)) }
        }
    }

    fun runNow(s: Schedule, started: String) = viewModelScope.launch {
        try {
            val r = source.runScheduleNow(s.id)
            r.schedule?.let(::replace) ?: replace(s.copy(running = true))
            _notices.tryEmit(started)
            loadRuns(s.id)
        } catch (e: Exception) {
            fail(e)
        }
    }

    fun loadRuns(id: String) = viewModelScope.launch {
        try {
            val runs = source.scheduleRuns(id)
            _state.update { it.copy(runs = it.runs + (id to runs)) }
        } catch (e: Exception) {
            fail(e)
        }
    }

    fun delete(s: Schedule, onDone: () -> Unit) = viewModelScope.launch {
        try {
            source.deleteSchedule(s.id)
            _state.update { st -> st.copy(schedules = st.schedules.filter { it.id != s.id }, runs = st.runs - s.id) }
            onDone()
        } catch (e: Exception) {
            fail(e)
        }
    }
}
