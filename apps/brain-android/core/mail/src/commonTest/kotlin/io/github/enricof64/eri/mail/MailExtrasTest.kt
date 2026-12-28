// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Saved searches, reply templates and labels: the wire and the controller. Invented data only. */
class MailExtrasTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    private fun wire(answer: String = "{}"): Triple<NativeMailBackend, MutableList<HttpRequestData>, MutableList<String>> {
        val seen = mutableListOf<HttpRequestData>(); val bodies = mutableListOf<String>()
        return Triple(NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r; bodies += r.body.toByteArray().decodeToString(); respond(answer, HttpStatusCode.OK, json) })), seen, bodies)
    }

    @Test fun savedSearchesUseTheirRoutes() = runTest {
        val (api, seen, bodies) = wire("""{"saved":[{"id":"ss_0123456789abcdef","name":"Bills","text":"has:attachment"}],"limit":30}""")
        assertEquals("Bills", api.savedSearches().single().name)
        api.renameSavedSearch("ss_0123456789abcdef", "Invoices", "has:attachment")
        api.deleteSavedSearch("ss_0123456789abcdef")
        api.saveSearch("n", "from:luna@example.org")
        assertEquals(listOf(HttpMethod.Get, HttpMethod.Put, HttpMethod.Delete, HttpMethod.Post), seen.map { it.method })
        assertTrue(seen.all { it.url.encodedPath.startsWith("/v1/mail/saved-searches") })
        assertEquals("""{"name":"Invoices","text":"has:attachment"}""", bodies[1])
    }

    @Test fun templatesUseTheirRoutesAndFillCarriesOnlyNames() = runTest {
        val (api, seen, bodies) = wire("""{"templates":[{"id":"tp_0123456789abcdef","name":"Thanks","subject":"","body":"Hi {{name}}"}],"variables":["date","name","me"],"limit":50}""")
        assertEquals("Thanks", api.templates().single().name)
        api.saveTemplate(null, "A", "", "b"); api.saveTemplate("tp_0123456789abcdef", "A", "", "b"); api.deleteTemplate("tp_0123456789abcdef")
        api.fillTemplate("tp_0123456789abcdef", "Luna", "Nova")
        assertEquals(listOf(HttpMethod.Get, HttpMethod.Post, HttpMethod.Put, HttpMethod.Delete, HttpMethod.Post), seen.map { it.method })
        assertEquals("/v1/mail/templates/tp_0123456789abcdef/fill", seen.last().url.encodedPath)
        assertEquals("""{"name":"Luna","me":"Nova"}""", bodies.last())
    }

    @Test fun aLabelChangeIsALabelOpWithATargetOnTheActionsRoute() = runTest {
        val (api, seen, bodies) = wire("""{"undo_id":"u1","applied":["m1"],"failed":[]}""")
        assertEquals("u1", api.labelAction("home", listOf("m1"), "Label_9", true, "k1").undoId)
        assertEquals("/v1/mail/mailboxes/home/actions", seen.single().url.encodedPath)
        assertEquals("""{"ops":[{"op":"label_add","message_ids":["m1"],"target":"Label_9"}]}""", bodies.single())
        assertEquals("label_remove", NativeMailBackend.labelBody(listOf("m1"), "L", false)["ops"].toString().substringAfter("\"op\":\"").substringBefore("\""))
        api.undoActions("home", "u1")
        assertEquals("/v1/mail/mailboxes/home/actions/u1/undo", seen.last().url.encodedPath)
    }

    @Test fun onlyTheOwnLabelsOfALabelMailboxAreLabels() {
        val l = listOf(FolderInfo("INBOX", "Inbox", "inbox", kind = "label"), FolderInfo("Label_1", "Zeta", kind = "label"), FolderInfo("Label_2", "alpha", kind = "label"), FolderInfo("Projects", "Projects"))
        assertEquals(listOf("alpha", "Zeta"), MailLabels.userLabels(l).map { it.name })
        val item = ConversationItem(cid = "c", labels = listOf("INBOX", "Label_2"))
        assertEquals(listOf("alpha"), MailLabels.on(item, MailLabels.userLabels(l)).map { it.name })
        assertEquals(LabelCover.ALL, MailLabels.cover(listOf(item), l[2])); assertEquals(LabelCover.NONE, MailLabels.cover(listOf(item), l[1]))
        assertEquals(LabelCover.SOME, MailLabels.cover(listOf(item, item.copy(cid = "d", labels = emptyList())), l[2]))
    }

    @Test fun theControllerKeepsTheListsAndOnlyReadsWhatIsOn() = runTest {
        val b = FakeMailBackend({ 1L })
        val ex = MailExtrasController(b, this)
        ex.load(MailFeatures()); advanceUntilIdle()
        assertTrue(!ex.state.value.savedOn && ex.state.value.saved.isEmpty())
        ex.load(MailFeatures(savedSearches = true, templates = true))
        ex.saveSearch("Bills", "has:attachment"); ex.saveTemplate(null, "Thanks", "", "Hi {{name}}"); advanceUntilIdle()
        val s = ex.state.value.saved.single(); assertEquals("Bills", s.name)
        ex.renameSearch(s, "Invoices"); advanceUntilIdle()
        assertEquals("Invoices", ex.state.value.saved.single().name); assertEquals("has:attachment", ex.state.value.saved.single().text)
        ex.deleteSearch(ex.state.value.saved.single()); advanceUntilIdle()
        assertTrue(ex.state.value.saved.isEmpty())
        var filled: FilledTemplate? = null
        ex.fill(ex.state.value.templates.single(), "Luna", "Nova") { filled = it }; advanceUntilIdle()
        assertEquals("Hi Luna", filled?.body)
        ex.saveSearch("", "  "); advanceUntilIdle()
        assertTrue(ex.state.value.saved.isEmpty())
    }

    @Test fun aLabelChangeGoesThroughTheServerAndCanBeUndone() = runTest {
        val b = FakeMailBackend({ 1L }); b.labelList += FolderInfo("Label_1", "Trips", kind = "label")
        val box = b.mailboxes().first { it.canWrite }
        val item = b.inbox(InboxFilter(accounts = listOf(box.id)), null).items.first()
        var changed = 0
        val ex = MailExtrasController(b, this) { changed++ }
        ex.setLabel(listOf(item), b.labelList.single(), true); advanceUntilIdle()
        val n = assertNotNull(ex.notice.value as? ExtrasNotice.LabelChanged)
        assertEquals(1, n.count); assertEquals("Trips", n.label); assertEquals(1, changed)
        assertTrue("Label_1" in b.inbox(InboxFilter(accounts = listOf(box.id)), null).items.first { it.cid == item.cid }.labels)
        assertEquals(true, b.labelCalls.single().third.second)
        ex.undoLabel(n); advanceUntilIdle(); assertNull(ex.notice.value); assertEquals(2, changed)
    }

    @Test fun everyLabelCallGetsItsOwnIdempotencyKey() = runTest {
        val b = FakeMailBackend({ 1L }); b.labelList += FolderInfo("Label_1", "Trips", kind = "label")
        val keys = mutableListOf<String>()
        val spy = object : MailBackend by b { override suspend fun labelAction(mailbox: String, ids: List<String>, label: String, add: Boolean, idempotencyKey: String): ActionsResult { keys += idempotencyKey; return b.labelAction(mailbox, ids, label, add, idempotencyKey) } }
        val box = b.mailboxes().first { it.canWrite }
        val item = b.inbox(InboxFilter(accounts = listOf(box.id)), null).items.first()
        val ex = MailExtrasController(spy, this)
        ex.setLabel(listOf(item), b.labelList.single(), true); advanceUntilIdle()
        ex.setLabel(listOf(item), b.labelList.single(), false); advanceUntilIdle()
        assertEquals(2, keys.size); assertTrue(keys[0] != keys[1] && keys.all { it.length <= 80 })
    }

    @Test fun aMailboxThatDoesNotTakeWritesRefusesWithItsCode() = runTest {
        val b = FakeMailBackend({ 1L }); b.labelList += FolderInfo("Label_1", "Trips", kind = "label")
        val old = b.mailboxes().first { !it.canWrite && !it.isAgent }
        val item = b.inbox(InboxFilter(accounts = listOf(old.id)), null).items.firstOrNull() ?: return@runTest
        val ex = MailExtrasController(b, this)
        ex.setLabel(listOf(item), b.labelList.single(), true); advanceUntilIdle()
        assertEquals("mail.write_off", (ex.notice.value as ExtrasNotice.Failed).code)
    }
}
