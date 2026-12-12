// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.automation

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.automation.AuthChange
import io.github.enricof64.eri.shared.automation.AutomationItem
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
    /** SPEC §895: what ERI also runs for the person (system jobs, routines, ERI Code), read-only; empty when the server does not offer the list. */
    val others: List<AutomationItem> = emptyList(),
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
            loadOthers()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(loading = false, error = describe(e)) }
        }
    }

    /** The extra list never fails the screen: an older server, the switch off or any error just leaves it out. */
    private suspend fun loadOthers() {
        val rest = try {
            source.automations()?.automations.orEmpty().filterNot { it.isEditableSchedule }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            emptyList()
        }
        _state.update { it.copy(others = rest) }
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
