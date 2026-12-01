// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpStatusCode
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class WikiRepositoryTest {
    private fun identity(fake: FakeWiki, project: String? = null) = object : WikiIdentity {
        override val profileId = "p-alice"
        override val projectId = project
        override suspend fun api() = fake.api()
    }

    private fun repo(fake: FakeWiki, kv: InMemoryKeyValueStorage = InMemoryKeyValueStorage(), project: String? = null) =
        WikiRepository(identity(fake, project), WikiCache(kv, "p-alice"))

    @Test fun anOpenedPageReadsOffline() = runTest {
        val fake = FakeWiki()
        val r = repo(fake)
        val online = r.page(PAGE_ID)
        assertFalse(online.offline)
        assertEquals(listOf("Router", "Nope"), online.value.outgoing.map { it.targetText })
        assertEquals(1, online.value.backlinks.size)
        fake.offline = true
        val off = r.page(PAGE_ID)
        assertTrue(off.offline)
        assertEquals("Disk replacement", off.value.page.title)
        assertEquals(1, off.value.backlinks.size)
        assertEquals(listOf(PAGE_ID), r.recent().map { it.id })
    }

    @Test fun aPageNeverOpenedOfflineIsAnError() = runTest {
        val fake = FakeWiki().also { it.offline = true }
        assertTrue(assertFailsWith<BrainApiException> { repo(fake).page(PAGE_ID) }.isNetwork)
    }

    @Test fun aPageThatIsNotSharedAnymoreLeavesTheCache() = runTest {
        var gone = false
        val fake = FakeWiki { req -> if (gone) respond("""{"error":{"code":"wiki.not_found","message":"page not found"}}""", HttpStatusCode.NotFound, JSON_HEADERS) else FakeWiki.run { happy(req) } }
        val r = repo(fake)
        r.page(PAGE_ID)
        gone = true
        assertFailsWith<BrainApiException> { r.page(PAGE_ID) }
        assertTrue(r.recent().isEmpty())
        assertNull(r.cache.page(PAGE_ID))
    }

    @Test fun anUnchangedPageKeepsItsCachedBody() = runTest {
        val fake = FakeWiki()
        val r = repo(fake)
        r.page(PAGE_ID)
        val again = r.page(PAGE_ID)                     // the second read sends the etag and gets a 304
        assertEquals("Disk replacement", again.value.page.title)
        assertTrue(again.value.page.body.startsWith("Swap"))
    }

    @Test fun wikisAndTreesFallBackToTheCacheWhenOffline() = runTest {
        val fake = FakeWiki()
        val r = repo(fake)
        val w = r.wikis().value.single()
        r.tree(w)
        fake.offline = true
        assertTrue(r.wikis().offline)
        assertEquals(1, r.tree(w).value.size)
    }

    @Test fun aProjectHostSeesOnlyItsWiki() = runTest {
        val fake = FakeWiki()
        assertTrue(repo(fake, project = "pr_01JABCDEFGHJKMNPQRSTVWXYZ0").wikis().value.isEmpty())
        assertEquals(1, repo(fake).wikis().value.size)
    }

    @Test fun offlineSearchLooksInTheSavedPages() = runTest {
        val fake = FakeWiki()
        val r = repo(fake)
        r.page(PAGE_ID)
        fake.offline = true
        val hits = r.search("router")
        assertTrue(hits.offline)
        assertEquals(PAGE_ID, hits.value.single().id)
        assertTrue(r.search("nothing like it").value.isEmpty())
        assertTrue(r.search("   ").value.isEmpty())
    }

    @Test fun theFlagIsRememberedSoTheSectionSurvivesOffline() = runTest {
        val kv = InMemoryKeyValueStorage()
        val fake = FakeWiki()
        assertEquals(WikiAvailability.Enabled, repo(fake, kv).availability())
        fake.offline = true
        assertEquals(WikiAvailability.Enabled, repo(fake, kv).availability())
        val off = FakeWiki { respond("""{"error":{"code":"wiki.disabled","message":"x"}}""", HttpStatusCode.NotFound, JSON_HEADERS) }
        assertEquals(WikiAvailability.Disabled, repo(off, kv).availability())
        off.offline = true
        assertEquals(WikiAvailability.Disabled, repo(off, kv).availability())           // still hidden offline
        assertEquals(WikiAvailability.Unknown, repo(FakeWiki().also { it.offline = true }).availability())
    }

    @Test fun savingRefreshesTheCache() = runTest {
        val fake = FakeWiki { req ->
            if (req.method.value == "PUT") respond(pageJson(rev = 2, body = "new text"), HttpStatusCode.OK, JSON_HEADERS) else FakeWiki.run { happy(req) }
        }
        val r = repo(fake)
        r.page(PAGE_ID)
        val saved = r.save(PAGE_ID, PageWrite(body = "new text"), rev = 1)
        assertEquals(2, saved.page.rev)
        assertEquals("new text", r.cache.page(PAGE_ID)!!.page.body)
    }

    @Test fun theCacheIsBoundedAndPerProfile() {
        val kv = InMemoryKeyValueStorage()
        val c = WikiCache(kv, "p-alice", maxPages = 2, maxBodyChars = 50)
        fun id(n: Int) = "01JABCDEFGHJKMNPQRSTVWXYZ$n"
        for (n in 1..3) assertTrue(c.putPage(CachedPage(WikiPage(id(n), title = "p$n"))))
        assertEquals(listOf(id(3), id(2)), c.recentIds())
        assertNull(c.page(id(1)))
        assertFalse(c.putPage(CachedPage(WikiPage(id(4), body = "x".repeat(51)))))
        assertFalse(c.putPage(CachedPage(WikiPage("../../x"))))
        assertNull(WikiCache(kv, "p-bob").page(id(3)))                  // another profile sees nothing
        kv.putString("wiki.p-alice.page.${id(3)}", "{broken")
        assertNull(c.page(id(3)))                                       // damage is an absent entry, not a crash
        c.clear()
        assertTrue(c.recentIds().isEmpty())
    }
}
