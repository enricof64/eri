// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.automation.McpServerList
import io.github.enricof64.eri.shared.automation.McpToolList
import io.github.enricof64.eri.shared.automation.ScheduleKind
import io.github.enricof64.eri.shared.automation.ScheduleList
import io.github.enricof64.eri.shared.automation.ScheduleSpec
import io.github.enricof64.eri.shared.automation.ScheduleWords
import io.github.enricof64.eri.shared.automation.summary
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AutomationModelsTest {

    @Test fun mcpServersDecodeWithoutSecretsAndIgnoreUnknownFields() {
        val json = """{"servers":[{"id":"s1","owner":"alice","shared":false,"slug":"notes","name":"Notes",
            "url":"https://mcp.example/mcp","transport":"auto","detected_transport":"sse","enabled":true,
            "offer_to_eri":false,"tool_settings":{"create_note":{"trusted":true}},"timeout_s":15,
            "auth":{"header":"Authorization","configured":true},"tools_count":4,"tools_available":3,
            "last_error":null,"server_info":{"name":"fake","version":"1"},"can_manage":true,"future":[1]}],
            "can_manage":true}"""
        val s = BrainJson.decodeFromString(McpServerList.serializer(), json).servers.single()
        assertTrue(s.auth.configured)
        assertFalse(s.offerToEri)
        assertEquals("sse", s.detectedTransport)
        assertEquals(true, s.toolSettings["create_note"]?.trusted)
        assertNull(s.lastError)
    }

    @Test fun mcpToolsDecode() {
        val json = """{"server_id":"s1","tools":[{"name":"create_note","exposed_name":"mcp__notes__create_note",
            "selector":"mcp:notes:create_note","risk":"write","needs_approval":true,"available":false,
            "reason":"approvals_unavailable","input_schema":{"type":"object"}}],"error":{"code":"mcp.timeout","message":"slow"}}"""
        val l = BrainJson.decodeFromString(McpToolList.serializer(), json)
        assertTrue(l.tools.single().isWrite)
        assertEquals("approvals_unavailable", l.tools.single().reason)
        assertEquals("mcp.timeout", l.error?.code)
    }

    @Test fun schedulesDecode() {
        val json = """{"schedules":[{"id":"x","name":"Expenses","prompt":"Review","schedule":{"kind":"weekly",
            "days":["mon"],"time":"08:00"},"cron":"0 8 * * 1","timezone":"Europe/Paris","agent_id":"eri",
            "conversation_id":null,"notify":"always","max_runtime_s":300,"enabled":true,"next_run":1.79E9,
            "last_status":"ok","running":false}],"timezone":"Europe/Paris","presets":[{"kind":"daily"}],
            "limits":{"max_per_user":20,"min_interval_s":900}}"""
        val l = BrainJson.decodeFromString(ScheduleList.serializer(), json)
        val s = l.schedules.single()
        assertEquals(ScheduleKind.WEEKLY, s.schedule.kind)
        assertEquals(listOf("mon"), s.schedule.days)
        assertEquals(900.0, l.limits.minIntervalS)
    }

    @Test fun presetsBuildValidSpecs() {
        assertEquals("08:05", ScheduleSpec.normalizeTime("8:05"))
        assertNull(ScheduleSpec.normalizeTime("25:00"))
        assertTrue(ScheduleSpec.daily("7:30").isValid)
        val w = ScheduleSpec.weekly(setOf("fri", "mon"), "18:00")
        assertEquals(listOf("mon", "fri"), w.days)
        assertTrue(w.isValid)
        assertFalse(ScheduleSpec.weekly(emptySet(), "18:00").isValid)
        assertTrue(ScheduleSpec.hourly(4).isValid)
        assertFalse(ScheduleSpec.hourly(0).isValid)
        assertEquals("0 8 * * 1-5", ScheduleSpec.cron(" 0  8 * * 1-5 ").cron)
        assertFalse(ScheduleSpec.cron("* * *").isValid)
        val enc = BrainJson.encodeToString(ScheduleSpec.serializer(), ScheduleSpec.hourly(6))
        assertTrue("\"every_hours\":6" in enc && "\"time\"" !in enc, enc)
    }

    @Test fun summaries() {
        val w = ScheduleWords()
        assertEquals("Every day at 08:00", ScheduleSpec.daily("08:00").summary(w))
        assertEquals("Mon, Fri at 18:00", ScheduleSpec.weekly(setOf("mon", "fri"), "18:00").summary(w))
        assertEquals("Weekdays at 07:00", ScheduleSpec.weekly(ScheduleSpec.DAY_KEYS.take(5), "07:00").summary(w))
        assertEquals("Every 4 hours", ScheduleSpec.hourly(4).summary(w))
        assertEquals("Every hour at :15", ScheduleSpec.hourly(1, 15).summary(w))
        assertEquals("Cron: 0 9 1 * *", ScheduleSpec.cron("0 9 1 * *").summary(w))
    }
}
