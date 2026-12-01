// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.chat.automation.AutomationSource
import io.github.enricof64.eri.shared.automation.McpOverview
import io.github.enricof64.eri.shared.automation.McpProbe
import io.github.enricof64.eri.shared.automation.McpProbeIn
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.McpServerCreate
import io.github.enricof64.eri.shared.automation.McpServerList
import io.github.enricof64.eri.shared.automation.McpServerPatch
import io.github.enricof64.eri.shared.automation.McpTemplateList
import io.github.enricof64.eri.shared.automation.McpTool
import io.github.enricof64.eri.shared.automation.McpToolList
import io.github.enricof64.eri.shared.automation.McpToolSetting
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.ScheduleCreate
import io.github.enricof64.eri.shared.automation.ScheduleLimits
import io.github.enricof64.eri.shared.automation.ScheduleList
import io.github.enricof64.eri.shared.automation.SchedulePatch
import io.github.enricof64.eri.shared.automation.SchedulePreview
import io.github.enricof64.eri.shared.automation.ScheduleRun
import io.github.enricof64.eri.shared.automation.ScheduleRunNow
import io.github.enricof64.eri.shared.automation.ScheduleSpec

/**
 * The automation API of the `-eriDevFixture` run and of tests: the scheduled tasks live in memory (create, change, delete and
 * «run now» all work, so the shared screen can be driven for real); the tool sources are not part of the fixture.
 */
class FixtureAutomationSource(initial: List<Schedule>) : AutomationSource {
    private val items = initial.toMutableList()
    private var next = 100

    private fun notInFixture(): Nothing = throw UnsupportedOperationException("not part of the fixture")

    override suspend fun mcpOverview(): McpOverview = notInFixture()
    override suspend fun mcpServers(): McpServerList = notInFixture()
    override suspend fun createMcpServer(body: McpServerCreate): McpServer = notInFixture()
    override suspend fun patchMcpServer(id: String, patch: McpServerPatch): McpServer = notInFixture()
    override suspend fun deleteMcpServer(id: String): Unit = notInFixture()
    override suspend fun mcpTools(id: String, refresh: Boolean): McpToolList = notInFixture()
    override suspend fun patchMcpTool(id: String, tool: String, setting: McpToolSetting): McpTool = notInFixture()
    override suspend fun testMcpServer(id: String): McpProbe = notInFixture()
    override suspend fun probeMcp(body: McpProbeIn): McpProbe = notInFixture()
    override suspend fun mcpTemplates(lang: String): McpTemplateList = notInFixture()
    override suspend fun testTemplate(id: String, values: Map<String, String>): McpProbe = notInFixture()
    override suspend fun addFromTemplate(id: String, values: Map<String, String>, name: String?, offerToEri: Boolean?): McpServer = notInFixture()

    override suspend fun schedules(): ScheduleList = ScheduleList(
        schedules = items.toList(), timezone = "Europe/Paris",
        limits = ScheduleLimits(maxPerUser = 20, minIntervalS = 3600.0, maxRuntimeS = 1800.0, defaultRuntimeS = 300.0),
    )

    override suspend fun createSchedule(body: ScheduleCreate): Schedule {
        val s = Schedule(id = "sc${next++}", name = body.name, prompt = body.prompt, schedule = body.schedule, notify = body.notify,
            enabled = body.enabled, nextRunLocal = "Tomorrow 08:00")
        items += s
        return s
    }

    override suspend fun patchSchedule(id: String, patch: SchedulePatch): Schedule {
        val i = items.indexOfFirst { it.id == id }
        val o = items[i]
        val n = o.copy(
            name = patch.name ?: o.name, prompt = patch.prompt ?: o.prompt, schedule = patch.schedule ?: o.schedule,
            notify = patch.notify ?: o.notify, enabled = patch.enabled ?: o.enabled,
        )
        items[i] = n
        return n
    }

    override suspend fun deleteSchedule(id: String) { items.removeAll { it.id == id } }

    override suspend fun previewSchedule(spec: ScheduleSpec): SchedulePreview = SchedulePreview(
        timezone = "Europe/Paris", nextRunsLocal = listOf("Tomorrow 08:00", "Friday 08:00", "Saturday 08:00"),
    )

    override suspend fun runScheduleNow(id: String): ScheduleRunNow {
        val s = items.first { it.id == id }
        return ScheduleRunNow(run = ScheduleRun(id = "run-now", scheduleId = id, trigger = "manual", status = "queued"), schedule = s)
    }

    override suspend fun scheduleRuns(id: String): List<ScheduleRun> = listOf(
        ScheduleRun(id = "r1", scheduleId = id, trigger = "cron", status = "ok", conversationId = "fx-trip", result = "Three meetings, one deadline."),
        ScheduleRun(id = "r2", scheduleId = id, trigger = "cron", status = "failed", result = "The calendar did not answer."),
    )
}
