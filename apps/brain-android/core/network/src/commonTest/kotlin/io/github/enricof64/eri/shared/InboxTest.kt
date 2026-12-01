// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.InboxCache
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.model.InboxLogic
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.push.PushMessage
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class InboxTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(body: String) = SectionsApi("https://assist.example", "sbmcp_t",
        brainHttpClient(MockEngine { req -> seen += req; respond(body, headers = json) }))

    private fun n(id: String, at: Double, read: Boolean = false) = InboxNotification(id = id, title = id, createdAt = at, read = read)

    @Test fun pageParsesFullBodyStatusAndCursor() = runTest {
        val long = "x".repeat(2500)
        val a = api("""{"results":[{"id":"a1","category":"briefing","title":"Buongiorno","body":"$long",
            "deep_link":"brain://today","source":"job:briefing","created_at":1759593540.5,"status":"undelivered",
            "channels":{"push":{"ok":false}},"error":"push: no push registration","read":false,"read_at":null}],
            "next_before":1759593540.5,"unread":3}""")
        val p = a.notifications(unread = true, category = "briefing", before = 1759600000.0, limit = 20)
        val url = seen.single().url
        assertEquals("/v1/app/notifications", url.encodedPath)
        assertEquals("true", url.parameters["unread"])
        assertEquals("briefing", url.parameters["category"])
        assertEquals("20", url.parameters["limit"])
        // Double in notazione E ("1.7596E9"): FastAPI la legge come float, ed è esatta
        assertEquals(1759600000.0, url.parameters["before"]!!.toDouble())
        val x = p.results.single()
        assertEquals(2500, x.body.length)                     // il testo intero, non tagliato
        assertTrue(x.undelivered)
        assertEquals(InboxCategory.BRIEFING, x.kind)
        assertEquals(1759593540500L, x.createdAtMillis)
        assertEquals(3, p.unread)
        assertEquals(1759593540.5, p.nextBefore)
    }

    @Test fun noFiltersMeansNoQueryParamsButLimit() = runTest {
        api("""{"results":[],"next_before":null,"unread":0}""").notifications()
        val url = seen.single().url
        assertNull(url.parameters["unread"]); assertNull(url.parameters["category"]); assertNull(url.parameters["before"])
    }

    @Test fun actionsUseRightVerbsAndPaths() = runTest {
        val a = api("""{"unread":2,"marked":1,"deleted":"a/b"}""")
        assertEquals(2, a.notificationsUnread())
        a.markNotificationRead("a/b")
        a.markAllNotificationsRead()
        a.deleteNotification("a/b")
        assertEquals("/v1/app/notifications/unread-count", seen[0].url.encodedPath)
        assertEquals(HttpMethod.Post, seen[1].method)
        assertEquals("/v1/app/notifications/a%2Fb/read", seen[1].url.encodedPath)
        assertEquals("/v1/app/notifications/read-all", seen[2].url.encodedPath)
        assertEquals(HttpMethod.Delete, seen[3].method)
        assertEquals("/v1/app/notifications/a%2Fb", seen[3].url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen[3].headers[HttpHeaders.Authorization])
    }

    @Test fun groupByDayKeepsOrderAndSplitsDays() {
        val items = listOf(n("c", 300.0), n("b", 200.0), n("a", 100.0))
        val days = InboxLogic.groupByDay(items) { if (it >= 200_000) "2026-10-07" else "2026-10-06" }
        assertEquals(listOf("2026-10-07", "2026-10-06"), days.map { it.key })
        assertEquals(listOf("c", "b"), days[0].items.map { it.id })
        assertEquals(listOf("a"), days[1].items.map { it.id })
    }

    @Test fun appendSkipsDuplicatesAndMarkReadIsLocal() {
        val cur = listOf(n("a", 3.0), n("b", 2.0))
        assertEquals(listOf("a", "b", "c"), InboxLogic.append(cur, listOf(n("b", 2.0), n("c", 1.0))).map { it.id })
        assertTrue(InboxLogic.markRead(cur, "b").first { it.id == "b" }.read)
        assertTrue(InboxLogic.markAllRead(cur).all { it.read })
    }

    @Test fun cacheIsPerProfileAndCapped() {
        val c = InboxCache(InMemoryKeyValueStorage())
        c.save("p1", InboxPage((1..150).map { n("n$it", it.toDouble()) }, nextBefore = 1.0, unread = 4))
        assertEquals(InboxCache.MAX, c.load("p1")!!.results.size)
        assertEquals(4, c.load("p1")!!.unread)
        assertNull(c.load("p2"))
        c.clear("p1")
        assertNull(c.load("p1"))
    }

    @Test fun pushCarriesNotificationIdAndOpensArchiveWithoutDeepLink() {
        val m = PushMessage.parse("""{"type":"system","title":"Posizione condivisa","body":"…","notification_id":"abc123"}""")!!
        assertEquals("abc123", m.notificationId)
        assertEquals("brain://notifications/abc123", m.openLink)
        val withLink = PushMessage.parse("""{"title":"Buongiorno","body":"x","deep_link":"brain://today","notification_id":"z"}""")!!
        assertEquals("brain://today", withLink.openLink)
        assertEquals("brain://today", PushMessage.parse("""{"title":"t","body":"b"}""")!!.openLink)
    }

    @Test fun notificationsRoute() {
        assertEquals(BrainRoute.Notifications("abc"), BrainRoute.parse("brain://notifications/abc"))
        assertEquals(BrainRoute.Notifications(null), BrainRoute.parse("brain://notifiche"))
        assertEquals(BrainRoute.Notifications("q"), BrainRoute.parse("brain://inbox?id=q"))
    }

    @Test fun resumeEventIsOptionalAndTheAlertChatIsPostedToItsEvent() = runTest {
        val p = api("""{"results":[{"id":"a1","title":"Problema: litellm","resume_event":"ev1"},{"id":"a2","title":"old"}],"unread":2}""").notifications()
        assertEquals(listOf("ev1", null), p.results.map { it.resumeEvent })           // an old cached page (no field) still decodes
        val a = api("""{"conversation_id":"c9","deep_link":"brain://chat/c9","created":true}""")
        val chat = a.resumeAlertInChat("ev/1")
        assertEquals("c9", chat.conversationId); assertEquals("brain://chat/c9", chat.deepLink); assertTrue(chat.created)
        val req = seen.last()
        assertEquals(HttpMethod.Post, req.method)
        assertEquals("/v1/proactive/events/ev%2F1/chat", req.url.encodedPath)
        assertEquals(BrainRoute.Chat("c9"), BrainRoute.parse(chat.deepLink))
    }
}
