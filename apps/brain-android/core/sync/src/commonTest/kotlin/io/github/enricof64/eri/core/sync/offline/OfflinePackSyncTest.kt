// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class OfflinePackSyncTest {
    private class Fake : PackSource {
        val asked = mutableListOf<String?>()
        var next: (String?) -> OfflinePack = { error("no answer") }
        override suspend fun fetch(since: String?): OfflinePack { asked += since; return next(since) }
    }

    private var clock = 1_000_000L
    private val store = InMemoryOfflinePackStore()
    private val fake = Fake()
    private fun sync(user: String? = "ada") = OfflinePackSync("p1", fake, store, { user }, { clock })
    private fun pack(cursor: String, inc: Boolean, user: String = "ada", tasks: List<String> = listOf("t"), recent: List<PackMemory> = emptyList(), version: Int = 1) =
        OfflinePack(version, cursor, cursor, user, inc, false, emptyMap(), null, emptyList(), PackMemories(emptyList(), recent), tasks.map { BrainTask(it, it) })

    @Test fun firstPullIsFullThenTheNextOneIsIncrementalWithTheStoredCursor() = runTest {
        val s = sync()
        fake.next = { pack("c1", false, recent = listOf(PackMemory("a", "x", updatedAt = "2026-01-01"))) }
        assertTrue((s.refresh() as PullResult.Updated).full)
        fake.next = { pack("c2", true, recent = listOf(PackMemory("b", "y", updatedAt = "2026-01-02"))) }
        clock += 60_000
        val r = s.refresh() as PullResult.Updated
        assertFalse(r.full)
        assertEquals(listOf(null, "c1"), fake.asked)
        assertEquals(listOf("b", "a"), r.stored.pack.memories.recent.map { it.id })
        assertEquals(clock, s.status.value.lastSyncAtMs)
    }

    @Test fun networkFailureKeepsTheStoredPackAndSaysOffline() = runTest {
        val s = sync()
        fake.next = { pack("c1", false) }
        s.refresh()
        fake.next = { throw BrainApiException(0, "network", "down") }
        val r = s.refresh()
        assertEquals(PullResult.Failed(PullFailure.OFFLINE), r)
        assertEquals("c1", store.load("p1")?.pack?.cursor)
        assertEquals(PullFailure.OFFLINE, s.status.value.lastFailure)
        assertFalse(s.status.value.syncing)
    }

    @Test fun anyOtherThrowableIsOffline() = runTest {
        fake.next = { throw IllegalStateException("socket") }
        assertEquals(PullResult.Failed(PullFailure.OFFLINE), sync().refresh())
    }

    @Test fun rejectedTokenAndMissingEndpointAreNamed() = runTest {
        fake.next = { throw BrainApiException(401, "invalid_token", "no") }
        assertEquals(PullResult.Failed(PullFailure.REJECTED), sync().refresh())
        fake.next = { throw BrainApiException(404, "http_404", "no") }
        assertEquals(PullResult.Failed(PullFailure.UNSUPPORTED), sync().refresh())
        fake.next = { throw BrainApiException(502, "http_502", "no") }
        assertEquals(PullResult.Failed(PullFailure.SERVER), sync().refresh())
    }

    @Test fun badCursorFallsBackToOneFullPull() = runTest {
        val s = sync()
        fake.next = { pack("c1", false) }
        s.refresh()
        fake.next = { since -> if (since != null) throw BrainApiException(422, "offline_pack.bad_cursor", "bad") else pack("c9", false, tasks = listOf("z")) }
        val r = s.refresh() as PullResult.Updated
        assertTrue(r.full)
        assertEquals(listOf(null, "c1", null), fake.asked)
        assertEquals(listOf("z"), r.stored.pack.tasks.map { it.id })
    }

    @Test fun aWeekOldFullPackForcesAFullPull() = runTest {
        val s = sync()
        fake.next = { pack("c1", false) }
        s.refresh()
        clock += PackMerge.FULL_EVERY_MS
        s.refresh()
        assertEquals(listOf<String?>(null, null), fake.asked)
    }

    @Test fun anotherPersonsPackIsNeverStored() = runTest {
        fake.next = { pack("c1", false, user = "bob") }
        assertEquals(PullResult.Failed(PullFailure.WRONG_USER), sync("ada").refresh())
        assertNull(store.load("p1"))
    }

    @Test fun aNewerPackVersionIsNotStored() = runTest {
        fake.next = { pack("c1", false, version = 2) }
        assertEquals(PullResult.Failed(PullFailure.UNSUPPORTED), sync().refresh())
        assertNull(store.load("p1"))
    }

    @Test fun wipeEmptiesTheStoreAndTheStatus() = runTest {
        val s = sync()
        fake.next = { pack("c1", false) }
        s.refresh()
        s.wipe()
        assertNull(store.load("p1"))
        assertEquals(PackStatus(), s.status.value)
    }

    @Test fun statusIsRestoredFromTheStoreAfterARestart() = runTest {
        fake.next = { pack("c1", false) }
        sync().refresh()
        val again = sync()
        assertNull(again.status.value.lastSyncAtMs)
        assertEquals(clock, again.stored()?.savedAtMs)
        assertEquals(clock, again.status.value.lastSyncAtMs)
    }

    @Test fun httpEndToEndSendsSinceAndDecodes() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val engine = MockEngine { req ->
            seen += req
            respond(
                """{"version":1,"generated_at":"g","cursor":"c-${seen.size}","user_id":"ada","incremental":${req.url.parameters["since"] != null},"tasks":[{"id":1,"title":"Water plants"}]}""",
                HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"),
            )
        }
        val s = OfflinePackSync("p1", BrainApi("https://assist.example", "sbmcp_x", brainHttpClient(engine)).asPackSource(), store, { "ada" }, { clock })
        s.refresh(); s.refresh()
        assertEquals("https://assist.example/v1/app/offline-pack", seen[0].url.toString())
        assertEquals("c-1", seen[1].url.parameters["since"])
        assertEquals("Water plants", store.load("p1")?.pack?.tasks?.single()?.title)
        assertIs<PullResult.Updated>(s.refresh())
    }
}
