// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.LocationSharingUpdate
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.shared.model.TaskUpdate
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SectionsApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun engine(handler: suspend MockRequestHandleScope.(HttpRequestData) -> HttpResponseData) =
        MockEngine { req -> seen += req; handler(req) }

    private fun api(handler: suspend MockRequestHandleScope.(HttpRequestData) -> HttpResponseData) =
        SectionsApi("https://assist.example", "sbmcp_t", brainHttpClient(engine(handler)))

    @Test fun memoryListSendsFiltersAndParsesMetadata() = runTest {
        val a = api {
            respond("""{"user_id":"alice","results":[{"id":"m1","memory":"Pratica CrossFit",
                "metadata":{"category":"preference","tags":["distilled","nextcloud"],"title":"Interview%20MR.docx",
                "source":"nextcloud"}}]}""", headers = json)
        }
        val res = a.memories(MemoryQuery(text = " crossfit ", category = "preference", tag = "nextcloud", userId = "family", limit = 10))
        val url = seen.single().url
        assertEquals("/v1/app/memory-list", url.encodedPath)
        assertEquals("crossfit", url.parameters["q"])
        assertEquals("preference", url.parameters["category"])
        assertEquals("nextcloud", url.parameters["tag"])
        assertEquals("family", url.parameters["user_id"])
        val m = res.single()
        assertEquals("preference", m.category)
        assertEquals(listOf("distilled", "nextcloud"), m.tags)
        assertEquals("Interview MR.docx", m.sourceTitle)
    }

    @Test fun updateAndDeleteMemoryUseRightVerbsAndEncodeId() = runTest {
        val a = api { respond("""{"status":"ok"}""", headers = json) }
        a.updateMemory("a/b", "nuovo")
        a.deleteMemory("m1")
        assertEquals(HttpMethod.Patch, seen[0].method)
        assertEquals("/v1/app/memories/a%2Fb", seen[0].url.encodedPath)
        assertEquals("""{"text":"nuovo"}""", seen[0].body.toByteArray().decodeToString())
        assertEquals(HttpMethod.Delete, seen[1].method)
        assertEquals("Bearer sbmcp_t", seen[1].headers[HttpHeaders.Authorization])
    }

    @Test fun memoryReviewActionsHitTheSameApiAsTheWeb() = runTest {
        // SPEC §166
        val a = api { respond("""{"status":"ok","results":[],"counts":{"conflicts":1}}""", headers = json) }
        a.updateMemory("m1", "corretto", confirm = true)
        a.confirmMemory("m1")
        a.useDocument("m1", "d1")
        val r = a.memoryReview("family")
        a.memoryAbout(" cauzione ", "alice")
        assertEquals("""{"text":"corretto","confirm":true}""", seen[0].body.toByteArray().decodeToString())
        assertEquals(HttpMethod.Post, seen[1].method)
        assertEquals("/v1/app/memories/m1/confirm", seen[1].url.encodedPath)
        assertEquals("/v1/app/memories/m1/use-document", seen[2].url.encodedPath)
        assertEquals("""{"doc_id":"d1"}""", seen[2].body.toByteArray().decodeToString())
        assertEquals("/v1/app/memory-review", seen[3].url.encodedPath)
        assertEquals("family", seen[3].url.parameters["user_id"])
        assertEquals(1, r.counts["conflicts"])
        assertEquals("/v1/app/memory-about", seen[4].url.encodedPath)
        assertEquals("cauzione", seen[4].url.parameters["q"])
    }

    @Test fun locationSharingGetAndPartialPut() = runTest {
        val a = api {
            respond("""{"user_id":"bob","share_with":["family"],"notify_on_lookup":false,"explicit":true,
                "dawarich_connected":false,"recent_lookups":[{"ts":1.0,"requester":"alice",
                "requester_name":"Alice","outcome":"shown","channel":"app"}],"targets":["family"]}""", headers = json)
        }
        val s = a.locationSharing()
        assertTrue(s.sharesWithFamily); assertEquals(false, s.notifyOnLookup); assertEquals(false, s.dawarichConnected)
        assertEquals("Alice", s.recentLookups.single().requesterName)
        a.setLocationSharing(LocationSharingUpdate(shareWith = emptyList()))
        assertEquals(HttpMethod.Get, seen[0].method)
        assertEquals("/v1/app/location/sharing", seen[1].url.encodedPath)
        assertEquals(HttpMethod.Put, seen[1].method)
        // solo il campo cambiato: notify_on_lookup (null) non deve partire
        assertEquals("""{"share_with":[]}""", seen[1].body.toByteArray().decodeToString())
    }

    @Test fun anExplicitSpaceGoesOnlyOnThePerSpacePaths() = runTest {
        // SPEC §131: no remembered space; the Work shell's memory/journal view names its own
        val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
        val http = brainHttpClient(engine { respond("""{"results":[]}""", headers = json) })
        val inSpace = SectionsApi("https://assist.example", "sbmcp_t", http, space = work)
        inSpace.memories(MemoryQuery())
        assertEquals(work, seen.last().headers["X-Brain-Space"])
        inSpace.journal(limit = 5)
        assertEquals(work, seen.last().headers["X-Brain-Space"])
        runCatching { inSpace.contacts("", limit = 5) }
        assertNull(seen.last().headers["X-Brain-Space"])                 // personal data: never
        SectionsApi("https://assist.example", "sbmcp_t", http).memories(MemoryQuery())
        assertNull(seen.last().headers["X-Brain-Space"])                 // no space named: personal
    }

    @Test fun journalAudioIsMultipartWithFile() = runTest {
        val a = api { respond("""{"date":"2026-10-06","transcript":"ciao","facts_stored":1,"analysis":{"mood":"sereno"}}""", headers = json) }
        val r = a.addJournalAudio(byteArrayOf(1, 2, 3), "diario.m4a", "audio/mp4", date = "2026-10-06")
        assertEquals("ciao", r.transcript); assertEquals("sereno", r.analysis?.mood); assertEquals(1, r.factsStored)
        val req = seen.single()
        assertEquals("/v1/app/journal/audio", req.url.encodedPath)
        assertTrue(req.body.contentType.toString().startsWith("multipart/form-data"))
        val body = req.body.toByteArray().decodeToString()
        assertTrue(body.lines().any { it.startsWith("Content-Disposition") && "filename" in it && "diario.m4a" in it }, body.take(400))
        assertTrue(Regex("name=\"?date\"?").containsMatchIn(body) && "2026-10-06" in body, body.take(600))
    }

    @Test fun fileSearchAndDoc() = runTest {
        val a = api { req ->
            if (req.url.encodedPath.endsWith("/search")) respond(
                """{"query":"mutuo","users":["alice","family"],"results":[{"doc_id":"paperless:41","title":"",
                "source":"paperless","snippet":"rata","link":"https://p/documents/41/details"}]}""", headers = json)
            else respond("""{"doc_id":"paperless:41","title":"Contratto","chunks":2,"text":"uno\n\ndue","truncated":true}""", headers = json)
        }
        val s = a.searchFiles("mutuo", source = "paperless")
        assertEquals("paperless", seen[0].url.parameters["source"])
        assertEquals("paperless:41", s.results.single().displayTitle)
        val d = a.file("paperless:41")
        assertEquals("paperless:41", seen[1].url.parameters["doc_id"])
        assertTrue(d.truncated); assertNull(d.link)
    }

    @Test fun photoThumbReturnsBytes() = runTest {
        val png = byteArrayOf(-119, 80, 78, 71)
        val a = api { respond(png, headers = headersOf(HttpHeaders.ContentType, "image/webp")) }
        assertContentEquals(png, a.photoThumb("0f0e5c3e-1111-2222-3333-444455556666", preview = true))
        assertEquals("preview", seen.single().url.parameters["size"])
    }

    @Test fun graphEntityParses() = runTest {
        val a = api {
            respond("""{"entity":{"name":"Bob","type":"Person","mentions":277,"degree":132},
                "related":[{"name":"Alice","type":"Person","relation":"partner of","weight":64.0,"outgoing":false}],
                "documents":[{"name":"Manuale","type":"Document","doc_id":"d1"}],
                "memories":[{"id":"m1","text":"Bob vive a Springfield","score":0.4}]}""", headers = json)
        }
        val e = a.graphEntity("Bob")
        assertEquals("partner of", e.related.single().relation)
        assertEquals(false, e.related.single().outgoing)
        assertEquals("d1", e.documents.single().docId)
        assertEquals("Bob", seen.single().url.parameters["name"])
    }

    @Test fun taskUpdatePostsAndErrorsAreMapped() = runTest {
        val a = api { req ->
            if (req.url.encodedPath.endsWith("/projects"))
                respond("""{"error":{"code":"scope.denied","message":"no"}}""", HttpStatusCode.Forbidden, json)
            else respond("""{"id":7,"done":true}""", headers = json)
        }
        a.updateTask("7", TaskUpdate(done = true))
        assertEquals(HttpMethod.Post, seen[0].method)
        assertEquals("""{"done":true}""", seen[0].body.toByteArray().decodeToString())
        val e = assertFailsWith<BrainApiException> { a.taskProjects() }
        assertEquals("scope.denied", e.code); assertTrue(e.isAuth)
    }

    @Test fun repositoryUsesActiveProfileAndCachesThumbs() = runTest {
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        val p = Profile(id = "p1", name = "Alice", serverUrl = "https://s.example", userId = "alice",
            scope = listOf("alice", "family"))
        store.save(p, "sbmcp_x"); store.setActive("p1")
        val repo = SectionsRepository(store, brainHttpClient(engine { respond(byteArrayOf(9), headers = headersOf()) }))
        assertEquals(listOf("alice", "family"), repo.scopeUsers())
        repo.thumbnail("id-1"); repo.thumbnail("id-1")
        assertEquals(1, seen.size)
        assertEquals("https://s.example/v1/app/photos/thumb/id-1?size=thumbnail", seen.single().url.toString())
        assertEquals("Bearer sbmcp_x", seen.single().headers[HttpHeaders.Authorization])
    }

    @Test fun repositoryWithoutProfileFails() = runTest {
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        val repo = SectionsRepository(store, brainHttpClient(engine { respond("") }))
        val e = assertFailsWith<BrainApiException> { repo.api() }
        assertEquals("no_profile", e.code)
    }
}
