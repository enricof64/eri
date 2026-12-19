// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpStatusCode
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The mock engine answers on its own dispatcher, so these tests WAIT for the state they expect (`until`) instead of
 * draining the test scheduler: the controller's job is not finished when the scheduler is idle.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class WikiControllerTest {
    private suspend fun WikiController.until(cond: (WikiState) -> Boolean): WikiState = state.first(cond)

    /** Waits for a condition that is NOT a state change (e.g. a request seen by the fake): StateFlow does not re-emit an equal state, so `until` would hang. */
    private suspend fun waitFor(cond: () -> Boolean) = withContext(Dispatchers.Default) { withTimeout(10_000) { while (!cond()) delay(5) } }

    private fun controller(fake: FakeWiki, scope: TestScope, project: String? = null): WikiController {
        val id = object : WikiIdentity {
            override val profileId = "p-alice"
            override val projectId = project
            override suspend fun api() = fake.api()
        }
        return WikiController(WikiRepository(id, WikiCache(InMemoryKeyValueStorage(), "p-alice")), scope.backgroundScope, searchDelayMs = 10)
            .also { it.onlyWiki = project != null }
    }

    @Test fun homeThenWikiThenPageThenBack() = runTest {
        val c = controller(FakeWiki(), this)
        c.start(); c.until { it.wikis.isNotEmpty() && !it.loading }
        c.openWiki(c.state.value.wikis.single()); c.until { it.tree.isNotEmpty() }
        assertEquals(WikiState.Route.Wiki, c.state.value.route)
        assertEquals(1, c.state.value.tree.size)
        c.openPage(PAGE_ID); c.until { it.route == WikiState.Route.Page && it.page != null && !it.loading }
        val s = c.state.value
        assertEquals(WikiState.Route.Page, s.route)
        assertTrue(s.readable.contains("[Router](${WikiLogic.LINK_OPEN}$OTHER_ID)"))
        assertTrue(c.back()); assertEquals(WikiState.Route.Wiki, c.state.value.route)
        assertTrue(c.back()); assertEquals(WikiState.Route.Home, c.state.value.route)
        assertFalse(c.back())
    }

    @Test fun aTapOnAnUnresolvedLinkOffersToCreateIt() = runTest {
        val c = controller(FakeWiki(), this)
        c.start(); c.until { it.wikis.isNotEmpty() && !it.loading }
        assertTrue(c.openHref(WikiLogic.LINK_NEW + "New%20page")); assertEquals("New page", c.state.value.createTitle)
        assertFalse(c.openHref("https://example.com/"))
        c.openWiki(c.state.value.wikis.single())
        c.startCreate("New page")
        val e = assertNotNull(c.state.value.edit)
        assertNull(e.id); assertEquals("New page", e.title); assertEquals("server", e.wiki)
    }

    @Test fun aDeepLinkFindsItsWikiAndOpensTheTree() = runTest {
        val c = controller(FakeWiki(), this)
        c.openPage(PAGE_ID); c.until { it.tree.isNotEmpty() && it.wiki != null && !it.loading }
        assertEquals("Server", c.state.value.wiki?.title)
        assertEquals(1, c.state.value.tree.size)
        c.openPage("not-an-id")                               // an invalid id is ignored
        assertEquals(WikiState.Route.Page, c.state.value.route)
    }

    @Test fun searchIsDebouncedAndShowsHits() = runTest {
        val fake = FakeWiki()
        val c = controller(fake, this)
        c.start(); c.until { it.wikis.isNotEmpty() && !it.loading }
        c.onQuery("d"); c.onQuery("di"); c.onQuery("disk"); c.until { it.hits != null }
        assertEquals(WikiState.Route.Search, c.state.value.route)
        assertEquals(listOf(PAGE_ID), c.state.value.hits?.map { it.id })
        assertEquals(1, fake.seen.count { it.url.encodedPath == "/v1/wiki/search" })
        c.onQuery(""); assertEquals(WikiState.Route.Home, c.state.value.route)
    }

    @Test fun savingTakesTheNewRevAndShowsThePage() = runTest {
        val fake = FakeWiki { req ->
            if (req.method.value == "PUT") respond(pageJson(rev = 2, title = "Disk swap", body = "edited"), HttpStatusCode.OK, JSON_HEADERS) else FakeWiki.run { happy(req) }
        }
        val c = controller(fake, this)
        c.openPage(PAGE_ID); c.until { it.page != null && !it.loading }
        c.startEdit()
        assertEquals(1, c.state.value.edit?.baseRev)
        c.editTitle("Disk swap"); c.editBody("edited"); c.save(); c.until { it.edit == null && it.savedNotice }
        val s = c.state.value
        assertNull(s.edit); assertEquals(WikiState.Route.Page, s.route)
        assertEquals(2, s.page?.page?.rev); assertTrue(s.savedNotice)
    }

    @Test fun autosaveKeepsTheEditorOpenAndMovesTheBase() = runTest {
        val fake = FakeWiki { req ->
            if (req.method.value == "PUT") respond(pageJson(rev = 2, title = "Disk replacement", body = "typed"), HttpStatusCode.OK, JSON_HEADERS) else FakeWiki.run { happy(req) }
        }
        val c = controller(fake, this)
        c.openPage(PAGE_ID); c.until { it.page != null && !it.loading }
        c.startEdit()
        c.editBody("typed")
        assertTrue(c.state.value.edit?.dirty == true)
        c.until { it.edit?.autosaved == true }
        val s = c.state.value
        assertEquals(WikiState.Route.Edit, s.route)
        assertEquals(2, s.edit?.baseRev); assertFalse(s.edit?.dirty == true)
        // back to Read with nothing pending: the page, no second save
        c.finishEdit()
        assertEquals(WikiState.Route.Page, c.state.value.route)
        assertEquals(1, fake.seen.count { it.method.value == "PUT" })
    }

    @Test fun aStaleSaveKeepsTheTextAndOffersTheChoice() = runTest {
        val fake = FakeWiki { req ->
            if (req.method.value == "PUT")
                respond("""{"error":{"code":"wiki.stale","message":"x"},"page":${pageJson(rev = 5, body = "theirs")}}""", HttpStatusCode.PreconditionFailed, JSON_HEADERS)
            else FakeWiki.run { happy(req) }
        }
        val c = controller(fake, this)
        c.openPage(PAGE_ID); c.until { it.page != null && !it.loading }
        c.startEdit(); c.editBody("mine"); c.save(); c.until { it.edit?.stale != null }
        val e = assertNotNull(c.state.value.edit)
        assertEquals("mine", e.body)                                              // the person's text is never lost
        assertEquals(5, e.stale?.rev); assertFalse(e.saving)
        assertEquals(WikiLogic.WikiError.Stale, c.state.value.error?.kind)
        c.keepMineOverServer()
        assertEquals(5, c.state.value.edit?.baseRev); assertNull(c.state.value.edit?.stale)
        c.useServerVersion(); c.until { it.route == WikiState.Route.Page && !it.loading }
        assertNull(c.state.value.edit); assertEquals(WikiState.Route.Page, c.state.value.route)
    }

    @Test fun aReadOnlyWikiCannotStartAPage() = runTest {
        val fake = FakeWiki { req ->
            if (req.url.encodedPath == "/v1/wiki/wikis") respond("""{"wikis":[{"space":"personal:alice","slug":"server","title":"Server","kind":"server","pages":1,"writable":false}]}""", HttpStatusCode.OK, JSON_HEADERS)
            else FakeWiki.run { happy(req) }
        }
        val c = controller(fake, this)
        c.start(); c.until { it.wikis.isNotEmpty() && !it.loading }; c.openWiki(c.state.value.wikis.single())
        c.startCreate("x")
        assertNull(c.state.value.edit)
        assertEquals(WikiLogic.WikiError.Forbidden, c.state.value.error?.kind)
    }

    @Test fun aProjectHostGoesStraightIntoItsOnlyWiki() = runTest {
        val fake = FakeWiki { req ->
            if (req.url.encodedPath == "/v1/wiki/wikis") respond("""{"wikis":[{"space":"ws_X","slug":"p","title":"Plan","kind":"work-project","project_id":"pr_01JABCDEFGHJKMNPQRSTVWXYZ0","pages":1,"writable":true}]}""", HttpStatusCode.OK, JSON_HEADERS)
            else FakeWiki.run { happy(req) }
        }
        val c = controller(fake, this, project = "pr_01JABCDEFGHJKMNPQRSTVWXYZ0")
        c.start(); c.until { it.route == WikiState.Route.Wiki && it.tree.isNotEmpty() }
        assertEquals(WikiState.Route.Wiki, c.state.value.route)
        assertFalse(c.back())                                                      // the host closes the section
    }

    @Test fun offlineIsSaidAndPagesStillOpen() = runTest {
        val fake = FakeWiki()
        val c = controller(fake, this)
        c.openPage(PAGE_ID); c.until { it.page != null && !it.loading && it.tree.isNotEmpty() }
        fake.offline = true
        c.start(); c.until { it.offline && !it.loading }
        assertEquals(1, c.state.value.recent.size)
        assertTrue(c.state.value.offline)                                          // said, with the saved list
        c.openPage(PAGE_ID); c.until { it.route == WikiState.Route.Page && !it.loading && it.offline }
        assertTrue(c.state.value.offline)
        assertEquals("Disk replacement", c.state.value.page?.page?.title)
    }

    // ── creating from the phone ──────────────────────────────────────────────
    private val WIKIS = """{"wikis":[
        {"space":"personal:alice","slug":"server","title":"Server","kind":"server","pages":2,"writable":true},
        {"space":"personal:alice","slug":"kia","title":"Kia manual","kind":"reference","pages":9,"writable":true},
        {"space":"shared:family","slug":"casa","title":"Casa","kind":"home","pages":9,"writable":false},
        {"space":"shared:family","slug":"notes","title":"Notes","kind":"custom","pages":1,"writable":true}]}"""

    private fun creating(): FakeWiki = FakeWiki { req ->
        val p = req.url.encodedPath
        when {
            p == "/v1/wiki/wikis" && req.method.value == "GET" -> respond(WIKIS, HttpStatusCode.OK, JSON_HEADERS)
            p == "/v1/wiki/wikis" && req.method.value == "POST" -> respond("""{"space":"personal:alice","slug":"my-home-2","title":"My home","kind":"custom","pages":0,"writable":true}""", HttpStatusCode.Created, JSON_HEADERS)
            p.endsWith("/templates") -> respond("""{"templates":[{"name":"daily","builtin":true},{"name":"meeting","builtin":true}]}""", HttpStatusCode.OK, JSON_HEADERS)
            p == "/v1/wiki/pages" && req.method.value == "POST" -> respond(pageJson(id = OTHER_ID, title = "Trip", rev = 1, body = ""), HttpStatusCode.Created, JSON_HEADERS)
            p == "/v1/wiki/status" -> respond("""{"enabled":true,"personal_space":"personal:alice","spaces":["personal:alice","shared:family","ws_01HZZZZZZZZZZZZZZZZZZZZZZZ"],"templates":[]}""", HttpStatusCode.OK, JSON_HEADERS)
            else -> FakeWiki.run { happy(req) }
        }
    }

    @Test fun newPageFromTheHomeAsksWhichWikiAndSkipsTheOnesThatAreNotForWriting() = runTest {
        val fake = creating()
        val c = controller(fake, this)
        c.start(); c.until { it.wikis.size == 4 && !it.loading }
        c.newPageFromHome()
        val d = assertNotNull(c.state.value.newPage)
        assertEquals(listOf("server", "notes"), d.choices.map { it.slug })          // reference and read-only are not offered
        assertEquals("server", d.wiki?.slug)
        c.until { it.newPage?.templates?.isNotEmpty() == true }
        assertEquals(listOf("daily", "meeting"), c.state.value.newPage?.templates)
        c.pickNewPageWiki(d.choices.last()); c.setNewPageTitle("  Trip   plan "); c.setNewPageTemplate("meeting")
        c.submitNewPage(); c.until { it.route == WikiState.Route.Edit && it.edit != null }
        val post = fake.seen.toList().single { it.url.encodedPath == "/v1/wiki/pages" }
        // the request: cleaned title, the picked wiki and template; the page opens in the editor, keyboard up
        val sent = (post.body as io.ktor.http.content.TextContent).text
        assertTrue(sent.contains(""""title":"Trip plan"""") && sent.contains(""""wiki":"notes"""") && sent.contains(""""space":"shared:family"""") && sent.contains(""""template":"meeting""""), sent)
        val e = assertNotNull(c.state.value.edit)
        assertEquals(OTHER_ID, e.id); assertTrue(e.fresh); assertNull(c.state.value.newPage)
        assertEquals("notes", c.state.value.wiki?.slug)
    }

    @Test fun theLastWikiUsedIsTheNextDefaultAndTheHomeRefreshesAfterCreating() = runTest {
        val fake = creating()
        val c = controller(fake, this)
        c.start(); c.until { it.wikis.size == 4 && !it.loading }
        c.newPageFromHome(); c.pickNewPageWiki(c.state.value.newPage!!.choices.last()); c.setNewPageTitle("Trip"); c.submitNewPage()
        c.until { it.route == WikiState.Route.Edit }
        val before = fake.seen.toList().count { it.url.encodedPath == "/v1/wiki/wikis" && it.method.value == "GET" }
        c.back(); c.back(); c.back(); c.until { it.route == WikiState.Route.Home }
        waitFor { fake.seen.toList().count { r -> r.url.encodedPath == "/v1/wiki/wikis" && r.method.value == "GET" } > before }   // back to the home re-reads the wikis
        c.newPageFromHome()
        assertEquals("notes", c.state.value.newPage?.wiki?.slug)
    }

    @Test fun aNewWikiGetsAFreeSlugFromItsTitleAndOpens() = runTest {
        val fake = creating()
        val c = controller(fake, this)
        c.start(); c.until { it.wikis.size == 4 && !it.loading }
        c.newWikiFromHome(); c.until { it.newWiki?.loading == false }
        val d = assertNotNull(c.state.value.newWiki)
        assertEquals(listOf("personal:alice", "shared:family"), d.spaces)           // no work space on a phone form
        assertEquals("personal:alice", d.space)
        c.setNewWikiTitle("  My   Hôme "); c.setNewWikiKind("home"); c.setNewWikiSpace("shared:family")
        c.submitNewWiki(); c.until { it.route == WikiState.Route.Wiki }
        val post = fake.seen.toList().single { it.url.encodedPath == "/v1/wiki/wikis" && it.method.value == "POST" }
        val sent = (post.body as io.ktor.http.content.TextContent).text
        assertTrue(sent.contains(""""slug":"my-home"""") && sent.contains(""""title":"My Hôme"""") && sent.contains(""""space":"shared:family"""") && sent.contains(""""kind":"home""""), sent)
        assertNull(c.state.value.newWiki)
        assertEquals("my-home-2", c.state.value.wiki?.slug)
    }

    @Test fun aSubPageGoesUnderTheOpenPage() = runTest {
        val fake = creating()
        val c = controller(fake, this)
        c.openPage(PAGE_ID); c.until { it.page != null && it.wiki != null && !it.loading }
        c.newSubPage()
        val d = assertNotNull(c.state.value.newPage)
        assertEquals(PAGE_ID, d.parentId); assertEquals("Disk replacement", d.parentTitle); assertEquals(1, d.choices.size)
        c.setNewPageTitle("Child"); c.submitNewPage(); c.until { it.route == WikiState.Route.Edit }
        val sent = (fake.seen.toList().single { it.url.encodedPath == "/v1/wiki/pages" }.body as io.ktor.http.content.TextContent).text
        assertTrue(sent.contains(""""parent":"$PAGE_ID""""), sent)
    }

    @Test fun aReadOnlyOrReferenceWikiOffersNoCreation() = runTest {
        val c = controller(creating(), this)
        c.start(); c.until { it.wikis.size == 4 && !it.loading }
        c.openWiki(c.state.value.wikis.first { it.kind == "reference" }); c.until { !it.loading }
        c.newPageHere()
        assertNull(c.state.value.newPage)
        assertEquals(WikiLogic.WikiError.Forbidden, c.state.value.error?.kind)
        c.dismissError()
        c.back(); c.openWiki(c.state.value.wikis.first { it.slug == "casa" }); c.until { !it.loading }
        c.startCreate("x"); assertNull(c.state.value.edit)
    }

    @Test fun anEmptyWikiOffersTheFirstPage() = runTest {
        val fake = FakeWiki { req ->
            if (req.url.encodedPath.endsWith("/tree")) respond("""{"tree":[]}""", HttpStatusCode.OK, JSON_HEADERS) else FakeWiki.run { happy(req) }
        }
        val c = controller(fake, this)
        c.start(); c.until { it.wikis.isNotEmpty() && !it.loading }
        c.openWiki(c.state.value.wikis.single()); c.until { !it.loading }
        assertTrue(c.state.value.tree.isEmpty()); assertTrue(WikiLogic.canCreateIn(c.state.value.wiki))
        c.newPageHere()
        assertNotNull(c.state.value.newPage)
        assertNull(c.state.value.newPage?.parentId)
    }

    @Test fun aSameNameInTheSamePlaceOnlyWarns() = runTest {
        val c = controller(creating(), this)
        c.openPage(PAGE_ID); c.until { it.tree.isNotEmpty() && it.wiki != null && !it.loading }
        c.newPageHere()
        c.setNewPageTitle("disk REPLACEMENT")
        assertTrue(c.state.value.newPage?.duplicate == true)
        c.setNewPageTitle("Something else")
        assertFalse(c.state.value.newPage?.duplicate == true)
    }
}
