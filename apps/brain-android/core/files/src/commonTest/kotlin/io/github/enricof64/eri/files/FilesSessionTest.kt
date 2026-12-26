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
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

/** The Files session of the app: the ERI token goes to brain-assist only, the Files host gets short-lived sessions (invented tokens). */
class FilesSessionTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val eri = "sbmcp_" + "a".repeat(40)
    private var now = 1_000_000L
    private var minted = 0
    private var failWith: FilesError? = null

    private fun provider(ttl: Long = 600, rnd: Double = 0.5) = FilesSessionProvider(
        mint = { e ->
            failWith?.let { throw it }
            minted++
            SessionGrant("sess-$minted-${e.takeLast(3)}", ttl)
        },
        nowMs = { now },
        random = { rnd },
    )

    @Test fun theSessionIsKeptAndRenewedAtSeventyToEightyPercentOfItsLife() = runTest {
        val p = provider(ttl = 600, rnd = 0.0)           // renews at 70 percent = 420 s
        val a = p.tokenFor(eri)
        now += 419_000; assertEquals(a, p.tokenFor(eri)); assertEquals(1, minted)
        now += 2_000; val b = p.tokenFor(eri)
        assertNotEquals(a, b); assertEquals(2, minted)
        // at the other end of the jitter it is 80 percent = 480 s
        val q = FilesSessionProvider({ minted++; SessionGrant("t$minted", 600) }, { now }, { 1.0 })
        val m0 = minted; q.tokenFor(eri); now += 479_000; q.tokenFor(eri); assertEquals(m0 + 1, minted)
        now += 2_000; q.tokenFor(eri); assertEquals(m0 + 2, minted)
    }

    @Test fun twoCallsAtOnceMintOneSession() = runTest {
        val p = provider()
        val r = (1..5).map { async { p.tokenFor(eri) } }.awaitAll()
        assertEquals(1, minted); assertEquals(1, r.toSet().size)
    }

    @Test fun aFailedRenewalKeepsTheSessionWhileItIsValidAndBacksOff() = runTest {
        val p = provider(ttl = 600, rnd = 0.0)
        val a = p.tokenFor(eri)
        now += 430_000                                     // due, but valid for 170 s more
        failWith = FilesError.Unreachable("down")
        assertEquals(a, p.tokenFor(eri))                   // kept
        val before = minted
        failWith = null
        assertEquals(a, p.tokenFor(eri))                   // still inside the 1 s back-off: no new call
        assertEquals(before, minted)
        now += 1_500
        assertNotEquals(a, p.tokenFor(eri))                // back-off over: renewed
    }

    @Test fun withNoValidSessionTheErrorIsTheCallers() = runTest {
        val p = provider()
        failWith = FilesError.Unreachable("down")
        assertFailsWith<FilesError.Unreachable> { p.tokenFor(eri) }
        // and it does not hammer: inside the back-off the same error comes back without another call
        failWith = FilesError.Timeout("x")
        assertIs<FilesError.Unreachable>(runCatching { p.tokenFor(eri) }.exceptionOrNull())
        now += 120_000
        failWith = null
        assertTrue(p.tokenFor(eri).startsWith("sess-"))
    }

    @Test fun aRefusedTokenIsNotRetriedSoonAndDropsTheSession() = runTest {
        val p = provider(ttl = 600, rnd = 0.0)
        p.tokenFor(eri)
        now += 430_000
        failWith = FilesError.Unauthorized("revoked")
        // the session in hand is still returned (valid 170 s) ... but the refusal is remembered
        assertTrue(runCatching { p.tokenFor(eri) }.isFailure, "a revoked ERI token must not keep a session alive")
    }

    @Test fun aRejectedSessionIsReplacedOnTheNextCall() = runTest {
        val p = provider()
        val a = p.tokenFor(eri)
        p.rejected()
        assertNotEquals(a, p.tokenFor(eri))
    }

    @Test fun anotherEriTokenIsAnotherSession() = runTest {
        val p = provider()
        val a = p.tokenFor(eri); val b = p.tokenFor("sbmcp_" + "b".repeat(40))
        assertNotEquals(a, b); assertEquals(2, minted)
    }

    @Test fun aDeviceTokenGoesAsItIsAndNothingIsMinted() = runTest {
        val p = provider()
        assertEquals("erif_0123456789abcdef", p.tokenFor("erif_0123456789abcdef"))
        assertEquals(0, minted)
        assertFailsWith<FilesError.Unauthorized> { p.tokenFor("") }
    }

    // ---- the wire: where each token goes ----
    @Test fun theEriTokenGoesToBrainAssistOnlyAndTheFilesHostSeesOnlyTheSession() = runTest {
        val seen = ArrayList<HttpRequestData>()
        val engine = MockEngine { req ->
            seen.add(req)
            when {
                req.url.host == "assist.example.test" && req.url.encodedPath == "/v1/files/session" ->
                    respond("""{"token":"eyJ.session.sig","expires_in":600,"expires_at":1800000600}""", HttpStatusCode.OK, json)
                req.url.host == "files.example.test" -> respond("""{"spaces":[]}""", HttpStatusCode.OK, json)
                else -> respondError(HttpStatusCode.NotFound)
            }
        }
        val http = HttpClient(engine)
        val ex = SessionExchange("https://assist.example.test", { eri }, http)
        val p = FilesSessionProvider({ e -> ex.mint(e) }, { now })
        val files = NativeBackend("https://files.example.test", { p.tokenFor(eri) }, http, onUnauthorized = { p.rejected() })
        files.spaces(); files.spaces()
        val toFiles = seen.filter { it.url.host == "files.example.test" }
        val toBrain = seen.filter { it.url.host == "assist.example.test" }
        assertEquals(2, toFiles.size); assertEquals(1, toBrain.size, "one session serves both calls")
        assertEquals("Bearer $eri", toBrain.single().headers[HttpHeaders.Authorization])
        assertTrue(toFiles.all { it.headers[HttpHeaders.Authorization] == "Bearer eyJ.session.sig" })
        assertFalse(toFiles.any { eri in it.headers.entries().flatMap { e -> e.value }.joinToString() }, "the ERI token never reaches the Files host")
    }

    @Test fun aPastedDeviceTokenGoesToTheFilesHostAndNeverToBrainAssist() = runTest {
        val seen = ArrayList<HttpRequestData>()
        val http = HttpClient(MockEngine { req -> seen.add(req); respond("""{"spaces":[]}""", HttpStatusCode.OK, json) })
        val p = FilesSessionProvider({ error("no exchange for a device token") }, { now })
        NativeBackend("https://files.example.test", { p.tokenFor("erif_0123456789abcdef") }, http).spaces()
        assertEquals("Bearer erif_0123456789abcdef", seen.single().headers[HttpHeaders.Authorization])
    }

    @Test fun a401FromTheFilesHostDropsTheSessionSoTheNextCallGetsANewOne() = runTest {
        var status = HttpStatusCode.Unauthorized
        val engine = MockEngine { req ->
            if (req.url.host == "assist.example.test") respond("""{"token":"eyJ.s$minted.sig","expires_in":600}""".also { minted++ }, HttpStatusCode.OK, json)
            else if (status == HttpStatusCode.OK) respond("""{"spaces":[]}""", status, json) else respondError(status, """{"error":{"code":"unauthorized","message":"x"}}""", json)
        }
        val http = HttpClient(engine)
        val ex = SessionExchange("https://assist.example.test", { eri }, http)
        val p = FilesSessionProvider({ e -> ex.mint(e) }, { now })
        val files = NativeBackend("https://files.example.test", { p.tokenFor(eri) }, http, onUnauthorized = { p.rejected() })
        assertFailsWith<FilesError.Unauthorized> { files.spaces() }
        status = HttpStatusCode.OK
        files.spaces()
        assertEquals(2, minted, "a second session was minted after the 401")
    }

    @Test fun theExchangeMapsTheRefusalsOfBrainAssist() = runTest {
        suspend fun mint(status: HttpStatusCode, body: String): Throwable? =
            runCatching { SessionExchange("https://assist.example.test", { eri }, HttpClient(MockEngine { respond(body, status, json) })).mint() }.exceptionOrNull()
        assertIs<FilesError.Unauthorized>(mint(HttpStatusCode.Unauthorized, """{"error":{"code":"auth.invalid","message":"x"}}"""))
        assertIs<FilesError.Forbidden>(mint(HttpStatusCode.Forbidden, """{"error":{"code":"auth.narrowed_token","message":"x"}}"""))
        assertIs<FilesError.Decode>(mint(HttpStatusCode.OK, """{"nope":1}"""))
        assertIs<FilesError.Decode>(mint(HttpStatusCode.OK, """{"token":"x","expires_in":0}"""))
    }

    // ---- paste a token ----
    private fun signIn(status: HttpStatusCode = HttpStatusCode.OK) = FilesTokenSignIn(HttpClient(MockEngine {
        if (status == HttpStatusCode.OK) respond("""{"spaces":[{"name":"a","role":"owner"}]}""", status, json) else respondError(status, """{"error":{"code":"unauthorized","message":"x"}}""", json)
    }))

    @Test fun onlyADeviceTokenCanBePastedAndOnlyAFilesServerAcceptsIt() = runTest {
        val tok = "erif_" + "0123456789abcdef0123456789abcdef01234567"
        assertIs<FilesTokenSignIn.Result.Ok>(signIn().check("files.example.test", tok))
        assertIs<FilesTokenSignIn.Result.BadToken>(signIn().check("files.example.test", eri))      // the ERI token is never pasted here
        assertIs<FilesTokenSignIn.Result.BadToken>(signIn().check("files.example.test", "erif_ x"))
        assertIs<FilesTokenSignIn.Result.BadAddress>(signIn().check("not an address", tok))
        assertEquals(AddressProblem.PLAIN_HTTP_OUTSIDE_LAN, (signIn().check("http://files.example.test", tok) as FilesTokenSignIn.Result.BadAddress).problem)
        assertIs<FilesTokenSignIn.Result.Refused>(signIn(HttpStatusCode.Unauthorized).check("files.example.test", tok))
    }
}
