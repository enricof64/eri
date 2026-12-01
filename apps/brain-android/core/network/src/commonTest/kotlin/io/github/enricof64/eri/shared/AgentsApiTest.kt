// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentKnowledge
import io.github.enricof64.eri.shared.history.InstructionsRequest
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.history.AgentWrite
import io.github.enricof64.eri.shared.net.AgentsApi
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
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AgentsApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        AgentsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun listDecodesAgentsWithDefaults() = runTest {
        val a = api(body = """{"results":[{"id":"a1","name":"Garden","tools":null,"starters":["When?"]},
            {"id":"a2","name":"Quiet","tools":[],"editable":false,"shared":true,"unknown_field":1}]}""")
        val list = a.list()
        assertEquals("/v1/agents", seen.single().url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen.single().headers[HttpHeaders.Authorization])
        assertNull(list[0].tools)
        assertEquals(listOf("When?"), list[0].starters)
        assertEquals(emptyList(), list[1].tools)
        assertFalse(list[1].editable)
    }

    @Test fun galleryCallsAndPerUserFields() = runTest {
        val a = api(body = """{"id":"a1","name":"Garden","hidden":true,"last_used_at":1700000000.5,
            "last_conversation_id":"c9","deletable":false}""")
        val got = a.setHidden("a1", true)
        assertTrue(got.hidden)
        assertEquals(1700000000.5, got.lastUsedAt)
        assertEquals("c9", got.lastConversationId)
        assertEquals(false, got.deletable)
        assertEquals(HttpMethod.Put, seen[0].method)
        assertEquals("/v1/agents/a1/prefs", seen[0].url.encodedPath)
        assertEquals("""{"hidden":true}""", bodies[0])
        a.markUsed("a1")
        assertEquals(HttpMethod.Post, seen[1].method)
        assertEquals("/v1/agents/a1/used", seen[1].url.encodedPath)
        a.duplicate("a1", "Copia di Garden")
        assertEquals("/v1/agents/a1/duplicate", seen[2].url.encodedPath)
        assertEquals("""{"name":"Copia di Garden"}""", bodies[2])
    }

    @Test fun createSendsExplicitNullsForAllToolsAndAutomaticModel() = runTest {
        val a = api(body = """{"id":"a1","name":"Garden"}""")
        a.create(AgentWrite(name = "Garden", tools = null, owner = "family",
            knowledge = listOf(AgentKnowledge(type = "nextcloud", path = "/Garden"))))
        assertEquals(HttpMethod.Post, seen.single().method)
        val o = Json.parseToJsonElement(bodies.single()).jsonObject
        assertEquals(JsonNull, o["tools"])
        assertEquals(JsonNull, o["model"])
        assertEquals("\"family\"", o["owner"].toString())
        assertTrue(o["knowledge"].toString().contains("/Garden"))
    }

    @Test fun updateNeverSendsOwnerAndKeepsAnEmptyToolList() = runTest {
        api(body = """{"id":"a1","name":"Garden"}""").update("a/1", AgentWrite(name = "G", tools = emptyList(), owner = "family"))
        assertEquals(HttpMethod.Patch, seen.single().method)
        assertEquals("/v1/agents/a%2F1", seen.single().url.encodedPath)
        val o = Json.parseToJsonElement(bodies.single()).jsonObject
        assertNull(o["owner"])
        assertEquals("[]", o["tools"].toString())
    }

    @Test fun peopleSendsSharedWithAndHouseholdButPrivateNeither() = runTest {
        val a = api(body = """{"id":"a1","name":"G"}""")
        a.create(AgentWrite(name = "G", visibility = "people", sharedWith = listOf("chiara"), shareHousehold = listOf("radarr")))
        a.create(AgentWrite(name = "G", visibility = "private", sharedWith = listOf("chiara"), shareHousehold = listOf("radarr")))
        val o = Json.parseToJsonElement(bodies[0]).jsonObject
        assertEquals("""["chiara"]""", o["shared_with"].toString())
        assertEquals("""["radarr"]""", o["share_household"].toString())
        val p = Json.parseToJsonElement(bodies[1]).jsonObject
        assertNull(p["shared_with"])
        assertNull(p["share_household"])
    }

    @Test fun sharePlanParsesAndSavedAgentCarriesPublish() = runTest {
        val a = api(body = """{"people":[{"id":"chiara","name":"Chiara","groups":["family"]}],"catalog":true,
            "plan":{"group":null,"not_members":["chiara"],"held":["jellyfin"],"servers":[{"slug":"jellyfin","state":"household_unmarked"}]}}""")
        val plan = a.sharePlan(null, listOf("chiara"))
        assertEquals("/v1/agents/share-plan", seen.single().url.encodedPath)
        assertEquals("""{"shared_with":["chiara"]}""", bodies.single())
        assertEquals("Chiara", plan.people.single().name)
        assertEquals("household_unmarked", plan.plan.servers.single().state)
        val kinds = plan.plan.issues().map { it.kind }
        assertEquals(listOf(io.github.enricof64.eri.shared.history.ShareIssueKind.HELD, io.github.enricof64.eri.shared.history.ShareIssueKind.NOT_MEMBERS), kinds)
        val saved = api(body = """{"id":"a1","name":"G","visibility":"people","shared_with":["chiara"],"publish":{"refused":["unraid"]}}""")
            .create(AgentWrite(name = "G"))
        assertEquals(listOf("chiara"), saved.sharedWith)
        assertEquals(listOf("unraid"), saved.publish?.refused)
    }

    @Test fun errorsCarryTheServerCode() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.UnprocessableEntity, """{"error":{"code":"agents.tool_unknown","message":"x"}}""").create(AgentWrite(name = "x"))
        }
        assertEquals("agents.tool_unknown", e.code)
    }

    // ── Agent Studio (SPEC §17.7) ───────────────────────────────────────────

    @Test fun catalogueToolsCarryTheirSource() {
        val c = BrainJson.decodeFromString(AgentCatalogue.serializer(), """{"tools":[
            {"name":"web_search","kind":"server","group":"builtin"},
            {"name":"oapi__chef__list_recipes","kind":"mcp","server":"ERI Chef","protocol":"openapi","group":"openapi:chef",
             "server_id":"s1","server_slug":"chef","tool":"list_recipes","risk":"read","needs_approval":false,"trusted":false},
            {"name":"device:*","kind":"device","group":"device"}],"models":[]}""")
        val t = c.tools[1]
        assertEquals("openapi:chef", t.group)
        assertEquals("chef", t.serverSlug)
        assertEquals("s1", t.serverId)
        assertEquals("list_recipes", t.tool)
        assertEquals("read", t.risk)
        assertNull(c.tools[0].serverSlug)
    }

    @Test fun catalogueModelsCarryTheRegistryLabel() {
        // B7: the editor's models are the composer's (model registry, use=chat)
        val c = BrainJson.decodeFromString(AgentCatalogue.serializer(), """{"tools":[],"models":[
            {"id":"m-default","label":"Automatico","default":true,"available":true,"kind":"fast"},
            {"id":"m-other","label":"Other model","provider":"litellm","vision":true,"kind":"other"},
            {"id":"m-legacy","kind":"reasoning"}]}""")
        assertEquals(listOf("fast", "other", "reasoning"), c.models.map { it.kind })
        assertEquals("Automatico", c.models[0].label)
        assertNull(c.models[2].label)
    }

    @Test fun templatesAndPresetsShelf() = runTest {
        val got = api(body = """{"templates":[{"id":"research","emoji":"🔎","name":"Ricercatore","instructions":"Sei {name}",
            "starters":["a"],"tools":["web_search"]}],"presets":[{"id":"eri-chef","name":"ERI Chef","tools":["oapi__chef__*"],
            "servers":["chef"],"missing_servers":["chef"],"installed_id":null}]}""").templates("it")
        assertEquals("/v1/agents/templates", seen.single().url.encodedPath)
        assertEquals("it", seen.single().url.parameters["lang"])
        assertEquals("Sei {name}", got.templates.single().instructions)
        assertEquals(listOf("chef"), got.presets.single().missingServers)
        assertNull(got.presets.single().installedId)
    }

    @Test fun installImportAndExport() = runTest {
        val a = api(status = HttpStatusCode.Created, body = """{"id":"a7","name":"ERI Chef"}""")
        a.installPreset("eri-chef")
        assertEquals(HttpMethod.Post, seen[0].method)
        assertEquals("/v1/agents/presets/eri-chef/install", seen[0].url.encodedPath)
        assertEquals("{}", bodies[0])
        a.installPreset("eri-chef", owner = "family")
        assertEquals("""{"owner":"family"}""", bodies[1])
        val preset = buildJsonObject { put("name", JsonPrimitive("Garden")); put("tools", JsonNull) }
        a.importPreset(preset)
        assertEquals("/v1/agents/import", seen[2].url.encodedPath)
        assertEquals("""{"preset":{"name":"Garden","tools":null}}""", bodies[2])
        // the caller's language (SPEC §17.8)
        a.installPreset("eri-chef", lang = "en")
        assertEquals("""{"lang":"en"}""", bodies[3])
        a.importPreset(preset, lang = "it")
        assertEquals("""{"preset":{"name":"Garden","tools":null},"lang":"it"}""", bodies[4])
        val exp = api(body = """{"name":"Garden","tools":null,"starters":[]}""").export("a/7")
        assertEquals("/v1/agents/a%2F7/export", seen.last().url.encodedPath)
        // tools: null (= all tools) survives the round trip
        assertEquals(JsonNull, exp["tools"])
    }

    @Test fun versionsAndRestore() = runTest {
        val a = api(body = """{"versions":[{"n":3,"created_at":1700000000.0,"created_by":"alice","note":"edit",
            "name":"Garden","snapshot":{"name":"Garden","tools":["web_search"],"instructions":"Be kind"}},{"n":1}]}""")
        val vs = a.versions("a1")
        assertEquals("/v1/agents/a1/versions", seen.single().url.encodedPath)
        assertEquals(listOf(3, 1), vs.map { it.n })
        assertEquals("Be kind", vs[0].snapshot.instructions)
        api(body = """{"id":"a1","name":"Garden"}""").restoreVersion("a1", 1)
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("/v1/agents/a1/versions/1/restore", seen.last().url.encodedPath)
    }

    @Test fun writerSendsOnlyTheFieldsGiven() = runTest {
        val text = api(body = """{"instructions":"You are Garden."}""")
            .writeInstructions(InstructionsRequest(name = "Garden", tools = listOf("web_search"), lang = "en"))
        assertEquals("You are Garden.", text)
        assertEquals("/v1/agents/instructions", seen.single().url.encodedPath)
        val o = Json.parseToJsonElement(bodies.single()).jsonObject
        assertEquals("\"Garden\"", o["name"].toString())
        assertEquals("\"en\"", o["lang"].toString())
        assertNull(o["instructions"])
        assertNull(o["starters"])
    }

    @Test fun installedTwiceIsAConflict() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Conflict, """{"error":{"code":"agents.preset_installed","message":"x"}}""").installPreset("eri-chef")
        }
        assertEquals("agents.preset_installed", e.code)
    }

    @Test fun rosterAndHomeCalls() = runTest {
        val r = api(body = """{"agents":[{"id":"a1","name":"Weekly","state":"waiting_for_you","pending":{"approvals":1,"proposals":0}}]}""").roster()
        assertEquals("/v1/agents/roster", seen.single().url.encodedPath)
        assertEquals(HttpMethod.Get, seen.single().method)
        assertEquals("waiting_for_you", r.agents.single().state)
        val h = api(body = """{"conversation_id":"c_9","pinned":true}""").openHome("a 1")
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("/v1/agents/a%201/home", seen.last().url.encodedPath)
        assertEquals("c_9", h.conversationId)
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.NotFound, """{"error":{"code":"agents.roster_off","message":"x"}}""").roster()
        }
        assertEquals("agents.roster_off", e.code)
    }

    @Test fun knowledgeLines() {
        assertEquals("nextcloud", AgentKnowledge.fromLine(" /Docs ")!!.type)
        assertEquals("d1", AgentKnowledge.fromLine("d1")!!.id)
        assertNull(AgentKnowledge.fromLine("  "))
    }
}
