// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.net.BrainApiException
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class WikiApiTest {
    @Test fun readsTheContractAndSendsTheBearerToken() = runTest {
        val fake = FakeWiki()
        val api = fake.api("sbmcp_alice")
        assertTrue(api.status().enabled)
        val wikis = api.wikis()
        assertEquals("Server", wikis.single().title)
        assertTrue(wikis.single().writable)
        assertEquals(listOf(PAGE_ID), api.tree("personal:alice", "server").map { it.id })
        val page = api.page(PAGE_ID)!!
        assertEquals("Disk replacement", page.title)
        assertEquals(1, page.rev)
        assertEquals(listOf("HDD swap"), page.aliases)
        assertEquals("\"1\"", page.etag)
        assertTrue(page.body.startsWith("Swap the disk"))
        assertEquals(2, page.props.size)                         // arbitrary properties survive, unknown keys are ignored
        assertTrue(fake.seen.all { it.headers[HttpHeaders.Authorization] == "Bearer sbmcp_alice" })
        // the personal space and the wiki are path segments: slashes and colons are encoded
        assertTrue(fake.seen.any { it.url.encodedPath.startsWith("/v1/wiki/wikis/personal") && it.url.encodedPath.endsWith("alice/server/tree") })
    }

    @Test fun linksAndSearch() = runTest {
        val fake = FakeWiki()
        val api = fake.api()
        val out = api.outgoing(PAGE_ID)
        assertEquals(listOf(true, false), out.map { it.resolved })
        assertNull(out[1].id)
        assertEquals("Router", api.backlinks(PAGE_ID).single().title)
        val hits = api.search("disk tag:ops", project = "pr_X")
        assertEquals(PAGE_ID, hits.single().id)
        val q = fake.seen.last().url.parameters
        assertEquals("disk tag:ops", q["q"])
        assertEquals("pr_X", q["project"])
        assertEquals("30", q["limit"])
    }

    @Test fun anEtagThatStillMatchesIsA304() = runTest {
        val fake = FakeWiki()
        assertNull(fake.api().page(PAGE_ID, ifNoneMatch = "\"1\""))
        assertEquals("\"1\"", fake.seen.last().headers[HttpHeaders.IfNoneMatch])
        assertEquals("Disk replacement", fake.api().page(PAGE_ID, ifNoneMatch = "\"0\"")!!.title)
    }

    @Test fun aWriteCarriesIfMatchAndOnlyTheChangedFields() = runTest {
        val fake = FakeWiki { req ->
            if (req.method == HttpMethod.Put) respond(pageJson(rev = 2, body = "new"), HttpStatusCode.OK, JSON_HEADERS) else FakeWiki.run { happy(req) }
        }
        val saved = fake.api().update(PAGE_ID, PageWrite(title = "T", body = "new"), rev = 1)
        assertEquals(2, saved.rev)
        val put = fake.seen.last()
        assertEquals("\"1\"", put.headers[HttpHeaders.IfMatch])
        val sent = (put.body as io.ktor.http.content.TextContent).text
        assertEquals("""{"title":"T","body":"new"}""", sent)       // fields left out are left alone by the server
    }

    @Test fun aStaleWriteIs412WithTheServersPage() = runTest {
        val fake = FakeWiki { respond("""{"error":{"code":"wiki.stale","message":"the page changed; reload it"},"page":${pageJson(rev = 5, body = "theirs")}}""", HttpStatusCode.PreconditionFailed, JSON_HEADERS) }
        val e = assertFailsWith<WikiStaleException> { fake.api().update(PAGE_ID, PageWrite(body = "mine"), rev = 1) }
        assertEquals(412, e.status)
        assertEquals("wiki.stale", e.code)
        assertEquals(5, e.current?.rev)
        assertEquals("theirs", e.current?.body)
    }

    @Test fun errorsKeepTheServersCode() = runTest {
        val off = FakeWiki { respond("""{"error":{"code":"wiki.disabled","message":"the wiki is not enabled on this server"}}""", HttpStatusCode.NotFound, JSON_HEADERS) }
        val e = assertFailsWith<BrainApiException> { off.api().status() }
        assertEquals(WIKI_DISABLED, e.code)
        assertEquals(404, e.status)
        val missing = assertFailsWith<BrainApiException> { FakeWiki { respond("not json", HttpStatusCode.BadGateway) }.api().wikis() }
        assertEquals("http_502", missing.code)
        val net = FakeWiki().also { it.offline = true }
        assertTrue(assertFailsWith<BrainApiException> { net.api().wikis() }.isNetwork)
        val bad = assertFailsWith<BrainApiException> { FakeWiki { respond("[]", HttpStatusCode.OK, JSON_HEADERS) }.api().status() }
        assertEquals("decode", bad.code)
    }

    @Test fun deleteAnswers204() = runTest {
        val fake = FakeWiki { respond("", HttpStatusCode.NoContent) }
        fake.api().delete(PAGE_ID)
        assertEquals(HttpMethod.Delete, fake.seen.single().method)
    }
}
