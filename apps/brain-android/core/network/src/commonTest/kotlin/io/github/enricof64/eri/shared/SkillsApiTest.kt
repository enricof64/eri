// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SkillsApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.skills.SkillEntry
import io.github.enricof64.eri.shared.skills.matches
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
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SkillsApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        SkillsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun listDecodesAndIgnoresUnknownFields() = runTest {
        val l = api(body = """{"skills":[{"id":"adhd-focus","name":"Modalità ADHD / focus","origin":"builtin",
            "enabled":true,"mode":"always","default_on":true,"in_prompt":"always","chars":900,"x":1},
            {"id":"cene-1a2b","name":"Cene","enabled":false,"in_prompt":null}],"can_manage":false,
            "limits":{"always":6000,"body":20000}}""").list()
        assertEquals("/v1/skills", seen[0].url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen[0].headers[HttpHeaders.Authorization])
        assertEquals(2, l.skills.size)
        assertTrue(l.skills[0].enabled && l.skills[0].defaultOn)
        assertEquals(SkillEntry.MODE_ALWAYS, l.skills[0].inPrompt)
        assertNull(l.skills[1].inPrompt)
        assertEquals(SkillEntry.MODE_ON_REQUEST, l.skills[1].mode)
    }

    @Test fun learnedProcedureDecodes() = runTest {
        // SPEC §159: a procedure ERI wrote, listed from tomorrow; unknown learned fields ignored
        val l = api(body = """{"skills":[{"id":"report-1a2b","name":"Monthly report","enabled":true,
            "in_prompt":"tomorrow","learned":{"why":"correction","new":true,"undo":true,"versions":1},
            "usage":{"uses":0},"stale":null},{"id":"x","name":"X"}]}""").list()
        assertEquals("correction", l.skills[0].learned?.why)
        assertTrue(l.skills[0].learned?.new == true)
        assertEquals("tomorrow", l.skills[0].inPrompt)
        assertNull(l.skills[1].learned)
    }

    @Test fun stateSendsOnlyWhatChanged() = runTest {
        api(body = """{"id":"adhd-focus","name":"A","enabled":false}""").setState("adhd-focus", enabled = false)
        assertEquals(HttpMethod.Put, seen[0].method)
        assertEquals("/v1/skills/adhd-focus/state", seen[0].url.encodedPath)
        assertEquals(setOf("enabled"), Json.parseToJsonElement(bodies[0]).jsonObject.keys)
    }

    @Test fun catalogModeCollectionAndBulk() = runTest {
        val l = api(body = """{"skills":[{"id":"brainstorming-1a2b","name":"brainstorming","enabled":true,
            "mode":"catalog","in_prompt":"catalog","collection":"github.com/obra/superpowers/skills"}]}""").list()
        assertEquals(SkillEntry.MODE_CATALOG, l.skills[0].mode)
        assertEquals("github.com/obra/superpowers/skills", l.skills[0].collection)
        api(body = """{"done":[],"skipped":[]}""").setCollection("github.com/acme/kit", enabled = false)
        assertEquals(HttpMethod.Post, seen[1].method)
        assertEquals("/v1/skills/bulk", seen[1].url.encodedPath)
        assertEquals("""{"collection":"github.com/acme/kit","enabled":false}""", bodies[1])
    }

    @Test fun searchFoldsAccentsAndMatchesEveryWord() {
        val s = SkillEntry(id = "diagram-design-1a2b", name = "Diagràm design", description = "Editorial SVG",
            collection = "github.com/acme/kit")
        assertTrue(s.matches("") && s.matches("diagram SVG") && s.matches("acme"))
        assertTrue(!s.matches("svg tarocchi"))
    }

    @Test fun resetAndErrors() = runTest {
        api(body = """{"id":"a","name":"A"}""").setState("a", reset = true)
        assertEquals("""{"reset":true}""", bodies[0])
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.UnprocessableEntity,
                """{"error":{"code":"skills.too_long_for_always","message":"too long"}}""")
                .setState("a", mode = SkillEntry.MODE_ALWAYS)
        }
        assertEquals("skills.too_long_for_always", e.code)
    }

    @Test fun catalogFiltersBySideAndInstallsInOneTap() = runTest {
        val c = api(body = """{"skills":[{"id":"adhd-focus","name":"ADHD","origin":"builtin","installed":true,
            "enabled":true,"mode":"always","target":"both"},{"id":null,"hub_id":"ponytail","name":"ponytail",
            "description":"Lazy senior dev","origin":"hub","installed":false,"target":"code","x":1}],
            "hub":{"configured":true,"name":"acme/hub","error":null,"count":30}}""").catalog("code", "it")
        assertEquals("/v1/skills/catalog", seen[0].url.encodedPath)
        assertEquals("code", seen[0].url.parameters["target"])
        assertEquals("it", seen[0].url.parameters["lang"])
        assertTrue(c.hub.configured && c.skills.size == 2)
        assertTrue(c.skills[0].activeFor("code") && c.skills[0].activeFor("chat"))
        assertTrue(!c.skills[1].activeFor("code"))
        assertEquals("hub:ponytail", c.skills[1].key)
        val it = api(body = """{"id":"ponytail-1a2b","hub_id":"ponytail","name":"ponytail","installed":true,
            "enabled":true,"target":"code"}""").install("ponytail", where = "code")
        assertEquals(HttpMethod.Post, seen[1].method)
        assertEquals("/v1/skills/catalog/install", seen[1].url.encodedPath)
        assertEquals("""{"hub_id":"ponytail","where":"code"}""", bodies[1])
        assertTrue(it.activeFor("code") && !it.activeFor("chat"))
    }

    @Test fun stateForOneSide() = runTest {
        api(body = """{"id":"p","name":"P","enabled":true,"target":"both"}""")
            .setState("p", enabled = true, where = SkillEntry.TARGET_CHAT)
        assertEquals("""{"enabled":true,"where":"chat"}""", bodies[0])
        val e = api(body = """{"id":"p","name":"P","enabled":true,"target":"both"}""")
            .setState("p", target = SkillEntry.TARGET_BOTH)
        assertEquals("""{"target":"both"}""", bodies[1])
        assertEquals(SkillEntry.TARGET_BOTH, e.target)
    }
}
