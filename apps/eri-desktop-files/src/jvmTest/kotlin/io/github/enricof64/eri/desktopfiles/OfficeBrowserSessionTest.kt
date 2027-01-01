// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.EditForm
import io.github.enricof64.eri.files.EditSession
import io.github.enricof64.eri.files.EditorLoad
import io.github.enricof64.eri.files.OfficeEditing
import java.net.HttpURLConnection
import java.net.Socket
import java.net.URI
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import kotlinx.serialization.json.JsonPrimitive

class OfficeBrowserSessionTest {
    private val texts = BrowserEditorTexts("Editor", "Connected", "Open on its own")
    private fun session(action: String = "https://editor.example.org/doc"): Pair<OfficeBrowserSession, EditSession> {
        val s = EditSession(
            editorUrl = "$action?WOPISrc=x", expiresAt = 1_900_000_000, accessToken = "tok-1", accessTokenTtl = 1_900_000_000_000,
            form = EditForm(action, "POST", mapOf("access_token" to JsonPrimitive("tok-1"), "access_token_ttl" to JsonPrimitive(1_900_000_000_000), "ui" to JsonPrimitive("a&b \"c\""))),
        )
        return OfficeBrowserSession(OfficeEditing.loadFor(s)!!, texts) to s
    }

    private fun get(url: String): Pair<Int, String> {
        val c = URI(url).toURL().openConnection() as HttpURLConnection
        c.readTimeout = 25_000
        val code = c.responseCode
        return code to (if (code < 400) c.inputStream else c.errorStream).readBytes().decodeToString()
    }

    @Test fun theFormFieldsComeBackFromTheLoadAndAreEscaped() {
        val (_, s) = session()
        val load = OfficeEditing.loadFor(s)!!
        val fields = OfficeBrowserSession.parseForm(load.postBody)
        assertEquals("tok-1", fields.first { it.first == "access_token" }.second)
        assertEquals("a&b \"c\"", fields.first { it.first == "ui" }.second)
        val html = OfficeBrowserSession.hostPage(load, fields, texts, direct = false)
        assertTrue("value=\"a&amp;b &quot;c&quot;\"" in html)
        assertTrue("action=\"https://editor.example.org/doc\"" in html)
        assertTrue("target=\"editor\"" in html)
    }

    @Test fun aHostileValueCannotBreakOutOfThePage() {
        val load = EditorLoad("https://editor.example.org/x\"><script>z</script>", "a=%3C%2Fscript%3E%3Cb%3E", "https://editor.example.org")
        val html = OfficeBrowserSession.hostPage(load, OfficeBrowserSession.parseForm(load.postBody), BrowserEditorTexts("<i>t</i>", "n", "d"), false)
        assertFalse("</script><b>" in html)
        assertFalse("<i>t</i>" in html)
        assertFalse("x\"><script>" in html)
        assertEquals("\"\\u003c/script\\u003e\"", OfficeBrowserSession.jsString("</script>").replace("\\u003c/", "\\u003c/"))
    }

    @Test fun theDirectPageHasNoFrameAndSubmitsIntoItself() {
        val (_, s) = session()
        val load = OfficeEditing.loadFor(s)!!
        val html = OfficeBrowserSession.hostPage(load, OfficeBrowserSession.parseForm(load.postBody), texts, direct = true)
        assertTrue("target=\"_self\"" in html)
        assertFalse("<iframe" in html)
    }

    @Test fun servesThePageOnlyOnItsOwnPathAndHost() {
        val (sess, _) = session()
        val url = assertNotNull(sess.start())
        try {
            assertTrue(url.startsWith("http://127.0.0.1:"))
            val (code, body) = get(url)
            assertEquals(200, code)
            assertTrue("tok-1" in body && "<iframe" in body)
            assertEquals(404, get(url.replace("/s/", "/x/")).first)
            assertEquals(404, get(url.substringBeforeLast("/s/") + "/s/0000/").first)
            // a wrong Host (a page on the web reaching us through a rebound name) is refused
            val port = URI(url).port
            Socket("127.0.0.1", port).use { sock ->
                sock.getOutputStream().write("GET ${URI(url).path} HTTP/1.1\r\nHost: evil.example.org\r\n\r\n".toByteArray()); sock.getOutputStream().flush()
                assertTrue(sock.getInputStream().readBytes().decodeToString().startsWith("HTTP/1.1 404"))
            }
            Socket("127.0.0.1", port).use { sock ->
                sock.getOutputStream().write("POST ${URI(url).path} HTTP/1.1\r\nHost: 127.0.0.1:$port\r\n\r\n".toByteArray()); sock.getOutputStream().flush()
                assertTrue(sock.getInputStream().readBytes().decodeToString().startsWith("HTTP/1.1 405"))
            }
        } finally { sess.close() }
    }

    @Test fun aRenewedTokenAndASaveReachThePollInOrderAndAReopenedPageUsesTheNewToken() {
        val (sess, s) = session()
        val url = assertNotNull(sess.start())
        try {
            sess.token(s.copy(accessToken = "tok-2", accessTokenTtl = 1_900_000_600_000))
            sess.save()
            val (_, json) = get(url + "poll?after=0")
            assertTrue("\"seq\":2" in json)
            assertTrue(json.indexOf("Action_ResetAccessToken") in 0 until json.indexOf("Action_Save"))
            assertTrue("tok-2" in json && "tok-1" !in json)
            // nothing new after seq 2: the poll waits, and a message sent meanwhile wakes it at once
            val t = Thread { Thread.sleep(300); sess.save() }.also { it.start() }
            val started = System.currentTimeMillis()
            val (_, more) = get(url + "poll?after=2")
            assertTrue(System.currentTimeMillis() - started < 5_000)
            assertTrue("\"seq\":3" in more && "Action_Save" in more)
            t.join()
            val body = get(url).second
            assertTrue("value=\"tok-2\"" in body && "tok-1" !in body)
        } finally { sess.close() }
    }

    @Test fun closeStopsTheServerAndReleasesAWaitingPoll() {
        val (sess, _) = session()
        val url = assertNotNull(sess.start())
        val port = URI(url).port
        var got: Int? = null
        val t = Thread { got = runCatching { get(url + "poll?after=0").first }.getOrNull() }.also { it.start() }
        Thread.sleep(300)
        sess.close()
        t.join(5_000)
        assertFalse(t.isAlive)
        Thread.sleep(200)
        assertTrue(runCatching { Socket("127.0.0.1", port).close() }.isFailure)
    }

    @Test fun theMessagesAreTheOnesThePhonesSend() {
        val (_, s) = session()
        assertTrue("Action_ResetAccessToken" in OfficeEditing.tokenMessage(s))
        assertTrue("Action_Save" in OfficeEditing.saveMessage())
    }
}
