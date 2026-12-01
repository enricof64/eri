// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.automation.McpServerForm
import io.github.enricof64.eri.chat.automation.ScheduleForm
import io.github.enricof64.eri.shared.automation.McpServerType
import io.github.enricof64.eri.shared.automation.NotifyPolicy
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.ScheduleKind
import io.github.enricof64.eri.shared.automation.ScheduleSpec
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AutomationFormsTest {

    @Test fun scheduleFormBuildsTheSpecOfItsKind() {
        val f = ScheduleForm(name = "Expenses", prompt = "Review", kind = ScheduleKind.WEEKLY, time = "8:00", days = setOf("fri", "mon"))
        assertEquals(ScheduleSpec(ScheduleKind.WEEKLY, time = "08:00", days = listOf("mon", "fri")), f.spec())
        assertTrue(f.isValid)
        assertFalse(f.copy(name = " ").isValid)
        assertFalse(f.copy(kind = ScheduleKind.HOURLY, everyHours = 0).isValid)
        assertEquals("0 9 1 * *", f.copy(kind = ScheduleKind.CRON, cron = "0 9 1 * *").spec().cron)
    }

    @Test fun editSendsOnlyWhatChanged() {
        val s = Schedule(id = "x", name = "Expenses", prompt = "Review", schedule = ScheduleSpec.daily("08:00"),
            notify = NotifyPolicy.ALWAYS, enabled = true)
        val f = ScheduleForm.from(s)
        assertEquals(ScheduleKind.DAILY, f.kind)
        val p = f.copy(time = "09:30").toPatch(s)
        assertEquals(ScheduleSpec.daily("09:30"), p.schedule)
        assertNull(p.name)
        assertNull(p.prompt)
        assertNull(p.enabled)
        assertNull(f.toPatch(s).schedule)
    }

    @Test fun mcpFormSendsTheSecretOnlyWhenTyped() {
        val f = McpServerForm(name = "Notes", url = " https://mcp.example.org/mcp ")
        assertTrue(f.isValid)
        assertNull(f.toCreate().auth)
        assertEquals("https://mcp.example.org/mcp", f.toCreate().url)
        val withSecret = f.copy(authHeader = "", secret = "Bearer t").toCreate().auth
        assertEquals("Authorization", withSecret?.header)
        assertEquals("Bearer t", withSecret?.value)
        assertFalse(McpServerForm(name = "x", url = "ftp://x").isValid)
    }

    @Test fun openApiFormSendsTypeAndDocumentOnlyForOpenApi() {
        val f = McpServerForm(name = "Pantry", url = "http://pantry.example:8000", type = McpServerType.OPENAPI,
            specUrl = " /docs/openapi.json ")
        assertEquals(McpServerType.OPENAPI, f.toCreate().type)
        assertEquals("/docs/openapi.json", f.toCreate().specUrl)
        assertEquals("/docs/openapi.json", f.toProbe().specUrl)
        assertNull(f.copy(specUrl = " ").toCreate().specUrl)
        // an MCP server never carries a document URL
        val mcp = f.copy(type = McpServerType.MCP).toCreate()
        assertEquals(McpServerType.MCP, mcp.type)
        assertNull(mcp.specUrl)
    }
}
