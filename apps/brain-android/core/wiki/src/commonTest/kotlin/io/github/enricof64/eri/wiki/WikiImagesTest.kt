// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The pictures of a page (SPEC §806): the authenticated asset route, the cache, and the page-relative path rule. */
class WikiImagesTest {
    private val png = byteArrayOf(1, 2, 3, 4)

    private fun imageServer(count: IntArray? = null) = FakeWiki { req ->
        val p = req.url.encodedPath
        when {
            p.startsWith("/v1/wiki/wikis/") && "/assets/" in p && p.endsWith("ok.png") -> { count?.let { it[0]++ }; respond(png, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "image/png")) }
            else -> respond("""{"error":{"code":"wiki.not_found","message":"not found"}}""", HttpStatusCode.NotFound, JSON_HEADERS)
        }
    }

    private fun repo(fake: FakeWiki, profile: String = "p-img") = WikiRepository(object : WikiIdentity {
        override val profileId = profile
        override suspend fun api() = fake.api()
    }, WikiCache(InMemoryKeyValueStorage(), profile))

    @AfterTest fun clean() = runTest { WikiAssets.reset() }

    @Test fun theApiFetchesTheBytesWithTheTokenAndEncodesEachSegment() = runTest {
        val fake = imageServer()
        val bytes = fake.api("sbmcp_alice").asset("shared:family", "manual", "siyuan/a b/ok.png")
        assertContentEquals(png, bytes)
        val req = fake.seen.single()
        assertEquals("Bearer sbmcp_alice", req.headers[HttpHeaders.Authorization])
        assertTrue(req.url.encodedPath.endsWith("/manual/assets/siyuan/a%20b/ok.png"), req.url.encodedPath)
    }

    @Test fun aMissingImageIsAnErrorFromTheApiAndNullFromTheRepository() = runTest {
        val fake = imageServer()
        assertFailsWith<BrainApiException> { fake.api().asset("personal:alice", "w", "nope.png") }
        assertNull(repo(fake).asset("personal:alice", "w", "nope.png"))
    }

    @Test fun theCacheKeepsAPictureForTheSession() = runTest {
        val count = intArrayOf(0)
        val r = repo(imageServer(count))
        assertNotNull(r.asset("personal:alice", "w", "ok.png"))
        assertNotNull(r.asset("personal:alice", "w", "ok.png"))
        assertEquals(1, count[0])
        // another wiki, or another profile, is another picture
        r.asset("personal:alice", "other", "ok.png")
        assertEquals(2, count[0])
        repo(imageServer(count), profile = "p-other").asset("personal:alice", "w", "ok.png")
        assertEquals(3, count[0])
    }

    @Test fun theCacheIsBoundedByBytesAndDropsTheOldestFirst() = runTest {
        val chunk = ByteArray(10 * 1024 * 1024)
        for (i in 0 until 4) WikiAssets.fetch("k$i") { chunk }
        assertTrue(WikiAssets.held() <= WikiAssets.MAX_BYTES, "held ${WikiAssets.held()}")
        assertEquals(2, WikiAssets.size())
        var loads = 0
        WikiAssets.fetch("k0") { loads++; chunk }
        assertEquals(1, loads)                                   // the oldest was evicted
        WikiAssets.fetch("k3") { loads++; chunk }
        assertEquals(1, loads)                                   // the newest was kept
        // one huge file is shown but not kept
        WikiAssets.reset()
        WikiAssets.fetch("huge") { ByteArray(20 * 1024 * 1024) }
        assertEquals(0, WikiAssets.size())
    }

    @Test fun aLongPageNeverAsksForMoreThanTheLimitAtOnce() = runTest {
        var now = 0
        var peak = 0
        val gateOpen = kotlinx.coroutines.CompletableDeferred<Unit>()
        val jobs = (1..10).map { i ->
            async {
                WikiAssets.fetch("p$i") {
                    now++; peak = maxOf(peak, now)
                    kotlinx.coroutines.yield()
                    if (i == 1) gateOpen.await()
                    now--
                    png
                }
            }
        }
        kotlinx.coroutines.yield()
        gateOpen.complete(Unit)
        jobs.awaitAll()
        assertTrue(peak <= WikiAssets.PARALLEL, "peak $peak")
    }

    @Test fun theControllerResolvesThePageRelativePathBeforeFetching() = runTest {
        val count = intArrayOf(0)
        val fake = imageServer(count)
        val c = WikiController(repo(fake, "p-ctl"), backgroundScope)
        val page = WikiPage(id = PAGE_ID, space = "personal:alice", wiki = "w", path = "chap/sec/_index.md")
        assertNotNull(c.image(page, "../../_assets/ok.png"))
        assertEquals(1, count[0])
        assertNull(c.image(page, "https://example.invalid/ok.png"))      // not this wiki's asset: nothing is fetched
        assertNull(c.image(page, "../../../x/ok.png"))
        assertEquals(1, count[0])
        assertEquals(1, fake.seen.size)
    }

    private fun uploadServer(status: HttpStatusCode = HttpStatusCode.Created) = FakeWiki { req ->
        val p = req.url.encodedPath
        when {
            req.method.value == "POST" && p.endsWith("/assets") && status == HttpStatusCode.Created ->
                respond("""{"path":"uploads/2026-12/shot-0123456789.png","type":"image/png","size":4,"name":"shot.png"}""", status, JSON_HEADERS)
            req.method.value == "POST" && p.endsWith("/assets") ->
                respond("""{"error":{"code":"wiki.bad_asset","message":"only png"}}""", status, JSON_HEADERS)
            else -> FakeWiki.run { happy(req) }
        }
    }

    @Test fun uploadSendsTheBytesWithTheTypeAndTheNameAsAParameter() = runTest {
        val fake = uploadServer()
        val up = fake.api("sbmcp_alice").uploadAsset("personal:alice", "server", png, "My shot.png", "image/png")
        assertEquals("uploads/2026-12/shot-0123456789.png", up.path)
        val req = fake.seen.single()
        assertEquals("POST", req.method.value)
        assertEquals("Bearer sbmcp_alice", req.headers[HttpHeaders.Authorization])
        assertEquals("My shot.png", req.url.parameters["filename"])
        assertEquals("image/png", req.body.contentType?.toString())
        assertTrue(req.url.encodedPath.endsWith("/wikis/personal%3Aalice/server/assets") || req.url.encodedPath.endsWith("/wikis/personal:alice/server/assets"), req.url.encodedPath)
    }

    @Test fun addImageGivesTheControllerTheAddressForThePageAndCachesThePicture() = runTest {
        val fake = uploadServer()
        val c = WikiController(repo(fake, "p-up"), backgroundScope, searchDelayMs = 10)
        c.start(); c.state.first { it.wikis.isNotEmpty() && !it.loading }
        c.openPage(PAGE_ID); c.state.first { it.page != null && !it.loading }
        val done = kotlinx.coroutines.CompletableDeferred<String?>()
        c.addImage(WikiPicked(png, "image/png", "shot.png")) { done.complete(it) }
        val got = done.await()
        assertEquals("_assets/uploads/2026-12/shot-0123456789.png", got)        // the page sits at the wiki's top: no ../
        // the picture is already in the cache: showing it costs no request
        val before = fake.seen.size
        assertNotNull(repo(fake, "p-up").asset("personal:alice", "server", "uploads/2026-12/shot-0123456789.png"))
        assertEquals(before, fake.seen.size)
    }

    @Test fun aRefusedPictureShowsTheErrorAndWritesNothing() = runTest {
        val fake = uploadServer(HttpStatusCode.UnsupportedMediaType)
        val c = WikiController(repo(fake, "p-up2"), backgroundScope, searchDelayMs = 10)
        c.start(); c.state.first { it.wikis.isNotEmpty() && !it.loading }
        c.openPage(PAGE_ID); c.state.first { it.page != null && !it.loading }
        val done = kotlinx.coroutines.CompletableDeferred<String?>()
        c.addImage(WikiPicked(png, "image/png", "x.png")) { done.complete(it) }
        assertNull(done.await())
        assertEquals(WikiLogic.WikiError.BadAsset, c.state.value.error?.kind)
        // nothing is open: nothing to upload to
        val idle = WikiController(repo(fake, "p-up3"), backgroundScope)
        var none: String? = "unset"
        idle.addImage(WikiPicked(png, "image/png")) { none = it }
        assertNull(none)
    }
}
