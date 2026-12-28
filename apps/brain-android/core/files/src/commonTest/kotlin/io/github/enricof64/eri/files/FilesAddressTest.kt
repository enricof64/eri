// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.respondError
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** The files address: what may be typed, what the test answers, and what may be saved. */
class FilesAddressTest {
    // ---- the rules of the field (same as ServerUrlPolicy) ----
    @Test fun anEmptyFieldMeansTheDerivedAddress() {
        assertEquals(FilesAddress.Unset, FilesAddressRules.check(""))
        assertEquals(FilesAddress.Unset, FilesAddressRules.check("   "))
    }

    @Test fun httpsIsAlwaysFineAndAMissingSchemeBecomesHttps() {
        assertEquals(FilesAddress.Valid("https://files.example.test"), FilesAddressRules.check("files.example.test"))
        assertEquals(FilesAddress.Valid("https://files.example.test"), FilesAddressRules.check(" https://files.example.test/ "))
        assertEquals(FilesAddress.Valid("https://files.example.test"), FilesAddressRules.check("Https://files.example.test"))
        assertEquals(FilesAddress.Valid("https://example.test/files"), FilesAddressRules.check("https://example.test/files"))
    }

    @Test fun plainHttpOnlyOnALanOrVpn() {
        for (ok in listOf("http://192.168.1.20:8797", "http://10.0.0.5", "http://100.64.1.2:8797", "http://localhost:8797", "http://nas.local", "http://nas"))
            assertIs<FilesAddress.Valid>(FilesAddressRules.check(ok), ok)
        for (bad in listOf("http://files.example.test", "http://8.8.8.8:8797", "http://example.org"))
            assertEquals(FilesAddress.Invalid(AddressProblem.PLAIN_HTTP_OUTSIDE_LAN), FilesAddressRules.check(bad), bad)
    }

    @Test fun thingsThatAreNotAddressesAreRefused() {
        for (bad in listOf("two words", "https://user:secret@files.example.test", "https://", "https://:8797", "ftp://files.example.test"))
            assertIs<FilesAddress.Invalid>(FilesAddressRules.check(bad), bad)
    }

    // ---- the connection test ----
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = ArrayList<HttpRequestData>()

    private suspend fun ask(status: HttpStatusCode, text: String = "", contentType: String = "application/json"): ConnectionResult {
        val engine = MockEngine { req ->
            seen.add(req)
            if (status == HttpStatusCode.OK) respond(text, status, headersOf(HttpHeaders.ContentType, contentType))
            else respondError(status, text.ifEmpty { """{"error":{"code":"x","message":"y"}}""" }, json)
        }
        return FilesConnectionTest.run("https://files.example.test", { "tok" }, HttpClient(engine))
    }

    @Test fun aFilesServerThatAcceptsTheTokenIsTheOnlySuccess() = runTest {
        val r = ask(HttpStatusCode.OK, """{"spaces":[{"name":"alice","role":"owner"},{"name":"family"}]}""")
        assertEquals(ConnectionResult.Ok(2), r)
        assertEquals("https://files.example.test/v1/files/spaces", seen.single().url.toString())
        assertEquals("Bearer tok", seen.single().headers[HttpHeaders.Authorization])
        assertTrue(seen.none { "/v1/me" in it.url.toString() }, "the files server has no /v1/me: it is never the test")
    }

    @Test fun a404IsTheWrongHostNeverOk() = runTest {
        assertEquals(ConnectionResult.WrongHost, ask(HttpStatusCode.NotFound))
        assertEquals(ConnectionResult.WrongHost, ask(HttpStatusCode.NotFound, "not found", "text/plain"))
    }

    @Test fun aPageThatIsNotTheServersJsonIsTheWrongHostToo() = runTest {
        assertEquals(ConnectionResult.WrongHost, ask(HttpStatusCode.OK, "<html>sign in</html>", "text/html"))
        assertEquals(ConnectionResult.WrongHost, ask(HttpStatusCode.OK, "[1,2]"))
    }

    @Test fun aRefusedTokenAndAServerErrorAreTold() = runTest {
        assertEquals(ConnectionResult.TokenRejected, ask(HttpStatusCode.Unauthorized))
        assertEquals(ConnectionResult.TokenRejected, ask(HttpStatusCode.Forbidden))
        assertEquals(ConnectionResult.ServerError(502), ask(HttpStatusCode.BadGateway))
        assertEquals(ConnectionResult.Unreachable, ask(HttpStatusCode.GatewayTimeout))
    }

    @Test fun noAnswerAtAllIsUnreachable() = runTest {
        val engine = MockEngine { throw RuntimeException("connection refused") }
        assertEquals(ConnectionResult.Unreachable, FilesConnectionTest.run("https://files.example.test", { "tok" }, HttpClient(engine)))
    }

    @Test fun plainHttpRefusedByTheSystemIsNotANetworkProblem() = runTest {
        val engine = MockEngine { throw RuntimeException("CLEARTEXT communication to 10.0.0.5 not permitted by network security policy") }
        assertEquals(ConnectionResult.PlainHttpBlocked, FilesConnectionTest.run("http://10.0.0.5:8080", { "tok" }, HttpClient(engine)))
    }

    @Test fun plainHttpToAPublicHostIsRefusedByTheAppItself() = runTest {
        // the app allows cleartext for LAN scanners: its own client refuses the public host before anything is sent, with the same answer
        val engine = MockEngine { seen.add(it); respond("{}", HttpStatusCode.OK, json) }
        val http = io.github.enricof64.eri.shared.net.brainHttpClient(engine, lanOnlyCleartext = true)
        assertEquals(ConnectionResult.PlainHttpBlocked, FilesConnectionTest.run("http://files.example.test", { "tok" }, http))
        assertTrue(seen.isEmpty(), "the token never left")
    }

    @Test fun noAddressIsNotAskedAnywhere() = runTest {
        val engine = MockEngine { seen.add(it); respond("{}", HttpStatusCode.OK, json) }
        assertEquals(ConnectionResult.NoAddress, FilesConnectionTest.run(null, { "tok" }, HttpClient(engine)))
        assertTrue(seen.isEmpty())
    }

    // ---- what may be saved ----
    private class Store(override val serverUrl: String = "https://assist.example.test", override var filesUrl: String? = null) : FilesAddressStore {
        val asked = ArrayList<String?>()
        val saved = ArrayList<String?>()
        var answer: ConnectionResult = ConnectionResult.Ok(1)
        override suspend fun test(filesUrl: String?): ConnectionResult { asked.add(filesUrl); return answer }
        override suspend fun save(filesUrl: String?) { saved.add(filesUrl); this.filesUrl = filesUrl }
    }

    @Test fun theDerivedAddressIsShownAndAnOwnOneReplacesIt() {
        val c = FilesAddressController(Store())
        assertEquals("https://files.example.test", c.state.value.resolved)
        c.edit("https://my-files.example.test/")
        assertEquals("https://my-files.example.test", c.state.value.resolved)
        c.edit("http://my-files.example.test")
        assertNull(c.state.value.resolved)
    }

    private fun assertNull(a: Any?) = assertEquals(null, a)

    @Test fun savingNeedsASuccessfulTestOfExactlyThisText() = runTest {
        val s = Store(); val c = FilesAddressController(s)
        c.edit("https://my-files.example.test")
        assertFalse(c.save(), "not tested yet")
        c.test()
        assertEquals(listOf<String?>("https://my-files.example.test"), s.asked)
        assertTrue(c.state.value.canSave)
        c.edit("https://other.example.test")       // the text changed: the old answer is gone
        assertFalse(c.state.value.canSave); assertFalse(c.save())
        c.test(); assertTrue(c.save())
        assertEquals(listOf<String?>("https://other.example.test"), s.saved)
    }

    @Test fun aWrongHostOrARefusedTokenCanNeverBeSaved() = runTest {
        for (bad in listOf(ConnectionResult.WrongHost, ConnectionResult.TokenRejected)) {
            val s = Store(); s.answer = bad; val c = FilesAddressController(s)
            c.edit("https://my-files.example.test"); c.test()
            assertFalse(c.state.value.canSave); assertFalse(c.state.value.canSaveUntested)
            assertFalse(c.save()); assertFalse(c.save(untested = true))
            assertTrue(s.saved.isEmpty())
        }
    }

    @Test fun anAddressThatCannotBeAskedNowMayBeKeptOnPurposeOnly() = runTest {
        val s = Store(); s.answer = ConnectionResult.Unreachable; val c = FilesAddressController(s)
        c.edit("http://192.168.1.20:8797"); c.test()
        assertFalse(c.state.value.canSave)
        assertFalse(c.save())                       // the plain save refuses
        assertTrue(c.save(untested = true))         // the explicit "without a test" does not
        assertEquals(listOf<String?>("http://192.168.1.20:8797"), s.saved)
    }

    @Test fun anInvalidAddressIsNeverSentAnywhere() = runTest {
        val s = Store(); val c = FilesAddressController(s)
        c.edit("http://files.example.test"); c.test()
        assertTrue(s.asked.isEmpty()); assertFalse(c.save(untested = true))
    }

    @Test fun clearingGoesBackToTheDerivedAddressWithoutATest() = runTest {
        val s = Store(filesUrl = "https://my-files.example.test"); val c = FilesAddressController(s)
        assertTrue(c.hasOwn); assertEquals("https://my-files.example.test", c.state.value.input)
        c.clear()
        assertEquals(listOf<String?>(null), s.saved)
        assertEquals("https://files.example.test", c.state.value.resolved)
    }

    @Test fun anEmptyFieldTestsTheDerivedAddress() = runTest {
        val s = Store(); val c = FilesAddressController(s)
        c.test()
        assertEquals(listOf<String?>(null), s.asked)
        assertEquals(ConnectionResult.Ok(1), c.state.value.result)
    }
}
