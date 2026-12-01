// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.automation.AuthChange
import io.github.enricof64.eri.shared.automation.McpServerPatch
import io.github.enricof64.eri.shared.automation.McpToolSetting
import io.github.enricof64.eri.shared.automation.SchedulePatch
import io.github.enricof64.eri.shared.automation.ScheduleSpec
import io.github.enricof64.eri.shared.net.AutomationApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class AutomationApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        AutomationApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(body, status, json) }))

    private suspend fun sent(): String = seen.last().body.toByteArray().decodeToString()

    @Test fun patchBodyHandlesTheWriteOnlySecret() {
        val keep = AutomationApi.mcpPatchBody(McpServerPatch(enabled = false)).toString()
        assertFalse("auth" in keep, keep)
        assertEquals("""{"auth":null}""", AutomationApi.mcpPatchBody(McpServerPatch(auth = AuthChange.Remove)).toString())
        val set = AutomationApi.mcpPatchBody(McpServerPatch(auth = AuthChange.Set("X-Api-Key", "s3cret"))).toString()
        assertTrue("\"header\":\"X-Api-Key\"" in set && "\"value\":\"s3cret\"" in set, set)
    }

    @Test fun toolsRefreshAndToolPatchPaths() = runTest {
        api(body = """{"server_id":"s 1","tools":[]}""").mcpTools("s 1", refresh = true)
        assertEquals("/v1/mcp/servers/s%201/tools", seen.last().url.encodedPath)
        assertEquals("true", seen.last().url.parameters["refresh"])
        val a = api(body = """{"name":"create_note","risk":"write","trusted":true}""")
        val t = a.patchMcpTool("s1", "create_note", McpToolSetting(trusted = true))
        assertTrue(t.trusted)
        assertEquals(HttpMethod.Patch, seen.last().method)
        assertEquals("""{"trusted":true}""", sent())
    }

    @Test fun schedulePreviewRunNowAndPatch() = runTest {
        val a = api(body = """{"cron":"0 8 * * *","timezone":"Europe/Paris","next_runs":[1.0,2.0],"next_runs_local":["a","b"]}""")
        val p = a.previewSchedule(ScheduleSpec.daily("08:00"), 2)
        assertEquals(listOf("a", "b"), p.nextRunsLocal)
        assertTrue("\"kind\":\"daily\"" in sent())
        api(body = """{"id":"x","enabled":false}""").patchSchedule("x", SchedulePatch(enabled = false))
        assertEquals("""{"enabled":false}""", sent())
        val r = api(status = HttpStatusCode.Accepted, body = """{"run":{"id":"r1","trigger":"manual","status":"queued"}}""").runScheduleNow("x")
        assertEquals("manual", r.run?.trigger)
        assertEquals("/v1/schedules/x/run", seen.last().url.encodedPath)
    }

    @Test fun templatesTestAddAndAgentDraft() = runTest {
        val l = api(body = """{"groups":["eri","home"],"can_manage":true,"templates":[{"id":"paperless","group":"home",
            "emoji":"🗄️","name":"Paperless-ngx","type":"openapi","url":null,"auth_header":"Authorization",
            "fields":[{"key":"url","kind":"url","label":"URL","placeholder":"http://","required":true,"help":"","default":""},
                      {"key":"token","kind":"secret","label":"Token","placeholder":"","required":true,"help":"","default":""}],
            "added":false}]}""").mcpTemplates("it")
        assertEquals("/v1/mcp/templates", seen.last().url.encodedPath)
        assertEquals("it", seen.last().url.parameters["lang"])
        assertEquals("secret", l.templates.single().fields[1].kind)
        assertTrue(l.canManage)

        api(body = """{"ok":true,"tools_count":4}""").testTemplate("paperless", mapOf("url" to "http://p", "token" to "t0k"))
        assertEquals("/v1/mcp/templates/paperless/test", seen.last().url.encodedPath)
        assertEquals("""{"values":{"url":"http://p","token":"t0k"}}""", sent())

        val s = api(status = HttpStatusCode.Created, body = """{"id":"s9","name":"Paperless-ngx","template":"paperless"}""")
            .addFromTemplate("paperless", mapOf("url" to "http://p"), name = " Docs ", offerToEri = false)
        assertEquals("paperless", s.template)
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("/v1/mcp/templates/paperless", seen.last().url.encodedPath)
        assertEquals("""{"values":{"url":"http://p"},"name":"Docs","offer_to_eri":false}""", sent())

        val d = api(body = """{"preset":null,"agent":{"name":"GitHub","emoji":"🐙","color":null,"tools":["mcp__github__*","ask_user"],
            "starters":["What can you do?"],"instructions":"You are GitHub"}}""").agentDraft("s 9", "en")
        assertEquals("/v1/mcp/servers/s%209/agent-draft", seen.last().url.encodedPath)
        assertEquals(null, d.preset)
        assertEquals(listOf("mcp__github__*", "ask_user"), d.agent.tools)
        val p = api(body = """{"preset":"eri-chef","agent":{"name":"ERI Chef"}}""").agentDraft("s1", "it")
        assertEquals("eri-chef", p.preset)
    }

    @Test fun errorsKeepTheServerCode() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Conflict, """{"error":{"code":"schedule.running","message":"a run is already queued"}}""").runScheduleNow("x")
        }
        assertEquals("schedule.running", e.code)
        assertEquals(409, e.status)
    }
}
