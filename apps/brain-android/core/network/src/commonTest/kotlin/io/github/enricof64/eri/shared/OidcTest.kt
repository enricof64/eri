// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.auth.AuthApi
import io.github.enricof64.eri.shared.auth.AuthProvider
import io.github.enricof64.eri.shared.auth.AuthProviders
import io.github.enricof64.eri.shared.auth.Oidc
import io.github.enricof64.eri.shared.auth.OidcCallback
import io.github.enricof64.eri.shared.auth.OidcFlow
import io.github.enricof64.eri.shared.auth.OidcPending
import io.github.enricof64.eri.shared.auth.OidcPendingStore
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.nav.BrainUri
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class OidcTest {

    // ── pure pieces ─────────────────────────────────────────────────────────

    @Test fun pkceS256MatchesRfc7636AppendixB() {
        assertEquals("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            Oidc.challengeS256("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"))
    }

    @Test fun verifierIs43UrlSafeCharactersAndFresh() {
        val a = Oidc.newVerifier()
        assertEquals(43, a.length)
        assertTrue(a.all { it.isLetterOrDigit() || it == '-' || it == '_' }, a)
        assertTrue(a != Oidc.newVerifier())
        assertEquals(22, Oidc.newRandom().length)
    }

    @Test fun authorizeUrlCarriesEveryParameterEncoded() {
        val url = Oidc.authorizeUrl("https://idp.example/authorize", "client 1", "eri://oauth/callback/chat",
            listOf("openid", "profile", "email"), "st", "nn", "ch")
        val q = BrainUri.parse(url)!!.query
        assertTrue(url.startsWith("https://idp.example/authorize?response_type=code&"))
        assertEquals("client 1", q["client_id"])
        assertEquals("eri://oauth/callback/chat", q["redirect_uri"])
        assertEquals("openid profile email", q["scope"])
        assertEquals("st", q["state"]); assertEquals("nn", q["nonce"])
        assertEquals("ch", q["code_challenge"]); assertEquals("S256", q["code_challenge_method"])
        assertTrue("redirect_uri=eri%3A%2F%2Foauth%2Fcallback%2Fchat" in url)
    }

    @Test fun authorizeUrlRefusesPlainHttp() {
        assertFailsWith<IllegalArgumentException> {
            Oidc.authorizeUrl("http://idp.example/authorize", "c", "eri://oauth/callback/brain", emptyList(), "s", "n", "c")
        }
    }

    @Test fun redirectPerApp() {
        assertEquals("eri://oauth/callback/brain", Oidc.redirectUri("brain"))
        assertEquals("chat", Oidc.appOf("eri://oauth/callback/chat?code=x&state=y"))
        assertNull(Oidc.appOf("eri://oauth/callback/evil?code=x"))
        assertNull(Oidc.appOf("brain://add-profile?x=1"))
        assertTrue(Oidc.isRedirect("eri://oauth/callback/tasks?code=1"))
        assertFalse(Oidc.isRedirect("brain://chat"))
        assertEquals("eri://oauth/callback/finance", Oidc.redirectUri("finance"))
        assertEquals("finance", Oidc.appOf("eri://oauth/callback/finance?code=x&state=y"))
        assertTrue(Oidc.isRedirect("eri://oauth/callback/finance?code=1"))
        assertEquals("eri://oauth/callback/mail", Oidc.redirectUri("mail"))
        assertEquals("mail", Oidc.appOf("eri://oauth/callback/mail?code=x&state=y"))
        assertTrue(Oidc.isRedirect("eri://oauth/callback/mail?code=1"))
        assertFailsWith<IllegalArgumentException> { Oidc.redirectUri("other") }
    }

    @Test fun callbackCodeWithMatchingState() {
        assertEquals(OidcCallback.Code("abc"), Oidc.parseCallback("eri://oauth/callback/brain?code=abc&state=S1", "S1"))
    }

    @Test fun callbackStateMismatchWinsOverEverything() {
        assertEquals(OidcCallback.StateMismatch, Oidc.parseCallback("eri://oauth/callback/brain?code=abc&state=S2", "S1"))
        assertEquals(OidcCallback.StateMismatch, Oidc.parseCallback("eri://oauth/callback/brain?code=abc", "S1"))
        assertEquals(OidcCallback.StateMismatch, Oidc.parseCallback("eri://oauth/callback/brain?code=abc&state=", ""))
        assertEquals(OidcCallback.StateMismatch, Oidc.parseCallback("eri://oauth/callback/brain?error=access_denied&state=X", "S1"))
    }

    @Test fun callbackAccessDeniedIsCancelledOtherErrorsAreErrors() {
        assertEquals(OidcCallback.Cancelled, Oidc.parseCallback("eri://oauth/callback/brain?error=access_denied&state=S1", "S1"))
        assertEquals(OidcCallback.Error("server_error"), Oidc.parseCallback("eri://oauth/callback/brain?error=server_error&state=S1", "S1"))
        assertEquals(OidcCallback.Error("no_code"), Oidc.parseCallback("eri://oauth/callback/brain?state=S1", "S1"))
    }

    @Test fun providersJsonParsingAndAppFilter() {
        val p = BrainJson.decodeFromString(AuthProviders.serializer(), """
            {"providers":[
              {"id":"kc","name":"Keycloak","type":"oidc","issuer":"https://kc.example/realms/x","client_id":"eri","flows":["device"]},
              {"id":"pocket-id","name":"Pocket ID","icon":null,"type":"oidc","issuer":"https://auth.example.org",
               "client_id":"abc","scopes":["openid","profile","email"],"flows":["device","pkce"],
               "authorization_endpoint":"https://auth.example.org/authorize","token_endpoint":"https://auth.example.org/api/oidc/token",
               "device_authorization_endpoint":"https://auth.example.org/api/oidc/device/authorize","extra":1},
              {"id":"ldap","name":"LDAP","type":"ldap","flows":["password"]},
              {"id":"insecure","type":"oidc","issuer":"http://idp.example","client_id":"x","flows":["pkce"]}
            ],"default":"pocket-id"}""")
        assertEquals(4, p.providers.size)
        val apps = p.forApps()
        assertEquals(listOf("pocket-id"), apps.map { it.id })
        assertEquals("abc", apps[0].clientId)
        assertEquals("https://auth.example.org/api/oidc/token", apps[0].tokenEndpoint)
        assertEquals("ldap", p.providers.first { it.type == "ldap" }.label.lowercase())
    }

    // ── HTTP and the whole flow ─────────────────────────────────────────────

    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private class MemStore : OidcPendingStore {
        var p: OidcPending? = null
        override fun save(p: OidcPending) { this.p = p }
        override fun load() = p
        override fun clear() { p = null }
    }

    private val provider = AuthProvider(id = "pocket-id", name = "Pocket ID", issuer = "https://idp.example",
        clientId = "cid", flows = listOf("device", "pkce"))

    private fun api(exchange: () -> Pair<HttpStatusCode, String>) = AuthApi(brainHttpClient(MockEngine { req ->
        seen += req
        when (req.url.encodedPath) {
            "/.well-known/openid-configuration" -> respond("""{"issuer":"https://idp.example",
                "authorization_endpoint":"https://idp.example/authorize","token_endpoint":"https://idp.example/token"}""", headers = json)
            "/token" -> respond("""{"id_token":"eyJ.id.tok","access_token":"at","token_type":"Bearer"}""", headers = json)
            "/v1/auth/exchange" -> exchange().let { (st, body) -> respond(body, st, json) }
            "/v1/auth/providers" -> respond("""{"providers":[],"default":null}""", headers = json)
            else -> respond("", HttpStatusCode.NotFound)
        }
    }))

    @Test fun wholeFlowRedeemsWithVerifierAndExchangesIdToken() = runTest {
        val store = MemStore()
        val flow = OidcFlow(api { HttpStatusCode.OK to """{"token":"sbmcp_FAKE","name":"app-alice-pixel9","user_id":"alice","label":"Alice · Pixel 9"}""" }, store) { 1000L }  // gitleaks:allow (fake fixture)
        val url = flow.start("https://assist.example/", provider, "chat", "Alice")
        val q = BrainUri.parse(url)!!.query
        val pending = store.p!!
        assertEquals("https://idp.example/token", pending.tokenEndpoint)          // from discovery
        assertEquals(Oidc.challengeS256(pending.verifier), q["code_challenge"])
        assertEquals("eri://oauth/callback/chat", q["redirect_uri"])

        val done = flow.finish("eri://oauth/callback/chat?code=C0DE&state=${pending.state}", "Pixel 9")
        assertEquals("sbmcp_FAKE", done.result.token)
        assertEquals("https://assist.example", done.server)
        assertEquals("Alice", done.profileName)
        assertNull(store.p, "a pending sign-in is used once")

        val form = seen.first { it.url.encodedPath == "/token" }.body.toByteArray().decodeToString()
        assertTrue("grant_type=authorization_code" in form && "code=C0DE" in form && "client_id=cid" in form, form)
        assertTrue("code_verifier=${pending.verifier}" in form, form)
        val ex = seen.first { it.url.encodedPath == "/v1/auth/exchange" }
        assertNull(ex.headers[HttpHeaders.Authorization])
        val body = BrainJson.parseToJsonElement(ex.body.toByteArray().decodeToString()).jsonObject
        assertEquals("pocket-id", body["provider"]!!.jsonPrimitive.content)
        assertEquals("eyJ.id.tok", body["id_token"]!!.jsonPrimitive.content)
        assertEquals(pending.nonce, body["nonce"]!!.jsonPrimitive.content)
        val device = body["device"] as JsonObject
        assertEquals("app", device["kind"]!!.jsonPrimitive.content)
        assertEquals("chat", device["app"]!!.jsonPrimitive.content)
        assertEquals("Pixel 9", device["name"]!!.jsonPrimitive.content)
    }

    @Test fun unknownIdentityIsMappedTo403Code() = runTest {
        val store = MemStore()
        val flow = OidcFlow(api { HttpStatusCode.Forbidden to """{"error":{"code":"auth.identity_unknown","message":"x"}}""" }, store) { 0L }
        flow.start("https://assist.example", provider, "brain", "")
        val e = assertFailsWith<BrainApiException> { flow.finish("eri://oauth/callback/brain?code=c&state=${store.p!!.state}", "Pixel") }
        assertEquals(403, e.status); assertEquals("auth.identity_unknown", e.code)
    }

    @Test fun stateMismatchNeverReachesTheProvider() = runTest {
        val store = MemStore()
        val flow = OidcFlow(api { HttpStatusCode.OK to "{}" }, store) { 0L }
        flow.start("https://assist.example", provider.copy(authorizationEndpoint = "https://idp.example/authorize",
            tokenEndpoint = "https://idp.example/token"), "brain", "")
        seen.clear()
        val e = assertFailsWith<BrainApiException> { flow.finish("eri://oauth/callback/brain?code=c&state=forged", "Pixel") }
        assertEquals("oidc.state", e.code)
        assertTrue(seen.isEmpty())
        // and the pending sign-in is gone: the real redirect cannot be replayed afterwards either
        assertEquals("oidc.expired", assertFailsWith<BrainApiException> { flow.finish("eri://oauth/callback/brain?code=c&state=x", "P") }.code)
    }

    @Test fun cancelledAndExpired() = runTest {
        var t = 0L
        val store = MemStore()
        val flow = OidcFlow(api { HttpStatusCode.OK to "{}" }, store) { t }
        flow.start("https://assist.example", provider, "brain", "")
        assertEquals("oidc.cancelled", assertFailsWith<BrainApiException> {
            flow.finish("eri://oauth/callback/brain?error=access_denied&state=${store.p!!.state}", "P")
        }.code)
        flow.start("https://assist.example", provider, "brain", "")
        t = Oidc.PENDING_TTL_MS + 1
        assertEquals("oidc.expired", assertFailsWith<BrainApiException> {
            flow.finish("eri://oauth/callback/brain?code=c&state=${store.p!!.state}", "P")
        }.code)
    }

    @Test fun redirectOfAnotherAppIsRefused() = runTest {
        val store = MemStore()
        val flow = OidcFlow(api { HttpStatusCode.OK to "{}" }, store) { 0L }
        flow.start("https://assist.example", provider, "brain", "")
        assertEquals("oidc.state", assertFailsWith<BrainApiException> {
            flow.finish("eri://oauth/callback/chat?code=c&state=${store.p!!.state}", "P")
        }.code)
    }

    @Test fun olderServerWithoutTheRouteHasNoProviders() = runTest {
        val a = AuthApi(brainHttpClient(MockEngine { respond("", HttpStatusCode.NotFound) }))
        assertTrue(a.providers("https://assist.example").providers.isEmpty())
    }

    @Test fun logoutRevokesWithTheBearerAndNeverThrows() = runTest {
        var bearer: String? = null; var path: String? = null
        fun api(status: HttpStatusCode) = AuthApi(brainHttpClient(MockEngine { req ->
            bearer = req.headers[HttpHeaders.Authorization]; path = req.url.encodedPath
            respond("""{"revoked":"app-x"}""", status, json)
        }))
        assertTrue(api(HttpStatusCode.OK).logout("https://assist.example/", "sbmcp_T"))
        assertEquals("Bearer sbmcp_T", bearer); assertEquals("/v1/auth/logout", path)
        assertTrue(api(HttpStatusCode.Unauthorized).logout("https://assist.example", "sbmcp_T"), "already gone = nothing left to revoke")
        assertTrue(api(HttpStatusCode.NotFound).logout("https://assist.example", "sbmcp_T"))
        val unknown = AuthApi(brainHttpClient(MockEngine { respond("""{"revoked":null}""", HttpStatusCode.OK, json) }))
        assertFalse(unknown.logout("https://assist.example", "sbmcp_T"), "200 with revoked:null = nothing was revoked")
        assertFalse(api(HttpStatusCode.ServiceUnavailable).logout("https://assist.example", "sbmcp_T"))
        val down = AuthApi(brainHttpClient(MockEngine { error("offline") }))
        assertFalse(down.logout("https://assist.example", "sbmcp_T"))
    }

    @Test fun discoveryWithAnotherIssuerIsRefused() = runTest {
        val a = AuthApi(brainHttpClient(MockEngine {
            respond("""{"issuer":"https://evil.example","authorization_endpoint":"https://evil.example/a","token_endpoint":"https://evil.example/t"}""", headers = json)
        }))
        assertEquals("oidc.discovery", assertFailsWith<BrainApiException> { a.discover("https://idp.example") }.code)
        assertEquals("oidc.insecure", assertFailsWith<BrainApiException> { a.discover("http://idp.example") }.code)
    }

    @Test fun providerRefusingTheCodeIsAnError() = runTest {
        val a = AuthApi(brainHttpClient(MockEngine {
            respond("""{"error":"invalid_grant"}""", HttpStatusCode.BadRequest, json)
        }))
        val e = assertFailsWith<BrainApiException> { a.redeemCode("https://idp.example/token", "c", "x", "eri://oauth/callback/brain", "v") }
        assertEquals("oidc.token", e.code); assertEquals(400, e.status)
    }
}
