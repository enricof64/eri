// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.ProjectTarget
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.net.ConversationQuery
import io.github.enricof64.eri.shared.net.HistoryApi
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
import kotlin.test.assertNull
import kotlin.test.assertTrue

class HistoryApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        HistoryApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(body, status, json) }))

    @Test fun conversationListSendsTheAgentFilterOnBothPathsAndOmitsItWhenEmpty() = runTest {
        val a = api(body = """{"results":[],"next_before":null}""")
        a.conversations(ConversationQuery(agents = linkedSetOf("ag_chef", "none")))
        assertEquals("ag_chef,none", seen.last().url.parameters["agent"])
        a.conversations(ConversationQuery(everywhere = true, agents = setOf("ag_chef")))
        assertEquals("/v1/history/spaces/conversations", seen.last().url.encodedPath)
        assertEquals("ag_chef", seen.last().url.parameters["agent"])
        a.conversations(ConversationQuery())
        assertNull(seen.last().url.parameters["agent"])
    }

    @Test fun conversationListSendsFiltersAndPagingCursor() = runTest {
        val a = api(body = """{"results":[{"id":"c1","title":"Seeds","channel":"chat","match":{"message_id":"m","snippet":"<mark>seed</mark>s"}}],"next_before":12.5}""")
        val page = a.conversations(ConversationQuery(projectId = "p1", categories = setOf(ChatCategory.CHAT), scope = ConversationScope.MINE,
            q = " seed ", before = 99.0, limit = 20))
        val u = seen.single().url
        assertEquals("/v1/history/conversations", u.encodedPath)
        assertEquals("p1", u.parameters["project_id"])
        assertEquals("chat", u.parameters["category"])
        assertEquals("mine", u.parameters["scope"])
        assertEquals("seed", u.parameters["q"])
        assertEquals("99.0", u.parameters["before"])
        assertEquals("false", u.parameters["archived"])
        assertEquals(12.5, page.nextBefore)
        assertEquals("<mark>seed</mark>s", page.results.single().match?.snippet)
        assertEquals("Bearer sbmcp_t", seen.single().headers[HttpHeaders.Authorization])
    }

    // SPEC §193.2: a second opinion from another API model, the chat's own model untouched
    @Test fun secondOpinionPostsTheModelAndReadsTheMessage() = runTest {
        val a = api(body = """{"message_id":"m9","text":"**Secondo parere · Claude Opus 5.5 - API**\n\nok","model":"p1/claude-opus-5-5","label":"Claude Opus 5.5 - API"}""")
        val r = a.secondOpinion("c1", "p1/claude-opus-5-5")
        assertEquals("/v1/history/conversations/c1/second-opinion", seen.last().url.encodedPath)
        assertEquals(HttpMethod.Post, seen.last().method)
        val sent = kotlinx.serialization.json.Json.parseToJsonElement(seen.last().body.toByteArray().decodeToString())
            .let { it as kotlinx.serialization.json.JsonObject }
        assertEquals("p1/claude-opus-5-5", (sent["model"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertEquals("m9", r.messageId)
        assertEquals("Claude Opus 5.5 - API", r.label)
        assertTrue(r.text.startsWith("**Secondo parere"))
    }

    @Test fun unfiledUsesProjectNone() = runTest {
        api(body = """{"results":[]}""").conversations(ConversationQuery(unfiledOnly = true))
        assertEquals("none", seen.single().url.parameters["project_id"])
    }

    @Test fun categoriesAre404TolerantForOlderServers() = runTest {
        assertNull(api(HttpStatusCode.NotFound, """{"detail":"Not Found"}""").categories())
        val c = api(body = """{"counts":{"chat":4,"assistant":2},"last_updated_at":{"chat":1.0,"api":null}}""").categories()!!
        assertEquals(4, c.count(ChatCategory.CHAT))
        assertNull(c.count(ChatCategory.API))
    }

    @Test fun patchCanMoveOutOfAProject() = runTest {
        api(body = """{"id":"c1"}""").patchConversation("c1", ConversationPatch(project = ProjectTarget.None, pinned = true))
        val req = seen.single()
        assertEquals(HttpMethod.Patch, req.method)
        val sent = req.body.toByteArray().decodeToString()
        assertTrue("\"project_id\":null" in sent && "\"pinned\":true" in sent && "title" !in sent, sent)
    }

    @Test fun patchCanChangeOrClearTheAgent() = runTest {
        api(body = """{"id":"c1"}""").patchConversation("c1", ConversationPatch(agent = io.github.enricof64.eri.shared.history.AgentTarget.Use("ag1")))
        assertTrue("\"agent_id\":\"ag1\"" in seen.last().body.toByteArray().decodeToString())
        api(body = """{"id":"c1"}""").patchConversation("c1", ConversationPatch(agent = io.github.enricof64.eri.shared.history.AgentTarget.None))
        val sent = seen.last().body.toByteArray().decodeToString()
        assertTrue("\"agent_id\":null" in sent && "project_id" !in sent, sent)
    }

    @Test fun projectDefaultAgentAndRunningFlagDecode() = runTest {
        val p = api(body = """{"id":"p1","name":"Trip","default_agent_id":"ag1"}""")
            .updateProject("p1", io.github.enricof64.eri.shared.history.ProjectPatch(defaultAgentId = ""))
        assertEquals("ag1", p.defaultAgentId)
        assertTrue("\"default_agent_id\":\"\"" in seen.last().body.toByteArray().decodeToString())
        val page = api(body = """{"results":[{"id":"c1","running":true}],"next_before":null}""")
            .conversations(io.github.enricof64.eri.shared.net.ConversationQuery())
        assertTrue(page.results.single().running)
        assertTrue(seen.last().url.parameters["category"] == null)    // no category = all of them
    }

    @Test fun branchRegenerateAndExport() = runTest {
        api(body = """{"conversation":{"id":"c1"},"messages":[]}""").switchBranch("c1", "m2")
        assertEquals("/v1/history/conversations/c1/branch", seen.last().url.encodedPath)
        assertTrue("\"message_id\":\"m2\"" in seen.last().body.toByteArray().decodeToString())
        api(body = """{"text":"again"}""").regenerate("c1", "model-deep")
        assertEquals("/v1/history/conversations/c1/regenerate", seen.last().url.encodedPath)
        assertEquals("# Trip", api(body = "# Trip").exportMarkdown("c1"))
        assertEquals("markdown", seen.last().url.parameters["format"])
    }

    @Test fun chatDeepLinks() {
        assertEquals(BrainRoute.Chat("abc", "t9"), BrainRoute.parse("brain://chat/abc?task_id=t9"))
        assertEquals(BrainRoute.Chat("abc"), BrainRoute.parse("brain://chat?id=abc"))
    }

    @Test fun trashRoutes() = runTest {
        val page = api(body = """{"retention_days":30,"results":[{"id":"c/1","title":"Orto","deleted_at":1.0,"purge_after":2592001.0,"owner":"x"}]}""").trash()
        assertEquals("/v1/history/trash", seen.last().url.encodedPath)
        assertEquals(listOf("c/1"), page.results.map { it.id })
        assertEquals(2592001.0, page.results.single().purgeAfter)
        api(body = """{"id":"c/1","title":"Orto","channel":"app"}""").restoreFromTrash("c/1")
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("/v1/history/trash/c%2F1/restore", seen.last().url.encodedPath)
        api(body = """{"purged":"c/1"}""").purgeFromTrash("c/1")
        assertEquals(HttpMethod.Delete, seen.last().method)
        assertEquals("/v1/history/trash/c%2F1", seen.last().url.encodedPath)
        api(body = """{"purged":2}""").emptyTrash()
        assertEquals("/v1/history/trash", seen.last().url.encodedPath)
        assertEquals(HttpMethod.Delete, seen.last().method)
    }
}
