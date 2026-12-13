// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.TextContent
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class FinanceApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = "{}") =
        FinanceApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(body, status, json) }))

    private fun error(status: HttpStatusCode, code: String) = api(status, """{"error":{"code":"$code","message":"m"}}""")

    @Test fun getsTheContractPathWithTheBearerTokenAndOnlyNonEmptyQuery() = runTest {
        api().fetch("accounts/a-pea/bank", mapOf("q" to "super", "category" to "", "direction" to "out"))
        val r = seen.single()
        assertEquals(HttpMethod.Get, r.method)
        assertEquals("/v1/finance/view/accounts/a-pea/bank", r.url.encodedPath)
        assertEquals("Bearer sbmcp_t", r.headers[HttpHeaders.Authorization])
        assertEquals("super", r.url.parameters["q"])
        assertEquals("out", r.url.parameters["direction"])
        assertEquals(null, r.url.parameters["category"])
    }

    @Test fun anUnknownPathNeverLeavesThePhone() = runTest {
        for (bad in listOf("settings", "accounts/x/delete", "accounts/../status", "net-worth/extra", "accounts//bank", "accounts/../bank", "accounts/./investment", "")) {
            assertFailsWith<FinanceException> { api().fetch(bad) }
        }
        assertTrue(seen.isEmpty())
    }

    @Test fun theSwitchOffIsDisabledNotAnError() = runTest {
        val e = assertFailsWith<FinanceException> { error(HttpStatusCode.NotFound, "finance.view_disabled").fetch("overview") }
        assertEquals(FinanceFailure.DISABLED, e.failure)
        assertEquals("finance.view_disabled", e.code)
    }

    @Test fun theServerCodesMapToFailures() = runTest {
        val table = listOf(
            Triple(HttpStatusCode.Conflict, "finance.not_linked", FinanceFailure.NOT_LINKED),
            Triple(HttpStatusCode.Conflict, "finance.no_bank_accounts", FinanceFailure.NO_BANK_ACCOUNTS),
            Triple(HttpStatusCode.NotFound, "finance.not_found", FinanceFailure.NOT_FOUND),
            Triple(HttpStatusCode.UnprocessableEntity, "finance.invalid", FinanceFailure.INVALID),
            Triple(HttpStatusCode.BadGateway, "finance.provider_error", FinanceFailure.SERVER),
            Triple(HttpStatusCode.NotImplemented, "finance.unavailable", FinanceFailure.SERVER),
            Triple(HttpStatusCode.GatewayTimeout, "finance.timeout", FinanceFailure.TIMEOUT),
        )
        for ((status, code, want) in table) {
            val e = assertFailsWith<FinanceException> { error(status, code).fetch("goals") }
            assertEquals(want, e.failure, code)
        }
    }

    @Test fun aRefusedSignInIsAuthEvenWithoutACode() = runTest {
        assertEquals(FinanceFailure.AUTH, assertFailsWith<FinanceException> { api(HttpStatusCode.Unauthorized, "").fetch("goals") }.failure)
        assertEquals(FinanceFailure.AUTH, assertFailsWith<FinanceException> { api(HttpStatusCode.Forbidden, "x").fetch("goals") }.failure)
    }

    @Test fun aNetworkFailureIsUnreachable() = runTest {
        val down = FinanceApi("https://assist.example", "t", brainHttpClient(MockEngine { error("boom") }))
        val e = assertFailsWith<FinanceException> { down.fetch("goals") }
        assertEquals(FinanceFailure.UNREACHABLE, e.failure)
    }

    @Test fun errorMessagesNeverCarryTheBody() = runTest {
        val e = assertFailsWith<FinanceException> { api(HttpStatusCode.BadGateway, """{"detail":"balance 12345.67 EUR"}""").fetch("goals") }
        assertTrue(!e.message.orEmpty().contains("12345"))
    }

    // ── household (SPEC §923) ────────────────────────────────────────────────

    @Test fun theHouseholdReadIsAContractPathButItsConsentIsNeverReadable() = runTest {
        api().fetch("household")
        assertEquals("/v1/finance/view/household", seen.single().url.encodedPath)
        for (bad in listOf("household/consent", "household/x", "household/")) assertFailsWith<FinanceException> { api().fetch(bad) }
        assertEquals(1, seen.size)
    }

    @Test fun theSharingSwitchIsOneFixedPutWithExactlyOneBoolean() = runTest {
        api().setHouseholdSharing(true)
        api().setHouseholdSharing(false)
        assertEquals(2, seen.size)
        for (r in seen) {
            assertEquals(HttpMethod.Put, r.method)
            assertEquals("/v1/finance/view/household/consent", r.url.encodedPath)
            assertEquals("Bearer sbmcp_t", r.headers[HttpHeaders.Authorization])
            assertEquals(0, r.url.parameters.names().size)
        }
        assertEquals("""{"include":true}""", (seen[0].body as TextContent).text)
        assertEquals("""{"include":false}""", (seen[1].body as TextContent).text)
    }

    @Test fun aFailedSwitchIsAFailureNotASilentSuccess() = runTest {
        assertEquals(FinanceFailure.NOT_FOUND, assertFailsWith<FinanceException> { error(HttpStatusCode.NotFound, "finance.not_found").setHouseholdSharing(true) }.failure)
        assertEquals(FinanceFailure.AUTH, assertFailsWith<FinanceException> { api(HttpStatusCode.Forbidden, "").setHouseholdSharing(true) }.failure)
        val down = FinanceApi("https://assist.example", "t", brainHttpClient(MockEngine { error("boom") }))
        assertEquals(FinanceFailure.UNREACHABLE, assertFailsWith<FinanceException> { down.setHouseholdSharing(false) }.failure)
    }
}
