// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.GithubApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class GithubApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        GithubApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            respond(body, status, json)
        }))

    @Test fun statusDecodesInstallationsAndIgnoresUnknownFields() = runTest {
        val s = api(body = """{"available":true,"connected":true,"login":"alice-gh","broken":null,
            "installations":[{"id":77,"account":"acme-care","account_type":"Organization",
            "repository_selection":"all","manage_url":"https://github.test/settings/installations/77"}],
            "install_url":"https://github.test/apps/eri/installations/new","app":"eri","can_connect":false,
            "error":null,"x":1}""").status()
        assertEquals("/v1/github", seen[0].url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen[0].headers[HttpHeaders.Authorization])
        assertTrue(s.available && s.connected)
        assertEquals("alice-gh", s.login)
        assertEquals(77L, s.installations[0].id)
        assertTrue(s.installations[0].allRepos)
    }

    @Test fun connectSyncDisconnect() = runTest {
        val c = api(body = """{"url":"https://github.test/login/oauth/authorize?client_id=x&state=gh1.s",
            "state":"gh1.s","install_url":"https://github.test/apps/eri/installations/new"}""").connect()
        assertEquals(HttpMethod.Post, seen[0].method)
        assertEquals("/v1/github/connect", seen[0].url.encodedPath)
        assertTrue(c.url.startsWith("https://github.test/login/oauth/authorize"))
        val s = api(body = """{"available":true,"connected":false}""").sync()
        assertEquals("/v1/github/sync", seen[1].url.encodedPath)
        assertFalse(s.connected)
        api(body = """{"connected":false,"revoked":true}""").disconnect()
        assertEquals(HttpMethod.Delete, seen[2].method)
        assertEquals("/v1/github", seen[2].url.encodedPath)
    }

    @Test fun errorsCarryTheServerCode() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Conflict, """{"error":{"code":"github.unavailable","message":"no"}}""").connect()
        }
        assertEquals(409, e.status)
        assertEquals("github.unavailable", e.code)
    }
}
