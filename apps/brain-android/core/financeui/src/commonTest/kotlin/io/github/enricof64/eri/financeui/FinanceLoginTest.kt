// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceRepository
import io.github.enricof64.eri.finance.FinanceApi
import io.github.enricof64.eri.finance.MemoryFinanceCache
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.auth.AuthProviders
import io.github.enricof64.eri.shared.auth.Oidc
import io.github.enricof64.eri.shared.auth.OidcFlow
import io.github.enricof64.eri.shared.auth.OidcPending
import io.github.enricof64.eri.shared.auth.OidcPendingStore
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * ERI Finance's real login end to end on the JVM, against a STUB of the server and the identity provider (MockEngine): the providers
 * list, the provider's token endpoint, `POST /v1/auth/exchange`, `GET /v1/finance/view/status` with the minted token, and the sign-out
 * that revokes it. The stub checks what the real server checks (the app id, the bearer); all names and tokens are invented.
 */
class FinanceLoginTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val server = "https://assist.example"
    private val minted = "sbmcp_FAKE_finance_device_token"  // gitleaks:allow (invented fixture)

    private class MemPending : OidcPendingStore {
        var p: OidcPending? = null
        override fun save(p: OidcPending) { this.p = p }
        override fun load() = p
        override fun clear() { p = null }
    }

    private class Stub(val logoutStatus: HttpStatusCode = HttpStatusCode.OK, val hangLogout: Boolean = false) {
        val seen = mutableListOf<HttpRequestData>()
        val order = mutableListOf<String>()
        var tokenRevoked = false
        val never = CompletableDeferred<Unit>()
    }

    private fun repo(stub: Stub): BrainRepository {
        val http = brainHttpClient(MockEngine { req ->
            stub.seen += req
            val bearer = req.headers[HttpHeaders.Authorization]
            when (req.url.encodedPath) {
                "/v1/auth/providers" -> respond("""{"providers":[{"id":"idp","name":"Test IdP","type":"oidc","issuer":"https://idp.example",
                    "client_id":"cid","flows":["device","pkce"],"authorization_endpoint":"https://idp.example/authorize",
                    "token_endpoint":"https://idp.example/token"}],"default":"idp"}""", headers = json)
                "/token" -> respond("""{"id_token":"eyJ.fake.idtoken"}""", headers = json)
                "/v1/auth/exchange" -> {
                    val body = BrainJson.parseToJsonElement(req.body.toByteArray().decodeToString()).jsonObject
                    val app = body["device"]!!.jsonObject["app"]!!.jsonPrimitive.content
                    // what the real server does: an app it does not know is a 400, nothing minted
                    if (app !in setOf("brain", "chat", "notes", "tasks", "finance", "cli")) {
                        respond("""{"error":{"code":"auth.bad_request","message":"device: app"}}""", HttpStatusCode.BadRequest, json)
                    } else respond("""{"token":"$minted","name":"app-alice-pixel9","user_id":"alice","label":"Alice · Pixel 9"}""", headers = json)
                }
                "/v1/me" -> if (bearer == "Bearer $minted") respond("""{"user_id":"alice","display_name":"Alice"}""", headers = json)
                    else respond("""{"error":{"code":"auth.invalid","message":"no"}}""", HttpStatusCode.Unauthorized, json)
                "/v1/finance/view/status" ->
                    if (bearer == "Bearer $minted" && !stub.tokenRevoked) respond("""{"enabled":true,"contract_version":"1","capabilities":{"net_worth":true}}""", headers = json)
                    else respond("""{"error":{"code":"auth.invalid","message":"no"}}""", HttpStatusCode.Unauthorized, json)
                "/v1/auth/logout" -> {
                    stub.order += "logout:" + (bearer ?: "none")
                    if (stub.hangLogout) stub.never.await()
                    if (stub.logoutStatus.value in 200..299 && bearer == "Bearer $minted") stub.tokenRevoked = true
                    respond("""{"revoked":"app-alice-pixel9"}""", stub.logoutStatus, json)
                }
                else -> respond("", HttpStatusCode.NotFound)
            }
        })
        return BrainRepository(PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage()), http)
    }

    /** The sign-out's timeout is real time: run it off the test scheduler, whose virtual clock would fire it before the stub answers. */
    private suspend fun <T> real(block: suspend () -> T): T = withContext(Dispatchers.Default) { block() }

    private suspend fun signIn(r: BrainRepository, app: String = FINANCE_OIDC_APP): String {
        val providers: AuthProviders = r.authApi().providers(server)
        val provider = providers.forApps().single()
        val store = MemPending()
        val flow = OidcFlow(r.authApi(), store) { 1_000L }
        val url = flow.start(server, provider, app, "Alice")
        assertTrue("redirect_uri=eri%3A%2F%2Foauth%2Fcallback%2F$app" in url, url)
        val done = flow.finish("${Oidc.redirectUri(app)}?code=C0DE&state=${store.p!!.state}", "Pixel 9")
        r.verify(done.server, done.result.token)
        val profile = r.addProfile("Alice", done.server, done.result.token, null)
        return profile.id
    }

    @Test fun financeSignsInReadsTheViewAndSignsOutRevoking() = runTest {
        val stub = Stub()
        val r = repo(stub)
        val id = signIn(r)

        val ex = stub.seen.first { it.url.encodedPath == "/v1/auth/exchange" }
        assertNull(ex.headers[HttpHeaders.Authorization])
        assertEquals("finance", BrainJson.parseToJsonElement(ex.body.toByteArray().decodeToString()).jsonObject["device"]!!.jsonObject["app"]!!.jsonPrimitive.content)
        val form = stub.seen.first { it.url.encodedPath == "/token" }.body.toByteArray().decodeToString()
        assertTrue("redirect_uri=eri%3A%2F%2Foauth%2Fcallback%2Ffinance" in form, form)

        // the minted token reads the finance view as the person
        val call = r.activeCall()
        assertEquals(id, call.profileId)
        val status = FinanceRepository(FinanceApi(call.serverUrl, call.token, call.http), owner = id, cache = MemoryFinanceCache(), nowMs = { 1L }).status()
        assertIs<FinanceLoad.Ready<*>>(status)

        // sign out: figures first, then the server revokes THIS token while it is still stored, then the profile is gone
        val wiped = mutableListOf<String>()
        val revoked = real { FinanceSignOut(r, { wiped += it; stub.order += "wipe" }).run(id) }
        assertTrue(revoked)
        assertEquals(listOf("wipe", "logout:Bearer $minted"), stub.order)
        assertEquals(listOf(id), wiped)
        assertTrue(r.profiles.state.value.profiles.isEmpty())
        assertNull(r.profiles.token(id))
        assertTrue(stub.tokenRevoked)
    }

    @Test fun signOutOfASharedProfileNeverRevokesButStillWipes() = runTest {
        val stub = Stub()
        val r = repo(stub)
        val id = signIn(r)
        r.profiles.save(r.profiles.state.value.profiles.single().copy(shared = true), null)
        var wiped = false
        assertFalse(real { FinanceSignOut(r, { wiped = true }).run(id) }, "nothing was revoked")
        assertTrue(wiped)
        assertTrue(stub.order.isEmpty(), "no /v1/auth/logout call")
        assertTrue(r.profiles.state.value.profiles.isEmpty())
        assertNull(r.profiles.token(id))
    }

    @Test fun signOutNeverWaitsForAServerThatDoesNotAnswer() = runTest {
        val stub = Stub(hangLogout = true)
        val r = repo(stub)
        val id = signIn(r)
        var wiped = false
        val revoked = real { FinanceSignOut(r, { wiped = true }, timeoutMs = 50).run(id) }
        assertFalse(revoked)
        assertTrue(wiped)
        assertTrue(r.profiles.state.value.profiles.isEmpty(), "the profile and its token are removed whatever the server said")
        assertNull(r.profiles.token(id))
        assertTrue(stub.order.single().startsWith("logout:"))
    }

    @Test fun signOutWithARefusingServerStillSignsOutAndSaysItWasNotRevoked() = runTest {
        val stub = Stub(logoutStatus = HttpStatusCode.ServiceUnavailable)
        val r = repo(stub)
        val id = signIn(r)
        assertFalse(real { FinanceSignOut(r, {}).run(id) })
        assertTrue(r.profiles.state.value.profiles.isEmpty())
    }

    @Test fun aTokenTheServerAlreadyForgotCountsAsRevoked() = runTest {
        val r = repo(Stub(logoutStatus = HttpStatusCode.Unauthorized))
        val id = signIn(r)
        assertTrue(real { FinanceSignOut(r, {}).run(id) })
    }

    @Test fun financeIsARegisteredAppAndOwnsItsOwnRedirect() {
        assertEquals("finance", FINANCE_OIDC_APP)
        assertEquals("eri://oauth/callback/finance", Oidc.redirectUri(FINANCE_OIDC_APP))
        assertEquals("finance", Oidc.appOf("eri://oauth/callback/finance?code=x&state=y"))
        assertTrue(Oidc.isRedirect("eri://oauth/callback/finance?code=x"))
    }
}
