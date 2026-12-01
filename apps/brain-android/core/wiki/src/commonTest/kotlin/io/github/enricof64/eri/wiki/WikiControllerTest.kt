// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpStatusCode
import kotlinx.coroutines.ExperimentalCoroutinesApi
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
}
