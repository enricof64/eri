// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceList
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.headersOf
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.withContext
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * The real app's list and conversation sources are Android's `ApiHistorySource` (SPEC 710 B1): the server's own paging, the pinned rows
 * read on their own, the category counts, and the work space of a chat entered around an edit of it. Invented data only.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class ApiHistorySourceHostTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    private class Server(val work: String, val spaces: SpaceStore?) {
        // the mock engine answers on its own threads: immutable snapshots in flows, no shared mutable collection
        private val log = kotlinx.coroutines.flow.MutableStateFlow(emptyList<Pair<String, String?>>())
        fun record(line: String, space: String?) = log.update { it + (line to space) }
        val requests: List<String> get() = log.value.map { it.first }
        /** The work space that was entered at the moment each request arrived. */
        fun spaceAt(line: String): String? = log.value.first { it.first == line }.second
    }

    private suspend fun repo(withSpaces: Boolean, server: (Server) -> Unit = {}): Pair<BrainRepository, Server> {
        val kv = InMemoryKeyValueStorage()
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        profiles.save(Profile("p1", "Alice", serverUrl = "https://assist.example.com"), "sbmcp_alice")
        profiles.setActive("p1")
        val store = if (withSpaces) SpaceStore(kv, profiles).also { s ->
            s.update("p1", SpaceList(listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro")), "personal:alice", enabled = true))
        } else null
        val srv = Server(work, store)
        server(srv)
        val engine = MockEngine { req ->
            val line = "${req.method.value} ${req.url.encodedPath}?${req.url.encodedQuery}"
            srv.record(line, store?.activeWork("p1")?.id)
            val q = req.url.parameters
            val body = when {
                req.url.encodedPath.endsWith("/app/spaces") ->
                    """{"spaces":[{"id":"personal:alice","kind":"personal","name":"Personale"},{"id":"$work","kind":"work","name":"Lavoro"}],"default_space":"personal:alice","enabled":true}"""
                req.url.encodedPath.endsWith("/categories") -> """{"counts":{"chat":3,"code":1}}"""
                req.url.encodedPath.endsWith("/projects") -> """{"results":[{"id":"pr1","name":"Trips"}]}"""
                req.url.encodedPath.endsWith("/turn") -> """{"conversation_id":"c2","status":"none"}"""
                req.method == HttpMethod.Patch -> """{"id":"w1","title":"Work chat","space_id":"$work"}"""
                req.url.encodedPath.endsWith("/conversations") && q["pinned"] == "true" ->
                    """{"results":[{"id":"c1","title":"Pinned one","pinned":true,"updated_at":100.0}]}"""
                req.url.encodedPath.endsWith("/conversations") && q["before"] == "50.0" ->
                    """{"results":[{"id":"c9","title":"Older","updated_at":10.0}]}"""
                req.url.encodedPath.endsWith("/conversations") ->
                    """{"results":[{"id":"c2","title":"Recent","updated_at":90.0},{"id":"w1","title":"Work chat","space_id":"$work","updated_at":80.0}],"next_before":50.0}"""
                else -> "{}"
            }
            respond(body, headers = json)
        }
        return BrainRepository(profiles, brainHttpClient(engine), store) to srv
    }

    /** The mock engine answers on its own threads: let the test scheduler and the real clock run until [done]. */
    private suspend fun TestScope.settle(done: () -> Boolean) {
        repeat(200) {
            advanceUntilIdle()
            if (done()) return
            withContext(Dispatchers.Default) { delay(25) }
        }
    }

    private fun TestScope.host(backend: ChatBackend) = ChatHost(
        backend = backend, scope = scope, hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost",
    )

    @Test fun theListIsPagedByTheServerAndThePinnedRowsAreReadOnTheirOwn() = runTest {
        val (r, srv) = repo(withSpaces = false)
        val c = host(RepositoryChatBackend(r, filters = true))
        c.refreshList(); settle { c.state.value.list.loaded && c.history.state.value.counts != null }
        val list = c.state.value.list
        assertEquals(listOf("c1", "c2", "w1"), list.items.map { it.id }, "the pinned row first, then the page; error=${list.error} reqs=${srv.requests}")
        assertTrue(srv.requests.any { it.contains("pinned=true") }, "the pinned rows are a server-side filter, not cut from a page")
        assertEquals(2, srv.requests.count { it.startsWith("GET /v1/history/conversations?") }, "the pinned rows and the page, nothing else: ${srv.requests}")
        assertTrue(srv.requests.any { it.contains("/v1/history/categories") }, "the category counts are read")
        assertEquals(50.0, c.history.state.value.nextBefore, "the server's cursor is kept")
        c.history.loadMore(); settle { c.state.value.list.items.size == 4 }
        assertTrue(srv.requests.any { it.contains("before=50.0") }, "the next page asks with the cursor")
        assertEquals(listOf("c1", "c2", "w1", "c9"), c.state.value.list.items.map { it.id })
    }

    @Test fun anEditOfAWorkChatEntersItsSpaceAndLeavesItAfter() = runTest {
        val (r, srv) = repo(withSpaces = true)
        val c = host(RepositoryChatBackend(r, filters = true))
        c.refreshList(); settle { c.state.value.list.items.size == 3 }
        // the cross-space list is asked for while the person's own space is the active one
        assertTrue(srv.requests.any { it.startsWith("GET /v1/history/spaces/conversations") }, "a work space exists: the list of every space: ${srv.requests}")
        val cv = c.state.value.list.items.first { it.id == "w1" }
        // The PATCH is recorded when it ARRIVES; the space is put back only after its response is read (inSpaceOf's finally), on the
        // engine's threads. Waiting for the request alone raced that: wait for the outcome. The space was entered before the request
        // went out, so "PATCH seen and own space active" can only be true after the restore.
        c.archive(cv); settle { srv.requests.any { it.startsWith("PATCH") } && r.spaces?.activeWork("p1") == null }
        val patch = srv.requests.firstOrNull { it.startsWith("PATCH") } ?: error("no PATCH: ${srv.requests} err=${c.state.value.list.actionError}")
        assertEquals(work, srv.spaceAt(patch), "the edit of a work chat goes out in that chat's space")
        assertEquals(null, r.spaces?.activeWork("p1")?.id, "the person's own space again afterwards")
    }
}
